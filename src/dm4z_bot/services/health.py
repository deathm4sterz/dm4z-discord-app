from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum

from dm4z_bot.core.clock import Clock

WINDOW = timedelta(hours=1)
MAX_REMEMBERED = 1000


class FeedState(StrEnum):
    IDLE = "idle"  # nobody to watch
    CONNECTING = "connecting"
    UP = "up"
    DOWN = "down"


@dataclass(frozen=True)
class FeedStatus:
    state: FeedState
    since: datetime


class Health:
    """A short memory of how the data sources are doing, for the Status screen.

    It is kept in memory only: a restart starts with a clean sheet.
    """

    def __init__(self, clock: Clock) -> None:
        self._clock = clock
        self._failures: dict[str, deque[datetime]] = {}
        self._refreshed: dict[str, datetime] = {}
        self._feeds: dict[str, FeedStatus] = {}

    def record_failure(self, game: str) -> None:
        self._failures.setdefault(game, deque(maxlen=MAX_REMEMBERED)).append(self._clock.now())

    def record_refresh(self, game: str) -> None:
        self._refreshed[game] = self._clock.now()

    def failures_last_hour(self, game: str) -> int:
        cutoff = self._clock.now() - WINDOW
        failures = self._failures.get(game)
        if not failures:
            return 0
        while failures and failures[0] < cutoff:
            failures.popleft()
        return len(failures)

    def last_refresh(self, game: str) -> datetime | None:
        return self._refreshed.get(game)

    def set_feed(self, game: str, state: FeedState) -> None:
        """Note the state of a game's match feed. `since` moves only when the state changes."""
        current = self._feeds.get(game)
        if current is None or current.state is not state:
            self._feeds[game] = FeedStatus(state, self._clock.now())

    def feed(self, game: str) -> FeedStatus | None:
        """The state of a game's match feed, or None when the game has none or it has not started."""
        return self._feeds.get(game)
