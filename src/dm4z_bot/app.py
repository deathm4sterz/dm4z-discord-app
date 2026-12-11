"""The bot. Run with `python -m dm4z_bot.app` from `src/`."""
from __future__ import annotations

import asyncio
import logging
from argparse import ArgumentParser, Namespace

import discord

from dm4z_bot.config import Settings, load_settings
from dm4z_bot.core.clock import Clock, SystemClock
from dm4z_bot.db.database import Database, DatabaseFileError
from dm4z_bot.games.aoe2.adapter import Aoe2Adapter
from dm4z_bot.games.cs2.adapter import Cs2Adapter
from dm4z_bot.games.registry import GameRegistry
from dm4z_bot.services.container import build_services
from dm4z_bot.ui.messenger import DiscordMessenger
from dm4z_bot.ui.panel import PanelView
from dm4z_bot.ui.requests import RequestCardView

APP_LOGGER_NAME = "dm4z_bot"

# Not `__name__`: started with `python -m dm4z_bot.app`, this module is `__main__`, outside the app logger.
logger = logging.getLogger(f"{APP_LOGGER_NAME}.app")

EXTENSIONS: tuple[str, ...] = (
    "dm4z_bot.cogs.members",
    "dm4z_bot.cogs.staff",
    "dm4z_bot.cogs.extras",
    "dm4z_bot.cogs.lifecycle",
    "dm4z_bot.cogs.jobs",
)


def build_registry(settings: Settings) -> GameRegistry:
    """The games this installation can serve. CS2 needs a Leetify API key."""
    registry = GameRegistry([Aoe2Adapter()])
    if settings.leetify_api_key:
        registry.register(Cs2Adapter(settings.leetify_api_key))
    else:
        logger.warning("LEETIFY_API_KEY is not set, so Counter-Strike 2 is not offered")
    return registry


class App(discord.Bot):
    def __init__(self, settings: Settings, *, registry: GameRegistry | None = None, clock: Clock | None = None) -> None:
        intents = discord.Intents.default()
        intents.members = True  # to notice members leaving and to show join dates on request cards
        intents.message_content = True  # to answer pasted `aoe2de://` lobby links
        # Nothing the bot posts may ping anyone unless a message asks for it explicitly.
        super().__init__(intents=intents, allowed_mentions=discord.AllowedMentions.none())

        self.db = Database(settings.database_path)
        self.registry = registry if registry is not None else build_registry(settings)
        messenger = DiscordMessenger(self)
        self.services = build_services(self.db, self.registry, messenger, clock or SystemClock())
        messenger.bind(
            request_view=lambda: RequestCardView(self.services), panel_view=lambda: PanelView(self.services)
        )

    async def prepare(self) -> None:
        """Everything that has to exist before the bot connects to Discord."""
        await self.db.connect()
        await self.services.tracker.recover()
        for extension in EXTENSIONS:
            self.load_extension(extension)
        # Long-lived buttons are registered once here and find their data by message ID.
        self.add_view(RequestCardView(self.services))
        self.add_view(PanelView(self.services))
        logger.info("Prepared with games: %s", ", ".join(self.registry.keys()))

    async def start(self, token: str, *, reconnect: bool = True) -> None:
        await self.prepare()
        await super().start(token, reconnect=reconnect)

    async def close(self) -> None:
        for name in tuple(self.cogs):
            self.remove_cog(name)  # stops the scheduled jobs
        await self.services.feeds.stop()
        await super().close()
        await self.registry.aclose()
        await self.db.close()


def configure_logging(level: str) -> None:
    app_logger = logging.getLogger(APP_LOGGER_NAME)
    app_logger.setLevel(level)
    if not app_logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s - %(message)s"))
        app_logger.addHandler(handler)


def parse_args(argv: list[str] | None = None) -> Namespace:
    parser = ArgumentParser(description="dm4z Discord bot")
    parser.add_argument("--discord-token", default=None)
    parser.add_argument("--log-level", default=None)
    parser.add_argument("--database-path", default=None)
    parser.add_argument("--leetify-api-key", default=None)
    return parser.parse_args(argv)


async def run(settings: Settings) -> None:
    bot = App(settings)
    try:
        await bot.start(settings.discord_token)
    finally:
        if not bot.is_closed():
            await bot.close()


def main(argv: list[str] | None = None) -> None:
    settings = load_settings(parse_args(argv))
    configure_logging(settings.log_level)
    try:
        asyncio.run(run(settings))
    except KeyboardInterrupt:
        logger.info("Stopped by the operator")
    except DatabaseFileError as error:
        # The operator can fix this one, so say what is wrong without a traceback.
        logger.error("%s", error)
        raise SystemExit(1) from error


if __name__ == "__main__":  # pragma: no cover
    main()
