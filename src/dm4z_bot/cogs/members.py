from __future__ import annotations

import discord
from discord import option

from dm4z_bot.cogs.common import GUILD_ONLY, game_choices, mode_choices, services_of
from dm4z_bot.services.container import Services
from dm4z_bot.ui.accounts import show_accounts
from dm4z_bot.ui.help import help_card
from dm4z_bot.ui.leaderboard import show_leaderboard
from dm4z_bot.ui.link_flow import start_link
from dm4z_bot.ui.live import show_live
from dm4z_bot.ui.profile import ProfileFlow

PLAYER_MAX_LENGTH = 200


class MemberCommands(discord.Cog):
    """Commands every member can use."""

    def __init__(self, bot: discord.Bot, services: Services) -> None:
        self.bot = bot
        self.services = services

    @discord.slash_command(description="Link your game account", contexts=GUILD_ONLY)
    @option("game", str, description="Which game", required=False, autocomplete=game_choices)
    @option(
        "player", str, description="Your player name, ID or profile link", required=False, max_length=PLAYER_MAX_LENGTH
    )
    async def link(
        self, ctx: discord.ApplicationContext, game: str | None = None, player: str | None = None
    ) -> None:
        await start_link(self.services, ctx.interaction, game=game, player=player)

    @discord.slash_command(description="Your linked game accounts and their settings", contexts=GUILD_ONLY)
    async def accounts(self, ctx: discord.ApplicationContext) -> None:
        await show_accounts(self.services, ctx.interaction)

    @discord.slash_command(description="Stats card for you, a member or any player", contexts=GUILD_ONLY)
    @option("member", discord.Member, description="A member of this server (default: you)", required=False)
    @option("game", str, description="Which game", required=False, autocomplete=game_choices)
    @option(
        "player", str, description="Any player: name, ID or profile link", required=False, max_length=PLAYER_MAX_LENGTH
    )
    async def profile(
        self,
        ctx: discord.ApplicationContext,
        member: discord.Member | None = None,
        game: str | None = None,
        player: str | None = None,
    ) -> None:
        await ProfileFlow(self.services, private=False).start(ctx.interaction, member=member, game=game, player=player)

    @discord.slash_command(description="This server's linked members, ranked by rating", contexts=GUILD_ONLY)
    @option("game", str, description="Which game", required=False, autocomplete=game_choices)
    @option("mode", str, description="Which ladder", required=False, autocomplete=mode_choices)
    async def leaderboard(
        self, ctx: discord.ApplicationContext, game: str | None = None, mode: str | None = None
    ) -> None:
        await show_leaderboard(self.services, ctx.interaction, game=game, mode=mode)

    @discord.slash_command(description="Matches this server's members are playing right now", contexts=GUILD_ONLY)
    @option("game", str, description="Which game", required=False, autocomplete=game_choices)
    async def live(self, ctx: discord.ApplicationContext, game: str | None = None) -> None:
        await show_live(self.services, ctx.interaction, game=game)

    @discord.user_command(name="Game profile", contexts=GUILD_ONLY)
    async def game_profile(self, ctx: discord.ApplicationContext, member: discord.Member) -> None:
        await ProfileFlow(self.services, private=True).start(ctx.interaction, member=member)

    @discord.slash_command(description="What this bot can do", contexts=GUILD_ONLY)
    async def help(self, ctx: discord.ApplicationContext) -> None:
        # get_commands lists a cog's top-level commands, walk_commands the commands inside its groups.
        commands = [
            command for cog in self.bot.cogs.values() for command in (*cog.get_commands(), *cog.walk_commands())
        ]
        await ctx.respond(embed=help_card(commands, ctx.author.guild_permissions), ephemeral=True)


def setup(bot: discord.Bot) -> None:
    bot.add_cog(MemberCommands(bot, services_of(bot)))
