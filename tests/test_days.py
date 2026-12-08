from datetime import UTC, date, datetime, time
from zoneinfo import ZoneInfo

from newsagg.pipeline.days import DayClock

MSK = ZoneInfo("Europe/Moscow")


def test_midnight_boundary_in_local_zone() -> None:
    clock = DayClock(MSK)
    assert clock.local_date(datetime(2026, 9, 12, 20, 59, tzinfo=UTC)) == date(2026, 9, 12)
    assert clock.local_date(datetime(2026, 9, 12, 21, 0, tzinfo=UTC)) == date(2026, 9, 13)


def test_naive_datetime_is_utc() -> None:
    assert DayClock(MSK).local_date(datetime(2026, 9, 12, 21, 30)) == date(2026, 9, 13)


def test_custom_day_boundary() -> None:
    clock = DayClock(MSK, time(6, 0))
    # 03:00 по Москве 13.09 — ещё день 12.09
    assert clock.local_date(datetime(2026, 9, 13, 0, 0, tzinfo=UTC)) == date(2026, 9, 12)
    assert clock.day_start_utc(date(2026, 9, 12)) == datetime(2026, 9, 12, 3, 0, tzinfo=UTC)


def test_is_closed() -> None:
    clock = DayClock(MSK)
    now = datetime(2026, 9, 13, 6, 0, tzinfo=UTC)
    assert clock.is_closed(date(2026, 9, 12), now)
    assert not clock.is_closed(date(2026, 9, 13), now)
