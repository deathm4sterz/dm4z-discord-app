"""Shared behaviour of the bot's private screens."""
from __future__ import annotations

import logging
import secrets
from collections.abc import Awaitable, Callable, Sequence

import discord

from dm4z_bot.games.base import LinkButton

logger = logging.getLogger(__name__)

MENU_TIMEOUT = 14 * 60  # Discord stops accepting edits to a menu after 15 minutes
MAX_LINK_BUTTONS = 5  # one row
MENU_PREFIX = "dm4z:menu"
NO_PINGS = discord.AllowedMentions.none()
FAILURE = "❌ Something went wrong. Try again in a moment."

Handler = Callable[[discord.Interaction], Awaitable[None]]


def on_private_menu(interaction: discord.Interaction) -> bool:
    """Whether the interaction came from one of the bot's private (ephemeral) messages."""
    message = interaction.message
    return message is not None and message.flags.ephemeral


async def defer_screen(interaction: discord.Interaction) -> None:
    """Buy time before a slow step, so that `screen` can show its result afterwards."""
    if on_private_menu(interaction):
        await interaction.response.defer()
    else:
        await interaction.response.defer(ephemeral=True, invisible=False)


async def screen(
    interaction: discord.Interaction,
    content: str | None = None,
    *,
    embed: discord.Embed | None = None,
    view: discord.ui.View | None = None,
) -> None:
    """Show a private screen to the member.

    It replaces the private menu the member just used. A click on a public
    message (the channel panel, a request card) gets a new private reply instead,
    so the public message is never overwritten.
    """
    if interaction.response.is_done():
        await interaction.edit_original_response(content=content, embed=embed, view=view)
    elif on_private_menu(interaction):
        await interaction.response.edit_message(content=content, embed=embed, view=view)
    else:
        await interaction.response.send_message(
            content, embed=embed, view=view, ephemeral=True, allowed_mentions=NO_PINGS
        )


async def report_failure(interaction: discord.Interaction, error: Exception) -> None:
    """Log a failed action and tell the member, who would otherwise only see "This interaction failed"."""
    logger.error("An interaction failed", exc_info=error)
    try:
        await screen(interaction, FAILURE)
    except discord.HTTPException:
        logger.debug("The failure could not be shown to the member")


def link_view(buttons: Sequence[LinkButton]) -> discord.ui.View | None:
    """A row of link buttons, or None when there are none. They open web pages, so nothing has to listen for them."""
    if not buttons:
        return None
    view = discord.ui.View(timeout=None)
    for button in buttons[:MAX_LINK_BUTTONS]:
        view.add_item(discord.ui.Button(label=button.label, url=button.url))
    return view


class PermanentView(discord.ui.View):
    """Buttons that outlive a restart: fixed IDs, no timeout, registered once at startup."""

    def __init__(self) -> None:
        super().__init__(timeout=None)

    async def on_error(self, error: Exception, item: discord.ui.Item, interaction: discord.Interaction) -> None:
        await report_failure(interaction, error)


class Form(discord.ui.Modal):
    """A pop-up form."""

    async def on_error(self, error: Exception, interaction: discord.Interaction) -> None:
        await report_failure(interaction, error)


class Menu(discord.ui.View):
    """A short-lived menu.

    The IDs of its controls name the command that opens it. A click on a menu
    that has timed out, or that a restart of the bot left behind, reaches no
    view; `answer_orphaned_click` reads the command from the ID and tells the
    member how to open the menu again.
    """

    def __init__(self, *, command: str, owner_id: int | None = None) -> None:
        super().__init__(timeout=MENU_TIMEOUT)
        self._id_stem = f"{MENU_PREFIX}:{command}:{secrets.token_hex(8)}"
        self._owner_id = owner_id

    def _next_id(self) -> str:
        return f"{self._id_stem}:{len(self.children)}"

    async def on_error(self, error: Exception, item: discord.ui.Item, interaction: discord.Interaction) -> None:
        await report_failure(interaction, error)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        """Keep a menu that is posted publicly to the member who opened it."""
        if self._owner_id is None or interaction.user.id == self._owner_id:
            return True
        await interaction.response.send_message(
            "Only the member who ran the command can use this menu.", ephemeral=True
        )
        return False

    def add_button(
        self,
        label: str,
        handler: Handler,
        *,
        style: discord.ButtonStyle = discord.ButtonStyle.secondary,
        row: int | None = None,
        disabled: bool = False,
    ) -> discord.ui.Button:
        button = discord.ui.Button(label=label, style=style, row=row, disabled=disabled, custom_id=self._next_id())
        button.callback = handler
        self.add_item(button)
        return button

    def add_select(
        self,
        handler: Handler,
        *,
        placeholder: str,
        options: Sequence[discord.SelectOption] | None = None,
        kind: discord.ComponentType = discord.ComponentType.string_select,
        row: int | None = None,
    ) -> discord.ui.Select:
        """Add a pick list. The handler reads the choice with `picked`."""
        select = discord.ui.Select(
            kind,
            custom_id=self._next_id(),
            placeholder=placeholder,
            options=list(options) if options is not None else None,
            channel_types=[discord.ChannelType.text] if kind is discord.ComponentType.channel_select else None,
            row=row,
        )
        select.callback = handler
        self.add_item(select)
        return select


def picked(interaction: discord.Interaction) -> str:
    """The value chosen in the pick list that produced this interaction."""
    return str(interaction.data["values"][0])


async def answer_orphaned_click(interaction: discord.Interaction) -> bool:
    """Answer a click on a control that nothing listens to any more.

    Returns False, and does nothing, for every other interaction.
    """
    if interaction.type is not discord.InteractionType.component or interaction.view is not None:
        return False
    parts = str((interaction.data or {}).get("custom_id", "")).split(":")
    if len(parts) == 5 and ":".join(parts[:2]) == MENU_PREFIX:
        text = f"This menu has expired. Use `/{parts[2]}` to open it again."
    else:
        text = "These buttons no longer work."
    await screen(interaction, text)
    return True
