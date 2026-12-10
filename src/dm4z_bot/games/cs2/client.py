from __future__ import annotations

import re
from typing import Any

from dm4z_bot.games.base import PlayerNotFound, SchemaError
from dm4z_bot.games.http import ApiClient, UpstreamNotFound

LEETIFY_API_URL = "https://api-public.cs-prod.leetify.com"
LEETIFY_KEY_HEADER = "_leetify_key"
STEAM_COMMUNITY_URL = "https://steamcommunity.com"

MAX_STORED_MATCHES = 10

_STEAM_ID_TAG = re.compile(r"<steamID64>(\d{17})</steamID64>")


class LeetifyClient:
    """Leetify's public API. It answers 401 to requests without an API key."""

    def __init__(self, api_key: str | None = None, api: ApiClient | None = None) -> None:
        headers = {LEETIFY_KEY_HEADER: api_key} if api_key else None
        self._api = api or ApiClient(LEETIFY_API_URL, headers=headers, min_interval=0.5)

    async def profile(self, steam64_id: str) -> dict[str, Any]:
        try:
            data = await self._api.get_json("/v3/profile", {"steam64_id": steam64_id})
        except UpstreamNotFound as error:
            raise PlayerNotFound(steam64_id) from error
        if not isinstance(data, dict):
            raise SchemaError("CS2 profile answer is not an object")
        recent = data.get("recent_matches")
        if isinstance(recent, list):
            data["recent_matches"] = recent[:MAX_STORED_MATCHES]
        return data

    async def aclose(self) -> None:
        await self._api.aclose()


class SteamClient:
    """Steam's community site, used only to turn a custom profile name into an ID."""

    def __init__(self, api: ApiClient | None = None) -> None:
        self._api = api or ApiClient(STEAM_COMMUNITY_URL, min_interval=0.5)

    async def resolve_vanity(self, vanity: str) -> str | None:
        """Return the Steam64 ID behind steamcommunity.com/id/<vanity>, or None if there is none."""
        try:
            page = await self._api.get_text(f"/id/{vanity}/", {"xml": 1})
        except UpstreamNotFound:
            return None
        found = _STEAM_ID_TAG.search(page)
        return found.group(1) if found else None

    async def aclose(self) -> None:
        await self._api.aclose()
