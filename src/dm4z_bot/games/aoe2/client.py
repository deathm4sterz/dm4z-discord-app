from __future__ import annotations

import logging
from typing import Any

from dm4z_bot.games.aoe2.parse import trim_match
from dm4z_bot.games.base import PlayerNotFound, SchemaError
from dm4z_bot.games.http import ApiClient, UpstreamError, UpstreamNotFound, UpstreamRejected

logger = logging.getLogger(__name__)

API_BASE_URL = "https://data.aoe2companion.com/api"
INSIGHTS_BASE_URL = "https://www.aoe2insights.com"

_PROFILE_EXTEND = "avatar_medium_url,avatar_full_url"
_SEARCH_EXTEND = "profiles.avatar_medium_url,profiles.avatar_full_url"

# A profile answer carries years of rating history and per-civilisation statistics,
# several hundred kilobytes that no card shows. They are dropped before storing.
_UNUSED_PROFILE_KEYS = frozenset({"params", "ratings", "stats", "matches"})


class Aoe2Client:
    """The aoe2companion data API, and the one request the bot sends to aoe2insights."""

    def __init__(self, api: ApiClient | None = None, insights: ApiClient | None = None) -> None:
        self._api = api or ApiClient(API_BASE_URL, min_interval=0.2)
        self._insights = insights or ApiClient(INSIGHTS_BASE_URL, min_interval=0.5, retries=0)

    async def profile(self, profile_id: str) -> dict[str, Any]:
        try:
            data = await self._api.get_json(
                f"/profiles/{profile_id}", {"language": "en", "extend": _PROFILE_EXTEND, "page": 1}
            )
        except UpstreamNotFound as error:
            raise PlayerNotFound(profile_id) from error
        except UpstreamRejected as error:
            if error.status == 400:  # the API's answer for an ID outside its range
                raise PlayerNotFound(profile_id) from error
            raise
        if not isinstance(data, dict):
            raise SchemaError("AoE2 profile answer is not an object")
        return {key: value for key, value in data.items() if key not in _UNUSED_PROFILE_KEYS}

    async def search(self, name: str) -> list[Any]:
        data = await self._api.get_json("/profiles", {"search": name, "extend": _SEARCH_EXTEND, "page": 1})
        profiles = data.get("profiles") if isinstance(data, dict) else None
        if not isinstance(profiles, list):
            raise SchemaError("AoE2 search answer has no profile list")
        return profiles

    async def match(self, match_id: str) -> dict[str, Any] | None:
        try:
            data = await self._api.get_json(f"/matches/{match_id}")
        except UpstreamNotFound:
            return None
        if not isinstance(data, dict):
            raise SchemaError("AoE2 match answer is not an object")
        return trim_match(data)

    async def request_analysis(self, match_id: str) -> bool:
        """Ask aoe2insights to analyse a finished match, so its page is ready when someone opens it."""
        try:
            await self._insights.get_text(f"/match/{match_id}/analyze/")
        except UpstreamError as error:
            logger.debug("aoe2insights did not take the analysis request for match %s: %s", match_id, error)
            return False
        return True

    async def aclose(self) -> None:
        await self._api.aclose()
        await self._insights.aclose()
