"""Small shared validators. No network, persistence, or authentication."""
from datetime import datetime, timezone
import re
import unicodedata


def identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}", value):
        raise ValueError("expected a 1–64 character identifier")
    return value


def instant(value):
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError("an offset-aware datetime is required")
    return value.astimezone(timezone.utc)


def clean_text(value, *, limit):
    if not isinstance(value, str):
        raise ValueError("expected text")
    value = unicodedata.normalize("NFC", value.replace("\r\n", "\n")).strip()
    if not value or len(value) > limit:
        raise ValueError(f"text must contain 1–{limit} characters")
    if any(unicodedata.category(c) in {"Cc", "Cf", "Cs"} and c not in "\n\t" for c in value):
        raise ValueError("text contains a control or formatting character")
    return value
