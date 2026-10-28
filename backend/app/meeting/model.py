import uuid
from datetime import datetime
from typing import List, Optional

from app.attendee import AttendeeUtterance
from app.common import SortOrder
from app.database import (
    execute_command,
    execute_command_with_return,
    execute_query,
    execute_query_one,
    get_pool,
)
from app.meeting.enums import (
    EmailStatus,
    InviteOutcome,
    MeetingPlatform,
    MeetingSortBy,
    MeetingStatus,
    UtteranceSource,
)

FINISHED_STATUSES = (
    MeetingStatus.PROCESSING.value,
    MeetingStatus.COMPLETED.value,
    MeetingStatus.FAILED.value,
    MeetingStatus.DELETED.value,
)

# SQL
_INSERT_UTTERANCE = """
    INSERT INTO meeting_utterances (
        meeting_utterance_id, meeting_id, speaker_name, speaker_uuid, speaker_user_uuid,
        speaker_is_host, timestamp_ms, duration_ms, text, source
    )
    VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10)
"""

_LIST_COLUMNS = """
    meeting_id, title, meeting_url, platform, bot_id, bot_state, status,
    recipient_email, join_at, calendar_event_id, calendar_end_at, bot_state_changed_at,
    email_status, email_sent_to, error_message, ended_at, created_at
"""

_SORT_COLUMNS = {
    MeetingSortBy.TITLE: "LOWER(title)",
    MeetingSortBy.STATUS: "status",
    MeetingSortBy.CREATED_AT: "created_at",
    MeetingSortBy.JOIN_AT: "join_at",
}


def _meeting_filters(
    search: Optional[str],
    status: Optional[MeetingStatus],
    platform: Optional[MeetingPlatform],
    join_from: Optional[datetime],
    join_until: Optional[datetime],
) -> tuple[str, list]:
    conditions: list[str] = []
    args: list = []
    if search:
        args.append(f"%{search.strip()}%")
        conditions.append(
            f"(title ILIKE ${len(args)} OR recipient_email ILIKE ${len(args)})"
        )
    if status:
        args.append(status.value)
        conditions.append(f"status = ${len(args)}")
    if platform:
        args.append(platform.value)
        conditions.append(f"platform = ${len(args)}")
    if join_from:
        args.append(join_from)
        conditions.append(f"join_at >= ${len(args)}")
    if join_until:
        args.append(join_until)
        conditions.append(f"join_at < ${len(args)}")
    args.append(MeetingStatus.DELETED.value)
    conditions.append(f"status <> ${len(args)}")
    return " WHERE " + " AND ".join(conditions) if conditions else "", args


def _utterance_args(
    meeting_id: uuid.UUID, utterance: AttendeeUtterance, source: UtteranceSource
) -> tuple:
    return (
        uuid.uuid4(),
        meeting_id,
        utterance.speaker_name,
        utterance.speaker_uuid,
        utterance.speaker_user_uuid,
        utterance.speaker_is_host,
        utterance.timestamp_ms,
        utterance.duration_ms,
        utterance.text,
        source.value,
    )


class Meeting:
    def __init__(self, **kwargs):
        self.meeting_id = kwargs.get("meeting_id")
        self.title = kwargs.get("title")
        self.meeting_url = kwargs.get("meeting_url")
        self.calendar_event_id = kwargs.get("calendar_event_id")
        self.calendar_end_at = kwargs.get("calendar_end_at")
        self.platform = kwargs.get("platform")
        self.bot_id = kwargs.get("bot_id")
        self.bot_state = kwargs.get("bot_state")
        self.bot_state_changed_at = kwargs.get("bot_state_changed_at")
        self.status = kwargs.get("status")
        self.recipient_email = kwargs.get("recipient_email")
        self.join_at = kwargs.get("join_at")
        self.minutes = kwargs.get("minutes")
        self.email_status = kwargs.get("email_status")
        self.email_sent_to = kwargs.get("email_sent_to")
        self.error_message = kwargs.get("error_message")
        self.ended_at = kwargs.get("ended_at")
        self.created_at = kwargs.get("created_at")
        self.updated_at = kwargs.get("updated_at")

    @classmethod
    async def create(
        cls,
        title: str,
        meeting_url: str,
        platform: MeetingPlatform,
        recipient_email: Optional[str],
        join_at,
    ) -> "Meeting":
        status = MeetingStatus.SCHEDULED if join_at else MeetingStatus.JOINING
        row = await execute_command_with_return(
            # SQL
            """
            INSERT INTO meetings (meeting_id, title, meeting_url, platform, status, recipient_email, join_at, email_status)
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
            RETURNING *
            """,
            uuid.uuid4(),
            title,
            meeting_url,
            platform.value,
            status.value,
            recipient_email,
            join_at,
            EmailStatus.PENDING.value,
        )
        return cls(**dict(row))

    @classmethod
    async def find_by_id(cls, meeting_id: str) -> Optional["Meeting"]:
        row = await execute_query_one(
            "SELECT * FROM meetings WHERE meeting_id = $1 AND status <> $2",
            uuid.UUID(meeting_id),
            MeetingStatus.DELETED.value,
        )
        return cls(**dict(row)) if row else None

    @classmethod
    async def find_by_bot_id(cls, bot_id: str) -> Optional["Meeting"]:
        row = await execute_query_one(
            "SELECT * FROM meetings WHERE bot_id = $1 AND status <> $2",
            bot_id,
            MeetingStatus.DELETED.value,
        )
        return cls(**dict(row)) if row else None

    @classmethod
    async def find_by_calendar_event_id(cls, event_id: str) -> Optional["Meeting"]:
        # Deleted rows are returned too, so the calendar never books a deleted meeting again.
        row = await execute_query_one(
            "SELECT * FROM meetings WHERE calendar_event_id = $1", event_id
        )
        return cls(**dict(row)) if row else None

    @classmethod
    async def create_from_calendar(
        cls,
        event_id: str,
        title: str,
        meeting_url: str,
        recipient_email: Optional[str],
        join_at,
        end_at,
    ) -> Optional["Meeting"]:
        status = MeetingStatus.SCHEDULED if join_at else MeetingStatus.JOINING
        row = await execute_command_with_return(
            """
            INSERT INTO meetings (
                meeting_id, calendar_event_id, calendar_end_at, title, meeting_url,
                platform, status, recipient_email, join_at, email_status
            ) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10)
            ON CONFLICT (calendar_event_id) DO NOTHING
            RETURNING *
            """,
            uuid.uuid4(),
            event_id,
            end_at,
            title,
            meeting_url,
            MeetingPlatform.TEAMS.value,
            status.value,
            recipient_email,
            join_at,
            EmailStatus.PENDING.value,
        )
        return cls(**dict(row)) if row else None

    @classmethod
    async def list_by_link(cls, link_token: str) -> List["Meeting"]:
        rows = await execute_query(
            "SELECT * FROM meetings WHERE strpos(meeting_url, $1) > 0 ORDER BY created_at DESC LIMIT 20",
            link_token,
        )
        return [cls(**dict(row)) for row in rows]

    @classmethod
    async def list_scheduled_calendar_meetings(
        cls, start_at, end_at
    ) -> List["Meeting"]:
        rows = await execute_query(
            """
            SELECT * FROM meetings
            WHERE calendar_event_id IS NOT NULL AND status = $1
              AND join_at BETWEEN $2 AND $3
            """,
            MeetingStatus.SCHEDULED.value,
            start_at,
            end_at,
        )
        return [cls(**dict(row)) for row in rows]

    async def update_calendar_details(
        self, title: str, meeting_url: str, join_at, end_at
    ) -> None:
        await execute_command(
            """
            UPDATE meetings
            SET title = $2, meeting_url = $3, join_at = $4, calendar_end_at = $5, updated_at = NOW()
            WHERE meeting_id = $1
            """,
            self.meeting_id,
            title,
            meeting_url,
            join_at,
            end_at,
        )
        self.title, self.meeting_url, self.join_at, self.calendar_end_at = (
            title,
            meeting_url,
            join_at,
            end_at,
        )

    @classmethod
    async def claim_failed_calendar_event(
        cls, event_id: str, title: str, meeting_url: str, join_at, end_at
    ) -> Optional["Meeting"]:
        status = MeetingStatus.SCHEDULED if join_at else MeetingStatus.JOINING
        row = await execute_command_with_return(
            """
            UPDATE meetings
            SET title = $2, meeting_url = $3, join_at = $4, calendar_end_at = $5,
                status = $6, error_message = NULL, updated_at = NOW()
            WHERE calendar_event_id = $1 AND status = $7 AND bot_id IS NULL
            RETURNING *
            """,
            event_id,
            title,
            meeting_url,
            join_at,
            end_at,
            status.value,
            MeetingStatus.FAILED.value,
        )
        return cls(**dict(row)) if row else None

    async def clear_calendar_bot(self, reason: str) -> None:
        await execute_command(
            """
            UPDATE meetings
            SET bot_id = NULL, bot_state = NULL, status = $2, error_message = $3, updated_at = NOW()
            WHERE meeting_id = $1
            """,
            self.meeting_id,
            MeetingStatus.FAILED.value,
            reason,
        )
        self.bot_id, self.bot_state = None, None
        self.status, self.error_message = MeetingStatus.FAILED.value, reason

    @classmethod
    async def list_page(
        cls,
        search: Optional[str],
        status: Optional[MeetingStatus],
        platform: Optional[MeetingPlatform],
        join_from: Optional[datetime],
        join_until: Optional[datetime],
        sort_by: MeetingSortBy,
        sort_order: SortOrder,
        limit: int,
        offset: int,
    ) -> tuple[List["Meeting"], int]:
        where, args = _meeting_filters(search, status, platform, join_from, join_until)
        total_row = await execute_query_one(
            f"SELECT COUNT(*) AS total FROM meetings{where}", *args
        )
        if sort_order == SortOrder.LATEST:
            ordering = (
                "join_at DESC"
                if sort_by == MeetingSortBy.JOIN_AT
                else "created_at DESC"
            )
        elif sort_order == SortOrder.OLDEST:
            ordering = (
                "join_at ASC" if sort_by == MeetingSortBy.JOIN_AT else "created_at ASC"
            )
        else:
            direction = "ASC" if sort_order == SortOrder.A_TO_Z else "DESC"
            ordering = f"{_SORT_COLUMNS[sort_by]} {direction}"
        rows = await execute_query(
            f"SELECT {_LIST_COLUMNS} FROM meetings{where} "
            f"ORDER BY {ordering} NULLS LAST, meeting_id "
            f"LIMIT ${len(args) + 1} OFFSET ${len(args) + 2}",
            *args,
            limit,
            offset,
        )
        return [cls(**dict(row)) for row in rows], int(total_row["total"])

    @classmethod
    async def claim_for_processing(cls, meeting_id: uuid.UUID) -> bool:
        row = await execute_command_with_return(
            # SQL
            """
            UPDATE meetings
            SET status = $2, ended_at = COALESCE(ended_at, NOW()), updated_at = NOW()
            WHERE meeting_id = $1 AND status NOT IN ($2, $3, $4)
            RETURNING meeting_id
            """,
            meeting_id,
            MeetingStatus.PROCESSING.value,
            MeetingStatus.COMPLETED.value,
            MeetingStatus.DELETED.value,
        )
        return row is not None

    async def set_bot(self, bot_id: str, bot_state: Optional[str]) -> None:
        # The first webhook can land before this write, so keep any state it already stored.
        row = await execute_command_with_return(
            # SQL
            """
            UPDATE meetings
            SET bot_id = $2,
                bot_state = CASE WHEN bot_state_changed_at IS NULL THEN $3 ELSE bot_state END,
                updated_at = NOW()
            WHERE meeting_id = $1
            RETURNING bot_state
            """,
            self.meeting_id,
            bot_id,
            bot_state,
        )
        self.bot_id = bot_id
        self.bot_state = row["bot_state"] if row else bot_state

    async def update_progress(
        self,
        bot_state: str,
        status: Optional[MeetingStatus],
        changed_at: Optional[datetime] = None,
    ) -> bool:
        # Webhooks can arrive out of order, so a change older than the stored one is skipped.
        row = await execute_command_with_return(
            # SQL
            """
            UPDATE meetings
            SET bot_state = $2,
                bot_state_changed_at = COALESCE($8::timestamptz, bot_state_changed_at),
                status = CASE WHEN $3::text IS NOT NULL AND status NOT IN ($4, $5, $6, $7) THEN $3::text ELSE status END,
                updated_at = NOW()
            WHERE meeting_id = $1
              AND ($8::timestamptz IS NULL OR bot_state_changed_at IS NULL OR bot_state_changed_at <= $8::timestamptz)
            RETURNING meeting_id
            """,
            self.meeting_id,
            bot_state,
            status.value if status else None,
            *FINISHED_STATUSES,
            changed_at,
        )
        if row is None:
            return False
        self.bot_state = bot_state
        return True

    async def mark_status(
        self, status: MeetingStatus, error_message: Optional[str] = None
    ) -> None:
        await execute_command(
            "UPDATE meetings SET status = $2, error_message = $3, updated_at = NOW() WHERE meeting_id = $1",
            self.meeting_id,
            status.value,
            error_message,
        )
        self.status, self.error_message = status.value, error_message

    async def save_minutes(self, minutes: dict) -> None:
        await execute_command(
            "UPDATE meetings SET minutes = $2, updated_at = NOW() WHERE meeting_id = $1",
            self.meeting_id,
            minutes,
        )
        self.minutes = minutes

    async def set_email_result(
        self, email_status: EmailStatus, email_sent_to: Optional[str]
    ) -> None:
        await execute_command(
            "UPDATE meetings SET email_status = $2, email_sent_to = $3, updated_at = NOW() WHERE meeting_id = $1",
            self.meeting_id,
            email_status.value,
            email_sent_to,
        )
        self.email_status, self.email_sent_to = email_status.value, email_sent_to

    async def set_recipient_email(self, recipient_email: str) -> None:
        await execute_command(
            "UPDATE meetings SET recipient_email = $2, updated_at = NOW() WHERE meeting_id = $1",
            self.meeting_id,
            recipient_email,
        )
        self.recipient_email = recipient_email

    async def erase(self) -> bool:
        async with get_pool().acquire() as conn:
            async with conn.transaction():
                if self.calendar_event_id:
                    # A calendar meeting keeps only its event id, so the calendar sync never books it again.
                    row = await conn.fetchrow(
                        # SQL
                        """
                        UPDATE meetings
                        SET status = $2, title = '', meeting_url = '', recipient_email = NULL,
                            email_sent_to = NULL, minutes = NULL, error_message = NULL,
                            bot_id = NULL, bot_state = NULL, updated_at = NOW()
                        WHERE meeting_id = $1 AND status NOT IN ($2, $3)
                        RETURNING meeting_id
                        """,
                        self.meeting_id,
                        MeetingStatus.DELETED.value,
                        MeetingStatus.PROCESSING.value,
                    )
                    if row is not None:
                        await conn.execute(
                            "DELETE FROM meeting_utterances WHERE meeting_id = $1", self.meeting_id
                        )
                else:
                    row = await conn.fetchrow(
                        "DELETE FROM meetings WHERE meeting_id = $1 AND status <> $2 RETURNING meeting_id",
                        self.meeting_id,
                        MeetingStatus.PROCESSING.value,
                    )
        if row is None:
            return False
        self.status, self.minutes, self.error_message = MeetingStatus.DELETED.value, None, None
        return True

    def to_dict(self) -> dict:
        return {
            "meeting_id": str(self.meeting_id),
            "title": self.title,
            "meeting_url": self.meeting_url,
            "platform": self.platform,
            "bot_id": self.bot_id,
            "bot_state": self.bot_state,
            "bot_state_changed_at": self.bot_state_changed_at.isoformat() if self.bot_state_changed_at else None,
            "status": self.status,
            "recipient_email": self.recipient_email,
            "join_at": self.join_at.isoformat() if self.join_at else None,
            "minutes": self.minutes,
            "email_status": self.email_status,
            "email_sent_to": self.email_sent_to,
            "error_message": self.error_message,
            "ended_at": self.ended_at.isoformat() if self.ended_at else None,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }

    def to_public_dict(self) -> dict:
        data = self.to_dict()
        data.pop("minutes")
        data["calendar_synced"] = self.calendar_event_id is not None
        data["ends_at"] = (
            self.calendar_end_at.isoformat() if self.calendar_end_at else None
        )
        return data


class MeetingUtterance:
    def __init__(self, **kwargs):
        self.meeting_utterance_id = kwargs.get("meeting_utterance_id")
        self.meeting_id = kwargs.get("meeting_id")
        self.speaker_name = kwargs.get("speaker_name")
        self.speaker_uuid = kwargs.get("speaker_uuid")
        self.speaker_is_host = kwargs.get("speaker_is_host")
        self.timestamp_ms = kwargs.get("timestamp_ms")
        self.duration_ms = kwargs.get("duration_ms")
        self.text = kwargs.get("text")
        self.source = kwargs.get("source")

    @classmethod
    async def upsert(
        cls,
        meeting_id: uuid.UUID,
        utterance: AttendeeUtterance,
        source: UtteranceSource,
    ) -> Optional["MeetingUtterance"]:
        row = await execute_command_with_return(
            _INSERT_UTTERANCE
            # SQL
            + """
            ON CONFLICT (meeting_id, speaker_uuid, timestamp_ms)
            DO UPDATE SET text = EXCLUDED.text, duration_ms = EXCLUDED.duration_ms,
                speaker_name = EXCLUDED.speaker_name, source = EXCLUDED.source, updated_at = NOW()
            RETURNING *
            """,
            *_utterance_args(meeting_id, utterance, source),
        )
        return cls(**dict(row)) if row else None

    @classmethod
    async def replace_all(
        cls, meeting_id: uuid.UUID, utterances: List[AttendeeUtterance]
    ) -> None:
        async with get_pool().acquire() as conn:
            async with conn.transaction():
                await conn.execute(
                    "DELETE FROM meeting_utterances WHERE meeting_id = $1", meeting_id
                )
                await conn.executemany(
                    _INSERT_UTTERANCE
                    + " ON CONFLICT (meeting_id, speaker_uuid, timestamp_ms) DO NOTHING",
                    [
                        _utterance_args(meeting_id, u, UtteranceSource.FINAL)
                        for u in utterances
                    ],
                )

    @classmethod
    async def list_by_meeting(cls, meeting_id: uuid.UUID) -> List["MeetingUtterance"]:
        rows = await execute_query(
            "SELECT * FROM meeting_utterances WHERE meeting_id = $1 ORDER BY timestamp_ms, meeting_utterance_id",
            meeting_id,
        )
        return [cls(**dict(row)) for row in rows]

    def to_dict(self) -> dict:
        return {
            "utterance_id": str(self.meeting_utterance_id),
            "speaker_name": self.speaker_name,
            "speaker_is_host": self.speaker_is_host,
            "timestamp_ms": self.timestamp_ms,
            "duration_ms": self.duration_ms,
            "text": self.text,
        }

    def to_public_dict(self) -> dict:
        return self.to_dict()


class MeetingInvite:
    @classmethod
    async def claim(cls, invite_message_id: str, sender_email: Optional[str]) -> bool:
        row = await execute_command_with_return(
            # SQL
            """
            INSERT INTO meeting_invites (meeting_invite_id, invite_message_id, sender_email, outcome)
            VALUES ($1, $2, $3, $4)
            ON CONFLICT (invite_message_id) DO NOTHING
            RETURNING meeting_invite_id
            """,
            uuid.uuid4(),
            invite_message_id,
            sender_email,
            InviteOutcome.PROCESSING.value,
        )
        return row is not None

    @classmethod
    async def set_outcome(
        cls,
        invite_message_id: str,
        outcome: InviteOutcome,
        meeting_id: Optional[uuid.UUID],
    ) -> None:
        await execute_command(
            "UPDATE meeting_invites SET outcome = $2, meeting_id = $3, updated_at = NOW() WHERE invite_message_id = $1",
            invite_message_id,
            outcome.value,
            meeting_id,
        )


class MeetingWatch:
    def __init__(self, **kwargs):
        self.meeting_watch_id = kwargs.get("meeting_watch_id")
        self.link_token = kwargs.get("link_token")
        self.meeting_url = kwargs.get("meeting_url")
        self.title = kwargs.get("title")
        self.organizer_id = kwargs.get("organizer_id")
        self.recipient_email = kwargs.get("recipient_email")
        self.recipient_user_id = kwargs.get("recipient_user_id")
        self.subscription_id = kwargs.get("subscription_id")
        self.subscription_expires_at = kwargs.get("subscription_expires_at")
        self.last_used_at = kwargs.get("last_used_at")
        self.created_at = kwargs.get("created_at")
        self.updated_at = kwargs.get("updated_at")

    @classmethod
    async def upsert(
        cls,
        link_token: str,
        meeting_url: str,
        title: str,
        organizer_id: Optional[str],
        recipient_email: Optional[str],
    ) -> "MeetingWatch":
        row = await execute_command_with_return(
            # SQL
            """
            INSERT INTO meeting_watches (
                meeting_watch_id, link_token, meeting_url, title, organizer_id, recipient_email
            ) VALUES ($1, $2, $3, $4, $5, $6)
            ON CONFLICT (link_token) DO UPDATE SET
                meeting_url = EXCLUDED.meeting_url,
                title = EXCLUDED.title,
                organizer_id = COALESCE(EXCLUDED.organizer_id, meeting_watches.organizer_id),
                recipient_user_id = CASE
                    WHEN EXCLUDED.recipient_email IS NOT NULL
                     AND EXCLUDED.recipient_email IS DISTINCT FROM meeting_watches.recipient_email
                    THEN NULL ELSE meeting_watches.recipient_user_id END,
                recipient_email = COALESCE(EXCLUDED.recipient_email, meeting_watches.recipient_email),
                last_used_at = NOW(),
                updated_at = NOW()
            RETURNING *
            """,
            uuid.uuid4(),
            link_token,
            meeting_url,
            title,
            organizer_id,
            recipient_email,
        )
        return cls(**dict(row))

    @classmethod
    async def find_by_subscription_id(
        cls, subscription_id: str
    ) -> Optional["MeetingWatch"]:
        row = await execute_query_one(
            "SELECT * FROM meeting_watches WHERE subscription_id = $1", subscription_id
        )
        return cls(**dict(row)) if row else None

    @classmethod
    async def list_due(cls, renew_before: datetime) -> List["MeetingWatch"]:
        rows = await execute_query(
            # SQL
            """
            SELECT * FROM meeting_watches
            WHERE subscription_id IS NULL OR subscription_expires_at < $1
            ORDER BY last_used_at DESC
            """,
            renew_before,
        )
        return [cls(**dict(row)) for row in rows]

    @classmethod
    async def list_idle(cls, used_before: datetime) -> List["MeetingWatch"]:
        rows = await execute_query(
            "SELECT * FROM meeting_watches WHERE last_used_at < $1", used_before
        )
        return [cls(**dict(row)) for row in rows]

    async def set_subscription(self, subscription_id: str, expires_at: datetime) -> None:
        await execute_command(
            # SQL
            """
            UPDATE meeting_watches
            SET subscription_id = $2, subscription_expires_at = $3, updated_at = NOW()
            WHERE meeting_watch_id = $1
            """,
            self.meeting_watch_id,
            subscription_id,
            expires_at,
        )
        self.subscription_id, self.subscription_expires_at = subscription_id, expires_at

    async def clear_subscription(self) -> None:
        await execute_command(
            # SQL
            """
            UPDATE meeting_watches
            SET subscription_id = NULL, subscription_expires_at = NULL, updated_at = NOW()
            WHERE meeting_watch_id = $1
            """,
            self.meeting_watch_id,
        )
        self.subscription_id, self.subscription_expires_at = None, None

    async def set_recipient_user_id(self, recipient_user_id: Optional[str]) -> None:
        await execute_command(
            "UPDATE meeting_watches SET recipient_user_id = $2, updated_at = NOW() WHERE meeting_watch_id = $1",
            self.meeting_watch_id,
            recipient_user_id,
        )
        self.recipient_user_id = recipient_user_id

    async def touch(self) -> None:
        await execute_command(
            "UPDATE meeting_watches SET last_used_at = NOW(), updated_at = NOW() WHERE meeting_watch_id = $1",
            self.meeting_watch_id,
        )

    async def delete(self) -> None:
        await execute_command(
            "DELETE FROM meeting_watches WHERE meeting_watch_id = $1",
            self.meeting_watch_id,
        )


class AttendeeWebhookEvent:
    @classmethod
    async def record(
        cls, idempotency_key: uuid.UUID, bot_id: Optional[str], trigger_type: str
    ) -> bool:
        row = await execute_command_with_return(
            # SQL
            """
            INSERT INTO attendee_webhook_events (attendee_webhook_event_id, idempotency_key, bot_id, trigger_type)
            VALUES ($1, $2, $3, $4)
            ON CONFLICT (idempotency_key) DO NOTHING
            RETURNING attendee_webhook_event_id
            """,
            uuid.uuid4(),
            idempotency_key,
            bot_id,
            trigger_type,
        )
        return row is not None

    @classmethod
    async def forget(cls, idempotency_key: uuid.UUID) -> None:
        await execute_command(
            "DELETE FROM attendee_webhook_events WHERE idempotency_key = $1",
            idempotency_key,
        )
