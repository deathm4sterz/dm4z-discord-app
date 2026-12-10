from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any


class LinkStatus(StrEnum):
    """Where a member's link stands in one server."""

    PENDING = "pending"
    ACTIVE = "active"
    DENIED = "denied"


class MatchPostMode(StrEnum):
    """A server's policy for match posts of one game."""

    OFF = "off"
    MEMBER_OFF = "member_off"  # members choose, off until they switch it on
    MEMBER_ON = "member_on"  # members choose, on until they switch it off


class MatchFilter(StrEnum):
    """Which matches a server wants posted."""

    ALL = "all"
    RANKED = "ranked"
    SHARED = "shared"  # only matches with two or more of the server's members


class MatchStatus(StrEnum):
    LIVE = "live"
    FINISHED = "finished"
    UNRESOLVED = "unresolved"  # closed without a result the bot could find


class PostState(StrEnum):
    """Where the Discord message for a match stands in one server."""

    SENDING = "sending"  # claimed, message not sent yet
    LIVE = "live"
    FINAL = "final"
    FAILED = "failed"


@dataclass(frozen=True)
class Guild:
    guild_id: int
    mod_channel_id: int | None
    approver_role_id: int | None
    approval_required: bool
    active: bool


@dataclass(frozen=True)
class GuildGame:
    guild_id: int
    game: str
    enabled: bool
    channel_id: int | None
    panel_message_id: int | None
    match_posts: MatchPostMode
    match_filter: MatchFilter
    leaderboard_mode: str | None
    weekly_post_dow: int | None
    weekly_post_hour_utc: int | None
    milestones: bool


@dataclass(frozen=True)
class Player:
    """One game account the bot knows about, linked or followed."""

    id: int
    game: str
    account_id: str
    name: str
    fetched_at: datetime | None  # last successful snapshot
    checked_at: datetime | None  # last attempt, successful or not
    fetch_failures: int


@dataclass(frozen=True)
class StoredProfile:
    """The latest raw API response kept for a player."""

    raw: Mapping[str, Any]
    fetched_at: datetime


@dataclass(frozen=True)
class Link:
    """A Discord user's claim on a game account. One per user and game."""

    id: int
    user_id: int
    game: str
    player_id: int
    created_at: datetime


@dataclass(frozen=True)
class GuildLink:
    """A link's opt-in and approval state in one server."""

    id: int
    link_id: int
    guild_id: int
    status: LinkStatus
    match_posts: bool
    match_posts_locked_by: int | None
    requested_at: datetime
    reviewed_by: int | None
    reviewed_at: datetime | None
    deny_reason: str | None
    mod_channel_id: int | None
    mod_message_id: int | None
    reminded_at: datetime | None


@dataclass(frozen=True)
class LinkDetails:
    """A server link together with the user link and player it points at."""

    guild_link: GuildLink
    link: Link
    player: Player


@dataclass(frozen=True)
class RatingPoint:
    mode: str
    recorded_at: datetime
    rating: int | None
    wins: int | None
    losses: int | None


@dataclass(frozen=True)
class AuditEntry:
    id: int
    guild_id: int
    actor_id: int | None
    action: str
    target_user_id: int | None
    game: str | None
    detail: Mapping[str, Any]
    created_at: datetime


@dataclass(frozen=True)
class MatchRecord:
    """A match the bot has seen. `raw` is the result once there is one, the start record until then."""

    id: int
    game: str
    external_id: str  # the game's own match ID
    status: MatchStatus
    started_at: datetime | None
    finished_at: datetime | None
    raw: Mapping[str, Any]
    created_at: datetime


@dataclass(frozen=True)
class MatchPost:
    """The Discord message for a match in one server."""

    match_id: int
    guild_id: int
    channel_id: int
    message_id: int | None
    state: PostState


@dataclass(frozen=True)
class Watcher:
    """A member whose matches a server wants posted, and where."""

    guild_id: int
    user_id: int
    account_id: str
    channel_id: int
    match_filter: MatchFilter
