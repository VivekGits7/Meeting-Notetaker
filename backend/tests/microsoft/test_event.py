import base64
import json
import os
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import quote

import httpx
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.hmac import HMAC
from cryptography.hazmat.primitives.padding import PKCS7
from cryptography.x509.oid import NameOID
from jose import jwt

from app.error import ExternalServiceException
from app.microsoft import event as event_module
from app.microsoft import service as microsoft_service
from app.microsoft.event import (
    create_meeting_subscription,
    parse_meeting_notifications,
    renew_meeting_subscription,
    verify_validation_tokens,
)

TENANT = "a30a7b14-8864-46e3-bcb6-eef3d4287413"
APP_ID = "c942b02a-db2b-478e-89ec-451a611d5cf1"
PUBLISHER = "0bf30f3b-4a52-48df-9a82-234910c4a086"
CLIENT_STATE = "client-state-that-is-long-enough-1234"
CERT_ID = "notetaker-meeting-events-1"
LINK = "https://teams.microsoft.com/l/meetup-join/19%3ameeting_NjQ1%40thread.v2/0?context=%7b%22Tid%22%3a%22t1%22%7d"


def b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode()


@pytest.fixture(autouse=True)
def configured(monkeypatch, tmp_path):
    settings = event_module.settings
    monkeypatch.setattr(settings, "MICROSOFT_TENANT_ID", TENANT)
    monkeypatch.setattr(settings, "MICROSOFT_CLIENT_ID", APP_ID)
    monkeypatch.setattr(settings, "MICROSOFT_CLIENT_SECRET", "test-secret")
    monkeypatch.setattr(settings, "TEAMS_MEETING_EVENTS_CLIENT_STATE", CLIENT_STATE)
    monkeypatch.setattr(settings, "TEAMS_MEETING_EVENTS_NOTIFICATION_URL", "https://example.ngrok-free.app/api/webhooks/teams-meetings")
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "notetaker")])
    now = datetime.now(timezone.utc)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=30))
        .sign(key, hashes.SHA256())
    )
    key_path, cert_path = tmp_path / "events.key", tmp_path / "events.pem"
    key_path.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    cert_path.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    monkeypatch.setattr(settings, "TEAMS_MEETING_EVENTS_KEY_PATH", str(key_path))
    monkeypatch.setattr(settings, "TEAMS_MEETING_EVENTS_CERT_PATH", str(cert_path))
    event_module._private_key.cache_clear()
    event_module._certificate.cache_clear()
    yield certificate
    event_module._private_key.cache_clear()
    event_module._certificate.cache_clear()


def encrypt_like_graph(certificate, event: dict, cert_id=CERT_ID) -> dict:
    key = os.urandom(32)
    padder = PKCS7(128).padder()
    padded = padder.update(json.dumps(event).encode()) + padder.finalize()
    encryptor = Cipher(algorithms.AES(key), modes.CBC(key[:16])).encryptor()
    data = encryptor.update(padded) + encryptor.finalize()
    signature = HMAC(key, hashes.SHA256())
    signature.update(data)
    data_key = certificate.public_key().encrypt(
        key, padding.OAEP(mgf=padding.MGF1(hashes.SHA1()), algorithm=hashes.SHA1(), label=None)
    )
    return {
        "data": b64(data),
        "dataSignature": b64(signature.finalize()),
        "dataKey": b64(data_key),
        "encryptionCertificateId": cert_id,
        "encryptionCertificateThumbprint": "thumbprint",
    }


def roster_event(*participants):
    return {"@odata.type": "#microsoft.graph.callevent", "eventType": "rosterUpdated", "participants@delta": list(participants)}


def participant(user_id, in_lobby=False, removed=False):
    item = {"info": {"identity": {"user": {"id": user_id, "displayName": "Someone"}}}, "isInLobby": in_lobby}
    if removed:
        item["removedState"] = {"reason": "Participant has left the meeting call."}
    return item


def notification(certificate, event, client_state=CLIENT_STATE):
    return {"subscriptionId": "sub-1", "clientState": client_state, "changeType": "updated", "encryptedContent": encrypt_like_graph(certificate, event)}


def test_organizer_joining_is_decrypted_from_the_rich_notification(configured):
    event = roster_event(participant("ORGANIZER-ID"), participant("lobby-user", in_lobby=True), participant("leaver", removed=True))

    [parsed] = parse_meeting_notifications({"value": [notification(configured, event)]})

    assert parsed.subscription_id == "sub-1"
    assert parsed.event_type == "rosterUpdated"
    assert parsed.joined_user_ids == ("organizer-id",)


def test_call_started_has_no_participants(configured):
    [parsed] = parse_meeting_notifications({"value": [notification(configured, {"eventType": "callStarted"})]})

    assert (parsed.event_type, parsed.joined_user_ids) == ("callStarted", ())


def test_tampered_or_foreign_notifications_are_dropped(configured):
    tampered = notification(configured, roster_event(participant("organizer-id")))
    tampered["encryptedContent"]["dataSignature"] = b64(b"x" * 32)
    other_cert = notification(configured, roster_event(participant("organizer-id")))
    other_cert["encryptedContent"]["encryptionCertificateId"] = "someone-else"
    wrong_state = notification(configured, roster_event(participant("organizer-id")), client_state="guess")

    assert parse_meeting_notifications({"value": [tampered, other_cert, wrong_state, "junk"]}) == []


def test_lifecycle_notice_passes_through_without_decryption():
    body = {"value": [{"subscriptionId": "sub-1", "clientState": CLIENT_STATE, "lifecycleEvent": "subscriptionRemoved"}]}

    [parsed] = parse_meeting_notifications(body)

    assert parsed.lifecycle_event == "subscriptionRemoved"


def test_nothing_is_trusted_without_a_client_state(monkeypatch):
    monkeypatch.setattr(event_module.settings, "TEAMS_MEETING_EVENTS_CLIENT_STATE", "")
    body = {"value": [{"subscriptionId": "sub-1", "clientState": "", "lifecycleEvent": "missed"}]}

    assert parse_meeting_notifications(body) == []


def mock_graph(monkeypatch, respond):
    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        microsoft_service.httpx, "AsyncClient",
        lambda **kwargs: real_client(transport=httpx.MockTransport(respond), **kwargs),
    )


async def test_subscription_asks_for_encrypted_events_on_the_meeting_link(monkeypatch, configured):
    sent = []

    def respond(request):
        if request.url.path.endswith("/token"):
            return httpx.Response(200, json={"access_token": "token"})
        sent.append(request)
        return httpx.Response(201, json={"id": "sub-1", "expirationDateTime": "2026-10-31T10:00:00.0000000Z"})

    mock_graph(monkeypatch, respond)

    subscription_id, expires_at = await create_meeting_subscription(LINK)

    body = json.loads(sent[0].content)
    assert str(sent[0].url) == "https://graph.microsoft.com/beta/subscriptions"
    assert body["resource"] == f"communications/onlineMeetings(joinWebUrl='{quote(LINK, safe='')}')/meetingCallEvents"
    assert "%253ameeting_NjQ1" in body["resource"]
    assert body["includeResourceData"] is True
    assert body["encryptionCertificate"] == b64(configured.public_bytes(serialization.Encoding.DER))
    assert (body["clientState"], body["encryptionCertificateId"]) == (CLIENT_STATE, CERT_ID)
    assert body["lifecycleNotificationUrl"] == body["notificationUrl"]
    assert subscription_id == "sub-1"
    assert expires_at == datetime(2026, 10, 31, 10, 0, tzinfo=timezone.utc)


async def test_missing_permission_is_reported_clearly(monkeypatch):
    def respond(request):
        if request.url.path.endswith("/token"):
            return httpx.Response(200, json={"access_token": "token"})
        return httpx.Response(403, json={"error": {"code": "Forbidden", "message": "No application access policy found for this app."}})

    mock_graph(monkeypatch, respond)

    with pytest.raises(ExternalServiceException, match="No application access policy"):
        await create_meeting_subscription(LINK)


async def test_missing_certificate_is_reported(monkeypatch):
    monkeypatch.setattr(event_module.settings, "TEAMS_MEETING_EVENTS_CERT_PATH", "/nowhere/events.pem")
    event_module._certificate.cache_clear()

    with pytest.raises(ExternalServiceException, match="certificate"):
        await create_meeting_subscription(LINK)


async def test_renewal_of_a_vanished_subscription_returns_nothing(monkeypatch):
    def respond(request):
        if request.url.path.endswith("/token"):
            return httpx.Response(200, json={"access_token": "token"})
        return httpx.Response(404, json={})

    mock_graph(monkeypatch, respond)

    assert await renew_meeting_subscription("sub-1") is None


@pytest.fixture
def validation_signer(monkeypatch):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    numbers = key.public_key().public_numbers()

    def b64url(value: int) -> str:
        raw = value.to_bytes((value.bit_length() + 7) // 8, "big")
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()

    keys = {"keys": [{"kty": "RSA", "kid": "k1", "use": "sig", "n": b64url(numbers.n), "e": b64url(numbers.e)}]}
    downloads = []

    def respond(request):
        downloads.append(request)
        return httpx.Response(200, json=keys)

    mock_graph(monkeypatch, respond)
    monkeypatch.setattr(event_module, "_validation_keys", {"keys": None, "fetched_at": 0.0})
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())

    def sign(kid="k1", **overrides):
        claims = {
            "aud": APP_ID,
            "iss": f"https://sts.windows.net/{TENANT}/",
            "appid": PUBLISHER,
            "ver": "1.0",
            "exp": int(time.time()) + 600,
            "nbf": int(time.time()) - 10,
        }
        claims.update(overrides)
        return jwt.encode(claims, pem, algorithm="RS256", headers={"kid": kid})

    sign.downloads = downloads
    return sign


async def test_microsoft_graph_validation_tokens_are_accepted(validation_signer):
    v2 = validation_signer(ver="2.0", appid=None, azp=PUBLISHER, iss=f"https://login.microsoftonline.com/{TENANT}/v2.0")

    assert await verify_validation_tokens([validation_signer(), v2]) is True
    assert len(validation_signer.downloads) == 1


@pytest.mark.parametrize(
    "overrides",
    [
        {"aud": "some-other-app"},
        {"appid": "some-other-publisher"},
        {"iss": "https://sts.windows.net/another-tenant/"},
        {"exp": int(time.time()) - 60},
    ],
)
async def test_wrong_validation_tokens_are_refused(validation_signer, overrides):
    assert await verify_validation_tokens([validation_signer(), validation_signer(**overrides)]) is False


@pytest.mark.parametrize("tokens", [None, [], "token", ["not-a-jwt"]])
async def test_missing_validation_tokens_are_refused(validation_signer, tokens):
    assert await verify_validation_tokens(tokens) is False


async def test_unknown_key_cannot_force_a_new_download(validation_signer):
    stranger = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = stranger.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    forged = jwt.encode(
        {"aud": APP_ID, "iss": f"https://sts.windows.net/{TENANT}/", "appid": PUBLISHER, "exp": int(time.time()) + 600},
        pem,
        algorithm="RS256",
        headers={"kid": "made-up"},
    )

    assert await verify_validation_tokens([validation_signer()]) is True
    assert await verify_validation_tokens([forged]) is False
    assert await verify_validation_tokens([forged]) is False
    assert len(validation_signer.downloads) == 1
