from __future__ import annotations

from collections.abc import Collection, Mapping
from typing import Any

from dm4z_bot.core.clock import Clock
from dm4z_bot.core.models import Guild, GuildGame, MatchFilter, MatchPostMode
from dm4z_bot.db.database import Database
from dm4z_bot.db.timefmt import to_db


def _guild(row: Mapping[str, Any]) -> Guild:
    return Guild(
        guild_id=row["guild_id"],
        mod_channel_id=row["mod_channel_id"],
        approver_role_id=row["approver_role_id"],
        approval_required=bool(row["approval_required"]),
        active=bool(row["active"]),
    )


def _game(row: Mapping[str, Any]) -> GuildGame:
    return GuildGame(
        guild_id=row["guild_id"],
        game=row["game"],
        enabled=bool(row["enabled"]),
        channel_id=row["channel_id"],
        panel_message_id=row["panel_message_id"],
        match_posts=MatchPostMode(row["match_posts"]),
        match_filter=MatchFilter(row["match_filter"]),
        leaderboard_mode=row["leaderboard_mode"],
        weekly_post_dow=row["weekly_post_dow"],
        weekly_post_hour_utc=row["weekly_post_hour_utc"],
        milestones=bool(row["milestones"]),
    )


class GuildRepo:
    """Server-wide settings and the per-game settings of each server."""

    def __init__(self, db: Database, clock: Clock) -> None:
        self._db = db
        self._clock = clock

    def _now(self) -> str:
        return to_db(self._clock.now())

    # -- servers ----------------------------------------------------------------

    async def ensure(self, guild_id: int) -> Guild:
        """Return the server's row, creating it with defaults on first contact."""
        now = self._now()
        await self._db.execute(
            "INSERT INTO guilds (guild_id, created_at, updated_at) VALUES (?, ?, ?) "
            "ON CONFLICT(guild_id) DO NOTHING",
            (guild_id, now, now),
        )
        return _guild(await self._db.fetch_required("SELECT * FROM guilds WHERE guild_id = ?", (guild_id,)))

    async def get(self, guild_id: int) -> Guild | None:
        row = await self._db.fetch_one("SELECT * FROM guilds WHERE guild_id = ?", (guild_id,))
        return _guild(row) if row else None

    async def _set(self, guild_id: int, column: str, value: object) -> None:
        async with self._db.transaction():
            await self.ensure(guild_id)
            await self._db.execute(
                f"UPDATE guilds SET {column} = ?, updated_at = ? WHERE guild_id = ?",
                (value, self._now(), guild_id),
            )

    async def set_mod_channel(self, guild_id: int, channel_id: int | None) -> None:
        await self._set(guild_id, "mod_channel_id", channel_id)

    async def set_approver_role(self, guild_id: int, role_id: int | None) -> None:
        await self._set(guild_id, "approver_role_id", role_id)

    async def set_approval_required(self, guild_id: int, required: bool) -> None:
        await self._set(guild_id, "approval_required", int(required))

    async def set_active(self, guild_id: int, active: bool) -> None:
        """Mark whether the bot is still a member of the server."""
        await self._set(guild_id, "active", int(active))

    async def sync_present(self, present: Collection[int]) -> None:
        """Mark exactly these servers as the ones the bot is in, adding those it has not seen."""
        rows = await self._db.fetch_all("SELECT guild_id, active FROM guilds")
        known = {int(row["guild_id"]): bool(row["active"]) for row in rows}
        for guild_id in present:
            if not known.get(guild_id, False):
                await self.set_active(guild_id, True)
        for guild_id, active in known.items():
            if active and guild_id not in present:
                await self.set_active(guild_id, False)

    async def with_mod_channel(self) -> list[Guild]:
        """Servers the bot is in that have a mod channel."""
        rows = await self._db.fetch_all(
            "SELECT * FROM guilds WHERE active = 1 AND mod_channel_id IS NOT NULL ORDER BY guild_id"
        )
        return [_guild(row) for row in rows]

    async def match_alert_channels(self, game: str) -> list[int]:
        """Mod channels of the servers that have match posts switched on for a game."""
        rows = await self._db.fetch_all(
            "SELECT g.mod_channel_id FROM guilds g "
            "JOIN guild_games gg ON gg.guild_id = g.guild_id AND gg.game = ? "
            "WHERE g.active = 1 AND g.mod_channel_id IS NOT NULL AND gg.enabled = 1 AND gg.match_posts <> 'off' "
            "ORDER BY g.guild_id",
            (game,),
        )
        return [row["mod_channel_id"] for row in rows]

    # -- games per server -------------------------------------------------------

    async def get_game(self, guild_id: int, game: str) -> GuildGame | None:
        row = await self._db.fetch_one(
            "SELECT * FROM guild_games WHERE guild_id = ? AND game = ?", (guild_id, game)
        )
        return _game(row) if row else None

    async def list_games(self, guild_id: int, *, enabled_only: bool = False) -> list[GuildGame]:
        sql = "SELECT * FROM guild_games WHERE guild_id = ?"
        if enabled_only:
            sql += " AND enabled = 1"
        rows = await self._db.fetch_all(sql + " ORDER BY game", (guild_id,))
        return [_game(row) for row in rows]

    async def game_for_channel(self, guild_id: int, channel_id: int) -> GuildGame | None:
        """The enabled game whose channel this is, if any."""
        row = await self._db.fetch_one(
            "SELECT * FROM guild_games WHERE guild_id = ? AND channel_id = ? AND enabled = 1 ORDER BY game",
            (guild_id, channel_id),
        )
        return _game(row) if row else None

    async def enable_game(self, guild_id: int, game: str, channel_id: int) -> GuildGame:
        """Switch a game on for a server, or move it to another channel."""
        now = self._now()
        async with self._db.transaction():
            await self.ensure(guild_id)
            await self._db.execute(
                "INSERT INTO guild_games (guild_id, game, enabled, channel_id, created_at, updated_at) "
                "VALUES (?, ?, 1, ?, ?, ?) "
                "ON CONFLICT(guild_id, game) DO UPDATE SET enabled = 1, "
                "channel_id = excluded.channel_id, updated_at = excluded.updated_at",
                (guild_id, game, channel_id, now, now),
            )
            row = await self._db.fetch_required(
                "SELECT * FROM guild_games WHERE guild_id = ? AND game = ?", (guild_id, game)
            )
        return _game(row)

    async def disable_game(self, guild_id: int, game: str) -> bool:
        """Switch a game off. Returns False when it was not on."""
        result = await self._db.execute(
            "UPDATE guild_games SET enabled = 0, updated_at = ? WHERE guild_id = ? AND game = ? AND enabled = 1",
            (self._now(), guild_id, game),
        )
        return result.rowcount > 0

    async def _update_game(self, guild_id: int, game: str, values: Mapping[str, object]) -> bool:
        assignments = ", ".join(f"{column} = ?" for column in values)
        result = await self._db.execute(
            f"UPDATE guild_games SET {assignments}, updated_at = ? WHERE guild_id = ? AND game = ?",
            (*values.values(), self._now(), guild_id, game),
        )
        return result.rowcount > 0

    async def set_panel_message(self, guild_id: int, game: str, message_id: int | None) -> bool:
        return await self._update_game(guild_id, game, {"panel_message_id": message_id})

    async def set_match_policy(
        self, guild_id: int, game: str, mode: MatchPostMode, match_filter: MatchFilter
    ) -> bool:
        return await self._update_game(
            guild_id, game, {"match_posts": mode.value, "match_filter": match_filter.value}
        )
