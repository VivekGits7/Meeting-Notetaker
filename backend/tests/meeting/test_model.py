import pytest
from unittest.mock import AsyncMock, MagicMock
from datetime import datetime, timezone

from app.common import SortOrder
from app.meeting.enums import MeetingPlatform, MeetingSortBy, MeetingStatus
from app.meeting.model import Meeting


async def test_list_page_uses_bound_filters_and_counts_before_pagination(monkeypatch):
    from app.meeting import model

    count_query = AsyncMock(return_value={"total": 3})
    list_query = AsyncMock(return_value=[])
    monkeypatch.setattr(model, "execute_query_one", count_query)
    monkeypatch.setattr(model, "execute_query", list_query)

    meetings, total = await Meeting.list_page(
        "sprint' OR 1=1",
        MeetingStatus.JOINING,
        MeetingPlatform.GOOGLE_MEET,
        None,
        None,
        MeetingSortBy.TITLE,
        SortOrder.A_TO_Z,
        5,
        10,
    )

    assert meetings == []
    assert total == 3
    assert "sprint' OR 1=1" not in count_query.await_args.args[0]
    assert "title ILIKE $1" in count_query.await_args.args[0]
    assert "status = $2" in count_query.await_args.args[0]
    assert "platform = $3" in count_query.await_args.args[0]
    assert "status <> $4" in count_query.await_args.args[0]
    assert count_query.await_args.args[1:] == (
        "%sprint' OR 1=1%",
        "joining",
        "google_meet",
        "deleted",
    )
    assert "ORDER BY LOWER(title) ASC NULLS LAST, meeting_id" in list_query.await_args.args[0]
    assert "LIMIT $5 OFFSET $6" in list_query.await_args.args[0]
    assert list_query.await_args.args[1:] == (
        "%sprint' OR 1=1%",
        "joining",
        "google_meet",
        "deleted",
        5,
        10,
    )


async def test_update_progress_skips_older_state_change(monkeypatch):
    from datetime import datetime, timezone

    from app.meeting import model

    update = AsyncMock(return_value=None)
    monkeypatch.setattr(model, "execute_command_with_return", update)
    meeting = Meeting(meeting_id="m1", bot_state="ended")
    changed_at = datetime(2026, 10, 13, 10, 28, tzinfo=timezone.utc)

    applied = await meeting.update_progress("joined_recording", MeetingStatus.IN_PROGRESS, changed_at)

    assert applied is False
    assert meeting.bot_state == "ended"
    assert "bot_state_changed_at <= $8::timestamptz" in update.await_args.args[0]
    assert update.await_args.args[-1] == changed_at


async def test_schedule_page_filters_join_times_and_sorts_soonest_first(monkeypatch):
    from app.meeting import model

    count_query = AsyncMock(return_value={"total": 0})
    list_query = AsyncMock(return_value=[])
    monkeypatch.setattr(model, "execute_query_one", count_query)
    monkeypatch.setattr(model, "execute_query", list_query)
    start = datetime(2026, 10, 14, tzinfo=timezone.utc)
    end = datetime(2026, 11, 1, tzinfo=timezone.utc)

    await Meeting.list_page(
        None, MeetingStatus.SCHEDULED, None, start, end,
        MeetingSortBy.JOIN_AT, SortOrder.OLDEST, 100, 0,
    )

    assert "join_at >= $2" in count_query.await_args.args[0]
    assert "join_at < $3" in count_query.await_args.args[0]
    assert count_query.await_args.args[1:] == ("scheduled", start, end, "deleted")
    assert "ORDER BY join_at ASC NULLS LAST, meeting_id" in list_query.await_args.args[0]
    assert "calendar_event_id, calendar_end_at" in list_query.await_args.args[0]


async def test_set_bot_keeps_state_written_by_an_earlier_webhook(monkeypatch):
    from app.meeting import model

    update = AsyncMock(return_value={"bot_state": "joining"})
    monkeypatch.setattr(model, "execute_command_with_return", update)
    meeting = Meeting(meeting_id="m1")

    await meeting.set_bot("bot_1", "ready")

    assert meeting.bot_state == "joining"
    assert "CASE WHEN bot_state_changed_at IS NULL THEN $3" in update.await_args.args[0]


async def test_deleted_meetings_are_hidden_from_lookups(monkeypatch):
    from app.meeting import model

    query = AsyncMock(return_value=None)
    monkeypatch.setattr(model, "execute_query_one", query)

    await Meeting.find_by_id("3fa85f64-5717-4562-b3fc-2c963f66afa6")
    await Meeting.find_by_bot_id("bot_1")

    for call in query.await_args_list:
        assert "status <> $2" in call.args[0]
        assert call.args[-1] == MeetingStatus.DELETED.value


def fake_pool(monkeypatch, returned):
    from app.meeting import model

    conn = MagicMock()
    conn.fetchrow = AsyncMock(return_value=returned)
    conn.execute = AsyncMock()
    conn.transaction = MagicMock(return_value=AsyncContext())
    pool = MagicMock()
    pool.acquire = MagicMock(return_value=AsyncContext(conn))
    monkeypatch.setattr(model, "get_pool", lambda: pool)
    return conn


async def test_erasing_a_calendar_meeting_keeps_only_a_blank_marker(monkeypatch):
    conn = fake_pool(monkeypatch, {"meeting_id": "m1"})
    meeting = Meeting(meeting_id="m1", calendar_event_id="event-1", status=MeetingStatus.COMPLETED.value, minutes={"summary": "x"})

    assert await meeting.erase() is True

    sql = conn.fetchrow.await_args.args[0]
    for cleared in ("title = ''", "meeting_url = ''", "recipient_email = NULL", "email_sent_to = NULL", "minutes = NULL", "bot_id = NULL"):
        assert cleared in sql
    assert "status NOT IN ($2, $3)" in sql
    assert conn.fetchrow.await_args.args[2:] == (MeetingStatus.DELETED.value, MeetingStatus.PROCESSING.value)
    assert "DELETE FROM meeting_utterances" in conn.execute.await_args.args[0]
    assert (meeting.status, meeting.minutes) == (MeetingStatus.DELETED.value, None)


async def test_erasing_a_meeting_outside_the_calendar_deletes_the_row(monkeypatch):
    conn = fake_pool(monkeypatch, {"meeting_id": "m1"})
    meeting = Meeting(meeting_id="m1", calendar_event_id=None, status=MeetingStatus.COMPLETED.value)

    assert await meeting.erase() is True

    assert conn.fetchrow.await_args.args[0].startswith("DELETE FROM meetings WHERE meeting_id = $1 AND status <> $2")
    assert conn.fetchrow.await_args.args[2] == MeetingStatus.PROCESSING.value
    conn.execute.assert_not_awaited()


@pytest.mark.parametrize("calendar_event_id", ["event-1", None])
async def test_erase_leaves_a_meeting_whose_minutes_are_running(monkeypatch, calendar_event_id):
    conn = fake_pool(monkeypatch, None)
    meeting = Meeting(meeting_id="m1", calendar_event_id=calendar_event_id, status=MeetingStatus.PROCESSING.value)

    assert await meeting.erase() is False
    conn.execute.assert_not_awaited()
    assert meeting.status == MeetingStatus.PROCESSING.value


class AsyncContext:
    def __init__(self, value=None):
        self.value = value

    async def __aenter__(self):
        return self.value

    async def __aexit__(self, *exc):
        return False


def test_public_meeting_shows_when_the_bot_changed_state_and_left():
    joined = datetime(2026, 10, 28, 9, 0, 40, tzinfo=timezone.utc)
    left = datetime(2026, 10, 28, 9, 31, tzinfo=timezone.utc)
    meeting = Meeting(
        meeting_id="m1", status=MeetingStatus.COMPLETED.value, bot_state_changed_at=joined,
        ended_at=left, minutes={"summary": "x"}, created_at=joined,
    )

    data = meeting.to_public_dict()

    assert data["bot_state_changed_at"] == joined.isoformat()
    assert data["ended_at"] == left.isoformat()
    assert "minutes" not in data
