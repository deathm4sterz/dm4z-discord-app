from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import datetime
from typing import Any

import discord

from dm4z_bot.games.base import (
    Capabilities,
    InvalidPlayerQuery,
    Mode,
    PlayerCandidate,
    PlayerNotFound,
    ProfileSnapshot,
)
from dm4z_bot.games.cs2.client import LeetifyClient, SteamClient
from dm4z_bot.games.cs2.parse import (
    GAME_KEY,
    MODE_FACEIT,
    MODE_PREMIER,
    PROFILE_URL,
    candidate_from_profile,
    parse_profile,
)
from dm4z_bot.games.cs2.render import render_profile

MAX_QUERY_LENGTH = 200

# Steam64 IDs of personal accounts are 17 digits and start with 7656119.
_STEAM64 = r"7656119\d{10}"
_STEAM64_RE = re.compile(_STEAM64)
_ID_LINK_RE = re.compile(
    rf"(?:steamcommunity\.com/profiles|leetify\.com/(?:app|public)/profile)/({_STEAM64})(?!\d)",
    re.IGNORECASE,
)
_VANITY_LINK_RE = re.compile(r"steamcommunity\.com/id/([A-Za-z0-9_-]{2,32})(?![A-Za-z0-9_-])", re.IGNORECASE)

_QUERY_HELP = (
    "Enter a Steam64 ID (17 digits) or a link to a Steam or Leetify profile. "
    "CS2 players cannot be looked up by name."
)


class Cs2Adapter:
    key = GAME_KEY
    name = "Counter-Strike 2"
    id_label = "Steam64 ID"
    modes = (
        Mode(MODE_PREMIER, "Premier"),
        Mode(MODE_FACEIT, "FACEIT Elo"),
    )
    default_mode = MODE_PREMIER
    capabilities = Capabilities(name_search=False, live_matches=False, recent_results=True)
    matches = None

    def __init__(
        self,
        api_key: str | None = None,
        *,
        leetify: LeetifyClient | None = None,
        steam: SteamClient | None = None,
    ) -> None:
        self._leetify = leetify or LeetifyClient(api_key)
        self._steam = steam or SteamClient()

    async def _steam64_id(self, query: str) -> str | None:
        """Work out which Steam account the text points at. None if a custom name leads nowhere."""
        if _STEAM64_RE.fullmatch(query):
            return query
        id_link = _ID_LINK_RE.search(query)
        if id_link:
            return id_link.group(1)
        vanity_link = _VANITY_LINK_RE.search(query)
        if vanity_link:
            return await self._steam.resolve_vanity(vanity_link.group(1))
        raise InvalidPlayerQuery(_QUERY_HELP)

    async def find_players(self, text: str) -> list[PlayerCandidate]:
        query = text.strip()
        if not query or len(query) > MAX_QUERY_LENGTH:
            raise InvalidPlayerQuery(_QUERY_HELP)

        steam64_id = await self._steam64_id(query)
        if steam64_id is None:
            return []
        try:
            return [candidate_from_profile(await self._leetify.profile(steam64_id))]
        except PlayerNotFound:
            return []

    async def fetch_profile_raw(self, account_id: str) -> dict[str, Any]:
        if not _STEAM64_RE.fullmatch(account_id):
            raise PlayerNotFound(account_id)
        return await self._leetify.profile(account_id)

    def parse_profile(self, raw: Mapping[str, Any]) -> ProfileSnapshot:
        return parse_profile(raw)

    def render_profile(self, snapshot: ProfileSnapshot, fetched_at: datetime) -> list[discord.Embed]:
        return render_profile(snapshot, fetched_at)

    def profile_url(self, account_id: str) -> str:
        return PROFILE_URL.format(steam64_id=account_id)

    async def aclose(self) -> None:
        await self._leetify.aclose()
        await self._steam.aclose()
