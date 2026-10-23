import aiosmtplib
import pytest
from pydantic import ValidationError

from app.config import Settings
from app.error import ExternalServiceException
from app.mail import is_allowed_recipient, send_email
from app.mail import service as mail_service


def test_sender_must_be_on_an_allowed_domain():
    config = Settings(
        SMTP_FROM_EMAIL="mom@tcgdigital.com",
        ALLOWED_EMAIL_DOMAINS=["tcgdigital.com"],
    )
    assert config.SMTP_FROM_EMAIL == "mom@tcgdigital.com"

    with pytest.raises(ValidationError, match="SMTP_FROM_EMAIL must be on one of"):
        Settings(
            SMTP_FROM_EMAIL="mom@gmail.com",
            ALLOWED_EMAIL_DOMAINS=["tcgdigital.com"],
        )


@pytest.mark.parametrize(
    "email, allowed",
    [
        ("vivek@tcgdigital.com", True),
        ("Vivek@TCGDigital.COM", True),
        ("vivek@tcg.com", False),
        ("vivek@mail.tcgdigital.com", False),
        ("vivek@gmail.com", False),
        ("vivek@tcgdigital.com.evil.io", False),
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

    assert is_allowed_recipient("vivek@partner.com") is False


async def test_send_email_builds_message_from_verified_sender(monkeypatch):
    sent = {}

    async def fake_send(message, **kwargs):
        sent["message"] = message
        sent["kwargs"] = kwargs

    monkeypatch.setattr(mail_service.aiosmtplib, "send", fake_send)
    await send_email("vivek@tcgdigital.com", "MOM: Sprint", "plain", "<p>html</p>")

    assert sent["message"]["To"] == "vivek@tcgdigital.com"
    assert "mom@tcgdigital.com" in sent["message"]["From"]
    assert sent["message"]["Subject"] == "MOM: Sprint"


async def test_send_email_failure_raises_502(monkeypatch):
    async def failing_send(message, **kwargs):
        raise aiosmtplib.SMTPException("relay denied")

    monkeypatch.setattr(mail_service.aiosmtplib, "send", failing_send)
    with pytest.raises(ExternalServiceException):
        await send_email("vivek@tcgdigital.com", "subject", "plain", "<p>html</p>")
