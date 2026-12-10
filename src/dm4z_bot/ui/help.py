"""`/help`, built from the commands the bot has registered, so it never goes stale."""
from __future__ import annotations

from collections.abc import Iterable

import discord

from dm4z_bot.games.text import fit_lines
from dm4z_bot.ui.cards import COLOR_NEUTRAL


def _required(command: discord.ApplicationCommand) -> discord.Permissions | None:
    """The permission a command asks for by default. A subcommand takes its group's."""
    current: discord.ApplicationCommand | None = command
    while current is not None:
        if current.default_member_permissions is not None:
            return current.default_member_permissions
        current = current.parent
    return None


def help_card(commands: Iterable[discord.ApplicationCommand], permissions: discord.Permissions) -> discord.Embed:
    """List the commands a member with these permissions may use."""
    everyone: list[str] = []
    staff: list[str] = []
    for command in sorted(commands, key=lambda command: command.qualified_name):
        if isinstance(command, discord.SlashCommandGroup):
            continue
        required = _required(command)
        if required is not None and not permissions.is_superset(required):
            continue
        if isinstance(command, discord.SlashCommand):
            line = f"`/{command.qualified_name}` · {command.description}"
        else:
            line = f"Right-click a member → Apps → **{command.name}**"
        (staff if required is not None else everyone).append(line)

    embed = discord.Embed(title="Commands", color=COLOR_NEUTRAL)
    embed.add_field(name="For everyone", value=fit_lines(everyone) or "None", inline=False)
    if staff:
        embed.add_field(name="For moderators and admins", value=fit_lines(staff), inline=False)
    embed.set_footer(text="Most commands work out the game from the channel you are in.")
    return embed
