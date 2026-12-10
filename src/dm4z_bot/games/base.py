"""What the bot needs from a game, and the data it exchanges with one.

Everything outside `dm4z_bot.games` talks to games through `GameAdapter`. Only a
game's own package knows its API's field names or how its cards look.
"""
from __future__ import annotations

from collections.abc import AsyncIterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol

import discord

from dm4z_bot.games.http import UpstreamError

MAX_CANDIDATES = 25  # a Discord select menu holds at most 25 options


class PlayerNotFound(Exception):
    """The game has no account with this ID."""


class InvalidPlayerQuery(Exception):
    """What the user typed cannot be looked up. The message says what to enter."""


class SchemaError(UpstreamError):
    """A response lacks something the parser requires. The API has likely changed."""


@dataclass(frozen=True)
class Mode:
    """A rating ladder of a game."""

    key: str
    name: str
    team: bool = False


@dataclass(frozen=True)
class Capabilities:
    name_search: bool  # players can be found by name, not only by ID or link
    live_matches: bool  # the game reports matches when they start and end
    recent_results: bool  # finished matches can be found by polling


@dataclass(frozen=True)
class PlayerCandidate:
    """A possible match for what a user typed, shown in a pick list."""

    account_id: str
    name: str
    detail: str | None = None
    profile_url: str | None = None


@dataclass(frozen=True)
class ModeRating:
    mode: str
    rating: int | None = None
    peak: int | None = None
    rank: int | None = None
    wins: int | None = None
    losses: int | None = None
    games: int | None = None
    streak: int | None = None
    active: bool = True


@dataclass(frozen=True)
class ProfileSnapshot:
    """A player's standing at one moment.

    `ratings` is what leaderboards, team balancing and history read. `detail`
    belongs to the game: only its own renderer looks inside.
    """

    game: str
    account_id: str
    name: str
    ratings: tuple[ModeRating, ...]
    last_played_at: datetime | None
    detail: object

    def rating_for(self, mode: str) -> ModeRating | None:
        return next((rating for rating in self.ratings if rating.mode == mode), None)


@dataclass(frozen=True)
class MatchPlayer:
    account_id: str | None  # None for a computer player
    name: str
    team: int | None
    won: bool | None  # None while the match runs or when the result is unknown
    rating: int | None
    detail: object


@dataclass(frozen=True)
class Match:
    game: str
    match_id: str
    started_at: datetime | None
    finished_at: datetime | None
    ranked: bool
    mode: str | None
    players: tuple[MatchPlayer, ...]
    detail: object

    @property
    def account_ids(self) -> frozenset[str]:
        return frozenset(player.account_id for player in self.players if player.account_id is not None)


@dataclass(frozen=True)
class MatchRenderContext:
    """What a server knows about the players of a match."""

    members: Mapping[str, int] = field(default_factory=dict)  # account ID -> Discord user ID
    followed: frozenset[str] = frozenset()  # account IDs of followed outside players
    emojis: Mapping[str, object] = field(default_factory=dict)  # application emojis by name

    @property
    def highlighted(self) -> frozenset[str]:
        return frozenset(self.members) | self.followed


@dataclass(frozen=True)
class LinkButton:
    label: str
    url: str


@dataclass(frozen=True)
class MatchMessage:
    embed: discord.Embed
    buttons: tuple[LinkButton, ...]


@dataclass(frozen=True)
class FeedConnected:
    """The feed is open. Matches already in progress follow as `MatchStarted`."""


@dataclass(frozen=True)
class FeedLost:
    """The feed dropped. The source is reconnecting."""


@dataclass(frozen=True)
class MatchStarted:
    raw: Mapping[str, Any]  # the match record, in the form `parse_match` reads


@dataclass(frozen=True)
class MatchEnded:
    match_id: str


LiveEvent = FeedConnected | FeedLost | MatchStarted | MatchEnded


class LiveSource(Protocol):
    """Reports matches of watched accounts as they start and end."""

    def listen(self, account_ids: Sequence[str]) -> AsyncIterator[LiveEvent]:
        """Yield events until closed, reconnecting as often as needed.

        A source may report a running match again after each `FeedConnected`.
        """


class MatchSupport(Protocol):
    """The match side of a game. Games without match data do not provide it."""

    live: LiveSource | None  # None when matches can be looked up but not followed

    async def fetch_match_raw(self, match_id: str) -> dict[str, Any] | None:
        """Return the API's current record of a match, or None if it has none."""

    def parse_match(self, raw: Mapping[str, Any]) -> Match:
        """Turn a stored or fresh match record into a `Match`."""

    def render_match(self, match: Match, context: MatchRenderContext, *, final: bool) -> MatchMessage:
        """Build the post for a match: the live card, or the closing card when `final`."""

    async def finished(self, match: Match) -> None:
        """Do whatever the game wants done once a match is over. Must not raise."""


class GameAdapter(Protocol):
    key: str  # short stable identifier, stored in the database
    name: str  # shown to users
    id_label: str  # what the game calls an account ID, used in prompts
    modes: tuple[Mode, ...]  # ladders offered for leaderboards
    default_mode: str
    capabilities: Capabilities
    matches: MatchSupport | None

    async def find_players(self, text: str) -> list[PlayerCandidate]:
        """Look up a name, an ID or a profile link. Returns at most MAX_CANDIDATES.

        Raises InvalidPlayerQuery when the text cannot be used for this game.
        """

    async def fetch_profile_raw(self, account_id: str) -> dict[str, Any]:
        """Fetch a player's profile in the form that is stored. Raises PlayerNotFound."""

    def parse_profile(self, raw: Mapping[str, Any]) -> ProfileSnapshot:
        """Turn a stored or fresh profile into a snapshot. Raises SchemaError."""

    def render_profile(self, snapshot: ProfileSnapshot, fetched_at: datetime) -> list[discord.Embed]:
        """Build the profile card."""

    def profile_url(self, account_id: str) -> str:
        """The public web page of a player."""

    async def aclose(self) -> None:
        """Release network resources."""
