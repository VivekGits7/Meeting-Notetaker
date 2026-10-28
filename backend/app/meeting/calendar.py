import asyncio
import hmac
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional

from app.attendee import (
    build_bot_payload,
    create_bot,
    delete_scheduled_bot,
    update_scheduled_bot,
)
from app.config import settings
from app.error import (
    BOT_ALREADY_ADDED_MESSAGE,
    BotAlreadyAddedException,
    ExternalServiceException,
)
from app.logger import get_logger
from app.mail import is_allowed_recipient
from app.meeting.enums import InviteOutcome, MeetingStatus
from app.meeting.model import Meeting, MeetingInvite, MeetingWatch
from app.meeting.service import bot_still_leaving, find_meeting_bot, send_bot_now
from app.meeting.utils import format_join_time, meeting_link_token, teams_organizer_id
from app.microsoft import (
    CalendarEvent,
    InviteMessage,
    create_meeting_subscription,
    create_subscription,
    delete_meeting_subscription,
    delete_subscription,
    find_invitation_sender,
    find_user_id,
    list_calendar_events,
    list_recent_invites,
    list_subscriptions,
    renew_meeting_subscription,
    renew_subscription,
)

logger = get_logger(__name__)

SUBSCRIPTION_RETRY_SECONDS = 900

_subscriptions_paused_until = {"at": 0.0}
_push_checked_at = {"at": None}

calendar_wakeup = asyncio.Event()


def _is_own_event(event: CalendarEvent) -> bool:
    return bool(
        event.organizer_email
        and event.organizer_email.lower()
        == str(settings.TEAMS_CALENDAR_MAILBOX).lower()
    )


async def _schedule_event(event: CalendarEvent) -> None:
    if _is_own_event(event):
        return
    if settings.TEAMS_CALENDAR_SKIP_RECURRING and event.is_recurring:
        return
    now = datetime.now(timezone.utc)
    # Attendee launches booked bots once a minute and joining takes about 50 seconds, so a meeting this close gets its bot right away.
    join_now_before = now + timedelta(seconds=settings.TEAMS_CALENDAR_JOIN_NOW_SECONDS)
    join_at = event.start_at if event.start_at > join_now_before else None
    meeting = await Meeting.find_by_calendar_event_id(event.event_id)
    if meeting is None:
        try:
            inviter = await find_invitation_sender(event.event_id)
        except ExternalServiceException as exc:
            logger.warning(
                "Could not identify the sender for Teams event %s: %s",
                event.event_id,
                exc,
            )
            inviter = None
        recipient = inviter if is_allowed_recipient(inviter) else None
        meeting = await Meeting.create_from_calendar(
            event.event_id,
            event.title,
            event.meeting_url,
            recipient,
            join_at,
            event.end_at,
        )
        if meeting is None:
            return
    # A bot already added for this link and day blocks retries until the invite itself changes.
    elif (
        meeting.status == MeetingStatus.FAILED.value
        and not meeting.bot_id
        and (
            meeting.error_message != BOT_ALREADY_ADDED_MESSAGE
            or (meeting.meeting_url, meeting.calendar_end_at)
            != (event.meeting_url, event.end_at)
        )
    ):
        meeting = await Meeting.claim_failed_calendar_event(
            event.event_id, event.title, event.meeting_url, join_at, event.end_at
        )
        if meeting is None:
            return
    else:
        if meeting.status != MeetingStatus.SCHEDULED.value or not meeting.bot_id:
            return
        if (
            meeting.title,
            meeting.meeting_url,
            meeting.join_at,
            meeting.calendar_end_at,
        ) == (event.title, event.meeting_url, event.start_at, event.end_at):
            return
        if join_at is None:
            await delete_scheduled_bot(meeting.bot_id)
            await meeting.clear_calendar_bot("Rescheduling the Teams calendar bot")
        else:
            await update_scheduled_bot(meeting.bot_id, event.meeting_url, join_at)
            await meeting.update_calendar_details(
                event.title, event.meeting_url, join_at, event.end_at
            )
            logger.info(
                f"Meeting {meeting.meeting_id}: bot moved to {format_join_time(join_at)}, the invite changed"
            )
            return
    if meeting.bot_id is None:
        try:
            bot = await create_bot(
                build_bot_payload(str(meeting.meeting_id), event.meeting_url, join_at)
            )
        except BotAlreadyAddedException as exc:
            await meeting.mark_status(MeetingStatus.FAILED, exc.detail)
            logger.info(
                f"Meeting {meeting.meeting_id}: another bot already has this link today, not booked"
            )
            return
        except ExternalServiceException:
            await meeting.mark_status(
                MeetingStatus.FAILED, "Could not schedule the calendar bot"
            )
            raise
        await meeting.set_bot(bot.id, bot.state)
        await meeting.update_calendar_details(
            event.title, event.meeting_url, join_at, event.end_at
        )
        if join_at is None:
            await meeting.mark_status(MeetingStatus.JOINING)
        logger.info(
            f'Meeting {meeting.meeting_id}: bot booked for {format_join_time(join_at)} from the Teams calendar for "{event.title}", minutes to {meeting.recipient_email or "the MOM mailbox"}'
        )


async def sync_teams_calendar() -> None:
    events, event_ids, window_start, window_end = await list_calendar_events()
    for event in events:
        try:
            await _schedule_event(event)
            if settings.TEAMS_MEETING_EVENTS_ENABLED and not _is_own_event(event):
                await _watch_event(event)
        except Exception:
            logger.exception("Could not schedule one Teams calendar event")
    scheduled = await Meeting.list_scheduled_calendar_meetings(window_start, window_end)
    for meeting in scheduled:
        if meeting.calendar_event_id in event_ids or not meeting.bot_id:
            continue
        try:
            await delete_scheduled_bot(meeting.bot_id)
            await meeting.clear_calendar_bot(
                "Teams calendar invitation was cancelled or removed"
            )
            logger.info(
                f"Meeting {meeting.meeting_id}: bot removed, the invite was cancelled or MOM was removed"
            )
        except Exception:
            logger.exception("Could not remove a cancelled Teams calendar bot")


async def _invite_outcome(
    invite: InviteMessage, now: datetime
) -> tuple[InviteOutcome, Optional[uuid.UUID]]:
    if not is_allowed_recipient(invite.sender_email):
        return InviteOutcome.IGNORED_SENDER, None
    if invite.is_rescheduled or invite.is_update_only:
        return InviteOutcome.LEFT_TO_CALENDAR, None
    if invite.is_series:
        # The calendar books a new series in the same pass, so only meetings from before this invite count as known.
        token = meeting_link_token(invite.meeting_url)
        known = await Meeting.list_by_link(token)
        if not any(
            meeting_link_token(m.meeting_url) == token
            and m.created_at is not None
            and m.created_at < invite.received_at
            for m in known
        ):
            return InviteOutcome.LEFT_TO_CALENDAR, None
    elif invite.start_at > now:
        return InviteOutcome.LEFT_TO_CALENDAR, None
    existing = await find_meeting_bot(invite.meeting_url)
    if existing:
        return InviteOutcome.BOT_ALREADY_THERE, existing.meeting_id
    meeting = await send_bot_now(
        invite.title,
        invite.meeting_url,
        invite.sender_email,
        f"invite forwarded by {invite.sender_email}",
    )
    if meeting is None:
        return InviteOutcome.FAILED, None
    return InviteOutcome.BOT_SENT, meeting.meeting_id


async def _handle_invite(invite: InviteMessage) -> None:
    if invite.sender_email == str(settings.TEAMS_CALENDAR_MAILBOX).lower():
        return
    now = datetime.now(timezone.utc)
    # A meeting on right now that the calendar has not booked yet is left to the next calendar pass.
    if (
        not invite.is_series
        and invite.start_at <= now < invite.end_at
        and await Meeting.find_by_calendar_event_id(invite.event_id) is None
    ):
        return
    if await bot_still_leaving(invite.meeting_url):
        return
    if not await MeetingInvite.claim(invite.message_id, invite.sender_email):
        return
    outcome, meeting_id = await _invite_outcome(invite, now)
    await MeetingInvite.set_outcome(invite.message_id, outcome, meeting_id)
    logger.info(
        f"Teams invite for {invite.title} from {invite.sender_email}: {outcome.value}"
    )


async def process_forwarded_invites() -> None:
    since = datetime.now(timezone.utc) - timedelta(
        minutes=settings.TEAMS_FORWARD_WINDOW_MINUTES
    )
    for invite in await list_recent_invites(since):
        try:
            await _handle_invite(invite)
        except Exception:
            logger.exception("Could not handle one forwarded Teams invite")


async def _watch_event(event: CalendarEvent) -> None:
    meeting = await Meeting.find_by_calendar_event_id(event.event_id)
    await MeetingWatch.upsert(
        meeting_link_token(event.meeting_url),
        event.meeting_url,
        event.title,
        teams_organizer_id(event.meeting_url),
        meeting.recipient_email if meeting else None,
    )


async def _keep_subscription(watch: MeetingWatch) -> None:
    if watch.recipient_email and not watch.recipient_user_id:
        try:
            user_id = await find_user_id(watch.recipient_email)
            await watch.set_recipient_user_id(user_id.lower() if user_id else None)
        except ExternalServiceException as exc:
            logger.warning(f"Could not look up the inviter of Teams meeting {watch.title}: {exc}")
    if watch.subscription_id:
        expires_at = await renew_meeting_subscription(watch.subscription_id)
        if expires_at:
            await watch.set_subscription(watch.subscription_id, expires_at)
            return
    subscription_id, expires_at = await create_meeting_subscription(watch.meeting_url)
    await watch.set_subscription(subscription_id, expires_at)
    logger.info(f"Watching Teams meeting {watch.title} for joins")


async def maintain_meeting_watches() -> None:
    now = datetime.now(timezone.utc)
    idle_before = now - timedelta(days=settings.TEAMS_MEETING_WATCH_IDLE_DAYS)
    for watch in await MeetingWatch.list_idle(idle_before):
        if watch.subscription_id:
            try:
                await delete_meeting_subscription(watch.subscription_id)
            except ExternalServiceException as exc:
                logger.warning(f"Could not remove the subscription for Teams meeting {watch.title}: {exc}")
        await watch.delete()
        logger.info(f"Stopped watching Teams meeting {watch.title}")
    if time.monotonic() < _subscriptions_paused_until["at"]:
        return
    renew_before = now + timedelta(minutes=settings.TEAMS_MEETING_SUBSCRIPTION_RENEW_MINUTES)
    for watch in await MeetingWatch.list_due(renew_before):
        try:
            await _keep_subscription(watch)
        except ExternalServiceException as exc:
            _subscriptions_paused_until["at"] = time.monotonic() + SUBSCRIPTION_RETRY_SECONDS
            logger.error(f"Teams meeting subscriptions paused for 15 minutes: {exc}")
            return


def accept_calendar_notification(body: dict) -> bool:
    secret = settings.TEAMS_CALENDAR_PUSH_CLIENT_STATE
    if not secret:
        return False
    valid = any(
        isinstance(item, dict)
        and hmac.compare_digest(str(item.get("clientState") or ""), secret)
        for item in body.get("value") or []
    )
    if valid:
        calendar_wakeup.set()
    return valid


def _push_resources() -> dict[str, str]:
    mailbox = str(settings.TEAMS_CALENDAR_MAILBOX)
    return {
        f"users/{mailbox}/messages": "created",
        f"users/{mailbox}/events": "created,updated,deleted",
    }


async def maintain_calendar_push() -> None:
    checked_at = _push_checked_at["at"]
    if checked_at is not None and time.monotonic() - checked_at < settings.TEAMS_CALENDAR_PUSH_CHECK_MINUTES * 60:
        return
    _push_checked_at["at"] = time.monotonic()
    now = datetime.now(timezone.utc)
    expires_at = now + timedelta(minutes=settings.TEAMS_CALENDAR_PUSH_MINUTES)
    renew_before = now + timedelta(minutes=settings.TEAMS_CALENDAR_PUSH_RENEW_MINUTES)
    ours = [
        subscription
        for subscription in await list_subscriptions()
        if subscription.notification_url == settings.TEAMS_CALENDAR_PUSH_URL
    ]
    for resource, change_type in _push_resources().items():
        matching = [s for s in ours if s.resource.lower() == resource.lower()]
        for extra in matching[1:]:
            await delete_subscription(extra.subscription_id)
        current = matching[0] if matching else None
        if current and current.expires_at < renew_before:
            current = await renew_subscription(current.subscription_id, expires_at)
        if current is None:
            await create_subscription(
                resource,
                change_type,
                settings.TEAMS_CALENDAR_PUSH_URL,
                settings.TEAMS_CALENDAR_PUSH_CLIENT_STATE,
                expires_at,
            )
            logger.info(f"Microsoft will now notify us about changes to {resource}")


async def _wait_for_next_pass() -> None:
    try:
        await asyncio.wait_for(
            calendar_wakeup.wait(), timeout=settings.TEAMS_CALENDAR_POLL_SECONDS
        )
    except asyncio.TimeoutError:
        return
    logger.info("Mailbox changed, checking the Teams calendar now")
    await asyncio.sleep(settings.TEAMS_CALENDAR_PUSH_SETTLE_SECONDS)


async def _run_step(step, failure: str) -> None:
    try:
        await step()
    except asyncio.CancelledError:
        raise
    except Exception:
        logger.exception(failure)


async def run_teams_calendar_sync() -> None:
    while True:
        calendar_wakeup.clear()
        await _run_step(sync_teams_calendar, "Teams calendar sync failed")
        if settings.TEAMS_FORWARD_JOIN_ENABLED:
            await _run_step(process_forwarded_invites, "Forwarded Teams invite check failed")
        if settings.TEAMS_MEETING_EVENTS_ENABLED:
            await _run_step(maintain_meeting_watches, "Teams meeting watch upkeep failed")
        if settings.TEAMS_CALENDAR_PUSH_ENABLED:
            await _run_step(maintain_calendar_push, "Teams calendar push upkeep failed")
        await _wait_for_next_pass()
