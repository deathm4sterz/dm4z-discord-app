from __future__ import annotations

import logging
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum

from dm4z_bot.core.clock import Clock
from dm4z_bot.core.models import GuildLink, Link, LinkDetails, LinkStatus, MatchPostMode, Player
from dm4z_bot.core.policy import initial_link_status, match_posts_offered
from dm4z_bot.db.database import Database
from dm4z_bot.db.repos.audit import AuditRepo
from dm4z_bot.db.repos.guilds import GuildRepo
from dm4z_bot.db.repos.links import LinkRepo
from dm4z_bot.db.repos.players import PlayerRepo
from dm4z_bot.games.base import GameAdapter, PlayerCandidate
from dm4z_bot.games.registry import GameRegistry
from dm4z_bot.games.text import safe_text
from dm4z_bot.services.messenger import MessageRef, Messenger
from dm4z_bot.services.profiles import FetchedProfile, ProfileService
from dm4z_bot.services.request_cards import RequestCards

logger = logging.getLogger(__name__)

SEARCH_LIMIT = 5
SEARCH_WINDOW = timedelta(minutes=1)
NO_MOD_CHANNEL_NOTICE_EVERY = timedelta(hours=24)

NO_MOD_CHANNEL_NOTICE = (
    "A link request is waiting for review, but this server has no working mod channel. "
    "An admin can set one with `/setup`. Until then moderators can review requests with `/requests`."
)

WITHDRAWN_BY_MEMBER = "The member withdrew this request."
WITHDRAWN_ACCOUNT_CHANGED = "The member linked a different account."
WITHDRAWN_UNLINKED = "The member removed this link."
WITHDRAWN_LEFT = "The member left the server."
WITHDRAWN_BY_MODERATOR = "A moderator removed this link."


class SearchLimited(Exception):
    """A member searched too often. `retry_after` is in seconds."""

    def __init__(self, retry_after: int) -> None:
        super().__init__(f"Too many searches; retry in {retry_after}s")
        self.retry_after = retry_after


class NotLinked(Exception):
    """The member has no link for this game."""


class MatchPostChange(StrEnum):
    CHANGED = "changed"
    LOCKED = "locked"  # a moderator switched match posts off for this member
    NOT_OFFERED = "not_offered"  # the game or the server does not have match posts
    NOT_LINKED = "not_linked"


@dataclass(frozen=True)
class LinkState:
    """What a member has for one game, seen from one server."""

    link: Link | None = None
    player: Player | None = None
    here: GuildLink | None = None


@dataclass(frozen=True)
class LinkResult:
    status: LinkStatus  # the link's state in the server where the member acted
    player_name: str
    card_posted: bool  # a moderator was notified; False when the link is active or no mod channel works
    pending_elsewhere: int = 0  # other servers where a changed account needs approval again


@dataclass(frozen=True)
class AccountRow:
    """One line of a member's account list."""

    adapter: GameAdapter
    link: Link
    player: Player
    here: GuildLink | None
    match_posts_offered: bool


class LinkService:
    """Linking a Discord member to a game account, and using that link in a server."""

    def __init__(
        self,
        db: Database,
        guilds: GuildRepo,
        players: PlayerRepo,
        links: LinkRepo,
        audit: AuditRepo,
        profiles: ProfileService,
        cards: RequestCards,
        messenger: Messenger,
        registry: GameRegistry,
        clock: Clock,
    ) -> None:
        self._db = db
        self._guilds = guilds
        self._players = players
        self._links = links
        self._audit = audit
        self._profiles = profiles
        self._cards = cards
        self._messenger = messenger
        self._registry = registry
        self._clock = clock
        self._searches: dict[int, deque[datetime]] = {}
        self._last_notice: dict[int, datetime] = {}

    # -- reading ------------------------------------------------------------------

    async def state(self, guild_id: int, user_id: int, game: str) -> LinkState:
        link = await self._links.get_link(user_id, game)
        if link is None:
            return LinkState()
        return LinkState(
            link=link,
            player=await self._players.get(link.player_id),
            here=await self._links.get_guild_link(link.id, guild_id),
        )

    async def _posts_offered(self, guild_id: int, adapter: GameAdapter) -> bool:
        settings = await self._guilds.get_game(guild_id, adapter.key)
        mode = settings.match_posts if settings and settings.enabled else MatchPostMode.OFF
        return match_posts_offered(game_has_matches=adapter.matches is not None, mode=mode)

    async def accounts(self, guild_id: int, user_id: int) -> list[AccountRow]:
        """A member's links for the games this bot supports, with their state in one server."""
        rows = []
        for link in await self._links.links_for_user(user_id):
            adapter = self._registry.get(link.game)
            player = await self._players.get(link.player_id)
            if adapter is None or player is None:
                continue
            rows.append(
                AccountRow(
                    adapter=adapter,
                    link=link,
                    player=player,
                    here=await self._links.get_guild_link(link.id, guild_id),
                    match_posts_offered=await self._posts_offered(guild_id, adapter),
                )
            )
        return rows

    # -- searching ----------------------------------------------------------------

    def _count_search(self, user_id: int) -> None:
        now = self._clock.now()
        recent = self._searches.setdefault(user_id, deque())
        while recent and now - recent[0] >= SEARCH_WINDOW:
            recent.popleft()
        if len(recent) >= SEARCH_LIMIT:
            wait = SEARCH_WINDOW - (now - recent[0])
            raise SearchLimited(max(1, int(wait.total_seconds())))
        recent.append(now)

    async def search(self, user_id: int, adapter: GameAdapter, text: str) -> list[PlayerCandidate]:
        """Look a player up for a member. Raises SearchLimited, InvalidPlayerQuery or UpstreamError."""
        self._count_search(user_id)
        return await adapter.find_players(text)

    # -- linking ------------------------------------------------------------------

    async def _request(
        self, link: Link, adapter: GameAdapter, guild_id: int, *, match_posts: bool, name: str
    ) -> GuildLink:
        """Write a link's state for one server. Runs inside the caller's transaction."""
        guild = await self._guilds.ensure(guild_id)
        claims = await self._links.claims_in_guild(link.player_id, guild_id)
        contested = any(
            claim.link.user_id != link.user_id and claim.guild_link.status is not LinkStatus.DENIED
            for claim in claims
        )
        status = initial_link_status(approval_required=guild.approval_required, contested=contested)
        offered = await self._posts_offered(guild_id, adapter)
        guild_link = await self._links.request(
            link.id, guild_id, status=status, match_posts=match_posts and offered
        )
        await self._audit.record(
            guild_id,
            "link.requested" if status is LinkStatus.PENDING else "link.activated",
            actor_id=link.user_id,
            target_user_id=link.user_id,
            game=link.game,
            detail={"name": name, "match_posts": guild_link.match_posts},
        )
        return guild_link

    async def _notify_moderators(self, guild_link: GuildLink) -> bool:
        """Put a pending request in front of the server's moderators. Returns False if nobody was told."""
        details = await self._links.details(guild_link.id)
        guild = await self._guilds.get(guild_link.guild_id)
        if details is None or guild is None:
            return False
        if guild.mod_channel_id is not None:
            card = await self._cards.build(details)
            message_id = await self._messenger.post_request_card(guild.mod_channel_id, card)
            if message_id is not None:
                await self._links.set_mod_message(guild_link.id, guild.mod_channel_id, message_id)
                return True

        settings = await self._guilds.get_game(guild_link.guild_id, details.link.game)
        last = self._last_notice.get(guild_link.guild_id)
        now = self._clock.now()
        due = last is None or now - last >= NO_MOD_CHANNEL_NOTICE_EVERY
        if due and settings is not None and settings.enabled and settings.channel_id is not None:
            self._last_notice[guild_link.guild_id] = now
            await self._messenger.notice(settings.channel_id, NO_MOD_CHANNEL_NOTICE)
        return False

    async def _retire_card(self, details: LinkDetails, reason: str) -> None:
        """Take the buttons off the card of a request that no longer needs a decision."""
        guild_link = details.guild_link
        if (
            guild_link.status is not LinkStatus.PENDING
            or guild_link.mod_channel_id is None
            or guild_link.mod_message_id is None
        ):
            return
        card = await self._cards.build(details, withdrawn=reason)
        await self._messenger.update_request_card(
            MessageRef(guild_link.mod_channel_id, guild_link.mod_message_id), card
        )

    @staticmethod
    def _unchanged(current: GuildLink, name: str) -> LinkResult:
        """The result for a link that is already active or waiting in this server."""
        waiting_with_card = current.status is LinkStatus.PENDING and current.mod_message_id is not None
        return LinkResult(current.status, name, card_posted=waiting_with_card)

    async def link(
        self, guild_id: int, user_id: int, adapter: GameAdapter, fetched: FetchedProfile, *, match_posts: bool
    ) -> LinkResult:
        """Link a member to the account in `fetched` and use the link in this server.

        A member who already has a different account for this game changes it in
        every server, and each of those servers applies its own approval rule again.
        """
        snapshot = fetched.snapshot
        replaced: list[LinkDetails] = []
        async with self._db.transaction():
            player = await self._players.upsert(adapter.key, snapshot.account_id, snapshot.name)
            await self._profiles.store(player, fetched)

            link = await self._links.get_link(user_id, adapter.key)
            if link is None:
                link = await self._links.create_link(user_id, adapter.key, player.id)
            elif link.player_id != player.id:
                replaced = await self._links.for_link(link.id)
                await self._links.set_player(link.id, player.id)
                link = Link(link.id, link.user_id, link.game, player.id, link.created_at)
            else:
                current = await self._links.get_guild_link(link.id, guild_id)
                if current is not None and current.status is not LinkStatus.DENIED:
                    # Confirming the same account again changes nothing and posts no second card.
                    return self._unchanged(current, snapshot.name)

            here = await self._request(link, adapter, guild_id, match_posts=match_posts, name=snapshot.name)
            elsewhere = [
                await self._request(
                    link,
                    adapter,
                    old.guild_link.guild_id,
                    match_posts=old.guild_link.match_posts,
                    name=snapshot.name,
                )
                for old in replaced
                if old.guild_link.guild_id != guild_id
            ]

        for old in replaced:
            await self._retire_card(old, WITHDRAWN_ACCOUNT_CHANGED)
        pending_elsewhere = [guild_link for guild_link in elsewhere if guild_link.status is LinkStatus.PENDING]
        for guild_link in pending_elsewhere:
            await self._notify_moderators(guild_link)
        card_posted = here.status is LinkStatus.PENDING and await self._notify_moderators(here)
        return LinkResult(here.status, snapshot.name, card_posted, len(pending_elsewhere))

    async def use_here(self, guild_id: int, user_id: int, adapter: GameAdapter, *, match_posts: bool) -> LinkResult:
        """Start using an existing link in this server, or ask again after a denial."""
        state = await self.state(guild_id, user_id, adapter.key)
        if state.link is None or state.player is None:
            raise NotLinked(adapter.key)
        if state.here is not None and state.here.status is not LinkStatus.DENIED:
            return self._unchanged(state.here, state.player.name)
        async with self._db.transaction():
            here = await self._request(
                state.link, adapter, guild_id, match_posts=match_posts, name=state.player.name
            )
        card_posted = here.status is LinkStatus.PENDING and await self._notify_moderators(here)
        return LinkResult(here.status, state.player.name, card_posted)

    # -- leaving and unlinking ----------------------------------------------------

    async def _record_removal(self, details: LinkDetails, *, actor_id: int | None, reason: str) -> None:
        pending = details.guild_link.status is LinkStatus.PENDING
        await self._audit.record(
            details.guild_link.guild_id,
            "link.withdrawn" if pending else "link.removed",
            actor_id=actor_id,
            target_user_id=details.link.user_id,
            game=details.link.game,
            detail={"name": details.player.name, "reason": reason},
        )

    async def stop_using_here(self, guild_id: int, user_id: int, game: str) -> bool:
        """Withdraw a request or stop using a link in this server. The link itself stays."""
        state = await self.state(guild_id, user_id, game)
        details = await self._links.details(state.here.id) if state.here else None
        if details is None:
            return False
        async with self._db.transaction():
            await self._links.delete_guild_link(details.guild_link.id)
            await self._record_removal(details, actor_id=user_id, reason="member")
        await self._retire_card(details, WITHDRAWN_BY_MEMBER)
        return True

    async def unlink(self, user_id: int, game: str) -> bool:
        """Delete a member's link for a game in every server."""
        link = await self._links.get_link(user_id, game)
        if link is None:
            return False
        used_in = await self._links.for_link(link.id)
        async with self._db.transaction():
            await self._links.delete_link(link.id)
            for details in used_in:
                await self._record_removal(details, actor_id=user_id, reason="unlinked")
        for details in used_in:
            await self._retire_card(details, WITHDRAWN_UNLINKED)
        return True

    async def member_left(self, guild_id: int, user_id: int) -> int:
        """Stop using a member's links in a server they left. Returns how many were in use."""
        used = await self._links.for_member(guild_id, user_id)
        if not used:
            return 0
        async with self._db.transaction():
            await self._links.remove_member(guild_id, user_id)
            for details in used:
                await self._record_removal(details, actor_id=None, reason="left")
        for details in used:
            await self._retire_card(details, WITHDRAWN_LEFT)
        return len(used)

    # -- moderators ---------------------------------------------------------------

    async def server_links(
        self,
        guild_id: int,
        *,
        user_id: int | None = None,
        game: str | None = None,
        status: LinkStatus | None = None,
        match_posts: bool = False,
    ) -> list[LinkDetails]:
        """Every link used in a server, oldest request first. `match_posts` keeps those that produce match posts."""
        return await self._links.for_guild(
            guild_id, game=game, status=status, user_id=user_id, match_posts=match_posts
        )

    async def server_link(self, guild_id: int, guild_link_id: int) -> LinkDetails | None:
        """One link, if it is used in this server."""
        details = await self._links.details(guild_link_id)
        return details if details is not None and details.guild_link.guild_id == guild_id else None

    async def _tell_moderators(self, details: LinkDetails, moderator_id: int, did: str) -> None:
        """Put one line about a moderator's action in the mod channel, if the server has one."""
        guild = await self._guilds.get(details.guild_link.guild_id)
        if guild is None or guild.mod_channel_id is None:
            return
        adapter = self._registry.get(details.link.game)
        game_name = adapter.name if adapter is not None else details.link.game
        line = did.format(
            member=f"<@{details.link.user_id}>", account=f"{game_name}, {safe_text(details.player.name, limit=32)}"
        )
        await self._messenger.notice(guild.mod_channel_id, f"<@{moderator_id}> {line}")

    async def lock_match_posts(
        self, guild_id: int, guild_link_id: int, moderator_id: int, *, locked: bool
    ) -> LinkDetails | None:
        """Switch a member's match posts off as a moderator, or leave the choice to the member again.

        Returns the link as it stands now, or None when it is no longer used in this server.
        """
        details = await self.server_link(guild_id, guild_link_id)
        if details is None:
            return None
        if (details.guild_link.match_posts_locked_by is not None) == locked:
            return details
        async with self._db.transaction():
            await self._links.lock_match_posts(guild_link_id, moderator_id if locked else None)
            await self._audit.record(
                guild_id,
                "match_posts.locked" if locked else "match_posts.unlocked",
                actor_id=moderator_id,
                target_user_id=details.link.user_id,
                game=details.link.game,
                detail={"name": details.player.name},
            )
        await self._tell_moderators(
            details,
            moderator_id,
            "switched match posts off for {member} ({account})."
            if locked
            else "left the choice about match posts to {member} again ({account}).",
        )
        return await self.server_link(guild_id, guild_link_id)

    async def remove_from_server(self, guild_id: int, guild_link_id: int, moderator_id: int) -> bool:
        """Stop using a member's link in this server, as a moderator. The member's link itself stays."""
        details = await self.server_link(guild_id, guild_link_id)
        if details is None:
            return False
        async with self._db.transaction():
            await self._links.delete_guild_link(guild_link_id)
            await self._record_removal(details, actor_id=moderator_id, reason="moderator")
        await self._retire_card(details, WITHDRAWN_BY_MODERATOR)
        await self._tell_moderators(details, moderator_id, "removed the link of {member} ({account}) from this server.")
        return True

    # -- match posts --------------------------------------------------------------

    async def set_match_posts(
        self, guild_id: int, user_id: int, adapter: GameAdapter, enabled: bool
    ) -> MatchPostChange:
        state = await self.state(guild_id, user_id, adapter.key)
        if state.here is None:
            return MatchPostChange.NOT_LINKED
        if enabled and not await self._posts_offered(guild_id, adapter):
            return MatchPostChange.NOT_OFFERED
        if not await self._links.set_match_posts(state.here.id, enabled):
            return MatchPostChange.LOCKED
        return MatchPostChange.CHANGED
