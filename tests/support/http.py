from __future__ import annotations

from typing import Any

import httpx

from dm4z_bot.games.http import ApiClient

BASE_URL = "https://api.test"


class FakeTime:
    """A clock for the HTTP client: sleeping only moves the clock forward."""

    def __init__(self) -> None:
        self.now = 100.0
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


class FakeUpstream:
    """A stand-in data source: answers from a table of paths and records the requests."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self._answers: dict[str, list[tuple[int, dict[str, Any]]]] = {}

    def add(self, path: str, *, status: int = 200, **content: Any) -> FakeUpstream:
        """Queue an answer for a path. The last answer queued for a path repeats."""
        self._answers.setdefault(path, []).append((status, content))
        return self

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        answers = self._answers.get(request.url.path)
        if not answers:
            return httpx.Response(404, json={"success": False, "error": "not found"})
        status, content = answers.pop(0) if len(answers) > 1 else answers[0]
        return httpx.Response(status, **content)

    @property
    def paths(self) -> list[str]:
        return [request.url.path for request in self.requests]

    def client(self, base_url: str = BASE_URL, **options: Any) -> ApiClient:
        time = FakeTime()
        options.setdefault("sleep", time.sleep)
        options.setdefault("monotonic", time.monotonic)
        return ApiClient(base_url, transport=httpx.MockTransport(self), **options)
