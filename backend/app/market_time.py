from datetime import UTC, date, datetime, time
from zoneinfo import ZoneInfo

NEW_YORK = ZoneInfo("America/New_York")


def market_open(day: date) -> datetime:
    """09:30 in New York, as UTC, so daylight saving is handled."""
    return datetime.combine(day, time(9, 30), NEW_YORK).astimezone(UTC)
