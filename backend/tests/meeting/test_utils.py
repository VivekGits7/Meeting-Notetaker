from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from app.meeting.enums import MeetingPlatform
from app.meeting.utils import (
    build_transcript_file,
    build_transcript_text,
    detect_platform,
    format_timestamp,
    render_minutes_email,
)
from app.mom import MeetingMinutes, Outcome


@pytest.mark.parametrize(
    "url, platform",
    [
        ("https://meet.google.com/abc-defg-hij", MeetingPlatform.GOOGLE_MEET),
        (
            "https://teams.microsoft.com/l/meetup-join/19%3ameeting_abc",
            MeetingPlatform.TEAMS,
        ),
        ("https://teams.live.com/meet/9876543210", MeetingPlatform.TEAMS),
        ("https://us05web.zoom.us/j/123", None),
        ("https://meet.google.com.evil.io/abc", None),
        ("not a url", None),
    ],
)
def test_detect_platform(url, platform):
    assert detect_platform(url) == platform


def test_format_timestamp():
    assert format_timestamp(0) == "00:00:00"
    assert format_timestamp(1079) == "00:00:01"
    assert format_timestamp(3_725_000) == "01:02:05"


def test_transcript_merges_same_speaker_lines():
    utterances = [
        SimpleNamespace(speaker_name="Vivek", timestamp_ms=0, text="Hi team."),
        SimpleNamespace(speaker_name="Vivek", timestamp_ms=2000, text="Let's start."),
        SimpleNamespace(
            speaker_name="Aniruddha", timestamp_ms=65_000, text="Sounds good."
        ),
    ]

    assert (
        build_transcript_text(utterances)
        == "[00:00:00] Vivek: Hi team. Let's start.\n[00:01:05] Aniruddha: Sounds good."
    )


def test_transcript_times_are_relative_to_first_epoch_line():
    utterances = [
        SimpleNamespace(speaker_name="Vivek", timestamp_ms=1_791_887_310_881, text="Hi."),
        SimpleNamespace(speaker_name="Aniruddha", timestamp_ms=1_791_887_341_881, text="Hey."),
    ]

    assert (
        build_transcript_text(utterances)
        == "[00:00:00] Vivek: Hi.\n[00:00:31] Aniruddha: Hey."
    )


def test_email_escapes_html_and_lists_outcomes():
    minutes = MeetingMinutes(
        summary="Talked about <script>alert(1)</script>",
        outcomes=[
            Outcome(item="Write tests", owner="Vivek", due_date="Friday"),
            Outcome(item="Ship Friday", owner=None, due_date=None),
        ],
        open_questions=[],
    )

    subject, html_body = render_minutes_email("Sprint <planning>", None, minutes)

    assert subject.startswith("MOM: Sprint <planning>")
    assert "<script>" not in html_body
    assert "&lt;script&gt;" in html_body
    assert "Write tests" in html_body
    assert "Ship Friday" in html_body
    assert "MEETING <span" in html_body and "/ NOTE TAKER" in html_body
    assert "STUDIO" not in html_body
    assert "The full transcript is attached." in html_body
    assert "Outcomes<span" in html_body
    assert "Open questions<span" in html_body
    assert "background:#080808" in html_body
    assert "background:#edf4ff" in html_body
    assert "Sprint &lt;planning&gt;" in html_body
    assert "Owner: Vivek" in html_body
    assert "Due: Friday" in html_body



def test_transcript_file_has_a_safe_name_and_every_line():
    utterances = [
        SimpleNamespace(speaker_name="Vivek", timestamp_ms=1000, text="Hi."),
        SimpleNamespace(speaker_name="Aniruddha", timestamp_ms=32000, text="Hey."),
    ]
    ended_at = datetime(2026, 10, 27, 10, 0, tzinfo=timezone.utc)

    file_name, content = build_transcript_file("Q4: plan / review?", ended_at, utterances)

    assert file_name == "Q4 plan review transcript 27 Oct 2026.txt"
    assert content == "Q4: plan / review?\n27 Oct 2026\n\n[00:00:00] Vivek: Hi.\n[00:00:31] Aniruddha: Hey.\n"
