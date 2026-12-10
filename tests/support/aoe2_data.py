"""Made-up AoE2 API answers, shaped like the real ones."""
from __future__ import annotations

from typing import Any

MAP_IMAGE = "https://maps.example/rm_arabia.png"


def ladder(leaderboard_id: str = "rm_1v1", abbreviation: str = "RM 1v1", **overrides: Any) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "leaderboardId": leaderboard_id,
        "leaderboardName": abbreviation,
        "abbreviation": abbreviation,
        "rank": 4210,
        "rankCountry": 37,
        "rating": 1432,
        "maxRating": 1490,
        "wins": 310,
        "losses": 290,
        "games": 612,
        "drops": 12,
        "streak": -2,
        "active": True,
        "lastMatchTime": "2026-11-30T20:15:00.000Z",
    }
    entry.update(overrides)
    return entry


def profile(**overrides: Any) -> dict[str, Any]:
    """A full profile answer, including the bulky parts the client throws away."""
    data: dict[str, Any] = {
        "params": {"language": "en"},
        "profileId": 1001,
        "name": "rookfall",
        "clan": "OAK",
        "country": "nz",
        "countryIcon": "🇳🇿",
        "countryName": "New Zealand",
        "platformName": "Steam",
        "steamId": "76561190000000001",
        "games": "832",  # the API sends these two totals as text
        "drops": "12",
        "avatarMediumUrl": "https://avatars.example/rookfall_medium.jpg",
        "leaderboards": [
            ladder(),
            ladder(
                "rm_team",
                "RM Team",
                rating=1380,
                maxRating=1401,
                rank=9100,
                rankCountry=80,
                wins=120,
                losses=100,
                games=220,
                streak=4,
                active=False,
                lastMatchTime="2026-12-02T18:00:00.000Z",
            ),
            ladder("ew_1v1", "EW 1v1", rating=None, maxRating=None, rank=None, rankCountry=None, wins=0,
                   losses=0, games=0, streak=0, active=False, lastMatchTime=None),
        ],
        "ratings": [{"leaderboardId": "rm_1v1", "ratings": [{"rating": 1432, "date": "2026-11-30"}] * 50}],
        "stats": [{"leaderboardId": "rm_1v1", "civ": [], "map": [], "allies": [], "opponents": []}],
        "matches": [{"matchId": 9000001}],
    }
    data.update(overrides)
    return data


def search_entry(profile_id: int = 1001, name: str = "rookfall", **overrides: Any) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "profileId": profile_id,
        "name": name,
        "clan": "OAK",
        "country": "nz",
        "games": "612",
        "platformName": "Steam",
        "avatarMediumUrl": "https://avatars.example/rookfall_medium.jpg",
    }
    entry.update(overrides)
    return entry


def search(*entries: dict[str, Any]) -> dict[str, Any]:
    return {"page": 1, "perPage": 20, "count": len(entries), "profiles": list(entries)}


def match_player(profile_id: int, name: str, team: int | None, **overrides: Any) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "profileId": profile_id,
        "name": name,
        "civ": "franks",
        "civName": "Franks",
        "color": team,
        "colorHex": "#405BFF",
        "slot": 0,
        "status": "player",
        "team": team,
        "country": "nz",
        "rating": 1432,
    }
    entry.update(overrides)
    return entry


def _match_base(match_id: int, overrides: dict[str, Any], **shape: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "matchId": match_id,
        "started": "2026-12-09T19:17:23.000Z",
        "finished": None,
        "leaderboardId": "rm_team",
        "leaderboardName": "Team Random Map",
        "name": "AUTOMATCH",
        "server": "australiasoutheast",
        "mapName": "Arabia",
        "mapSizeName": "Medium (4 player)",
        "mapImageUrl": MAP_IMAGE,
    }
    data.update(shape)
    data.update(overrides)
    return data


def live_match(match_id: int = 9000001, **overrides: Any) -> dict[str, Any]:
    """A running match as the live feed sends it: one flat player list."""
    players = [
        match_player(1001, "rookfall", 1, teamName="Team 1"),
        match_player(2002, "tallpine", 1, teamName="Team 1", civ="mayans", civName="Mayans", color=3, rating=None),
        match_player(3003, "emberwake", 2, teamName="Team 2", civ="huns", civName="Huns", country="ca"),
        match_player(-1, "AI (Hard)", 2, teamName="Team 2", civ="goths", civName="Goths", country=None,
                     color=4, rating=None),
    ]
    return _match_base(match_id, overrides, players=players)


def finished_match(match_id: int = 9000001, *, team_one_won: bool | None = True, **overrides: Any) -> dict[str, Any]:
    """A match looked up by ID: players are nested under their teams."""
    def result(team: int) -> dict[str, Any]:
        if team_one_won is None:
            return {"won": None}
        return {"won": team_one_won if team == 1 else not team_one_won, "ratingDiff": 12}

    teams = [
        {
            "teamId": 1,
            "players": [
                match_player(1001, "rookfall", 1, **result(1)),
                match_player(2002, "tallpine", 1, civ="mayans", civName="Mayans", color=3, **result(1)),
            ],
        },
        {
            "teamId": 2,
            "players": [
                match_player(3003, "emberwake", 2, civ="huns", civName="Huns", country="ca", **result(2)),
                match_player(-1, "AI (Hard)", 2, civ="goths", civName="Goths", country=None, color=4,
                             rating=None, **result(2)),
            ],
        },
    ]
    return _match_base(match_id, overrides, teams=teams, finished="2026-12-09T19:46:03.000Z")
