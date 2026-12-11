from __future__ import annotations

import asyncio
import logging
import subprocess
import sys
from collections.abc import AsyncIterator
from pathlib import Path

import discord
import pytest

from dm4z_bot import app as app_module
from dm4z_bot.app import EXTENSIONS, App, build_registry, configure_logging, main, parse_args, run
from dm4z_bot.config import Settings
from dm4z_bot.core.models import LinkStatus, PostState
from dm4z_bot.db.database import Database, DatabaseFileError
from dm4z_bot.db.repos.guilds import GuildRepo
from dm4z_bot.db.repos.matches import MatchRepo
from dm4z_bot.games.registry import GameRegistry
from dm4z_bot.ui.panel import ACCOUNTS_ID, LINK_ID
from dm4z_bot.ui.requests import APPROVE_ID, DENY_ID
from tests.support.clock import FakeClock
from tests.support.fakes import FakeGame
from tests.test_ui.test_cards import CARD

SETTINGS = Settings(discord_token="token", database_path=":memory:")


@pytest.fixture
async def app(aoe2: FakeGame) -> AsyncIterator[App]:
    app = App(SETTINGS, registry=GameRegistry([aoe2]), clock=FakeClock())
    yield app
    if not app.is_closed():
        await app.close()


# -- the bot -------------------------------------------------------------------------


async def test_the_bot_never_pings_by_default_and_sees_members(app: App) -> None:
    assert app.allowed_mentions.to_dict() == {"parse": []}
    assert app.intents.members is True
    assert app.intents.message_content is True


async def test_prepare_loads_commands_jobs_and_long_lived_buttons(app: App) -> None:
    await app.prepare()

    assert list(app.cogs) == ["MemberCommands", "StaffCommands", "Extras", "Lifecycle", "Jobs"]
    assert len(EXTENSIONS) == len(app.cogs)
    assert sorted(command.name for command in app.pending_application_commands) == [
        "Game profile", "accounts", "age", "help", "leaderboard", "link", "links", "live", "match_info", "profile",
        "requests", "setup",
    ]
    button_ids = sorted(item.custom_id for view in app.persistent_views for item in view.children)
    assert button_ids == sorted([APPROVE_ID, DENY_ID, LINK_ID, ACCOUNTS_ID])
    assert await app.db.schema_version() > 0
    assert all(loop.is_running() for loop in app.cogs["Jobs"]._loops)


async def test_the_messenger_can_build_the_buttons_it_posts(app: App) -> None:
    await app.prepare()
    messenger = app.services.messenger

    # No channel exists, so nothing is posted, but both kinds of buttons were built on the way.
    assert await messenger.post_request_card(50, CARD) is None
    assert await messenger.post_panel(70, "aoe2", "Age of Empires II") is None


async def test_prepare_tidies_up_match_posts_cut_off_by_the_last_stop(aoe2: FakeGame, tmp_path: Path) -> None:
    path = str(tmp_path / "bot.db")
    before = Database(path)
    await before.connect()
    await GuildRepo(before, FakeClock()).ensure(1)
    record, _ = await MatchRepo(before, FakeClock()).open("aoe2", "500", {}, None)
    await MatchRepo(before, FakeClock()).claim_post(record.id, 1, 70)
    await before.close()

    app = App(Settings(discord_token="token", database_path=path), registry=GameRegistry([aoe2]), clock=FakeClock())
    await app.prepare()
    try:
        posts = await MatchRepo(app.db, FakeClock()).posts(record.id)
        assert [post.state for post in posts] == [PostState.FAILED]
    finally:
        await app.close()


async def test_close_stops_jobs_and_releases_everything(app: App, aoe2: FakeGame) -> None:
    await app.prepare()
    loops = app.cogs["Jobs"]._loops
    await app.services.guilds.enable_game(1, "aoe2", 70)
    player = await app.services.players.upsert("aoe2", "1001", "rookfall")
    link = await app.services.links.create_link(100, "aoe2", player.id)
    await app.services.links.request(link.id, 1, status=LinkStatus.ACTIVE, match_posts=True)
    await app.services.feeds.tick()
    await asyncio.wait_for(aoe2.matches.live.drained.wait(), timeout=5)

    await app.close()

    assert aoe2.matches.live.closed == 1  # the match feed listener was stopped
    assert app.is_closed()
    assert app.cogs == {}
    assert all(loop.is_being_cancelled() or not loop.is_running() for loop in loops)
    assert aoe2.closed is True
    with pytest.raises(RuntimeError):
        _ = app.db.conn


async def test_start_prepares_before_connecting(app: App, monkeypatch: pytest.MonkeyPatch) -> None:
    connected: list[tuple[str, bool, int]] = []

    async def connect(self: discord.Bot, token: str, *, reconnect: bool = True) -> None:
        connected.append((token, reconnect, len(self.cogs)))

    monkeypatch.setattr(discord.Bot, "start", connect)

    await app.start("token", reconnect=False)

    assert connected == [("token", False, len(EXTENSIONS))]


# -- games ---------------------------------------------------------------------------


async def test_cs2_is_offered_only_with_a_leetify_key(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING, logger="dm4z_bot.app"):
        without = build_registry(SETTINGS)
    assert without.keys() == ("aoe2",)
    assert "LEETIFY_API_KEY is not set" in caplog.records[0].getMessage()

    with_key = build_registry(Settings(discord_token="token", leetify_api_key="secret"))
    assert with_key.keys() == ("aoe2", "cs2")

    await without.aclose()
    await with_key.aclose()


async def test_the_bot_builds_its_own_registry_when_none_is_given() -> None:
    bot = App(SETTINGS)
    try:
        assert bot.registry.keys() == ("aoe2",)
        assert bot.services.registry is bot.registry
    finally:
        await bot.close()


# -- the command line ----------------------------------------------------------------


def test_parse_args() -> None:
    args = parse_args(["--log-level", "debug", "--database-path", "bot.db"])
    assert (args.log_level, args.database_path, args.discord_token, args.leetify_api_key) == (
        "debug", "bot.db", None, None,
    )


def test_configure_logging_adds_one_handler() -> None:
    app_logger = logging.getLogger(app_module.APP_LOGGER_NAME)
    before = list(app_logger.handlers)
    app_logger.handlers.clear()
    try:
        configure_logging("INFO")
        configure_logging("DEBUG")
        assert len(app_logger.handlers) == 1
        assert app_logger.level == logging.DEBUG
    finally:
        app_logger.handlers[:] = before
        app_logger.setLevel(logging.NOTSET)


class _RecordingApp:
    """Stands in for the bot so that `run` can be followed without connecting."""

    instances: list[_RecordingApp] = []
    start_error: Exception | None = None
    closes_itself = False

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.events: list[str] = []
        self._closed = False
        type(self).instances.append(self)

    async def start(self, token: str) -> None:
        self.events.append(f"start {token}")
        self._closed = type(self).closes_itself
        if type(self).start_error is not None:
            raise type(self).start_error

    def is_closed(self) -> bool:
        return self._closed

    async def close(self) -> None:
        self.events.append("close")


@pytest.fixture
def recording_app(monkeypatch: pytest.MonkeyPatch) -> type[_RecordingApp]:
    monkeypatch.setattr(app_module, "App", _RecordingApp)
    monkeypatch.setattr(_RecordingApp, "instances", [])
    monkeypatch.setattr(_RecordingApp, "start_error", None)
    monkeypatch.setattr(_RecordingApp, "closes_itself", False)
    return _RecordingApp


async def test_run_closes_the_bot_when_it_stops(recording_app: type[_RecordingApp]) -> None:
    await run(SETTINGS)
    assert recording_app.instances[0].events == ["start token", "close"]


async def test_run_closes_the_bot_when_it_crashes(recording_app: type[_RecordingApp]) -> None:
    recording_app.start_error = RuntimeError("gateway closed")
    with pytest.raises(RuntimeError, match="gateway closed"):
        await run(SETTINGS)
    assert recording_app.instances[0].events == ["start token", "close"]


async def test_run_does_not_close_twice(recording_app: type[_RecordingApp]) -> None:
    recording_app.closes_itself = True
    await run(SETTINGS)
    assert recording_app.instances[0].events == ["start token"]


def test_main_reads_settings_and_runs(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[object] = []

    async def fake_run(settings: Settings) -> None:
        seen.append(settings)

    monkeypatch.setattr(app_module, "load_settings", lambda args: Settings("token", log_level=args.log_level.upper()))
    monkeypatch.setattr(app_module, "configure_logging", seen.append)
    monkeypatch.setattr(app_module, "run", fake_run)

    main(["--log-level", "debug"])

    assert seen == ["DEBUG", Settings("token", log_level="DEBUG")]


def test_main_ends_quietly_on_ctrl_c(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    async def interrupted(settings: Settings) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(app_module, "load_settings", lambda args: SETTINGS)
    monkeypatch.setattr(app_module, "configure_logging", lambda level: None)
    monkeypatch.setattr(app_module, "run", interrupted)

    with caplog.at_level(logging.INFO, logger="dm4z_bot.app"):
        main([])

    assert caplog.records[-1].getMessage() == "Stopped by the operator"


def test_main_reports_a_database_file_problem_without_a_traceback(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    problem = "Cannot open the database file /opt/db/bot.db (unable to open database file)."

    async def blocked(settings: Settings) -> None:
        raise DatabaseFileError(problem)

    monkeypatch.setattr(app_module, "load_settings", lambda args: SETTINGS)
    monkeypatch.setattr(app_module, "configure_logging", lambda level: None)
    monkeypatch.setattr(app_module, "run", blocked)

    with caplog.at_level(logging.ERROR, logger="dm4z_bot.app"), pytest.raises(SystemExit) as stopped:
        main([])

    assert stopped.value.code == 1
    record = caplog.records[-1]
    assert (record.levelno, record.getMessage(), record.exc_info) == (logging.ERROR, problem, None)


def test_started_as_a_module_its_own_messages_reach_the_log(tmp_path: Path) -> None:
    """`python -m dm4z_bot.app` runs the module as `__main__`, which is not under the app logger by name."""
    command = [sys.executable, "-m", "dm4z_bot.app", "--discord-token", "not-a-token"]
    command += ["--database-path", str(tmp_path / "missing" / "bot.db")]

    done = subprocess.run(command, capture_output=True, text=True, timeout=120, check=False)

    assert done.returncode == 1
    assert "ERROR dm4z_bot.app - Cannot open the database file" in done.stderr
    assert "Traceback" not in done.stderr
