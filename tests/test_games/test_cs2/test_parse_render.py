from __future__ import annotations

from datetime import UTC, datetime

import discord
import pytest

from dm4z_bot.games.base import ModeRating, PlayerCandidate, SchemaError
from dm4z_bot.games.cs2.models import Cs2Profile, Cs2RecentMatch
from dm4z_bot.games.cs2.parse import candidate_from_profile, parse_profile
from dm4z_bot.games.cs2.render import LEETIFY_LOGO, LEETIFY_PINK, render_profile
from tests.support import cs2_data

FETCHED_AT = datetime(2026, 12, 1, 8, 30, tzinfo=UTC)
LAST_MATCH_AT = datetime(2026, 11, 9, 13, 11, 26, tzinfo=UTC)

# -- parsing ------------------------------------------------------------------------


def test_parse_profile() -> None:
    snapshot = parse_profile(cs2_data.profile())

    assert (snapshot.game, snapshot.account_id, snapshot.name) == ("cs2", cs2_data.STEAM64_ID, "tallpine")
    assert snapshot.ratings == (ModeRating(mode="premier", rating=15250), ModeRating(mode="faceit", rating=1840))
    assert snapshot.last_played_at == LAST_MATCH_AT

    detail = snapshot.detail
    assert isinstance(detail, Cs2Profile)
    assert (detail.total_matches, detail.ban_count) == (400, 0)
    assert (detail.premier, detail.faceit_elo, detail.leetify_rank) == (15250, 1840, -1.25)
    assert detail.rating["aim"] == 61.42
    assert detail.stats["reaction_time_ms"] == 635.6
    assert detail.last_match == Cs2RecentMatch("de_dust2", "win", (13, 9), LAST_MATCH_AT)


def test_parse_profile_without_ranks_has_no_ladder_ratings() -> None:
    ranks = {"leetify": -5.83, "premier": None, "faceit_elo": 0}
    snapshot = parse_profile(cs2_data.profile(ranks=ranks))

    assert snapshot.ratings == ()
    assert (snapshot.detail.premier, snapshot.detail.faceit_elo, snapshot.detail.leetify_rank) == (None, None, -5.83)


def test_parse_profile_with_the_bare_minimum() -> None:
    snapshot = parse_profile({"steam64_id": cs2_data.STEAM64_ID})

    assert snapshot.name == cs2_data.STEAM64_ID
    assert snapshot.ratings == ()
    assert snapshot.last_played_at is None
    assert snapshot.detail == Cs2Profile(0, 0, None, None, None, {}, {}, None)


def test_parse_profile_ignores_values_of_the_wrong_kind() -> None:
    snapshot = parse_profile(
        cs2_data.profile(
            name=None,
            total_matches="many",
            bans=[{"platform": "faceit"}, {"platform": "vac"}],
            ranks="gold",
            rating={"aim": "sharp", "clutch": 0.1, "opening": None},
            stats=None,
            recent_matches=["yesterday"],
        )
    )

    assert snapshot.name == cs2_data.STEAM64_ID
    assert (snapshot.detail.total_matches, snapshot.detail.ban_count) == (0, 2)
    assert snapshot.detail.rating == {"clutch": 0.1}
    assert snapshot.detail.stats == {}
    assert snapshot.detail.last_match is None


@pytest.mark.parametrize(
    ("score", "expected"),
    [([13, 9], (13, 9)), ([13], None), ([13, "nine"], None), ("13-9", None), (None, None)],
)
def test_recent_match_score(score: object, expected: tuple[int, int] | None) -> None:
    recent = cs2_data.recent_match(score=score, map_name=None, outcome=None, finished_at="soon")
    last = parse_profile(cs2_data.profile(recent_matches=[recent])).detail.last_match

    assert last == Cs2RecentMatch("unknown", "unknown", expected, None)


@pytest.mark.parametrize("raw", [[], {"name": "tallpine"}, {"steam64_id": ""}])
def test_parse_profile_rejects_unexpected_shapes(raw: object) -> None:
    with pytest.raises(SchemaError):
        parse_profile(raw)  # type: ignore[arg-type]


def test_candidate_from_profile() -> None:
    assert candidate_from_profile(cs2_data.profile()) == PlayerCandidate(
        account_id=cs2_data.STEAM64_ID,
        name="tallpine",
        detail="Premier 15,250 · FACEIT 1,840 · 400 matches",
        profile_url=f"https://leetify.com/app/profile/{cs2_data.STEAM64_ID}",
    )
    unranked = candidate_from_profile(cs2_data.profile(ranks={}))
    assert unranked.detail == "400 matches"


# -- profile card -------------------------------------------------------------------


def _embed(**overrides: object) -> discord.Embed:
    embeds = render_profile(parse_profile(cs2_data.profile(**overrides)), FETCHED_AT)
    assert len(embeds) == 1
    return embeds[0]


def _fields(embed: discord.Embed) -> dict[str, str]:
    return {field.name: field.value for field in embed.fields}


def test_profile_card() -> None:
    embed = _embed()

    assert embed.author.name == "tallpine"
    assert embed.author.url == f"https://leetify.com/app/profile/{cs2_data.STEAM64_ID}"
    assert embed.author.icon_url == LEETIFY_LOGO
    assert embed.color.value == LEETIFY_PINK
    assert embed.description == f"Last match: **de\\_dust2** — Win 13-9 (<t:{int(LAST_MATCH_AT.timestamp())}:D>)"
    assert embed.footer.text == f"Steam64: {cs2_data.STEAM64_ID}"
    assert embed.timestamp == FETCHED_AT

    assert _fields(embed) == {
        ":chart_with_upwards_trend: RATING": "-0.01",
        ":mountain_snow: PEAK RATING": "🔷 15,250",
        ":trophy: WINRATE": "52% / 44%",
        ":dart: AIM": "61.4",
        ":round_pushpin: POSITIONING": "48.1",
        ":triangular_ruler: PREAIM": "16.68°",
        ":crossed_swords: OPENING": "-0.08",
        ":ice_cube: CLUTCH": "+0.08",
        ":skull: KD": "1.25",
        ":bomb: UTILITY": "55.5",
        ":tada: PARTY": "0.67",
        ":boom: AVG HE DMG": "8.0 / 0.4",
        ":video_game: MATCHES": "__400__ / 0.0%",
        ":zap: TIME TO DMG": "636ms",
        ":no_entry_sign: BANNED MATES": "0.00%",
    }
    assert all(field.inline for field in embed.fields)


@pytest.mark.parametrize(
    ("ranks", "label"),
    [
        ({"premier": 15250, "faceit_elo": 1840}, "🔷 15,250"),
        ({"premier": None, "faceit_elo": 1840}, "⚡ 1840"),
        ({"leetify": -5.83}, "~5.83 (Leetify)"),
        ({}, "N/A"),
    ],
)
def test_peak_rating_prefers_premier_then_faceit_then_leetify(ranks: dict[str, object], label: str) -> None:
    assert _fields(_embed(ranks=ranks))[":mountain_snow: PEAK RATING"] == label


def test_profile_card_with_no_data_shows_placeholders() -> None:
    embed = _embed(total_matches=0, rating={}, stats={}, recent_matches=[], ranks={})

    assert embed.description is None
    assert _fields(embed) == {
        ":chart_with_upwards_trend: RATING": "N/A",
        ":mountain_snow: PEAK RATING": "N/A",
        ":trophy: WINRATE": "?% / ?%",
        ":dart: AIM": "N/A",
        ":round_pushpin: POSITIONING": "N/A",
        ":triangular_ruler: PREAIM": "N/A°",
        ":crossed_swords: OPENING": "N/A",
        ":ice_cube: CLUTCH": "N/A",
        ":skull: KD": "N/A",
        ":bomb: UTILITY": "N/A",
        ":tada: PARTY": "N/A",
        ":boom: AVG HE DMG": "N/A / N/A",
        ":video_game: MATCHES": "__0__ / 0.0%",
        ":zap: TIME TO DMG": "N/A",
        ":no_entry_sign: BANNED MATES": "0.00%",
    }


def test_rating_uses_the_side_that_is_known() -> None:
    fields = _fields(_embed(rating={"ct_leetify": 0.5}))
    assert fields[":chart_with_upwards_trend: RATING"] == "+0.50"


def test_trade_ratio_needs_a_nonzero_base() -> None:
    stats = {"traded_deaths_success_percentage": 0, "trade_kills_success_percentage": 50.0}
    assert _fields(_embed(stats=stats))[":skull: KD"] == "N/A"


def test_ban_share_of_matches() -> None:
    fields = _fields(_embed(bans=[{"platform": "vac"}], total_matches=8))
    assert fields[":video_game: MATCHES"] == "__8__ / 12.5%"
    assert fields[":no_entry_sign: BANNED MATES"] == "12.50%"


def test_last_match_line_without_score_or_date() -> None:
    recent = cs2_data.recent_match(score=None, finished_at=None, outcome="tie", map_name="de_**mirage**")
    assert _embed(recent_matches=[recent]).description == "Last match: **de\\_\\*\\*mirage\\*\\*** — Tie"
