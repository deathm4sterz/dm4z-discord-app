from __future__ import annotations

from typing import cast

import discord

from dm4z_bot.services.container import Services

GUILD_ONLY = {discord.InteractionContextType.guild}
MAX_CHOICES = 25  # Discord shows at most 25 suggestions


def services_of(bot: discord.Bot) -> Services:
    return cast(Services, bot.services)


async def game_choices(ctx: discord.AutocompleteContext) -> list[discord.OptionChoice]:
    """Suggest the games that are set up in the server the command is typed in."""
    typed = str(ctx.value or "").lower()
    enabled = await services_of(ctx.bot).resolver.enabled(ctx.interaction.guild_id)
    return [
        discord.OptionChoice(name=adapter.name, value=adapter.key)
        for adapter, _ in enabled
        if typed in adapter.name.lower() or typed in adapter.key
    ][:MAX_CHOICES]


async def mode_choices(ctx: discord.AutocompleteContext) -> list[discord.OptionChoice]:
    """Suggest rating ladders: those of the game typed so far, or of every game set up in the server."""
    typed = str(ctx.value or "").lower()
    game = ctx.options.get("game")
    enabled = [adapter for adapter, _ in await services_of(ctx.bot).resolver.enabled(ctx.interaction.guild_id)]
    adapters = [adapter for adapter in enabled if adapter.key == game] or enabled
    return [
        discord.OptionChoice(name=mode.name if len(adapters) == 1 else f"{adapter.name}: {mode.name}", value=mode.key)
        for adapter in adapters
        for mode in adapter.modes
        if typed in mode.name.lower() or typed in mode.key
    ][:MAX_CHOICES]
