"""`/profile` and the right-click "Game profile" entry."""
from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence

import discord

from dm4z_bot.core.models import LinkStatus
from dm4z_bot.games.base import GameAdapter, PlayerNotFound
from dm4z_bot.games.http import UpstreamError
from dm4z_bot.services.container import Services
from dm4z_bot.services.linking import AccountRow
from dm4z_bot.ui.base import NO_PINGS, Menu, picked
from dm4z_bot.ui.link_flow import LinkPromptView
from dm4z_bot.ui.lookup import candidate_options, fetch_profile, find_players, game_options, source_down

COMMAND = "profile"

OnPick = Callable[[discord.Interaction, str], Awaitable[None]]


class ChoiceView(Menu):
    """A pick list that only the member who ran the command may use."""

    def __init__(
        self, owner_id: int, placeholder: str, options: Sequence[discord.SelectOption], on_pick: OnPick
    ) -> None:
        super().__init__(command=COMMAND, owner_id=owner_id)
        self._on_pick = on_pick
        self.add_select(self._picked, placeholder=placeholder, options=options)

    async def _picked(self, interaction: discord.Interaction) -> None:
        await self._on_pick(interaction, picked(interaction))


class ProfileFlow:
    """Showing one stats card.

    The card is posted in the channel unless the flow is `private`. A pick list
    on the way there appears in the same place and turns into the card.
    Problems found before anything was posted are shown only to the caller.
    """

    def __init__(self, services: Services, *, private: bool) -> None:
        self.services = services
        self.private = private

    async def _defer(self, interaction: discord.Interaction) -> None:
        """Announce a reply: in place of the clicked pick list, or as a new message for a command."""
        if interaction.message is not None:
            await interaction.response.defer()
        else:
            await interaction.response.defer(ephemeral=self.private)

    async def _reply(
        self,
        interaction: discord.Interaction,
        content: str | None = None,
        *,
        embeds: Sequence[discord.Embed] = (),
        view: discord.ui.View | None = None,
        problem: bool = False,
    ) -> None:
        """Fill in the reply that `_defer` announced, or send a new one if nothing was announced."""
        if interaction.response.is_done():
            await interaction.edit_original_response(
                content=content, embeds=list(embeds), view=view, allowed_mentions=NO_PINGS
            )
        else:
            await interaction.response.send_message(
                content,
                embeds=list(embeds) or None,
                view=view,
                ephemeral=self.private or problem,
                allowed_mentions=NO_PINGS,
            )

    async def start(
        self,
        interaction: discord.Interaction,
        *,
        member: discord.abc.User | None = None,
        game: str | None = None,
        player: str | None = None,
    ) -> None:
        choice = await self.services.resolver.resolve(interaction.guild_id, interaction.channel_id, game)
        if choice.problem is not None:
            await self._reply(interaction, choice.problem, problem=True)
        elif not player:
            await self._member(interaction, member or interaction.user, choice.adapter, explicit=game is not None)
        elif choice.adapter is not None:
            await self.lookup(interaction, choice.adapter, player)
        else:
            by_key = {adapter.key: adapter for adapter in choice.options}

            async def chosen(click: discord.Interaction, key: str) -> None:
                await self.lookup(click, by_key[key], player)

            await self._reply(
                interaction,
                "Which game?",
                view=ChoiceView(interaction.user.id, "Which game?", game_options(choice.options), chosen),
            )

    # -- any player, by name, ID or link -----------------------------------------

    async def lookup(self, interaction: discord.Interaction, adapter: GameAdapter, text: str) -> None:
        await self._defer(interaction)
        found = await find_players(self.services, interaction.user.id, adapter, text)
        if found.problem is not None:
            await self._reply(interaction, found.problem)
        elif len(found.candidates) == 1:
            await self.account_card(interaction, adapter, found.candidates[0].account_id)
        else:

            async def chosen(click: discord.Interaction, account_id: str) -> None:
                await self.account_card(click, adapter, account_id)

            await self._reply(
                interaction,
                f"{len(found.candidates)} players found. Pick one:",
                view=ChoiceView(interaction.user.id, "Pick a player", candidate_options(found.candidates), chosen),
            )

    async def account_card(self, interaction: discord.Interaction, adapter: GameAdapter, account_id: str) -> None:
        if not interaction.response.is_done():
            await self._defer(interaction)
        fetched = await fetch_profile(self.services, adapter, account_id)
        if isinstance(fetched, str):
            await self._reply(interaction, fetched)
        else:
            await self._reply(
                interaction, embeds=adapter.render_profile(fetched.snapshot, self.services.clock.now())
            )

    # -- a member of this server --------------------------------------------------

    async def _member(
        self, interaction: discord.Interaction, member: discord.abc.User, wanted: GameAdapter | None, *, explicit: bool
    ) -> None:
        """Pick which of the member's linked games to show.

        `wanted` is the game the command asked for (`explicit`) or the one the
        channel suggests. A suggestion gives way to what the member has linked.
        """
        guild_id = interaction.guild_id
        enabled = {adapter.key for adapter, _ in await self.services.resolver.enabled(guild_id)}
        active = {
            row.adapter.key: row
            for row in await self.services.linking.accounts(guild_id, member.id)
            if row.adapter.key in enabled and row.here is not None and row.here.status is LinkStatus.ACTIVE
        }

        if wanted is not None and (explicit or wanted.key in active):
            row = active.get(wanted.key)
        elif len(active) > 1:

            async def chosen(click: discord.Interaction, key: str) -> None:
                await self.member_card(click, member, active[key])

            options = game_options([row.adapter for row in active.values()])
            await self._reply(
                interaction, "Which game?", view=ChoiceView(interaction.user.id, "Which game?", options, chosen)
            )
            return
        else:
            row = next(iter(active.values()), None)

        if row is not None:
            await self.member_card(interaction, member, row)
            return
        game = wanted.name if wanted is not None else "game"
        if member.id == interaction.user.id:
            await self._reply(
                interaction,
                f"You have no active {game} account linked in this server.",
                view=LinkPromptView(
                    self.services, command=COMMAND, game=wanted.key if wanted is not None else None
                ),
                problem=True,
            )
        else:
            await self._reply(
                interaction, f"<@{member.id}> has no active {game} account linked in this server.", problem=True
            )

    async def member_card(self, interaction: discord.Interaction, member: discord.abc.User, row: AccountRow) -> None:
        await self._defer(interaction)
        adapter = row.adapter
        try:
            profile = await self.services.profiles.view(row.player)
        except (PlayerNotFound, UpstreamError):
            await self._reply(interaction, source_down(adapter))
            return
        header = f"<@{member.id}> · {adapter.name}"
        if profile.outdated:
            header += (
                f"\n⚠️ The {adapter.name} data source is not answering. "
                f"This is the profile as of <t:{int(profile.fetched_at.timestamp())}:R>."
            )
        await self._reply(interaction, header, embeds=adapter.render_profile(profile.snapshot, profile.fetched_at))
