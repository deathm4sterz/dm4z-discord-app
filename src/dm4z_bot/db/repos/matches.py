from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any

from dm4z_bot.core.clock import Clock
from dm4z_bot.core.models import MatchPost, MatchRecord, MatchStatus, PostState
from dm4z_bot.db.database import Database
from dm4z_bot.db.timefmt import from_db, from_db_or_none, to_db

_COLUMNS = "id, game, external_id, status, started_at, finished_at, data_json, result_json, created_at"
_POST_COLUMNS = "match_id, guild_id, channel_id, message_id, state"


def _match(row: Mapping[str, Any]) -> MatchRecord:
    return MatchRecord(
        id=row["id"],
        game=row["game"],
        external_id=row["external_id"],
        status=MatchStatus(row["status"]),
        started_at=from_db_or_none(row["started_at"]),
        finished_at=from_db_or_none(row["finished_at"]),
        raw=json.loads(row["result_json"] or row["data_json"]),
        created_at=from_db(row["created_at"]),
    )


def _post(row: Mapping[str, Any]) -> MatchPost:
    return MatchPost(
        match_id=row["match_id"],
        guild_id=row["guild_id"],
        channel_id=row["channel_id"],
        message_id=row["message_id"],
        state=PostState(row["state"]),
    )


def _json(raw: Mapping[str, Any]) -> str:
    return json.dumps(raw, separators=(",", ":"))


class MatchRepo:
    """Matches the bot has seen and the message each one has in each server.

    The unique keys do the work here: one row per match, and one post per match
    and server. A second copy of an event finds the row already there.
    """

    def __init__(self, db: Database, clock: Clock) -> None:
        self._db = db
        self._clock = clock

    def _now(self) -> str:
        return to_db(self._clock.now())

    # -- matches ------------------------------------------------------------------

    async def open(
        self, game: str, external_id: str, raw: Mapping[str, Any], started_at: datetime | None
    ) -> tuple[MatchRecord, bool]:
        """Return the record of a match, creating it as live. The flag says whether it is new."""
        now = self._now()
        async with self._db.transaction():
            result = await self._db.execute(
                "INSERT INTO matches (game, external_id, status, started_at, data_json, created_at, updated_at) "
                "VALUES (?, ?, 'live', ?, ?, ?, ?) ON CONFLICT(game, external_id) DO NOTHING",
                (game, external_id, to_db(started_at) if started_at else None, _json(raw), now, now),
            )
            row = await self._db.fetch_required(
                f"SELECT {_COLUMNS} FROM matches WHERE game = ? AND external_id = ?", (game, external_id)
            )
        return _match(row), result.rowcount > 0

    async def get(self, game: str, external_id: str) -> MatchRecord | None:
        row = await self._db.fetch_one(
            f"SELECT {_COLUMNS} FROM matches WHERE game = ? AND external_id = ?", (game, external_id)
        )
        return _match(row) if row else None

    async def live(self, game: str) -> list[MatchRecord]:
        """Matches of a game that have not been closed, oldest first."""
        rows = await self._db.fetch_all(
            f"SELECT {_COLUMNS} FROM matches WHERE game = ? AND status = 'live' ORDER BY id", (game,)
        )
        return [_match(row) for row in rows]

    async def finish(self, match_id: int, result: Mapping[str, Any], finished_at: datetime) -> bool:
        """Close a live match with its result. Returns False when it was already closed."""
        outcome = await self._db.execute(
            "UPDATE matches SET status = 'finished', finished_at = ?, result_json = ?, updated_at = ? "
            "WHERE id = ? AND status = 'live'",
            (to_db(finished_at), _json(result), self._now(), match_id),
        )
        return outcome.rowcount > 0

    async def close_unresolved(self, match_id: int) -> bool:
        """Close a live match whose result could not be found."""
        outcome = await self._db.execute(
            "UPDATE matches SET status = 'unresolved', updated_at = ? WHERE id = ? AND status = 'live'",
            (self._now(), match_id),
        )
        return outcome.rowcount > 0

    async def record_players(self, match_id: int, players: Sequence[tuple[int, int | None, bool | None]]) -> None:
        """Note who played and who won, as `(player ID, team, won)`, for head-to-head records."""
        async with self._db.transaction():
            for player_id, team, won in players:
                await self._db.execute(
                    "INSERT INTO match_players (match_id, player_id, team, won) VALUES (?, ?, ?, ?) "
                    "ON CONFLICT(match_id, player_id) DO UPDATE SET team = excluded.team, won = excluded.won",
                    (match_id, player_id, team, None if won is None else int(won)),
                )

    # -- posts --------------------------------------------------------------------

    async def claim_post(self, match_id: int, guild_id: int, channel_id: int) -> bool:
        """Reserve a server's post for a match before sending it.

        Returns False when the server already has a post or one is being sent. A
        post whose sending failed can be claimed again.
        """
        now = self._now()
        result = await self._db.execute(
            "INSERT INTO match_posts (match_id, guild_id, channel_id, state, created_at, updated_at) "
            "VALUES (?, ?, ?, 'sending', ?, ?) "
            "ON CONFLICT(match_id, guild_id) DO UPDATE SET state = 'sending', "
            "channel_id = excluded.channel_id, message_id = NULL, updated_at = excluded.updated_at "
            "WHERE match_posts.state = 'failed' AND match_posts.message_id IS NULL",
            (match_id, guild_id, channel_id, now, now),
        )
        return result.rowcount > 0

    async def post_sent(self, match_id: int, guild_id: int, message_id: int) -> None:
        await self._db.execute(
            "UPDATE match_posts SET message_id = ?, state = 'live', updated_at = ? WHERE match_id = ? AND guild_id = ?",
            (message_id, self._now(), match_id, guild_id),
        )

    async def set_post_state(self, match_id: int, guild_id: int, state: PostState) -> None:
        await self._db.execute(
            "UPDATE match_posts SET state = ?, updated_at = ? WHERE match_id = ? AND guild_id = ?",
            (state.value, self._now(), match_id, guild_id),
        )

    async def posts(self, match_id: int) -> list[MatchPost]:
        rows = await self._db.fetch_all(
            f"SELECT {_POST_COLUMNS} FROM match_posts WHERE match_id = ? ORDER BY guild_id", (match_id,)
        )
        return [_post(row) for row in rows]

    async def fail_unsent(self) -> int:
        """Give up on posts that were claimed but never sent, as a stop of the bot leaves them."""
        result = await self._db.execute(
            "UPDATE match_posts SET state = 'failed', updated_at = ? WHERE state = 'sending'", (self._now(),)
        )
        return result.rowcount
