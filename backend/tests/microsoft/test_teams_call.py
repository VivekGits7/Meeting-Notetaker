import base64
import json
import time

import httpx
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from jose import jwt

from app.microsoft import parse_teams_call_invites, verify_teams_call_token
from app.microsoft import service as microsoft_service

TENANT = "a30a7b14-8864-46e3-bcb6-eef3d4287413"
APP_ID = "c942b02a-db2b-478e-89ec-451a611d5cf1"


def incoming_call(tenant=TENANT, with_meeting=True, change="created", state="incoming"):
    call = {
        "@odata.type": "#microsoft.graph.call",
        "state": state,
        "direction": "incoming",
        "source": {"identity": {"user": {"id": "inviter-object-id", "displayName": "User Two"}}},
        "targets": [{"identity": {"applicationInstance": {"id": "resource-account-id"}}}],
        "tenantId": tenant,
    }
    if with_meeting:
        call["chatInfo"] = {"threadId": "19:meeting_NjQ1@thread.v2", "messageId": "0"}
        call["meetingInfo"] = {
            "@odata.type": "#microsoft.graph.organizerMeetingInfo",
            "organizer": {"user": {"id": "organizer-object-id", "tenantId": tenant}},
        }
    return {
        "@odata.type": "#microsoft.graph.commsNotifications",
        "value": [{"changeType": change, "resourceUrl": "/communications/calls/call-123", "resourceData": call}],
    }


@pytest.fixture(autouse=True)
def tenant(monkeypatch):
    monkeypatch.setattr(microsoft_service.settings, "MICROSOFT_TENANT_ID", TENANT)
    monkeypatch.setattr(microsoft_service.settings, "MICROSOFT_CLIENT_ID", APP_ID)


def test_meeting_invite_becomes_a_join_link():
    [invite] = parse_teams_call_invites(incoming_call())

    assert invite.call_id == "call-123"
    assert invite.inviter_id == "inviter-object-id"
    assert invite.meeting_url.startswith("https://teams.microsoft.com/l/meetup-join/19%3Ameeting_NjQ1%40thread.v2/0?context=")
    context = json.loads(httpx.URL(invite.meeting_url).params["context"])
    assert context == {"Tid": TENANT, "Oid": "organizer-object-id"}


@pytest.mark.parametrize(
    "body",
    [
        incoming_call(with_meeting=False),
        incoming_call(tenant="another-tenant"),
        incoming_call(change="deleted"),
        incoming_call(state="terminated"),
        {"value": []},
    ],
)
def test_calls_without_one_of_our_meetings_are_ignored(body):
    assert parse_teams_call_invites(body) == []


@pytest.fixture
def signing_key(monkeypatch):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    numbers = key.public_key().public_numbers()

    def b64(value: int) -> str:
        raw = value.to_bytes((value.bit_length() + 7) // 8, "big")
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()

    keys = {"keys": [{"kty": "RSA", "kid": "k1", "use": "sig", "n": b64(numbers.n), "e": b64(numbers.e)}]}
    downloads = []

    def respond(request):
        downloads.append(request)
        return httpx.Response(200, json=keys)

    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        microsoft_service.httpx, "AsyncClient",
        lambda **kwargs: real_client(transport=httpx.MockTransport(respond), **kwargs),
    )
    monkeypatch.setattr(microsoft_service, "_call_signing_keys", {"keys": None, "fetched_at": 0.0})
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())

    def sign(**overrides):
        claims = {
            "iss": "https://api.botframework.com",
            "aud": APP_ID,
            "tid": TENANT,
            "exp": int(time.time()) + 600,
            "nbf": int(time.time()) - 10,
        }
        claims.update(overrides)
        return f"Bearer {jwt.encode(claims, pem, algorithm='RS256', headers={'kid': 'k1'})}"

    sign.downloads = downloads
    return sign


async def test_microsoft_signed_token_is_accepted(signing_key):
    assert await verify_teams_call_token(signing_key()) is True
    assert await verify_teams_call_token(signing_key()) is True
    assert len(signing_key.downloads) == 1


@pytest.mark.parametrize(
    "overrides",
    [
        {"aud": "some-other-app"},
        {"iss": "https://evil.example.com"},
        {"tid": "another-tenant"},
        {"exp": int(time.time()) - 60},
    ],
)
async def test_wrong_tokens_are_refused(signing_key, overrides):
    assert await verify_teams_call_token(signing_key(**overrides)) is False


@pytest.mark.parametrize("header", [None, "", "Basic abc", "Bearer ", "Bearer not-a-jwt"])
async def test_missing_or_broken_headers_are_refused(signing_key, header):
    assert await verify_teams_call_token(header) is False
