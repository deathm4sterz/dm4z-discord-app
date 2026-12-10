from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from dm4z_bot.core.clock import Clock
from dm4z_bot.core.models import Player
from dm4z_bot.core.policy import SNAPSHOT_MAX_AGE, is_fresh
from dm4z_bot.db.repos.history import RatingHistoryRepo
from dm4z_bot.db.repos.players import PlayerRepo
from dm4z_bot.games.base import GameAdapter, PlayerNotFound, ProfileSnapshot
from dm4z_bot.games.http import UpstreamError
from dm4z_bot.games.registry import GameRegistry
from dm4z_bot.services.health import Health

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class FetchedProfile:
    """A profile straight from the game's API: what to store, and what it means."""

    raw: dict[str, Any]
    snapshot: ProfileSnapshot


@dataclass(frozen=True)
class ProfileView:
    snapshot: ProfileSnapshot
    fetched_at: datetime
    outdated: bool  # the data source failed, so this is the last stored copy


@dataclass(frozen=True)
class RefreshReport:
    refreshed: int
    failed: int


class ProfileService:
    """Fetches, stores and serves player profiles."""

    def __init__(
        self,
        players: PlayerRepo,
        history: RatingHistoryRepo,
        registry: GameRegistry,
        health: Health,
        clock: Clock,
    ) -> None:
        self._players = players
        self._history = history
        self._registry = registry
        self._health = health
        self._clock = clock

    async def fetch(self, adapter: GameAdapter, account_id: str) -> FetchedProfile:
        """Fetch a profile without storing it. Raises PlayerNotFound or UpstreamError."""
        try:
            raw = await adapter.fetch_profile_raw(account_id)
            return FetchedProfile(raw, adapter.parse_profile(raw))
        except UpstreamError:
            self._health.record_failure(adapter.key)
            raise

    async def store(self, player: Player, fetched: FetchedProfile) -> None:
        """Save a fetched profile and add rating-history points for what changed."""
        snapshot = fetched.snapshot
        await self._players.save_profile(player.id, fetched.raw, snapshot.name)
        latest = await self._history.latest(player.id)
        for rating in snapshot.ratings:
            previous = latest.get(rating.mode)
            current = (rating.rating, rating.wins, rating.losses)
            if previous is None or (previous.rating, previous.wins, previous.losses) != current:
                await self._history.record(
                    player.id, rating.mode, rating=rating.rating, wins=rating.wins, losses=rating.losses
                )

    async def refresh(self, player: Player) -> FetchedProfile:
        adapter = self._registry.require(player.game)
        fetched = await self.fetch(adapter, player.account_id)
        await self.store(player, fetched)
        return fetched

    def _parse_stored(self, player: Player, raw: Mapping[str, Any]) -> ProfileSnapshot | None:
        try:
            return self._registry.require(player.game).parse_profile(raw)
        except UpstreamError:
            logger.warning("Stored profile of player %d (%s) cannot be read", player.id, player.game)
            return None

    async def stored(self, player: Player) -> ProfileView | None:
        """The last stored profile, however old."""
        stored = await self._players.get_profile(player.id)
        snapshot = self._parse_stored(player, stored.raw) if stored else None
        if stored is None or snapshot is None:
            return None
        return ProfileView(snapshot, stored.fetched_at, outdated=False)

    async def view(self, player: Player) -> ProfileView:
        """A profile to show: stored if recent, fetched otherwise, stored again if fetching fails.

        Raises PlayerNotFound or UpstreamError only when there is nothing stored to fall back on.
        """
        stored = await self.stored(player)
        if stored is not None and is_fresh(stored.fetched_at, self._clock.now()):
            return stored
        try:
            fetched = await self.refresh(player)
        except (UpstreamError, PlayerNotFound):
            if stored is None:
                raise
            return ProfileView(stored.snapshot, stored.fetched_at, outdated=True)
        return ProfileView(fetched.snapshot, self._clock.now(), outdated=False)

    async def refresh_due(self, limit: int) -> RefreshReport:
        """Refresh the watched players whose last check is older than the snapshot age."""
        due = await self._players.due_for_refresh(
            self._clock.now() - SNAPSHOT_MAX_AGE, limit, self._registry.keys()
        )
        refreshed = failed = 0
        for player in due:
            try:
                await self.refresh(player)
            except (UpstreamError, PlayerNotFound) as error:
                failed += 1
                await self._players.record_failure(player.id)
                logger.warning("Refreshing player %d (%s) failed: %s", player.id, player.game, error)
            else:
                refreshed += 1
                self._health.record_refresh(player.game)
        return RefreshReport(refreshed, failed)
