from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Any

from dm4z_bot.core.clock import Clock
from dm4z_bot.core.models import RatingPoint
from dm4z_bot.db.database import Database
from dm4z_bot.db.timefmt import from_db, to_db


def _point(row: Mapping[str, Any]) -> RatingPoint:
    return RatingPoint(
        mode=row["mode"],
        recorded_at=from_db(row["recorded_at"]),
        rating=row["rating"],
        wins=row["wins"],
        losses=row["losses"],
    )


class RatingHistoryRepo:
    """Ratings over time. Callers add a point only when something changed."""

    def __init__(self, db: Database, clock: Clock) -> None:
        self._db = db
        self._clock = clock

    async def record(
        self, player_id: int, mode: str, *, rating: int | None, wins: int | None, losses: int | None
    ) -> None:
        await self._db.execute(
            "INSERT OR REPLACE INTO rating_history (player_id, mode, recorded_at, rating, wins, losses) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (player_id, mode, to_db(self._clock.now()), rating, wins, losses),
        )

    async def latest(self, player_id: int) -> dict[str, RatingPoint]:
        """The most recent point of each mode, keyed by mode."""
        rows = await self._db.fetch_all(
            "SELECT h.mode, h.recorded_at, h.rating, h.wins, h.losses FROM rating_history h "
            "WHERE h.player_id = ? AND h.recorded_at = ("
            "SELECT MAX(recorded_at) FROM rating_history WHERE player_id = h.player_id AND mode = h.mode)",
            (player_id,),
        )
        return {row["mode"]: _point(row) for row in rows}

    async def at_or_before(self, player_id: int, mode: str, moment: datetime) -> RatingPoint | None:
        """The point that was current at `moment`, for movement over a period."""
        row = await self._db.fetch_one(
            "SELECT mode, recorded_at, rating, wins, losses FROM rating_history "
            "WHERE player_id = ? AND mode = ? AND recorded_at <= ? ORDER BY recorded_at DESC LIMIT 1",
            (player_id, mode, to_db(moment)),
        )
        return _point(row) if row else None
