from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from datetime import datetime
from typing import Any

import discord

from dm4z_bot.core.models import LinkStatus
from dm4z_bot.games.base import MatchMessage
from dm4z_bot.services.messenger import DecisionNotice, MessageRef, RequestCard
from dm4z_bot.ui import cards
from dm4z_bot.ui.base import NO_PINGS, link_view

logger = logging.getLogger(__name__)

ViewFactory = Callable[[], discord.ui.View]


class DiscordMessenger:
    """Carries out what the services ask for, through the bot's Discord connection."""

    def __init__(self, bot: discord.Bot) -> None:
        self._bot = bot
        self._request_view: ViewFactory | None = None
        self._panel_view: ViewFactory | None = None
        self._emojis: dict[str, object] | None = None

    def bind(self, *, request_view: ViewFactory, panel_view: ViewFactory) -> None:
        """Tell the messenger how to build the buttons of its long-lived messages.

        The buttons need the services, and the services need this messenger, so
        the views are handed over after both exist.
        """
        self._request_view = request_view
        self._panel_view = panel_view

    def channel_problems(self, guild_id: int, channel_id: int) -> tuple[str, ...]:
        guild = self._bot.get_guild(guild_id)
        channel = guild.get_channel(channel_id) if guild is not None else None
        if guild is None or channel is None:
            return ("the channel no longer exists or the bot cannot see it",)
        permissions = channel.permissions_for(guild.me)
        checks = (
            (permissions.view_channel, "the bot cannot see the channel"),
            (permissions.send_messages, "the bot cannot send messages there"),
            (permissions.embed_links, "the bot cannot embed links there"),
        )
        return tuple(problem for allowed, problem in checks if not allowed)

    async def _send(self, channel_id: int, **content: Any) -> discord.Message | None:
        channel = self._bot.get_channel(channel_id)
        if channel is None:
            logger.warning("Channel %d is not available; nothing was sent", channel_id)
            return None
        try:
            return await channel.send(allowed_mentions=NO_PINGS, **content)
        except discord.HTTPException as error:
            logger.warning("Sending to channel %d failed: %s", channel_id, error)
            return None

    def _joined_at(self, card: RequestCard) -> datetime | None:
        guild = self._bot.get_guild(card.guild_id)
        member = guild.get_member(card.user_id) if guild is not None else None
        return member.joined_at if member is not None else None

    async def post_request_card(self, channel_id: int, card: RequestCard) -> int | None:
        embed = cards.request_card(card, joined_at=self._joined_at(card))
        message = await self._send(channel_id, embed=embed, view=self._request_view())
        return message.id if message is not None else None

    async def _edit(self, ref: MessageRef, **content: Any) -> bool:
        channel = self._bot.get_channel(ref.channel_id)
        if channel is None:
            return False
        try:
            await channel.get_partial_message(ref.message_id).edit(**content)
        except discord.HTTPException as error:
            logger.info("Message %d in channel %d could not be updated: %s", ref.message_id, ref.channel_id, error)
            return False
        return True

    async def update_request_card(self, ref: MessageRef, card: RequestCard) -> bool:
        open_request = card.status is LinkStatus.PENDING and card.withdrawn is None
        return await self._edit(
            ref,
            embed=cards.request_card(card, joined_at=self._joined_at(card)),
            view=self._request_view() if open_request else None,
        )

    async def dm_decision(self, notice: DecisionNotice) -> bool:
        guild = self._bot.get_guild(notice.guild_id)
        text = cards.decision_message(notice, guild.name if guild is not None else "a server")
        try:
            user = self._bot.get_user(notice.user_id) or await self._bot.fetch_user(notice.user_id)
            await user.send(text)
        except discord.HTTPException:
            logger.info("Member %d could not be told about a decision by DM", notice.user_id)
            return False
        return True

    async def notice(self, channel_id: int, text: str) -> bool:
        return await self._send(channel_id, content=text) is not None

    async def post_panel(self, channel_id: int, game: str, game_name: str) -> int | None:
        message = await self._send(channel_id, embed=cards.panel_card(game_name), view=self._panel_view())
        if message is None:
            return None
        try:
            await message.pin()
        except discord.HTTPException:
            logger.info("The %s panel in channel %d could not be pinned", game, channel_id)
        return message.id

    async def delete_message(self, ref: MessageRef) -> bool:
        channel = self._bot.get_channel(ref.channel_id)
        if channel is None:
            return False
        try:
            await channel.get_partial_message(ref.message_id).delete()
        except discord.HTTPException:
            return False
        return True

    async def post_match(self, channel_id: int, message: MatchMessage) -> int | None:
        sent = await self._send(channel_id, embed=message.embed, view=link_view(message.buttons))
        return sent.id if sent is not None else None

    async def update_match(self, ref: MessageRef, message: MatchMessage) -> bool:
        return await self._edit(ref, embed=message.embed, view=link_view(message.buttons))

    async def emojis(self) -> Mapping[str, object]:
        if self._emojis is None:
            try:
                self._emojis = {emoji.name: emoji for emoji in await self._bot.fetch_emojis()}
            except discord.HTTPException as error:
                logger.warning("The bot's emojis could not be loaded: %s", error)
                return {}
        return self._emojis
