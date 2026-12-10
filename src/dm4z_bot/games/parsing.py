"""Small helpers for reading loosely typed API responses."""
from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from dm4z_bot.games.base import SchemaError

_WHOLE_NUMBER = re.compile(r"-?[0-9]{1,18}")


def opt_int(value: object) -> int | None:
    """Return a whole number, or None for anything else.

    Some APIs send counts as text ("11307"), so digit strings count as numbers.
    """
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str) and _WHOLE_NUMBER.fullmatch(value):
        return int(value)
    return None


def opt_float(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value)


def opt_str(value: object) -> str | None:
    """Return a non-empty string, or None for anything else."""
    return value if isinstance(value, str) and value else None


def opt_time(value: object) -> datetime | None:
    """Parse an ISO 8601 timestamp such as 2026-12-09T19:46:00.000Z."""
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def require_mapping(value: object, what: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise SchemaError(f"{what} is not an object")
    return value


def require_list(value: object, what: str) -> list[Any]:
    if not isinstance(value, list):
        raise SchemaError(f"{what} is not a list")
    return value


def require_id(value: object, what: str) -> str:
    """Return an ID given as a number or a non-empty string."""
    if isinstance(value, bool) or not isinstance(value, int | str) or value == "":
        raise SchemaError(f"{what} is missing")
    return str(value)
