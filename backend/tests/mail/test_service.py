from unittest.mock import AsyncMock

import aiosmtplib
import pytest
from pydantic import ValidationError

from app.config import Settings
from app.error import ExternalServiceException
from app.mail import is_allowed_recipient, send_email
from app.mail import service as mail_service


def test_notetaker_mailbox_must_be_on_an_allowed_domain():
    config = Settings(
        TEAMS_CALENDAR_MAILBOX="MOM@tcgdigital.com",
        ALLOWED_EMAIL_DOMAINS=["tcgdigital.com"],
    )
    assert str(config.TEAMS_CALENDAR_MAILBOX).lower() == "mom@tcgdigital.com"

    with pytest.raises(ValidationError, match="TEAMS_CALENDAR_MAILBOX must be on one of"):
        Settings(
            TEAMS_CALENDAR_MAILBOX="mom@gmail.com",
            ALLOWED_EMAIL_DOMAINS=["tcgdigital.com"],
        )


def test_ses_sender_must_be_on_an_allowed_domain():
    with pytest.raises(ValidationError, match="SMTP_FROM_EMAIL must be on one of"):
        Settings(
            SMTP_FROM_EMAIL="mom@gmail.com",
            ALLOWED_EMAIL_DOMAINS=["tcgdigital.com"],
        )


@pytest.mark.parametrize(
    "email, allowed",
    [
        ("user.one@tcgdigital.com", True),
        ("User.One@TCGDigital.COM", True),
        ("user.one@tcg.com", False),
        ("user.one@mail.tcgdigital.com", False),
        ("user.one@gmail.com", False),
        ("user.one@tcgdigital.com.evil.io", False),
        ("not-an-email", False),
        (None, False),
        ("", False),
    ],
)
def test_is_allowed_recipient(email, allowed):
    assert is_allowed_recipient(email) is allowed


def test_signup_domains_do_not_widen_minutes_recipients(monkeypatch):
    monkeypatch.setattr(
        mail_service.settings, "SIGNUP_EMAIL_DOMAINS", ["tcgdigital.com", "partner.com"]
    )

    assert is_allowed_recipient("user.one@partner.com") is False


async def test_ses_email_carries_the_minutes_and_transcript(monkeypatch):
    smtp_send = AsyncMock()
    monkeypatch.setattr(mail_service.aiosmtplib, "send", smtp_send)

    await send_email(
        "user.one@tcgdigital.com",
        "MOM: Sprint",
        "<p>Minutes</p>",
        {"Sprint transcript.txt": "[00:00:00] Speaker One: Ship it."},
    )

    message = smtp_send.await_args.args[0]
    assert smtp_send.await_args.kwargs["hostname"] == mail_service.settings.SMTP_HOST
    assert message["To"] == "user.one@tcgdigital.com"
    assert str(mail_service.settings.SMTP_FROM_EMAIL) in message["From"]
    assert message["Subject"] == "MOM: Sprint"
    assert "<p>Minutes</p>" in message.get_body(("html",)).get_content()
    [attachment] = message.iter_attachments()
    assert attachment.get_filename() == "Sprint transcript.txt"
    assert attachment.get_content().rstrip("\n") == "[00:00:00] Speaker One: Ship it."


async def test_ses_failure_raises(monkeypatch):
    monkeypatch.setattr(
        mail_service.aiosmtplib, "send", AsyncMock(side_effect=aiosmtplib.SMTPAuthenticationError(535, "bad"))
    )

    with pytest.raises(ExternalServiceException):
        await send_email("user.one@tcgdigital.com", "MOM: Sprint", "<p>Minutes</p>")
