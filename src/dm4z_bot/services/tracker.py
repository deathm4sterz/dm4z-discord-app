from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator, Hashable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from dm4z_bot.core.clock import Clock
from dm4z_bot.core.models import MatchRecord, MatchStatus, PostState, Watcher
from dm4z_bot.core.policy import UNRESOLVED_AFTER, match_wanted
from dm4z_bot.db.repos.links import LinkRepo
from dm4z_bot.db.repos.matches import MatchRepo
from dm4z_bot.db.repos.players import PlayerRepo
from dm4z_bot.games.base import GameAdapter, Match, MatchRenderContext, MatchSupport, SchemaError
from dm4z_bot.games.http import UpstreamError
from dm4z_bot.games.registry import GameRegistry
from dm4z_bot.services.health import Health
from dm4z_bot.services.messenger import MessageRef, Messenger

logger = logging.getLogger(__name__)


class KeyedLocks:
    """One lock per key, forgotten as soon as nobody holds or waits for it."""

    def __init__(self) -> None:
        self._locks: dict[Hashable, tuple[asyncio.Lock, list[int]]] = {}

    @contextlib.asynccontextmanager
    async def hold(self, key: Hashable) -> AsyncIterator[None]:
        lock, users = self._locks.setdefault(key, (asyncio.Lock(), [0]))
        users[0] += 1
        try:
            async with lock:
                yield
        finally:
            users[0] -= 1
            if not users[0]:
                del self._locks[key]

    def __len__(self) -> int:
        return len(self._locks)


@dataclass(frozen=True)
class LiveMatch:
    """A match in progress, as one server sees it."""

    adapter: GameAdapter
    match: Match
    context: MatchRenderContext


def _wanted(match: Match, members: Sequence[Watcher]) -> bool:
    if not members:
        return False
    accounts = {member.account_id for member in members}
    return match_wanted(members[0].match_filter, ranked=match.ranked, members=len(accounts))


class MatchTracker:
    """Turns match events into one post per match and server, and closes each post with the result.

    Every step can be repeated safely. A post is recorded before it is sent, a
    match is marked closed only after its posts were redrawn, and work on one
    match never overlaps with other work on the same match.
    """

    def __init__(
        self,
        matches: MatchRepo,
        links: LinkRepo,
        players: PlayerRepo,
        registry: GameRegistry,
        messenger: Messenger,
        health: Health,
        clock: Clock,
    ) -> None:
        self._matches = matches
        self._links = links
        self._players = players
        self._registry = registry
        self._messenger = messenger
        self._health = health
        self._clock = clock
        self._locks = KeyedLocks()
        self._ended: set[tuple[str, str]] = set()  # matches the feed reported over that still lack a result

    # -- helpers ------------------------------------------------------------------

    def _support(self, game: str) -> MatchSupport | None:
        adapter = self._registry.get(game)
        return adapter.matches if adapter is not None else None

    def _parse(self, support: MatchSupport, game: str, raw: Mapping[str, Any]) -> Match | None:
        try:
            return support.parse_match(raw)
        except SchemaError as error:
            self._health.record_failure(game)
            logger.warning("A %s match record could not be read: %s", game, error)
            return None

    async def _members(self, match: Match) -> dict[int, list[Watcher]]:
        """The members in a match whose posts are on, by server."""
        by_guild: dict[int, list[Watcher]] = {}
        for watcher in await self._links.watchers(match.game, sorted(match.account_ids)):
            by_guild.setdefault(watcher.guild_id, []).append(watcher)
        return by_guild

    async def _context(self, members: Sequence[Watcher]) -> MatchRenderContext:
        return MatchRenderContext(
            members={member.account_id: member.user_id for member in members},
            emojis=await self._messenger.emojis(),
        )

    # -- what the feed reports ------------------------------------------------------

    async def watched(self, game: str) -> tuple[str, ...]:
        """The accounts whose matches some server wants posted."""
        return await self._links.watched_accounts(game)

    async def started(self, game: str, raw: Mapping[str, Any]) -> None:
        """Post a running match in every server that wants it and has no post for it yet."""
        support = self._support(game)
        if support is None:
            return
        match = self._parse(support, game, raw)
        if match is None or match.finished_at is not None:
            return

        async with self._locks.hold((game, match.match_id)):
            audience = {
                guild_id: members
                for guild_id, members in (await self._members(match)).items()
                if _wanted(match, members)
            }
            if not audience:
                return
            record, _ = await self._matches.open(game, match.match_id, raw, match.started_at)
            if record.status is not MatchStatus.LIVE:
                return
            for guild_id, members in audience.items():
                channel_id = members[0].channel_id
                if not await self._matches.claim_post(record.id, guild_id, channel_id):
                    continue
                message = support.render_match(match, await self._context(members), final=False)
                message_id = await self._messenger.post_match(channel_id, message)
                if message_id is None:
                    await self._matches.set_post_state(record.id, guild_id, PostState.FAILED)
                else:
                    await self._matches.post_sent(record.id, guild_id, message_id)

    async def ended(self, game: str, match_id: str) -> None:
        """Close a match the feed reported over. If its result is not out yet, `settle` tries again."""
        record = await self._matches.get(game, match_id)
        if record is None or record.status is not MatchStatus.LIVE:
            return
        self._ended.add((game, match_id))
        await self._close(record)

    # -- closing ------------------------------------------------------------------

    async def settle(self, game: str) -> None:
        """Try again to close the matches the feed reported over."""
        if not any(ended_game == game for ended_game, _ in self._ended):
            return
        for record in await self._matches.live(game):
            if (game, record.external_id) in self._ended:
                await self._close_safely(record)

    async def sweep(self, game: str) -> None:
        """Look up every match still marked live.

        This closes matches that ended while the bot or the feed was down, and
        matches of players who are no longer watched.
        """
        for record in await self._matches.live(game):
            await self._close_safely(record)

    async def recover(self) -> None:
        """Tidy up after a stop of the bot. Call once at startup, before any event is handled."""
        abandoned = await self._matches.fail_unsent()
        if abandoned:
            logger.warning("%d match post(s) were being sent when the bot stopped", abandoned)

    async def _close_safely(self, record: MatchRecord) -> None:
        try:
            await self._close(record)
        except Exception:
            logger.exception("Could not close %s match %s", record.game, record.external_id)

    async def _result(self, support: MatchSupport, record: MatchRecord) -> tuple[dict[str, Any], Match] | None:
        """The final record of a match, or None while there is none."""
        try:
            raw = await support.fetch_match_raw(record.external_id)
        except UpstreamError as error:
            self._health.record_failure(record.game)
            logger.info("The result of %s match %s could not be fetched: %s", record.game, record.external_id, error)
            return None
        if raw is None:
            return None
        match = self._parse(support, record.game, raw)
        if match is None or match.finished_at is None:
            return None
        return raw, match

    async def _close(self, record: MatchRecord) -> None:
        support = self._support(record.game)
        if support is None:
            return
        key = (record.game, record.external_id)
        async with self._locks.hold(key):
            current = await self._matches.get(*key)
            if current is None or current.status is not MatchStatus.LIVE:
                self._ended.discard(key)
                return

            result = await self._result(support, current)
            if result is not None:
                raw, match = result
                await self._redraw(support, current, match)
                await self._matches.finish(current.id, raw, match.finished_at or self._clock.now())
                ids = await self._players.ids_by_account(current.game, sorted(match.account_ids))
                await self._matches.record_players(
                    current.id,
                    [(ids[player.account_id], player.team, player.won) for player in match.players
                     if player.account_id in ids],
                )
                self._ended.discard(key)
                await support.finished(match)
            elif self._clock.now() - (current.started_at or current.created_at) >= UNRESOLVED_AFTER:
                await self._redraw(support, current, self._parse(support, current.game, current.raw))
                await self._matches.close_unresolved(current.id)
                self._ended.discard(key)

    async def _redraw(self, support: MatchSupport, record: MatchRecord, match: Match | None) -> None:
        """Replace each live post of a match with its closing card."""
        members = await self._members(match) if match is not None else {}
        for post in await self._matches.posts(record.id):
            if post.state is not PostState.LIVE or post.message_id is None:
                continue
            redrawn = False
            if match is not None:
                message = support.render_match(match, await self._context(members.get(post.guild_id, ())), final=True)
                redrawn = await self._messenger.update_match(MessageRef(post.channel_id, post.message_id), message)
            await self._matches.set_post_state(
                record.id, post.guild_id, PostState.FINAL if redrawn else PostState.FAILED
            )

    # -- reading ------------------------------------------------------------------

    async def live_in_guild(self, guild_id: int, game: str | None = None) -> list[LiveMatch]:
        """Matches in progress that a server's members are in, oldest first."""
        found: list[LiveMatch] = []
        for adapter in self._registry.all():
            if adapter.matches is None or game not in (None, adapter.key):
                continue
            for record in await self._matches.live(adapter.key):
                match = self._parse(adapter.matches, adapter.key, record.raw)
                if match is None:
                    continue
                members = (await self._members(match)).get(guild_id, [])
                if _wanted(match, members):
                    found.append(LiveMatch(adapter, match, await self._context(members)))
        return found
