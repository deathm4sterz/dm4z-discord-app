from __future__ import annotations

from datetime import datetime

from dm4z_bot.core.clock import Clock
from dm4z_bot.db.database import Database
from dm4z_bot.db.timefmt import to_db


class UsageRepo:
    """Counts of which commands are used where."""

    def __init__(self, db: Database, clock: Clock) -> None:
        self._db = db
        self._clock = clock

    async def record(self, guild_id: int, user_id: int, command: str) -> None:
        await self._db.execute(
            "INSERT INTO command_usage (guild_id, user_id, command, created_at) VALUES (?, ?, ?, ?)",
            (guild_id, user_id, command, to_db(self._clock.now())),
        )

    async def prune(self, before: datetime) -> int:
        result = await self._db.execute("DELETE FROM command_usage WHERE created_at < ?", (to_db(before),))
        return result.rowcount
