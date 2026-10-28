from typing import List, Literal
from urllib.parse import quote

from pydantic import EmailStr, Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # SERVER
    APP_NAME: str = Field(default="Meeting Note Taker", description="App name")
    HOST: str = Field(default="0.0.0.0", description="Server host")
    PORT: int = Field(default=8010, description="Server port")
    ENVIRONMENT: str = Field(default="development", description="Environment")
    LOG_LEVEL: str = Field(default="INFO", description="Log level")
    INTERNAL_API_KEY: str = Field(
        default="", description="Key callers send in the X-API-Key header"
    )
    CORS_ORIGINS: List[str] = Field(
        default=["http://localhost:3000"], description="Allowed origins in production"
    )

    # AUTH
    JWT_SECRET_KEY: str = Field(
        default="change-me", description="Secret used to sign access tokens"
    )
    JWT_ALGORITHM: str = Field(
        default="HS256", description="Access token signing algorithm"
    )
    ACCESS_TOKEN_EXPIRE_MINUTES: int = Field(
        default=1440, ge=1, description="Access token lifetime in minutes"
    )
    SIGNUP_EMAIL_DOMAINS: List[str] = Field(
        default=["tcgdigital.com"], description="Email domains allowed to sign up"
    )

    # DATABASE
    POSTGRES_DB_HOST: str = Field(default="localhost", description="DB host")
    POSTGRES_DB_PORT: int = Field(default=5432, description="DB port")
    POSTGRES_DB_NAME: str = Field(default="mom_generator", description="DB name")
    POSTGRES_DB_USER: str = Field(default="postgres", description="DB user")
    POSTGRES_DB_PASSWORD: str = Field(default="", description="DB password")

    # ATTENDEE
    ATTENDEE_BASE_URL: str = Field(
        default="http://localhost:8000", description="Attendee service base URL"
    )
    ATTENDEE_API_KEY: str = Field(default="", description="Attendee API key")
    ATTENDEE_WEBHOOK_SECRET: str = Field(
        default="", description="Base64 webhook secret from the Attendee UI"
    )
    ATTENDEE_WEBHOOK_URL: str = Field(
        default="", description="Public ngrok URL of our webhook endpoint"
    )
    ATTENDEE_BOT_NAME: str = Field(
        default="TCG Notetaker", description="Name shown in the meeting"
    )
    ATTENDEE_BOT_IMAGE_PATH: str = Field(
        default="assets/bot-avatar.png", description="Image shown by the meeting bot"
    )
    ATTENDEE_BOT_CHAT_MESSAGE: str = Field(
        default="Hi everyone, TCG Notetaker is here to take notes for this meeting.",
        description="Chat message the bot posts after joining, empty sends none",
    )
    ATTENDEE_TEAMS_LOGIN_GROUP: str = Field(
        default="", description="Teams bot login group"
    )
    ATTENDEE_MEET_LOGIN_GROUP: str = Field(
        default="", description="Google Meet bot login group"
    )
    ATTENDEE_TIMEOUT_SECONDS: int = Field(
        default=30, description="HTTP timeout for Attendee calls"
    )
    TRANSCRIPTION_PROVIDER: Literal["closed_captions", "deepgram", "openai"] = Field(
        default="closed_captions", description="Transcript source"
    )
    OPENAI_TRANSCRIPTION_MODEL: Literal[
        "gpt-transcribe",
        "gpt-4o-transcribe",
        "gpt-4o-mini-transcribe",
        "gpt-4o-transcribe-diarize",
    ] = Field(default="gpt-transcribe", description="OpenAI speech-to-text model")
    DEEPGRAM_MODEL: str = Field(
        default="nova-3", description="Deepgram model when provider is deepgram"
    )
    DEEPGRAM_LANGUAGE: str = Field(
        default="multi", description="Deepgram language when provider is deepgram"
    )
    WEBHOOK_RATE_LIMIT: str = Field(
        default="1200/minute", description="Rate limit for the Attendee webhook"
    )

    # BOT AUTO LEAVE
    BOT_ONLY_PARTICIPANT_TIMEOUT_SECONDS: int = Field(
        default=30, description="Leave this long after everyone else left"
    )
    BOT_WAIT_FOR_HOST_TIMEOUT_SECONDS: int = Field(
        default=900, description="Leave if the meeting never starts"
    )
    BOT_WAITING_ROOM_TIMEOUT_SECONDS: int = Field(
        default=600, description="Leave if nobody admits the bot"
    )
    BOT_SILENCE_TIMEOUT_SECONDS: int = Field(
        default=600, description="Leave after this much silence"
    )
    BOT_SILENCE_ACTIVATE_AFTER_SECONDS: int = Field(
        default=120, description="Silence check starts after this"
    )
    BOT_MAX_UPTIME_SECONDS: int = Field(
        default=14400, description="Hard cap on bot runtime"
    )
    BOT_KEYWORDS: List[str] = Field(
        default=["bot", "notetaker", "otter", "fireflies", "fathom", "read.ai"],
        description="Participants with these words are treated as bots",
    )
    TRANSCRIPT_READY_MAX_WAIT_SECONDS: int = Field(
        default=300, description="Max wait for the final transcript"
    )
    TRANSCRIPT_READY_POLL_SECONDS: int = Field(
        default=10, description="Poll interval for the final transcript"
    )

    # LIVE TRANSCRIPT WEBSOCKET
    LIVE_TRANSCRIPT_AUTH_TIMEOUT_SECONDS: float = Field(
        default=10, gt=0, description="Seconds a socket gets to send its login token"
    )
    LIVE_TRANSCRIPT_PING_SECONDS: float = Field(
        default=25,
        gt=0,
        description="Keep alive interval, the login is checked again on each one",
    )
    LIVE_TRANSCRIPT_QUEUE_SIZE: int = Field(
        default=500,
        ge=10,
        description="Events buffered per socket before it gets a fresh snapshot",
    )

    # MICROSOFT TEAMS CALENDAR
    MICROSOFT_TENANT_ID: str = Field(
        default="", description="Microsoft Entra tenant ID"
    )
    MICROSOFT_CLIENT_ID: str = Field(default="", description="Microsoft Entra app ID")
    MICROSOFT_CLIENT_SECRET: str = Field(
        default="", description="Microsoft Entra app secret"
    )
    TEAMS_CALENDAR_ENABLED: bool = Field(
        default=False, description="Watch the notetaker mailbox calendar"
    )
    TEAMS_CALENDAR_MAILBOX: EmailStr = Field(
        default="MOM@tcgdigital.com", description="Notetaker mailbox invited to meetings, gets the backup minutes"
    )
    TEAMS_CALENDAR_POLL_SECONDS: int = Field(
        default=60, ge=15, description="Calendar check interval in seconds"
    )
    TEAMS_CALENDAR_LOOKAHEAD_DAYS: int = Field(
        default=28, ge=1, le=28, description="Days of future meetings to check"
    )
    TEAMS_CALENDAR_SKIP_RECURRING: bool = Field(
        default=False, description="Skip invites that belong to a recurring series"
    )
    TEAMS_INVITE_LOOKBACK_DAYS: int = Field(
        default=90, ge=1, description="Days to search for the invitation sender"
    )
    TEAMS_CALENDAR_JOIN_NOW_SECONDS: int = Field(
        default=120, ge=0, le=600, description="Meetings starting sooner than this get a bot right away instead of a booked one"
    )
    MEETING_INVITEES_CACHE_SECONDS: int = Field(
        default=300, ge=0, le=3600, description="How long meeting details reuse the invite attendee list"
    )

    # TEAMS CALENDAR PUSH
    TEAMS_CALENDAR_PUSH_ENABLED: bool = Field(
        default=False, description="Let Microsoft wake the calendar check as soon as the mailbox changes"
    )
    TEAMS_CALENDAR_PUSH_URL: str = Field(
        default="", description="Public HTTPS URL of the calendar change webhook"
    )
    TEAMS_CALENDAR_PUSH_CLIENT_STATE: str = Field(
        default="", max_length=128, description="Shared secret Microsoft sends back with every calendar change"
    )
    TEAMS_CALENDAR_PUSH_MINUTES: int = Field(
        default=10000, ge=60, le=10080, description="Lifetime of each calendar change subscription"
    )
    TEAMS_CALENDAR_PUSH_RENEW_MINUTES: int = Field(
        default=1440, ge=30, description="Renew a calendar subscription when this little time is left"
    )
    TEAMS_CALENDAR_PUSH_CHECK_MINUTES: int = Field(
        default=10, ge=1, description="How often the calendar subscriptions are checked"
    )
    TEAMS_CALENDAR_PUSH_SETTLE_SECONDS: float = Field(
        default=2, ge=0, le=30, description="Pause after a change so Outlook finishes writing the meeting"
    )

    # TEAMS CALL INVITES
    TEAMS_CALL_BOT_ENABLED: bool = Field(
        default=False, description="Send the notetaker when someone invites the calling bot in Teams"
    )
    TEAMS_CALL_BOT_KEYS_URL: str = Field(
        default="https://api.aps.skype.com/v1/keys", description="Microsoft keys that sign calling bot webhooks"
    )
    TEAMS_CALL_BOT_ISSUERS: List[str] = Field(
        default=["https://api.botframework.com", "https://graph.microsoft.com"],
        description="Issuers allowed on calling bot webhook tokens",
    )
    TEAMS_CALL_BOT_KEYS_TTL_SECONDS: int = Field(
        default=86400, ge=300, description="How long the signing keys stay cached"
    )
    TEAMS_CALL_MEETING_TITLE: str = Field(
        default="Teams meeting", description="Title for meetings joined from a Teams invite"
    )

    # TEAMS FORWARDED INVITES
    TEAMS_FORWARD_JOIN_ENABLED: bool = Field(
        default=True, description="Send the notetaker now when a meeting invite is forwarded to the mailbox again"
    )
    TEAMS_FORWARD_WINDOW_MINUTES: int = Field(
        default=10, ge=2, le=60, description="How recent a forwarded invite must be to send the notetaker"
    )

    # TEAMS MEETING EVENTS
    TEAMS_MEETING_EVENTS_ENABLED: bool = Field(
        default=False, description="Send the notetaker when the organizer or inviter joins a watched meeting"
    )
    TEAMS_MEETING_EVENTS_NOTIFICATION_URL: str = Field(
        default="", description="Public HTTPS URL of the Teams meeting events webhook"
    )
    TEAMS_MEETING_EVENTS_CLIENT_STATE: str = Field(
        default="", max_length=128, description="Shared secret Microsoft sends back with every meeting event"
    )
    TEAMS_MEETING_EVENTS_CERT_PATH: str = Field(
        default="certs/teams-meeting-events.pem", description="Public certificate Microsoft encrypts meeting events with"
    )
    TEAMS_MEETING_EVENTS_KEY_PATH: str = Field(
        default="certs/teams-meeting-events.key", description="Private key that decrypts meeting events"
    )
    TEAMS_MEETING_EVENTS_CERT_ID: str = Field(
        default="notetaker-meeting-events-1", max_length=128, description="Name of the certificate sent to Microsoft"
    )
    TEAMS_MEETING_EVENTS_GRAPH_URL: str = Field(
        default="https://graph.microsoft.com/beta", description="Graph version that sends meeting events with their details"
    )
    TEAMS_MEETING_EVENTS_KEYS_URL: str = Field(
        default="https://login.microsoftonline.com/common/discovery/keys",
        description="Microsoft keys that sign meeting event validation tokens",
    )
    TEAMS_MEETING_EVENTS_PUBLISHER_ID: str = Field(
        default="0bf30f3b-4a52-48df-9a82-234910c4a086", description="Microsoft Graph change tracking app ID"
    )
    TEAMS_MEETING_SUBSCRIPTION_MINUTES: int = Field(
        default=4200, ge=60, le=4230, description="Lifetime of each meeting events subscription"
    )
    TEAMS_MEETING_SUBSCRIPTION_RENEW_MINUTES: int = Field(
        default=720, ge=30, description="Renew a subscription when this little time is left"
    )
    TEAMS_MEETING_WATCH_IDLE_DAYS: int = Field(
        default=30, ge=1, description="Stop watching a meeting link after this many days without use"
    )
    TEAMS_MEETING_JOIN_TRIGGER: Literal["organizer_or_inviter", "anyone"] = Field(
        default="organizer_or_inviter", description="Who has to join before the notetaker is sent"
    )

    # OPENAI
    OPENAI_API_KEY: str = Field(default="", description="OpenAI API key")
    OPENAI_MOM_MODEL: str = Field(
        default="gpt-5.4", description="Model used for minutes"
    )
    OPENAI_MOM_REASONING_EFFORT: Literal["minimal", "low", "medium", "high"] = Field(
        default="low", description="Reasoning effort for minutes"
    )
    OPENAI_MOM_MAX_OUTPUT_TOKENS: int = Field(
        default=16000, description="Output cap for minutes, reasoning included"
    )

    # EMAIL
    EMAIL_PROVIDER: Literal["ses", "microsoft"] = Field(
        default="ses", description="Sends the minutes through Amazon SES or the Microsoft mailbox"
    )
    SMTP_HOST: str = Field(
        default="email-smtp.ap-south-1.amazonaws.com", description="SES SMTP host"
    )
    SMTP_PORT: int = Field(default=587, description="SES SMTP port")
    SMTP_USERNAME: str = Field(default="", description="SES SMTP username")
    SMTP_PASSWORD: str = Field(default="", description="SES SMTP password")
    SMTP_START_TLS: bool = Field(default=True, description="Use STARTTLS on port 587")
    SMTP_USE_SSL: bool = Field(
        default=False, description="Use implicit TLS on port 465"
    )
    SMTP_TIMEOUT_SECONDS: int = Field(default=30, description="SMTP timeout")
    SMTP_FROM_EMAIL: EmailStr = Field(
        default="MOM@tcgdigital.com", description="Sender address verified in SES"
    )
    SMTP_FROM_NAME: str = Field(
        default="TCG Meeting Notes", description="Sender display name"
    )
    ALLOWED_EMAIL_DOMAINS: List[str] = Field(
        default=["tcgdigital.com"],
        description="Only domains that may receive minutes",
    )

    @model_validator(mode="after")
    def validate_email_domains(self) -> "Settings":
        allowed = {d.lower().lstrip("@") for d in self.ALLOWED_EMAIL_DOMAINS}
        for name in ("TEAMS_CALENDAR_MAILBOX", "SMTP_FROM_EMAIL"):
            if str(getattr(self, name)).rsplit("@", 1)[-1].lower() not in allowed:
                raise ValueError(f"{name} must be on one of {sorted(allowed)}")
        self.ALLOWED_EMAIL_DOMAINS = sorted(allowed)
        self.SIGNUP_EMAIL_DOMAINS = sorted(
            {d.lower().lstrip("@") for d in self.SIGNUP_EMAIL_DOMAINS}
        )
        return self

    @model_validator(mode="after")
    def validate_calendar_push(self) -> "Settings":
        if self.TEAMS_CALENDAR_PUSH_ENABLED and (
            not self.TEAMS_CALENDAR_PUSH_URL.startswith("https://")
            or len(self.TEAMS_CALENDAR_PUSH_CLIENT_STATE) < 32
        ):
            raise ValueError(
                "TEAMS_CALENDAR_PUSH_ENABLED needs an https TEAMS_CALENDAR_PUSH_URL and a TEAMS_CALENDAR_PUSH_CLIENT_STATE of at least 32 characters"
            )
        return self

    @model_validator(mode="after")
    def validate_meeting_events(self) -> "Settings":
        if self.TEAMS_MEETING_EVENTS_ENABLED and (
            not self.TEAMS_MEETING_EVENTS_NOTIFICATION_URL.startswith("https://")
            or len(self.TEAMS_MEETING_EVENTS_CLIENT_STATE) < 32
        ):
            raise ValueError(
                "TEAMS_MEETING_EVENTS_ENABLED needs an https TEAMS_MEETING_EVENTS_NOTIFICATION_URL and a TEAMS_MEETING_EVENTS_CLIENT_STATE of at least 32 characters"
            )
        return self

    @model_validator(mode="after")
    def validate_jwt_secret(self) -> "Settings":
        if self.is_production and (
            self.JWT_SECRET_KEY == "change-me" or len(self.JWT_SECRET_KEY) < 32
        ):
            raise ValueError(
                "JWT_SECRET_KEY must be a random string of at least 32 characters in production"
            )
        return self

    @property
    def database_url(self) -> str:
        user = quote(self.POSTGRES_DB_USER, safe="")
        password = quote(self.POSTGRES_DB_PASSWORD, safe="")
        database = quote(self.POSTGRES_DB_NAME, safe="")
        return f"postgresql://{user}:{password}@{self.POSTGRES_DB_HOST}:{self.POSTGRES_DB_PORT}/{database}"

    @property
    def is_production(self) -> bool:
        return self.ENVIRONMENT.lower() == "production"

    @property
    def is_development(self) -> bool:
        return self.ENVIRONMENT.lower() == "development"

    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", case_sensitive=True, extra="ignore"
    )


settings = Settings()
