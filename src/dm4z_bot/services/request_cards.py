from __future__ import annotations

import logging

from dm4z_bot.core.clock import Clock
from dm4z_bot.core.models import LinkDetails, LinkStatus
from dm4z_bot.core.policy import is_new_account
from dm4z_bot.db.repos.audit import AuditRepo
from dm4z_bot.db.repos.links import LinkRepo
from dm4z_bot.db.repos.players import PlayerRepo
from dm4z_bot.games.http import UpstreamError
from dm4z_bot.games.registry import GameRegistry
from dm4z_bot.games.summary import profile_summary
from dm4z_bot.games.text import safe_text
from dm4z_bot.services.messenger import RequestCard

logger = logging.getLogger(__name__)

ACTION_DENIED = "link.denied"
MAX_NAMED_CLAIMS = 3
MAX_REASON_LENGTH = 300


class RequestCards:
    """Builds the card a moderator sees for a link request, from what the database holds."""

    def __init__(
        self, links: LinkRepo, players: PlayerRepo, audit: AuditRepo, registry: GameRegistry, clock: Clock
    ) -> None:
        self._links = links
        self._players = players
        self._audit = audit
        self._registry = registry
        self._clock = clock

    async def _summary(self, details: LinkDetails) -> tuple[str, ...]:
        adapter = self._registry.get(details.link.game)
        stored = await self._players.get_profile(details.player.id)
        if adapter is None or stored is None:
            return ()
        try:
            return profile_summary(adapter.parse_profile(stored.raw), adapter.modes)
        except UpstreamError:
            logger.warning("Stored profile of player %d cannot be read for a request card", details.player.id)
            return ()

    async def _warnings(self, details: LinkDetails) -> tuple[str, ...]:
        link, guild_link = details.link, details.guild_link
        warnings: list[str] = []

        here = [
            claim.link.user_id
            for claim in await self._links.claims_in_guild(link.player_id, guild_link.guild_id)
            if claim.link.user_id != link.user_id and claim.guild_link.status is not LinkStatus.DENIED
        ]
        if here:
            names = ", ".join(f"<@{user_id}>" for user_id in here[:MAX_NAMED_CLAIMS])
            warnings.append(f"This account is already claimed in this server by {names}.")

        if await self._links.claimed_elsewhere(link.player_id, guild_link.guild_id, link.user_id):
            warnings.append("Someone in another server has linked this account too.")

        denial = await self._audit.latest(
            guild_link.guild_id, ACTION_DENIED, target_user_id=link.user_id, game=link.game
        )
        if denial is not None:
            reason = denial.detail.get("reason")
            told = f": {safe_text(reason, limit=MAX_REASON_LENGTH)}" if reason else ""
            warnings.append(f"A request by this member was denied on <t:{int(denial.created_at.timestamp())}:D>{told}")

        if is_new_account(link.user_id, self._clock.now()):
            warnings.append("This Discord account is less than 30 days old.")
        return tuple(warnings)

    async def build(self, details: LinkDetails, *, withdrawn: str | None = None) -> RequestCard:
        link, guild_link, player = details.link, details.guild_link, details.player
        adapter = self._registry.get(link.game)
        needs_decision = withdrawn is None and guild_link.status is LinkStatus.PENDING
        return RequestCard(
            guild_link_id=guild_link.id,
            guild_id=guild_link.guild_id,
            user_id=link.user_id,
            game=link.game,
            game_name=adapter.name if adapter else link.game,
            player_name=player.name,
            account_id=player.account_id,
            profile_url=adapter.profile_url(player.account_id) if adapter else "",
            summary=await self._summary(details),
            wants_match_posts=guild_link.match_posts,
            warnings=await self._warnings(details) if needs_decision else (),
            status=guild_link.status,
            requested_at=guild_link.requested_at,
            reviewed_by=guild_link.reviewed_by,
            reviewed_at=guild_link.reviewed_at,
            deny_reason=guild_link.deny_reason,
            withdrawn=withdrawn,
        )
