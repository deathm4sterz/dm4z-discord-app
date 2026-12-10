"""Looking a player up for a member, with every failure turned into a sentence to show."""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import discord

from dm4z_bot.games.base import GameAdapter, InvalidPlayerQuery, PlayerCandidate, PlayerNotFound
from dm4z_bot.games.http import UpstreamError
from dm4z_bot.services.container import Services
from dm4z_bot.services.linking import SearchLimited
from dm4z_bot.services.profiles import FetchedProfile

OPTION_TEXT_LIMIT = 100  # Discord's limit for the label and the description of a pick-list entry


@dataclass(frozen=True)
class Found:
    """The result of a search: players, or the reason there are none."""

    candidates: tuple[PlayerCandidate, ...] = ()
    problem: str | None = None


def source_down(adapter: GameAdapter) -> str:
    return f"The {adapter.name} data source is not answering right now. Try again in a few minutes."


async def find_players(services: Services, user_id: int, adapter: GameAdapter, text: str) -> Found:
    try:
        candidates = await services.linking.search(user_id, adapter, text)
    except SearchLimited as limited:
        return Found(problem=f"You are searching too fast. Try again in {limited.retry_after} seconds.")
    except InvalidPlayerQuery as invalid:
        return Found(problem=str(invalid))
    except UpstreamError:
        return Found(problem=source_down(adapter))
    if not candidates:
        return Found(
            problem=(
                f"No {adapter.name} player found for that. Check the spelling, "
                f"or enter the {adapter.id_label} or a link to the profile."
            )
        )
    return Found(candidates=tuple(candidates))


async def fetch_profile(services: Services, adapter: GameAdapter, account_id: str) -> FetchedProfile | str:
    """The profile of one account, or the sentence that says why it cannot be shown."""
    try:
        return await services.profiles.fetch(adapter, account_id)
    except PlayerNotFound:
        return f"That {adapter.name} account does not exist any more."
    except UpstreamError:
        return source_down(adapter)


def candidate_options(candidates: Sequence[PlayerCandidate]) -> list[discord.SelectOption]:
    return [
        discord.SelectOption(
            label=candidate.name[:OPTION_TEXT_LIMIT] or candidate.account_id,
            value=candidate.account_id,
            description=candidate.detail[:OPTION_TEXT_LIMIT] if candidate.detail else None,
        )
        for candidate in candidates
    ]


def game_options(adapters: Sequence[GameAdapter], selected: str | None = None) -> list[discord.SelectOption]:
    return [
        discord.SelectOption(label=adapter.name, value=adapter.key, default=adapter.key == selected)
        for adapter in adapters
    ]
