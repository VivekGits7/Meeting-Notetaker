import base64
import hmac
import json
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from urllib.parse import quote

import httpx
from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.hmac import HMAC
from cryptography.hazmat.primitives.padding import PKCS7
from jose import JWTError, jwt

from app.config import settings
from app.error import ExternalServiceException
from app.logger import get_logger
from app.microsoft.service import _graph_token, _utc_date

logger = get_logger(__name__)

# Microsoft only accepts a key it has not seen once every few minutes, so junk tokens cannot force downloads.
KEY_REFRESH_COOLDOWN_SECONDS = 300

_validation_keys: dict = {"keys": None, "fetched_at": 0.0}


@dataclass(frozen=True)
class MeetingNotification:
    subscription_id: str
    lifecycle_event: str | None
    event_type: str | None
    joined_user_ids: tuple[str, ...]


@lru_cache(maxsize=1)
def _private_key():
    return serialization.load_pem_private_key(
        Path(settings.TEAMS_MEETING_EVENTS_KEY_PATH).read_bytes(), password=None
    )


@lru_cache(maxsize=1)
def _certificate() -> str:
    certificate = x509.load_pem_x509_certificate(
        Path(settings.TEAMS_MEETING_EVENTS_CERT_PATH).read_bytes()
    )
    return base64.b64encode(
        certificate.public_bytes(serialization.Encoding.DER)
    ).decode("ascii")


def _subscription_expiry() -> datetime:
    return datetime.now(timezone.utc) + timedelta(
        minutes=settings.TEAMS_MEETING_SUBSCRIPTION_MINUTES
    )


def _graph_error(response: httpx.Response) -> str:
    try:
        error = response.json().get("error", {})
    except ValueError:
        return f"HTTP {response.status_code}"
    return f"HTTP {response.status_code} {error.get('code', '')} {error.get('message', '')[:200]}".strip()


async def create_meeting_subscription(meeting_url: str) -> tuple[str, datetime]:
    try:
        certificate = _certificate()
    except (OSError, ValueError) as exc:
        raise ExternalServiceException(
            "Teams meeting events certificate could not be read"
        ) from exc
    body = {
        "changeType": "updated",
        "notificationUrl": settings.TEAMS_MEETING_EVENTS_NOTIFICATION_URL,
        "lifecycleNotificationUrl": settings.TEAMS_MEETING_EVENTS_NOTIFICATION_URL,
        "resource": f"communications/onlineMeetings(joinWebUrl='{quote(meeting_url, safe='')}')/meetingCallEvents",
        "includeResourceData": True,
        "encryptionCertificate": certificate,
        "encryptionCertificateId": settings.TEAMS_MEETING_EVENTS_CERT_ID,
        "expirationDateTime": _subscription_expiry().isoformat(),
        "clientState": settings.TEAMS_MEETING_EVENTS_CLIENT_STATE,
    }
    async with httpx.AsyncClient(timeout=30) as client:
        try:
            token = await _graph_token(client)
            response = await client.post(
                f"{settings.TEAMS_MEETING_EVENTS_GRAPH_URL}/subscriptions",
                json=body,
                headers={"Authorization": f"Bearer {token}"},
            )
            if response.status_code != 201:
                raise ExternalServiceException(
                    f"Teams meeting subscription failed with {_graph_error(response)}"
                )
            created = response.json()
            return created["id"], _utc_date({"dateTime": created["expirationDateTime"]})
        except (httpx.HTTPError, KeyError, ValueError) as exc:
            raise ExternalServiceException(
                "Could not subscribe to the Teams meeting"
            ) from exc


async def renew_meeting_subscription(subscription_id: str) -> datetime | None:
    async with httpx.AsyncClient(timeout=30) as client:
        try:
            token = await _graph_token(client)
            response = await client.patch(
                f"{settings.TEAMS_MEETING_EVENTS_GRAPH_URL}/subscriptions/{quote(subscription_id, safe='')}",
                json={"expirationDateTime": _subscription_expiry().isoformat()},
                headers={"Authorization": f"Bearer {token}"},
            )
            if response.status_code == 404:
                return None
            if response.status_code != 200:
                raise ExternalServiceException(
                    f"Teams meeting subscription renewal failed with {_graph_error(response)}"
                )
            return _utc_date({"dateTime": response.json()["expirationDateTime"]})
        except (httpx.HTTPError, KeyError, ValueError) as exc:
            raise ExternalServiceException(
                "Could not renew the Teams meeting subscription"
            ) from exc


async def delete_meeting_subscription(subscription_id: str) -> None:
    async with httpx.AsyncClient(timeout=30) as client:
        try:
            token = await _graph_token(client)
            response = await client.delete(
                f"{settings.TEAMS_MEETING_EVENTS_GRAPH_URL}/subscriptions/{quote(subscription_id, safe='')}",
                headers={"Authorization": f"Bearer {token}"},
            )
        except (httpx.HTTPError, KeyError, ValueError) as exc:
            raise ExternalServiceException(
                "Could not remove the Teams meeting subscription"
            ) from exc
    if response.status_code not in (204, 404):
        raise ExternalServiceException(
            f"Teams meeting subscription removal failed with {_graph_error(response)}"
        )


async def _signing_keys(client: httpx.AsyncClient, key_id: str | None) -> dict:
    keys = _validation_keys["keys"]
    age = time.monotonic() - _validation_keys["fetched_at"]
    known = bool(keys) and any(key.get("kid") == key_id for key in keys.get("keys", []))
    if (
        not keys
        or age > settings.TEAMS_CALL_BOT_KEYS_TTL_SECONDS
        or (not known and age > KEY_REFRESH_COOLDOWN_SECONDS)
    ):
        response = await client.get(settings.TEAMS_MEETING_EVENTS_KEYS_URL)
        response.raise_for_status()
        _validation_keys.update(keys=response.json(), fetched_at=time.monotonic())
    return _validation_keys["keys"]


async def verify_validation_tokens(tokens: object) -> bool:
    if not isinstance(tokens, list) or not tokens:
        return False
    tenant = settings.MICROSOFT_TENANT_ID.lower()
    issuers = [
        f"https://sts.windows.net/{tenant}/",
        f"https://login.microsoftonline.com/{tenant}/v2.0",
    ]
    async with httpx.AsyncClient(timeout=10) as client:
        for token in tokens:
            try:
                key_id = jwt.get_unverified_header(token).get("kid")
                claims = jwt.decode(
                    token,
                    await _signing_keys(client, key_id),
                    algorithms=["RS256"],
                    audience=settings.MICROSOFT_CLIENT_ID,
                    issuer=issuers,
                    options={
                        "require_aud": True,
                        "require_exp": True,
                        "require_iss": True,
                    },
                )
            except (JWTError, AttributeError, TypeError):
                return False
            except (httpx.HTTPError, ValueError) as exc:
                logger.error(
                    f"Could not load the Microsoft notification keys: {type(exc).__name__}"
                )
                return False
            caller = (
                claims.get("azp") if claims.get("ver") == "2.0" else claims.get("appid")
            )
            if caller != settings.TEAMS_MEETING_EVENTS_PUBLISHER_ID:
                return False
    return True


def decrypt_resource_data(content: dict) -> dict:
    if content.get("encryptionCertificateId") != settings.TEAMS_MEETING_EVENTS_CERT_ID:
        raise ValueError("Unknown encryption certificate")
    key = _private_key().decrypt(
        base64.b64decode(content["dataKey"]),
        padding.OAEP(
            mgf=padding.MGF1(hashes.SHA1()), algorithm=hashes.SHA1(), label=None
        ),
    )
    data = base64.b64decode(content["data"])
    signature = HMAC(key, hashes.SHA256())
    signature.update(data)
    signature.verify(base64.b64decode(content["dataSignature"]))
    decryptor = Cipher(algorithms.AES(key), modes.CBC(key[:16])).decryptor()
    unpadder = PKCS7(128).unpadder()
    plain = (
        unpadder.update(decryptor.update(data) + decryptor.finalize())
        + unpadder.finalize()
    )
    return json.loads(plain)


def _joined_user_ids(event: dict) -> tuple[str, ...]:
    joined: list[str] = []
    for participant in event.get("participants@delta") or []:
        if participant.get("isInLobby") or participant.get("removedState"):
            continue
        user = ((participant.get("info") or {}).get("identity") or {}).get("user") or {}
        if user.get("id"):
            joined.append(user["id"].lower())
    return tuple(joined)


def parse_meeting_notifications(body: dict) -> list[MeetingNotification]:
    secret = settings.TEAMS_MEETING_EVENTS_CLIENT_STATE
    if not secret:
        return []
    notifications: list[MeetingNotification] = []
    for item in body.get("value") or []:
        if not isinstance(item, dict) or not item.get("subscriptionId"):
            continue
        subscription_id = str(item["subscriptionId"])
        if not hmac.compare_digest(str(item.get("clientState") or ""), secret):
            logger.warning(
                f"Teams meeting event for subscription {subscription_id} has a wrong client state, ignored"
            )
            continue
        if item.get("lifecycleEvent"):
            notifications.append(
                MeetingNotification(
                    subscription_id, str(item["lifecycleEvent"]), None, ()
                )
            )
            continue
        try:
            event = decrypt_resource_data(item["encryptedContent"])
        except (KeyError, TypeError, ValueError, OSError, InvalidSignature) as exc:
            logger.warning(
                f"Teams meeting event for subscription {subscription_id} could not be decrypted: {type(exc).__name__}"
            )
            continue
        notifications.append(
            MeetingNotification(
                subscription_id, None, event.get("eventType"), _joined_user_ids(event)
            )
        )
    return notifications
