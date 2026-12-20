from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from app.core.config import settings


def _utc_bounds(start: date, end: date) -> tuple[datetime, datetime]:
    zone = ZoneInfo(settings.report_timezone)
    return (
        datetime.combine(start, time.min, zone).astimezone(UTC),
        datetime.combine(end, time.min, zone).astimezone(UTC),
    )


def month_bounds(month: str) -> tuple[datetime, datetime]:
    year, number = map(int, month.split("-"))
    return _utc_bounds(date(year, number, 1), date(year + (number == 12), number % 12 + 1, 1))


def day_bounds(day: date) -> tuple[datetime, datetime]:
    return _utc_bounds(day, day + timedelta(days=1))
