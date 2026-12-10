from __future__ import annotations

import asyncio
import logging

import pytest

from dm4z_bot.cogs import jobs
from dm4z_bot.cogs.jobs import REFRESH_BATCH, Jobs
from dm4z_bot.core.models import LinkStatus
from dm4z_bot.db.database import Database
from dm4z_bot.services.container import Services
from tests.support.clock import FakeClock
from tests.support.discord_fakes import FakeBot
from tests.support.fakes import FakeGame, FakeMessenger

GUILD, MOD_CHANNEL, USER = 1, 50, 100
LOGGER = "dm4z_bot.cogs.jobs"


@pytest.fixture
def cog(services: Services) -> Jobs:
    return Jobs(FakeBot(), services)


async def _watched_player(services: Services, status: LinkStatus = LinkStatus.ACTIVE) -> None:
    await services.guilds.set_mod_channel(GUILD, MOD_CHANNEL)
    player = await services.players.upsert("aoe2", "1001", "rookfall")
    link = await services.links.create_link(USER, "aoe2", player.id)
    await services.links.request(link.id, GUILD, status=status, match_posts=False)


# -- stats refresh -------------------------------------------------------------------


async def test_refresh_fetches_watched_players(
    services: Services, aoe2: FakeGame, cog: Jobs, caplog: pytest.LogCaptureFixture,
) -> None:
    await _watched_player(services)

    with caplog.at_level(logging.INFO, logger=LOGGER):
        await cog.refresh_stats()
        await cog.refresh_stats()  # nothing is due the second time, so nothing is logged

    assert aoe2.fetches == ["1001"]
    assert [record.getMessage() for record in caplog.records] == ["Stats refresh: 1 updated, 0 failed"]


async def test_refresh_survives_a_failure(
    services: Services, cog: Jobs, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    async def broken(limit: int) -> None:
        assert limit == REFRESH_BATCH
        raise RuntimeError("database is locked")

    monkeypatch.setattr(services.profiles, "refresh_due", broken)
    with caplog.at_level(logging.ERROR, logger=LOGGER):
        await cog.refresh_stats()

    assert caplog.records[0].getMessage() == "The stats refresh failed"


# -- the daily job -------------------------------------------------------------------


async def test_daily_reminds_and_prunes(
    services: Services, db: Database, messenger: FakeMessenger, clock: FakeClock, cog: Jobs,
    caplog: pytest.LogCaptureFixture,
) -> None:
    await services.audit.record(GUILD, "settings.mod_channel", actor_id=7)
    await services.usage.record(GUILD, USER, "link")
    clock.advance(days=181)
    await _watched_player(services, LinkStatus.PENDING)
    await services.usage.record(GUILD, USER, "profile")
    clock.advance(hours=25)

    with caplog.at_level(logging.INFO, logger=LOGGER):
        await cog.daily()

    assert [(channel, card.user_id) for channel, card in messenger.cards] == [(MOD_CHANNEL, USER)]
    assert [channel for channel, _ in messenger.notices] == [MOD_CHANNEL, MOD_CHANNEL]
    assert messenger.notices[0][1] == (
        "1 link request has been waiting for more than a day. Use `/requests` to review."
    )
    assert "No game is switched on." in messenger.notices[1][1]  # the daily look at the setup
    assert await services.audit.recent(GUILD) == []
    assert await db.fetch_all("SELECT command FROM command_usage") == [{"command": "profile"}]
    assert caplog.records[-1].getMessage() == (
        "Daily job: 1 server(s) reminded, 1 told about setup problems, 2 old record(s) removed"
    )


async def test_daily_survives_a_failure(
    services: Services, cog: Jobs, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    async def broken() -> int:
        raise RuntimeError("database is locked")

    monkeypatch.setattr(services.approvals, "remind", broken)
    with caplog.at_level(logging.ERROR, logger=LOGGER):
        await cog.daily()

    assert caplog.records[0].getMessage() == "The daily job failed"


# -- match feeds ---------------------------------------------------------------------


async def test_watch_feeds_starts_listening_for_members_with_match_posts(
    services: Services, aoe2: FakeGame, cog: Jobs,
) -> None:
    await services.guilds.enable_game(GUILD, "aoe2", 70)
    player = await services.players.upsert("aoe2", "1001", "rookfall")
    link = await services.links.create_link(USER, "aoe2", player.id)
    await services.links.request(link.id, GUILD, status=LinkStatus.ACTIVE, match_posts=True)

    await cog.watch_feeds()
    await asyncio.wait_for(aoe2.matches.live.drained.wait(), timeout=5)
    await services.feeds.stop()

    assert aoe2.matches.live.subscriptions == [("1001",)]


async def test_watch_feeds_survives_a_failure(
    services: Services, cog: Jobs, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    async def broken() -> None:
        raise RuntimeError("no event loop left")

    monkeypatch.setattr(services.feeds, "tick", broken)
    with caplog.at_level(logging.ERROR, logger=LOGGER):
        await cog.watch_feeds()

    assert caplog.records[0].getMessage() == "The match feed check failed"


# -- scheduling ----------------------------------------------------------------------


async def test_setup_starts_the_schedules_and_unloading_stops_them(services: Services) -> None:
    bot = FakeBot()
    bot.services = services

    jobs.setup(bot)
    cog = bot.cogs["Jobs"]
    await asyncio.sleep(0)

    assert all(loop.is_running() for loop in cog._loops)
    refresh, daily, feeds = cog._loops
    assert (refresh.minutes, daily.time[0].hour, daily.time[0].utcoffset().total_seconds()) == (5, 12, 0)
    assert feeds.seconds == 10

    cog.cog_unload()
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    assert not any(loop.is_running() for loop in cog._loops)
