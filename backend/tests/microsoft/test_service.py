import base64
import json
from urllib.parse import quote

import httpx
import pytest

from app.error import ExternalServiceException
from app.microsoft import EventAttendee, list_event_attendees, send_email_from_mailbox
from app.microsoft import service as microsoft_service


@pytest.fixture
def graph(monkeypatch):
    def install(respond):
        real_client = httpx.AsyncClient
        monkeypatch.setattr(
            microsoft_service.httpx,
            "AsyncClient",
            lambda **kwargs: real_client(transport=httpx.MockTransport(respond), **kwargs),
        )
        monkeypatch.setattr(microsoft_service.settings, "MICROSOFT_TENANT_ID", "test-tenant")
        monkeypatch.setattr(microsoft_service.settings, "MICROSOFT_CLIENT_ID", "test-client")
        monkeypatch.setattr(microsoft_service.settings, "MICROSOFT_CLIENT_SECRET", "test-secret")

    return install


async def test_minutes_are_sent_from_the_notetaker_mailbox(graph):
    requests = []

    def respond(request):
        requests.append(request)
        if request.url.path.endswith("/token"):
            return httpx.Response(200, json={"access_token": "test-token"})
        return httpx.Response(202)

    graph(respond)

    await send_email_from_mailbox(
        "user.one@tcgdigital.com",
        "MOM: Sprint",
        "<p>Minutes</p>",
        {"Sprint transcript.txt": "[00:00:00] Speaker One: Ship it."},
    )

    sent = requests[1]
    body = json.loads(sent.content)
    mailbox = str(microsoft_service.settings.TEAMS_CALENDAR_MAILBOX)
    assert sent.method == "POST"
    assert sent.url.path == f"/v1.0/users/{mailbox}/sendMail"
    assert sent.headers["Authorization"] == "Bearer test-token"
    assert body["saveToSentItems"] is True
    assert body["message"]["subject"] == "MOM: Sprint"
    assert body["message"]["body"] == {"contentType": "HTML", "content": "<p>Minutes</p>"}
    assert body["message"]["toRecipients"] == [{"emailAddress": {"address": "user.one@tcgdigital.com"}}]
    [attachment] = body["message"]["attachments"]
    assert attachment["name"] == "Sprint transcript.txt"
    assert base64.b64decode(attachment["contentBytes"]).decode() == "[00:00:00] Speaker One: Ship it."


async def test_missing_mail_send_permission_raises(graph):
    def respond(request):
        if request.url.path.endswith("/token"):
            return httpx.Response(200, json={"access_token": "test-token"})
        return httpx.Response(403, json={"error": {"code": "ErrorAccessDenied"}})

    graph(respond)

    with pytest.raises(ExternalServiceException):
        await send_email_from_mailbox("user.one@tcgdigital.com", "MOM: Sprint", "<p>Minutes</p>")


async def test_failed_microsoft_sign_in_raises(graph):
    graph(lambda request: httpx.Response(401, json={"error": "invalid_client"}))

    with pytest.raises(ExternalServiceException):
        await send_email_from_mailbox("user.one@tcgdigital.com", "MOM: Sprint", "<p>Minutes</p>")


async def test_invite_attendees_skip_rooms_and_keep_the_organizer(graph):
    requests = []

    def respond(request):
        requests.append(request)
        if request.url.path.endswith("/token"):
            return httpx.Response(200, json={"access_token": "test-token"})
        return httpx.Response(200, json={
            "organizer": {"emailAddress": {"name": "User Two", "address": "user.two@tcgdigital.com"}},
            "attendees": [
                {"type": "required", "emailAddress": {"name": "User Three", "address": "user.three@tcgdigital.com"}},
                {"type": "resource", "emailAddress": {"name": "Room 4", "address": "room4@tcgdigital.com"}},
                {"type": "optional", "emailAddress": {"name": "No address"}},
            ],
        })

    graph(respond)

    attendees = await list_event_attendees("event/1=")

    mailbox = quote(str(microsoft_service.settings.TEAMS_CALENDAR_MAILBOX), safe="")
    assert requests[1].url.raw_path.decode().startswith(f"/v1.0/users/{mailbox}/events/event%2F1%3D")
    assert requests[1].headers["Prefer"] == 'IdType="ImmutableId"'
    assert attendees == [
        EventAttendee("User Two", "user.two@tcgdigital.com"),
        EventAttendee("User Three", "user.three@tcgdigital.com"),
    ]


async def test_missing_invite_raises(graph):
    def respond(request):
        if request.url.path.endswith("/token"):
            return httpx.Response(200, json={"access_token": "test-token"})
        return httpx.Response(404, json={"error": {"code": "ErrorItemNotFound"}})

    graph(respond)

    with pytest.raises(ExternalServiceException):
        await list_event_attendees("gone")
