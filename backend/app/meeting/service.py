import asyncio
import time
import uuid
from datetime import datetime, timedelta, timezone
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
    delete_bot_data,
    delete_scheduled_bot,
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
    MeetingJoinTrigger,
    MeetingPlatform,
    MeetingSortBy,
    MeetingStatus,
    NoTranscriptReason,
    UtteranceSource,
)
from app.meeting.model import (
    AttendeeWebhookEvent,
    Meeting,
    MeetingUtterance,
    MeetingWatch,
)
from app.meeting.schemas import (
    LiveTranscriptData,
    MeetingData,
    MeetingDetailData,
    ParticipantData,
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
    meeting_link_token,
    render_minutes_email,
)
from app.microsoft import (
    EventAttendee,
    MeetingCallEventType,
    MeetingNotification,
    SubscriptionLifecycleEvent,
    TeamsCallInvite,
    find_invitation_sender,
    find_user_email,
    list_event_attendees,
    parse_meeting_notifications,
    reject_teams_call,
    renew_meeting_subscription,
    send_email_from_mailbox,
    verify_validation_tokens,
)
from app.mom import MeetingMinutes, generate_minutes

logger = get_logger(__name__)

FINAL_BOT_STATES = {AttendeeBotState.ENDED.value, AttendeeBotState.FATAL_ERROR.value}
LEFT_BOT_STATES = FINAL_BOT_STATES | {
    AttendeeBotState.LEAVING.value,
    AttendeeBotState.POST_PROCESSING.value,
}
LEAVING_BOT_STATES = {
    AttendeeBotState.LEAVING.value,
    AttendeeBotState.POST_PROCESSING.value,
}
CLOSED_MEETING_STATUSES = {
    MeetingStatus.PROCESSING.value,
    MeetingStatus.COMPLETED.value,
}

BOT_STATE_LOG_TEXT = {
    AttendeeBotState.READY.value: "bot created",
    AttendeeBotState.SCHEDULED.value: "bot scheduled",
    AttendeeBotState.STAGED.value: "bot getting ready to join",
    AttendeeBotState.JOINING.value: "bot joining",
    AttendeeBotState.WAITING_ROOM.value: "bot waiting in the lobby",
    AttendeeBotState.JOINED_NOT_RECORDING.value: "bot joined",
    AttendeeBotState.JOINED_RECORDING.value: "bot recording",
    AttendeeBotState.JOINED_RECORDING_PAUSED.value: "recording paused",
    AttendeeBotState.JOINED_RECORDING_PERMISSION_DENIED.value: "recording not allowed in this meeting",
    AttendeeBotState.LEAVING.value: "bot leaving",
    AttendeeBotState.POST_PROCESSING.value: "bot saving the recording",
    AttendeeBotState.ENDED.value: "bot left the meeting",
    AttendeeBotState.FATAL_ERROR.value: "bot failed",
    AttendeeBotState.DATA_DELETED.value: "bot data deleted",
}

_live_transcript_started: set[str] = set()
_invitee_cache: dict[str, tuple[float, List[EventAttendee]]] = {}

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


def _blocks_new_bot(meeting: Meeting, now: datetime) -> bool:
    if not meeting.bot_id or meeting.bot_state in LEFT_BOT_STATES:
        return False
    started_at = meeting.join_at or meeting.created_at
    if meeting.status in (MeetingStatus.JOINING.value, MeetingStatus.IN_PROGRESS.value):
        return started_at is None or started_at >= now - timedelta(
            seconds=settings.BOT_MAX_UPTIME_SECONDS
        )
    # Attendee keeps one bot per link per day, so a bot booked for later today still holds the link.
    return (
        meeting.status == MeetingStatus.SCHEDULED.value
        and meeting.join_at is not None
        and meeting.join_at.astimezone(timezone.utc).date() == now.date()
    )


async def find_meeting_bot(meeting_url: str) -> Optional[Meeting]:
    token = meeting_link_token(meeting_url)
    now = datetime.now(timezone.utc)
    for meeting in await Meeting.list_by_link(token):
        if meeting_link_token(meeting.meeting_url) == token and _blocks_new_bot(
            meeting, now
        ):
            return meeting
    return None


# Attendee keeps the link locked until the old bot fully ends, so a new bot has to wait for that.
async def bot_still_leaving(meeting_url: str) -> bool:
    token = meeting_link_token(meeting_url)
    recent = datetime.now(timezone.utc) - timedelta(hours=1)
    for meeting in await Meeting.list_by_link(token):
        changed_at = meeting.bot_state_changed_at or meeting.join_at or meeting.created_at
        if (
            meeting_link_token(meeting.meeting_url) == token
            and meeting.bot_state in LEAVING_BOT_STATES
            and changed_at is not None
            and changed_at >= recent
        ):
            return True
    return False


async def send_bot_now(
    title: str, meeting_url: str, recipient: Optional[str], source: str
) -> Optional[Meeting]:
    if await find_meeting_bot(meeting_url):
        logger.info(f"Notetaker is already in the meeting for {source}")
        return None
    meeting = await Meeting.create(
        title, meeting_url, detect_platform(meeting_url), recipient, None
    )
    try:
        bot = await create_bot(build_bot_payload(str(meeting.meeting_id), meeting_url, None))
    except BotAlreadyAddedException as exc:
        await meeting.mark_status(MeetingStatus.FAILED, exc.detail)
        logger.info(f"Notetaker is already in the meeting for {source}")
        return None
    except ExternalServiceException as exc:
        await meeting.mark_status(MeetingStatus.FAILED, get_user_friendly_message(exc))
        logger.error(f"Could not send the notetaker for {source}: {exc}")
        return None
    await meeting.set_bot(bot.id, bot.state)
    logger.info(
        f'Meeting {meeting.meeting_id}: bot sent now to "{title}" from {source}, minutes to {recipient or "the MOM mailbox"}'
    )
    return meeting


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
    await send_bot_now(
        settings.TEAMS_CALL_MEETING_TITLE,
        invite.meeting_url,
        recipient,
        f"Teams call {invite.call_id}",
    )


def _should_join(watch: MeetingWatch, notification: MeetingNotification) -> bool:
    anyone = settings.TEAMS_MEETING_JOIN_TRIGGER == MeetingJoinTrigger.ANYONE
    if notification.event_type == MeetingCallEventType.CALL_STARTED.value:
        return anyone
    if (
        notification.event_type != MeetingCallEventType.ROSTER_UPDATED.value
        or not notification.joined_user_ids
    ):
        return False
    hosts = {
        user_id.lower()
        for user_id in (watch.organizer_id, watch.recipient_user_id)
        if user_id
    }
    return anyone or bool(hosts & set(notification.joined_user_ids))


async def _apply_meeting_notification(notification: MeetingNotification) -> None:
    watch = await MeetingWatch.find_by_subscription_id(notification.subscription_id)
    if watch is None:
        logger.warning(
            f"Teams meeting event for unknown subscription {notification.subscription_id}"
        )
        return
    if notification.lifecycle_event == SubscriptionLifecycleEvent.SUBSCRIPTION_REMOVED.value:
        await watch.clear_subscription()
        return
    if notification.lifecycle_event == SubscriptionLifecycleEvent.REAUTHORIZATION_REQUIRED.value:
        expires_at = await renew_meeting_subscription(watch.subscription_id)
        if expires_at:
            await watch.set_subscription(watch.subscription_id, expires_at)
        else:
            await watch.clear_subscription()
        return
    if notification.lifecycle_event or not _should_join(watch, notification):
        return
    await watch.touch()
    await send_bot_now(
        watch.title,
        watch.meeting_url,
        watch.recipient_email,
        f"Teams meeting event on {watch.title}",
    )


async def handle_meeting_events(body: dict) -> None:
    items = [item for item in body.get("value") or [] if isinstance(item, dict)]
    if any("encryptedContent" in item for item in items) and not await verify_validation_tokens(
        body.get("validationTokens")
    ):
        logger.warning("Teams meeting events failed the Microsoft token check and were ignored")
        return
    for notification in parse_meeting_notifications(body):
        try:
            await _apply_meeting_notification(notification)
        except Exception:
            logger.exception(
                f"Could not handle a Teams meeting event for subscription {notification.subscription_id}"
            )


async def get_meeting_detail(meeting_id: str) -> MeetingDetailData:
    meeting = await _get_meeting_or_404(meeting_id)
    utterances, contacts = await asyncio.gather(
        MeetingUtterance.list_by_meeting(meeting.meeting_id),
        _meeting_contacts(meeting, meeting.recipient_email, reuse_invitees=True),
    )
    participants = build_participants(contacts, (line.speaker_name for line in utterances))
    return MeetingDetailData(
        **meeting.to_public_dict(),
        utterances=[UtteranceData(**u.to_public_dict()) for u in utterances],
        minutes=MeetingMinutes.model_validate(meeting.minutes)
        if meeting.minutes
        else None,
        participants=[
            ParticipantData(name=name or None, email=email or None)
            for name, email in participants
        ],
    )


async def get_live_snapshot(meeting_id: str) -> LiveTranscriptData:
    meeting = await _get_meeting_or_404(meeting_id)
    utterances = await MeetingUtterance.list_by_meeting(meeting.meeting_id)
    return LiveTranscriptData(
        meeting=MeetingData(**meeting.to_public_dict()),
        utterances=[UtteranceData(**u.to_public_dict()) for u in utterances],
    )


async def delete_meeting(meeting_id: str, deleted_by: str) -> None:
    meeting = await _get_meeting_or_404(meeting_id)
    if meeting.status == MeetingStatus.PROCESSING.value:
        raise ConflictException("The minutes are being written, try again in a minute")
    if meeting.bot_id and meeting.bot_state != AttendeeBotState.DATA_DELETED.value:
        if meeting.bot_state in (None, AttendeeBotState.SCHEDULED.value):
            await delete_scheduled_bot(meeting.bot_id)
        elif meeting.bot_state in FINAL_BOT_STATES:
            await delete_bot_data(meeting.bot_id)
        else:
            raise ConflictException(
                "The bot is joining or in this meeting, make it leave first"
            )
    if not await meeting.erase():
        raise ConflictException("The minutes are being written, try again in a minute")
    _live_transcript_started.discard(str(meeting.meeting_id))
    live_transcript_hub.resync(meeting.meeting_id)
    logger.info(f"Meeting {meeting.meeting_id}: deleted with its bot by {deleted_by}")


async def request_bot_leave(meeting_id: str) -> MeetingData:
    meeting = await _get_meeting_or_404(meeting_id)
    if not meeting.bot_id or meeting.bot_state in LEFT_BOT_STATES:
        raise ConflictException("The bot is not in this meeting anymore")
    await leave_bot(meeting.bot_id)
    logger.info(f"Meeting {meeting.meeting_id}: leave requested from the console")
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
    logger.info(f"Meeting {meeting.meeting_id}: minutes requested again")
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

        _live_transcript_started.discard(meeting_id)
        await _sync_final_transcript(meeting)
        utterances = await MeetingUtterance.list_by_meeting(meeting.meeting_id)
        if not utterances:
            reason = await _no_transcript_reason(meeting)
            logger.warning(f"Meeting {meeting_id}: no minutes, {reason.value.lower()}")
            await meeting.mark_status(MeetingStatus.FAILED, reason.value)
            await _publish_status(meeting.meeting_id)
            return

        logger.info(f"Meeting {meeting_id}: writing minutes from {len(utterances)} transcript lines")
        started = time.monotonic()
        minutes = await generate_minutes(build_transcript_text(utterances))
        await meeting.save_minutes(minutes.model_dump(mode="json"))
        await meeting.mark_status(MeetingStatus.COMPLETED)
        await _publish_status(meeting.meeting_id)
        logger.info(
            f"Meeting {meeting_id}: minutes ready in {time.monotonic() - started:.0f}s, outcomes: {len(minutes.outcomes)}, open questions: {len(minutes.open_questions)}"
        )

        try:
            await _deliver_minutes(meeting, minutes, utterances)
        except Exception as email_error:
            logger.error(f"Meeting {meeting_id}: minutes email step failed: {email_error}")
            await meeting.set_email_result(EmailStatus.FAILED, None)
        await _publish_status(meeting.meeting_id)

    except Exception as e:
        logger.error(f"Meeting {meeting_id}: minutes failed: {e}", exc_info=True)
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
        if str(meeting.meeting_id) not in _live_transcript_started:
            _live_transcript_started.add(str(meeting.meeting_id))
            logger.info(f"Meeting {meeting.meeting_id}: live transcript started")
        message = WSUtteranceMessage(data=UtteranceData(**line.to_public_dict()))
        live_transcript_hub.publish(meeting.meeting_id, message.model_dump(mode="json"))


async def _apply_state_change(
    meeting: Meeting, data: dict, background_tasks: BackgroundTasks
) -> None:
    change = AttendeeStateChange.model_validate(data)
    step = BOT_STATE_LOG_TEXT.get(change.new_state, f"bot {change.new_state}")
    reason = f", {change.event_sub_type}" if change.event_sub_type else ""
    level = logger.warning if change.new_state == AttendeeBotState.FATAL_ERROR.value else logger.info
    level(f"Meeting {meeting.meeting_id}: {step}{reason}")
    applied = await meeting.update_progress(
        change.new_state,
        BOT_STATE_TO_MEETING_STATUS.get(change.new_state),
        change.created_at,
    )
    if not applied:
        logger.info(
            f"Meeting {meeting.meeting_id}: skipped an older bot update, {change.new_state}"
        )
        return
    await _publish_status(meeting.meeting_id)

    if change.new_state in FINAL_BOT_STATES and await Meeting.claim_for_processing(
        meeting.meeting_id
    ):
        logger.info(f"Meeting {meeting.meeting_id}: meeting over, building the minutes")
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
    logger.info(f"Meeting {meeting.meeting_id}: fetching the final transcript")
    try:
        await _wait_for_final_transcript(meeting.bot_id)
        final_utterances: List[AttendeeUtterance] = [
            u for u in await get_transcript(meeting.bot_id) if u.text
        ]
    except ExternalServiceException:
        logger.warning(
            f"Meeting {meeting.meeting_id}: final transcript fetch failed, using the live lines"
        )
        return
    if final_utterances:
        await MeetingUtterance.replace_all(meeting.meeting_id, final_utterances)
        live_transcript_hub.resync(meeting.meeting_id)
        logger.info(
            f"Meeting {meeting.meeting_id}: final transcript saved, {len(final_utterances)} lines"
        )
    else:
        logger.info(f"Meeting {meeting.meeting_id}: final transcript is empty, keeping the live lines")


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


# Meeting details are polled every few seconds, so the Graph invite lookup is reused for a while.
async def _invitees(meeting: Meeting, reuse: bool) -> List[EventAttendee]:
    event_id = meeting.calendar_event_id
    if not event_id:
        return []
    now = time.monotonic()
    cached = _invitee_cache.get(event_id)
    if reuse and cached and cached[0] > now:
        return cached[1]
    try:
        attendees = await list_event_attendees(event_id)
    except ExternalServiceException as exc:
        logger.warning(f"Could not read the invite attendees for meeting {meeting.meeting_id}: {exc}")
        attendees = cached[1] if cached else []
    for stale in [key for key, (expires, _) in _invitee_cache.items() if expires <= now]:
        del _invitee_cache[stale]
    _invitee_cache[event_id] = (now + settings.MEETING_INVITEES_CACHE_SECONDS, attendees)
    return attendees


async def _meeting_contacts(
    meeting: Meeting, recipient: Optional[str], reuse_invitees: bool = False
) -> List[tuple[Optional[str], str]]:
    contacts: List[tuple[Optional[str], str]] = [
        (attendee.name, attendee.email) for attendee in await _invitees(meeting, reuse_invitees)
    ]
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
    if sent_status == EmailStatus.SENT_TO_FALLBACK:
        logger.info(f"Meeting {meeting.meeting_id}: no TCG recipient, minutes go to the MOM mailbox")
    try:
        await send(to_email, subject, html_body, {file_name: transcript})
        await meeting.set_email_result(sent_status, to_email)
        logger.info(
            f"Meeting {meeting.meeting_id}: minutes emailed to {to_email} with the transcript attached"
        )
    except ExternalServiceException:
        await meeting.set_email_result(EmailStatus.FAILED, None)
        logger.error(f"Meeting {meeting.meeting_id}: minutes email failed")
