"""MODULE_CONTRACT: timeutil.py
PURPOSE: time helpers; the DB stores UTC without tzinfo, aware values from outside are converted here.
LINKS: pipeline.days.DayClock (the user's calendar day), CLAUDE.md
KEYWORDS: UTC, naive datetime, tzinfo, utcnow, to_naive_utc, as_aware_utc
"""

from __future__ import annotations

from datetime import UTC, datetime


def utcnow() -> datetime:
    """PURPOSE: current UTC time without tzinfo (the DB storage format)."""
    return datetime.now(UTC).replace(tzinfo=None)


def to_naive_utc(value: datetime) -> datetime:
    """PURPOSE: convert a datetime to naive UTC.
    INVARIANTS: a naive input is taken as UTC already and returned unchanged; an aware input is converted
        to UTC and loses its tzinfo.

    Args:
        value: aware datetime in any zone, or a naive datetime that is already UTC.

    Returns:
        Naive datetime in UTC.
    """
    if value.tzinfo is None:
        return value
    return value.astimezone(UTC).replace(tzinfo=None)


def as_aware_utc(value: datetime) -> datetime:
    """PURPOSE: make a naive UTC datetime (from the DB) aware, before converting it to a local zone.
    INVARIANTS: a naive value is read as UTC (no shift); an aware value is returned unchanged.
    """
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)
