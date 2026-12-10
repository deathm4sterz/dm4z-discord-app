from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any

from dm4z_bot.core.clock import Clock
from dm4z_bot.core.models import GuildLink, Link, LinkDetails, LinkStatus, MatchFilter, Watcher
from dm4z_bot.db.database import Database
from dm4z_bot.db.repos.players import player_from_row
from dm4z_bot.db.timefmt import from_db, from_db_or_none, to_db

_DETAILS_SELECT = """
SELECT gl.id AS guild_link_id, gl.link_id, gl.guild_id, gl.status, gl.match_posts,
       gl.match_posts_locked_by, gl.requested_at, gl.reviewed_by, gl.reviewed_at, gl.deny_reason,
       gl.mod_channel_id, gl.mod_message_id, gl.reminded_at,
       l.user_id, l.game, l.player_id, l.created_at AS link_created_at,
       p.account_id, p.name, p.fetched_at, p.checked_at, p.fetch_failures
FROM guild_links gl
JOIN links l ON l.id = gl.link_id
JOIN players p ON p.id = l.player_id
"""

# Links that produce match posts: active, switched on by the member, in a server that is
# still there, has the game set up in a channel and allows match posts.
_WATCH_FROM = """
FROM guild_links gl
JOIN links l ON l.id = gl.link_id
JOIN players p ON p.id = l.player_id
JOIN guilds g ON g.guild_id = gl.guild_id
JOIN guild_games gg ON gg.guild_id = gl.guild_id AND gg.game = l.game
WHERE l.game = ? AND gl.status = 'active' AND gl.match_posts = 1 AND g.active = 1
  AND gg.enabled = 1 AND gg.channel_id IS NOT NULL AND gg.match_posts <> 'off'
"""


def _link(row: Mapping[str, Any]) -> Link:
    return Link(
        id=row["id"],
        user_id=row["user_id"],
        game=row["game"],
        player_id=row["player_id"],
        created_at=from_db(row["created_at"]),
    )


def _guild_link(row: Mapping[str, Any]) -> GuildLink:
    return GuildLink(
        id=row["id"],
        link_id=row["link_id"],
        guild_id=row["guild_id"],
        status=LinkStatus(row["status"]),
        match_posts=bool(row["match_posts"]),
        match_posts_locked_by=row["match_posts_locked_by"],
        requested_at=from_db(row["requested_at"]),
        reviewed_by=row["reviewed_by"],
        reviewed_at=from_db_or_none(row["reviewed_at"]),
        deny_reason=row["deny_reason"],
        mod_channel_id=row["mod_channel_id"],
        mod_message_id=row["mod_message_id"],
        reminded_at=from_db_or_none(row["reminded_at"]),
    )


def _details(row: Mapping[str, Any]) -> LinkDetails:
    return LinkDetails(
        guild_link=_guild_link({**row, "id": row["guild_link_id"]}),
        link=_link({**row, "id": row["link_id"], "created_at": row["link_created_at"]}),
        player=player_from_row({**row, "id": row["player_id"]}),
    )


class LinkRepo:
    """Who owns which game account, and where each link is used."""

    def __init__(self, db: Database, clock: Clock) -> None:
        self._db = db
        self._clock = clock

    def _now(self) -> str:
        return to_db(self._clock.now())

    # -- links: one per person and game -------------------------------------------

    async def get_link(self, user_id: int, game: str) -> Link | None:
        row = await self._db.fetch_one(
            "SELECT * FROM links WHERE user_id = ? AND game = ?", (user_id, game)
        )
        return _link(row) if row else None

    async def links_for_user(self, user_id: int) -> list[Link]:
        rows = await self._db.fetch_all("SELECT * FROM links WHERE user_id = ? ORDER BY game", (user_id,))
        return [_link(row) for row in rows]

    async def create_link(self, user_id: int, game: str, player_id: int) -> Link:
        """Create a person's link for a game. Fails if they already have one."""
        now = self._now()
        result = await self._db.execute(
            "INSERT INTO links (user_id, game, player_id, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
            (user_id, game, player_id, now, now),
        )
        return _link(await self._db.fetch_required("SELECT * FROM links WHERE id = ?", (result.lastrowid,)))

    async def set_player(self, link_id: int, player_id: int) -> None:
        """Point a link at another game account."""
        await self._db.execute(
            "UPDATE links SET player_id = ?, updated_at = ? WHERE id = ?", (player_id, self._now(), link_id)
        )

    async def delete_link(self, link_id: int) -> bool:
        """Remove a link everywhere. Its server links go with it."""
        result = await self._db.execute("DELETE FROM links WHERE id = ?", (link_id,))
        return result.rowcount > 0

    async def claims(self, player_id: int) -> list[Link]:
        """Every person who has linked this game account, in any server."""
        rows = await self._db.fetch_all("SELECT * FROM links WHERE player_id = ? ORDER BY id", (player_id,))
        return [_link(row) for row in rows]

    # -- server links: opt-in and approval per server -----------------------------

    async def get_guild_link(self, link_id: int, guild_id: int) -> GuildLink | None:
        row = await self._db.fetch_one(
            "SELECT * FROM guild_links WHERE link_id = ? AND guild_id = ?", (link_id, guild_id)
        )
        return _guild_link(row) if row else None

    async def request(
        self, link_id: int, guild_id: int, *, status: LinkStatus, match_posts: bool
    ) -> GuildLink:
        """Start using a link in a server, or ask again after a denial.

        An earlier decision and its request card are forgotten. A moderator's
        match-post lock survives and keeps match posts off.
        """
        now = self._now()
        async with self._db.transaction():
            await self._db.execute(
                "INSERT INTO guild_links (link_id, guild_id, status, match_posts, requested_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(link_id, guild_id) DO UPDATE SET status = excluded.status, "
                "match_posts = CASE WHEN guild_links.match_posts_locked_by IS NULL "
                "THEN excluded.match_posts ELSE 0 END, "
                "requested_at = excluded.requested_at, reviewed_by = NULL, reviewed_at = NULL, "
                "deny_reason = NULL, mod_channel_id = NULL, mod_message_id = NULL, reminded_at = NULL, "
                "updated_at = excluded.updated_at",
                (link_id, guild_id, status.value, int(match_posts), now, now),
            )
            row = await self._db.fetch_required(
                "SELECT * FROM guild_links WHERE link_id = ? AND guild_id = ?", (link_id, guild_id)
            )
        return _guild_link(row)

    async def decide(
        self, guild_link_id: int, *, status: LinkStatus, reviewed_by: int, reason: str | None = None
    ) -> bool:
        """Approve or deny a pending request. Returns False if it was already decided."""
        now = self._now()
        result = await self._db.execute(
            "UPDATE guild_links SET status = ?, reviewed_by = ?, reviewed_at = ?, deny_reason = ?, "
            "updated_at = ? WHERE id = ? AND status = 'pending'",
            (status.value, reviewed_by, now, reason, now, guild_link_id),
        )
        return result.rowcount > 0

    async def set_mod_message(
        self, guild_link_id: int, channel_id: int | None, message_id: int | None
    ) -> None:
        """Remember which message in the mod channel is this request's card."""
        await self._db.execute(
            "UPDATE guild_links SET mod_channel_id = ?, mod_message_id = ?, updated_at = ? WHERE id = ?",
            (channel_id, message_id, self._now(), guild_link_id),
        )

    async def set_match_posts(self, guild_link_id: int, enabled: bool) -> bool:
        """Switch a member's match posts. Returns False when a moderator's lock prevents it."""
        result = await self._db.execute(
            "UPDATE guild_links SET match_posts = ?, updated_at = ? "
            "WHERE id = ? AND (match_posts_locked_by IS NULL OR ? = 0)",
            (int(enabled), self._now(), guild_link_id, int(enabled)),
        )
        return result.rowcount > 0

    async def lock_match_posts(self, guild_link_id: int, moderator_id: int | None) -> None:
        """Switch a member's match posts off as a moderator, or lift that lock with None."""
        if moderator_id is None:
            sql = "UPDATE guild_links SET match_posts_locked_by = NULL, updated_at = ? WHERE id = ?"
            params: tuple[object, ...] = (self._now(), guild_link_id)
        else:
            sql = (
                "UPDATE guild_links SET match_posts = 0, match_posts_locked_by = ?, updated_at = ? WHERE id = ?"
            )
            params = (moderator_id, self._now(), guild_link_id)
        await self._db.execute(sql, params)

    async def delete_guild_link(self, guild_link_id: int) -> bool:
        result = await self._db.execute("DELETE FROM guild_links WHERE id = ?", (guild_link_id,))
        return result.rowcount > 0

    async def remove_member(self, guild_id: int, user_id: int) -> int:
        """Stop using all of a person's links in one server, as when they leave it."""
        result = await self._db.execute(
            "DELETE FROM guild_links WHERE guild_id = ? "
            "AND link_id IN (SELECT id FROM links WHERE user_id = ?)",
            (guild_id, user_id),
        )
        return result.rowcount

    # -- joined views -------------------------------------------------------------

    async def details(self, guild_link_id: int) -> LinkDetails | None:
        row = await self._db.fetch_one(_DETAILS_SELECT + "WHERE gl.id = ?", (guild_link_id,))
        return _details(row) if row else None

    async def find_by_mod_message(self, message_id: int) -> LinkDetails | None:
        """The request whose card is the given mod-channel message."""
        row = await self._db.fetch_one(_DETAILS_SELECT + "WHERE gl.mod_message_id = ?", (message_id,))
        return _details(row) if row else None

    async def for_guild(
        self,
        guild_id: int,
        *,
        game: str | None = None,
        status: LinkStatus | None = None,
        user_id: int | None = None,
        match_posts: bool = False,
    ) -> list[LinkDetails]:
        """Links used in a server, oldest request first.

        `match_posts` keeps only the links that produce match posts: active, with the switch on.
        """
        sql = _DETAILS_SELECT + "WHERE gl.guild_id = ?"
        params: list[object] = [guild_id]
        if game is not None:
            sql += " AND l.game = ?"
            params.append(game)
        if status is not None:
            sql += " AND gl.status = ?"
            params.append(status.value)
        if user_id is not None:
            sql += " AND l.user_id = ?"
            params.append(user_id)
        if match_posts:
            sql += " AND gl.status = 'active' AND gl.match_posts = 1"
        rows = await self._db.fetch_all(sql + " ORDER BY gl.requested_at, gl.id", params)
        return [_details(row) for row in rows]

    async def for_member(self, guild_id: int, user_id: int) -> list[LinkDetails]:
        rows = await self._db.fetch_all(
            _DETAILS_SELECT + "WHERE gl.guild_id = ? AND l.user_id = ? ORDER BY l.game", (guild_id, user_id)
        )
        return [_details(row) for row in rows]

    async def claims_in_guild(self, player_id: int, guild_id: int) -> list[LinkDetails]:
        """Links to one game account within a server, to spot two members claiming it."""
        rows = await self._db.fetch_all(
            _DETAILS_SELECT + "WHERE l.player_id = ? AND gl.guild_id = ? ORDER BY gl.id", (player_id, guild_id)
        )
        return [_details(row) for row in rows]

    async def claimed_elsewhere(self, player_id: int, guild_id: int, user_id: int) -> bool:
        """Whether someone else uses a link to this game account in another server."""
        row = await self._db.fetch_one(
            "SELECT 1 FROM guild_links gl JOIN links l ON l.id = gl.link_id "
            "WHERE l.player_id = ? AND gl.guild_id != ? AND l.user_id != ? AND gl.status != 'denied' LIMIT 1",
            (player_id, guild_id, user_id),
        )
        return row is not None

    async def for_link(self, link_id: int) -> list[LinkDetails]:
        """Every server one link is used in."""
        rows = await self._db.fetch_all(_DETAILS_SELECT + "WHERE gl.link_id = ? ORDER BY gl.guild_id", (link_id,))
        return [_details(row) for row in rows]

    async def counts(self, guild_id: int) -> dict[LinkStatus, int]:
        """How many links a server has in each state."""
        rows = await self._db.fetch_all(
            "SELECT status, COUNT(*) AS total FROM guild_links WHERE guild_id = ? GROUP BY status", (guild_id,)
        )
        found = {LinkStatus(row["status"]): row["total"] for row in rows}
        return {status: found.get(status, 0) for status in LinkStatus}

    # -- reminders ----------------------------------------------------------------

    async def overdue_requests(self, requested_before: datetime, reminded_before: datetime) -> list[LinkDetails]:
        """Pending requests that have waited too long and were not mentioned in a recent reminder.

        Only servers the bot is still in are included.
        """
        rows = await self._db.fetch_all(
            _DETAILS_SELECT + "JOIN guilds g ON g.guild_id = gl.guild_id "
            "WHERE gl.status = 'pending' AND g.active = 1 AND gl.requested_at < ? "
            "AND (gl.reminded_at IS NULL OR gl.reminded_at < ?) ORDER BY gl.guild_id, gl.requested_at, gl.id",
            (to_db(requested_before), to_db(reminded_before)),
        )
        return [_details(row) for row in rows]

    async def pending_without_card(self) -> list[LinkDetails]:
        """Pending requests that no mod-channel card shows, oldest first within each server."""
        rows = await self._db.fetch_all(
            _DETAILS_SELECT + "WHERE gl.status = 'pending' AND gl.mod_message_id IS NULL "
            "ORDER BY gl.guild_id, gl.requested_at, gl.id"
        )
        return [_details(row) for row in rows]

    async def mark_reminded(self, guild_link_ids: Sequence[int]) -> None:
        now = self._now()
        async with self._db.transaction():
            for guild_link_id in guild_link_ids:
                await self._db.execute(
                    "UPDATE guild_links SET reminded_at = ?, updated_at = ? WHERE id = ?",
                    (now, now, guild_link_id),
                )

    # -- match posts --------------------------------------------------------------

    async def watched_accounts(self, game: str) -> tuple[str, ...]:
        """Account IDs whose matches at least one server wants posted, in a stable order."""
        rows = await self._db.fetch_all(
            "SELECT DISTINCT p.account_id" + _WATCH_FROM + " ORDER BY p.account_id", (game,)
        )
        return tuple(row["account_id"] for row in rows)

    async def watchers(self, game: str, account_ids: Sequence[str]) -> list[Watcher]:
        """Who wants a match with these accounts posted, and in which server and channel."""
        if not account_ids:
            return []
        rows = await self._db.fetch_all(
            "SELECT gl.guild_id, l.user_id, p.account_id, gg.channel_id, gg.match_filter"
            + _WATCH_FROM
            + f" AND p.account_id IN ({', '.join('?' * len(account_ids))}) ORDER BY gl.guild_id, gl.id",
            (game, *account_ids),
        )
        return [
            Watcher(
                guild_id=row["guild_id"],
                user_id=row["user_id"],
                account_id=row["account_id"],
                channel_id=row["channel_id"],
                match_filter=MatchFilter(row["match_filter"]),
            )
            for row in rows
        ]
