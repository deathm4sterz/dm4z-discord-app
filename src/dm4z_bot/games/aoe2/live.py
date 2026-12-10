from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from typing import Any
from urllib.parse import urlencode

import websockets

from dm4z_bot.games.aoe2.parse import trim_match
from dm4z_bot.games.base import FeedConnected, FeedLost, LiveEvent, MatchEnded, MatchStarted
from dm4z_bot.games.http import DEFAULT_USER_AGENT

logger = logging.getLogger(__name__)

FEED_URL = "wss://socket.aoe2companion.com/listen"

MIN_BACKOFF = 1.0
MAX_BACKOFF = 60.0
STABLE_AFTER = 30.0  # a connection that lasted this long resets the reconnect delay


def feed_url(account_ids: Sequence[str]) -> str:
    query = urlencode({"handler": "ongoing-matches", "profile_ids": ",".join(account_ids)})
    return f"{FEED_URL}?{query}"


def read_message(message: str | bytes) -> list[LiveEvent]:
    """Turn one feed message into events. Entries the bot does not understand are skipped."""
    try:
        payload = json.loads(message)
    except ValueError:
        logger.warning("Unreadable message from the AoE2 match feed: %.100r", message)
        return []

    events: list[LiveEvent] = []
    for entry in payload if isinstance(payload, list) else [payload]:
        data = entry.get("data") if isinstance(entry, dict) else None
        if not isinstance(data, dict):
            continue
        kind = entry.get("type")
        if kind == "matchAdded":
            events.append(MatchStarted(trim_match(data)))
        elif kind == "matchRemoved" and isinstance(data.get("matchId"), int | str):
            events.append(MatchEnded(str(data["matchId"])))
    return events


def open_feed(url: str) -> Any:
    return websockets.connect(url, user_agent_header=DEFAULT_USER_AGENT)


class Aoe2LiveSource:
    """Matches in progress, from aoe2companion's WebSocket.

    The feed sends every running match of the watched profiles when a connection
    opens, then one entry when a match starts and one when it ends.
    """

    def __init__(
        self,
        *,
        connect: Callable[[str], Any] = open_feed,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._connect = connect
        self._sleep = sleep
        self._monotonic = monotonic

    async def listen(self, account_ids: Sequence[str]) -> AsyncIterator[LiveEvent]:
        url = feed_url(account_ids)
        backoff = MIN_BACKOFF
        while True:
            opened_at = self._monotonic()
            try:
                async with self._connect(url) as socket:
                    opened_at = self._monotonic()
                    yield FeedConnected()
                    async for message in socket:
                        for event in read_message(message):
                            yield event
                logger.info("The AoE2 match feed closed the connection")
            except Exception as error:
                logger.warning("The AoE2 match feed failed: %s", error)

            yield FeedLost()
            if self._monotonic() - opened_at >= STABLE_AFTER:
                backoff = MIN_BACKOFF
            await self._sleep(backoff)
            backoff = min(backoff * 2, MAX_BACKOFF)
