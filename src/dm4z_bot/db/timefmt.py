from __future__ import annotations

from datetime import UTC, datetime

_FORMAT = "%Y-%m-%d %H:%M:%S"


def to_db(moment: datetime) -> str:
    """Format an aware datetime as UTC text. The format sorts chronologically."""
    if moment.tzinfo is None:
        raise ValueError("timestamps written to the database must be timezone-aware")
    return moment.astimezone(UTC).strftime(_FORMAT)


def from_db(text: str) -> datetime:
    """Parse a stored timestamp. A value without an offset is taken as UTC."""
    parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def from_db_or_none(text: str | None) -> datetime | None:
    return from_db(text) if text else None
