from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

import httpx

logger = logging.getLogger(__name__)

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/91.0.4472.124 Safari/537.36"
)
MAX_RETRY_AFTER = 30.0


class UpstreamError(Exception):
    """A game data source failed, refused a request or answered unexpectedly."""


class UpstreamNotFound(UpstreamError):
    """The data source has nothing at this address."""


class UpstreamRejected(UpstreamError):
    """The data source refused the request, for example for a missing API key."""

    def __init__(self, status: int, target: str) -> None:
        super().__init__(f"HTTP {status} from {target}")
        self.status = status


class UpstreamUnavailable(UpstreamError):
    """The data source could not be reached or kept failing after retries."""


class ApiClient:
    """One shared HTTP client per data source.

    It keeps a connection pool, limits how many requests run at once, spaces
    request starts by `min_interval` seconds, and retries timeouts, network
    errors, 429 and 5xx answers with a growing delay.
    """

    def __init__(
        self,
        base_url: str,
        *,
        headers: Mapping[str, str] | None = None,
        timeout: float = 10.0,
        max_concurrency: int = 4,
        min_interval: float = 0.0,
        retries: int = 2,
        backoff: float = 0.5,
        transport: httpx.AsyncBaseTransport | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._headers = {"User-Agent": DEFAULT_USER_AGENT, **(headers or {})}
        self._timeout = timeout
        self._min_interval = min_interval
        self._retries = retries
        self._backoff = backoff
        self._transport = transport
        self._sleep = sleep
        self._monotonic = monotonic
        self._slots = asyncio.Semaphore(max_concurrency)
        self._pace_lock = asyncio.Lock()
        self._next_start = 0.0
        self._client: httpx.AsyncClient | None = None

    def _ensure_client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                base_url=self._base_url,
                headers=self._headers,
                timeout=self._timeout,
                transport=self._transport,
            )
        return self._client

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def _pace(self) -> None:
        if self._min_interval <= 0:
            return
        async with self._pace_lock:
            now = self._monotonic()
            start = max(now, self._next_start)
            if start > now:
                await self._sleep(start - now)
            self._next_start = start + self._min_interval

    async def _send(self, path: str, params: Mapping[str, Any] | None) -> httpx.Response:
        client = self._ensure_client()
        async with self._slots:
            await self._pace()
            return await client.get(path, params=params)

    @staticmethod
    def _retry_after(response: httpx.Response, default: float) -> float:
        try:
            return min(float(response.headers["Retry-After"]), MAX_RETRY_AFTER)
        except (KeyError, ValueError):
            return default

    async def get(self, path: str, params: Mapping[str, Any] | None = None) -> httpx.Response:
        """GET a path under the base URL and return a 2xx response."""
        target = f"{self._base_url}{path}"
        problem = ""
        delay = 0.0
        for attempt in range(self._retries + 1):
            if attempt:
                logger.debug("Retrying %s in %.1fs after: %s", target, delay, problem)
                await self._sleep(delay)
            delay = self._backoff * 2**attempt
            try:
                response = await self._send(path, params)
            except httpx.TimeoutException:
                problem = f"no answer within {self._timeout:g}s"
                continue
            except httpx.HTTPError as error:
                problem = f"request failed ({type(error).__name__})"
                continue

            status = response.status_code
            if 200 <= status < 300:
                return response
            if status == 404:
                raise UpstreamNotFound(f"{target} was not found")
            if status != 429 and status < 500:
                raise UpstreamRejected(status, target)
            problem = f"HTTP {status}"
            delay = self._retry_after(response, delay)

        logger.warning("Giving up on %s: %s", target, problem)
        raise UpstreamUnavailable(f"{target}: {problem}")

    async def get_json(self, path: str, params: Mapping[str, Any] | None = None) -> Any:
        response = await self.get(path, params)
        try:
            return response.json()
        except ValueError as error:
            raise UpstreamUnavailable(f"{self._base_url}{path}: the answer is not valid JSON") from error

    async def get_text(self, path: str, params: Mapping[str, Any] | None = None) -> str:
        response = await self.get(path, params)
        return response.text
