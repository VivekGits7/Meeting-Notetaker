import logging
import os
import re
import sys
from logging.handlers import RotatingFileHandler
from typing import Optional

from app.config import settings

LOGS_DIR = "logs"
os.makedirs(LOGS_DIR, exist_ok=True)
LOG_FORMAT = "%(asctime)s - %(name)s - %(levelname)s - %(message)s"
MEETING_ID = re.compile(
    r"\b(meeting )([0-9a-f]{8})-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b",
    re.IGNORECASE,
)


class ConciseFormatter(logging.Formatter):
    # Meeting ids are cut to their first 8 characters, which is still enough to find them with grep.
    def formatMessage(self, record: logging.LogRecord) -> str:
        record.message = MEETING_ID.sub(r"\1\2", record.message)
        return super().formatMessage(record)


def _file_handler(file_name: str, level: int) -> RotatingFileHandler:
    handler = RotatingFileHandler(
        f"{LOGS_DIR}/{file_name}", maxBytes=10 * 1024 * 1024, backupCount=5
    )
    handler.setLevel(level)
    handler.setFormatter(ConciseFormatter(LOG_FORMAT))
    return handler


def setup_logging(level: Optional[str] = None) -> None:
    numeric_level = getattr(
        logging, (level or settings.LOG_LEVEL).upper(), logging.INFO
    )
    root_logger = logging.getLogger()
    root_logger.setLevel(numeric_level)

    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setLevel(numeric_level)
    console_handler.setFormatter(ConciseFormatter(LOG_FORMAT))
    root_logger.addHandler(console_handler)
    root_logger.addHandler(_file_handler("app.log", logging.INFO))
    root_logger.addHandler(_file_handler("error.log", logging.ERROR))
    # Uvicorn startup lines share the app format, its access lines only go to access.log since the middleware already logs each request.
    for name in ("uvicorn", "uvicorn.error"):
        logging.getLogger(name).handlers.clear()
        logging.getLogger(name).propagate = True
    uvicorn_access = logging.getLogger("uvicorn.access")
    uvicorn_access.handlers = [_file_handler("access.log", logging.INFO)]
    uvicorn_access.propagate = False

    for noisy in ("uvicorn", "asyncpg", "httpx", "openai"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)
