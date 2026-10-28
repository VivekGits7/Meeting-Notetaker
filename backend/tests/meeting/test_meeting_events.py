from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, Mock

import pytest
from pydantic import ValidationError

from app.config import Settings, settings
from app.error import ExternalServiceException
from app.meeting import calendar
from app.meeting import router as meeting_router_module
from app.meeting import service as meeting_service
from app.meeting.model import MeetingWatch
from app.microsoft import MeetingNotification
from app.microsoft.service import CalendarEvent

LINK = "https://teams.microsoft.com/l/meetup-join/19%3ameeting_NjQ1%40thread.v2/0?context=%7b%22Tid%22%3a%22t1%22%2c%22Oid%22%3a%22organizer-id%22%7d"


def watch(**overrides) -> MeetingWatch:
    fields = {
        "meeting_watch_id": "watch-1",
        "link_token": "meeting_NjQ1",
        "meeting_url": LINK,
        "title": "Daily standup",
        "organizer_id": "organizer-id",
        "recipient_email": "user.two@tcgdigital.com",
        "recipient_user_id": "inviter-id",
        "subscription_id": "sub-1",
        "subscription_expires_at": datetime.now(timezone.utc) + timedelta(days=2),
        "last_used_at": datetime.now(timezone.utc),
    }
    fields.update(overrides)
    item = MeetingWatch(**fields)
    for method in ("touch", "clear_subscription", "set_subscription", "set_recipient_user_id", "delete"):
        setattr(item, method, AsyncMock())
    return item


def roster(*joined, event_type="rosterUpdated"):
    return MeetingNotification("sub-1", None, event_type, tuple(joined))


@pytest.fixture
def events(monkeypatch):
    current = watch()
    send = AsyncMock()
    monkeypatch.setattr(MeetingWatch, "find_by_subscription_id", AsyncMock(return_value=current))
    monkeypatch.setattr(meeting_service, "send_bot_now", send)
    monkeypatch.setattr(settings, "TEAMS_MEETING_JOIN_TRIGGER", "organizer_or_inviter")
    return current, send


@pytest.mark.parametrize("joined", ["organizer-id", "inviter-id"])
async def test_organizer_or_inviter_joining_sends_the_bot(events, joined):
    current, send = events

    await meeting_service._apply_meeting_notification(roster("someone-else", joined))

    send.assert_awaited_once()
    assert send.await_args.args[:3] == ("Daily standup", LINK, "user.two@tcgdigital.com")
    current.touch.assert_awaited_once()


async def test_other_people_joining_do_not_send_the_bot(events):
    _, send = events

    await meeting_service._apply_meeting_notification(roster("someone-else"))
    await meeting_service._apply_meeting_notification(roster(event_type="callStarted"))
    await meeting_service._apply_meeting_notification(roster("organizer-id", event_type="callEnded"))

    send.assert_not_awaited()


async def test_anyone_trigger_joins_when_the_call_starts(events, monkeypatch):
    _, send = events
    monkeypatch.setattr(settings, "TEAMS_MEETING_JOIN_TRIGGER", "anyone")

    await meeting_service._apply_meeting_notification(roster(event_type="callStarted"))

    send.assert_awaited_once()


async def test_removed_subscription_is_cleared_for_the_next_pass(events):
    current, send = events

    await meeting_service._apply_meeting_notification(MeetingNotification("sub-1", "subscriptionRemoved", None, ()))

    current.clear_subscription.assert_awaited_once()
    send.assert_not_awaited()


async def test_reauthorization_renews_the_subscription(events, monkeypatch):
    current, _ = events
    expires_at = datetime.now(timezone.utc) + timedelta(days=3)
    monkeypatch.setattr(meeting_service, "renew_meeting_subscription", AsyncMock(return_value=expires_at))

    await meeting_service._apply_meeting_notification(MeetingNotification("sub-1", "reauthorizationRequired", None, ()))

    current.set_subscription.assert_awaited_once_with("sub-1", expires_at)


async def test_event_for_unknown_subscription_is_ignored(events, monkeypatch):
    _, send = events
    monkeypatch.setattr(MeetingWatch, "find_by_subscription_id", AsyncMock(return_value=None))

    await meeting_service._apply_meeting_notification(roster("organizer-id"))

    send.assert_not_awaited()


async def test_encrypted_events_with_bad_tokens_are_ignored(monkeypatch):
    parse = Mock()
    monkeypatch.setattr(meeting_service, "verify_validation_tokens", AsyncMock(return_value=False))
    monkeypatch.setattr(meeting_service, "parse_meeting_notifications", parse)

    await meeting_service.handle_meeting_events({"value": [{"encryptedContent": {}}], "validationTokens": ["x"]})

    parse.assert_not_called()


@pytest.fixture
def upkeep(monkeypatch):
    monkeypatch.setattr(calendar, "_subscriptions_paused_until", {"at": 0.0})
    monkeypatch.setattr(MeetingWatch, "list_idle", AsyncMock(return_value=[]))
    monkeypatch.setattr(MeetingWatch, "list_due", AsyncMock(return_value=[]))
    create = AsyncMock(return_value=("sub-new", datetime.now(timezone.utc) + timedelta(days=3)))
    monkeypatch.setattr(calendar, "create_meeting_subscription", create)
    monkeypatch.setattr(calendar, "renew_meeting_subscription", AsyncMock(return_value=None))
    monkeypatch.setattr(calendar, "delete_meeting_subscription", AsyncMock())
    monkeypatch.setattr(calendar, "find_user_id", AsyncMock(return_value="INVITER-ID"))
    return create


async def test_new_watch_gets_a_subscription_and_the_inviter_id(upkeep):
    fresh = watch(subscription_id=None, subscription_expires_at=None, recipient_user_id=None)
    MeetingWatch.list_due.return_value = [fresh]

    await calendar.maintain_meeting_watches()

    fresh.set_recipient_user_id.assert_awaited_once_with("inviter-id")
    upkeep.assert_awaited_once_with(LINK)
    fresh.set_subscription.assert_awaited_once()
    assert fresh.set_subscription.await_args.args[0] == "sub-new"


async def test_expiring_subscription_is_renewed_in_place(upkeep):
    expiring = watch()
    expires_at = datetime.now(timezone.utc) + timedelta(days=3)
    calendar.renew_meeting_subscription.return_value = expires_at
    MeetingWatch.list_due.return_value = [expiring]

    await calendar.maintain_meeting_watches()

    expiring.set_subscription.assert_awaited_once_with("sub-1", expires_at)
    upkeep.assert_not_awaited()


async def test_idle_watch_is_removed_with_its_subscription(upkeep):
    idle = watch()
    MeetingWatch.list_idle.return_value = [idle]

    await calendar.maintain_meeting_watches()

    calendar.delete_meeting_subscription.assert_awaited_once_with("sub-1")
    idle.delete.assert_awaited_once()


async def test_permission_error_pauses_new_subscriptions(upkeep):
    upkeep.side_effect = ExternalServiceException("Teams meeting subscription failed with HTTP 403")
    MeetingWatch.list_due.return_value = [watch(subscription_id=None), watch(subscription_id=None)]

    await calendar.maintain_meeting_watches()
    await calendar.maintain_meeting_watches()

    assert upkeep.await_count == 1


async def test_calendar_event_is_watched_with_its_organizer_and_inviter(monkeypatch):
    upsert = AsyncMock()
    monkeypatch.setattr(MeetingWatch, "upsert", upsert)
    monkeypatch.setattr(
        calendar.Meeting, "find_by_calendar_event_id",
        AsyncMock(return_value=type("Row", (), {"recipient_email": "user.two@tcgdigital.com"})()),
    )
    start = datetime.now(timezone.utc)
    event = CalendarEvent("event-1", "Daily standup", LINK, start, start + timedelta(minutes=30), "user.one@tcgdigital.com")

    await calendar._watch_event(event)

    upsert.assert_awaited_once_with("meeting_NjQ1", LINK, "Daily standup", "organizer-id", "user.two@tcgdigital.com")


async def test_meeting_events_webhook_is_off_until_enabled(client, monkeypatch):
    monkeypatch.setattr(settings, "TEAMS_MEETING_EVENTS_ENABLED", False)

    response = await client.post("/api/webhooks/teams-meetings", json={"value": []})

    assert response.status_code == 404


async def test_meeting_events_webhook_echoes_the_validation_token(client, monkeypatch):
    monkeypatch.setattr(settings, "TEAMS_MEETING_EVENTS_ENABLED", True)

    response = await client.post("/api/webhooks/teams-meetings?validationToken=Validation%3A%20abc", content=b"")

    assert response.status_code == 200
    assert response.text == "Validation: abc"
    assert response.headers["content-type"].startswith("text/plain")


async def test_meeting_events_webhook_accepts_and_handles_later(client, monkeypatch):
    monkeypatch.setattr(settings, "TEAMS_MEETING_EVENTS_ENABLED", True)
    handle = AsyncMock()
    monkeypatch.setattr(meeting_router_module, "handle_meeting_events", handle)

    response = await client.post("/api/webhooks/teams-meetings", json={"value": [{"subscriptionId": "sub-1"}]})

    assert response.status_code == 202
    handle.assert_awaited_once_with({"value": [{"subscriptionId": "sub-1"}]})


async def test_meeting_events_webhook_refuses_non_json(client, monkeypatch):
    monkeypatch.setattr(settings, "TEAMS_MEETING_EVENTS_ENABLED", True)

    response = await client.post("/api/webhooks/teams-meetings", content=b"not json")

    assert response.status_code == 400


def test_meeting_events_need_a_public_url_and_a_client_state():
    with pytest.raises(ValidationError, match="TEAMS_MEETING_EVENTS_ENABLED"):
        Settings(TEAMS_MEETING_EVENTS_ENABLED=True, TEAMS_MEETING_EVENTS_NOTIFICATION_URL="", TEAMS_MEETING_EVENTS_CLIENT_STATE="")

    Settings(
        TEAMS_MEETING_EVENTS_ENABLED=True,
        TEAMS_MEETING_EVENTS_NOTIFICATION_URL="https://example.ngrok-free.app/api/webhooks/teams-meetings",
        TEAMS_MEETING_EVENTS_CLIENT_STATE="x" * 32,
    )
