from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any

from dm4z_bot.core.clock import Clock
from dm4z_bot.core.models import Player, StoredProfile
from dm4z_bot.db.database import Database
from dm4z_bot.db.timefmt import from_db, from_db_or_none, to_db

_COLUMNS = "id, game, account_id, name, fetched_at, checked_at, fetch_failures"


def player_from_row(row: Mapping[str, Any]) -> Player:
    return Player(
        id=row["id"],
        game=row["game"],
        account_id=row["account_id"],
        name=row["name"],
        fetched_at=from_db_or_none(row["fetched_at"]),
        checked_at=from_db_or_none(row["checked_at"]),
        fetch_failures=row["fetch_failures"],
    )


class PlayerRepo:
    """Game accounts the bot knows about, and the latest snapshot of each."""

    def __init__(self, db: Database, clock: Clock) -> None:
        self._db = db
        self._clock = clock

    def _now(self) -> str:
        return to_db(self._clock.now())

    async def upsert(self, game: str, account_id: str, name: str) -> Player:
        """Return the player for a game account, creating it or updating its name."""
        now = self._now()
        async with self._db.transaction():
            await self._db.execute(
                "INSERT INTO players (game, account_id, name, created_at, updated_at) VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT(game, account_id) DO UPDATE SET name = excluded.name, updated_at = excluded.updated_at",
                (game, account_id, name, now, now),
            )
            row = await self._db.fetch_required(
                f"SELECT {_COLUMNS} FROM players WHERE game = ? AND account_id = ?", (game, account_id)
            )
        return player_from_row(row)

    async def get(self, player_id: int) -> Player | None:
        row = await self._db.fetch_one(f"SELECT {_COLUMNS} FROM players WHERE id = ?", (player_id,))
        return player_from_row(row) if row else None

    async def get_by_account(self, game: str, account_id: str) -> Player | None:
        row = await self._db.fetch_one(
            f"SELECT {_COLUMNS} FROM players WHERE game = ? AND account_id = ?", (game, account_id)
        )
        return player_from_row(row) if row else None

    async def save_profile(self, player_id: int, raw: Mapping[str, Any], name: str) -> None:
        """Store a fresh API response and clear the failure count."""
        now = self._now()
        await self._db.execute(
            "UPDATE players SET profile_json = ?, name = ?, fetched_at = ?, checked_at = ?, "
            "fetch_failures = 0, updated_at = ? WHERE id = ?",
            (json.dumps(raw, separators=(",", ":")), name, now, now, now, player_id),
        )

    async def get_profile(self, player_id: int) -> StoredProfile | None:
        row = await self._db.fetch_one(
            "SELECT profile_json, fetched_at FROM players WHERE id = ?", (player_id,)
        )
        if row is None or row["profile_json"] is None or row["fetched_at"] is None:
            return None
        return StoredProfile(raw=json.loads(row["profile_json"]), fetched_at=from_db(row["fetched_at"]))

    async def profiles_for(self, player_ids: Sequence[int]) -> dict[int, StoredProfile]:
        """The stored profile of each of these players that has one."""
        if not player_ids:
            return {}
        marks = ", ".join("?" * len(player_ids))
        rows = await self._db.fetch_all(
            f"SELECT id, profile_json, fetched_at FROM players "
            f"WHERE id IN ({marks}) AND profile_json IS NOT NULL AND fetched_at IS NOT NULL",
            tuple(player_ids),
        )
        return {
            row["id"]: StoredProfile(raw=json.loads(row["profile_json"]), fetched_at=from_db(row["fetched_at"]))
            for row in rows
        }

    async def record_failure(self, player_id: int) -> None:
        """Note a failed refresh, so the player moves to the back of the queue."""
        now = self._now()
        await self._db.execute(
            "UPDATE players SET fetch_failures = fetch_failures + 1, checked_at = ?, updated_at = ? WHERE id = ?",
            (now, now, player_id),
        )

    async def due_for_refresh(self, checked_before: datetime, limit: int, games: Sequence[str]) -> list[Player]:
        """Watched players of the given games not checked since `checked_before`, longest-waiting first.

        A player is watched while a server the bot is in has an active link to it
        or follows it.
        """
        if not games:
            return []
        rows = await self._db.fetch_all(
            f"""
            SELECT {_COLUMNS} FROM players p
            WHERE (p.checked_at IS NULL OR p.checked_at < ?)
              AND p.game IN ({", ".join("?" * len(games))})
              AND (
                EXISTS (
                    SELECT 1 FROM links l
                    JOIN guild_links gl ON gl.link_id = l.id
                    JOIN guilds g ON g.guild_id = gl.guild_id
                    WHERE l.player_id = p.id AND gl.status = 'active' AND g.active = 1
                )
                OR EXISTS (
                    SELECT 1 FROM follows f
                    JOIN guilds g ON g.guild_id = f.guild_id
                    WHERE f.player_id = p.id AND g.active = 1
                )
              )
            ORDER BY p.checked_at IS NOT NULL, p.checked_at, p.id
            LIMIT ?
            """,
            (to_db(checked_before), *games, limit),
        )
        return [player_from_row(row) for row in rows]

    async def ids_by_account(self, game: str, account_ids: Sequence[str]) -> dict[str, int]:
        """The player ID of each of these accounts that the bot knows."""
        if not account_ids:
            return {}
        marks = ", ".join("?" * len(account_ids))
        rows = await self._db.fetch_all(
            f"SELECT id, account_id FROM players WHERE game = ? AND account_id IN ({marks})", (game, *account_ids)
        )
        return {row["account_id"]: row["id"] for row in rows}
