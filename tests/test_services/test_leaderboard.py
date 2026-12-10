from __future__ import annotations

import pytest

from dm4z_bot.core.models import LinkStatus
from dm4z_bot.db.database import Database
from dm4z_bot.db.repos.guilds import GuildRepo
from dm4z_bot.db.repos.links import LinkRepo
from dm4z_bot.db.repos.players import PlayerRepo
from dm4z_bot.services.leaderboard import LeaderboardService
from tests.support.fakes import FakeGame

GUILD, OTHER_GUILD = 1, 2


@pytest.fixture
def leaderboard(guilds: GuildRepo, links: LinkRepo, players: PlayerRepo) -> LeaderboardService:
    return LeaderboardService(guilds, links, players)


@pytest.fixture
async def member(guilds: GuildRepo, links: LinkRepo, players: PlayerRepo, aoe2: FakeGame):
    """Link a member whose stored profile has the given solo rating."""

    async def add(
        user_id: int, name: str, rating: int | None, *, guild: int = GUILD,
        status: LinkStatus = LinkStatus.ACTIVE, stored: bool = True, wins: int | None = 10,
    ) -> None:
        await guilds.enable_game(guild, "aoe2", 70)
        player = await players.upsert("aoe2", str(user_id), name)
        if stored:
            raw = {"id": str(user_id), "name": name, "rating": rating, "wins": wins, "losses": 5}
            await players.save_profile(player.id, raw, name)
        link = await links.create_link(user_id, "aoe2", player.id)
        await links.request(link.id, guild, status=status, match_posts=False)

    return add


async def test_members_are_ranked_by_rating(leaderboard: LeaderboardService, member, aoe2: FakeGame) -> None:
    await member(100, "rookfall", 1432)
    await member(200, "tallpine", 1610)
    await member(300, "Emberwake", 1432, wins=None)

    board = await leaderboard.build(GUILD, aoe2)

    assert (board.adapter, board.mode.key, board.unrated) == (aoe2, "solo", 0)
    assert [(row.user_id, row.name, row.rating) for row in board.standings] == [
        (200, "tallpine", 1610), (300, "Emberwake", 1432), (100, "rookfall", 1432),
    ]
    assert (board.standings[0].wins, board.standings[0].losses) == (10, 5)
    assert board.standings[1].wins is None
    assert board.standings[0].profile_url == "https://aoe2.example/players/200"


async def test_only_active_links_of_this_server_with_a_rating_count(
    leaderboard: LeaderboardService, member, players: PlayerRepo, db: Database, aoe2: FakeGame,
) -> None:
    await member(100, "rookfall", 1432)
    await member(200, "unrated", None)
    await member(300, "never fetched", 1500, stored=False)
    await member(400, "pending", 1700, status=LinkStatus.PENDING)
    await member(500, "elsewhere", 1800, guild=OTHER_GUILD)
    await member(600, "unreadable", 1900)
    await db.execute("UPDATE players SET profile_json = '{}' WHERE account_id = '600'")

    board = await leaderboard.build(GUILD, aoe2)

    assert [row.name for row in board.standings] == ["rookfall"]
    assert board.unrated == 3
    assert await players.profiles_for([]) == {}


async def test_an_empty_server_has_an_empty_board(leaderboard: LeaderboardService, aoe2: FakeGame) -> None:
    board = await leaderboard.build(GUILD, aoe2)
    assert (board.standings, board.unrated, board.mode.key) == ((), 0, "solo")


async def test_the_mode_is_the_asked_one_then_the_servers_then_the_games(
    leaderboard: LeaderboardService, member, db: Database, aoe2: FakeGame,
) -> None:
    await member(100, "rookfall", 1432)

    assert (await leaderboard.build(GUILD, aoe2, "team")).mode.key == "team"
    assert (await leaderboard.build(GUILD, aoe2, "chess")).mode.key == "solo"

    await db.execute("UPDATE guild_games SET leaderboard_mode = 'team' WHERE guild_id = ?", (GUILD,))
    board = await leaderboard.build(GUILD, aoe2)
    assert (board.mode.key, board.standings, board.unrated) == ("team", (), 1)  # nobody has a team rating
    assert (await leaderboard.build(GUILD, aoe2, "solo")).mode.key == "solo"
