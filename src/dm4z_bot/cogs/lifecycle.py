from __future__ import annotations

import logging

import discord

from dm4z_bot.cogs.common import services_of
from dm4z_bot.services.container import Services
from dm4z_bot.ui.base import FAILURE, answer_orphaned_click

logger = logging.getLogger(__name__)

WELCOME = (
    "Thanks for adding me. An admin can run `/setup` to choose the games, their channels "
    "and how link requests are reviewed."
)


class Lifecycle(discord.Cog):
    """Keeps the bot's records in step with what happens around it in Discord."""

    def __init__(self, bot: discord.Bot, services: Services) -> None:
        self.bot = bot
        self.services = services

    # -- servers ------------------------------------------------------------------

    @discord.Cog.listener()
    async def on_ready(self) -> None:
        guild_ids = [guild.id for guild in self.bot.guilds]
        await self.services.guilds.sync_present(guild_ids)
        logger.info("Ready in %d server(s)", len(guild_ids))
        try:
            posted = await self.services.approvals.post_missing_cards()
        except Exception:
            logger.exception("Cards for waiting link requests could not be posted")
            return
        if posted:
            logger.info("Posted %d card(s) for link requests that had none", posted)

    @discord.Cog.listener()
    async def on_guild_join(self, guild: discord.Guild) -> None:
        logger.info("Joined server %d", guild.id)
        await self.services.guilds.set_active(guild.id, True)
        if guild.system_channel is not None:
            await self.services.messenger.notice(guild.system_channel.id, WELCOME)

    @discord.Cog.listener()
    async def on_guild_remove(self, guild: discord.Guild) -> None:
        logger.info("Removed from server %d", guild.id)
        await self.services.guilds.set_active(guild.id, False)

    @discord.Cog.listener()
    async def on_member_remove(self, member: discord.Member) -> None:
        removed = await self.services.linking.member_left(member.guild.id, member.id)
        if removed:
            logger.info("A member left server %d; %d link(s) are no longer used there", member.guild.id, removed)

    # -- commands and clicks ------------------------------------------------------

    @discord.Cog.listener()
    async def on_application_command_completion(self, ctx: discord.ApplicationContext) -> None:
        if ctx.guild_id is not None:
            await self.services.usage.record(ctx.guild_id, ctx.author.id, ctx.command.qualified_name)

    @discord.Cog.listener()
    async def on_application_command_error(self, ctx: discord.ApplicationContext, error: Exception) -> None:
        logger.error("/%s failed", ctx.command.qualified_name, exc_info=error)
        try:
            await ctx.respond(FAILURE, ephemeral=True)
        except discord.HTTPException:
            logger.debug("The failure of /%s could not be shown to the member", ctx.command.qualified_name)

    @discord.Cog.listener()
    async def on_interaction(self, interaction: discord.Interaction) -> None:
        await answer_orphaned_click(interaction)


def setup(bot: discord.Bot) -> None:
    bot.add_cog(Lifecycle(bot, services_of(bot)))
