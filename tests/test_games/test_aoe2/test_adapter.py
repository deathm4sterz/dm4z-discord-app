from __future__ import annotations

import pytest

from dm4z_bot.games.aoe2.adapter import Aoe2Adapter
from dm4z_bot.games.aoe2.client import Aoe2Client
from dm4z_bot.games.aoe2.live import Aoe2LiveSource
from dm4z_bot.games.base import MatchRenderContext, PlayerNotFound, SchemaError
from dm4z_bot.games.http import UpstreamRejected
from tests.support import aoe2_data
from tests.support.http import FakeUpstream


@pytest.fixture
def upstream() -> FakeUpstream:
    return FakeUpstream()


@pytest.fixture
def insights() -> FakeUpstream:
    return FakeUpstream()


@pytest.fixture
async def adapter(upstream: FakeUpstream, insights: FakeUpstream):
    adapter = Aoe2Adapter(Aoe2Client(upstream.client(), insights.client("https://insights.test", retries=0)))
    yield adapter
    await adapter.aclose()


async def test_default_construction_needs_no_network() -> None:
    adapter = Aoe2Adapter()
    assert isinstance(adapter.matches.live, Aoe2LiveSource)
    await adapter.aclose()


async def test_a_live_source_can_be_handed_in(upstream: FakeUpstream) -> None:
    source = Aoe2LiveSource()
    adapter = Aoe2Adapter(Aoe2Client(upstream.client()), live=source)
    assert adapter.matches.live is source
    await adapter.aclose()


# -- finding players ----------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "1001",
        "  1001  ",
        "https://www.aoe2companion.com/players/1001",
        "https://www.aoe2companion.com/profile/1001/matches",
        "aoe2insights.com/user/1001/",
    ],
)
async def test_find_players_by_id_or_link(adapter: Aoe2Adapter, upstream: FakeUpstream, text: str) -> None:
    upstream.add("/profiles/1001", json=aoe2_data.profile())

    found = await adapter.find_players(text)

    assert [(candidate.account_id, candidate.name) for candidate in found] == [("1001", "[OAK] rookfall")]
    assert upstream.paths == ["/profiles/1001"]


async def test_find_players_by_unknown_id_finds_nobody(adapter: Aoe2Adapter) -> None:
    assert await adapter.find_players("424242") == []


async def test_find_players_by_name_searches(adapter: Aoe2Adapter, upstream: FakeUpstream) -> None:
    entries = [aoe2_data.search_entry(2000 + index, f"rook{index}") for index in range(30)]
    upstream.add("/profiles", json=aoe2_data.search(*entries))

    found = await adapter.find_players("  rook   fall ")

    assert len(found) == 25
    assert found[0].account_id == "2000"
    request = upstream.requests[0]
    assert request.url.params["search"] == "rook fall"
    assert request.url.params["extend"] == "profiles.avatar_medium_url,profiles.avatar_full_url"


async def test_a_long_number_is_treated_as_a_name(adapter: Aoe2Adapter, upstream: FakeUpstream) -> None:
    upstream.add("/profiles", json=aoe2_data.search())
    assert await adapter.find_players("1234567890123") == []
    assert upstream.paths == ["/profiles"]


async def test_search_answer_without_a_profile_list_is_a_schema_error(
    adapter: Aoe2Adapter, upstream: FakeUpstream
) -> None:
    upstream.add("/profiles", json={"page": 1}).add("/profiles", json=["rookfall"])
    with pytest.raises(SchemaError, match="no profile list"):
        await adapter.find_players("rookfall")
    with pytest.raises(SchemaError, match="no profile list"):
        await adapter.find_players("rookfall")


# -- profiles -----------------------------------------------------------------------


async def test_fetch_profile_drops_the_bulky_parts(adapter: Aoe2Adapter, upstream: FakeUpstream) -> None:
    upstream.add("/profiles/1001", json=aoe2_data.profile())

    raw = await adapter.fetch_profile_raw("1001")

    assert set(raw) == {
        "profileId", "name", "clan", "country", "countryIcon", "countryName", "platformName", "steamId",
        "games", "drops", "avatarMediumUrl", "leaderboards",
    }
    assert adapter.parse_profile(raw).name == "rookfall"
    params = upstream.requests[0].url.params
    assert (params["language"], params["extend"]) == ("en", "avatar_medium_url,avatar_full_url")


@pytest.mark.parametrize("status", [404, 400])
async def test_fetch_profile_of_an_unknown_player(adapter: Aoe2Adapter, upstream: FakeUpstream, status: int) -> None:
    upstream.add("/profiles/424242", status=status, json={"success": False})
    with pytest.raises(PlayerNotFound):
        await adapter.fetch_profile_raw("424242")


async def test_fetch_profile_passes_on_other_refusals(adapter: Aoe2Adapter, upstream: FakeUpstream) -> None:
    upstream.add("/profiles/1001", status=403)
    with pytest.raises(UpstreamRejected):
        await adapter.fetch_profile_raw("1001")


async def test_fetch_profile_rejects_an_answer_that_is_not_an_object(
    adapter: Aoe2Adapter, upstream: FakeUpstream
) -> None:
    upstream.add("/profiles/1001", json=[])
    with pytest.raises(SchemaError, match="not an object"):
        await adapter.fetch_profile_raw("1001")


# -- matches ------------------------------------------------------------------------


async def test_match_lookup_parse_and_render(adapter: Aoe2Adapter, upstream: FakeUpstream) -> None:
    upstream.add("/matches/9000001", json=aoe2_data.finished_match())
    matches = adapter.matches

    raw = await matches.fetch_match_raw("9000001")
    assert raw is not None
    match = matches.parse_match(raw)
    assert match.match_id == "9000001"

    message = matches.render_match(match, MatchRenderContext(members={"1001": 500}), final=True)
    assert message.embed.fields[0].name == "🏆 Team 1"


async def test_match_lookup_keeps_only_what_the_cards_use(adapter: Aoe2Adapter, upstream: FakeUpstream) -> None:
    full = aoe2_data.finished_match()
    upstream.add("/matches/9000001", json=full)

    raw = await adapter.matches.fetch_match_raw("9000001")

    assert raw is not None
    assert "name" not in raw
    assert "ratingDiff" not in raw["teams"][0]["players"][0]
    assert adapter.matches.parse_match(raw) == adapter.matches.parse_match(full)


async def test_a_finished_match_is_sent_to_aoe2insights_for_analysis(
    adapter: Aoe2Adapter, insights: FakeUpstream
) -> None:
    insights.add("/match/9000001/analyze/", text="queued")
    match = adapter.matches.parse_match(aoe2_data.finished_match())

    await adapter.matches.finished(match)

    assert insights.paths == ["/match/9000001/analyze/"]


async def test_a_refused_analysis_request_is_not_an_error(adapter: Aoe2Adapter, insights: FakeUpstream) -> None:
    insights.add("/match/9000001/analyze/", status=503, text="busy")
    match = adapter.matches.parse_match(aoe2_data.finished_match())

    await adapter.matches.finished(match)

    assert insights.paths == ["/match/9000001/analyze/"]


async def test_match_lookup_of_an_unknown_or_malformed_id(adapter: Aoe2Adapter, upstream: FakeUpstream) -> None:
    assert await adapter.matches.fetch_match_raw("1") is None
    assert await adapter.matches.fetch_match_raw("not-a-number") is None
    assert upstream.paths == ["/matches/1"]


async def test_match_lookup_rejects_an_answer_that_is_not_an_object(
    adapter: Aoe2Adapter, upstream: FakeUpstream
) -> None:
    upstream.add("/matches/9000001", json="gone")
    with pytest.raises(SchemaError, match="not an object"):
        await adapter.matches.fetch_match_raw("9000001")
