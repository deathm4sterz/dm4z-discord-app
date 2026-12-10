"""`/links`: every link used in the server, for its moderators."""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from enum import StrEnum

import discord

from dm4z_bot.core.models import LinkDetails, LinkStatus
from dm4z_bot.games.registry import GameRegistry
from dm4z_bot.games.text import fit_lines, safe_text
from dm4z_bot.services.container import Services
from dm4z_bot.ui.base import Handler, Menu, picked, screen
from dm4z_bot.ui.cards import COLOR_NEUTRAL
from dm4z_bot.ui.requests import may_review

COMMAND = "links"
PAGE_SIZE = 10
DESCRIPTION_LIMIT = 4000  # Discord allows 4096 characters
LABEL_LIMIT = 100  # of a pick-list entry

NOT_ALLOWED = "Only moderators can manage links."
GONE = "That link is no longer used in this server."
NO_LINKS = "No link matches. Members link their accounts with `/link`."


class Show(StrEnum):
    ALL = "all"
    ACTIVE = "active"
    PENDING = "pending"
    DENIED = "denied"
    MATCH_POSTS = "match_posts"


SHOW_LABELS = {
    Show.ALL: "All links",
    Show.ACTIVE: "Active",
    Show.PENDING: "Waiting for approval",
    Show.DENIED: "Denied",
    Show.MATCH_POSTS: "Match posts on",
}
_STATUS = {Show.ACTIVE: LinkStatus.ACTIVE, Show.PENDING: LinkStatus.PENDING, Show.DENIED: LinkStatus.DENIED}


@dataclass(frozen=True)
class Listing:
    """What a moderator asked to see. It is kept while they page and when they come back from one link."""

    show: Show = Show.ALL
    user_id: int | None = None
    game: str | None = None
    page: int = 0


# -- cards ------------------------------------------------------------------------------


def _game_name(registry: GameRegistry, details: LinkDetails) -> str:
    adapter = registry.get(details.link.game)
    return adapter.name if adapter is not None else details.link.game


def _account(registry: GameRegistry, details: LinkDetails) -> str:
    name = safe_text(details.player.name, limit=32)
    adapter = registry.get(details.link.game)
    return f"[{name}]({adapter.profile_url(details.player.account_id)})" if adapter is not None else name


def has_match_posts(registry: GameRegistry, details: LinkDetails) -> bool:
    adapter = registry.get(details.link.game)
    return adapter is not None and adapter.matches is not None


def _status(registry: GameRegistry, details: LinkDetails) -> str:
    here = details.guild_link
    if here.status is LinkStatus.PENDING:
        status = "waiting for approval"
    elif here.status is LinkStatus.DENIED:
        status = "denied"
    else:
        status = "active"
    if not has_match_posts(registry, details):
        return status
    if here.match_posts_locked_by is not None:
        return f"{status} · match posts switched off by <@{here.match_posts_locked_by}>"
    return f"{status} · match posts {'on' if here.match_posts else 'off'}"


def _line(registry: GameRegistry, details: LinkDetails) -> str:
    return " · ".join(
        [
            f"<@{details.link.user_id}>",
            _game_name(registry, details),
            _account(registry, details),
            _status(registry, details),
        ]
    )


def links_card(
    registry: GameRegistry, shown: Sequence[LinkDetails], listing: Listing, *, total: int, pages: int
) -> discord.Embed:
    embed = discord.Embed(title="Links in this server", color=COLOR_NEUTRAL)
    embed.description = fit_lines((_line(registry, details) for details in shown), DESCRIPTION_LIMIT) or NO_LINKS
    count = f"{total} link{'s' if total != 1 else ''}"
    embed.set_footer(text=f"{SHOW_LABELS[listing.show]} · Page {listing.page + 1} of {pages} · {count}")
    return embed


def link_card(registry: GameRegistry, details: LinkDetails) -> discord.Embed:
    here = details.guild_link
    lines = [
        f"Member: <@{details.link.user_id}>",
        f"Game: {_game_name(registry, details)}",
        f"Account: {_account(registry, details)}",
        f"Status: {_status(registry, details)}",
        f"Asked to use it here: {discord.utils.format_dt(here.requested_at, 'R')}",
    ]
    if here.reviewed_by is not None:
        lines.append(f"Decided by: <@{here.reviewed_by}>")
    return discord.Embed(title="Link", description="\n".join(lines), color=COLOR_NEUTRAL)


# -- menus ------------------------------------------------------------------------------


class ModeratorMenu(Menu):
    """A menu that works only while the member who uses it may still review links."""

    def __init__(self, services: Services) -> None:
        super().__init__(command=COMMAND)
        self._services = services

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if await may_review(self._services, interaction):
            return True
        await screen(interaction, NOT_ALLOWED)
        return False


def _member_name(guild: discord.Guild | None, user_id: int) -> str:
    member = guild.get_member(user_id) if guild is not None else None
    return member.display_name if member is not None else f"Member {user_id}"


class LinksView(ModeratorMenu):
    """The list: paging, the filter, and a pick list of the links on this page."""

    def __init__(
        self,
        services: Services,
        guild: discord.Guild | None,
        shown: Sequence[LinkDetails],
        listing: Listing,
        pages: int,
    ) -> None:
        super().__init__(services)
        self._listing = listing
        if pages > 1:
            self.add_button("Previous", self._page(listing.page - 1), row=0, disabled=listing.page == 0)
            self.add_button("Next", self._page(listing.page + 1), row=0, disabled=listing.page == pages - 1)
        if shown:
            self.add_select(
                self._picked,
                placeholder="Pick a link to manage",
                options=[
                    discord.SelectOption(
                        label=f"{_member_name(guild, details.link.user_id)} · {details.player.name}"[:LABEL_LIMIT],
                        description=_game_name(services.registry, details),
                        value=str(details.guild_link.id),
                    )
                    for details in shown
                ],
                row=1,
            )
        self.add_select(
            self._filtered,
            placeholder="Show",
            options=[
                discord.SelectOption(label=label, value=show.value, default=show is listing.show)
                for show, label in SHOW_LABELS.items()
            ],
            row=2,
        )

    def _page(self, page: int) -> Handler:
        async def show(interaction: discord.Interaction) -> None:
            await show_links(self._services, interaction, replace(self._listing, page=page))

        return show

    async def _picked(self, interaction: discord.Interaction) -> None:
        await show_link(self._services, interaction, int(picked(interaction)), self._listing)

    async def _filtered(self, interaction: discord.Interaction) -> None:
        await show_links(self._services, interaction, replace(self._listing, show=Show(picked(interaction)), page=0))


class LinkView(ModeratorMenu):
    """What a moderator can do with one link."""

    def __init__(self, services: Services, details: LinkDetails, listing: Listing) -> None:
        super().__init__(services)
        self._details = details
        self._listing = listing
        if has_match_posts(services.registry, details):
            locked = details.guild_link.match_posts_locked_by is not None
            self.add_button(
                "Let the member choose match posts" if locked else "Switch match posts off",
                self._lock(not locked),
                row=0,
            )
        self.add_button("Remove from this server", self._remove, style=discord.ButtonStyle.danger, row=0)
        self.add_button("Back to the list", self._back, row=1)

    def _lock(self, locked: bool) -> Handler:
        async def lock(interaction: discord.Interaction) -> None:
            link_id = self._details.guild_link.id
            changed = await self._services.linking.lock_match_posts(
                interaction.guild_id, link_id, interaction.user.id, locked=locked
            )
            if changed is None:
                note = None  # the link is gone; the next screen says so
            elif locked:
                note = "Match posts are off for this member until a moderator lifts this."
            else:
                note = "The member can switch match posts on again in `/accounts`."
            await show_link(self._services, interaction, link_id, self._listing, note=note)

        return lock

    async def _remove(self, interaction: discord.Interaction) -> None:
        await screen(
            interaction,
            f"Remove the link of <@{self._details.link.user_id}> from this server? "
            "They leave the leaderboard and their matches are no longer posted here. "
            "They can link again with `/link`.",
            view=RemoveView(self._services, self._details, self._listing),
        )

    async def _back(self, interaction: discord.Interaction) -> None:
        await show_links(self._services, interaction, self._listing)


class RemoveView(ModeratorMenu):
    """The confirm step before a moderator removes a link from the server."""

    def __init__(self, services: Services, details: LinkDetails, listing: Listing) -> None:
        super().__init__(services)
        self._details = details
        self._listing = listing
        self.add_button("Yes, remove", self._confirm, style=discord.ButtonStyle.danger)
        self.add_button("Keep it", self._keep)

    async def _confirm(self, interaction: discord.Interaction) -> None:
        removed = await self._services.linking.remove_from_server(
            interaction.guild_id, self._details.guild_link.id, interaction.user.id
        )
        note = f"The link of <@{self._details.link.user_id}> was removed from this server." if removed else GONE
        await show_links(self._services, interaction, self._listing, note=note)

    async def _keep(self, interaction: discord.Interaction) -> None:
        await show_link(self._services, interaction, self._details.guild_link.id, self._listing)


# -- screens ----------------------------------------------------------------------------


async def show_links(
    services: Services, interaction: discord.Interaction, listing: Listing | None = None, *, note: str | None = None
) -> None:
    """Show one page of the server's links."""
    if not await may_review(services, interaction):
        await screen(interaction, NOT_ALLOWED)
        return
    listing = listing or Listing()
    rows = await services.linking.server_links(
        interaction.guild_id,
        user_id=listing.user_id,
        game=listing.game,
        status=_STATUS.get(listing.show),
        match_posts=listing.show is Show.MATCH_POSTS,
    )
    pages = max(1, -(-len(rows) // PAGE_SIZE))
    listing = replace(listing, page=max(0, min(listing.page, pages - 1)))
    shown = rows[listing.page * PAGE_SIZE : (listing.page + 1) * PAGE_SIZE]
    await screen(
        interaction,
        note,
        embed=links_card(services.registry, shown, listing, total=len(rows), pages=pages),
        view=LinksView(services, interaction.guild, shown, listing, pages),
    )


async def show_link(
    services: Services,
    interaction: discord.Interaction,
    guild_link_id: int,
    listing: Listing,
    *,
    note: str | None = None,
) -> None:
    """Show one link with the moderator's actions, or the list again when the link is gone."""
    details = await services.linking.server_link(interaction.guild_id, guild_link_id)
    if details is None:
        await show_links(services, interaction, listing, note=GONE)
        return
    await screen(
        interaction, note, embed=link_card(services.registry, details), view=LinkView(services, details, listing)
    )
