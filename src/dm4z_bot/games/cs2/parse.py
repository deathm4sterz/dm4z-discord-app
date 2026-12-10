from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from dm4z_bot.games.base import ModeRating, PlayerCandidate, ProfileSnapshot
from dm4z_bot.games.cs2.models import Cs2Profile, Cs2RecentMatch
from dm4z_bot.games.parsing import opt_float, opt_int, opt_str, opt_time, require_id, require_mapping

GAME_KEY = "cs2"
PROFILE_URL = "https://leetify.com/app/profile/{steam64_id}"

MODE_PREMIER = "premier"
MODE_FACEIT = "faceit"


def _section(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _numbers(value: object) -> dict[str, float]:
    """Keep the numeric entries of an object, so the card never formats anything else."""
    return {
        key: number
        for key, entry in _section(value).items()
        if (number := opt_float(entry)) is not None
    }


def _recent_match(raw: object) -> Cs2RecentMatch | None:
    if not isinstance(raw, Mapping):
        return None
    score = raw.get("score")
    points = [opt_int(part) for part in score] if isinstance(score, list) and len(score) == 2 else []
    return Cs2RecentMatch(
        map_name=opt_str(raw.get("map_name")) or "unknown",
        outcome=opt_str(raw.get("outcome")) or "unknown",
        score=(points[0], points[1]) if len(points) == 2 and None not in points else None,
        finished_at=opt_time(raw.get("finished_at")),
    )


def parse_profile(raw: Mapping[str, Any]) -> ProfileSnapshot:
    profile = require_mapping(raw, "CS2 profile")
    account_id = require_id(profile.get("steam64_id"), "Steam64 ID")
    ranks = _section(profile.get("ranks"))
    premier = opt_int(ranks.get("premier")) or None
    faceit_elo = opt_int(ranks.get("faceit_elo")) or None

    recent = profile.get("recent_matches")
    last_match = _recent_match(recent[0]) if isinstance(recent, list) and recent else None
    bans = profile.get("bans")

    ratings = tuple(
        ModeRating(mode=mode, rating=value)
        for mode, value in ((MODE_PREMIER, premier), (MODE_FACEIT, faceit_elo))
        if value is not None
    )
    return ProfileSnapshot(
        game=GAME_KEY,
        account_id=account_id,
        name=opt_str(profile.get("name")) or account_id,
        ratings=ratings,
        last_played_at=last_match.finished_at if last_match else None,
        detail=Cs2Profile(
            total_matches=opt_int(profile.get("total_matches")) or 0,
            ban_count=len(bans) if isinstance(bans, list) else 0,
            premier=premier,
            faceit_elo=faceit_elo,
            leetify_rank=opt_float(ranks.get("leetify")),
            rating=_numbers(profile.get("rating")),
            stats=_numbers(profile.get("stats")),
            last_match=last_match,
        ),
    )


def candidate_from_profile(raw: Mapping[str, Any]) -> PlayerCandidate:
    """Describe a looked-up profile as a pick-list option."""
    snapshot = parse_profile(raw)
    detail: Cs2Profile = snapshot.detail
    parts = []
    if detail.premier is not None:
        parts.append(f"Premier {detail.premier:,}")
    if detail.faceit_elo is not None:
        parts.append(f"FACEIT {detail.faceit_elo:,}")
    parts.append(f"{detail.total_matches:,} matches")
    return PlayerCandidate(
        account_id=snapshot.account_id,
        name=snapshot.name,
        detail=" · ".join(parts),
        profile_url=PROFILE_URL.format(steam64_id=snapshot.account_id),
    )
