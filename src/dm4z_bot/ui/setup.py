"""`/setup`: one private panel that is edited in place as the admin moves between screens."""
from __future__ import annotations

from enum import StrEnum

import discord

from dm4z_bot.core.models import MatchFilter, MatchPostMode
from dm4z_bot.services.container import Services
from dm4z_bot.services.settings import MATCH_FILTER_LABELS, MATCH_POST_LABELS, GameRow, Overview
from dm4z_bot.ui import cards
from dm4z_bot.ui.base import Handler, Menu, defer_screen, picked, screen
from dm4z_bot.ui.lookup import game_options

COMMAND = "setup"


class Page(StrEnum):
    HOME = "Home"
    GAMES = "Games"
    MATCHES = "Match posts"
    MODERATION = "Moderation"
    STATUS = "Status"


def _with_matches(overview: Overview) -> list[GameRow]:
    """The games whose matches can be posted."""
    return [row for row in overview.games if row.adapter.matches is not None]


def _cannot_use(channel_id: int, problems: tuple[str, ...]) -> str:
    return f"⚠️ <#{channel_id}> cannot be used: {'; '.join(problems)}."


class SetupView(Menu):
    """The controls of one setup screen. Row 0 always holds the screen switcher."""

    def __init__(self, services: Services, page: Page, overview: Overview, game: str | None) -> None:
        super().__init__(command=COMMAND)
        self._services = services
        self._overview = overview
        self._row = next((row for row in overview.games if row.adapter.key == game), None)

        for target in Page:
            self.add_button(
                target.value,
                self._go(target),
                style=discord.ButtonStyle.primary if target is page else discord.ButtonStyle.secondary,
                row=0,
                disabled=target is page,
            )
        if page is Page.GAMES:
            self._add_game_controls()
        elif page is Page.MATCHES:
            self._add_match_controls()
        elif page is Page.MODERATION:
            self._add_moderation_controls()

    def _go(self, page: Page) -> Handler:
        async def go(interaction: discord.Interaction) -> None:
            await show_setup(self._services, interaction, page)

        return go

    # -- Games --------------------------------------------------------------------

    def _add_game_controls(self) -> None:
        adapters = [row.adapter for row in self._overview.games]
        if len(adapters) > 1:
            self.add_select(
                self._pick_game,
                placeholder="Pick a game",
                options=game_options(adapters, self._row.adapter.key if self._row else None),
                row=1,
            )
        row = self._row
        if row is None:
            return
        self.add_select(
            self._set_game_channel,
            placeholder=f"Channel for {row.adapter.name}"[:150],
            kind=discord.ComponentType.channel_select,
            row=2,
        )
        self.add_button("Post panel again", self._post_panel, row=3, disabled=not row.enabled)
        self.add_button(
            "Switch off", self._switch_off, style=discord.ButtonStyle.danger, row=3, disabled=not row.enabled
        )

    async def _pick_game(self, interaction: discord.Interaction) -> None:
        await show_setup(self._services, interaction, Page.GAMES, game=picked(interaction))

    async def _show_games(self, interaction: discord.Interaction, note: str) -> None:
        await show_setup(self._services, interaction, Page.GAMES, game=self._row.adapter.key, note=note)

    async def _set_game_channel(self, interaction: discord.Interaction) -> None:
        row, channel_id = self._row, int(picked(interaction))
        await defer_screen(interaction)
        settings = self._services.settings
        problems = await settings.enable_game(interaction.guild_id, interaction.user.id, row.adapter, channel_id)
        if problems:
            await self._show_games(interaction, _cannot_use(channel_id, problems))
            return
        before = row.settings
        has_panel = (
            row.enabled
            and before is not None
            and before.channel_id == channel_id
            and before.panel_message_id is not None
        )
        note = f"✅ {row.adapter.name} is set up in <#{channel_id}>."
        if not has_panel and not await settings.post_panel(interaction.guild_id, interaction.user.id, row.adapter):
            note += " The panel could not be posted there. Press **Post panel again** to retry."
        await self._show_games(interaction, note)

    async def _post_panel(self, interaction: discord.Interaction) -> None:
        row = self._row
        await defer_screen(interaction)
        posted = await self._services.settings.post_panel(interaction.guild_id, interaction.user.id, row.adapter)
        await self._show_games(
            interaction,
            f"✅ A new {row.adapter.name} panel is posted." if posted else "⚠️ The panel could not be posted.",
        )

    async def _switch_off(self, interaction: discord.Interaction) -> None:
        row = self._row
        await defer_screen(interaction)
        await self._services.settings.disable_game(interaction.guild_id, interaction.user.id, row.adapter)
        await self._show_games(
            interaction, f"{row.adapter.name} is switched off. Members' links are kept in case it comes back."
        )

    # -- Match posts ----------------------------------------------------------------

    def _add_match_controls(self) -> None:
        adapters = [row.adapter for row in _with_matches(self._overview)]
        row = self._row
        if len(adapters) > 1:
            self.add_select(
                self._pick_match_game,
                placeholder="Pick a game",
                options=game_options(adapters, row.adapter.key if row else None),
                row=1,
            )
        if row is None or not row.enabled or row.settings is None:
            return
        self.add_select(
            self._set_match_mode,
            placeholder="Who gets match posts",
            options=[
                discord.SelectOption(label=label, value=mode.value, default=mode is row.settings.match_posts)
                for mode, label in MATCH_POST_LABELS.items()
            ],
            row=2,
        )
        self.add_select(
            self._set_match_filter,
            placeholder="Which matches",
            options=[
                discord.SelectOption(label=label, value=choice.value, default=choice is row.settings.match_filter)
                for choice, label in MATCH_FILTER_LABELS.items()
            ],
            row=3,
        )

    async def _pick_match_game(self, interaction: discord.Interaction) -> None:
        await show_setup(self._services, interaction, Page.MATCHES, game=picked(interaction))

    async def _change_match_posts(
        self, interaction: discord.Interaction, *, mode: MatchPostMode | None = None,
        match_filter: MatchFilter | None = None,
    ) -> None:
        adapter = self._row.adapter
        await defer_screen(interaction)
        changed = await self._services.settings.set_match_posts(
            interaction.guild_id, interaction.user.id, adapter, mode=mode, match_filter=match_filter
        )
        note = None if changed else f"⚠️ {adapter.name} is no longer switched on here."
        await show_setup(self._services, interaction, Page.MATCHES, game=adapter.key, note=note)

    async def _set_match_mode(self, interaction: discord.Interaction) -> None:
        await self._change_match_posts(interaction, mode=MatchPostMode(picked(interaction)))

    async def _set_match_filter(self, interaction: discord.Interaction) -> None:
        await self._change_match_posts(interaction, match_filter=MatchFilter(picked(interaction)))

    # -- Moderation ---------------------------------------------------------------

    def _add_moderation_controls(self) -> None:
        guild = self._overview.guild
        self.add_select(
            self._set_mod_channel, placeholder="Mod channel", kind=discord.ComponentType.channel_select, row=1
        )
        self.add_select(
            self._set_approver_role, placeholder="Approver role", kind=discord.ComponentType.role_select, row=2
        )
        self.add_button(
            f"Link approval: switch {'off' if guild.approval_required else 'on'}", self._toggle_approval, row=3
        )
        self.add_button(
            "Clear mod channel", self._clear_mod_channel, row=3, disabled=guild.mod_channel_id is None
        )
        self.add_button(
            "Clear approver role", self._clear_approver_role, row=3, disabled=guild.approver_role_id is None
        )

    async def _show_moderation(self, interaction: discord.Interaction, note: str | None = None) -> None:
        await show_setup(self._services, interaction, Page.MODERATION, note=note)

    async def _change_mod_channel(self, interaction: discord.Interaction, channel_id: int | None) -> None:
        await defer_screen(interaction)
        problems = await self._services.settings.set_mod_channel(
            interaction.guild_id, interaction.user.id, channel_id
        )
        await self._show_moderation(
            interaction, _cannot_use(channel_id, problems) if problems and channel_id is not None else None
        )

    async def _set_mod_channel(self, interaction: discord.Interaction) -> None:
        await self._change_mod_channel(interaction, int(picked(interaction)))

    async def _clear_mod_channel(self, interaction: discord.Interaction) -> None:
        await self._change_mod_channel(interaction, None)

    async def _change_approver_role(self, interaction: discord.Interaction, role_id: int | None) -> None:
        await defer_screen(interaction)
        await self._services.settings.set_approver_role(interaction.guild_id, interaction.user.id, role_id)
        await self._show_moderation(interaction)

    async def _set_approver_role(self, interaction: discord.Interaction) -> None:
        await self._change_approver_role(interaction, int(picked(interaction)))

    async def _clear_approver_role(self, interaction: discord.Interaction) -> None:
        await self._change_approver_role(interaction, None)

    async def _toggle_approval(self, interaction: discord.Interaction) -> None:
        await defer_screen(interaction)
        await self._services.settings.set_approval_required(
            interaction.guild_id, interaction.user.id, not self._overview.guild.approval_required
        )
        await self._show_moderation(interaction)


async def show_setup(
    services: Services,
    interaction: discord.Interaction,
    page: Page = Page.HOME,
    *,
    game: str | None = None,
    note: str | None = None,
) -> None:
    """Show one setup screen with the server's current settings."""
    overview = await services.settings.overview(interaction.guild_id)
    choices = _with_matches(overview) if page is Page.MATCHES else list(overview.games)
    if game not in {row.adapter.key for row in choices}:
        game = choices[0].adapter.key if len(choices) == 1 else None

    if page is Page.GAMES:
        embed = cards.setup_games(overview, game)
    elif page is Page.MATCHES:
        embed = cards.setup_matches(overview, game)
    elif page is Page.MODERATION:
        embed = cards.setup_moderation(overview)
    elif page is Page.STATUS:
        embed = cards.setup_status(await services.settings.status(interaction.guild_id))
    else:
        embed = cards.setup_home(overview)
    await screen(interaction, note, embed=embed, view=SetupView(services, page, overview, game))
