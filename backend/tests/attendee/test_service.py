from datetime import datetime, timedelta, timezone

import httpx
import pytest

from app.attendee import build_bot_payload, create_bot, get_transcript, has_participants
from app.attendee import service as attendee_service
from app.config import settings
from app.error import BotAlreadyAddedException, ExternalServiceException


@pytest.fixture
def mock_attendee(monkeypatch):
    def install(handler):
        client = httpx.AsyncClient(
            transport=httpx.MockTransport(handler),
            base_url="http://attendee.test/api/v1",
        )
        monkeypatch.setattr(attendee_service, "_client", client)
        return client

    return install


def test_payload_has_auto_leave_webhooks_and_metadata(monkeypatch):
    monkeypatch.setattr(settings, "TRANSCRIPTION_PROVIDER", "closed_captions")
    payload = build_bot_payload(
        "meeting-1", "https://meet.google.com/abc-defg-hij", None
    )

    leave = payload["automatic_leave_settings"]
    assert (
        leave["only_participant_in_meeting_timeout_seconds"]
        == settings.BOT_ONLY_PARTICIPANT_TIMEOUT_SECONDS
    )
    assert leave["max_uptime_seconds"] == settings.BOT_MAX_UPTIME_SECONDS
    assert "bot" in leave["bot_keywords"]
    assert payload["webhooks"][0]["url"] == settings.ATTENDEE_WEBHOOK_URL
    assert set(payload["webhooks"][0]["triggers"]) == {
        "transcript.update",
        "bot.state_change",
    }
    assert payload["metadata"] == {"meeting_id": "meeting-1"}
    assert payload["bot_image"]["type"] == "image/png"
    assert payload["bot_image"]["data"].startswith("iVBOR")
    assert payload["transcription_settings"] == {"meeting_closed_captions": {}}
    assert "join_at" not in payload


def test_payload_enables_configured_signed_in_bot_accounts(monkeypatch):
    monkeypatch.setattr(settings, "ATTENDEE_TEAMS_LOGIN_GROUP", "TCG Teams Bot")
    monkeypatch.setattr(settings, "ATTENDEE_MEET_LOGIN_GROUP", "TCG Meet Bot")

    teams = build_bot_payload("meeting-1", "https://teams.microsoft.com/l/meetup-join/abc", None)
    meet = build_bot_payload("meeting-2", "https://meet.google.com/abc-defg-hij", None)

    assert teams["teams_settings"] == {"use_login": True, "login_group_name": "TCG Teams Bot"}
    assert meet["google_meet_settings"] == {"use_login": True, "login_group_name": "TCG Meet Bot"}


def test_payload_includes_join_at_and_deepgram(monkeypatch):
    monkeypatch.setattr(settings, "TRANSCRIPTION_PROVIDER", "deepgram")
    join_at = datetime(2026, 10, 12, 10, 0, tzinfo=timezone.utc)

    payload = build_bot_payload(
        "meeting-1", "https://meet.google.com/abc-defg-hij", join_at
    )

    assert payload["join_at"] == "2026-10-12T10:00:00+00:00"
    assert payload["transcription_settings"] == {
        "deepgram": {
            "language": settings.DEEPGRAM_LANGUAGE,
            "model": settings.DEEPGRAM_MODEL,
        }
    }


def test_payload_requests_openai_transcription(monkeypatch):
    monkeypatch.setattr(settings, "TRANSCRIPTION_PROVIDER", "openai")
    monkeypatch.setattr(settings, "OPENAI_TRANSCRIPTION_MODEL", "gpt-transcribe")

    payload = build_bot_payload(
        "meeting-1", "https://meet.google.com/abc-defg-hij", None
    )

    assert payload["transcription_settings"] == {
        "openai": {"model": "gpt-transcribe"}
    }


def test_same_meeting_on_same_day_shares_one_deduplication_key():
    join_at = datetime(2026, 10, 23, 10, 0, tzinfo=timezone.utc)
    link = "https://teams.microsoft.com/l/meetup-join/19%3ameeting_Ab%40thread.v2/0"
    calendar_link = "https://Teams.Microsoft.com/l/meetup-join/19%3Ameeting_Ab%40thread.v2/0/?context=b"

    console = build_bot_payload("meeting-1", f"{link}?context=a", join_at)
    calendar = build_bot_payload("meeting-2", calendar_link, join_at)
    next_week = build_bot_payload("meeting-3", link, join_at + timedelta(days=7))

    assert console["deduplication_key"] == "teams.microsoft.com/l/meetup-join/19:meeting_Ab@thread.v2/0|2026-10-23"
    assert calendar["deduplication_key"] == console["deduplication_key"]
    assert next_week["deduplication_key"].endswith("|2026-10-30")


def test_join_now_bot_uses_today_for_its_deduplication_key():
    payload = build_bot_payload("meeting-1", "https://meet.google.com/abc-defg-hij", None)

    today = datetime.now(timezone.utc).date().isoformat()
    assert payload["deduplication_key"] == f"meet.google.com/abc-defg-hij|{today}"


def test_payload_posts_chat_message_only_when_configured(monkeypatch):
    monkeypatch.setattr(settings, "ATTENDEE_BOT_CHAT_MESSAGE", "Hi everyone")
    with_message = build_bot_payload("meeting-1", "https://meet.google.com/abc-defg-hij", None)
    monkeypatch.setattr(settings, "ATTENDEE_BOT_CHAT_MESSAGE", "")
    without_message = build_bot_payload("meeting-1", "https://meet.google.com/abc-defg-hij", None)

    assert with_message["bot_chat_message"] == {"message": "Hi everyone"}
    assert "bot_chat_message" not in without_message


async def test_create_bot_sends_token_and_parses_bot(mock_attendee):
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["path"] = request.url.path
        return httpx.Response(
            201,
            json={
                "id": "bot_123",
                "state": "joining",
                "transcription_state": "not_started",
            },
        )

    mock_attendee(handler)
    bot = await create_bot({"meeting_url": "https://meet.google.com/abc-defg-hij"})

    assert seen["path"] == "/api/v1/bots"
    assert bot.id == "bot_123"
    assert bot.state == "joining"


async def test_attendee_error_becomes_502(mock_attendee):
    mock_attendee(
        lambda request: httpx.Response(400, json={"meeting_url": ["invalid"]})
    )

    with pytest.raises(ExternalServiceException):
        await create_bot({"meeting_url": "bad"})


async def test_reused_deduplication_key_becomes_409(mock_attendee):
    mock_attendee(
        lambda request: httpx.Response(
            400,
            json={"error": "Deduplication key already in use. A bot in a non-terminal state with this deduplication key already exists."},
        )
    )

    with pytest.raises(BotAlreadyAddedException) as error:
        await create_bot({"meeting_url": "https://meet.google.com/abc-defg-hij"})

    assert error.value.status_code == 409


async def test_get_transcript_reads_speaker_and_text(mock_attendee):
    utterances = [
        {
            "speaker_name": "Vivek Vishwakarma",
            "speaker_uuid": "16778240",
            "speaker_user_uuid": None,
            "speaker_is_host": True,
            "timestamp_ms": 1079,
            "duration_ms": 7710,
            "transcription": {"transcript": "Let's cook."},
        }
    ]
    mock_attendee(lambda request: httpx.Response(200, json=utterances))

    result = await get_transcript("bot_123")

    assert result[0].speaker_name == "Vivek Vishwakarma"
    assert result[0].text == "Let's cook."


@pytest.mark.parametrize(("results", "expected"), [([{"name": "Vivek"}], True), ([], False)])
async def test_has_participants_reads_first_page(mock_attendee, results, expected):
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/v1/bots/bot_1/participants"
        return httpx.Response(200, json={"next": None, "previous": None, "results": results})

    mock_attendee(handler)

    assert await has_participants("bot_1") is expected
