from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from dm4z_bot.core.models import Guild, GuildGame, LinkStatus, MatchFilter, MatchPostMode
from dm4z_bot.db.repos.audit import AuditRepo
from dm4z_bot.db.repos.guilds import GuildRepo
from dm4z_bot.db.repos.links import LinkRepo
from dm4z_bot.games.base import GameAdapter
from dm4z_bot.games.registry import GameRegistry
from dm4z_bot.games.text import fit_lines
from dm4z_bot.services.health import FeedStatus, Health
from dm4z_bot.services.messenger import MessageRef, Messenger
from dm4z_bot.services.tracker import MatchTracker

logger = logging.getLogger(__name__)

MATCH_POST_LABELS = {
    MatchPostMode.OFF: "Off",
    MatchPostMode.MEMBER_OFF: "Members choose, off until they switch it on",
    MatchPostMode.MEMBER_ON: "Members choose, on until they switch it off",
}
MATCH_FILTER_LABELS = {
    MatchFilter.ALL: "All matches",
    MatchFilter.RANKED: "Ranked matches only",
    MatchFilter.SHARED: "Only matches with two or more members",
}

PROBLEM_REPORT_LIMIT = 1500  # characters of problem lines in one daily report


@dataclass(frozen=True)
class Problem:
    text: str
    hint: str


@dataclass(frozen=True)
class GameRow:
    adapter: GameAdapter
    settings: GuildGame | None  # None until the game is first switched on here

    @property
    def enabled(self) -> bool:
        return self.settings is not None and self.settings.enabled


@dataclass(frozen=True)
class Overview:
    guild: Guild
    games: tuple[GameRow, ...]
    problems: tuple[Problem, ...]


@dataclass(frozen=True)
class GameStatus:
    adapter: GameAdapter
    last_refresh: datetime | None
    failures_last_hour: int
    has_feed: bool  # whether the game reports matches as they happen
    feed: FeedStatus | None  # None until the feed was first checked


@dataclass(frozen=True)
class Status:
    games: tuple[GameStatus, ...]
    active_links: int
    pending_requests: int
    live_matches: int


class SettingsService:
    """Everything `/setup` shows and changes."""

    def __init__(
        self,
        guilds: GuildRepo,
        links: LinkRepo,
        audit: AuditRepo,
        messenger: Messenger,
        registry: GameRegistry,
        health: Health,
        tracker: MatchTracker,
    ) -> None:
        self._guilds = guilds
        self._links = links
        self._audit = audit
        self._messenger = messenger
        self._registry = registry
        self._health = health
        self._tracker = tracker
        self._reported: dict[int, tuple[Problem, ...]] = {}  # what each server was last told in a daily report

    # -- reading ------------------------------------------------------------------

    def _channel_problems(self, guild_id: int, channel_id: int, what: str) -> list[Problem]:
        hint = f"Pick another channel for {what}, or change the bot's permissions in that channel."
        return [
            Problem(f"{what}: {problem}", hint)
            for problem in self._messenger.channel_problems(guild_id, channel_id)
        ]

    async def overview(self, guild_id: int) -> Overview:
        guild = await self._guilds.ensure(guild_id)
        stored = {settings.game: settings for settings in await self._guilds.list_games(guild_id)}
        rows = tuple(GameRow(adapter, stored.get(adapter.key)) for adapter in self._registry.all())

        problems: list[Problem] = []
        if not any(row.enabled for row in rows):
            problems.append(Problem("No game is switched on.", "Open Games, pick a game and choose its channel."))
        for row in rows:
            if not row.enabled or row.settings is None or row.settings.channel_id is None:
                continue
            name = row.adapter.name
            problems.extend(self._channel_problems(guild_id, row.settings.channel_id, f"{name} channel"))
            if row.settings.panel_message_id is None:
                problems.append(
                    Problem(
                        f"{name}: the channel has no panel with the Link account button.",
                        "Open Games, pick the game and press Post panel.",
                    )
                )
        for game, settings in stored.items():
            if settings.enabled and game not in self._registry:
                problems.append(
                    Problem(
                        f"`{game}` is switched on here, but this bot is not configured for it right now.",
                        "The bot's operator has to set that game's API key.",
                    )
                )

        if guild.mod_channel_id is not None:
            problems.extend(self._channel_problems(guild_id, guild.mod_channel_id, "Mod channel"))
        elif guild.approval_required:
            problems.append(
                Problem(
                    "Link requests need approval, but no mod channel is set.",
                    "Open Moderation and pick a mod channel, or switch approval off.",
                )
            )
        return Overview(guild, rows, tuple(problems))

    async def status(self, guild_id: int) -> Status:
        counts = await self._links.counts(guild_id)
        games = tuple(
            GameStatus(
                adapter,
                self._health.last_refresh(adapter.key),
                self._health.failures_last_hour(adapter.key),
                has_feed=adapter.matches is not None and adapter.matches.live is not None,
                feed=self._health.feed(adapter.key),
            )
            for adapter in self._registry.all()
        )
        live = await self._tracker.live_in_guild(guild_id)
        return Status(games, counts[LinkStatus.ACTIVE], counts[LinkStatus.PENDING], len(live))

    async def report_problems(self) -> int:
        """Tell each server's moderators what `/setup` lists under "Needs attention".

        A server hears about the same set of problems once, until the set changes
        or the bot restarts. Returns how many servers were told.
        """
        told = 0
        for guild in await self._guilds.with_mod_channel():
            problems = (await self.overview(guild.guild_id)).problems
            if not problems:
                self._reported.pop(guild.guild_id, None)
                continue
            if problems == self._reported.get(guild.guild_id):
                continue
            lines = fit_lines((f"- {problem.text} {problem.hint}" for problem in problems), PROBLEM_REPORT_LIMIT)
            text = f"⚠️ **The bot's setup needs attention**\n{lines}\nAn admin can fix this with `/setup`."
            if await self._messenger.notice(guild.mod_channel_id, text):
                self._reported[guild.guild_id] = problems
                told += 1
        return told

    # -- changing -----------------------------------------------------------------

    async def _log(self, guild_id: int, actor_id: int, action: str, line: str, **detail: Any) -> None:
        """Record a settings change and mention it in the mod channel."""
        await self._audit.record(guild_id, action, actor_id=actor_id, detail=detail)
        guild = await self._guilds.get(guild_id)
        if guild is not None and guild.mod_channel_id is not None:
            await self._messenger.notice(guild.mod_channel_id, f"<@{actor_id}> {line}")

    async def enable_game(self, guild_id: int, actor_id: int, adapter: GameAdapter, channel_id: int) -> tuple[str, ...]:
        """Switch a game on in a channel. Returns the reasons when the channel cannot be used."""
        problems = self._messenger.channel_problems(guild_id, channel_id)
        if problems:
            return problems
        before = await self._guilds.get_game(guild_id, adapter.key)
        await self._guilds.enable_game(guild_id, adapter.key, channel_id)
        if before is not None and before.channel_id != channel_id:
            await self._remove_panel(before)
        await self._log(
            guild_id, actor_id, "settings.game_enabled", f"set up {adapter.name} in <#{channel_id}>.",
            game=adapter.key, channel_id=channel_id,
        )
        return ()

    async def _remove_panel(self, settings: GuildGame) -> None:
        if settings.channel_id is not None and settings.panel_message_id is not None:
            await self._messenger.delete_message(MessageRef(settings.channel_id, settings.panel_message_id))
            await self._guilds.set_panel_message(settings.guild_id, settings.game, None)

    async def disable_game(self, guild_id: int, actor_id: int, adapter: GameAdapter) -> bool:
        settings = await self._guilds.get_game(guild_id, adapter.key)
        if settings is None or not await self._guilds.disable_game(guild_id, adapter.key):
            return False
        await self._remove_panel(settings)
        await self._log(
            guild_id, actor_id, "settings.game_disabled", f"switched {adapter.name} off.", game=adapter.key
        )
        return True

    async def post_panel(self, guild_id: int, actor_id: int, adapter: GameAdapter) -> bool:
        """Post a fresh panel in a game's channel and remove the previous one."""
        settings = await self._guilds.get_game(guild_id, adapter.key)
        if settings is None or not settings.enabled or settings.channel_id is None:
            return False
        message_id = await self._messenger.post_panel(settings.channel_id, adapter.key, adapter.name)
        if message_id is None:
            return False
        await self._remove_panel(settings)
        await self._guilds.set_panel_message(guild_id, adapter.key, message_id)
        await self._audit.record(guild_id, "settings.panel_posted", actor_id=actor_id, detail={"game": adapter.key})
        return True

    async def set_mod_channel(self, guild_id: int, actor_id: int, channel_id: int | None) -> tuple[str, ...]:
        """Choose or clear the mod channel. Returns the reasons when the channel cannot be used."""
        if channel_id is not None:
            problems = self._messenger.channel_problems(guild_id, channel_id)
            if problems:
                return problems
        await self._guilds.set_mod_channel(guild_id, channel_id)
        line = f"set the mod channel to <#{channel_id}>." if channel_id is not None else "cleared the mod channel."
        await self._log(guild_id, actor_id, "settings.mod_channel", line, channel_id=channel_id)
        return ()

    async def set_approver_role(self, guild_id: int, actor_id: int, role_id: int | None) -> None:
        await self._guilds.set_approver_role(guild_id, role_id)
        line = f"set the approver role to <@&{role_id}>." if role_id is not None else "cleared the approver role."
        await self._log(guild_id, actor_id, "settings.approver_role", line, role_id=role_id)

    async def set_approval_required(self, guild_id: int, actor_id: int, required: bool) -> None:
        await self._guilds.set_approval_required(guild_id, required)
        line = "switched link approval on." if required else "switched link approval off."
        await self._log(guild_id, actor_id, "settings.approval_required", line, required=required)

    async def set_match_posts(
        self,
        guild_id: int,
        actor_id: int,
        adapter: GameAdapter,
        *,
        mode: MatchPostMode | None = None,
        match_filter: MatchFilter | None = None,
    ) -> bool:
        """Change a game's match-post policy, its filter, or both. Returns False when the game cannot have them."""
        settings = await self._guilds.get_game(guild_id, adapter.key)
        if adapter.matches is None or settings is None or not settings.enabled:
            return False
        mode = mode or settings.match_posts
        match_filter = match_filter or settings.match_filter
        await self._guilds.set_match_policy(guild_id, adapter.key, mode, match_filter)
        await self._log(
            guild_id, actor_id, "settings.match_posts",
            f"set {adapter.name} match posts to: {MATCH_POST_LABELS[mode]} · {MATCH_FILTER_LABELS[match_filter]}.",
            game=adapter.key, mode=mode.value, filter=match_filter.value,
        )
        return True
