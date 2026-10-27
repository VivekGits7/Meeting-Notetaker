import asyncio
import uuid
from datetime import datetime
from typing import List, Optional

from fastapi import BackgroundTasks

from app.attendee import (
    AttendeeBotState,
    AttendeeStateChange,
    AttendeeTranscriptionState,
    AttendeeTrigger,
    AttendeeUtterance,
    AttendeeWebhookEnvelope,
    build_bot_payload,
    create_bot,
    get_bot,
    get_transcript,
    has_participants,
    leave_bot,
)
from app.auth import find_user_name
from app.common import SortOrder
from app.config import settings
from app.error import (
    BotAlreadyAddedException,
    ConflictException,
    ExternalServiceException,
    NotFoundException,
    get_user_friendly_message,
)
from app.logger import get_logger
from app.mail import EmailProvider, is_allowed_recipient, send_email
from app.meeting.enums import (
    EmailStatus,
    MeetingPlatform,
    MeetingSortBy,
    MeetingStatus,
    NoTranscriptReason,
    UtteranceSource,
)
from app.meeting.model import AttendeeWebhookEvent, Meeting, MeetingUtterance
from app.meeting.schemas import (
    CreateMeetingRequest,
    LiveTranscriptData,
    MeetingData,
    MeetingDetailData,
    UtteranceData,
    WSStatusMessage,
    WSUtteranceMessage,
)
from app.meeting.utils import (
    build_participants,
    build_transcript_file,
    build_transcript_text,
    detect_platform,
    is_valid_uuid,
    live_transcript_hub,
    render_minutes_email,
)
from app.microsoft import (
    TeamsCallInvite,
    find_invitation_sender,
    find_user_email,
    list_event_attendees,
    reject_teams_call,
    send_email_from_mailbox,
)
from app.mom import MeetingMinutes, generate_minutes

logger = get_logger(__name__)

FINAL_BOT_STATES = {AttendeeBotState.ENDED.value, AttendeeBotState.FATAL_ERROR.value}
LEFT_BOT_STATES = FINAL_BOT_STATES | {
    AttendeeBotState.LEAVING.value,
    AttendeeBotState.POST_PROCESSING.value,
}
CLOSED_MEETING_STATUSES = {
    MeetingStatus.PROCESSING.value,
    MeetingStatus.COMPLETED.value,
}

BOT_STATE_TO_MEETING_STATUS = {
    AttendeeBotState.SCHEDULED.value: MeetingStatus.SCHEDULED,
    AttendeeBotState.STAGED.value: MeetingStatus.SCHEDULED,
    AttendeeBotState.READY.value: MeetingStatus.JOINING,
    AttendeeBotState.JOINING.value: MeetingStatus.JOINING,
    AttendeeBotState.WAITING_ROOM.value: MeetingStatus.JOINING,
    AttendeeBotState.JOINED_NOT_RECORDING.value: MeetingStatus.IN_PROGRESS,
    AttendeeBotState.JOINED_RECORDING.value: MeetingStatus.IN_PROGRESS,
    AttendeeBotState.JOINED_RECORDING_PAUSED.value: MeetingStatus.IN_PROGRESS,
    AttendeeBotState.JOINED_RECORDING_PERMISSION_DENIED.value: MeetingStatus.IN_PROGRESS,
}


async def list_meetings(
    search: Optional[str],
    status: Optional[MeetingStatus],
    platform: Optional[MeetingPlatform],
    join_from: Optional[datetime],
    join_until: Optional[datetime],
    sort_by: MeetingSortBy,
    sort_order: SortOrder,
    limit: int,
    offset: int,
) -> tuple[List[MeetingData], int]:
    meetings, total = await Meeting.list_page(
        search,
        status,
        platform,
        join_from,
        join_until,
        sort_by,
        sort_order,
        limit,
        offset,
    )
    return [MeetingData(**meeting.to_public_dict()) for meeting in meetings], total


async def create_meeting(
    data: CreateMeetingRequest, recipient_email: str
) -> MeetingData:
    meeting = await Meeting.create(
        data.title,
        data.meeting_url,
        detect_platform(data.meeting_url),
        recipient_email,
        data.join_at,
    )
    payload = build_bot_payload(str(meeting.meeting_id), data.meeting_url, data.join_at)
    try:
        bot = await create_bot(payload)
    except (BotAlreadyAddedException, ExternalServiceException) as e:
        await meeting.mark_status(MeetingStatus.FAILED, get_user_friendly_message(e))
        raise
    await meeting.set_bot(bot.id, bot.state)
    return MeetingData(**meeting.to_public_dict())


async def join_from_teams_call(invite: TeamsCallInvite) -> None:
    try:
        await reject_teams_call(invite.call_id)
    except ExternalServiceException as exc:
        logger.warning(f"Could not decline Teams call {invite.call_id}: {exc}")
    recipient = None
    if invite.inviter_id:
        try:
            email = await find_user_email(invite.inviter_id)
            recipient = email if is_allowed_recipient(email) else None
        except ExternalServiceException as exc:
            logger.warning(f"Could not identify who invited the notetaker on Teams call {invite.call_id}: {exc}")
    meeting = await Meeting.create(
        settings.TEAMS_CALL_MEETING_TITLE,
        invite.meeting_url,
        detect_platform(invite.meeting_url),
        recipient,
        None,
    )
    try:
        bot = await create_bot(build_bot_payload(str(meeting.meeting_id), invite.meeting_url, None))
    except BotAlreadyAddedException as exc:
        await meeting.mark_status(MeetingStatus.FAILED, exc.detail)
        logger.info(f"Notetaker is already in the meeting for Teams call {invite.call_id}")
        return
    except ExternalServiceException as exc:
        await meeting.mark_status(MeetingStatus.FAILED, get_user_friendly_message(exc))
        logger.error(f"Could not send the notetaker for Teams call {invite.call_id}: {exc}")
        return
    await meeting.set_bot(bot.id, bot.state)
    logger.info(f"Notetaker sent to meeting {meeting.meeting_id} from Teams call {invite.call_id}")


async def get_meeting_detail(meeting_id: str) -> MeetingDetailData:
    meeting = await _get_meeting_or_404(meeting_id)
    utterances = await MeetingUtterance.list_by_meeting(meeting.meeting_id)
    return MeetingDetailData(
        **meeting.to_public_dict(),
        utterances=[UtteranceData(**u.to_public_dict()) for u in utterances],
        minutes=MeetingMinutes.model_validate(meeting.minutes)
        if meeting.minutes
        else None,
    )


async def get_live_snapshot(meeting_id: str) -> LiveTranscriptData:
    meeting = await _get_meeting_or_404(meeting_id)
    utterances = await MeetingUtterance.list_by_meeting(meeting.meeting_id)
    return LiveTranscriptData(
        meeting=MeetingData(**meeting.to_public_dict()),
        utterances=[UtteranceData(**u.to_public_dict()) for u in utterances],
    )


async def request_bot_leave(meeting_id: str) -> MeetingData:
    meeting = await _get_meeting_or_404(meeting_id)
    if not meeting.bot_id or meeting.bot_state in LEFT_BOT_STATES:
        raise ConflictException("The bot is not in this meeting anymore")
    await leave_bot(meeting.bot_id)
    await meeting.update_progress(AttendeeBotState.LEAVING.value, None)
    await _publish_status(meeting.meeting_id)
    return MeetingData(**meeting.to_public_dict())


async def regenerate_minutes(
    meeting_id: str, background_tasks: BackgroundTasks
) -> MeetingData:
    meeting = await _get_meeting_or_404(meeting_id)
    if meeting.bot_state not in FINAL_BOT_STATES:
        raise ConflictException("Minutes can be generated only after the meeting ends")
    await meeting.mark_status(MeetingStatus.PROCESSING)
    await _publish_status(meeting.meeting_id)
    background_tasks.add_task(finalize_meeting, str(meeting.meeting_id))
    return MeetingData(**meeting.to_public_dict())


async def handle_attendee_webhook(
    envelope: AttendeeWebhookEnvelope, background_tasks: BackgroundTasks
) -> None:
    if not await AttendeeWebhookEvent.record(
        envelope.idempotency_key, envelope.bot_id, envelope.trigger
    ):
        return
    try:
        meeting = await _find_meeting_for_webhook(envelope)
        if meeting is None:
            logger.warning(
                f"Webhook {envelope.trigger} for unknown bot {envelope.bot_id}"
            )
            return
        if envelope.trigger == AttendeeTrigger.TRANSCRIPT_UPDATE.value:
            await _store_live_utterance(meeting, envelope.data)
        elif envelope.trigger == AttendeeTrigger.BOT_STATE_CHANGE.value:
            await _apply_state_change(meeting, envelope.data, background_tasks)
    except Exception:
        # Let Attendee's retry reprocess this delivery instead of dropping it as a duplicate.
        await AttendeeWebhookEvent.forget(envelope.idempotency_key)
        raise


async def finalize_meeting(meeting_id: str) -> None:
    meeting: Optional[Meeting] = None
    try:
        meeting = await Meeting.find_by_id(meeting_id)
        if meeting is None:
            return

        await _sync_final_transcript(meeting)
        utterances = await MeetingUtterance.list_by_meeting(meeting.meeting_id)
        if not utterances:
            reason = await _no_transcript_reason(meeting)
            logger.warning(f"No transcript for meeting {meeting_id}: {reason.name}")
            await meeting.mark_status(MeetingStatus.FAILED, reason.value)
            await _publish_status(meeting.meeting_id)
            return

        minutes = await generate_minutes(build_transcript_text(utterances))
        await meeting.save_minutes(minutes.model_dump(mode="json"))
        await meeting.mark_status(MeetingStatus.COMPLETED)
        await _publish_status(meeting.meeting_id)
        logger.info(f"Minutes ready for meeting {meeting_id}")

        try:
            await _deliver_minutes(meeting, minutes, utterances)
        except Exception as email_error:
            logger.error(f"Minutes email step failed for {meeting_id}: {email_error}")
            await meeting.set_email_result(EmailStatus.FAILED, None)
        await _publish_status(meeting.meeting_id)

    except Exception as e:
        logger.error(f"Finalize failed for meeting {meeting_id}: {e}", exc_info=True)
        if meeting is not None:
            try:
                await meeting.mark_status(
                    MeetingStatus.FAILED, get_user_friendly_message(e)
                )
                await _publish_status(meeting.meeting_id)
            except Exception as db_error:
                logger.error(
                    f"Could not mark meeting {meeting_id} as failed: {db_error}"
                )


async def _get_meeting_or_404(meeting_id: str) -> Meeting:
    meeting = await Meeting.find_by_id(meeting_id)
    if meeting is None:
        raise NotFoundException("Meeting not found")
    return meeting


async def _find_meeting_for_webhook(
    envelope: AttendeeWebhookEnvelope,
) -> Optional[Meeting]:
    meeting_id = (envelope.bot_metadata or {}).get("meeting_id")
    if is_valid_uuid(meeting_id):
        meeting = await Meeting.find_by_id(str(meeting_id))
        if meeting is not None:
            if meeting.bot_id and meeting.bot_id != envelope.bot_id:
                return None
            if (
                meeting.calendar_event_id
                and meeting.bot_id is None
                and meeting.status == MeetingStatus.FAILED.value
            ):
                return None
            return meeting
    return await Meeting.find_by_bot_id(envelope.bot_id) if envelope.bot_id else None


async def _store_live_utterance(meeting: Meeting, data: dict) -> None:
    # The final transcript already holds every line, so late live lines would only add duplicates.
    if meeting.status in CLOSED_MEETING_STATUSES:
        return
    utterance = AttendeeUtterance.model_validate(data)
    if not utterance.text:
        return
    line = await MeetingUtterance.upsert(
        meeting.meeting_id, utterance, UtteranceSource.REALTIME
    )
    if line is not None:
        message = WSUtteranceMessage(data=UtteranceData(**line.to_public_dict()))
        live_transcript_hub.publish(meeting.meeting_id, message.model_dump(mode="json"))


async def _apply_state_change(
    meeting: Meeting, data: dict, background_tasks: BackgroundTasks
) -> None:
    change = AttendeeStateChange.model_validate(data)
    logger.info(
        f"Meeting {meeting.meeting_id} bot {change.old_state} -> {change.new_state} {change.event_sub_type or ''}"
    )
    applied = await meeting.update_progress(
        change.new_state,
        BOT_STATE_TO_MEETING_STATUS.get(change.new_state),
        change.created_at,
    )
    if not applied:
        logger.info(
            f"Skipped stale bot state {change.new_state} for meeting {meeting.meeting_id}"
        )
        return
    await _publish_status(meeting.meeting_id)

    if change.new_state in FINAL_BOT_STATES and await Meeting.claim_for_processing(
        meeting.meeting_id
    ):
        background_tasks.add_task(finalize_meeting, str(meeting.meeting_id))


async def _no_transcript_reason(meeting: Meeting) -> NoTranscriptReason:
    if not meeting.bot_id:
        return NoTranscriptReason.UNKNOWN
    try:
        bot = await get_bot(meeting.bot_id)
        if bot.transcription_state == AttendeeTranscriptionState.FAILED.value:
            return NoTranscriptReason.TRANSCRIPTION_FAILED
        if not await has_participants(meeting.bot_id):
            return NoTranscriptReason.NOBODY_JOINED
    except ExternalServiceException:
        return NoTranscriptReason.UNKNOWN
    return NoTranscriptReason.NO_WORDS


async def _wait_for_final_transcript(bot_id: str) -> None:
    waited = 0
    while waited < settings.TRANSCRIPT_READY_MAX_WAIT_SECONDS:
        bot = await get_bot(bot_id)
        if bot.transcription_state != AttendeeTranscriptionState.IN_PROGRESS.value:
            return
        await asyncio.sleep(settings.TRANSCRIPT_READY_POLL_SECONDS)
        waited += settings.TRANSCRIPT_READY_POLL_SECONDS
    logger.warning(
        f"Transcript for bot {bot_id} still in progress after {waited}s, using what is available"
    )


async def _sync_final_transcript(meeting: Meeting) -> None:
    if not meeting.bot_id:
        return
    try:
        await _wait_for_final_transcript(meeting.bot_id)
        final_utterances: List[AttendeeUtterance] = [
            u for u in await get_transcript(meeting.bot_id) if u.text
        ]
    except ExternalServiceException:
        logger.warning(
            f"Final transcript fetch failed for {meeting.meeting_id}, falling back to live lines"
        )
        return
    if final_utterances:
        await MeetingUtterance.replace_all(meeting.meeting_id, final_utterances)
        live_transcript_hub.resync(meeting.meeting_id)


# Live updates are best effort, a failure here must never undo the change that triggered it.
async def _publish_status(meeting_id: uuid.UUID) -> None:
    if not live_transcript_hub.has_subscribers(meeting_id):
        return
    try:
        meeting = await Meeting.find_by_id(str(meeting_id))
        if meeting is not None:
            message = WSStatusMessage(data=MeetingData(**meeting.to_public_dict()))
            live_transcript_hub.publish(meeting_id, message.model_dump(mode="json"))
    except Exception as e:
        logger.warning(
            f"Live status update failed for meeting {meeting_id}: {type(e).__name__}"
        )


async def _meeting_contacts(
    meeting: Meeting, recipient: Optional[str]
) -> List[tuple[Optional[str], str]]:
    contacts: List[tuple[Optional[str], str]] = []
    if meeting.calendar_event_id:
        try:
            attendees = await list_event_attendees(meeting.calendar_event_id)
            contacts.extend((attendee.name, attendee.email) for attendee in attendees)
        except ExternalServiceException as exc:
            logger.warning(f"Could not read the invite attendees for meeting {meeting.meeting_id}: {exc}")
    if recipient:
        try:
            contacts.append((await find_user_name(recipient), recipient))
        except Exception as exc:
            logger.warning(f"Could not read the console name for meeting {meeting.meeting_id}: {type(exc).__name__}")
            contacts.append((None, recipient))
    return contacts


async def _deliver_minutes(
    meeting: Meeting, minutes: MeetingMinutes, utterances: List[MeetingUtterance]
) -> None:
    recipient = meeting.recipient_email
    if not recipient and meeting.calendar_event_id:
        try:
            inviter = await find_invitation_sender(meeting.calendar_event_id)
            if is_allowed_recipient(inviter):
                recipient = inviter
                await meeting.set_recipient_email(recipient)
        except ExternalServiceException as exc:
            logger.warning(
                "Could not identify the MOM recipient for meeting %s: %s",
                meeting.meeting_id,
                exc,
            )
    # Minutes never leave TCG, so a missing or outside recipient gets a backup copy in the notetaker mailbox instead.
    if is_allowed_recipient(recipient):
        to_email, sent_status = recipient, EmailStatus.SENT
    else:
        to_email, sent_status = str(settings.TEAMS_CALENDAR_MAILBOX), EmailStatus.SENT_TO_FALLBACK
    participants = build_participants(
        await _meeting_contacts(meeting, recipient), (line.speaker_name for line in utterances)
    )
    subject, html_body = render_minutes_email(meeting.title, minutes, participants)
    file_name, transcript = build_transcript_file(meeting.title, meeting.ended_at, utterances)
    send = (
        send_email_from_mailbox
        if settings.EMAIL_PROVIDER == EmailProvider.MICROSOFT.value
        else send_email
    )
    try:
        await send(to_email, subject, html_body, {file_name: transcript})
        await meeting.set_email_result(sent_status, to_email)
    except ExternalServiceException:
        await meeting.set_email_result(EmailStatus.FAILED, None)
