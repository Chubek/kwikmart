"""Small input checks shared by the standalone supply SDK."""

from datetime import datetime


def integer(value, label, *, floor=0):
    if type(value) is not int or value < floor:
        raise ValueError(f"{label} must be an integer >= {floor}")
    return value


def nonempty(value, label):
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise ValueError(f"{label} must be a nonempty string without surrounding spaces")
    return value


def timestamp(value, label):
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError(f"{label} must be a timezone-aware datetime")
    return value
