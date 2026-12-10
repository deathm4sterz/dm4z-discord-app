from __future__ import annotations

from datetime import UTC, datetime, timedelta

from dm4z_bot.core.clock import SystemClock
from tests.support.clock import FakeClock


def test_system_clock_returns_aware_utc_time() -> None:
    now = SystemClock().now()
    assert now.tzinfo is UTC
    assert abs(datetime.now(UTC) - now) < timedelta(seconds=5)


def test_fake_clock_moves_only_when_told() -> None:
    clock = FakeClock()
    start = clock.now()
    assert clock.now() == start
    assert clock.advance(minutes=30) == start + timedelta(minutes=30)
    assert clock.now() == start + timedelta(minutes=30)
