import uuid
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from app.meeting import calendar
from app.meeting import service as meeting_service
from app.meeting.enums import InviteOutcome, MeetingStatus
from app.meeting.model import Meeting
from app.meeting.utils import meeting_link_token, teams_organizer_id
from app.microsoft import service as microsoft_service
from app.microsoft.service import InviteMessage, list_recent_invites, parse_invite_message

LINK = "https://teams.microsoft.com/l/meetup-join/19%3ameeting_NjQ1ZTA5%40thread.v2/0?context=%7b%22Tid%22%3a%22t1%22%2c%22Oid%22%3a%22ORGANIZER-ID%22%7d"
OTHER_LINK = "https://teams.microsoft.com/l/meetup-join/19%3ameeting_OTk5OTk5%40thread.v2/0?context=%7b%7d"
NOW = datetime.now(timezone.utc)


def graph_message(**overrides):
    message = {
        "id": "message-1",
        "@odata.type": "#microsoft.graph.eventMessageRequest",
        "receivedDateTime": "2026-10-28T12:44:30Z",
        "subject": "FW: Daily standup",
        "meetingRequestType": "fullUpdate",
        "sender": {"emailAddress": {"address": "User.Two@tcgdigital.com"}},
        "from": {"emailAddress": {"address": "user.one@tcgdigital.com"}},
        "previousStartDateTime": None,
        "event": {
            "id": "event-1",
            "subject": "Daily standup",
            "type": "singleInstance",
            "isCancelled": False,
            "start": {"dateTime": "2026-10-28T10:00:00.0000000", "timeZone": "UTC"},
            "end": {"dateTime": "2026-10-28T10:30:00.0000000", "timeZone": "UTC"},
            "onlineMeeting": {"joinUrl": LINK},
        },
    }
    message.update(overrides)
    return message


def forwarded(**overrides):
    fields = {
        "message_id": "message-1",
        "sender_email": "user.two@tcgdigital.com",
        "event_id": "event-1",
        "title": "Daily standup",
        "meeting_url": LINK,
        "start_at": NOW - timedelta(hours=3),
        "end_at": NOW - timedelta(hours=2, minutes=30),
        "received_at": NOW,
        "is_series": False,
        "is_rescheduled": False,
        "is_update_only": False,
    }
    fields.update(overrides)
    return InviteMessage(**fields)


def stored_meeting(**overrides):
    fields = {
        "meeting_id": uuid.uuid4(),
        "meeting_url": LINK,
        "bot_id": "bot-1",
        "bot_state": "ended",
        "status": MeetingStatus.COMPLETED.value,
        "join_at": NOW - timedelta(hours=3),
        "created_at": NOW - timedelta(days=1),
    }
    fields.update(overrides)
    return Meeting(**fields)


def test_forward_is_read_with_the_forwarder_as_sender():
    invite = parse_invite_message(graph_message())

    assert invite.sender_email == "user.two@tcgdigital.com"
    assert (invite.event_id, invite.title, invite.meeting_url) == ("event-1", "Daily standup", LINK)
    assert invite.start_at == datetime(2026, 10, 28, 10, 0, tzinfo=timezone.utc)
    assert not invite.is_series and not invite.is_rescheduled


def test_series_and_moved_invites_are_flagged():
    series = graph_message(event={**graph_message()["event"], "type": "seriesMaster"})
    moved = graph_message(previousStartDateTime={"dateTime": "2026-10-27T10:00:00.0000000", "timeZone": "UTC"})

    assert parse_invite_message(series).is_series
    assert parse_invite_message(moved).is_rescheduled


def test_forward_is_not_an_organizer_update():
    forward = parse_invite_message(graph_message())
    edit = parse_invite_message(graph_message(subject="Daily standup"))
    new = parse_invite_message(graph_message(subject="Daily standup", meetingRequestType="newMeetingRequest"))

    assert forward.received_at == datetime(2026, 10, 28, 12, 44, 30, tzinfo=timezone.utc)
    assert not forward.is_update_only
    assert edit.is_update_only
    assert not new.is_update_only


def test_forward_with_the_same_start_is_not_a_move():
    forward = graph_message(previousStartDateTime={"dateTime": "2026-10-28T10:00:00.0000000", "timeZone": "UTC"})

    assert not parse_invite_message(forward).is_rescheduled


@pytest.mark.parametrize(
    "message",
    [
        graph_message(**{"@odata.type": "#microsoft.graph.eventMessageResponse"}),
        graph_message(**{"@odata.type": "#microsoft.graph.message"}),
        graph_message(event={**graph_message()["event"], "isCancelled": True}),
        graph_message(event={**graph_message()["event"], "onlineMeeting": None}),
    ],
)
def test_replies_cancellations_and_non_teams_invites_are_skipped(message):
    assert parse_invite_message(message) is None


async def test_recent_invites_reads_every_page(monkeypatch):
    pages = {
        "first": {"value": [graph_message()], "@odata.nextLink": "https://graph.microsoft.com/v1.0/next"},
        "next": {"value": [graph_message(id="message-2"), {"@odata.type": "#microsoft.graph.message", "id": "x"}]},
    }
    seen = []

    def respond(request):
        if request.url.path.endswith("/token"):
            return httpx.Response(200, json={"access_token": "token"})
        seen.append(request)
        return httpx.Response(200, json=pages["next" if request.url.path.endswith("/next") else "first"])

    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        microsoft_service.httpx, "AsyncClient",
        lambda **kwargs: real_client(transport=httpx.MockTransport(respond), **kwargs),
    )

    invites = await list_recent_invites(NOW - timedelta(minutes=10))

    assert [invite.message_id for invite in invites] == ["message-1", "message-2"]
    assert seen[0].url.path.endswith("/users/MOM@tcgdigital.com/messages")
    assert "receivedDateTime ge" in seen[0].url.params["$filter"]
    assert "previousStartDateTime" in seen[0].url.params["$select"]


def test_same_meeting_matches_across_link_encodings():
    built = "https://teams.microsoft.com/l/meetup-join/19%3Ameeting_NjQ1ZTA5%40thread.v2/0?context=%7B%7D"

    assert meeting_link_token(LINK) == meeting_link_token(built) == "meeting_NjQ1ZTA5"
    assert meeting_link_token(LINK) != meeting_link_token(OTHER_LINK)
    assert teams_organizer_id(LINK) == "organizer-id"
    assert teams_organizer_id("https://meet.google.com/abc-defg-hij") is None


@pytest.fixture
def flow(monkeypatch):
    mocks = SimpleNamespace(
        claim=AsyncMock(return_value=True),
        outcome=AsyncMock(),
        known=AsyncMock(return_value=[stored_meeting()]),
        calendar_row=AsyncMock(return_value=stored_meeting()),
        create=AsyncMock(return_value=stored_meeting(bot_id=None, status=MeetingStatus.JOINING.value)),
        bot=AsyncMock(return_value=SimpleNamespace(id="bot-2", state="joining")),
    )
    mocks.create.return_value.set_bot = AsyncMock()
    mocks.create.return_value.mark_status = AsyncMock()
    monkeypatch.setattr(calendar.MeetingInvite, "claim", mocks.claim)
    monkeypatch.setattr(calendar.MeetingInvite, "set_outcome", mocks.outcome)
    monkeypatch.setattr(Meeting, "list_by_link", mocks.known)
    monkeypatch.setattr(Meeting, "find_by_calendar_event_id", mocks.calendar_row)
    monkeypatch.setattr(Meeting, "create", mocks.create)
    monkeypatch.setattr(meeting_service, "create_bot", mocks.bot)
    return mocks


async def test_forward_after_everyone_left_sends_the_bot_back_now(flow):
    await calendar._handle_invite(forwarded())

    title, url, _, recipient, join_at = flow.create.await_args.args
    assert (title, url, recipient, join_at) == ("Daily standup", LINK, "user.two@tcgdigital.com", None)
    assert "join_at" not in flow.bot.await_args.args[0]
    flow.outcome.assert_awaited_once_with("message-1", InviteOutcome.BOT_SENT, flow.create.return_value.meeting_id)


async def test_forward_while_the_bot_is_still_there_does_nothing(flow):
    live = stored_meeting(bot_state="joined_recording", status=MeetingStatus.IN_PROGRESS.value)
    flow.known.return_value = [live]

    await calendar._handle_invite(forwarded())

    flow.create.assert_not_awaited()
    flow.outcome.assert_awaited_once_with("message-1", InviteOutcome.BOT_ALREADY_THERE, live.meeting_id)


async def test_bot_booked_for_later_today_holds_the_link(flow):
    later = stored_meeting(bot_state="scheduled", status=MeetingStatus.SCHEDULED.value, join_at=NOW.replace(hour=23, minute=59))
    flow.known.return_value = [later]

    await calendar._handle_invite(forwarded())

    flow.create.assert_not_awaited()
    assert flow.outcome.await_args.args[1] == InviteOutcome.BOT_ALREADY_THERE


async def test_bot_booked_for_another_day_does_not_block(flow):
    tomorrow = stored_meeting(bot_state="scheduled", status=MeetingStatus.SCHEDULED.value, join_at=NOW + timedelta(days=1, hours=1))
    stale = stored_meeting(bot_state="joining", status=MeetingStatus.JOINING.value, join_at=NOW - timedelta(days=2))
    flow.known.return_value = [tomorrow, stale]

    await calendar._handle_invite(forwarded())

    assert flow.outcome.await_args.args[1] == InviteOutcome.BOT_SENT


async def test_link_that_only_looks_similar_is_not_the_same_meeting(flow):
    flow.known.return_value = [stored_meeting(meeting_url=OTHER_LINK, bot_state="joined_recording", status=MeetingStatus.IN_PROGRESS.value)]

    await calendar._handle_invite(forwarded())

    assert flow.outcome.await_args.args[1] == InviteOutcome.BOT_SENT


async def test_outside_sender_cannot_call_the_bot(flow):
    await calendar._handle_invite(forwarded(sender_email="client@partner.com"))

    flow.create.assert_not_awaited()
    flow.outcome.assert_awaited_once_with("message-1", InviteOutcome.IGNORED_SENDER, None)


@pytest.mark.parametrize(
    "invite",
    [
        forwarded(start_at=NOW + timedelta(hours=2), end_at=NOW + timedelta(hours=3)),
        forwarded(is_rescheduled=True),
    ],
)
async def test_future_and_moved_meetings_are_left_to_the_calendar(flow, invite):
    await calendar._handle_invite(invite)

    flow.create.assert_not_awaited()
    assert flow.outcome.await_args.args[1] == InviteOutcome.LEFT_TO_CALENDAR


async def test_organizer_edit_after_the_meeting_does_not_call_the_bot(flow):
    await calendar._handle_invite(forwarded(is_update_only=True))

    flow.create.assert_not_awaited()
    assert flow.outcome.await_args.args[1] == InviteOutcome.LEFT_TO_CALENDAR


async def test_series_booked_in_the_same_pass_is_not_joined_now(flow):
    flow.known.return_value = [
        stored_meeting(bot_state="scheduled", status=MeetingStatus.SCHEDULED.value, join_at=NOW + timedelta(days=1), created_at=NOW + timedelta(seconds=30))
    ]

    await calendar._handle_invite(forwarded(is_series=True, start_at=NOW + timedelta(days=1)))

    flow.create.assert_not_awaited()
    assert flow.outcome.await_args.args[1] == InviteOutcome.LEFT_TO_CALENDAR


async def test_forward_waits_while_the_old_bot_is_still_leaving(flow):
    flow.known.return_value = [stored_meeting(bot_state="post_processing", status=MeetingStatus.IN_PROGRESS.value, join_at=NOW - timedelta(minutes=20))]

    await calendar._handle_invite(forwarded())

    flow.claim.assert_not_awaited()
    flow.create.assert_not_awaited()

    flow.known.return_value = [stored_meeting(join_at=NOW - timedelta(minutes=20))]

    await calendar._handle_invite(forwarded())

    assert flow.outcome.await_args.args[1] == InviteOutcome.BOT_SENT


async def test_new_series_is_booked_by_the_calendar_not_joined_now(flow):
    flow.known.return_value = []

    await calendar._handle_invite(forwarded(is_series=True, start_at=NOW - timedelta(days=30)))

    flow.create.assert_not_awaited()
    assert flow.outcome.await_args.args[1] == InviteOutcome.LEFT_TO_CALENDAR


async def test_known_series_forwarded_again_joins_now(flow):
    await calendar._handle_invite(forwarded(is_series=True, start_at=NOW - timedelta(days=30)))

    assert flow.outcome.await_args.args[1] == InviteOutcome.BOT_SENT


async def test_meeting_on_now_waits_for_the_calendar_to_book_it(flow):
    flow.calendar_row.return_value = None

    await calendar._handle_invite(forwarded(start_at=NOW - timedelta(minutes=5), end_at=NOW + timedelta(minutes=25)))

    flow.claim.assert_not_awaited()
    flow.create.assert_not_awaited()


async def test_each_invite_is_handled_once(flow):
    flow.claim.return_value = False

    await calendar._handle_invite(forwarded())

    flow.create.assert_not_awaited()
    flow.outcome.assert_not_awaited()


async def test_notetaker_mailbox_own_messages_are_ignored(flow):
    await calendar._handle_invite(forwarded(sender_email="mom@tcgdigital.com"))

    flow.claim.assert_not_awaited()


async def test_failed_bot_is_recorded(flow):
    flow.bot.side_effect = meeting_service.ExternalServiceException()

    await calendar._handle_invite(forwarded())

    flow.create.return_value.mark_status.assert_awaited_once()
    assert flow.outcome.await_args.args[1] == InviteOutcome.FAILED


async def test_one_bad_invite_does_not_stop_the_rest(monkeypatch):
    handled = []

    async def handle(invite):
        handled.append(invite.message_id)
        if invite.message_id == "message-1":
            raise RuntimeError("boom")

    monkeypatch.setattr(calendar, "list_recent_invites", AsyncMock(return_value=[forwarded(), replace(forwarded(), message_id="message-2")]))
    monkeypatch.setattr(calendar, "_handle_invite", handle)

    await calendar.process_forwarded_invites()

    assert handled == ["message-1", "message-2"]
