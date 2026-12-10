from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class Cs2RecentMatch:
    map_name: str
    outcome: str
    score: tuple[int, int] | None
    finished_at: datetime | None


@dataclass(frozen=True)
class Cs2Profile:
    """The game-specific part of a CS2 profile snapshot, as Leetify reports it."""

    total_matches: int
    ban_count: int
    premier: int | None
    faceit_elo: int | None
    leetify_rank: float | None
    rating: Mapping[str, float]  # Leetify's sub-ratings: aim, positioning, utility, clutch, opening, ...
    stats: Mapping[str, float]
    last_match: Cs2RecentMatch | None
