"""`/leaderboard`: the server's linked members ranked by rating, posted in the channel."""
from __future__ import annotations

import discord

from dm4z_bot.games.base import GameAdapter
from dm4z_bot.games.text import fit_lines, safe_text
from dm4z_bot.services.container import Services
from dm4z_bot.services.leaderboard import Leaderboard, Standing
from dm4z_bot.ui.base import NO_PINGS, Handler, Menu, picked
from dm4z_bot.ui.cards import COLOR_NEUTRAL
from dm4z_bot.ui.lookup import game_options

COMMAND = "leaderboard"
PAGE_SIZE = 10
MEDALS = {1: "🥇", 2: "🥈", 3: "🥉"}
DESCRIPTION_LIMIT = 4000  # Discord allows 4096 characters


def page_count(board: Leaderboard) -> int:
    return max(1, -(-len(board.standings) // PAGE_SIZE))


def _line(rank: int, standing: Standing) -> str:
    place = MEDALS.get(rank, f"`{rank:>2}.`")
    record = ""
    if standing.wins is not None and standing.losses is not None:
        record = f" · {standing.wins}W {standing.losses}L"
    name = f"[{safe_text(standing.name, limit=32)}]({standing.profile_url})"
    return f"{place} **{standing.rating}** · <@{standing.user_id}> · {name}{record}"


def leaderboard_card(board: Leaderboard, page: int) -> discord.Embed:
    embed = discord.Embed(title=f"{board.adapter.name} leaderboard · {board.mode.name}", color=COLOR_NEUTRAL)
    first = page * PAGE_SIZE
    shown = board.standings[first : first + PAGE_SIZE]
    if shown:
        embed.description = fit_lines(
            (_line(first + offset, standing) for offset, standing in enumerate(shown, start=1)), DESCRIPTION_LIMIT
        )
    else:
        embed.description = (
            f"Nobody here has a {board.mode.name} rating yet.\nLink your game account with `/link` to appear here."
        )
    notes = [f"Page {page + 1} of {page_count(board)}", f"{len(board.standings)} ranked"]
    if board.unrated:
        notes.append(f"{board.unrated} linked without a rating in this mode")
    embed.set_footer(text=" · ".join(notes))
    return embed


class LeaderboardView(Menu):
    """Paging and the mode switch. Only the member who ran the command can use them."""

    def __init__(self, services: Services, owner_id: int, board: Leaderboard, page: int) -> None:
        super().__init__(command=COMMAND, owner_id=owner_id)
        self._services = services
        self._board = board
        pages = page_count(board)
        if pages > 1:
            self.add_button("Previous", self._show(page - 1), row=0, disabled=page == 0)
            self.add_button("Next", self._show(page + 1), row=0, disabled=page == pages - 1)
        if len(board.adapter.modes) > 1:
            self.add_select(
                self._pick_mode,
                placeholder="Ladder",
                options=[
                    discord.SelectOption(label=mode.name, value=mode.key, default=mode.key == board.mode.key)
                    for mode in board.adapter.modes
                ],
                row=1,
            )

    def _show(self, page: int) -> Handler:
        async def show(interaction: discord.Interaction) -> None:
            await _show_board(self._services, interaction, self._board.adapter, self._board.mode.key, page)

        return show

    async def _pick_mode(self, interaction: discord.Interaction) -> None:
        await _show_board(self._services, interaction, self._board.adapter, picked(interaction), 0)


class GamePickView(Menu):
    def __init__(self, services: Services, owner_id: int, adapters: tuple[GameAdapter, ...], mode: str | None) -> None:
        super().__init__(command=COMMAND, owner_id=owner_id)
        self._services = services
        self._adapters = {adapter.key: adapter for adapter in adapters}
        self._mode = mode
        self.add_select(self._picked, placeholder="Which game?", options=game_options(adapters))

    async def _picked(self, interaction: discord.Interaction) -> None:
        await _show_board(self._services, interaction, self._adapters[picked(interaction)], self._mode, 0)


async def _post(
    interaction: discord.Interaction,
    content: str | None = None,
    *,
    embed: discord.Embed | None = None,
    view: discord.ui.View | None = None,
    private: bool = False,
) -> None:
    """Answer a command with a new message, or a click on that message by changing it."""
    if interaction.message is not None:
        await interaction.response.edit_message(content=content, embed=embed, view=view)
    else:
        await interaction.response.send_message(
            content, embed=embed, view=view, ephemeral=private, allowed_mentions=NO_PINGS
        )


async def _show_board(
    services: Services, interaction: discord.Interaction, adapter: GameAdapter, mode: str | None, page: int
) -> None:
    board = await services.leaderboard.build(interaction.guild_id, adapter, mode)
    page = max(0, min(page, page_count(board) - 1))
    await _post(
        interaction,
        embed=leaderboard_card(board, page),
        view=LeaderboardView(services, interaction.user.id, board, page),
    )


async def show_leaderboard(
    services: Services, interaction: discord.Interaction, game: str | None = None, mode: str | None = None
) -> None:
    choice = await services.resolver.resolve(interaction.guild_id, interaction.channel_id, game)
    if choice.problem is not None:
        await _post(interaction, choice.problem, private=True)
    elif choice.adapter is not None:
        await _show_board(services, interaction, choice.adapter, mode, 0)
    else:
        await _post(
            interaction, "Which game?", view=GamePickView(services, interaction.user.id, choice.options, mode)
        )
