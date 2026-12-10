from __future__ import annotations

import asyncio
import contextlib
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta

from dm4z_bot.core.clock import Clock
from dm4z_bot.core.policy import FEED_ALERT_AFTER
from dm4z_bot.db.repos.guilds import GuildRepo
from dm4z_bot.games.base import FeedConnected, FeedLost, GameAdapter, LiveEvent, LiveSource, MatchStarted
from dm4z_bot.games.registry import GameRegistry
from dm4z_bot.services.health import FeedState, Health
from dm4z_bot.services.messenger import Messenger
from dm4z_bot.services.tracker import MatchTracker

logger = logging.getLogger(__name__)

SWEEP_EVERY = timedelta(minutes=10)  # how often every live match is looked up, besides after each connect

FEED_DOWN = "⚠️ The {game} match feed has been unreachable for five minutes. Match posts are paused until it is back."
FEED_BACK = "✅ The {game} match feed is back. Matches that ended in the meantime are being closed."


@dataclass(frozen=True)
class _Listener:
    accounts: tuple[str, ...]
    task: asyncio.Task[None]


class LiveFeeds:
    """Keeps one listener per game on its match feed and hands the events to the tracker.

    `tick` is meant to run every few seconds. It restarts a listener when the
    watched accounts changed, so any number of changes between two ticks cost one
    reconnect. It also retries matches whose result was not out yet, sweeps for
    matches that ended unseen, and tells moderators about a feed that stays down.
    """

    def __init__(
        self,
        tracker: MatchTracker,
        guilds: GuildRepo,
        registry: GameRegistry,
        messenger: Messenger,
        health: Health,
        clock: Clock,
    ) -> None:
        self._tracker = tracker
        self._guilds = guilds
        self._registry = registry
        self._messenger = messenger
        self._health = health
        self._clock = clock
        self._listeners: dict[str, _Listener] = {}
        self._handling: set[asyncio.Future[None]] = set()  # events being handled, finished even if a listener stops
        self._down_since: dict[str, datetime] = {}
        self._alerted: set[str] = set()
        self._swept: dict[str, datetime] = {}
        self._sweep_now: set[str] = set()

    # -- the tick -----------------------------------------------------------------

    async def tick(self) -> None:
        for adapter in self._registry.all():
            source = adapter.matches.live if adapter.matches is not None else None
            if source is None:
                continue
            try:
                await self._tick(adapter, source)
            except Exception:
                logger.exception("The check of the %s match feed failed", adapter.key)

    async def _tick(self, adapter: GameAdapter, source: LiveSource) -> None:
        game = adapter.key
        accounts = await self._tracker.watched(game)
        listener = self._listeners.get(game)
        if listener is None or listener.task.done() or listener.accounts != accounts:
            await self._stop(game)
            if accounts:
                self._start(adapter, source, accounts)
            else:
                self._health.set_feed(game, FeedState.IDLE)
                self._down_since.pop(game, None)
                self._alerted.discard(game)

        await self._alert_if_down(adapter)
        await self._tracker.settle(game)

        now = self._clock.now()
        last_sweep = self._swept.get(game)
        if game in self._sweep_now or last_sweep is None or now - last_sweep >= SWEEP_EVERY:
            self._sweep_now.discard(game)
            self._swept[game] = now
            await self._tracker.sweep(game)

    async def stop(self) -> None:
        """Stop listening and wait for the events already being handled."""
        for game in list(self._listeners):
            await self._stop(game)
        await asyncio.gather(*self._handling, return_exceptions=True)

    # -- listeners ----------------------------------------------------------------

    def _start(self, adapter: GameAdapter, source: LiveSource, accounts: tuple[str, ...]) -> None:
        game = adapter.key
        self._health.set_feed(game, FeedState.CONNECTING)
        self._down_since.setdefault(game, self._clock.now())
        task = asyncio.create_task(self._listen(adapter, source, accounts), name=f"match-feed-{game}")
        self._listeners[game] = _Listener(accounts, task)
        logger.info("Listening to the %s match feed for %d account(s)", game, len(accounts))

    async def _stop(self, game: str) -> None:
        listener = self._listeners.pop(game, None)
        if listener is None:
            return
        listener.task.cancel()
        (outcome,) = await asyncio.gather(listener.task, return_exceptions=True)
        if isinstance(outcome, Exception):
            logger.error("The listener of the %s match feed had stopped: %r", game, outcome)

    async def _listen(self, adapter: GameAdapter, source: LiveSource, accounts: tuple[str, ...]) -> None:
        async with contextlib.aclosing(source.listen(accounts)) as events:
            async for event in events:
                # Shielded: a listener that is stopped for a new watch list must not
                # cut a post off between sending it and recording it.
                work = asyncio.ensure_future(self._handle(adapter, event))
                self._handling.add(work)
                work.add_done_callback(self._handling.discard)
                await asyncio.shield(work)

    async def _handle(self, adapter: GameAdapter, event: LiveEvent) -> None:
        game = adapter.key
        try:
            if isinstance(event, FeedConnected):
                await self._connected(adapter)
            elif isinstance(event, FeedLost):
                self._health.set_feed(game, FeedState.DOWN)
                self._down_since.setdefault(game, self._clock.now())
            elif isinstance(event, MatchStarted):
                await self._tracker.started(game, event.raw)
            else:
                await self._tracker.ended(game, event.match_id)
        except Exception:
            logger.exception("Could not handle %s from the %s match feed", type(event).__name__, game)

    # -- up and down ----------------------------------------------------------------

    async def _connected(self, adapter: GameAdapter) -> None:
        game = adapter.key
        self._health.set_feed(game, FeedState.UP)
        self._down_since.pop(game, None)
        self._sweep_now.add(game)  # matches may have ended while nobody was listening
        if game in self._alerted:
            self._alerted.discard(game)
            await self._tell(adapter, FEED_BACK)

    async def _alert_if_down(self, adapter: GameAdapter) -> None:
        since = self._down_since.get(adapter.key)
        if since is None or adapter.key in self._alerted or self._clock.now() - since < FEED_ALERT_AFTER:
            return
        self._alerted.add(adapter.key)
        await self._tell(adapter, FEED_DOWN)

    async def _tell(self, adapter: GameAdapter, text: str) -> None:
        for channel_id in await self._guilds.match_alert_channels(adapter.key):
            await self._messenger.notice(channel_id, text.format(game=adapter.name))
