"""`/accounts` and the panel's "My accounts" button: a member's own links."""
from __future__ import annotations

from collections.abc import Sequence

import discord

from dm4z_bot.core.models import LinkStatus
from dm4z_bot.services.container import Services
from dm4z_bot.services.linking import AccountRow, MatchPostChange
from dm4z_bot.ui import cards
from dm4z_bot.ui.base import Menu, defer_screen, picked, screen
from dm4z_bot.ui.link_flow import LinkFlow, LinkPromptView
from dm4z_bot.ui.lookup import game_options

COMMAND = "accounts"

_MATCH_POST_NOTES = {
    MatchPostChange.LOCKED: "A moderator switched your match posts off in this server.",
    MatchPostChange.NOT_OFFERED: "This server does not post matches for that game.",
    MatchPostChange.NOT_LINKED: "That account is not used in this server.",
}


class AccountsView(Menu):
    """The member's account list, with buttons for the account that is picked."""

    def __init__(self, services: Services, rows: Sequence[AccountRow], selected: str | None) -> None:
        super().__init__(command=COMMAND)
        self._services = services
        by_game = {row.adapter.key: row for row in rows}
        if selected not in by_game and len(rows) == 1:
            selected = rows[0].adapter.key
        self._row = by_game.get(selected) if selected else None

        if len(rows) > 1:
            self.add_select(
                self._picked,
                placeholder="Pick an account to manage",
                options=game_options([row.adapter for row in rows], self._row.adapter.key if self._row else None),
                row=0,
            )
        if self._row is None:
            return

        here = self._row.here
        if here is None or here.status is LinkStatus.DENIED:
            self.add_button(
                "Ask again" if here else "Use in this server", self._use_here, style=discord.ButtonStyle.primary, row=1
            )
        else:
            self.add_button(
                "Cancel request" if here.status is LinkStatus.PENDING else "Stop using here", self._stop, row=1
            )
            if self._row.match_posts_offered:
                self.add_button(
                    f"Match posts: switch {'off' if here.match_posts else 'on'}",
                    self._toggle_posts,
                    row=1,
                    disabled=here.match_posts_locked_by is not None,
                )
        self.add_button("Change account", self._change, row=2)
        self.add_button("Unlink everywhere", self._unlink, style=discord.ButtonStyle.danger, row=2)

    @property
    def _game(self) -> str:
        return self._row.adapter.key

    async def _picked(self, interaction: discord.Interaction) -> None:
        await show_accounts(self._services, interaction, selected=picked(interaction))

    async def _flow(self, interaction: discord.Interaction) -> LinkFlow | None:
        """The link flow for the picked game, or None after telling the member why it cannot start."""
        choice = await self._services.resolver.resolve(interaction.guild_id, None, self._game)
        if choice.adapter is None or choice.settings is None:
            await screen(interaction, choice.problem)
            return None
        return LinkFlow(self._services, choice.adapter, choice.settings)

    async def _use_here(self, interaction: discord.Interaction) -> None:
        flow = await self._flow(interaction)
        if flow is not None:
            await flow.use_here(interaction)

    async def _change(self, interaction: discord.Interaction) -> None:
        flow = await self._flow(interaction)
        if flow is not None:
            await flow.ask_for_player(interaction)

    async def _stop(self, interaction: discord.Interaction) -> None:
        await defer_screen(interaction)
        await self._services.linking.stop_using_here(interaction.guild_id, interaction.user.id, self._game)
        await show_accounts(self._services, interaction, selected=self._game)

    async def _toggle_posts(self, interaction: discord.Interaction) -> None:
        here = self._row.here
        change = await self._services.linking.set_match_posts(
            interaction.guild_id, interaction.user.id, self._row.adapter, not (here and here.match_posts)
        )
        await show_accounts(self._services, interaction, selected=self._game, note=_MATCH_POST_NOTES.get(change))

    async def _unlink(self, interaction: discord.Interaction) -> None:
        await screen(
            interaction,
            f"Unlink your {self._row.adapter.name} account in every server? "
            "Leaderboards and profile cards will no longer show you there.",
            view=UnlinkView(self._services, self._row),
        )


class UnlinkView(Menu):
    """The confirm step before a link is deleted everywhere."""

    def __init__(self, services: Services, row: AccountRow) -> None:
        super().__init__(command=COMMAND)
        self._services = services
        self._row = row
        self.add_button("Yes, unlink everywhere", self._confirm, style=discord.ButtonStyle.danger)
        self.add_button("Keep it", self._keep)

    async def _confirm(self, interaction: discord.Interaction) -> None:
        await defer_screen(interaction)
        await self._services.linking.unlink(interaction.user.id, self._row.adapter.key)
        await show_accounts(
            self._services, interaction, note=f"Your {self._row.adapter.name} account was unlinked everywhere."
        )

    async def _keep(self, interaction: discord.Interaction) -> None:
        await show_accounts(self._services, interaction, selected=self._row.adapter.key)


async def show_accounts(
    services: Services, interaction: discord.Interaction, *, selected: str | None = None, note: str | None = None
) -> None:
    """Show the member's account list with the buttons for one of them."""
    rows = await services.linking.accounts(interaction.guild_id, interaction.user.id)
    view: Menu = AccountsView(services, rows, selected) if rows else LinkPromptView(services, command=COMMAND)
    await screen(interaction, note, embed=cards.accounts_card(rows), view=view)

