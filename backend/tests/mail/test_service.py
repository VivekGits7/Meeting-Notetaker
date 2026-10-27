import pytest
from pydantic import ValidationError

from app.config import Settings
from app.mail import is_allowed_recipient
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
