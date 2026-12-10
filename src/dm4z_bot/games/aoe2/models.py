from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from dm4z_bot.games.base import ModeRating


@dataclass(frozen=True)
class Aoe2Leaderboard:
    """One ladder of a profile, with the parts only the AoE2 card shows."""

    rating: ModeRating
    abbreviation: str
    rank_country: int | None
    last_match_at: datetime | None


@dataclass(frozen=True)
class Aoe2Profile:
    """The game-specific part of an AoE2 profile snapshot."""

    clan: str | None
    country: str | None
    country_icon: str | None
    avatar_url: str | None
    platform: str | None
    leaderboards: tuple[Aoe2Leaderboard, ...]


@dataclass(frozen=True)
class Aoe2MatchInfo:
    """The game-specific part of an AoE2 match."""

    map_name: str
    map_size: str | None
    map_image_url: str | None
    leaderboard_name: str
    server: str | None


@dataclass(frozen=True)
class Aoe2MatchPlayer:
    """The game-specific part of a player in an AoE2 match."""

    civ: str | None
    civ_name: str | None
    color: str | None
    country: str | None
    team_name: str | None
