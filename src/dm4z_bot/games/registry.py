from __future__ import annotations

import logging
from collections.abc import Iterable

from dm4z_bot.games.base import GameAdapter

logger = logging.getLogger(__name__)


class UnknownGame(KeyError):
    """No adapter is registered under this key."""


class GameRegistry:
    """The games this bot supports, in the order they were registered."""

    def __init__(self, adapters: Iterable[GameAdapter] = ()) -> None:
        self._adapters: dict[str, GameAdapter] = {}
        for adapter in adapters:
            self.register(adapter)

    def register(self, adapter: GameAdapter) -> None:
        if adapter.key in self._adapters:
            raise ValueError(f"A game with key {adapter.key!r} is already registered")
        self._adapters[adapter.key] = adapter
        logger.info("Registered game: %s (%s)", adapter.name, adapter.key)

    def get(self, key: str) -> GameAdapter | None:
        return self._adapters.get(key)

    def require(self, key: str) -> GameAdapter:
        adapter = self._adapters.get(key)
        if adapter is None:
            raise UnknownGame(key)
        return adapter

    def all(self) -> tuple[GameAdapter, ...]:
        return tuple(self._adapters.values())

    def keys(self) -> tuple[str, ...]:
        return tuple(self._adapters)

    def __contains__(self, key: object) -> bool:
        return key in self._adapters

    async def aclose(self) -> None:
        for adapter in self._adapters.values():
            await adapter.aclose()
