import logging
import re
import sys

from app import logger as app_logger
from app.logger import LOG_FORMAT, ConciseFormatter

MEETING = "b10ea3cd-ce2f-40bc-8ab9-830901ee5697"
REGULAR_LINE = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2},\d{3} - (?P<name>\S+) - (?P<level>[A-Z]+) - (?P<message>.*)$", re.DOTALL)


def formatted(message, level=logging.INFO, name="app.meeting.service", exc_info=None):
    record = logging.LogRecord(name, level, __file__, 1, message, None, exc_info)
    return ConciseFormatter(LOG_FORMAT).format(record)


def test_lines_keep_the_regular_format_with_a_short_meeting_id():
    line = REGULAR_LINE.match(formatted(f"Meeting {MEETING}: bot recording"))

    assert line is not None
    assert (line["name"], line["level"], line["message"]) == ("app.meeting.service", "INFO", "Meeting b10ea3cd: bot recording")


def test_meeting_ids_inside_a_message_are_shortened_but_urls_stay_whole():
    mention = formatted(f"Could not read the invite attendees for meeting {MEETING}: timeout", logging.WARNING)
    url = formatted(f"GET /api/meetings/{MEETING} - Status: 200 - Time: 0.010s", name="app.middleware")

    assert mention.endswith("WARNING - Could not read the invite attendees for meeting b10ea3cd: timeout")
    assert url.endswith(f"GET /api/meetings/{MEETING} - Status: 200 - Time: 0.010s")


def test_errors_keep_their_traceback():
    try:
        raise ValueError("boom")
    except ValueError:
        line = formatted(f"Meeting {MEETING}: minutes failed", logging.ERROR, exc_info=sys.exc_info())

    assert "ERROR - Meeting b10ea3cd: minutes failed" in line
    assert "ValueError: boom" in line


def test_uvicorn_startup_joins_the_app_logs_and_access_lines_stay_in_their_file(monkeypatch, tmp_path):
    monkeypatch.setattr(app_logger, "LOGS_DIR", str(tmp_path))
    root = logging.getLogger()
    before = list(root.handlers)
    try:
        app_logger.setup_logging("INFO")
        added = [handler for handler in root.handlers if handler not in before]
        access = logging.getLogger("uvicorn.access")
        assert {type(handler).__name__ for handler in added} == {"StreamHandler", "RotatingFileHandler"}
        assert all(isinstance(handler.formatter, ConciseFormatter) for handler in added)
        assert logging.getLogger("uvicorn.error").handlers == [] and logging.getLogger("uvicorn.error").propagate
        assert not access.propagate and [type(handler).__name__ for handler in access.handlers] == ["RotatingFileHandler"]
    finally:
        for handler in root.handlers[:]:
            if handler not in before:
                root.removeHandler(handler)
                handler.close()
