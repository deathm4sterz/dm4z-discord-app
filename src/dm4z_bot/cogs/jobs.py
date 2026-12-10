from __future__ import annotations

import logging
from datetime import UTC, time

import discord
from discord.ext import tasks

from dm4z_bot.cogs.common import services_of
from dm4z_bot.core.policy import RETENTION
from dm4z_bot.services.container import Services

logger = logging.getLogger(__name__)

REFRESH_EVERY_MINUTES = 5
REFRESH_BATCH = 50  # players per run; a profile is due again after 30 minutes
FEED_CHECK_SECONDS = 10  # how soon a changed watch list reaches the match feeds
DAILY_AT = time(hour=12, tzinfo=UTC)


class Jobs(discord.Cog):
    """Work the bot does on a schedule."""

    def __init__(self, bot: discord.Bot, services: Services) -> None:
        self.bot = bot
        self.services = services
        self._loops = (
            tasks.loop(minutes=REFRESH_EVERY_MINUTES)(self.refresh_stats),
            tasks.loop(time=DAILY_AT)(self.daily),
            tasks.loop(seconds=FEED_CHECK_SECONDS)(self.watch_feeds),
        )

    def start(self) -> None:
        for loop in self._loops:
            loop.start()

    def cog_unload(self) -> None:
        for loop in self._loops:
            loop.cancel()

    async def refresh_stats(self) -> None:
        """Fetch the profiles of watched players that have not been checked for a while."""
        try:
            report = await self.services.profiles.refresh_due(REFRESH_BATCH)
        except Exception:
            logger.exception("The stats refresh failed")
            return
        if report.refreshed or report.failed:
            logger.info("Stats refresh: %d updated, %d failed", report.refreshed, report.failed)

    async def daily(self) -> None:
        """Show and remind moderators of waiting requests, report setup problems and drop old records."""
        try:
            await self.services.approvals.post_missing_cards()
            reminded = await self.services.approvals.remind()
            warned = await self.services.settings.report_problems()
            cutoff = self.services.clock.now() - RETENTION
            pruned = await self.services.audit.prune(cutoff) + await self.services.usage.prune(cutoff)
        except Exception:
            logger.exception("The daily job failed")
            return
        logger.info(
            "Daily job: %d server(s) reminded, %d told about setup problems, %d old record(s) removed",
            reminded, warned, pruned,
        )

    async def watch_feeds(self) -> None:
        """Keep the match feeds on the right accounts and close matches that are over."""
        try:
            await self.services.feeds.tick()
        except Exception:
            logger.exception("The match feed check failed")


def setup(bot: discord.Bot) -> None:
    jobs = Jobs(bot, services_of(bot))
    bot.add_cog(jobs)
    jobs.start()
