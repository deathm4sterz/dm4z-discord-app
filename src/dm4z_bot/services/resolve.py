from __future__ import annotations

from dataclasses import dataclass

from dm4z_bot.core.models import GuildGame
from dm4z_bot.db.repos.guilds import GuildRepo
from dm4z_bot.games.base import GameAdapter
from dm4z_bot.games.registry import GameRegistry

NO_GAMES = "No games are set up in this server yet. An admin can add one with `/setup`."


@dataclass(frozen=True)
class GameChoice:
    """How a command's game was settled, or why it was not.

    Exactly one of these holds: `adapter` and `settings` are set, `options`
    lists the games to choose from, or `problem` says why nothing can be done.
    """

    adapter: GameAdapter | None = None
    settings: GuildGame | None = None
    options: tuple[GameAdapter, ...] = ()
    problem: str | None = None


class GameResolver:
    """Works out which game a command is about, so members rarely have to say."""

    def __init__(self, guilds: GuildRepo, registry: GameRegistry) -> None:
        self._guilds = guilds
        self._registry = registry

    async def enabled(self, guild_id: int) -> list[tuple[GameAdapter, GuildGame]]:
        """The games switched on in a server that this bot can serve right now."""
        return [
            (adapter, settings)
            for settings in await self._guilds.list_games(guild_id, enabled_only=True)
            if (adapter := self._registry.get(settings.game)) is not None
        ]

    async def resolve(self, guild_id: int, channel_id: int | None, requested: str | None) -> GameChoice:
        """Use the requested game, then the channel's game, then the only game; otherwise offer a choice."""
        enabled = await self.enabled(guild_id)
        if not enabled:
            return GameChoice(problem=NO_GAMES)

        if requested is not None:
            for adapter, settings in enabled:
                if adapter.key == requested:
                    return GameChoice(adapter=adapter, settings=settings)
            wanted = self._registry.get(requested)
            names = ", ".join(adapter.name for adapter, _ in enabled)
            return GameChoice(
                problem=f"{wanted.name if wanted else 'That game'} is not set up in this server. Set up here: {names}."
            )

        for adapter, settings in enabled:
            if channel_id is not None and settings.channel_id == channel_id:
                return GameChoice(adapter=adapter, settings=settings)
        if len(enabled) == 1:
            adapter, settings = enabled[0]
            return GameChoice(adapter=adapter, settings=settings)
        return GameChoice(options=tuple(adapter for adapter, _ in enabled))
