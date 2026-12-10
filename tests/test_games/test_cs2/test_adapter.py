from __future__ import annotations

import pytest

from dm4z_bot.games.base import InvalidPlayerQuery, PlayerNotFound, SchemaError
from dm4z_bot.games.cs2.adapter import Cs2Adapter
from dm4z_bot.games.cs2.client import LEETIFY_KEY_HEADER, LeetifyClient, SteamClient
from dm4z_bot.games.http import UpstreamRejected
from tests.support import cs2_data
from tests.support.http import FakeUpstream

STEAM64_ID = cs2_data.STEAM64_ID


@pytest.fixture
def leetify() -> FakeUpstream:
    return FakeUpstream()


@pytest.fixture
def steam() -> FakeUpstream:
    return FakeUpstream()


@pytest.fixture
async def adapter(leetify: FakeUpstream, steam: FakeUpstream):
    adapter = Cs2Adapter(leetify=LeetifyClient(api=leetify.client()), steam=SteamClient(steam.client()))
    yield adapter
    await adapter.aclose()


def test_cs2_has_no_match_support_yet() -> None:
    adapter = Cs2Adapter()
    assert adapter.matches is None
    assert adapter.capabilities.name_search is False
    assert [mode.key for mode in adapter.modes] == ["premier", "faceit"]


async def test_the_api_key_is_sent_as_a_header() -> None:
    with_key = LeetifyClient("secret-key")
    assert with_key._api._headers[LEETIFY_KEY_HEADER] == "secret-key"
    assert LEETIFY_KEY_HEADER not in LeetifyClient()._api._headers
    await with_key.aclose()


# -- finding players ----------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        STEAM64_ID,
        f"  {STEAM64_ID} ",
        f"https://steamcommunity.com/profiles/{STEAM64_ID}/",
        f"https://leetify.com/app/profile/{STEAM64_ID}",
        f"leetify.com/public/profile/{STEAM64_ID}?tab=matches",
    ],
)
async def test_find_players_by_id_or_link(
    adapter: Cs2Adapter, leetify: FakeUpstream, steam: FakeUpstream, text: str
) -> None:
    leetify.add("/v3/profile", json=cs2_data.profile())

    found = await adapter.find_players(text)

    assert [(candidate.account_id, candidate.name) for candidate in found] == [(STEAM64_ID, "tallpine")]
    assert leetify.requests[0].url.params["steam64_id"] == STEAM64_ID
    assert steam.requests == []


async def test_find_players_by_custom_steam_link(
    adapter: Cs2Adapter, leetify: FakeUpstream, steam: FakeUpstream
) -> None:
    steam.add("/id/tall_pine-99/", text=cs2_data.steam_profile_xml())
    leetify.add("/v3/profile", json=cs2_data.profile())

    found = await adapter.find_players("https://steamcommunity.com/id/tall_pine-99/")

    assert [candidate.account_id for candidate in found] == [STEAM64_ID]
    assert steam.requests[0].url.params["xml"] == "1"


@pytest.mark.parametrize("status", [200, 404])
async def test_a_custom_link_that_leads_nowhere_finds_nobody(
    adapter: Cs2Adapter, leetify: FakeUpstream, steam: FakeUpstream, status: int
) -> None:
    steam.add("/id/nobody/", status=status, text=cs2_data.STEAM_PROFILE_MISSING_XML)

    assert await adapter.find_players("steamcommunity.com/id/nobody") == []
    assert leetify.requests == []


async def test_an_account_leetify_does_not_know_finds_nobody(adapter: Cs2Adapter) -> None:
    assert await adapter.find_players(STEAM64_ID) == []


@pytest.mark.parametrize(
    "text",
    [
        "tallpine",
        "12345678901234567",  # 17 digits, but not a personal Steam64 ID
        f"{STEAM64_ID}9",
        "https://steamcommunity.com/id/x",  # custom names have at least two characters
        "https://example.com/profiles/1",
    ],
)
async def test_names_and_other_text_are_refused_with_guidance(
    adapter: Cs2Adapter, leetify: FakeUpstream, steam: FakeUpstream, text: str
) -> None:
    with pytest.raises(InvalidPlayerQuery, match="Steam64 ID"):
        await adapter.find_players(text)
    assert leetify.requests == [] and steam.requests == []


# -- profiles -----------------------------------------------------------------------


async def test_fetch_profile_keeps_only_the_newest_matches(adapter: Cs2Adapter, leetify: FakeUpstream) -> None:
    recent = [cs2_data.recent_match(map_name=f"de_map{index}") for index in range(40)]
    leetify.add("/v3/profile", json=cs2_data.profile(recent_matches=recent))

    raw = await adapter.fetch_profile_raw(STEAM64_ID)

    assert [entry["map_name"] for entry in raw["recent_matches"]] == [f"de_map{index}" for index in range(10)]
    assert adapter.parse_profile(raw).detail.last_match.map_name == "de_map0"


async def test_fetch_profile_without_recent_matches(adapter: Cs2Adapter, leetify: FakeUpstream) -> None:
    leetify.add("/v3/profile", json={"steam64_id": STEAM64_ID, "name": "tallpine"})
    assert await adapter.fetch_profile_raw(STEAM64_ID) == {"steam64_id": STEAM64_ID, "name": "tallpine"}


async def test_fetch_profile_of_an_unknown_account(adapter: Cs2Adapter) -> None:
    with pytest.raises(PlayerNotFound):
        await adapter.fetch_profile_raw(STEAM64_ID)
    with pytest.raises(PlayerNotFound):
        await adapter.fetch_profile_raw("1001")


async def test_a_missing_api_key_is_reported_as_a_refusal(adapter: Cs2Adapter, leetify: FakeUpstream) -> None:
    leetify.add("/v3/profile", status=401, json={"error": "A valid API key is required"})
    with pytest.raises(UpstreamRejected) as refused:
        await adapter.fetch_profile_raw(STEAM64_ID)
    assert refused.value.status == 401


async def test_fetch_profile_rejects_an_answer_that_is_not_an_object(
    adapter: Cs2Adapter, leetify: FakeUpstream
) -> None:
    leetify.add("/v3/profile", json=[])
    with pytest.raises(SchemaError, match="not an object"):
        await adapter.fetch_profile_raw(STEAM64_ID)
