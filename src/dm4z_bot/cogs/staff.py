from __future__ import annotations

import discord
from discord import option

from dm4z_bot.cogs.common import GUILD_ONLY, game_choices, services_of
from dm4z_bot.services.container import Services
from dm4z_bot.ui.links import SHOW_LABELS, Listing, Show, show_links
from dm4z_bot.ui.requests import show_queue
from dm4z_bot.ui.setup import show_setup


class StaffCommands(discord.Cog):
    """Commands for moderators and admins.

    The permissions below are defaults. A server can change who sees each
    command under Server Settings, Integrations.
    """

    def __init__(self, bot: discord.Bot, services: Services) -> None:
        self.bot = bot
        self.services = services

    @discord.slash_command(description="Review link requests that are waiting", contexts=GUILD_ONLY)
    @discord.default_permissions(manage_roles=True)
    async def requests(self, ctx: discord.ApplicationContext) -> None:
        await show_queue(self.services, ctx.interaction)

    @discord.slash_command(description="Every link in this server, with match posts and removal", contexts=GUILD_ONLY)
    @discord.default_permissions(manage_roles=True)
    @option("member", discord.Member, description="Only this member's links", required=False)
    @option("game", str, description="Only this game", required=False, autocomplete=game_choices)
    @option(
        "status",
        str,
        description="Which links to show",
        required=False,
        choices=[discord.OptionChoice(label, show.value) for show, label in SHOW_LABELS.items()],
    )
    async def links(
        self,
        ctx: discord.ApplicationContext,
        member: discord.Member | None = None,
        game: str | None = None,
        status: str | None = None,
    ) -> None:
        listing = Listing(show=Show(status) if status else Show.ALL, user_id=member.id if member else None, game=game)
        await show_links(self.services, ctx.interaction, listing)

    @discord.slash_command(
        name="setup", description="Set up games, channels and moderation for this server", contexts=GUILD_ONLY
    )
    @discord.default_permissions(manage_guild=True)
    async def setup_panel(self, ctx: discord.ApplicationContext) -> None:
        await show_setup(self.services, ctx.interaction)


def setup(bot: discord.Bot) -> None:
    bot.add_cog(StaffCommands(bot, services_of(bot)))
