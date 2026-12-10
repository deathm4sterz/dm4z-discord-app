from __future__ import annotations

import discord
from discord import option

from dm4z_bot.cogs.common import GUILD_ONLY
from dm4z_bot.games.aoe2.match_links import extract_match_id, match_links, match_links_text
from dm4z_bot.games.text import safe_text
from dm4z_bot.ui.base import NO_PINGS, link_view

LOBBY_KEYWORD = "aoe2de"
NO_MATCH_ID = "No 9-digit match ID found in the input."


class Extras(discord.Cog):
    """Small helpers kept as they were in the first version of the bot."""

    def __init__(self, bot: discord.Bot) -> None:
        self.bot = bot

    @discord.slash_command(description="Show match information from link or match id", contexts=GUILD_ONLY)
    @option("match_id", str, description="aoe2 insight link, or lobby link or plain match id")
    async def match_info(self, ctx: discord.ApplicationContext, match_id: str) -> None:
        extracted = extract_match_id(match_id)
        if extracted is None:
            await ctx.respond(NO_MATCH_ID)
            return
        await ctx.respond(match_links_text(extracted), view=link_view(match_links(extracted)))

    @discord.slash_command(
        description="Displays your or another user's account creation date", contexts=GUILD_ONLY
    )
    @option("user", discord.User, description="Selected user", required=False)
    async def age(self, ctx: discord.ApplicationContext, user: discord.User | None = None) -> None:
        selected = user or ctx.author
        await ctx.respond(f"{safe_text(selected.name)}'s account was created at {selected.created_at}")

    @discord.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        """Answer a pasted `aoe2de://` lobby link with buttons, because Discord does not make such links clickable."""
        if message.author.bot:
            return
        text = message.content.lower()
        if LOBBY_KEYWORD not in text:
            return
        extracted = extract_match_id(text)
        if extracted is None:
            return
        await message.channel.send(
            content=match_links_text(extracted), view=link_view(match_links(extracted)), allowed_mentions=NO_PINGS
        )


def setup(bot: discord.Bot) -> None:
    bot.add_cog(Extras(bot))
