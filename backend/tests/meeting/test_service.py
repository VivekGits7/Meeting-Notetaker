import uuid
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import BackgroundTasks

from app.attendee import AttendeeBot, AttendeeTrigger, AttendeeUtterance, AttendeeWebhookEnvelope
from app.error import (
    BOT_ALREADY_ADDED_MESSAGE,
    BotAlreadyAddedException,
    ConflictException,
    ExternalServiceException,
)
from app.meeting import service as meeting_service
from app.meeting.enums import EmailStatus, MeetingStatus, NoTranscriptReason
from app.meeting.model import Meeting, MeetingUtterance
from app.microsoft import EventAttendee, TeamsCallInvite
from app.mom import MeetingMinutes, Outcome

MINUTES = MeetingMinutes(
    summary="Sprint scope agreed.",
    outcomes=[Outcome(item="Share API contract", owner="Speaker One", due_date="Friday")],
    open_questions=[],
)


@pytest.fixture(autouse=True)
def fresh_invitee_cache(monkeypatch):
    monkeypatch.setattr(meeting_service, "_invitee_cache", {})


def make_meeting(**overrides) -> Meeting:
    fields = {
        "meeting_id": uuid.uuid4(),
        "title": "Sprint planning",
        "meeting_url": "https://meet.google.com/abc-defg-hij",
        "platform": "google_meet",
        "bot_id": "bot_1",
        "bot_state": "joined_recording",
        "status": MeetingStatus.IN_PROGRESS.value,
        "recipient_email": "user.one@tcgdigital.com",
        "email_status": EmailStatus.PENDING.value,
        "created_at": datetime.now(timezone.utc),
    }
    fields.update(overrides)
    meeting = Meeting(**fields)
    for method in (
        "set_bot",
        "update_progress",
        "mark_status",
        "save_minutes",
        "set_recipient_email",
        "set_email_result",
    ):
        setattr(meeting, method, AsyncMock())
    meeting.update_progress = AsyncMock(return_value=True)
    return meeting


def envelope(trigger: str, data: dict, meeting: Meeting) -> AttendeeWebhookEnvelope:
    return AttendeeWebhookEnvelope(
        idempotency_key=uuid.uuid4(),
        bot_id=meeting.bot_id,
        bot_metadata={"meeting_id": str(meeting.meeting_id)},
        trigger=trigger,
        data=data,
    )


UTTERANCE_DATA = {
    "speaker_name": "Speaker One",
    "speaker_uuid": "1",
    "speaker_is_host": True,
    "timestamp_ms": 1000,
    "duration_ms": 2000,
    "transcription": {"transcript": "Let's cook."},
}


async def test_duplicate_bot_marks_meeting_failed_with_reason(monkeypatch):
    meeting = make_meeting(bot_id=None)
    monkeypatch.setattr(meeting_service, "find_meeting_bot", AsyncMock(return_value=None))
    monkeypatch.setattr(meeting_service.Meeting, "create", AsyncMock(return_value=meeting))
    monkeypatch.setattr(meeting_service, "create_bot", AsyncMock(side_effect=BotAlreadyAddedException()))

    sent = await meeting_service.send_bot_now(
        meeting.title, meeting.meeting_url, "user.one@tcgdigital.com", "invite forwarded by user.one@tcgdigital.com"
    )

    assert sent is None
    meeting.mark_status.assert_awaited_once_with(MeetingStatus.FAILED, BOT_ALREADY_ADDED_MESSAGE)
    meeting.set_bot.assert_not_awaited()


async def test_old_bot_webhook_is_ignored_after_calendar_reschedule(monkeypatch):
    meeting = make_meeting(bot_id="bot-new", calendar_event_id="calendar-event")
    old_event = envelope(AttendeeTrigger.BOT_STATE_CHANGE.value, {}, meeting)
    old_event.bot_id = "bot-old"
    monkeypatch.setattr(
        meeting_service.Meeting, "find_by_id", AsyncMock(return_value=meeting)
    )

    result = await meeting_service._find_meeting_for_webhook(old_event)

    assert result is None


TRANSCRIPT_LINES = [
    SimpleNamespace(speaker_name="Speaker One", timestamp_ms=0, text="Ship it Friday."),
    SimpleNamespace(speaker_name="Speaker Two", timestamp_ms=31000, text="Agreed."),
]
MOM_MAILBOX = str(meeting_service.settings.TEAMS_CALENDAR_MAILBOX)


class TestDeliverMinutes:
    @pytest.fixture(autouse=True)
    def contacts(self, monkeypatch):
        monkeypatch.setattr(meeting_service, "find_user_name", AsyncMock(return_value="User One"))
        monkeypatch.setattr(meeting_service, "list_event_attendees", AsyncMock(return_value=[]))

    async def test_participants_show_invitees_console_user_and_speakers(self, monkeypatch):
        meeting = make_meeting(calendar_event_id="graph-event-1")
        monkeypatch.setattr(
            meeting_service,
            "list_event_attendees",
            AsyncMock(return_value=[EventAttendee("User Two", "user.two@tcgdigital.com")]),
        )
        send = AsyncMock()
        monkeypatch.setattr(meeting_service, "send_email", send)

        await meeting_service._deliver_minutes(meeting, MINUTES, TRANSCRIPT_LINES)

        html_body = send.await_args.args[2]
        assert ">User Two</td>" in html_body
        assert ">user.two@tcgdigital.com</td>" in html_body
        assert ">User One</td>" in html_body and ">user.one@tcgdigital.com</td>" in html_body
        assert ">Speaker One</td>" in html_body

    async def test_unreadable_invite_still_sends_the_minutes(self, monkeypatch):
        meeting = make_meeting(calendar_event_id="graph-event-1")
        monkeypatch.setattr(
            meeting_service, "list_event_attendees", AsyncMock(side_effect=ExternalServiceException())
        )
        send = AsyncMock()
        monkeypatch.setattr(meeting_service, "send_email", send)

        await meeting_service._deliver_minutes(meeting, MINUTES, TRANSCRIPT_LINES)

        assert ">user.one@tcgdigital.com</td>" in send.await_args.args[2]
        meeting.set_email_result.assert_awaited_once_with(EmailStatus.SENT, "user.one@tcgdigital.com")

    async def test_minutes_and_transcript_go_to_the_tcg_person(self, monkeypatch):
        send = AsyncMock()
        monkeypatch.setattr(meeting_service, "send_email", send)
        meeting = make_meeting()

        await meeting_service._deliver_minutes(meeting, MINUTES, TRANSCRIPT_LINES)

        to_email, subject, html_body, attachments = send.await_args.args
        assert to_email == "user.one@tcgdigital.com"
        assert subject == "Meeting minutes: Sprint planning"
        assert "Share API contract" in html_body
        [(file_name, transcript)] = attachments.items()
        assert file_name.startswith("Sprint planning transcript") and file_name.endswith(".txt")
        assert "Speaker One\n[00:00:00] Ship it Friday." in transcript
        assert "Speaker Two\n[00:00:31] Agreed." in transcript
        meeting.set_email_result.assert_awaited_once_with(EmailStatus.SENT, "user.one@tcgdigital.com")

    async def test_calendar_inviter_is_rechecked_before_email(self, monkeypatch):
        meeting = make_meeting(recipient_email=None, calendar_event_id="graph-event-1")
        monkeypatch.setattr(
            meeting_service, "find_invitation_sender", AsyncMock(return_value="inviter@tcgdigital.com")
        )
        send = AsyncMock()
        monkeypatch.setattr(meeting_service, "send_email", send)

        await meeting_service._deliver_minutes(meeting, MINUTES, TRANSCRIPT_LINES)

        meeting.set_recipient_email.assert_awaited_once_with("inviter@tcgdigital.com")
        assert send.await_args.args[0] == "inviter@tcgdigital.com"
        meeting.set_email_result.assert_awaited_once_with(EmailStatus.SENT, "inviter@tcgdigital.com")

    async def test_outside_calendar_inviter_sends_backup_to_mom(self, monkeypatch):
        meeting = make_meeting(recipient_email=None, calendar_event_id="graph-event-1")
        monkeypatch.setattr(
            meeting_service, "find_invitation_sender", AsyncMock(return_value="client@partner.com")
        )
        send = AsyncMock()
        monkeypatch.setattr(meeting_service, "send_email", send)

        await meeting_service._deliver_minutes(meeting, MINUTES, TRANSCRIPT_LINES)

        meeting.set_recipient_email.assert_not_awaited()
        assert send.await_args.args[0] == MOM_MAILBOX
        meeting.set_email_result.assert_awaited_once_with(EmailStatus.SENT_TO_FALLBACK, MOM_MAILBOX)

    async def test_unknown_inviter_sends_backup_to_mom(self, monkeypatch):
        meeting = make_meeting(recipient_email=None, calendar_event_id="graph-event-1")
        monkeypatch.setattr(
            meeting_service, "find_invitation_sender", AsyncMock(side_effect=ExternalServiceException())
        )
        send = AsyncMock()
        monkeypatch.setattr(meeting_service, "send_email", send)

        await meeting_service._deliver_minutes(meeting, MINUTES, TRANSCRIPT_LINES)

        assert send.await_args.args[0] == MOM_MAILBOX
        meeting.set_email_result.assert_awaited_once_with(EmailStatus.SENT_TO_FALLBACK, MOM_MAILBOX)

    @pytest.mark.parametrize("recipient", ["user.one@gmail.com", "user.one@tcg.com", None])
    async def test_outside_or_missing_recipient_never_gets_the_minutes(self, monkeypatch, recipient):
        send = AsyncMock()
        monkeypatch.setattr(meeting_service, "send_email", send)
        meeting = make_meeting(recipient_email=recipient)

        await meeting_service._deliver_minutes(meeting, MINUTES, TRANSCRIPT_LINES)

        assert [call.args[0] for call in send.await_args_list] == [MOM_MAILBOX]
        meeting.set_email_result.assert_awaited_once_with(EmailStatus.SENT_TO_FALLBACK, MOM_MAILBOX)

    async def test_send_failure_does_not_send_elsewhere(self, monkeypatch):
        send = AsyncMock(side_effect=ExternalServiceException())
        monkeypatch.setattr(meeting_service, "send_email", send)
        meeting = make_meeting()

        await meeting_service._deliver_minutes(meeting, MINUTES, TRANSCRIPT_LINES)

        assert [call.args[0] for call in send.await_args_list] == ["user.one@tcgdigital.com"]
        meeting.set_email_result.assert_awaited_once_with(EmailStatus.FAILED, None)

    async def test_microsoft_provider_sends_through_the_notetaker_mailbox(self, monkeypatch):
        monkeypatch.setattr(meeting_service.settings, "EMAIL_PROVIDER", "microsoft")
        ses, graph = AsyncMock(), AsyncMock()
        monkeypatch.setattr(meeting_service, "send_email", ses)
        monkeypatch.setattr(meeting_service, "send_email_from_mailbox", graph)

        await meeting_service._deliver_minutes(make_meeting(), MINUTES, TRANSCRIPT_LINES)

        ses.assert_not_awaited()
        assert graph.await_args.args[0] == "user.one@tcgdigital.com"


class TestStateChange:
    async def test_ended_claims_and_schedules_finalize(self, monkeypatch):
        claim = AsyncMock(return_value=True)
        monkeypatch.setattr(meeting_service.Meeting, "claim_for_processing", claim)
        tasks = BackgroundTasks()
        meeting = make_meeting()

        await meeting_service._apply_state_change(
            meeting, {"old_state": "post_processing", "new_state": "ended"}, tasks
        )

        claim.assert_awaited_once_with(meeting.meeting_id)
        assert len(tasks.tasks) == 1
        assert tasks.tasks[0].func is meeting_service.finalize_meeting

    async def test_second_ended_event_does_not_schedule_again(self, monkeypatch):
        monkeypatch.setattr(
            meeting_service.Meeting,
            "claim_for_processing",
            AsyncMock(return_value=False),
        )
        tasks = BackgroundTasks()

        await meeting_service._apply_state_change(
            make_meeting(), {"new_state": "ended"}, tasks
        )

        assert tasks.tasks == []

    async def test_joined_updates_progress_only(self, monkeypatch):
        claim = AsyncMock()
        monkeypatch.setattr(meeting_service.Meeting, "claim_for_processing", claim)
        tasks = BackgroundTasks()
        meeting = make_meeting(status=MeetingStatus.JOINING.value)

        await meeting_service._apply_state_change(
            meeting, {"old_state": "joining", "new_state": "joined_recording"}, tasks
        )

        meeting.update_progress.assert_awaited_once_with(
            "joined_recording", MeetingStatus.IN_PROGRESS, None
        )
        claim.assert_not_awaited()
        assert tasks.tasks == []

    async def test_event_time_is_passed_to_progress(self, monkeypatch):
        monkeypatch.setattr(meeting_service.Meeting, "claim_for_processing", AsyncMock())
        meeting = make_meeting()

        await meeting_service._apply_state_change(
            meeting,
            {"new_state": "joined_recording", "created_at": "2026-10-13T10:28:30.572634+00:00"},
            BackgroundTasks(),
        )

        assert meeting.update_progress.await_args.args[2] == datetime(
            2026, 10, 13, 10, 28, 30, 572634, tzinfo=timezone.utc
        )

    async def test_stale_ended_event_does_not_finalize(self, monkeypatch):
        claim = AsyncMock(return_value=True)
        monkeypatch.setattr(meeting_service.Meeting, "claim_for_processing", claim)
        tasks = BackgroundTasks()
        meeting = make_meeting()
        meeting.update_progress = AsyncMock(return_value=False)

        await meeting_service._apply_state_change(
            meeting,
            {"new_state": "ended", "created_at": "2026-10-13T10:00:00+00:00"},
            tasks,
        )

        claim.assert_not_awaited()
        assert tasks.tasks == []


class TestLeave:
    @pytest.mark.parametrize("bot_state", ["leaving", "post_processing", "ended", "fatal_error"])
    async def test_rejects_bot_that_already_left(self, monkeypatch, bot_state):
        monkeypatch.setattr(
            meeting_service.Meeting,
            "find_by_id",
            AsyncMock(return_value=make_meeting(bot_state=bot_state)),
        )
        leave = AsyncMock()
        monkeypatch.setattr(meeting_service, "leave_bot", leave)

        with pytest.raises(ConflictException):
            await meeting_service.request_bot_leave(str(uuid.uuid4()))

        leave.assert_not_awaited()


class TestWebhookHandler:
    async def test_duplicate_delivery_is_ignored(self, monkeypatch):
        monkeypatch.setattr(
            meeting_service.AttendeeWebhookEvent,
            "record",
            AsyncMock(return_value=False),
        )
        find = AsyncMock()
        monkeypatch.setattr(meeting_service.Meeting, "find_by_id", find)

        await meeting_service.handle_attendee_webhook(
            envelope("transcript.update", UTTERANCE_DATA, make_meeting()),
            BackgroundTasks(),
        )

        find.assert_not_awaited()

    async def test_transcript_update_stores_utterance(self, monkeypatch):
        meeting = make_meeting()
        monkeypatch.setattr(
            meeting_service.AttendeeWebhookEvent, "record", AsyncMock(return_value=True)
        )
        monkeypatch.setattr(
            meeting_service.Meeting, "find_by_id", AsyncMock(return_value=meeting)
        )
        line_id = uuid.uuid4()
        upsert = AsyncMock(
            return_value=MeetingUtterance(
                meeting_utterance_id=line_id,
                speaker_name="Speaker One",
                speaker_is_host=True,
                timestamp_ms=1000,
                duration_ms=2000,
                text="Let's cook.",
            )
        )
        monkeypatch.setattr(meeting_service.MeetingUtterance, "upsert", upsert)
        publish = MagicMock()
        monkeypatch.setattr(meeting_service.live_transcript_hub, "publish", publish)

        await meeting_service.handle_attendee_webhook(
            envelope("transcript.update", UTTERANCE_DATA, meeting), BackgroundTasks()
        )

        stored: AttendeeUtterance = upsert.await_args.args[1]
        assert stored.speaker_name == "Speaker One"
        assert stored.text == "Let's cook."
        published_to, message = publish.call_args.args
        assert published_to == meeting.meeting_id
        assert message["type"] == "utterance"
        assert message["data"]["utterance_id"] == str(line_id)
        assert message["data"]["text"] == "Let's cook."

    async def test_live_lines_after_meeting_closed_are_skipped(self, monkeypatch):
        meeting = make_meeting(status=MeetingStatus.PROCESSING.value)
        monkeypatch.setattr(
            meeting_service.AttendeeWebhookEvent, "record", AsyncMock(return_value=True)
        )
        monkeypatch.setattr(
            meeting_service.Meeting, "find_by_id", AsyncMock(return_value=meeting)
        )
        upsert = AsyncMock()
        monkeypatch.setattr(meeting_service.MeetingUtterance, "upsert", upsert)

        await meeting_service.handle_attendee_webhook(
            envelope("transcript.update", UTTERANCE_DATA, meeting), BackgroundTasks()
        )

        upsert.assert_not_awaited()

    async def test_failure_forgets_delivery_so_retry_works(self, monkeypatch):
        meeting = make_meeting()
        monkeypatch.setattr(
            meeting_service.AttendeeWebhookEvent, "record", AsyncMock(return_value=True)
        )
        forget = AsyncMock()
        monkeypatch.setattr(meeting_service.AttendeeWebhookEvent, "forget", forget)
        monkeypatch.setattr(
            meeting_service.Meeting,
            "find_by_id",
            AsyncMock(side_effect=RuntimeError("db down")),
        )
        event = envelope("transcript.update", UTTERANCE_DATA, meeting)

        with pytest.raises(RuntimeError):
            await meeting_service.handle_attendee_webhook(event, BackgroundTasks())

        forget.assert_awaited_once_with(event.idempotency_key)


class TestFinalize:
    @pytest.mark.parametrize(
        ("transcription_state", "joined", "reason"),
        [
            ("complete", True, NoTranscriptReason.NO_WORDS),
            ("complete", False, NoTranscriptReason.NOBODY_JOINED),
            ("failed", True, NoTranscriptReason.TRANSCRIPTION_FAILED),
        ],
    )
    async def test_empty_transcript_marks_failed_with_reason(
        self, monkeypatch, transcription_state, joined, reason
    ):
        meeting = make_meeting()
        monkeypatch.setattr(
            meeting_service.Meeting, "find_by_id", AsyncMock(return_value=meeting)
        )
        monkeypatch.setattr(meeting_service, "_sync_final_transcript", AsyncMock())
        monkeypatch.setattr(
            meeting_service.MeetingUtterance,
            "list_by_meeting",
            AsyncMock(return_value=[]),
        )
        monkeypatch.setattr(
            meeting_service,
            "get_bot",
            AsyncMock(
                return_value=AttendeeBot(id="bot_1", transcription_state=transcription_state)
            ),
        )
        monkeypatch.setattr(
            meeting_service, "has_participants", AsyncMock(return_value=joined)
        )
        generate = AsyncMock()
        monkeypatch.setattr(meeting_service, "generate_minutes", generate)

        await meeting_service.finalize_meeting(str(meeting.meeting_id))

        meeting.mark_status.assert_awaited_once_with(MeetingStatus.FAILED, reason.value)
        generate.assert_not_awaited()

    async def test_empty_transcript_when_attendee_is_down(self, monkeypatch):
        monkeypatch.setattr(
            meeting_service,
            "get_bot",
            AsyncMock(side_effect=ExternalServiceException()),
        )

        reason = await meeting_service._no_transcript_reason(make_meeting())

        assert reason is NoTranscriptReason.UNKNOWN

    async def test_happy_path_saves_minutes_and_emails(self, monkeypatch):
        meeting = make_meeting()
        lines = [
            SimpleNamespace(
                speaker_name="Speaker One", timestamp_ms=0, text="Ship it Friday."
            )
        ]
        monkeypatch.setattr(
            meeting_service.Meeting, "find_by_id", AsyncMock(return_value=meeting)
        )
        monkeypatch.setattr(meeting_service, "_sync_final_transcript", AsyncMock())
        monkeypatch.setattr(
            meeting_service.MeetingUtterance,
            "list_by_meeting",
            AsyncMock(return_value=lines),
        )
        generate = AsyncMock(return_value=MINUTES)
        monkeypatch.setattr(meeting_service, "generate_minutes", generate)
        deliver = AsyncMock()
        monkeypatch.setattr(meeting_service, "_deliver_minutes", deliver)

        await meeting_service.finalize_meeting(str(meeting.meeting_id))

        assert generate.await_args.args == (
            "[00:00:00] Speaker One: Ship it Friday.",
        )
        meeting.save_minutes.assert_awaited_once_with(MINUTES.model_dump(mode="json"))
        meeting.mark_status.assert_awaited_once_with(MeetingStatus.COMPLETED)
        deliver.assert_awaited_once_with(meeting, MINUTES, lines)

    async def test_openai_failure_marks_failed(self, monkeypatch):
        meeting = make_meeting()
        lines = [SimpleNamespace(speaker_name="Speaker One", timestamp_ms=0, text="Hello")]
        monkeypatch.setattr(
            meeting_service.Meeting, "find_by_id", AsyncMock(return_value=meeting)
        )
        monkeypatch.setattr(meeting_service, "_sync_final_transcript", AsyncMock())
        monkeypatch.setattr(
            meeting_service.MeetingUtterance,
            "list_by_meeting",
            AsyncMock(return_value=lines),
        )
        monkeypatch.setattr(
            meeting_service,
            "generate_minutes",
            AsyncMock(side_effect=ExternalServiceException()),
        )

        await meeting_service.finalize_meeting(str(meeting.meeting_id))

        assert meeting.mark_status.await_args.args[0] == MeetingStatus.FAILED

    async def test_final_transcript_replaces_live_lines_without_empty_text(
        self, monkeypatch
    ):
        meeting = make_meeting()
        final = [
            AttendeeUtterance(**UTTERANCE_DATA),
            AttendeeUtterance(
                **{
                    **UTTERANCE_DATA,
                    "timestamp_ms": 5000,
                    "transcription": {"transcript": "  "},
                }
            ),
        ]
        monkeypatch.setattr(
            meeting_service,
            "get_bot",
            AsyncMock(
                return_value=AttendeeBot(id="bot_1", transcription_state="complete")
            ),
        )
        monkeypatch.setattr(
            meeting_service, "get_transcript", AsyncMock(return_value=final)
        )
        replace = AsyncMock()
        monkeypatch.setattr(meeting_service.MeetingUtterance, "replace_all", replace)

        await meeting_service._sync_final_transcript(meeting)

        assert [u.timestamp_ms for u in replace.await_args.args[1]] == [1000]

    async def test_final_transcript_failure_keeps_live_lines(self, monkeypatch):
        monkeypatch.setattr(
            meeting_service,
            "get_bot",
            AsyncMock(side_effect=ExternalServiceException()),
        )
        replace = AsyncMock()
        monkeypatch.setattr(meeting_service.MeetingUtterance, "replace_all", replace)

        await meeting_service._sync_final_transcript(make_meeting())

        replace.assert_not_awaited()


class TestLiveEvents:
    async def test_state_change_publishes_status_to_watchers(self, monkeypatch):
        meeting = make_meeting()
        monkeypatch.setattr(meeting_service.Meeting, "find_by_id", AsyncMock(return_value=meeting))
        monkeypatch.setattr(meeting_service.live_transcript_hub, "has_subscribers", MagicMock(return_value=True))
        publish = MagicMock()
        monkeypatch.setattr(meeting_service.live_transcript_hub, "publish", publish)

        await meeting_service._apply_state_change(
            meeting, {"old_state": "joining", "new_state": "joined_recording"}, BackgroundTasks()
        )

        message = publish.call_args.args[1]
        assert message["type"] == "status"
        assert message["data"]["meeting_id"] == str(meeting.meeting_id)

    async def test_no_watchers_means_no_extra_query(self, monkeypatch):
        find = AsyncMock()
        monkeypatch.setattr(meeting_service.Meeting, "find_by_id", find)

        await meeting_service._publish_status(uuid.uuid4())

        find.assert_not_awaited()

    async def test_status_publish_failure_is_swallowed(self, monkeypatch):
        monkeypatch.setattr(meeting_service.live_transcript_hub, "has_subscribers", MagicMock(return_value=True))
        monkeypatch.setattr(meeting_service.Meeting, "find_by_id", AsyncMock(side_effect=RuntimeError("db down")))

        await meeting_service._publish_status(uuid.uuid4())

    async def test_final_transcript_triggers_resync(self, monkeypatch):
        meeting = make_meeting()
        monkeypatch.setattr(
            meeting_service, "get_bot", AsyncMock(return_value=AttendeeBot(id="bot_1", transcription_state="complete"))
        )
        monkeypatch.setattr(
            meeting_service, "get_transcript", AsyncMock(return_value=[AttendeeUtterance(**UTTERANCE_DATA)])
        )
        monkeypatch.setattr(meeting_service.MeetingUtterance, "replace_all", AsyncMock())
        resync = MagicMock()
        monkeypatch.setattr(meeting_service.live_transcript_hub, "resync", resync)

        await meeting_service._sync_final_transcript(meeting)

        resync.assert_called_once_with(meeting.meeting_id)


class TestJoinFromTeamsCall:
    INVITE = TeamsCallInvite(
        call_id="call-123",
        meeting_url="https://teams.microsoft.com/l/meetup-join/19%3Ameeting_NjQ1%40thread.v2/0?context=%7B%7D",
        inviter_id="inviter-object-id",
    )

    @pytest.fixture
    def flow(self, monkeypatch):
        meeting = make_meeting(bot_id=None)
        mocks = SimpleNamespace(
            reject=AsyncMock(),
            email=AsyncMock(return_value="user.two@tcgdigital.com"),
            create=AsyncMock(return_value=meeting),
            bot=AsyncMock(return_value=SimpleNamespace(id="bot-9", state="joining")),
            meeting=meeting,
        )
        monkeypatch.setattr(meeting_service, "reject_teams_call", mocks.reject)
        monkeypatch.setattr(meeting_service, "find_user_email", mocks.email)
        monkeypatch.setattr(meeting_service.Meeting, "create", mocks.create)
        monkeypatch.setattr(meeting_service.Meeting, "list_by_link", AsyncMock(return_value=[]))
        monkeypatch.setattr(meeting_service, "create_bot", mocks.bot)
        return mocks

    async def test_invite_sends_the_bot_now_and_the_clicker_gets_the_mom(self, flow):
        await meeting_service.join_from_teams_call(self.INVITE)

        flow.reject.assert_awaited_once_with("call-123")
        title, url, platform, recipient, join_at = flow.create.await_args.args
        assert (url, platform.value, recipient, join_at) == (
            self.INVITE.meeting_url, "teams", "user.two@tcgdigital.com", None
        )
        payload = flow.bot.await_args.args[0]
        assert payload["meeting_url"] == self.INVITE.meeting_url and "join_at" not in payload
        flow.meeting.set_bot.assert_awaited_once_with("bot-9", "joining")

    async def test_outside_clicker_still_gets_a_bot_but_not_the_mom(self, flow):
        flow.email.return_value = "client@partner.com"

        await meeting_service.join_from_teams_call(self.INVITE)

        assert flow.create.await_args.args[3] is None
        flow.meeting.set_bot.assert_awaited_once()

    async def test_unknown_clicker_and_failed_decline_do_not_stop_the_bot(self, flow):
        flow.reject.side_effect = ExternalServiceException()
        flow.email.side_effect = ExternalServiceException()

        await meeting_service.join_from_teams_call(self.INVITE)

        assert flow.create.await_args.args[3] is None
        flow.meeting.set_bot.assert_awaited_once()

    async def test_bot_already_in_the_meeting_is_not_sent_twice(self, flow):
        flow.bot.side_effect = BotAlreadyAddedException()

        await meeting_service.join_from_teams_call(self.INVITE)

        flow.meeting.mark_status.assert_awaited_once_with(MeetingStatus.FAILED, BOT_ALREADY_ADDED_MESSAGE)
        flow.meeting.set_bot.assert_not_awaited()

    async def test_mom_goes_to_the_clicker_after_the_meeting(self, monkeypatch):
        send = AsyncMock()
        monkeypatch.setattr(meeting_service, "send_email", send)
        monkeypatch.setattr(meeting_service, "find_user_name", AsyncMock(return_value="User Two"))
        meeting = make_meeting(recipient_email="user.two@tcgdigital.com", calendar_event_id=None)

        await meeting_service._deliver_minutes(meeting, MINUTES, TRANSCRIPT_LINES)

        to_email, _, html_body, attachments = send.await_args.args
        assert to_email == "user.two@tcgdigital.com"
        assert ">User Two</td>" in html_body
        assert len(attachments) == 1
        meeting.set_email_result.assert_awaited_once_with(EmailStatus.SENT, "user.two@tcgdigital.com")


def deletable(**overrides) -> Meeting:
    meeting = make_meeting(**overrides)
    meeting.erase = AsyncMock(return_value=True)
    return meeting


@pytest.fixture
def attendee_delete(monkeypatch):
    mocks = {"bot": AsyncMock(), "data": AsyncMock(), "resync": MagicMock()}
    monkeypatch.setattr(meeting_service, "delete_scheduled_bot", mocks["bot"])
    monkeypatch.setattr(meeting_service, "delete_bot_data", mocks["data"])
    monkeypatch.setattr(meeting_service.live_transcript_hub, "resync", mocks["resync"])
    return mocks


@pytest.mark.parametrize(
    "bot_id, bot_state, status, cancels_bot, erases_data",
    [
        ("bot_1", "scheduled", MeetingStatus.SCHEDULED.value, True, False),
        ("bot_1", "ended", MeetingStatus.COMPLETED.value, False, True),
        ("bot_1", "fatal_error", MeetingStatus.FAILED.value, False, True),
        ("bot_1", "data_deleted", MeetingStatus.COMPLETED.value, False, False),
        (None, None, MeetingStatus.FAILED.value, False, False),
    ],
)
async def test_delete_meeting_removes_the_bot_then_the_meeting(
    monkeypatch, attendee_delete, bot_id, bot_state, status, cancels_bot, erases_data
):
    meeting = deletable(bot_id=bot_id, bot_state=bot_state, status=status)
    monkeypatch.setattr(Meeting, "find_by_id", AsyncMock(return_value=meeting))

    await meeting_service.delete_meeting(str(meeting.meeting_id), "user.one@tcgdigital.com")

    assert attendee_delete["bot"].await_count == int(cancels_bot)
    assert attendee_delete["data"].await_count == int(erases_data)
    meeting.erase.assert_awaited_once()
    attendee_delete["resync"].assert_called_once_with(meeting.meeting_id)


@pytest.mark.parametrize(
    "bot_state, status",
    [
        ("staged", MeetingStatus.SCHEDULED.value),
        ("joined_recording", MeetingStatus.IN_PROGRESS.value),
        ("leaving", MeetingStatus.IN_PROGRESS.value),
        ("ended", MeetingStatus.PROCESSING.value),
    ],
)
async def test_delete_meeting_refuses_while_the_bot_is_busy(monkeypatch, attendee_delete, bot_state, status):
    meeting = deletable(bot_state=bot_state, status=status)
    monkeypatch.setattr(Meeting, "find_by_id", AsyncMock(return_value=meeting))

    with pytest.raises(ConflictException):
        await meeting_service.delete_meeting(str(meeting.meeting_id), "user.one@tcgdigital.com")

    attendee_delete["bot"].assert_not_awaited()
    attendee_delete["data"].assert_not_awaited()
    meeting.erase.assert_not_awaited()


async def test_delete_meeting_keeps_the_meeting_when_attendee_fails(monkeypatch, attendee_delete):
    meeting = deletable(bot_state="scheduled", status=MeetingStatus.SCHEDULED.value)
    monkeypatch.setattr(Meeting, "find_by_id", AsyncMock(return_value=meeting))
    attendee_delete["bot"].side_effect = ExternalServiceException()

    with pytest.raises(ExternalServiceException):
        await meeting_service.delete_meeting(str(meeting.meeting_id), "user.one@tcgdigital.com")

    meeting.erase.assert_not_awaited()


async def test_delete_meeting_refuses_when_minutes_start_meanwhile(monkeypatch, attendee_delete):
    meeting = deletable(bot_state="ended", status=MeetingStatus.COMPLETED.value)
    meeting.erase = AsyncMock(return_value=False)
    monkeypatch.setattr(Meeting, "find_by_id", AsyncMock(return_value=meeting))

    with pytest.raises(ConflictException):
        await meeting_service.delete_meeting(str(meeting.meeting_id), "user.one@tcgdigital.com")


def spoken(*names: str) -> list[MeetingUtterance]:
    return [
        MeetingUtterance(
            meeting_utterance_id=uuid.uuid4(), speaker_name=name, speaker_is_host=False,
            timestamp_ms=index * 1000, duration_ms=500, text="Hello",
        )
        for index, name in enumerate(names)
    ]


@pytest.fixture
def detail_meeting(monkeypatch):
    meeting = make_meeting(calendar_event_id="event-1", recipient_email="user.one@tcgdigital.com")
    monkeypatch.setattr(Meeting, "find_by_id", AsyncMock(return_value=meeting))
    monkeypatch.setattr(MeetingUtterance, "list_by_meeting", AsyncMock(return_value=spoken("User Three", "User Two")))
    monkeypatch.setattr(meeting_service, "find_user_name", AsyncMock(return_value="User One"))
    return meeting


async def test_meeting_detail_carries_transcript_minutes_and_participants(monkeypatch, detail_meeting):
    monkeypatch.setattr(
        meeting_service,
        "list_event_attendees",
        AsyncMock(return_value=[
            EventAttendee(name="User Two", email="user.two@tcgdigital.com"),
            EventAttendee(name="MOM", email="MOM@tcgdigital.com"),
        ]),
    )

    detail = await meeting_service.get_meeting_detail(str(detail_meeting.meeting_id))

    assert [line.speaker_name for line in detail.utterances] == ["User Three", "User Two"]
    assert [(p.name, p.email) for p in detail.participants] == [
        ("User One", "user.one@tcgdigital.com"),
        ("User Three", None),
        ("User Two", "user.two@tcgdigital.com"),
    ]


async def test_meeting_detail_still_loads_when_graph_fails(monkeypatch, detail_meeting):
    detail_meeting.recipient_email = None
    monkeypatch.setattr(meeting_service, "list_event_attendees", AsyncMock(side_effect=ExternalServiceException()))

    detail = await meeting_service.get_meeting_detail(str(detail_meeting.meeting_id))

    assert [(p.name, p.email) for p in detail.participants] == [("User Three", None), ("User Two", None)]


async def test_polling_the_detail_reuses_the_invite_list(monkeypatch, detail_meeting):
    monkeypatch.setattr(meeting_service.settings, "MEETING_INVITEES_CACHE_SECONDS", 300)
    graph = AsyncMock(return_value=[EventAttendee(name="User Two", email="user.two@tcgdigital.com")])
    monkeypatch.setattr(meeting_service, "list_event_attendees", graph)

    for _ in range(3):
        await meeting_service.get_meeting_detail(str(detail_meeting.meeting_id))

    graph.assert_awaited_once_with("event-1")


async def test_minutes_email_always_reads_the_invite_fresh(monkeypatch, detail_meeting):
    monkeypatch.setattr(meeting_service.settings, "MEETING_INVITEES_CACHE_SECONDS", 300)
    graph = AsyncMock(return_value=[])
    monkeypatch.setattr(meeting_service, "list_event_attendees", graph)
    monkeypatch.setattr(meeting_service, "send_email", AsyncMock())

    await meeting_service.get_meeting_detail(str(detail_meeting.meeting_id))
    await meeting_service._deliver_minutes(detail_meeting, MINUTES, TRANSCRIPT_LINES)

    assert graph.await_count == 2


async def test_expired_invite_list_is_kept_when_graph_fails(monkeypatch, detail_meeting):
    monkeypatch.setattr(meeting_service.settings, "MEETING_INVITEES_CACHE_SECONDS", 0)
    graph = AsyncMock(side_effect=[[EventAttendee(name="User Two", email="user.two@tcgdigital.com")], ExternalServiceException()])
    monkeypatch.setattr(meeting_service, "list_event_attendees", graph)

    await meeting_service.get_meeting_detail(str(detail_meeting.meeting_id))
    detail = await meeting_service.get_meeting_detail(str(detail_meeting.meeting_id))

    assert graph.await_count == 2
    assert ("User Two", "user.two@tcgdigital.com") in [(p.name, p.email) for p in detail.participants]
