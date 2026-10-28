from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from app.meeting.enums import MeetingPlatform
from app.meeting.utils import (
    build_participants,
    name_fits_email,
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
        SimpleNamespace(speaker_name="Speaker One", timestamp_ms=0, text="Hi team."),
        SimpleNamespace(speaker_name="Speaker One", timestamp_ms=2000, text="Let's start."),
        SimpleNamespace(
            speaker_name="Speaker Two", timestamp_ms=65_000, text="Sounds good."
        ),
    ]

    assert (
        build_transcript_text(utterances)
        == "[00:00:00] Speaker One: Hi team. Let's start.\n[00:01:05] Speaker Two: Sounds good."
    )


def test_transcript_times_are_relative_to_first_epoch_line():
    utterances = [
        SimpleNamespace(speaker_name="Speaker One", timestamp_ms=1_791_887_310_881, text="Hi."),
        SimpleNamespace(speaker_name="Speaker Two", timestamp_ms=1_791_887_341_881, text="Hey."),
    ]

    assert (
        build_transcript_text(utterances)
        == "[00:00:00] Speaker One: Hi.\n[00:00:31] Speaker Two: Hey."
    )


def test_email_matches_the_plain_minutes_layout():
    minutes = MeetingMinutes(
        summary="Talked about <script>alert(1)</script>",
        outcomes=[
            Outcome(item="Write tests.", owner="Speaker One", due_date="Friday"),
            Outcome(item="Ship it.", owner=None, due_date="Monday"),
            Outcome(item="Keep the folder.", owner=None, due_date=None),
        ],
        open_questions=["Which diagrams are the gold standard?"],
    )
    participants = [("User Two", "user.two@tcgdigital.com"), ("User Three", "")]

    subject, html_body = render_minutes_email("Sprint <planning>", minutes, participants)

    assert subject == "Meeting minutes: Sprint <planning>"
    assert "<script>" not in html_body and "&lt;script&gt;" in html_body
    assert ">Meeting minutes</h1>" in html_body
    assert "<strong>Recording:</strong> Sprint &lt;planning&gt;" in html_body
    for section in ("Summary", "Outcomes", "Open questions", "Participants"):
        assert f">{section}</h2>" in html_body
    assert "<li>Write tests. <strong>Speaker One, due Friday</strong></li>" in html_body
    assert "<li>Ship it. <strong>Due Monday</strong></li>" in html_body
    assert "<li>Keep the folder.</li>" in html_body
    assert "<li>Which diagrams are the gold standard?</li>" in html_body
    assert ">Name</th>" in html_body and ">Email</th>" in html_body
    assert ">User Two</td>" in html_body and ">user.two@tcgdigital.com</td>" in html_body
    assert "\u2014" not in html_body and "\u2013" not in html_body
    assert "transcript" not in html_body.lower()


def test_email_says_when_sections_are_empty():
    minutes = MeetingMinutes(summary="Quick sync.", outcomes=[], open_questions=[])

    _, html_body = render_minutes_email("Sync", minutes, [])

    assert "No outcomes recorded." in html_body
    assert "No open questions." in html_body
    assert "No participants recorded." in html_body


def test_participants_merge_invite_console_and_speakers(monkeypatch):
    monkeypatch.setattr("app.meeting.utils.settings.TEAMS_CALENDAR_MAILBOX", "MOM@tcgdigital.com")
    contacts = [
        ("User Three", "User.Three@tcgdigital.com"),
        ("MOM", "mom@tcgdigital.com"),
        ("client@partner.com", "client@partner.com"),
        (None, "user.two@tcgdigital.com"),
        ("User Two", "USER.TWO@tcgdigital.com"),
        ("Room 4", ""),
    ]

    participants = build_participants(contacts, ["User Three", "Speaker One", "Speaker One", ""])

    assert participants == [
        ("Speaker One", ""),
        ("User Three", "user.three@tcgdigital.com"),
        ("User Two", "user.two@tcgdigital.com"),
        ("", "client@partner.com"),
    ]


def test_transcript_file_has_a_safe_name_and_every_line():
    utterances = [
        SimpleNamespace(speaker_name="Speaker One", timestamp_ms=1000, text="Hi."),
        SimpleNamespace(speaker_name="Speaker One", timestamp_ms=9000, text="Ship it."),
        SimpleNamespace(speaker_name="Speaker Two", timestamp_ms=32000, text="Hey."),
    ]
    ended_at = datetime(2026, 10, 27, 10, 0, tzinfo=timezone.utc)

    file_name, content = build_transcript_file("Q4: plan / review?", ended_at, utterances)

    assert file_name == "Q4 plan review transcript 27 Oct 2026.txt"
    assert content == (
        "Meeting transcript\nRecording: Q4: plan / review?\nDate: 27 Oct 2026\n\n"
        "Speaker One\n[00:00:00] Hi.\n[00:00:08] Ship it.\n\nSpeaker Two\n[00:00:31] Hey.\n"
    )


def test_an_unnamed_guest_email_takes_the_name_of_the_matching_speaker():
    contacts = [(None, "vivekvish0134@gmail.com"), ("TCG User", "tcg@tcgdigital.com")]

    participants = build_participants(contacts, ["Vivek Vishwakarma", "TCG User"])

    assert participants == [("TCG User", "tcg@tcgdigital.com"), ("Vivek Vishwakarma", "vivekvish0134@gmail.com")]


@pytest.mark.parametrize(
    "name, email, fits",
    [
        ("Vivek Vishwakarma", "vivekvish0134@gmail.com", True),
        ("Vivek Vishwakarma", "vvishwakarma@partner.com", True),
        ("Vishwakarma Vivek", "vivek.vishwakarma@partner.com", True),
        ("José Álvarez", "jose.alvarez@partner.com", True),
        ("Vivek", "vivek@partner.com", True),
        ("Vivek", "vivekvish@partner.com", False),
        ("User Three", "user.four@partner.com", False),
        ("Vivek Vishwakarma", "rahul.sharma@partner.com", False),
        ("", "vivek@partner.com", False),
    ],
)
def test_name_fits_email(name, email, fits):
    assert name_fits_email(name, email) is fits


def test_ambiguous_matches_stay_separate():
    contacts = [(None, "vivekvish@gmail.com")]

    participants = build_participants(contacts, ["Vivek Vishwakarma", "Vivek Visharad"])

    assert ("", "vivekvish@gmail.com") in participants
    assert ("Vivek Vishwakarma", "") in participants and ("Vivek Visharad", "") in participants


def test_one_speaker_never_takes_two_emails():
    contacts = [(None, "vivek.vishwakarma@gmail.com"), (None, "vivekvishwakarma@partner.com")]

    participants = build_participants(contacts, ["Vivek Vishwakarma"])

    assert ("Vivek Vishwakarma", "") in participants
    assert sum(1 for name, _ in participants if not name) == 2
