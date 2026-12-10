from __future__ import annotations

import pytest

from dm4z_bot.core.models import LinkStatus, Player
from dm4z_bot.db.repos.guilds import GuildRepo
from dm4z_bot.db.repos.history import RatingHistoryRepo
from dm4z_bot.db.repos.links import LinkRepo
from dm4z_bot.db.repos.players import PlayerRepo
from dm4z_bot.games.base import PlayerNotFound
from dm4z_bot.games.http import UpstreamUnavailable
from dm4z_bot.services.health import Health
from dm4z_bot.services.profiles import ProfileService, RefreshReport
from tests.support.clock import FakeClock
from tests.support.fakes import FakeGame


@pytest.fixture
async def rookfall(players: PlayerRepo) -> Player:
    return await players.upsert("aoe2", "1001", "rookfall")


# -- health -------------------------------------------------------------------------


def test_health_counts_failures_of_the_last_hour(health: Health, clock: FakeClock) -> None:
    assert health.failures_last_hour("aoe2") == 0
    assert health.last_refresh("aoe2") is None

    health.record_failure("aoe2")
    clock.advance(minutes=50)
    health.record_failure("aoe2")
    health.record_failure("cs2")
    health.record_refresh("aoe2")
    assert (health.failures_last_hour("aoe2"), health.failures_last_hour("cs2")) == (2, 1)
    assert health.last_refresh("aoe2") == clock.now()

    clock.advance(minutes=20)
    assert health.failures_last_hour("aoe2") == 1
    clock.advance(hours=2)
    assert health.failures_last_hour("aoe2") == 0


# -- fetching and storing -----------------------------------------------------------


async def test_fetch_returns_raw_and_parsed_without_storing(
    profiles: ProfileService, players: PlayerRepo, aoe2: FakeGame, rookfall: Player
) -> None:
    fetched = await profiles.fetch(aoe2, "1001")

    assert fetched.raw["name"] == "rookfall"
    assert fetched.snapshot.rating_for("solo").rating == 1432
    assert await players.get_profile(rookfall.id) is None


async def test_fetch_failures_are_counted(profiles: ProfileService, health: Health, aoe2: FakeGame) -> None:
    aoe2.error = UpstreamUnavailable("down")
    with pytest.raises(UpstreamUnavailable):
        await profiles.fetch(aoe2, "1001")
    assert health.failures_last_hour("aoe2") == 1

    # An unknown player is an answer, not a failure of the data source.
    aoe2.error = None
    with pytest.raises(PlayerNotFound):
        await profiles.fetch(aoe2, "nobody")
    assert health.failures_last_hour("aoe2") == 1


async def test_history_gets_a_point_only_when_something_changed(
    profiles: ProfileService, history: RatingHistoryRepo, aoe2: FakeGame, rookfall: Player, clock: FakeClock
) -> None:
    await profiles.refresh(rookfall)
    clock.advance(hours=1)
    await profiles.refresh(rookfall)  # same numbers: no new point
    assert (await history.latest(rookfall.id))["solo"].recorded_at == clock.now().replace(hour=12)

    aoe2.profiles["1001"].update(rating=1450, wins=311)
    clock.advance(hours=1)
    await profiles.refresh(rookfall)

    latest = (await history.latest(rookfall.id))["solo"]
    assert (latest.rating, latest.wins, latest.losses, latest.recorded_at) == (1450, 311, 290, clock.now())


# -- showing a profile --------------------------------------------------------------


async def test_view_fetches_once_then_serves_the_stored_copy(
    profiles: ProfileService, aoe2: FakeGame, rookfall: Player, clock: FakeClock
) -> None:
    assert await profiles.stored(rookfall) is None

    first = await profiles.view(rookfall)
    assert (first.snapshot.name, first.fetched_at, first.outdated) == ("rookfall", clock.now(), False)

    clock.advance(minutes=29)
    again = await profiles.view(rookfall)
    assert again.fetched_at == first.fetched_at
    assert aoe2.fetches == ["1001"]

    clock.advance(minutes=2)
    refreshed = await profiles.view(rookfall)
    assert refreshed.fetched_at == clock.now()
    assert aoe2.fetches == ["1001", "1001"]


@pytest.mark.parametrize("error", [UpstreamUnavailable("down"), PlayerNotFound("1001")])
async def test_view_falls_back_to_the_stored_copy(
    profiles: ProfileService, aoe2: FakeGame, rookfall: Player, clock: FakeClock, error: Exception
) -> None:
    stored_at = clock.now()
    await profiles.refresh(rookfall)
    clock.advance(hours=3)
    aoe2.error = error

    view = await profiles.view(rookfall)

    assert (view.snapshot.name, view.fetched_at, view.outdated) == ("rookfall", stored_at, True)


async def test_view_without_a_stored_copy_passes_the_failure_on(
    profiles: ProfileService, aoe2: FakeGame, rookfall: Player
) -> None:
    aoe2.error = UpstreamUnavailable("down")
    with pytest.raises(UpstreamUnavailable):
        await profiles.view(rookfall)


async def test_an_unreadable_stored_copy_is_fetched_again(
    profiles: ProfileService, players: PlayerRepo, aoe2: FakeGame, rookfall: Player
) -> None:
    await players.save_profile(rookfall.id, {"shape": "from an older version"}, "rookfall")
    assert await profiles.stored(rookfall) is None

    view = await profiles.view(rookfall)
    assert (view.snapshot.name, view.outdated) == ("rookfall", False)


# -- the refresh queue --------------------------------------------------------------


async def _watch(links: LinkRepo, guilds: GuildRepo, player: Player, user_id: int) -> None:
    await guilds.ensure(1)
    link = await links.create_link(user_id, player.game, player.id)
    await links.request(link.id, 1, status=LinkStatus.ACTIVE, match_posts=False)


async def test_refresh_due_updates_watched_players_and_survives_failures(
    profiles: ProfileService,
    players: PlayerRepo,
    links: LinkRepo,
    guilds: GuildRepo,
    health: Health,
    aoe2: FakeGame,
    rookfall: Player,
    clock: FakeClock,
) -> None:
    gone = await players.upsert("aoe2", "4004", "deleted account")
    await players.upsert("aoe2", "2002", "tallpine")  # nobody links it, so it is not refreshed
    await _watch(links, guilds, rookfall, 100)
    await _watch(links, guilds, gone, 200)

    assert await profiles.refresh_due(limit=10) == RefreshReport(refreshed=1, failed=1)
    assert sorted(aoe2.fetches) == ["1001", "4004"]
    assert (await players.get(gone.id)).fetch_failures == 1
    assert (await profiles.stored(rookfall)).snapshot.name == "rookfall"
    assert health.last_refresh("aoe2") == clock.now()

    # Both were just checked, so nothing is due until the snapshot age has passed.
    assert await profiles.refresh_due(limit=10) == RefreshReport(0, 0)
    clock.advance(minutes=31)
    aoe2.error = UpstreamUnavailable("down")
    assert await profiles.refresh_due(limit=1) == RefreshReport(refreshed=0, failed=1)
