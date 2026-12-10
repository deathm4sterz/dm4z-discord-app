from __future__ import annotations

from dataclasses import dataclass

from dm4z_bot.core.models import LinkStatus, StoredProfile
from dm4z_bot.db.repos.guilds import GuildRepo
from dm4z_bot.db.repos.links import LinkRepo
from dm4z_bot.db.repos.players import PlayerRepo
from dm4z_bot.games.base import GameAdapter, Mode, ModeRating, SchemaError


@dataclass(frozen=True)
class Standing:
    user_id: int
    name: str
    profile_url: str
    rating: int
    wins: int | None
    losses: int | None


@dataclass(frozen=True)
class Leaderboard:
    adapter: GameAdapter
    mode: Mode
    standings: tuple[Standing, ...]  # best first
    unrated: int  # linked members without a rating in this mode


class LeaderboardService:
    """Ranks a server's linked members from the profiles the bot has stored.

    Nothing is fetched here: the stats refresh keeps the stored profiles current.
    """

    def __init__(self, guilds: GuildRepo, links: LinkRepo, players: PlayerRepo) -> None:
        self._guilds = guilds
        self._links = links
        self._players = players

    async def build(self, guild_id: int, adapter: GameAdapter, mode: str | None = None) -> Leaderboard:
        """Rank the server's active links for a game. An unknown mode falls back to the server's or game's default."""
        settings = await self._guilds.get_game(guild_id, adapter.key)
        modes = {offered.key: offered for offered in adapter.modes}
        preferred = (mode, settings.leaderboard_mode if settings is not None else None, adapter.default_mode)
        chosen = next(modes[key] for key in preferred if key in modes)

        rows = await self._links.for_guild(guild_id, game=adapter.key, status=LinkStatus.ACTIVE)
        profiles = await self._players.profiles_for([row.player.id for row in rows])
        standings: list[Standing] = []
        for row in rows:
            rating = _rating(adapter, profiles.get(row.player.id), chosen.key)
            if rating is None or rating.rating is None:
                continue
            standings.append(
                Standing(
                    user_id=row.link.user_id,
                    name=row.player.name,
                    profile_url=adapter.profile_url(row.player.account_id),
                    rating=rating.rating,
                    wins=rating.wins,
                    losses=rating.losses,
                )
            )
        standings.sort(key=lambda standing: (-standing.rating, standing.name.lower(), standing.user_id))
        return Leaderboard(adapter, chosen, tuple(standings), unrated=len(rows) - len(standings))


def _rating(adapter: GameAdapter, stored: StoredProfile | None, mode: str) -> ModeRating | None:
    if stored is None:
        return None
    try:
        return adapter.parse_profile(stored.raw).rating_for(mode)
    except SchemaError:
        return None
