from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import datetime
from typing import Any

import discord

from dm4z_bot.games.aoe2.client import Aoe2Client
from dm4z_bot.games.aoe2.live import Aoe2LiveSource
from dm4z_bot.games.aoe2.parse import GAME_KEY, PROFILE_URL, parse_candidate, parse_match, parse_profile
from dm4z_bot.games.aoe2.render import render_match, render_profile
from dm4z_bot.games.base import (
    MAX_CANDIDATES,
    Capabilities,
    InvalidPlayerQuery,
    LiveSource,
    Match,
    MatchMessage,
    MatchRenderContext,
    Mode,
    PlayerCandidate,
    PlayerNotFound,
    ProfileSnapshot,
)

MAX_QUERY_LENGTH = 64

_ID_RE = re.compile(r"\d{1,12}")
_PROFILE_LINK_RE = re.compile(
    r"(?:aoe2companion\.com/(?:players|profile)|aoe2insights\.com/user)/(\d{1,12})(?!\d)",
    re.IGNORECASE,
)


def _profile_id(query: str) -> str | None:
    """Pull a profile ID out of a bare number or a profile link."""
    if _ID_RE.fullmatch(query):
        return query
    link = _PROFILE_LINK_RE.search(query)
    return link.group(1) if link else None


class Aoe2Matches:
    """Match lookups and match cards for Age of Empires II."""

    def __init__(self, client: Aoe2Client, live: LiveSource | None = None) -> None:
        self._client = client
        self.live = live

    async def fetch_match_raw(self, match_id: str) -> dict[str, Any] | None:
        if not _ID_RE.fullmatch(match_id):
            return None
        return await self._client.match(match_id)

    def parse_match(self, raw: Mapping[str, Any]) -> Match:
        return parse_match(raw)

    def render_match(self, match: Match, context: MatchRenderContext, *, final: bool) -> MatchMessage:
        return render_match(match, context, final=final)

    async def finished(self, match: Match) -> None:
        await self._client.request_analysis(match.match_id)


class Aoe2Adapter:
    key = GAME_KEY
    name = "Age of Empires II"
    id_label = "profile ID"
    modes = (
        Mode("rm_1v1", "Random Map 1v1"),
        Mode("rm_team", "Random Map Team", team=True),
        Mode("ew_1v1", "Empire Wars 1v1"),
        Mode("ew_team", "Empire Wars Team", team=True),
    )
    default_mode = "rm_1v1"
    capabilities = Capabilities(name_search=True, live_matches=True, recent_results=False)

    def __init__(self, client: Aoe2Client | None = None, live: LiveSource | None = None) -> None:
        self._client = client or Aoe2Client()
        self.matches = Aoe2Matches(self._client, live or Aoe2LiveSource())

    async def find_players(self, text: str) -> list[PlayerCandidate]:
        query = " ".join(text.split())
        if not query:
            raise InvalidPlayerQuery("Enter a player name, a profile ID or a profile link.")
        if len(query) > MAX_QUERY_LENGTH:
            raise InvalidPlayerQuery(f"Enter at most {MAX_QUERY_LENGTH} characters.")

        profile_id = _profile_id(query)
        if profile_id is not None:
            try:
                return [parse_candidate(await self._client.profile(profile_id))]
            except PlayerNotFound:
                return []

        entries = await self._client.search(query)
        return [parse_candidate(entry) for entry in entries[:MAX_CANDIDATES]]

    async def fetch_profile_raw(self, account_id: str) -> dict[str, Any]:
        if not _ID_RE.fullmatch(account_id):
            raise PlayerNotFound(account_id)
        return await self._client.profile(account_id)

    def parse_profile(self, raw: Mapping[str, Any]) -> ProfileSnapshot:
        return parse_profile(raw)

    def render_profile(self, snapshot: ProfileSnapshot, fetched_at: datetime) -> list[discord.Embed]:
        return render_profile(snapshot, fetched_at)

    def profile_url(self, account_id: str) -> str:
        return PROFILE_URL.format(profile_id=account_id)

    async def aclose(self) -> None:
        await self._client.aclose()
