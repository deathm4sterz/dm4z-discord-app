from __future__ import annotations

import asyncio

import httpx
import pytest

from dm4z_bot.games.http import (
    DEFAULT_USER_AGENT,
    ApiClient,
    UpstreamNotFound,
    UpstreamRejected,
    UpstreamUnavailable,
)
from tests.support.http import BASE_URL, FakeTime, FakeUpstream


async def test_get_json_sends_headers_and_query() -> None:
    upstream = FakeUpstream().add("/v1/players/7", json={"name": "rookfall"})
    client = upstream.client(BASE_URL + "/v1/", headers={"X-Key": "secret"})

    assert await client.get_json("/players/7", {"page": 1}) == {"name": "rookfall"}

    request = upstream.requests[0]
    assert str(request.url) == f"{BASE_URL}/v1/players/7?page=1"
    assert request.headers["User-Agent"] == DEFAULT_USER_AGENT
    assert request.headers["X-Key"] == "secret"
    await client.aclose()


async def test_get_text() -> None:
    upstream = FakeUpstream().add("/page", text="<ok/>")
    client = upstream.client()
    assert await client.get_text("/page") == "<ok/>"
    await client.aclose()


async def test_the_connection_pool_is_reused_and_closed() -> None:
    upstream = FakeUpstream().add("/a", json=1)
    client = upstream.client()
    await client.aclose()  # closing before any request does nothing

    await client.get_json("/a")
    pool = client._client
    await client.get_json("/a")
    assert client._client is pool

    await client.aclose()
    assert client._client is None
    assert pool is not None and pool.is_closed


async def test_missing_and_refused_requests_are_not_retried() -> None:
    upstream = FakeUpstream().add("/secret", status=401, json={"error": "key required"})
    client = upstream.client()

    with pytest.raises(UpstreamNotFound):
        await client.get_json("/nothing")
    with pytest.raises(UpstreamRejected) as refused:
        await client.get_json("/secret")

    assert refused.value.status == 401
    assert upstream.paths == ["/nothing", "/secret"]
    await client.aclose()


async def test_server_errors_are_retried_with_growing_delays() -> None:
    upstream = FakeUpstream().add("/flaky", status=503).add("/flaky", status=500).add("/flaky", json={"ok": True})
    time = FakeTime()
    client = upstream.client(sleep=time.sleep, monotonic=time.monotonic)

    assert await client.get_json("/flaky") == {"ok": True}
    assert time.sleeps == [0.5, 1.0]
    assert len(upstream.requests) == 3
    await client.aclose()


async def test_gives_up_after_the_last_retry() -> None:
    upstream = FakeUpstream().add("/down", status=502)
    time = FakeTime()
    client = upstream.client(sleep=time.sleep, monotonic=time.monotonic, retries=1)

    with pytest.raises(UpstreamUnavailable, match="HTTP 502"):
        await client.get("/down")
    assert time.sleeps == [0.5]
    assert len(upstream.requests) == 2
    await client.aclose()


@pytest.mark.parametrize(
    ("retry_after", "expected_wait"),
    [("7", 7.0), ("3600", 30.0), ("soon", 0.5)],
    ids=["as asked", "capped", "unreadable"],
)
async def test_rate_limit_waits_as_long_as_asked(retry_after: str, expected_wait: float) -> None:
    upstream = FakeUpstream()
    upstream.add("/busy", status=429, headers={"Retry-After": retry_after}).add("/busy", json=[])
    time = FakeTime()
    client = upstream.client(sleep=time.sleep, monotonic=time.monotonic)

    assert await client.get_json("/busy") == []
    assert time.sleeps == [expected_wait]
    await client.aclose()


@pytest.mark.parametrize(
    ("error", "message"),
    [
        (httpx.ReadTimeout("slow"), "no answer within 10s"),
        (httpx.ConnectError("refused"), "request failed \\(ConnectError\\)"),
    ],
    ids=["timeout", "network error"],
)
async def test_timeouts_and_network_errors_are_retried(error: Exception, message: str) -> None:
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        raise error

    time = FakeTime()
    client = ApiClient(BASE_URL, transport=httpx.MockTransport(handler), sleep=time.sleep)

    with pytest.raises(UpstreamUnavailable, match=message):
        await client.get("/x")
    assert attempts == 3
    assert time.sleeps == [0.5, 1.0]
    await client.aclose()


async def test_an_answer_that_is_not_json_is_an_upstream_failure() -> None:
    upstream = FakeUpstream().add("/html", text="<html>maintenance</html>")
    client = upstream.client()
    with pytest.raises(UpstreamUnavailable, match="not valid JSON"):
        await client.get_json("/html")
    await client.aclose()


async def test_requests_are_spaced_by_the_minimum_interval() -> None:
    upstream = FakeUpstream().add("/a", json=1)
    time = FakeTime()
    client = upstream.client(sleep=time.sleep, monotonic=time.monotonic, min_interval=2.0)

    await client.get_json("/a")  # the first request starts at once
    await client.get_json("/a")  # the second waits for the interval
    time.now += 10
    await client.get_json("/a")  # after a quiet spell there is no wait

    assert time.sleeps == [2.0]
    await client.aclose()


async def test_concurrent_requests_are_limited() -> None:
    running = 0
    most = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal running, most
        running += 1
        most = max(most, running)
        await asyncio.sleep(0.01)
        running -= 1
        return httpx.Response(200, json=1)

    client = ApiClient(BASE_URL, transport=httpx.MockTransport(handler), max_concurrency=2)
    await asyncio.gather(*(client.get_json(f"/{index}") for index in range(6)))

    assert most == 2
    await client.aclose()
