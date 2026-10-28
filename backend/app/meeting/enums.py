from enum import Enum


class MeetingPlatform(str, Enum):
    GOOGLE_MEET = "google_meet"
    TEAMS = "teams"


class MeetingStatus(str, Enum):
    SCHEDULED = "scheduled"
    JOINING = "joining"
    IN_PROGRESS = "in_progress"
    PROCESSING = "processing"
    COMPLETED = "completed"
    FAILED = "failed"
    DELETED = "deleted"


class EmailStatus(str, Enum):
    PENDING = "pending"
    SENT = "sent"
    SENT_TO_FALLBACK = "sent_to_fallback"
    FAILED = "failed"
    SKIPPED = "skipped"


class UtteranceSource(str, Enum):
    REALTIME = "realtime"
    FINAL = "final"


class InviteOutcome(str, Enum):
    PROCESSING = "processing"
    LEFT_TO_CALENDAR = "left_to_calendar"
    BOT_ALREADY_THERE = "bot_already_there"
    BOT_SENT = "bot_sent"
    IGNORED_SENDER = "ignored_sender"
    FAILED = "failed"


class MeetingJoinTrigger(str, Enum):
    ORGANIZER_OR_INVITER = "organizer_or_inviter"
    ANYONE = "anyone"


class MeetingSortBy(str, Enum):
    TITLE = "title"
    STATUS = "status"
    CREATED_AT = "created_at"
    JOIN_AT = "join_at"


class NoTranscriptReason(str, Enum):
    NOBODY_JOINED = "No other participants joined"
    NO_WORDS = "No speech was detected"
    TRANSCRIPTION_FAILED = "The transcription process failed"
    UNKNOWN = "No transcript was available"
