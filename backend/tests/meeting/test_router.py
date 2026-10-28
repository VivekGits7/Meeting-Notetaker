import json
import uuid
from datetime import datetime, timezone
from unittest.mock import AsyncMock

import pytest

from app.attendee import sign_attendee_payload
from app.auth.model import RevokedToken, User
from app.auth.utils import create_access_token
from app.config import settings
from app.meeting import router as meeting_router_module
from app.meeting.schemas import MEETING_EXAMPLE, MeetingData

@pytest.fixture
def bearer_headers(monkeypatch):
    user = User(
        user_id=uuid.uuid4(), full_name="TCG User", email="tcg@tcgdigital.com",
        password_hash="unused", token_version=0, created_at=datetime.now(timezone.utc),
    )
    monkeypatch.setattr(User, "find_by_email", AsyncMock(return_value=user))
    monkeypatch.setattr(RevokedToken, "is_revoked", AsyncMock(return_value=False))
    return {"Authorization": f"Bearer {create_access_token(user.email, user.token_version)}"}


def signed_webhook(body: dict) -> tuple[str, dict]:
    signature = sign_attendee_payload(body, settings.ATTENDEE_WEBHOOK_SECRET)
    return json.dumps(body), {
        "Content-Type": "application/json",
        "X-Webhook-Signature": signature,
    }


def webhook_body() -> dict:
    return {
        "idempotency_key": str(uuid.uuid4()),
        "bot_id": "bot_1",
        "bot_metadata": {"meeting_id": MEETING_EXAMPLE["meeting_id"]},
        "trigger": "bot.state_change",
        "data": {"old_state": "joining", "new_state": "joined_recording"},
    }


async def test_health(client):
    response = await client.get("/health")
    assert response.status_code == 200
    assert response.json()["data"]["service"] == settings.APP_NAME


async def test_meetings_can_no_longer_be_created_through_the_api(client, api_headers, bearer_headers):
    body = {"meeting_url": "https://meet.google.com/abc-defg-hij", "title": "Sprint planning"}

    with_key = await client.post("/api/meetings", json=body, headers=api_headers)
    signed_in = await client.post("/api/meetings", json=body, headers=bearer_headers)

    assert with_key.status_code == 405
    assert signed_in.status_code == 405


async def test_list_meetings_requires_api_key(client):
    response = await client.get("/api/meetings")
    assert response.status_code == 401


async def test_list_meetings_passes_filters_and_pagination(client, api_headers, monkeypatch):
    list_service = AsyncMock(return_value=([MeetingData(**MEETING_EXAMPLE)], 7))
    monkeypatch.setattr(meeting_router_module, "list_meetings", list_service)

    response = await client.get(
        "/api/meetings",
        params={
            "search": "sprint",
            "status": "joining",
            "platform": "google_meet",
            "sort_by": "title",
            "sort_order": "a_to_z",
            "limit": 5,
            "offset": 2,
        },
        headers=api_headers,
    )

    assert response.status_code == 200
    assert response.json()["total"] == 7
    assert len(response.json()["data"]) == 1
    assert list_service.await_args.args[0] == "sprint"
    assert list_service.await_args.args[1].value == "joining"
    assert list_service.await_args.args[2].value == "google_meet"
    assert list_service.await_args.args[3:5] == (None, None)
    assert list_service.await_args.args[6].value == "a_to_z"
    assert list_service.await_args.args[7:] == (5, 2)


async def test_list_meetings_rejects_invalid_sort(client, api_headers):
    response = await client.get(
        "/api/meetings", params={"sort_order": "DESC"}, headers=api_headers
    )
    assert response.status_code == 422


async def test_get_meeting_rejects_bad_uuid(client, api_headers):
    response = await client.get("/api/meetings/not-a-uuid", headers=api_headers)
    assert response.status_code == 400


async def test_webhook_rejects_missing_signature(client):
    response = await client.post("/api/webhooks/attendee", json=webhook_body())
    assert response.status_code == 401


async def test_webhook_rejects_invalid_json(client):
    response = await client.post(
        "/api/webhooks/attendee",
        content="not json",
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 400


async def test_webhook_rejects_signed_body_with_missing_fields(client):
    content, headers = signed_webhook({"trigger": "bot.state_change"})
    response = await client.post(
        "/api/webhooks/attendee", content=content, headers=headers
    )
    assert response.status_code == 400


async def test_webhook_accepts_signed_delivery(client, monkeypatch):
    handler = AsyncMock()
    monkeypatch.setattr(meeting_router_module, "handle_attendee_webhook", handler)
    body = webhook_body()
    content, headers = signed_webhook(body)

    response = await client.post(
        "/api/webhooks/attendee", content=content, headers=headers
    )

    assert response.status_code == 200
    envelope = handler.await_args.args[0]
    assert str(envelope.idempotency_key) == body["idempotency_key"]
    assert envelope.data["new_state"] == "joined_recording"


async def test_teams_call_webhook_is_off_until_enabled(client, monkeypatch):
    monkeypatch.setattr(settings, "TEAMS_CALL_BOT_ENABLED", False)

    response = await client.post("/api/webhooks/teams-calls", json={"value": []})

    assert response.status_code == 404


async def test_teams_call_webhook_refuses_unsigned_calls(client, monkeypatch):
    monkeypatch.setattr(settings, "TEAMS_CALL_BOT_ENABLED", True)
    monkeypatch.setattr(meeting_router_module, "verify_teams_call_token", AsyncMock(return_value=False))

    response = await client.post("/api/webhooks/teams-calls", json={"value": []})

    assert response.status_code == 401


async def test_teams_call_webhook_sends_the_bot_for_each_invite(client, monkeypatch):
    monkeypatch.setattr(settings, "TEAMS_CALL_BOT_ENABLED", True)
    monkeypatch.setattr(meeting_router_module, "verify_teams_call_token", AsyncMock(return_value=True))
    invite = object()
    monkeypatch.setattr(meeting_router_module, "parse_teams_call_invites", lambda body: [invite])
    join = AsyncMock()
    monkeypatch.setattr(meeting_router_module, "join_from_teams_call", join)

    response = await client.post(
        "/api/webhooks/teams-calls", json={"value": []}, headers={"Authorization": "Bearer signed"}
    )

    assert response.status_code == 200
    join.assert_awaited_once_with(invite)


async def test_delete_meeting_needs_a_login_not_just_the_api_key(client, api_headers):
    response = await client.delete(f"/api/meetings/{MEETING_EXAMPLE['meeting_id']}", headers=api_headers)

    assert response.status_code == 401


async def test_any_logged_in_user_deletes_a_meeting(client, bearer_headers, monkeypatch):
    delete = AsyncMock()
    monkeypatch.setattr(meeting_router_module, "delete_meeting", delete)

    response = await client.delete(f"/api/meetings/{MEETING_EXAMPLE['meeting_id']}", headers=bearer_headers)

    assert response.status_code == 204
    assert response.content == b""
    delete.assert_awaited_once_with(MEETING_EXAMPLE["meeting_id"], "tcg@tcgdigital.com")


async def test_delete_meeting_rejects_bad_uuid(client, bearer_headers):
    response = await client.delete("/api/meetings/not-a-uuid", headers=bearer_headers)

    assert response.status_code == 400


async def test_one_detail_call_returns_everything_and_the_old_participants_route_is_gone(client, api_headers, monkeypatch):
    from app.meeting.schemas import MeetingDetailData, ParticipantData

    detail = MeetingDetailData(
        **MEETING_EXAMPLE,
        utterances=[],
        minutes=None,
        participants=[ParticipantData(name="User One", email="user.one@tcgdigital.com")],
    )
    monkeypatch.setattr(meeting_router_module, "get_meeting_detail", AsyncMock(return_value=detail))
    path = f"/api/meetings/{MEETING_EXAMPLE['meeting_id']}"

    response = await client.get(path, headers=api_headers)
    old_route = await client.get(f"{path}/participants", headers=api_headers)

    assert response.status_code == 200
    body = response.json()["data"]
    assert body["participants"] == [{"name": "User One", "email": "user.one@tcgdigital.com"}]
    assert {"utterances", "minutes", "bot_state_changed_at", "ended_at"} <= body.keys()
    assert old_route.status_code == 404
