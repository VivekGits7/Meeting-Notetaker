import asyncio
import html
import json
import re
import unicodedata
import uuid
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any, Iterable, Optional, Tuple
from urllib.parse import parse_qs, unquote, urlparse

from app.config import settings
from app.meeting.enums import MeetingPlatform
from app.mom import MeetingMinutes

TEAMS_HOSTS = ("teams.microsoft.com", "teams.live.com")
TEAMS_THREAD = re.compile(r"meeting_[A-Za-z0-9_=-]+")

RESYNC = object()


class LiveTranscriptHub:
    def __init__(self) -> None:
        self._subscribers: dict[str, dict[asyncio.Queue, asyncio.AbstractEventLoop]] = defaultdict(dict)

    def subscribe(self, meeting_id: str | uuid.UUID) -> asyncio.Queue:
        queue: asyncio.Queue = asyncio.Queue(maxsize=settings.LIVE_TRANSCRIPT_QUEUE_SIZE)
        self._subscribers[str(meeting_id)][queue] = asyncio.get_running_loop()
        return queue

    def unsubscribe(self, meeting_id: str | uuid.UUID, queue: asyncio.Queue) -> None:
        key = str(meeting_id)
        self._subscribers.get(key, {}).pop(queue, None)
        if not self._subscribers.get(key):
            self._subscribers.pop(key, None)

    def has_subscribers(self, meeting_id: str | uuid.UUID) -> bool:
        return bool(self._subscribers.get(str(meeting_id)))

    def publish(self, meeting_id: str | uuid.UUID, message: Any) -> None:
        for queue, loop in list(self._subscribers.get(str(meeting_id), {}).items()):
            loop.call_soon_threadsafe(_offer, queue, message)

    def resync(self, meeting_id: str | uuid.UUID) -> None:
        self.publish(meeting_id, RESYNC)


# A socket that falls this far behind drops its backlog and reloads the whole transcript instead.
def _offer(queue: asyncio.Queue, message: Any) -> None:
    try:
        queue.put_nowait(message)
    except asyncio.QueueFull:
        while not queue.empty():
            queue.get_nowait()
        queue.put_nowait(RESYNC)


live_transcript_hub = LiveTranscriptHub()


def detect_platform(meeting_url: str) -> Optional[MeetingPlatform]:
    host = (urlparse(meeting_url).hostname or "").lower()
    if host == "meet.google.com":
        return MeetingPlatform.GOOGLE_MEET
    if host in TEAMS_HOSTS or host.endswith(".teams.microsoft.com"):
        return MeetingPlatform.TEAMS
    return None


# Teams writes the same meeting link with different encodings, so links are matched on the meeting thread.
def meeting_link_token(meeting_url: str) -> str:
    parsed = urlparse(meeting_url)
    path = unquote(parsed.path)
    match = TEAMS_THREAD.search(path)
    if match:
        return match.group(0)
    return f"{(parsed.hostname or '').lower()}{path.rstrip('/')}"


def teams_organizer_id(meeting_url: str) -> Optional[str]:
    context = parse_qs(urlparse(meeting_url).query).get("context")
    if not context:
        return None
    try:
        organizer = json.loads(context[0]).get("Oid")
    except (ValueError, AttributeError):
        return None
    return organizer.lower() if isinstance(organizer, str) and organizer else None


def format_join_time(join_at: Optional[datetime]) -> str:
    return f"{join_at.astimezone(timezone.utc):%d %b %H:%M} UTC" if join_at else "now"


def is_valid_uuid(value: Optional[str]) -> bool:
    try:
        uuid.UUID(str(value))
        return True
    except (ValueError, TypeError):
        return False


def format_timestamp(timestamp_ms: int) -> str:
    total_seconds = max(timestamp_ms, 0) // 1000
    hours, remainder = divmod(total_seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}"


def build_transcript_text(utterances: Iterable) -> str:
    utterances = list(utterances)
    # Attendee timestamps are Unix time in ms, so each line is labelled with time since the first one.
    start_ms = min((utterance.timestamp_ms for utterance in utterances), default=0)
    lines: list[str] = []
    last_speaker: Optional[str] = None
    for utterance in utterances:
        if utterance.speaker_name == last_speaker and lines:
            lines[-1] += f" {utterance.text}"
            continue
        lines.append(
            f"[{format_timestamp(utterance.timestamp_ms - start_ms)}] {utterance.speaker_name}: {utterance.text}"
        )
        last_speaker = utterance.speaker_name
    return "\n".join(lines)


def build_transcript_file(
    title: str, ended_at: Optional[datetime], utterances: Iterable
) -> Tuple[str, str]:
    utterances = list(utterances)
    meeting_date = (ended_at or datetime.now(timezone.utc)).strftime("%d %b %Y")
    file_title = " ".join(re.sub(r'[\\/:*?"<>|]+', " ", title).split())[:80] or "Meeting"
    start_ms = min((utterance.timestamp_ms for utterance in utterances), default=0)
    blocks: list[str] = []
    last_speaker: Optional[str] = None
    for utterance in utterances:
        line = f"[{format_timestamp(utterance.timestamp_ms - start_ms)}] {utterance.text}"
        if utterance.speaker_name == last_speaker and blocks:
            blocks[-1] += f"\n{line}"
        else:
            blocks.append(f"{utterance.speaker_name}\n{line}")
            last_speaker = utterance.speaker_name
    content = f"Meeting transcript\nRecording: {title}\nDate: {meeting_date}\n\n" + "\n\n".join(blocks) + "\n"
    return f"{file_title} transcript {meeting_date}.txt", content


def build_participants(
    contacts: Iterable[Tuple[Optional[str], Optional[str]]], speaker_names: Iterable[str]
) -> list[Tuple[str, str]]:
    notetaker = str(settings.TEAMS_CALENDAR_MAILBOX).lower()
    by_email: dict[str, Tuple[str, str]] = {}
    for name, email in contacts:
        email, name = (email or "").strip().lower(), (name or "").strip()
        if not email or email == notetaker:
            continue
        if name.lower() == email:
            name = ""
        known = by_email.get(email)
        if known is None or (name and not known[0]):
            by_email[email] = (name, email)
    participants = list(by_email.values())
    seen_names = {name.casefold() for name, _ in participants if name}
    speakers: list[str] = []
    for speaker in speaker_names:
        speaker = (speaker or "").strip()
        if speaker and speaker.casefold() not in seen_names:
            seen_names.add(speaker.casefold())
            speakers.append(speaker)
    # Outside guests come with an email but no name, so a speaker whose name clearly fits one such email is the same person.
    unnamed = [index for index, (name, _) in enumerate(participants) if not name]
    matches = {speaker: [i for i in unnamed if name_fits_email(speaker, participants[i][1])] for speaker in speakers}
    for speaker, found in matches.items():
        if len(found) == 1 and sum(found[0] in other for other in matches.values()) == 1:
            participants[found[0]] = (speaker, participants[found[0]][1])
            speakers.remove(speaker)
    participants.extend((speaker, "") for speaker in speakers)
    return sorted(participants, key=lambda person: (not person[0], (person[0] or person[1]).casefold()))


def _letters(value: str) -> str:
    plain = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode().casefold()
    return re.sub(r"[^a-z ]+", " ", plain)


def name_fits_email(name: str, email: str) -> bool:
    words = [word for word in _letters(name).split() if len(word) >= 2]
    local = _letters(email.split("@", 1)[0]).replace(" ", "")
    if not words or not local:
        return False
    if len(words) == 1:
        return local == words[0]
    first, last = words[0], words[-1]
    return (first in local and last[:3] in local) or f"{first[0]}{last}" in local


def _email_text(value: str) -> str:
    return html.escape(value).replace("\n", "<br>")


def render_minutes_email(
    title: str, minutes: MeetingMinutes, participants: Iterable[Tuple[str, str]]
) -> Tuple[str, str]:
    subject = f"Meeting minutes: {title}"
    heading = "margin:26px 0 12px;color:#242424;font-size:20px;font-weight:700;line-height:1.3"
    paragraph = "margin:0;color:#242424;font-size:13px;line-height:1.5"
    bullets = "margin:0;padding-left:36px;color:#242424;font-size:13px;line-height:1.35"
    cell = "padding:3px 48px 3px 0;color:#242424;font-size:13px;line-height:1.5;text-align:left;vertical-align:top"

    def outcome_line(outcome) -> str:
        assignee = ", ".join(
            part for part in (outcome.owner, f"due {outcome.due_date}" if outcome.due_date else None) if part
        )
        owner = f" <strong>{_email_text(assignee[:1].upper() + assignee[1:])}</strong>" if assignee else ""
        return f"<li>{_email_text(outcome.item)}{owner}</li>"

    outcomes = (
        f"<ul style='{bullets}'>" + "".join(outcome_line(outcome) for outcome in minutes.outcomes) + "</ul>"
        if minutes.outcomes
        else f"<p style='{paragraph}'>No outcomes recorded.</p>"
    )
    questions = (
        f"<ul style='{bullets}'>"
        + "".join(f"<li>{_email_text(question)}</li>" for question in minutes.open_questions)
        + "</ul>"
        if minutes.open_questions
        else f"<p style='{paragraph}'>No open questions.</p>"
    )
    rows = "".join(
        f"<tr><td style='{cell}'>{_email_text(name)}</td><td style='{cell};padding-right:0'>{_email_text(email)}</td></tr>"
        for name, email in participants
    )
    people = (
        "<table role='presentation' cellpadding='0' cellspacing='0' style='border-collapse:collapse'>"
        f"<tr><th style='{cell};font-weight:700'>Name</th><th style='{cell};padding-right:0;font-weight:700'>Email</th></tr>"
        f"{rows}</table>"
        if rows
        else f"<p style='{paragraph}'>No participants recorded.</p>"
    )

    html_body = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"></head>
<body style="margin:0;padding:0;background:#ffffff">
  <div style="padding:8px 16px 24px;background:#ffffff;color:#242424;font-family:'Segoe UI',-apple-system,BlinkMacSystemFont,Roboto,'Helvetica Neue',Arial,sans-serif;font-size:13px;line-height:1.5">
    <h1 style="margin:24px 0 18px;color:#242424;font-size:28px;font-weight:700;line-height:1.25">Meeting minutes</h1>
    <p style="{paragraph}"><strong>Recording:</strong> {_email_text(title)}</p>
    <h2 style="{heading}">Summary</h2>
    <p style="{paragraph}">{_email_text(minutes.summary)}</p>
    <h2 style="{heading}">Outcomes</h2>
    {outcomes}
    <h2 style="{heading}">Open questions</h2>
    {questions}
    <h2 style="{heading}">Participants</h2>
    {people}
  </div>
</body></html>"""

    return subject, html_body
