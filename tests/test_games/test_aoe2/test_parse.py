from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest

from dm4z_bot.games.aoe2.models import Aoe2MatchInfo, Aoe2MatchPlayer, Aoe2Profile
from dm4z_bot.games.aoe2.parse import parse_candidate, parse_match, parse_profile, trim_match
from dm4z_bot.games.base import ModeRating, PlayerCandidate, SchemaError
from tests.support import aoe2_data

# -- profile ------------------------------------------------------------------------


def test_parse_profile() -> None:
    snapshot = parse_profile(aoe2_data.profile())

    assert (snapshot.game, snapshot.account_id, snapshot.name) == ("aoe2", "1001", "rookfall")
    assert snapshot.rating_for("rm_1v1") == ModeRating(
        mode="rm_1v1", rating=1432, peak=1490, rank=4210, wins=310, losses=290, games=612, streak=-2, active=True
    )
    team = snapshot.rating_for("rm_team")
    assert team is not None
    assert (team.rating, team.active) == (1380, False)
    assert snapshot.rating_for("ew_1v1") == ModeRating(
        mode="ew_1v1", wins=0, losses=0, games=0, streak=0, active=False
    )
    # The newest match across all ladders.
    assert snapshot.last_played_at == datetime(2026, 12, 2, 18, 0, tzinfo=UTC)

    detail = snapshot.detail
    assert isinstance(detail, Aoe2Profile)
    assert (detail.clan, detail.country, detail.country_icon, detail.platform) == ("OAK", "nz", "🇳🇿", "Steam")
    assert detail.avatar_url == "https://avatars.example/rookfall_medium.jpg"
    assert [ladder.abbreviation for ladder in detail.leaderboards] == ["RM 1v1", "RM Team", "EW 1v1"]
    assert detail.leaderboards[0].rank_country == 37
    assert detail.leaderboards[2].last_match_at is None


def test_parse_profile_with_the_bare_minimum() -> None:
    snapshot = parse_profile({"profileId": "1001", "name": ""})

    assert snapshot.name == "#1001"
    assert snapshot.ratings == ()
    assert snapshot.last_played_at is None
    assert snapshot.detail == Aoe2Profile(None, None, None, None, None, ())


def test_ladder_abbreviation_falls_back_to_its_id() -> None:
    snapshot = parse_profile(aoe2_data.profile(leaderboards=[{"leaderboardId": "ror_1v1"}]))
    assert snapshot.detail.leaderboards[0].abbreviation == "ror_1v1"
    assert snapshot.ratings == (ModeRating(mode="ror_1v1", active=False),)


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        (["not", "an", "object"], "AoE2 profile is not an object"),
        ({"name": "rookfall"}, "AoE2 profile ID is missing"),
        ({"profileId": 1001}, "AoE2 profile has no name"),
        ({"profileId": 1001, "name": "x", "leaderboards": {}}, "AoE2 leaderboard list is not a list"),
        ({"profileId": 1001, "name": "x", "leaderboards": ["rm_1v1"]}, "AoE2 leaderboard entry is not an object"),
        ({"profileId": 1001, "name": "x", "leaderboards": [{"rating": 1}]}, "has no leaderboardId"),
    ],
)
def test_parse_profile_rejects_unexpected_shapes(raw: object, message: str) -> None:
    with pytest.raises(SchemaError, match=message):
        parse_profile(raw)  # type: ignore[arg-type]


# -- pick-list entries --------------------------------------------------------------


def test_parse_candidate_from_a_search_entry() -> None:
    assert parse_candidate(aoe2_data.search_entry()) == PlayerCandidate(
        account_id="1001",
        name="[OAK] rookfall",
        detail="🇳🇿 · 612 games · Steam",
        profile_url="https://www.aoe2companion.com/players/1001",
    )


def test_parse_candidate_from_a_full_profile() -> None:
    assert parse_candidate(aoe2_data.profile()).detail == "🇳🇿 · 832 games · Steam"
    assert parse_candidate(aoe2_data.profile(games=None, country=None)).detail == "Steam"


def test_parse_candidate_with_nothing_but_a_name() -> None:
    candidate = parse_candidate({"profileId": 2002, "name": "tallpine"})
    assert (candidate.name, candidate.detail) == ("tallpine", None)


def test_parse_candidate_rejects_unexpected_shapes() -> None:
    with pytest.raises(SchemaError):
        parse_candidate("rookfall")
    with pytest.raises(SchemaError):
        parse_candidate({"name": "rookfall"})


# -- matches ------------------------------------------------------------------------


def test_parse_match_from_the_live_feed() -> None:
    match = parse_match(aoe2_data.live_match())

    assert (match.game, match.match_id) == ("aoe2", "9000001")
    assert match.started_at == datetime(2026, 12, 9, 19, 17, 23, tzinfo=UTC)
    assert match.finished_at is None
    assert (match.ranked, match.mode) == (True, "rm_team")
    assert match.detail == Aoe2MatchInfo(
        map_name="Arabia",
        map_size="Medium (4 player)",
        map_image_url=aoe2_data.MAP_IMAGE,
        leaderboard_name="Team Random Map",
        server="australiasoutheast",
    )

    assert [player.name for player in match.players] == ["rookfall", "tallpine", "emberwake", "AI (Hard)"]
    assert [player.team for player in match.players] == [1, 1, 2, 2]
    assert [player.won for player in match.players] == [None] * 4
    assert [player.rating for player in match.players] == [1432, None, 1432, None]
    assert match.account_ids == frozenset({"1001", "2002", "3003"})

    first, computer = match.players[0], match.players[3]
    assert first.detail == Aoe2MatchPlayer(
        civ="franks", civ_name="Franks", color="1", country="nz", team_name="Team 1"
    )
    assert computer.account_id is None
    assert computer.detail.country is None


def test_parse_match_looked_up_by_id_reads_players_from_teams() -> None:
    match = parse_match(aoe2_data.finished_match(team_one_won=False))

    assert match.finished_at == datetime(2026, 12, 9, 19, 46, 3, tzinfo=UTC)
    assert [(player.name, player.team, player.won) for player in match.players] == [
        ("rookfall", 1, False),
        ("tallpine", 1, False),
        ("emberwake", 2, True),
        ("AI (Hard)", 2, True),
    ]
    assert match.players[0].detail.team_name is None


def test_parse_match_without_a_result_yet() -> None:
    match = parse_match(aoe2_data.finished_match(team_one_won=None, finished=None))
    assert match.finished_at is None
    assert {player.won for player in match.players} == {None}


@pytest.mark.parametrize(
    ("leaderboard_id", "ranked"),
    [("rm_1v1", True), ("ew_team", True), ("unranked", False), (None, False)],
)
def test_ranked_comes_from_the_leaderboard(leaderboard_id: str | None, ranked: bool) -> None:
    match = parse_match(aoe2_data.live_match(leaderboardId=leaderboard_id))
    assert (match.ranked, match.mode) == (ranked, leaderboard_id)


def test_parse_match_fills_gaps_with_defaults() -> None:
    odd_player = {"profileId": 5, "color": None, "won": "yes", "team": None}
    match = parse_match({"matchId": "77", "players": [odd_player, {"profileId": 6, "color": True}]})

    assert match.match_id == "77"
    assert (match.started_at, match.ranked, match.mode) == (None, False, None)
    assert match.detail == Aoe2MatchInfo("Unknown Map", None, None, "Unknown", None)
    player = match.players[0]
    assert (player.name, player.team, player.won, player.rating) == ("Unknown", None, None, None)
    assert player.detail == Aoe2MatchPlayer(None, None, None, None, None)
    assert match.players[1].detail.color is None


def test_parse_match_without_any_player_list() -> None:
    assert parse_match({"matchId": 77}).players == ()
    assert parse_match({"matchId": 77, "teams": [{"teamId": 1}]}).players == ()


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        ("9000001", "AoE2 match is not an object"),
        ({"players": []}, "AoE2 match ID is missing"),
        ({"matchId": 1, "players": {}}, "AoE2 match player list is not a list"),
        ({"matchId": 1, "players": ["rookfall"]}, "AoE2 match player is not an object"),
        ({"matchId": 1, "players": [{"name": "rookfall"}]}, "AoE2 match player ID is missing"),
        ({"matchId": 1, "teams": {}}, "AoE2 match team list is not a list"),
        ({"matchId": 1, "teams": ["one"]}, "AoE2 match team is not an object"),
        ({"matchId": 1, "teams": [{"players": "rookfall"}]}, "AoE2 team players is not a list"),
    ],
)
def test_parse_match_rejects_unexpected_shapes(raw: object, message: str) -> None:
    with pytest.raises(SchemaError, match=message):
        parse_match(raw)  # type: ignore[arg-type]


# -- trimming -----------------------------------------------------------------------


@pytest.mark.parametrize("raw", [aoe2_data.live_match(), aoe2_data.finished_match()])
def test_trim_match_keeps_everything_the_parser_reads(raw: dict) -> None:
    trimmed = trim_match({**raw, "password": False, "speedName": "Normal"})

    assert parse_match(trimmed) == parse_match(raw)
    assert not {"name", "password", "speedName"} & set(trimmed)
    assert len(json.dumps(trimmed)) < len(json.dumps(raw))


def test_trim_match_drops_player_fields_no_card_shows() -> None:
    raw = aoe2_data.live_match()
    raw["players"][0].update(avatarFullUrl="https://img.example/a.png", steamId="765", games=900)

    assert set(trim_match(raw)["players"][0]) <= {
        "profileId", "name", "team", "teamName", "won", "rating", "civ", "civName", "color", "country",
    }  # fmt: skip


def test_trim_match_without_any_player_list() -> None:
    assert trim_match({"matchId": 5, "extra": 1}) == {"matchId": 5}


@pytest.mark.parametrize(
    "raw",
    [
        {"matchId": 5, "players": "nobody"},
        {"matchId": 5, "players": ["text"]},
        {"matchId": 5, "teams": "none"},
        {"matchId": 5, "teams": ["text"]},
        {"matchId": 5, "teams": [{"players": "nobody"}]},
    ],
)
def test_trim_match_leaves_unexpected_shapes_for_the_parser(raw: dict) -> None:
    with pytest.raises(SchemaError):
        parse_match(raw)
    with pytest.raises(SchemaError):
        parse_match(trim_match(raw))
