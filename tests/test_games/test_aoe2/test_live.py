from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any

import websockets

from dm4z_bot.games.aoe2.live import (
    MAX_BACKOFF,
    STABLE_AFTER,
    Aoe2LiveSource,
    feed_url,
    open_feed,
    read_message,
)
from dm4z_bot.games.aoe2.parse import parse_match
from dm4z_bot.games.base import FeedConnected, FeedLost, LiveEvent, MatchEnded, MatchStarted
from tests.support import aoe2_data
from tests.support.http import FakeTime


def message(*entries: tuple[str, Any]) -> str:
    return json.dumps([{"type": kind, "data": data} for kind, data in entries])


class FakeSocket:
    """One connection: hands out its messages, then closes cleanly or breaks."""

    def __init__(self, messages: Sequence[str | bytes] = (), *, breaks: bool = False, lasts: float = 0.0) -> None:
        self.messages = list(messages)
        self.breaks = breaks
        self.lasts = lasts
        self.closed = False

    async def __aiter__(self):
        for item in self.messages:
            yield item
        if self.breaks:
            raise ConnectionError("connection reset")


class FakeFeed:
    """Stands in for `websockets.connect`: each call opens the next scripted connection."""

    def __init__(self, time: FakeTime, *connections: FakeSocket | Exception) -> None:
        self.time = time
        self.connections = list(connections)
        self.urls: list[str] = []

    def __call__(self, url: str) -> FakeFeed:
        self.urls.append(url)
        return self

    async def __aenter__(self) -> FakeSocket:
        connection = self.connections.pop(0)
        if isinstance(connection, Exception):
            raise connection
        self.current = connection
        return connection

    async def __aexit__(self, *exc_info: object) -> None:
        self.time.now += self.current.lasts
        self.current.closed = True


async def collect(feed: FakeFeed, count: int, accounts: Sequence[str] = ("1001",)) -> list[LiveEvent]:
    source = Aoe2LiveSource(connect=feed, sleep=feed.time.sleep, monotonic=feed.time.monotonic)
    events: list[LiveEvent] = []
    stream = source.listen(accounts)
    async for event in stream:
        events.append(event)
        if len(events) == count:
            break
    await stream.aclose()
    return events


def test_feed_url_lists_the_watched_profiles() -> None:
    assert feed_url(["1001", "2002"]) == (
        "wss://socket.aoe2companion.com/listen?handler=ongoing-matches&profile_ids=1001%2C2002"
    )


def test_open_feed_prepares_a_connection_without_opening_it() -> None:
    assert isinstance(open_feed("wss://feed.test/listen"), websockets.connect)


def test_read_message_turns_entries_into_events() -> None:
    events = read_message(
        message(("matchAdded", aoe2_data.live_match(77)), ("matchRemoved", {"matchId": 76}), ("other", {"x": 1}))
    )

    assert events[1:] == [MatchEnded("76")]
    assert isinstance(events[0], MatchStarted)
    assert "name" not in events[0].raw  # trimmed to what the cards use
    assert parse_match(events[0].raw) == parse_match(aoe2_data.live_match(77))


def test_read_message_accepts_a_single_entry_and_bytes() -> None:
    assert read_message(json.dumps({"type": "matchRemoved", "data": {"matchId": "80"}}).encode()) == [
        MatchEnded("80")
    ]


def test_read_message_skips_what_it_cannot_read() -> None:
    assert read_message("not json") == []
    assert read_message(json.dumps(["text", {"type": "matchAdded"}, {"type": "matchAdded", "data": []}])) == []
    assert read_message(message(("matchRemoved", {}), ("matchRemoved", {"matchId": None}))) == []
    assert read_message(json.dumps({"data": {"matchId": 5}})) == []


async def test_listen_reports_the_connection_and_its_matches() -> None:
    time = FakeTime()
    first = FakeSocket([message(("matchAdded", aoe2_data.live_match(77))), message(("matchRemoved", {"matchId": 77}))])
    feed = FakeFeed(time, first, FakeSocket())

    events = await collect(feed, 5, accounts=["1001", "2002"])

    assert [type(event) for event in events] == [FeedConnected, MatchStarted, MatchEnded, FeedLost, FeedConnected]
    assert feed.urls == [feed_url(["1001", "2002"])] * 2
    assert first.closed is True
    assert time.sleeps == [1.0]


async def test_listen_waits_longer_after_each_failed_attempt() -> None:
    time = FakeTime()
    failures = [OSError("refused")] * 8
    feed = FakeFeed(time, *failures, FakeSocket())

    events = await collect(feed, 9)

    assert [type(event) for event in events] == [FeedLost] * 8 + [FeedConnected]
    assert time.sleeps == [1.0, 2.0, 4.0, 8.0, 16.0, 32.0, MAX_BACKOFF, MAX_BACKOFF]


async def test_listen_starts_over_quickly_after_a_connection_that_held() -> None:
    time = FakeTime()
    feed = FakeFeed(
        time,
        OSError("refused"),
        FakeSocket(breaks=True),  # opened and dropped at once: the delay keeps growing
        FakeSocket(breaks=True, lasts=STABLE_AFTER),  # held long enough: back to the shortest delay
        FakeSocket(),
    )

    events = await collect(feed, 6)

    assert [type(event) for event in events] == [
        FeedLost, FeedConnected, FeedLost, FeedConnected, FeedLost, FeedConnected,
    ]  # fmt: skip
    assert time.sleeps == [1.0, 2.0, 1.0]
