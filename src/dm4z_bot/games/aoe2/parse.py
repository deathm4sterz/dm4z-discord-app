from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from dm4z_bot.games.aoe2.models import Aoe2Leaderboard, Aoe2MatchInfo, Aoe2MatchPlayer, Aoe2Profile
from dm4z_bot.games.base import (
    Match,
    MatchPlayer,
    ModeRating,
    PlayerCandidate,
    ProfileSnapshot,
    SchemaError,
)
from dm4z_bot.games.parsing import (
    opt_int,
    opt_str,
    opt_time,
    require_id,
    require_list,
    require_mapping,
)
from dm4z_bot.games.text import flag_emoji

GAME_KEY = "aoe2"
PROFILE_URL = "https://www.aoe2companion.com/players/{profile_id}"

AI_PROFILE_ID = "-1"
UNRANKED_LEADERBOARD = "unranked"


def _name(raw: Mapping[str, Any], account_id: str, what: str) -> str:
    name = raw.get("name")
    if not isinstance(name, str):
        raise SchemaError(f"{what} has no name")
    return name or f"#{account_id}"


def _leaderboard(raw: object) -> Aoe2Leaderboard:
    entry = require_mapping(raw, "AoE2 leaderboard entry")
    mode = opt_str(entry.get("leaderboardId"))
    if mode is None:
        raise SchemaError("AoE2 leaderboard entry has no leaderboardId")
    return Aoe2Leaderboard(
        rating=ModeRating(
            mode=mode,
            rating=opt_int(entry.get("rating")),
            peak=opt_int(entry.get("maxRating")),
            rank=opt_int(entry.get("rank")),
            wins=opt_int(entry.get("wins")),
            losses=opt_int(entry.get("losses")),
            games=opt_int(entry.get("games")),
            streak=opt_int(entry.get("streak")),
            active=bool(entry.get("active")),
        ),
        abbreviation=opt_str(entry.get("abbreviation")) or mode,
        rank_country=opt_int(entry.get("rankCountry")),
        last_match_at=opt_time(entry.get("lastMatchTime")),
    )


def parse_profile(raw: Mapping[str, Any]) -> ProfileSnapshot:
    profile = require_mapping(raw, "AoE2 profile")
    account_id = require_id(profile.get("profileId"), "AoE2 profile ID")
    entries = require_list(profile.get("leaderboards", []), "AoE2 leaderboard list")
    leaderboards = tuple(_leaderboard(entry) for entry in entries)
    played = [leaderboard.last_match_at for leaderboard in leaderboards if leaderboard.last_match_at]

    return ProfileSnapshot(
        game=GAME_KEY,
        account_id=account_id,
        name=_name(profile, account_id, "AoE2 profile"),
        ratings=tuple(leaderboard.rating for leaderboard in leaderboards),
        last_played_at=max(played, default=None),
        detail=Aoe2Profile(
            clan=opt_str(profile.get("clan")),
            country=opt_str(profile.get("country")),
            country_icon=opt_str(profile.get("countryIcon")),
            avatar_url=opt_str(profile.get("avatarMediumUrl")),
            platform=opt_str(profile.get("platformName")),
            leaderboards=leaderboards,
        ),
    )


def parse_candidate(raw: object) -> PlayerCandidate:
    """Read one entry of a search answer, or a full profile, as a pick-list option."""
    entry = require_mapping(raw, "AoE2 player entry")
    account_id = require_id(entry.get("profileId"), "AoE2 profile ID")
    name = _name(entry, account_id, "AoE2 player entry")
    clan = opt_str(entry.get("clan"))

    parts = [flag_emoji(opt_str(entry.get("country")))]
    games = opt_int(entry.get("games"))
    if games is not None:
        parts.append(f"{games:,} games")
    parts.append(opt_str(entry.get("platformName")) or "")

    return PlayerCandidate(
        account_id=account_id,
        name=f"[{clan}] {name}" if clan else name,
        detail=" · ".join(part for part in parts if part) or None,
        profile_url=PROFILE_URL.format(profile_id=account_id),
    )


# What the match card shows. Everything else in a match record is dropped before it is stored.
_MATCH_KEYS = (
    "matchId", "started", "finished", "leaderboardId", "leaderboardName",
    "mapName", "mapSizeName", "mapImageUrl", "server",
)  # fmt: skip
_MATCH_PLAYER_KEYS = ("profileId", "name", "team", "teamName", "won", "rating", "civ", "civName", "color", "country")


def _trim_players(entries: object) -> object:
    if not isinstance(entries, list):
        return entries  # left for the parser to complain about
    return [
        {key: entry[key] for key in _MATCH_PLAYER_KEYS if key in entry} if isinstance(entry, Mapping) else entry
        for entry in entries
    ]


def _trim_team(team: object) -> object:
    if not isinstance(team, Mapping):
        return team
    return {"players": _trim_players(team.get("players", []))}


def trim_match(raw: Mapping[str, Any]) -> dict[str, Any]:
    """Reduce a match record, from the live feed or a lookup, to the fields the cards use."""
    trimmed: dict[str, Any] = {key: raw[key] for key in _MATCH_KEYS if key in raw}
    if "players" in raw:
        trimmed["players"] = _trim_players(raw["players"])
    elif "teams" in raw:
        teams = raw["teams"]
        trimmed["teams"] = [_trim_team(team) for team in teams] if isinstance(teams, list) else teams
    return trimmed


def _match_player(raw: object) -> MatchPlayer:
    entry = require_mapping(raw, "AoE2 match player")
    profile_id = require_id(entry.get("profileId"), "AoE2 match player ID")
    won = entry.get("won")
    color = entry.get("color")
    return MatchPlayer(
        account_id=None if profile_id == AI_PROFILE_ID else profile_id,
        name=opt_str(entry.get("name")) or "Unknown",
        team=opt_int(entry.get("team")),
        won=won if isinstance(won, bool) else None,
        rating=opt_int(entry.get("rating")),
        detail=Aoe2MatchPlayer(
            civ=opt_str(entry.get("civ")),
            civ_name=opt_str(entry.get("civName")),
            color=None if color is None or isinstance(color, bool) else str(color),
            country=opt_str(entry.get("country")),
            team_name=opt_str(entry.get("teamName")),
        ),
    )


def _player_entries(match: Mapping[str, Any]) -> Iterable[object]:
    """Yield player entries from either shape the API uses.

    The live feed sends a flat `players` list. A match looked up by ID nests the
    players under `teams`.
    """
    if "players" in match:
        yield from require_list(match["players"], "AoE2 match player list")
        return
    for team in require_list(match.get("teams", []), "AoE2 match team list"):
        yield from require_list(require_mapping(team, "AoE2 match team").get("players", []), "AoE2 team players")


def parse_match(raw: Mapping[str, Any]) -> Match:
    match = require_mapping(raw, "AoE2 match")
    leaderboard_id = opt_str(match.get("leaderboardId"))
    return Match(
        game=GAME_KEY,
        match_id=require_id(match.get("matchId"), "AoE2 match ID"),
        started_at=opt_time(match.get("started")),
        finished_at=opt_time(match.get("finished")),
        ranked=leaderboard_id is not None and leaderboard_id != UNRANKED_LEADERBOARD,
        mode=leaderboard_id,
        players=tuple(_match_player(entry) for entry in _player_entries(match)),
        detail=Aoe2MatchInfo(
            map_name=opt_str(match.get("mapName")) or "Unknown Map",
            map_size=opt_str(match.get("mapSizeName")),
            map_image_url=opt_str(match.get("mapImageUrl")),
            leaderboard_name=opt_str(match.get("leaderboardName")) or "Unknown",
            server=opt_str(match.get("server")),
        ),
    )
