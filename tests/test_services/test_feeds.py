from __future__ import annotations

import asyncio

import pytest

from dm4z_bot.core.models import LinkStatus, MatchStatus, PostState
from dm4z_bot.db.repos.guilds import GuildRepo
from dm4z_bot.db.repos.links import LinkRepo
from dm4z_bot.db.repos.matches import MatchRepo
from dm4z_bot.db.repos.players import PlayerRepo
from dm4z_bot.games.base import FeedConnected, FeedLost, MatchEnded, MatchStarted
from dm4z_bot.games.registry import GameRegistry
from dm4z_bot.services.feeds import FEED_BACK, FEED_DOWN, LiveFeeds
from dm4z_bot.services.health import FeedState, Health
from dm4z_bot.services.tracker import MatchTracker
from tests.support.clock import FakeClock
from tests.support.fakes import FakeGame, FakeLiveSource, FakeMessenger, match_raw

GUILD, CHANNEL, MOD_CHANNEL = 1, 70, 50
LIVE = match_raw("500", ["1001"], ["3003"])
OVER = match_raw("500", ["1001"], ["3003"], finished="2026-01-01T12:10:00", winner=1)
LOGGER = "dm4z_bot.services.feeds"


@pytest.fixture
async def feeds(
    tracker: MatchTracker, guilds: GuildRepo, registry: GameRegistry, messenger: FakeMessenger, health: Health,
    clock: FakeClock,
):
    running = LiveFeeds(tracker, guilds, registry, messenger, health, clock)
    yield running
    await running.stop()


@pytest.fixture
def source(aoe2: FakeGame) -> FakeLiveSource:
    return aoe2.matches.live


@pytest.fixture
async def watch(guilds: GuildRepo, links: LinkRepo, players: PlayerRepo):
    """Link a member with match posts on, in a server with a mod channel."""

    async def add(account_id: str = "1001", user: int = 100) -> int:
        await guilds.set_mod_channel(GUILD, MOD_CHANNEL)
        await guilds.enable_game(GUILD, "aoe2", CHANNEL)
        player = await players.upsert("aoe2", account_id, f"player {account_id}")
        link = await links.create_link(user, "aoe2", player.id)
        return (await links.request(link.id, GUILD, status=LinkStatus.ACTIVE, match_posts=True)).id

    return add


async def played(source: FakeLiveSource) -> None:
    """Wait until the feed's script has been played and handled."""
    await asyncio.wait_for(source.drained.wait(), timeout=5)


# -- listening ------------------------------------------------------------------------


async def test_nobody_to_watch_means_no_connection(feeds: LiveFeeds, source: FakeLiveSource, health: Health) -> None:
    await feeds.tick()

    assert source.subscriptions == []
    assert health.feed("aoe2").state is FeedState.IDLE
    assert health.feed("cs2") is None  # a game without a match feed


async def test_events_reach_the_tracker(
    feeds: LiveFeeds, source: FakeLiveSource, watch, messenger: FakeMessenger, matches: MatchRepo, aoe2: FakeGame,
    health: Health,
) -> None:
    await watch()
    source.play(FeedConnected(), MatchStarted(LIVE))

    await feeds.tick()
    await played(source)

    assert source.subscriptions == [("1001",)]
    assert health.feed("aoe2").state is FeedState.UP
    assert len(messenger.match_posts) == 1

    aoe2.matches.results["500"] = OVER
    source.play(MatchEnded("500"))
    await played(source)
    assert len(messenger.match_updates) == 1
    assert (await matches.get("aoe2", "500")).status is MatchStatus.FINISHED


async def test_the_listener_restarts_only_when_the_watch_list_changed(
    feeds: LiveFeeds, source: FakeLiveSource, watch
) -> None:
    await watch("1001", user=100)
    await feeds.tick()
    await played(source)
    await feeds.tick()
    assert (source.subscriptions, source.closed) == ([("1001",)], 0)

    await watch("2002", user=200)
    await watch("3003", user=300)  # two changes before the next tick cost one reconnect
    await feeds.tick()
    await played(source)
    assert (source.subscriptions, source.closed) == ([("1001",), ("1001", "2002", "3003")], 1)


async def test_the_listener_stops_when_nobody_is_left_to_watch(
    feeds: LiveFeeds, source: FakeLiveSource, watch, links: LinkRepo, health: Health
) -> None:
    guild_link_id = await watch()
    await feeds.tick()
    await played(source)

    await links.set_match_posts(guild_link_id, False)
    await feeds.tick()

    assert source.closed == 1
    assert health.feed("aoe2").state is FeedState.IDLE


async def test_a_listener_that_died_is_reported_and_started_again(
    feeds: LiveFeeds, source: FakeLiveSource, watch, caplog: pytest.LogCaptureFixture
) -> None:
    await watch()
    source.play(RuntimeError("the feed library gave up"))
    await feeds.tick()
    await asyncio.sleep(0.01)

    await feeds.tick()
    await played(source)

    assert "had stopped: RuntimeError('the feed library gave up')" in caplog.text
    assert source.subscriptions == [("1001",), ("1001",)]


async def test_an_event_that_cannot_be_handled_does_not_stop_the_listener(
    feeds: LiveFeeds, source: FakeLiveSource, watch, tracker: MatchTracker, messenger: FakeMessenger,
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    await watch()
    started = tracker.started

    async def broken_once(game: str, raw: dict) -> None:
        monkeypatch.setattr(tracker, "started", started)
        raise RuntimeError("database is locked")

    monkeypatch.setattr(tracker, "started", broken_once)
    source.play(FeedConnected(), MatchStarted(LIVE), MatchStarted(LIVE))

    await feeds.tick()
    await played(source)

    assert "Could not handle MatchStarted from the aoe2 match feed" in caplog.text
    assert len(messenger.match_posts) == 1


async def test_a_failing_check_is_logged_and_tried_again(
    feeds: LiveFeeds, source: FakeLiveSource, watch, tracker: MatchTracker, monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    await watch()
    watched = tracker.watched

    async def broken_once(game: str) -> tuple[str, ...]:
        monkeypatch.setattr(tracker, "watched", watched)
        raise RuntimeError("database is locked")

    monkeypatch.setattr(tracker, "watched", broken_once)

    await feeds.tick()
    assert "The check of the aoe2 match feed failed" in caplog.text
    assert source.subscriptions == []

    await feeds.tick()
    await played(source)
    assert source.subscriptions == [("1001",)]


async def test_a_game_whose_matches_cannot_be_followed_is_skipped(
    feeds: LiveFeeds, source: FakeLiveSource, watch, aoe2: FakeGame
) -> None:
    await watch()
    aoe2.matches.live = None

    await feeds.tick()

    assert source.subscriptions == []


async def test_a_post_is_finished_even_when_the_listener_is_stopped_meanwhile(
    feeds: LiveFeeds, source: FakeLiveSource, watch, messenger: FakeMessenger, matches: MatchRepo,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await watch()
    sending, release = asyncio.Event(), asyncio.Event()
    post = messenger.post_match

    async def slow_post(channel_id: int, message: object) -> int | None:
        sending.set()
        await release.wait()
        return await post(channel_id, message)

    monkeypatch.setattr(messenger, "post_match", slow_post)
    source.play(MatchStarted(LIVE))
    await feeds.tick()
    await asyncio.wait_for(sending.wait(), timeout=5)

    await watch("2002", user=200)  # the watch list changes while the post is on its way
    await feeds.tick()
    release.set()
    await feeds.stop()

    record = await matches.get("aoe2", "500")
    assert [post.state for post in await matches.posts(record.id)] == [PostState.LIVE]
    assert len(messenger.match_posts) == 1


# -- closing matches --------------------------------------------------------------------


async def test_a_tick_settles_ended_matches_and_sweeps_after_each_connect(
    feeds: LiveFeeds, source: FakeLiveSource, watch, matches: MatchRepo, aoe2: FakeGame, clock: FakeClock
) -> None:
    await watch()
    await feeds.tick()  # the first tick sweeps: nothing is live yet
    source.play(FeedConnected(), MatchStarted(LIVE), MatchEnded("500"))
    await played(source)
    assert aoe2.matches.lookups == ["500"]  # looked up when it ended: no result yet

    await feeds.tick()  # settles the ended match, then sweeps because the feed connected
    assert aoe2.matches.lookups == ["500", "500", "500"]

    await feeds.tick()  # only settles
    assert aoe2.matches.lookups == ["500"] * 4

    aoe2.matches.results["500"] = OVER
    await feeds.tick()
    assert (await matches.get("aoe2", "500")).status is MatchStatus.FINISHED


async def test_live_matches_are_swept_every_ten_minutes(
    feeds: LiveFeeds, source: FakeLiveSource, watch, aoe2: FakeGame, clock: FakeClock
) -> None:
    await watch()
    await feeds.tick()
    source.play(MatchStarted(LIVE))
    await played(source)

    clock.advance(minutes=9)
    await feeds.tick()
    assert aoe2.matches.lookups == []

    clock.advance(minutes=1)
    await feeds.tick()
    await feeds.tick()
    assert aoe2.matches.lookups == ["500"]


# -- alerts -----------------------------------------------------------------------------


async def test_moderators_hear_about_a_feed_that_stays_down_and_once_when_it_is_back(
    feeds: LiveFeeds, source: FakeLiveSource, watch, messenger: FakeMessenger, health: Health, clock: FakeClock
) -> None:
    await watch()
    source.play(FeedConnected(), FeedLost())
    await feeds.tick()
    await played(source)
    assert health.feed("aoe2").state is FeedState.DOWN

    clock.advance(minutes=4)
    await feeds.tick()
    assert messenger.notices == []

    clock.advance(minutes=1)
    await feeds.tick()
    await feeds.tick()
    down = FEED_DOWN.format(game="Age of Empires II")
    assert messenger.notices == [(MOD_CHANNEL, down)]

    source.play(FeedLost(), FeedConnected(), FeedLost(), FeedConnected())
    await played(source)
    await feeds.tick()
    assert messenger.notices == [(MOD_CHANNEL, down), (MOD_CHANNEL, FEED_BACK.format(game="Age of Empires II"))]
    assert health.feed("aoe2").state is FeedState.UP


async def test_a_feed_that_never_connects_is_reported_too(
    feeds: LiveFeeds, source: FakeLiveSource, watch, messenger: FakeMessenger, health: Health, clock: FakeClock
) -> None:
    await watch()
    await feeds.tick()
    await played(source)
    assert health.feed("aoe2").state is FeedState.CONNECTING

    clock.advance(minutes=5)
    await feeds.tick()

    assert len(messenger.notices) == 1


async def test_short_drops_are_not_reported(
    feeds: LiveFeeds, source: FakeLiveSource, watch, messenger: FakeMessenger, clock: FakeClock
) -> None:
    await watch()
    source.play(FeedConnected(), FeedLost())
    await feeds.tick()
    await played(source)

    clock.advance(minutes=4)
    source.play(FeedConnected())
    await played(source)
    clock.advance(minutes=10)
    await feeds.tick()

    assert messenger.notices == []
