from __future__ import annotations

import discord

from dm4z_bot.services.container import Services
from dm4z_bot.ui.accounts import show_accounts
from dm4z_bot.ui.base import PermanentView
from dm4z_bot.ui.link_flow import start_link

LINK_ID = "dm4z:panel:link"
ACCOUNTS_ID = "dm4z:panel:accounts"


class PanelView(PermanentView):
    """The buttons of the message pinned in a game channel.

    Like the request card, it keeps no data: the game is the one whose channel
    the panel is in, so the buttons keep working after a restart.
    """

    def __init__(self, services: Services) -> None:
        super().__init__()
        self._services = services

    @discord.ui.button(label="Link account", style=discord.ButtonStyle.primary, custom_id=LINK_ID)
    async def link(self, button: discord.ui.Button, interaction: discord.Interaction) -> None:
        settings = await self._services.guilds.game_for_channel(interaction.guild_id, interaction.channel_id)
        await start_link(self._services, interaction, game=settings.game if settings else None)

    @discord.ui.button(label="My accounts", style=discord.ButtonStyle.secondary, custom_id=ACCOUNTS_ID)
    async def accounts(self, button: discord.ui.Button, interaction: discord.Interaction) -> None:
        await show_accounts(self._services, interaction)
