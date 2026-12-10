"""`/live`: the matches this server's members are playing right now, one card at a time."""
from __future__ import annotations

import discord

from dm4z_bot.games.base import MatchMessage
from dm4z_bot.services.container import Services
from dm4z_bot.services.health import FeedState
from dm4z_bot.ui.base import MAX_LINK_BUTTONS, Handler, Menu, screen

COMMAND = "live"

NOTHING_LIVE = (
    "No match is in progress for this server's members right now.\n"
    "-# Only members with match posts switched on are listed. The switch is in `/accounts`."
)
FEED_DOWN_NOTE = "⚠️ The {game} match feed is disconnected, so this list may be out of date."


class LiveView(Menu):
    """Steps through the matches in progress and carries the shown match's links."""

    def __init__(self, services: Services, game: str | None, position: int, total: int, message: MatchMessage) -> None:
        super().__init__(command=COMMAND)
        self._services = services
        self._game = game
        if total > 1:
            self.add_button("Previous", self._show(position - 1), row=0, disabled=position == 0)
            self.add_button("Next", self._show(position + 1), row=0, disabled=position == total - 1)
        self.add_button("Refresh", self._show(position), row=0)
        for button in message.buttons[:MAX_LINK_BUTTONS]:
            self.add_item(discord.ui.Button(label=button.label, url=button.url, row=1))

    def _show(self, position: int) -> Handler:
        async def show(interaction: discord.Interaction) -> None:
            await show_live(self._services, interaction, self._game, position)

        return show


async def show_live(
    services: Services, interaction: discord.Interaction, game: str | None = None, position: int = 0
) -> None:
    """Show one of the matches in progress, privately. The list is read again on every step."""
    found = await services.tracker.live_in_guild(interaction.guild_id, game)
    notes = [
        FEED_DOWN_NOTE.format(game=adapter.name)
        for adapter in services.registry.all()
        if game in (None, adapter.key)
        and (feed := services.health.feed(adapter.key)) is not None
        and feed.state is FeedState.DOWN
    ]
    if not found:
        await screen(interaction, "\n".join([NOTHING_LIVE, *notes]))
        return

    position = max(0, min(position, len(found) - 1))
    current = found[position]
    message = current.adapter.matches.render_match(current.match, current.context, final=False)
    await screen(
        interaction,
        "\n".join([f"Match {position + 1} of {len(found)} in progress.", *notes]),
        embed=message.embed,
        view=LiveView(services, game, position, len(found), message),
    )
