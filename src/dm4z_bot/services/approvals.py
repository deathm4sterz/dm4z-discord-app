from __future__ import annotations

import logging
from dataclasses import dataclass
from enum import StrEnum

from dm4z_bot.core.clock import Clock
from dm4z_bot.core.models import LinkDetails, LinkStatus
from dm4z_bot.core.policy import REMINDER_AGE, REMINDER_GAP
from dm4z_bot.db.repos.audit import AuditRepo
from dm4z_bot.db.repos.guilds import GuildRepo
from dm4z_bot.db.repos.links import LinkRepo
from dm4z_bot.services.messenger import DecisionNotice, MessageRef, Messenger, RequestCard
from dm4z_bot.services.request_cards import ACTION_DENIED, MAX_REASON_LENGTH, RequestCards

logger = logging.getLogger(__name__)

ACTION_APPROVED = "link.approved"


class Outcome(StrEnum):
    DECIDED = "decided"
    ALREADY_DECIDED = "already_decided"  # another moderator was faster
    GONE = "gone"  # the request was withdrawn or never belonged to this server


@dataclass(frozen=True)
class Decision:
    outcome: Outcome
    card: RequestCard | None = None  # the request as it stands now; None when it is gone
    member_told: bool = False  # the DM arrived


class ApprovalService:
    """Moderators' side of linking: deciding requests and keeping their cards current."""

    def __init__(
        self,
        guilds: GuildRepo,
        links: LinkRepo,
        audit: AuditRepo,
        cards: RequestCards,
        messenger: Messenger,
        clock: Clock,
    ) -> None:
        self._guilds = guilds
        self._links = links
        self._audit = audit
        self._cards = cards
        self._messenger = messenger
        self._clock = clock

    async def request_for_message(self, guild_id: int, message_id: int) -> LinkDetails | None:
        """The request whose card is this mod-channel message."""
        details = await self._links.find_by_mod_message(message_id)
        return details if details is not None and details.guild_link.guild_id == guild_id else None

    async def pending(self, guild_id: int) -> list[RequestCard]:
        """Cards for every request waiting in a server, oldest first."""
        waiting = await self._links.for_guild(guild_id, status=LinkStatus.PENDING)
        return [await self._cards.build(details) for details in waiting]

    async def decide(
        self, guild_id: int, guild_link_id: int, *, moderator_id: int, approve: bool, reason: str | None = None
    ) -> Decision:
        """Approve or deny a request. Only the first decision counts."""
        before = await self._links.details(guild_link_id)
        if before is None or before.guild_link.guild_id != guild_id:
            return Decision(Outcome.GONE)

        reason = " ".join(reason.split())[:MAX_REASON_LENGTH] if reason and not approve else None
        status = LinkStatus.ACTIVE if approve else LinkStatus.DENIED
        changed = await self._links.decide(
            guild_link_id, status=status, reviewed_by=moderator_id, reason=reason or None
        )
        after = await self._links.details(guild_link_id)
        if after is None:
            return Decision(Outcome.GONE)
        card = await self._cards.build(after)
        if not changed:
            return Decision(Outcome.ALREADY_DECIDED, card)

        await self._audit.record(
            guild_id,
            ACTION_APPROVED if approve else ACTION_DENIED,
            actor_id=moderator_id,
            target_user_id=after.link.user_id,
            game=after.link.game,
            detail={"name": after.player.name, **({"reason": reason} if reason else {})},
        )
        guild_link = after.guild_link
        if guild_link.mod_channel_id is not None and guild_link.mod_message_id is not None:
            await self._messenger.update_request_card(
                MessageRef(guild_link.mod_channel_id, guild_link.mod_message_id), card
            )
        told = await self._messenger.dm_decision(
            DecisionNotice(
                guild_id=guild_id,
                user_id=after.link.user_id,
                game_name=card.game_name,
                player_name=after.player.name,
                approved=approve,
                reason=reason or None,
            )
        )
        return Decision(Outcome.DECIDED, card, member_told=told)

    async def post_missing_cards(self) -> int:
        """Give every waiting request without a card a card in its server's mod channel. Returns the cards posted.

        A request has no card when it was made before the server had a mod channel, when its card
        could not be posted, or when it was carried over from the first version of the bot.
        """
        channels = {guild.guild_id: guild.mod_channel_id for guild in await self._guilds.with_mod_channel()}
        posted = 0
        for details in await self._links.pending_without_card():
            channel_id = channels.get(details.guild_link.guild_id)
            if channel_id is None:
                continue
            message_id = await self._messenger.post_request_card(channel_id, await self._cards.build(details))
            if message_id is not None:
                await self._links.set_mod_message(details.guild_link.id, channel_id, message_id)
                posted += 1
        return posted

    async def remind(self) -> int:
        """Post one line per server about requests that have waited a day. Returns the servers told."""
        now = self._clock.now()
        overdue = await self._links.overdue_requests(
            requested_before=now - REMINDER_AGE, reminded_before=now - REMINDER_GAP
        )
        by_guild: dict[int, list[int]] = {}
        for details in overdue:
            by_guild.setdefault(details.guild_link.guild_id, []).append(details.guild_link.id)

        told = 0
        for guild_id, guild_link_ids in by_guild.items():
            guild = await self._guilds.get(guild_id)
            if guild is None or guild.mod_channel_id is None:
                continue
            count = len(guild_link_ids)
            line = (
                f"{count} link request{'s have' if count != 1 else ' has'} been waiting for more than a day. "
                "Use `/requests` to review."
            )
            if await self._messenger.notice(guild.mod_channel_id, line):
                await self._links.mark_reminded(guild_link_ids)
                told += 1
        return told
