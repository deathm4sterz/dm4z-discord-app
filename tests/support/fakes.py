"""Stand-ins for Discord and for a game's API, used by the service and screen tests."""
from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Sequence
from datetime import UTC, datetime
from typing import Any

import discord

from dm4z_bot.games.base import (
    Capabilities,
    InvalidPlayerQuery,
    LinkButton,
    LiveEvent,
    Match,
    MatchMessage,
    MatchPlayer,
    MatchRenderContext,
    Mode,
    ModeRating,
    PlayerCandidate,
    PlayerNotFound,
    ProfileSnapshot,
    SchemaError,
)
from dm4z_bot.services.messenger import DecisionNotice, MessageRef, RequestCard


class FakeMessenger:
    """Records what the services ask Discord to do."""

    def __init__(self) -> None:
        self.channel_faults: dict[int, tuple[str, ...]] = {}  # problems reported for a channel
        self.dead_channels: set[int] = set()  # channels where posting fails
        self.closed_dms: set[int] = set()  # members who cannot be messaged
        self.cards: list[tuple[int, RequestCard]] = []
        self.card_updates: list[tuple[MessageRef, RequestCard]] = []
        self.decisions: list[DecisionNotice] = []
        self.notices: list[tuple[int, str]] = []
        self.panels: list[tuple[int, str, str]] = []
        self.deleted: list[MessageRef] = []
        self.match_posts: list[tuple[int, MatchMessage]] = []
        self.match_updates: list[tuple[MessageRef, MatchMessage]] = []
        self.app_emojis: dict[str, object] = {}
        self._next_message_id = 9000

    def _new_id(self) -> int:
        self._next_message_id += 1
        return self._next_message_id

    def channel_problems(self, guild_id: int, channel_id: int) -> tuple[str, ...]:
        return self.channel_faults.get(channel_id, ())

    async def post_request_card(self, channel_id: int, card: RequestCard) -> int | None:
        if channel_id in self.dead_channels:
            return None
        self.cards.append((channel_id, card))
        return self._new_id()

    async def update_request_card(self, ref: MessageRef, card: RequestCard) -> bool:
        self.card_updates.append((ref, card))
        return ref.channel_id not in self.dead_channels

    async def dm_decision(self, notice: DecisionNotice) -> bool:
        self.decisions.append(notice)
        return notice.user_id not in self.closed_dms

    async def notice(self, channel_id: int, text: str) -> bool:
        if channel_id in self.dead_channels:
            return False
        self.notices.append((channel_id, text))
        return True

    async def post_panel(self, channel_id: int, game: str, game_name: str) -> int | None:
        if channel_id in self.dead_channels:
            return None
        self.panels.append((channel_id, game, game_name))
        return self._new_id()

    async def delete_message(self, ref: MessageRef) -> bool:
        self.deleted.append(ref)
        return True

    async def post_match(self, channel_id: int, message: MatchMessage) -> int | None:
        if channel_id in self.dead_channels:
            return None
        self.match_posts.append((channel_id, message))
        return self._new_id()

    async def update_match(self, ref: MessageRef, message: MatchMessage) -> bool:
        if ref.channel_id in self.dead_channels:
            return False
        self.match_updates.append((ref, message))
        return True

    async def emojis(self) -> dict[str, object]:
        return self.app_emojis


def match_raw(
    match_id: str,
    *teams: Sequence[str],
    ranked: bool = True,
    started: str | None = "2026-01-01T11:30:00",
    finished: str | None = None,
    winner: int | None = None,
) -> dict[str, Any]:
    """A match record of the fake game: teams of account IDs, numbered from 1."""
    players = [
        {"id": account_id, "name": f"player {account_id}", "team": number, "won": winner and number == winner}
        for number, team in enumerate(teams, start=1)
        for account_id in team
    ]
    return {"id": match_id, "ranked": ranked, "started": started, "finished": finished, "players": players}


class FakeLiveSource:
    """A match feed that plays back a script, then stays open like the real one."""

    def __init__(self) -> None:
        self.script: list[LiveEvent | Exception] = []
        self.subscriptions: list[tuple[str, ...]] = []
        self.drained = asyncio.Event()  # set once every scripted event has been handled
        self.closed = 0

    def play(self, *events: LiveEvent | Exception) -> None:
        self.script.extend(events)
        self.drained.clear()

    async def listen(self, account_ids: Sequence[str]) -> AsyncIterator[LiveEvent]:
        self.subscriptions.append(tuple(account_ids))
        try:
            while True:
                while self.script:
                    event = self.script.pop(0)
                    if isinstance(event, Exception):
                        raise event
                    yield event
                self.drained.set()
                await asyncio.sleep(0)
        finally:
            self.closed += 1
            self.drained.clear()


class FakeMatches:
    """The match side of the fake game: lookups answer from a dictionary."""

    def __init__(self, game: str) -> None:
        self.game = game
        self.live: FakeLiveSource | None = FakeLiveSource()
        self.results: dict[str, dict[str, Any]] = {}  # what a lookup by ID answers
        self.error: Exception | None = None  # raised by every lookup while set
        self.lookups: list[str] = []
        self.finished_matches: list[str] = []

    async def fetch_match_raw(self, match_id: str) -> dict[str, Any] | None:
        self.lookups.append(match_id)
        if self.error is not None:
            raise self.error
        return self.results.get(match_id)

    def parse_match(self, raw: Any) -> Match:
        if "id" not in raw:
            raise SchemaError("fake match has no id")
        return Match(
            game=self.game,
            match_id=raw["id"],
            started_at=_moment(raw.get("started")),
            finished_at=_moment(raw.get("finished")),
            ranked=raw.get("ranked", True),
            mode="solo",
            players=tuple(
                MatchPlayer(player["id"], player["name"], player["team"], player["won"], None, None)
                for player in raw.get("players", [])
            ),
            detail=None,
        )

    def render_match(self, match: Match, context: MatchRenderContext, *, final: bool) -> MatchMessage:
        lines = []
        for player in match.players:
            member = context.members.get(player.account_id)
            result = {True: " won", False: " lost"}.get(player.won, "") if final else ""
            lines.append(f"{player.name}{f' <@{member}>' if member else ''}{result}")
        state = "over" if final else "live"
        embed = discord.Embed(title=f"Match {match.match_id} ({state})", description="\n".join(lines))
        return MatchMessage(embed, (LinkButton("Watch", f"https://{self.game}.example/matches/{match.match_id}"),))

    async def finished(self, match: Match) -> None:
        self.finished_matches.append(match.match_id)


def _moment(text: str | None) -> datetime | None:
    return datetime.fromisoformat(text).replace(tzinfo=UTC) if text else None


class FakeGame:
    """A game adapter backed by a dictionary of players."""

    def __init__(
        self, key: str = "aoe2", name: str = "Age of Empires II", *, has_matches: bool = True, name_search: bool = True
    ) -> None:
        self.key = key
        self.name = name
        self.id_label = "profile ID"
        self.modes = (Mode("solo", "Solo"), Mode("team", "Team", team=True))
        self.default_mode = "solo"
        self.capabilities = Capabilities(name_search=name_search, live_matches=has_matches, recent_results=False)
        self.matches = FakeMatches(key) if has_matches else None
        self.profiles: dict[str, dict[str, Any]] = {}
        self.error: Exception | None = None  # raised by every API call while set
        self.fetches: list[str] = []
        self.searches: list[str] = []
        self.closed = False

    def add_player(self, account_id: str, name: str, **fields: Any) -> dict[str, Any]:
        raw = {"id": account_id, "name": name, "rating": 1000, "wins": 10, "losses": 5, **fields}
        self.profiles[account_id] = raw
        return raw

    def candidate(self, raw: dict[str, Any]) -> PlayerCandidate:
        return PlayerCandidate(raw["id"], raw["name"], f"{raw['rating']} rating", self.profile_url(raw["id"]))

    async def find_players(self, text: str) -> list[PlayerCandidate]:
        query = text.strip()
        self.searches.append(query)
        if not query:
            raise InvalidPlayerQuery("Enter a player name or a profile ID.")
        if self.error is not None:
            raise self.error
        if query in self.profiles:
            return [self.candidate(self.profiles[query])]
        if not self.capabilities.name_search:
            raise InvalidPlayerQuery("Enter an ID. This game cannot be searched by name.")
        return [self.candidate(raw) for raw in self.profiles.values() if query.lower() in raw["name"].lower()]

    async def fetch_profile_raw(self, account_id: str) -> dict[str, Any]:
        self.fetches.append(account_id)
        if self.error is not None:
            raise self.error
        if account_id not in self.profiles:
            raise PlayerNotFound(account_id)
        return dict(self.profiles[account_id])

    def parse_profile(self, raw: Any) -> ProfileSnapshot:
        if "name" not in raw or "id" not in raw:
            raise SchemaError("fake profile has no name")
        played = raw.get("last_played")
        return ProfileSnapshot(
            game=self.key,
            account_id=raw["id"],
            name=raw["name"],
            ratings=(
                ModeRating(
                    mode="solo",
                    rating=raw.get("rating"),
                    wins=raw.get("wins"),
                    losses=raw.get("losses"),
                    games=(raw.get("wins") or 0) + (raw.get("losses") or 0),
                ),
            ),
            last_played_at=_moment(played),
            detail=None,
        )

    def render_profile(self, snapshot: ProfileSnapshot, fetched_at: datetime) -> list[discord.Embed]:
        rating = snapshot.rating_for("solo")
        embed = discord.Embed(title=snapshot.name, description=f"Solo {rating.rating if rating else '?'}")
        embed.timestamp = fetched_at
        return [embed]

    def profile_url(self, account_id: str) -> str:
        return f"https://{self.key}.example/players/{account_id}"

    async def aclose(self) -> None:
        self.closed = True
