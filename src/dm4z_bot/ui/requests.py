"""Reviewing link requests: the card in the mod channel and the `/requests` backlog."""
from __future__ import annotations

from collections.abc import Sequence

import discord

from dm4z_bot.core.models import LinkStatus
from dm4z_bot.core.policy import can_review
from dm4z_bot.services.approvals import Decision, Outcome
from dm4z_bot.services.container import Services
from dm4z_bot.services.messenger import RequestCard
from dm4z_bot.services.request_cards import MAX_REASON_LENGTH
from dm4z_bot.ui import cards
from dm4z_bot.ui.base import Form, Menu, PermanentView, defer_screen, screen

COMMAND = "requests"
APPROVE_ID = "dm4z:request:approve"
DENY_ID = "dm4z:request:deny"

NOT_ALLOWED = "Only moderators can decide link requests."
NO_LONGER_OPEN = "This request is no longer open."


async def may_review(services: Services, interaction: discord.Interaction) -> bool:
    """Whether the member who clicked may decide requests in this server."""
    guild = await services.guilds.ensure(interaction.guild_id)
    permissions = interaction.user.guild_permissions
    return can_review(
        manage_roles=permissions.manage_roles,
        manage_guild=permissions.manage_guild,
        role_ids=[role.id for role in interaction.user.roles],
        approver_role_id=guild.approver_role_id,
    )


def describe_decision(decision: Decision) -> str:
    """What the moderator is told after pressing a button."""
    card = decision.card
    if card is None:
        return NO_LONGER_OPEN
    verb = "approved" if card.status is LinkStatus.ACTIVE else "denied"
    if decision.outcome is Outcome.ALREADY_DECIDED:
        who = f" by <@{card.reviewed_by}>" if card.reviewed_by is not None else ""
        return f"This request was already {verb}{who}."
    told = "They were told by DM." if decision.member_told else "Their DMs are closed, so `/accounts` will tell them."
    return f"You {verb} <@{card.user_id}>'s link. {told}"


async def decide(
    services: Services,
    interaction: discord.Interaction,
    guild_link_id: int,
    *,
    approve: bool,
    reason: str | None = None,
    queue: bool = False,
) -> None:
    """Carry out a moderator's decision and tell them how it went."""
    await defer_screen(interaction)
    decision = await services.approvals.decide(
        interaction.guild_id, guild_link_id, moderator_id=interaction.user.id, approve=approve, reason=reason
    )
    if queue:
        await show_queue(services, interaction, note=describe_decision(decision))
    else:
        await screen(interaction, describe_decision(decision))


class DenyModal(Form):
    """Asks for an optional reason, which only the member will see."""

    def __init__(self, services: Services, guild_link_id: int, *, queue: bool = False) -> None:
        super().__init__(title="Deny link request")
        self._services = services
        self._guild_link_id = guild_link_id
        self._queue = queue
        reason = discord.ui.InputText(
            label="Reason (optional, sent to the member)",
            style=discord.InputTextStyle.long,
            max_length=MAX_REASON_LENGTH,
        )
        # Set after construction: py-cord 2.7.1 turns `required=False` in the constructor into "not given",
        # and Discord then treats the field as required.
        reason.required = False
        self.add_item(reason)

    async def callback(self, interaction: discord.Interaction) -> None:
        await decide(
            self._services, interaction, self._guild_link_id, approve=False,
            reason=self.children[0].value, queue=self._queue,
        )


class RequestCardView(PermanentView):
    """The Approve and Deny buttons under a request card.

    It holds no data about any request. After a restart the same buttons still
    work, because the request is found through the ID of the clicked message.
    """

    def __init__(self, services: Services) -> None:
        super().__init__()
        self._services = services

    async def _open_request(self, interaction: discord.Interaction) -> int | None:
        """The request behind the clicked card, or None after explaining why nothing can be done."""
        if not await may_review(self._services, interaction):
            await screen(interaction, NOT_ALLOWED)
            return None
        details = await self._services.approvals.request_for_message(interaction.guild_id, interaction.message.id)
        if details is None or details.guild_link.status is not LinkStatus.PENDING:
            await screen(interaction, NO_LONGER_OPEN)
            return None
        return details.guild_link.id

    @discord.ui.button(label="Approve", style=discord.ButtonStyle.success, custom_id=APPROVE_ID)
    async def approve(self, button: discord.ui.Button, interaction: discord.Interaction) -> None:
        guild_link_id = await self._open_request(interaction)
        if guild_link_id is not None:
            await decide(self._services, interaction, guild_link_id, approve=True)

    @discord.ui.button(label="Deny", style=discord.ButtonStyle.danger, custom_id=DENY_ID)
    async def deny(self, button: discord.ui.Button, interaction: discord.Interaction) -> None:
        guild_link_id = await self._open_request(interaction)
        if guild_link_id is not None:
            await interaction.response.send_modal(DenyModal(self._services, guild_link_id))


class QueueView(Menu):
    """`/requests`: one waiting request at a time."""

    def __init__(self, services: Services, waiting: Sequence[RequestCard], position: int) -> None:
        super().__init__(command=COMMAND)
        self._services = services
        self._guild_link_id = waiting[position].guild_link_id
        self._next = (position + 1) % len(waiting)
        self.add_button("Approve", self._approve, style=discord.ButtonStyle.success)
        self.add_button("Deny", self._deny, style=discord.ButtonStyle.danger)
        if len(waiting) > 1:
            self.add_button("Next", self._skip)

    async def _approve(self, interaction: discord.Interaction) -> None:
        await decide(self._services, interaction, self._guild_link_id, approve=True, queue=True)

    async def _deny(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(DenyModal(self._services, self._guild_link_id, queue=True))

    async def _skip(self, interaction: discord.Interaction) -> None:
        await show_queue(self._services, interaction, position=self._next)


async def show_queue(
    services: Services, interaction: discord.Interaction, *, position: int = 0, note: str | None = None
) -> None:
    """Show one waiting request with its buttons, or say that nothing is waiting."""
    if not await may_review(services, interaction):
        await screen(interaction, NOT_ALLOWED)
        return
    waiting = await services.approvals.pending(interaction.guild_id)
    if not waiting:
        await screen(interaction, "\n".join(filter(None, [note, "No link requests are waiting."])))
        return
    position = min(position, len(waiting) - 1)
    card = waiting[position]
    member = interaction.guild.get_member(card.user_id) if interaction.guild is not None else None
    embed = cards.request_card(card, joined_at=member.joined_at if member is not None else None)
    embed.set_footer(text=f"Request {position + 1} of {len(waiting)}")
    await screen(interaction, note, embed=embed, view=QueueView(services, waiting, position))
