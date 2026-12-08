"""MODULE_CONTRACT: pipeline/days.py
PURPOSE: user calendar days (ADR-0006): day D is the local interval [D + boundary, D + 1 + boundary) in the
    app timezone; the converter used by the pipeline to turn a moment in time into a user day.
    Example: with day_boundary 06:00 a post at 03:00 on 12.09 belongs to day 11.09.
LINKS: ADR-0006, timeutil.as_aware_utc, config.Settings
KEYWORDS: day boundary, timezone, local date, DayClock, naive UTC, day start, closed day
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from newsagg.config import Settings
from newsagg.timeutil import as_aware_utc


@dataclass(frozen=True)
class DayClock:
    """PURPOSE: converts moments to user days and back; built from the app timezone and day_boundary.
    INVARIANTS: naive datetimes are treated as UTC (timeutil.as_aware_utc); day_start_utc returns aware UTC.
        The database stores UTC without tzinfo, so callers pass naive UTC values taken from the database.
    """

    tz: ZoneInfo
    boundary: time = time(0, 0)

    @classmethod
    def from_settings(cls, settings: Settings) -> DayClock:
        return cls(ZoneInfo(settings.app.timezone), settings.app.day_boundary)

    def local_date(self, moment: datetime) -> date:
        """PURPOSE: user day of a moment (naive datetimes are treated as UTC)."""
        local = as_aware_utc(moment).astimezone(self.tz)
        shifted = local - timedelta(hours=self.boundary.hour, minutes=self.boundary.minute)
        return shifted.date()

    def today(self, now: datetime | None = None) -> date:
        """PURPOSE: the current user day, which is not closed yet (`now` defaults to the current UTC time)."""
        return self.local_date(now or datetime.now(UTC))

    def day_start_utc(self, day: date) -> datetime:
        """PURPOSE: start of a user day as an aware UTC datetime (the boundary time in the app timezone)."""
        return datetime.combine(day, self.boundary, tzinfo=self.tz).astimezone(UTC)

    def is_closed(self, day: date, now: datetime | None = None) -> bool:
        return day < self.today(now)

    def format_local(self, moment: datetime, fmt: str = "%d.%m %H:%M") -> str:
        """PURPOSE: DB time (naive UTC) formatted in the app timezone for display."""
        return as_aware_utc(moment).astimezone(self.tz).strftime(fmt)
