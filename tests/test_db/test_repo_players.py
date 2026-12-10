from __future__ import annotations

from dm4z_bot.core.models import LinkStatus
from dm4z_bot.db.database import Database
from dm4z_bot.db.repos.guilds import GuildRepo
from dm4z_bot.db.repos.links import LinkRepo
from dm4z_bot.db.repos.players import PlayerRepo
from tests.support.clock import FakeClock


async def test_upsert_creates_then_renames(players: PlayerRepo) -> None:
    created = await players.upsert("aoe2", "1001", "rookfall")
    assert (created.game, created.account_id, created.name) == ("aoe2", "1001", "rookfall")
    assert (created.fetched_at, created.checked_at, created.fetch_failures) == (None, None, 0)

    renamed = await players.upsert("aoe2", "1001", "rookfall_v2")
    assert renamed.id == created.id
    assert renamed.name == "rookfall_v2"

    other_game = await players.upsert("cs2", "1001", "rookfall")
    assert other_game.id != created.id


async def test_lookups(players: PlayerRepo) -> None:
    created = await players.upsert("aoe2", "1001", "rookfall")
    assert await players.get(created.id) == created
    assert await players.get_by_account("aoe2", "1001") == created
    assert await players.get(999) is None
    assert await players.get_by_account("aoe2", "9999") is None


async def test_profile_round_trip(players: PlayerRepo, clock: FakeClock) -> None:
    player = await players.upsert("aoe2", "1001", "rookfall")
    assert await players.get_profile(player.id) is None
    assert await players.get_profile(999) is None

    await players.record_failure(player.id)
    clock.advance(minutes=5)
    await players.save_profile(player.id, {"name": "rookfall_v2", "leaderboards": []}, "rookfall_v2")

    stored = await players.get_profile(player.id)
    assert stored is not None
    assert stored.raw == {"name": "rookfall_v2", "leaderboards": []}
    assert stored.fetched_at == clock.now()

    refreshed = await players.get(player.id)
    assert refreshed is not None
    assert refreshed.name == "rookfall_v2"
    assert refreshed.fetch_failures == 0
    assert refreshed.fetched_at == refreshed.checked_at == clock.now()


async def test_record_failure_counts_and_marks_the_attempt(players: PlayerRepo, clock: FakeClock) -> None:
    player = await players.upsert("aoe2", "1001", "rookfall")
    await players.record_failure(player.id)
    clock.advance(minutes=30)
    await players.record_failure(player.id)

    failed = await players.get(player.id)
    assert failed is not None
    assert failed.fetch_failures == 2
    assert failed.checked_at == clock.now()
    assert failed.fetched_at is None


async def _link_player(
    links: LinkRepo, player_id: int, *, user_id: int, guild_id: int, status: LinkStatus
) -> None:
    link = await links.create_link(user_id, "aoe2", player_id)
    await links.request(link.id, guild_id, status=status, match_posts=False)


async def test_due_for_refresh_only_returns_watched_players(
    db: Database, players: PlayerRepo, links: LinkRepo, guilds: GuildRepo, clock: FakeClock
) -> None:
    await guilds.ensure(1)
    await guilds.ensure(2)
    await guilds.set_active(2, False)

    active = await players.upsert("aoe2", "1", "active link")
    pending = await players.upsert("aoe2", "2", "pending link")
    left_server = await players.upsert("aoe2", "3", "link in a server the bot left")
    followed = await players.upsert("aoe2", "4", "followed")
    followed_left = await players.upsert("aoe2", "5", "followed in a server the bot left")
    await players.upsert("aoe2", "6", "nobody cares")

    await _link_player(links, active.id, user_id=101, guild_id=1, status=LinkStatus.ACTIVE)
    await _link_player(links, pending.id, user_id=102, guild_id=1, status=LinkStatus.PENDING)
    await _link_player(links, left_server.id, user_id=103, guild_id=2, status=LinkStatus.ACTIVE)
    follow = "INSERT INTO follows (guild_id, player_id, added_by, created_at) VALUES (?, ?, 9, 'now')"
    await db.execute(follow, (1, followed.id))
    await db.execute(follow, (2, followed_left.id))

    due = await players.due_for_refresh(clock.now(), limit=10, games=("aoe2", "cs2"))
    assert [player.name for player in due] == ["active link", "followed"]

    # Only games the bot can currently fetch are due.
    assert await players.due_for_refresh(clock.now(), limit=10, games=("cs2",)) == []
    assert await players.due_for_refresh(clock.now(), limit=10, games=()) == []


async def test_due_for_refresh_orders_by_last_check_and_honours_the_limit(
    players: PlayerRepo, links: LinkRepo, guilds: GuildRepo, clock: FakeClock
) -> None:
    await guilds.ensure(1)
    never = await players.upsert("aoe2", "1", "never checked")
    stale = await players.upsert("aoe2", "2", "checked long ago")
    failing = await players.upsert("aoe2", "3", "failed a while ago")
    fresh = await players.upsert("aoe2", "4", "just checked")
    for index, player in enumerate((never, stale, failing, fresh)):
        await _link_player(links, player.id, user_id=100 + index, guild_id=1, status=LinkStatus.ACTIVE)

    await players.save_profile(stale.id, {}, stale.name)
    clock.advance(minutes=20)
    await players.record_failure(failing.id)
    clock.advance(minutes=20)
    await players.save_profile(fresh.id, {}, fresh.name)

    cutoff = clock.now()  # "just checked" was checked at this instant, so it is not due
    due = await players.due_for_refresh(cutoff, limit=10, games=("aoe2",))
    assert [player.name for player in due] == ["never checked", "checked long ago", "failed a while ago"]

    assert [player.name for player in await players.due_for_refresh(cutoff, limit=2, games=("aoe2",))] == [
        "never checked", "checked long ago",
    ]


async def test_ids_by_account_maps_known_accounts(players: PlayerRepo) -> None:
    one = await players.upsert("aoe2", "1001", "rookfall")
    two = await players.upsert("aoe2", "2002", "tallpine")
    await players.upsert("cs2", "1001", "same id, other game")

    assert await players.ids_by_account("aoe2", []) == {}
    assert await players.ids_by_account("aoe2", ["1001", "2002", "4004"]) == {"1001": one.id, "2002": two.id}
