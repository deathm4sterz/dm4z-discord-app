from __future__ import annotations

from datetime import UTC, datetime

import discord
import pytest

from dm4z_bot.games.aoe2.adapter import Aoe2Adapter
from dm4z_bot.games.aoe2.client import Aoe2Client
from dm4z_bot.games.base import (
    MAX_CANDIDATES,
    GameAdapter,
    InvalidPlayerQuery,
    PlayerNotFound,
)
from dm4z_bot.games.cs2.adapter import Cs2Adapter
from dm4z_bot.games.cs2.client import LeetifyClient, SteamClient
from dm4z_bot.games.registry import GameRegistry, UnknownGame
from tests.support import aoe2_data, cs2_data
from tests.support.http import FakeUpstream

FETCHED_AT = datetime(2026, 12, 1, 8, 30, tzinfo=UTC)


def make_aoe2(upstream: FakeUpstream | None = None) -> Aoe2Adapter:
    return Aoe2Adapter(Aoe2Client((upstream or FakeUpstream()).client()))


def make_cs2(upstream: FakeUpstream | None = None) -> Cs2Adapter:
    upstream = upstream or FakeUpstream()
    return Cs2Adapter(leetify=LeetifyClient(api=upstream.client()), steam=SteamClient(upstream.client()))


def test_registry_keeps_registration_order() -> None:
    aoe2, cs2 = make_aoe2(), make_cs2()
    registry = GameRegistry([aoe2, cs2])

    assert registry.keys() == ("aoe2", "cs2")
    assert registry.all() == (aoe2, cs2)
    assert registry.get("cs2") is cs2
    assert registry.require("aoe2") is aoe2
    assert "aoe2" in registry
    assert "dota2" not in registry
    assert registry.get("dota2") is None


def test_registry_rejects_unknown_and_duplicate_games() -> None:
    registry = GameRegistry()
    registry.register(make_aoe2())

    with pytest.raises(UnknownGame):
        registry.require("dota2")
    with pytest.raises(ValueError, match="already registered"):
        registry.register(make_aoe2())


async def test_registry_closes_every_adapter() -> None:
    closed: list[str] = []

    class Closing(Aoe2Adapter):
        async def aclose(self) -> None:
            closed.append(self.key)

    class ClosingCs2(Cs2Adapter):
        async def aclose(self) -> None:
            closed.append(self.key)

    registry = GameRegistry([Closing(Aoe2Client(FakeUpstream().client())), ClosingCs2()])
    await registry.aclose()
    assert closed == ["aoe2", "cs2"]


# -- what every adapter must do -----------------------------------------------------


def _adapter_with_profile(key: str) -> tuple[GameAdapter, str, FakeUpstream]:
    upstream = FakeUpstream()
    if key == "aoe2":
        upstream.add("/profiles/1001", json=aoe2_data.profile())
        return make_aoe2(upstream), "1001", upstream
    upstream.add("/v3/profile", json=cs2_data.profile())
    return make_cs2(upstream), cs2_data.STEAM64_ID, upstream


@pytest.mark.parametrize("key", ["aoe2", "cs2"])
def test_adapter_describes_itself(key: str) -> None:
    adapter, _, _ = _adapter_with_profile(key)

    assert adapter.key == key
    assert adapter.name and adapter.id_label
    mode_keys = [mode.key for mode in adapter.modes]
    assert len(set(mode_keys)) == len(mode_keys)
    assert adapter.default_mode in mode_keys
    assert (adapter.matches is not None) == adapter.capabilities.live_matches


@pytest.mark.parametrize("key", ["aoe2", "cs2"])
async def test_adapter_profile_round_trip(key: str) -> None:
    adapter, account_id, _ = _adapter_with_profile(key)

    found = await adapter.find_players(account_id)
    assert [candidate.account_id for candidate in found] == [account_id]
    assert len(found) <= MAX_CANDIDATES

    raw = await adapter.fetch_profile_raw(account_id)
    snapshot = adapter.parse_profile(raw)
    assert (snapshot.game, snapshot.account_id) == (key, account_id)
    assert snapshot.name == found[0].name.split("] ")[-1]
    known_modes = {mode.key for mode in adapter.modes}
    assert known_modes & {rating.mode for rating in snapshot.ratings}

    embeds = adapter.render_profile(snapshot, FETCHED_AT)
    assert embeds and all(isinstance(embed, discord.Embed) for embed in embeds)
    assert embeds[0].timestamp == FETCHED_AT
    assert adapter.profile_url(account_id) == found[0].profile_url
    assert adapter.profile_url(account_id).startswith("https://")
    await adapter.aclose()


@pytest.mark.parametrize("key", ["aoe2", "cs2"])
async def test_adapter_rejects_unusable_input_without_calling_out(key: str) -> None:
    adapter, _, upstream = _adapter_with_profile(key)

    with pytest.raises(InvalidPlayerQuery):
        await adapter.find_players("   ")
    with pytest.raises(InvalidPlayerQuery):
        await adapter.find_players("x" * 500)
    with pytest.raises(PlayerNotFound):
        await adapter.fetch_profile_raw("../../etc/passwd")

    assert upstream.requests == []
    await adapter.aclose()
