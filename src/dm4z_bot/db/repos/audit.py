from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import datetime
from typing import Any

from dm4z_bot.core.clock import Clock
from dm4z_bot.core.models import AuditEntry
from dm4z_bot.db.database import Database
from dm4z_bot.db.timefmt import from_db, to_db


def _entry(row: Mapping[str, Any]) -> AuditEntry:
    return AuditEntry(
        id=row["id"],
        guild_id=row["guild_id"],
        actor_id=row["actor_id"],
        action=row["action"],
        target_user_id=row["target_user_id"],
        game=row["game"],
        detail=json.loads(row["detail_json"]) if row["detail_json"] else {},
        created_at=from_db(row["created_at"]),
    )


class AuditRepo:
    """Who changed what in a server: links, decisions and settings."""

    def __init__(self, db: Database, clock: Clock) -> None:
        self._db = db
        self._clock = clock

    async def record(
        self,
        guild_id: int,
        action: str,
        *,
        actor_id: int | None = None,
        target_user_id: int | None = None,
        game: str | None = None,
        detail: Mapping[str, Any] | None = None,
    ) -> None:
        await self._db.execute(
            "INSERT INTO audit_log (guild_id, actor_id, action, target_user_id, game, detail_json, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                guild_id,
                actor_id,
                action,
                target_user_id,
                game,
                json.dumps(detail, separators=(",", ":")) if detail else None,
                to_db(self._clock.now()),
            ),
        )

    async def recent(self, guild_id: int, limit: int = 20) -> list[AuditEntry]:
        rows = await self._db.fetch_all(
            "SELECT * FROM audit_log WHERE guild_id = ? ORDER BY id DESC LIMIT ?", (guild_id, limit)
        )
        return [_entry(row) for row in rows]

    async def latest(
        self, guild_id: int, action: str, *, target_user_id: int, game: str
    ) -> AuditEntry | None:
        """The newest entry of one kind about one member and game, such as their last denial."""
        row = await self._db.fetch_one(
            "SELECT * FROM audit_log WHERE guild_id = ? AND action = ? AND target_user_id = ? AND game = ? "
            "ORDER BY id DESC LIMIT 1",
            (guild_id, action, target_user_id, game),
        )
        return _entry(row) if row else None

    async def prune(self, before: datetime) -> int:
        result = await self._db.execute("DELETE FROM audit_log WHERE created_at < ?", (to_db(before),))
        return result.rowcount
