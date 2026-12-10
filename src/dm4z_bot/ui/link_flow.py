"""The steps a member goes through to link a game account, from `/link` or the channel panel."""
from __future__ import annotations

from collections.abc import Sequence

import discord

from dm4z_bot.core.models import GuildGame, LinkStatus
from dm4z_bot.core.policy import match_posts_default, match_posts_offered
from dm4z_bot.games.base import GameAdapter, PlayerCandidate
from dm4z_bot.games.text import safe_text
from dm4z_bot.services.container import Services
from dm4z_bot.services.linking import LinkResult
from dm4z_bot.services.profiles import FetchedProfile
from dm4z_bot.services.request_cards import MAX_REASON_LENGTH
from dm4z_bot.ui import cards
from dm4z_bot.ui.base import Form, Menu, defer_screen, picked, screen
from dm4z_bot.ui.lookup import candidate_options, fetch_profile, find_players, game_options

COMMAND = "link"


def describe_result(result: LinkResult) -> str:
    """What the member is told once a link is saved."""
    name = f"**{safe_text(result.player_name)}**"
    if result.status is LinkStatus.ACTIVE:
        text = f"✅ You are linked as {name} in this server."
    elif result.card_posted:
        text = (
            f"📨 Your request to link {name} was sent to this server's moderators. "
            "You will get a DM with the decision, and `/accounts` shows the status."
        )
    else:
        text = (
            f"📨 Your request to link {name} is saved. This server's moderators have no review channel "
            "set up yet, so a decision may take a while. `/accounts` shows the status."
        )
    if result.pending_elsewhere:
        servers = "another server" if result.pending_elsewhere == 1 else f"{result.pending_elsewhere} other servers"
        text += f"\nThe new account also needs approval again in {servers}."
    return text


class LinkFlow:
    """One member linking one game in one server."""

    def __init__(self, services: Services, adapter: GameAdapter, settings: GuildGame) -> None:
        self.services = services
        self.adapter = adapter
        self.settings = settings

    @property
    def match_posts_offered(self) -> bool:
        return match_posts_offered(
            game_has_matches=self.adapter.matches is not None, mode=self.settings.match_posts
        )

    @property
    def match_posts_default(self) -> bool:
        return self.match_posts_offered and match_posts_default(self.settings.match_posts)

    async def begin(self, interaction: discord.Interaction, player: str | None = None) -> None:
        """Open the flow at the step that fits what the member already has."""
        state = await self.services.linking.state(interaction.guild_id, interaction.user.id, self.adapter.key)
        if state.player is None:
            if player:
                await self.search(interaction, player)
            else:
                await self.ask_for_player(interaction)
            return

        name = f"**{safe_text(state.player.name)}** ({self.adapter.name})"
        here = state.here
        if here is None:
            await screen(
                interaction,
                f"You already linked {name} in another server. Use that account here?",
                view=ExistingLinkView(self, "Use it here"),
            )
        elif here.status is LinkStatus.ACTIVE:
            await screen(
                interaction,
                f"You are linked as {name} in this server. "
                "Use `/accounts` or the **My accounts** button to change or remove it.",
            )
        elif here.status is LinkStatus.PENDING:
            await screen(
                interaction,
                f"Your request to link {name} is waiting for a moderator.",
                view=ExistingLinkView(self, None),
            )
        else:
            reason = f" Reason: {safe_text(here.deny_reason, limit=MAX_REASON_LENGTH)}" if here.deny_reason else ""
            await screen(
                interaction,
                f"A moderator denied your request to link {name}.{reason}\n"
                "You can ask again or link a different account.",
                view=ExistingLinkView(self, "Ask again"),
            )

    async def ask_for_player(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(PlayerModal(self))

    async def search(self, interaction: discord.Interaction, text: str) -> None:
        await defer_screen(interaction)
        found = await find_players(self.services, interaction.user.id, self.adapter, text)
        if found.problem is not None:
            await screen(interaction, found.problem)
        elif len(found.candidates) == 1:
            await self.preview(interaction, found.candidates[0].account_id)
        else:
            await self.pick(interaction, found.candidates)

    async def pick(self, interaction: discord.Interaction, candidates: Sequence[PlayerCandidate]) -> None:
        await screen(
            interaction, f"{len(candidates)} players found. Pick yours:", view=CandidateView(self, candidates)
        )

    async def preview(
        self, interaction: discord.Interaction, account_id: str, candidates: Sequence[PlayerCandidate] = ()
    ) -> None:
        """Show the "Is this you?" card for one account."""
        if not interaction.response.is_done():
            await defer_screen(interaction)
        fetched = await fetch_profile(self.services, self.adapter, account_id)
        if isinstance(fetched, str):
            await screen(interaction, fetched)
        else:
            await self.ask(interaction, fetched, candidates, self.match_posts_default)

    async def ask(
        self,
        interaction: discord.Interaction,
        fetched: FetchedProfile,
        candidates: Sequence[PlayerCandidate],
        match_posts: bool,
    ) -> None:
        await screen(
            interaction,
            embed=cards.confirm_card(self.adapter, fetched.snapshot),
            view=ConfirmView(self, fetched, candidates, match_posts),
        )

    async def confirm(self, interaction: discord.Interaction, fetched: FetchedProfile, match_posts: bool) -> None:
        await defer_screen(interaction)
        result = await self.services.linking.link(
            interaction.guild_id, interaction.user.id, self.adapter, fetched, match_posts=match_posts
        )
        await screen(interaction, describe_result(result))

    async def use_here(self, interaction: discord.Interaction) -> None:
        await defer_screen(interaction)
        result = await self.services.linking.use_here(
            interaction.guild_id, interaction.user.id, self.adapter, match_posts=self.match_posts_default
        )
        await screen(interaction, describe_result(result))

    async def cancel_request(self, interaction: discord.Interaction) -> None:
        await defer_screen(interaction)
        await self.services.linking.stop_using_here(interaction.guild_id, interaction.user.id, self.adapter.key)
        await screen(interaction, "Your request was withdrawn. Your account stays linked for other servers.")


class PlayerModal(Form):
    """Asks for the player to look up."""

    def __init__(self, flow: LinkFlow) -> None:
        super().__init__(title=f"Link {flow.adapter.name}"[:45])
        self._flow = flow
        wanted = "Player name, ID or profile link" if flow.adapter.capabilities.name_search else "ID or profile link"
        self.add_item(
            discord.ui.InputText(label=wanted, placeholder=f"Your {flow.adapter.id_label}"[:100], max_length=200)
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        await self._flow.search(interaction, self.children[0].value or "")


class ExistingLinkView(Menu):
    """Choices for a member who already has an account for this game.

    `use_label` names the button that uses the account in this server. Without
    it the member has a request waiting, and may cancel that.
    """

    def __init__(self, flow: LinkFlow, use_label: str | None) -> None:
        super().__init__(command=COMMAND)
        if use_label is None:
            self.add_button("Cancel request", flow.cancel_request, style=discord.ButtonStyle.danger)
        else:
            self.add_button(use_label, flow.use_here, style=discord.ButtonStyle.primary)
        self.add_button("Link a different account", flow.ask_for_player)


class CandidateView(Menu):
    """A pick list of the players a search found."""

    def __init__(self, flow: LinkFlow, candidates: Sequence[PlayerCandidate]) -> None:
        super().__init__(command=COMMAND)
        self._flow = flow
        self._candidates = candidates
        self.add_select(self._picked, placeholder="Pick your account", options=candidate_options(candidates))

    async def _picked(self, interaction: discord.Interaction) -> None:
        await self._flow.preview(interaction, picked(interaction), self._candidates)


class ConfirmView(Menu):
    """The buttons under the "Is this you?" card."""

    def __init__(
        self, flow: LinkFlow, fetched: FetchedProfile, candidates: Sequence[PlayerCandidate], match_posts: bool
    ) -> None:
        super().__init__(command=COMMAND)
        self._flow = flow
        self._fetched = fetched
        self._candidates = candidates
        self._match_posts = match_posts

        self.add_button("Yes, link it", self._confirm, style=discord.ButtonStyle.success)
        if flow.match_posts_offered:
            self.add_button(f"Post my live matches: {'on' if match_posts else 'off'}", self._switch)
        if candidates:
            self.add_button("Pick another", self._back)
        self.add_button("Cancel", self._cancel)

    async def _confirm(self, interaction: discord.Interaction) -> None:
        await self._flow.confirm(interaction, self._fetched, self._match_posts)

    async def _switch(self, interaction: discord.Interaction) -> None:
        await self._flow.ask(interaction, self._fetched, self._candidates, not self._match_posts)

    async def _back(self, interaction: discord.Interaction) -> None:
        await self._flow.pick(interaction, self._candidates)

    async def _cancel(self, interaction: discord.Interaction) -> None:
        await screen(interaction, "Nothing was linked.")


class GamePickView(Menu):
    """Asks which game is meant when the server has several and the channel does not say."""

    def __init__(self, services: Services, adapters: Sequence[GameAdapter], *, player: str | None) -> None:
        super().__init__(command=COMMAND)
        self._services = services
        self._player = player
        self.add_select(self._picked, placeholder="Which game?", options=game_options(adapters))

    async def _picked(self, interaction: discord.Interaction) -> None:
        await start_link(self._services, interaction, game=picked(interaction), player=self._player)


class LinkPromptView(Menu):
    """A lone "Link account" button, shown where a member turns out to have nothing linked."""

    def __init__(self, services: Services, *, command: str, game: str | None = None) -> None:
        super().__init__(command=command)
        self._services = services
        self._game = game
        self.add_button("Link account", self._link, style=discord.ButtonStyle.primary)

    async def _link(self, interaction: discord.Interaction) -> None:
        await start_link(self._services, interaction, game=self._game)


async def start_link(
    services: Services, interaction: discord.Interaction, *, game: str | None = None, player: str | None = None
) -> None:
    """Entry point of the link flow: settle the game, then open the right step."""
    choice = await services.resolver.resolve(interaction.guild_id, interaction.channel_id, game)
    if choice.adapter is not None and choice.settings is not None:
        await LinkFlow(services, choice.adapter, choice.settings).begin(interaction, player)
    elif choice.options:
        await screen(
            interaction, "Which game do you want to link?", view=GamePickView(services, choice.options, player=player)
        )
    else:
        await screen(interaction, choice.problem)
