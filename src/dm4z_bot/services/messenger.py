"""What the services ask Discord to do when no interaction is at hand.

Services decide what happened and describe it with the dataclasses below. The
Discord side (`dm4z_bot.ui.messenger`) turns that into embeds, buttons and
messages. Tests use a fake that records the calls.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from dm4z_bot.core.models import LinkStatus
from dm4z_bot.games.base import MatchMessage


@dataclass(frozen=True)
class MessageRef:
    channel_id: int
    message_id: int


@dataclass(frozen=True)
class RequestCard:
    """Everything a moderator sees about one link request."""

    guild_link_id: int
    guild_id: int
    user_id: int
    game: str
    game_name: str
    player_name: str
    account_id: str
    profile_url: str
    summary: tuple[str, ...]
    wants_match_posts: bool
    warnings: tuple[str, ...]
    status: LinkStatus
    requested_at: datetime
    reviewed_by: int | None = None
    reviewed_at: datetime | None = None
    deny_reason: str | None = None
    withdrawn: str | None = None  # why the request no longer needs a decision, when it does not


@dataclass(frozen=True)
class DecisionNotice:
    """What a member is told about a moderator's decision."""

    guild_id: int
    user_id: int
    game_name: str
    player_name: str
    approved: bool
    reason: str | None = None


class Messenger(Protocol):
    def channel_problems(self, guild_id: int, channel_id: int) -> tuple[str, ...]:
        """Why the bot cannot use a channel for its posts. Empty when it can."""

    async def post_request_card(self, channel_id: int, card: RequestCard) -> int | None:
        """Post a request card with its buttons. Returns the message ID, or None if posting failed."""

    async def update_request_card(self, ref: MessageRef, card: RequestCard) -> bool:
        """Redraw a request card, without buttons once it needs no decision."""

    async def dm_decision(self, notice: DecisionNotice) -> bool:
        """Tell a member privately about a decision. Returns False when their DMs are closed."""

    async def notice(self, channel_id: int, text: str) -> bool:
        """Post one plain line that pings nobody."""

    async def post_panel(self, channel_id: int, game: str, game_name: str) -> int | None:
        """Post a game channel's panel with its buttons, pinned if allowed. Returns the message ID."""

    async def delete_message(self, ref: MessageRef) -> bool:
        """Remove one of the bot's own messages."""

    async def post_match(self, channel_id: int, message: MatchMessage) -> int | None:
        """Post a match card with its link buttons. Returns the message ID, or None if posting failed."""

    async def update_match(self, ref: MessageRef, message: MatchMessage) -> bool:
        """Replace a match card, as when the match is over."""

    async def emojis(self) -> Mapping[str, object]:
        """The bot's own emojis by name, for cards that use them. Empty when they cannot be read."""
