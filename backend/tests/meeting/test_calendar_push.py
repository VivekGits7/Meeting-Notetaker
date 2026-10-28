import json
import time
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import httpx
import pytest
from pydantic import ValidationError

from app.config import Settings, settings
from app.meeting import calendar
from app.microsoft import service as microsoft_service
from app.microsoft.service import (
    GraphSubscription,
    create_subscription,
    delete_subscription,
    list_subscriptions,
    renew_subscription,
)

URL = "https://example.ngrok-free.app/api/webhooks/teams-calendar"
SECRET = "calendar-push-client-state-long-enough-123"
NOW = datetime.now(timezone.utc)


@pytest.fixture(autouse=True)
def push(monkeypatch):
    monkeypatch.setattr(settings, "TEAMS_CALENDAR_PUSH_URL", URL)
    monkeypatch.setattr(settings, "TEAMS_CALENDAR_PUSH_CLIENT_STATE", SECRET)
    monkeypatch.setattr(settings, "TEAMS_CALENDAR_MAILBOX", "MOM@tcgdigital.com")
    monkeypatch.setattr(calendar, "_push_checked_at", {"at": None})
    calendar.calendar_wakeup.clear()
    yield
    calendar.calendar_wakeup.clear()


def subscription(resource, expires_in=timedelta(days=5), url=URL, subscription_id=None):
    return GraphSubscription(subscription_id or f"sub-{resource[-8:]}", resource, url, NOW + expires_in)


@pytest.fixture
def graph(monkeypatch):
    mocks = {
        "list": AsyncMock(return_value=[]),
        "create": AsyncMock(),
        "renew": AsyncMock(),
        "delete": AsyncMock(),
    }
    monkeypatch.setattr(calendar, "list_subscriptions", mocks["list"])
    monkeypatch.setattr(calendar, "create_subscription", mocks["create"])
    monkeypatch.setattr(calendar, "renew_subscription", mocks["renew"])
    monkeypatch.setattr(calendar, "delete_subscription", mocks["delete"])
    return mocks


def test_only_our_client_state_wakes_the_calendar_check():
    assert calendar.accept_calendar_notification({"value": [{"clientState": "guess"}, "junk"]}) is False
    assert not calendar.calendar_wakeup.is_set()

    assert calendar.accept_calendar_notification({"value": [{"clientState": SECRET}]}) is True
    assert calendar.calendar_wakeup.is_set()


def test_nothing_wakes_without_a_client_state(monkeypatch):
    monkeypatch.setattr(settings, "TEAMS_CALENDAR_PUSH_CLIENT_STATE", "")

    assert calendar.accept_calendar_notification({"value": [{"clientState": ""}]}) is False


async def test_mail_and_calendar_subscriptions_are_created_when_missing(graph):
    graph["list"].return_value = [subscription("users/MOM@tcgdigital.com/messages", url="https://somewhere-else.example/hook")]

    await calendar.maintain_calendar_push()

    created = {call.args[0]: call.args[1] for call in graph["create"].await_args_list}
    assert created == {
        "users/MOM@tcgdigital.com/messages": "created",
        "users/MOM@tcgdigital.com/events": "created,updated,deleted",
    }
    assert all(call.args[2:4] == (URL, SECRET) for call in graph["create"].await_args_list)


async def test_healthy_subscriptions_are_left_alone(graph):
    graph["list"].return_value = [
        subscription("Users/MOM@tcgdigital.com/Messages"),
        subscription("users/MOM@tcgdigital.com/events"),
    ]

    await calendar.maintain_calendar_push()

    graph["create"].assert_not_awaited()
    graph["renew"].assert_not_awaited()
    graph["delete"].assert_not_awaited()


async def test_expiring_subscription_is_renewed_and_a_vanished_one_recreated(graph):
    graph["list"].return_value = [
        subscription("users/MOM@tcgdigital.com/messages", expires_in=timedelta(hours=3)),
        subscription("users/MOM@tcgdigital.com/events", expires_in=timedelta(hours=3)),
    ]
    graph["renew"].side_effect = [subscription("users/MOM@tcgdigital.com/messages"), None]

    await calendar.maintain_calendar_push()

    assert graph["renew"].await_count == 2
    graph["create"].assert_awaited_once()
    assert graph["create"].await_args.args[0] == "users/MOM@tcgdigital.com/events"


async def test_duplicate_subscriptions_are_removed(graph):
    graph["list"].return_value = [
        subscription("users/MOM@tcgdigital.com/messages", subscription_id="keep"),
        subscription("users/MOM@tcgdigital.com/messages", subscription_id="extra"),
        subscription("users/MOM@tcgdigital.com/events"),
    ]

    await calendar.maintain_calendar_push()

    graph["delete"].assert_awaited_once_with("extra")
    graph["create"].assert_not_awaited()


async def test_subscriptions_are_checked_only_every_few_minutes(graph):
    await calendar.maintain_calendar_push()
    await calendar.maintain_calendar_push()

    graph["list"].assert_awaited_once()


async def test_change_notification_ends_the_wait_early(monkeypatch):
    monkeypatch.setattr(settings, "TEAMS_CALENDAR_POLL_SECONDS", 30)
    monkeypatch.setattr(settings, "TEAMS_CALENDAR_PUSH_SETTLE_SECONDS", 0)
    calendar.calendar_wakeup.set()

    started = time.monotonic()
    await calendar._wait_for_next_pass()

    assert time.monotonic() - started < 1


async def test_without_a_change_the_wait_lasts_the_poll_interval(monkeypatch):
    monkeypatch.setattr(settings, "TEAMS_CALENDAR_POLL_SECONDS", 0.2)

    started = time.monotonic()
    await calendar._wait_for_next_pass()

    assert time.monotonic() - started >= 0.2


def mock_graph(monkeypatch, respond):
    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        microsoft_service.httpx, "AsyncClient",
        lambda **kwargs: real_client(transport=httpx.MockTransport(respond), **kwargs),
    )


async def test_graph_subscription_calls(monkeypatch):
    sent = []

    def respond(request):
        if request.url.path.endswith("/token"):
            return httpx.Response(200, json={"access_token": "token"})
        sent.append(request)
        if request.method == "GET" and request.url.path.endswith("/subscriptions"):
            return httpx.Response(200, json={
                "value": [{"id": "s1", "resource": "users/x/messages", "notificationUrl": URL, "expirationDateTime": "2026-11-04T10:00:00Z"}],
                "@odata.nextLink": "https://graph.microsoft.com/v1.0/subscriptions?$skiptoken=2",
            } if "skiptoken" not in str(request.url) else {"value": []})
        if request.method == "POST":
            return httpx.Response(201, json={**json.loads(request.content), "id": "s2"})
        if request.method == "PATCH":
            return httpx.Response(404, json={})
        return httpx.Response(204)

    mock_graph(monkeypatch, respond)
    expires_at = datetime(2026, 11, 4, 10, 0, tzinfo=timezone.utc)

    listed = await list_subscriptions()
    created = await create_subscription("users/x/events", "created,updated,deleted", URL, SECRET, expires_at)
    renewed = await renew_subscription("gone", expires_at)
    await delete_subscription("s1")

    assert [s.subscription_id for s in listed] == ["s1"]
    assert listed[0].expires_at == expires_at
    body = json.loads(sent[2].content)
    assert (body["resource"], body["changeType"], body["clientState"]) == ("users/x/events", "created,updated,deleted", SECRET)
    assert created.subscription_id == "s2"
    assert renewed is None
    assert sent[-1].method == "DELETE"


async def test_calendar_webhook_is_off_until_enabled(client, monkeypatch):
    monkeypatch.setattr(settings, "TEAMS_CALENDAR_PUSH_ENABLED", False)

    response = await client.post("/api/webhooks/teams-calendar", json={"value": []})

    assert response.status_code == 404


async def test_calendar_webhook_echoes_the_validation_token(client, monkeypatch):
    monkeypatch.setattr(settings, "TEAMS_CALENDAR_PUSH_ENABLED", True)

    response = await client.post("/api/webhooks/teams-calendar?validationToken=Validation%3A%20abc", content=b"")

    assert response.status_code == 200
    assert response.text == "Validation: abc"
    assert response.headers["content-type"].startswith("text/plain")


async def test_calendar_webhook_wakes_the_check_only_for_our_notifications(client, monkeypatch):
    monkeypatch.setattr(settings, "TEAMS_CALENDAR_PUSH_ENABLED", True)

    wrong = await client.post("/api/webhooks/teams-calendar", json={"value": [{"clientState": "guess"}]})
    assert wrong.status_code == 202
    assert not calendar.calendar_wakeup.is_set()

    right = await client.post("/api/webhooks/teams-calendar", json={"value": [{"clientState": SECRET, "changeType": "created"}]})
    assert right.status_code == 202
    assert calendar.calendar_wakeup.is_set()


async def test_calendar_webhook_refuses_non_json(client, monkeypatch):
    monkeypatch.setattr(settings, "TEAMS_CALENDAR_PUSH_ENABLED", True)

    response = await client.post("/api/webhooks/teams-calendar", content=b"not json")

    assert response.status_code == 400


def test_calendar_push_needs_a_public_url_and_a_client_state():
    with pytest.raises(ValidationError, match="TEAMS_CALENDAR_PUSH_ENABLED"):
        Settings(TEAMS_CALENDAR_PUSH_ENABLED=True, TEAMS_CALENDAR_PUSH_URL="", TEAMS_CALENDAR_PUSH_CLIENT_STATE="")

    Settings(TEAMS_CALENDAR_PUSH_ENABLED=True, TEAMS_CALENDAR_PUSH_URL=URL, TEAMS_CALENDAR_PUSH_CLIENT_STATE=SECRET)
