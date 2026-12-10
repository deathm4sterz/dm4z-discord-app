from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone

import pytest

from dm4z_bot.db.timefmt import from_db, from_db_or_none, to_db


def test_to_db_writes_utc_text() -> None:
    plus_two = timezone(timedelta(hours=2))
    assert to_db(datetime(2026, 3, 1, 12, 30, 5, tzinfo=plus_two)) == "2026-03-01 10:30:05"


def test_to_db_rejects_naive_datetimes() -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        to_db(datetime(2026, 3, 1, 12, 30, 5))


def test_from_db_reads_sqlite_and_iso_forms() -> None:
    expected = datetime(2026, 3, 1, 10, 30, 5, tzinfo=UTC)
    assert from_db("2026-03-01 10:30:05") == expected
    assert from_db("2026-03-01T10:30:05Z") == expected
    assert from_db("2026-03-01T12:30:05+02:00") == expected


def test_round_trip() -> None:
    moment = datetime(2026, 12, 10, 9, 0, 0, tzinfo=UTC)
    assert from_db(to_db(moment)) == moment


def test_from_db_or_none() -> None:
    assert from_db_or_none(None) is None
    assert from_db_or_none("") is None
    assert from_db_or_none("2026-03-01 10:30:05") == datetime(2026, 3, 1, 10, 30, 5, tzinfo=UTC)
