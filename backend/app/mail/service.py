from typing import Optional

from app.config import settings


def is_allowed_recipient(email: Optional[str]) -> bool:
    if not email or "@" not in email:
        return False
    return email.rsplit("@", 1)[1].lower() in settings.ALLOWED_EMAIL_DOMAINS
