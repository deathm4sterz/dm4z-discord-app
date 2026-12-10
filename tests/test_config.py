from __future__ import annotations

from argparse import Namespace

import pytest

from dm4z_bot import config
from dm4z_bot.config import Settings, load_settings

VARIABLES = ("DISCORD_TOKEN", "LOG_LEVEL", "DATABASE_PATH", "LEETIFY_API_KEY")


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the developer's own environment and `.env` file out of these tests."""
    monkeypatch.setattr(config, "load_dotenv", lambda: None)
    for name in VARIABLES:
        monkeypatch.delenv(name, raising=False)


def test_the_token_is_required() -> None:
    with pytest.raises(RuntimeError, match="missing DISCORD_TOKEN"):
        load_settings()


def test_defaults_apply_when_only_the_token_is_set(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DISCORD_TOKEN", "token")

    assert load_settings() == Settings(
        discord_token="token", log_level="INFO", database_path="dm4z_bot.db", leetify_api_key=None
    )


def test_settings_come_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DISCORD_TOKEN", "token")
    monkeypatch.setenv("LOG_LEVEL", "debug")
    monkeypatch.setenv("DATABASE_PATH", "/app/data/bot.db")
    monkeypatch.setenv("LEETIFY_API_KEY", "key")

    assert load_settings(Namespace()) == Settings(
        discord_token="token", log_level="DEBUG", database_path="/app/data/bot.db", leetify_api_key="key"
    )


def test_command_line_options_win_over_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DISCORD_TOKEN", "from-env")
    monkeypatch.setenv("LOG_LEVEL", "debug")
    options = Namespace(discord_token="from-cli", log_level="warning", database_path="cli.db", leetify_api_key=None)

    assert load_settings(options) == Settings(
        discord_token="from-cli", log_level="WARNING", database_path="cli.db", leetify_api_key=None
    )


def test_empty_values_fall_back_to_the_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DISCORD_TOKEN", "token")
    monkeypatch.setenv("LOG_LEVEL", "")
    monkeypatch.setenv("DATABASE_PATH", "")

    settings = load_settings()

    assert (settings.log_level, settings.database_path) == ("INFO", "dm4z_bot.db")
