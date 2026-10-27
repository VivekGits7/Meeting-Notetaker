from enum import Enum


class EmailProvider(str, Enum):
    SES = "ses"
    MICROSOFT = "microsoft"
