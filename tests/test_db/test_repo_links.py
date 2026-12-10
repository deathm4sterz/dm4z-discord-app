from __future__ import annotations

import sqlite3

import pytest

from dm4z_bot.core.models import Link, LinkStatus, MatchFilter, MatchPostMode, Player, Watcher
from dm4z_bot.db.repos.guilds import GuildRepo
from dm4z_bot.db.repos.links import LinkRepo
from dm4z_bot.db.repos.players import PlayerRepo
from tests.support.clock import FakeClock

GUILD = 1
OTHER_GUILD = 2


@pytest.fixture
async def player(players: PlayerRepo, guilds: GuildRepo) -> Player:
    await guilds.ensure(GUILD)
    await guilds.ensure(OTHER_GUILD)
    return await players.upsert("aoe2", "1001", "rookfall")


@pytest.fixture
async def link(links: LinkRepo, player: Player) -> Link:
    return await links.create_link(100, "aoe2", player.id)


async def test_create_and_read_links(links: LinkRepo, players: PlayerRepo, player: Player, clock: FakeClock) -> None:
    created = await links.create_link(100, "aoe2", player.id)
    assert created == Link(id=created.id, user_id=100, game="aoe2", player_id=player.id, created_at=clock.now())
    assert await links.get_link(100, "aoe2") == created
    assert await links.get_link(100, "cs2") is None
    assert await links.get_link(200, "aoe2") is None

    cs2_player = await players.upsert("cs2", "76561190000000001", "rookfall")
    cs2_link = await links.create_link(100, "cs2", cs2_player.id)
    assert await links.links_for_user(100) == [created, cs2_link]
    assert await links.links_for_user(200) == []


async def test_one_link_per_person_and_game(links: LinkRepo, players: PlayerRepo, link: Link) -> None:
    other = await players.upsert("aoe2", "2002", "tallpine")
    with pytest.raises(sqlite3.IntegrityError):
        await links.create_link(link.user_id, "aoe2", other.id)


async def test_claims_lists_everyone_linked_to_an_account(links: LinkRepo, player: Player, link: Link) -> None:
    second = await links.create_link(200, "aoe2", player.id)
    assert await links.claims(player.id) == [link, second]
    assert await links.claims(999) == []


async def test_delete_link_removes_its_server_links(links: LinkRepo, link: Link) -> None:
    await links.request(link.id, GUILD, status=LinkStatus.ACTIVE, match_posts=True)
    assert await links.delete_link(link.id) is True
    assert await links.delete_link(link.id) is False
    assert await links.get_guild_link(link.id, GUILD) is None
    assert await links.for_guild(GUILD) == []


async def test_request_creates_a_server_link(links: LinkRepo, link: Link, clock: FakeClock) -> None:
    assert await links.get_guild_link(link.id, GUILD) is None
    requested = await links.request(link.id, GUILD, status=LinkStatus.PENDING, match_posts=True)

    assert requested.status is LinkStatus.PENDING
    assert requested.match_posts is True
    assert requested.requested_at == clock.now()
    assert (requested.reviewed_by, requested.reviewed_at, requested.deny_reason) == (None, None, None)
    assert (requested.mod_channel_id, requested.mod_message_id, requested.reminded_at) == (None, None, None)
    assert await links.get_guild_link(link.id, GUILD) == requested


async def test_decide_only_works_once(links: LinkRepo, link: Link, clock: FakeClock) -> None:
    requested = await links.request(link.id, GUILD, status=LinkStatus.PENDING, match_posts=False)
    clock.advance(hours=2)

    assert await links.decide(requested.id, status=LinkStatus.ACTIVE, reviewed_by=9) is True
    assert await links.decide(requested.id, status=LinkStatus.DENIED, reviewed_by=8, reason="late") is False

    decided = await links.get_guild_link(link.id, GUILD)
    assert decided is not None
    assert decided.status is LinkStatus.ACTIVE
    assert (decided.reviewed_by, decided.reviewed_at, decided.deny_reason) == (9, clock.now(), None)


async def test_asking_again_after_a_denial_resets_the_request(
    links: LinkRepo, link: Link, clock: FakeClock
) -> None:
    first = await links.request(link.id, GUILD, status=LinkStatus.PENDING, match_posts=False)
    await links.set_mod_message(first.id, 55, 9001)
    await links.decide(first.id, status=LinkStatus.DENIED, reviewed_by=9, reason="not your account")
    denied = await links.get_guild_link(link.id, GUILD)
    assert denied is not None
    assert (denied.status, denied.deny_reason, denied.mod_message_id) == (
        LinkStatus.DENIED, "not your account", 9001,
    )

    clock.advance(days=1)
    again = await links.request(link.id, GUILD, status=LinkStatus.PENDING, match_posts=True)
    assert again.id == first.id
    assert again.status is LinkStatus.PENDING
    assert again.match_posts is True
    assert again.requested_at == clock.now()
    assert (again.reviewed_by, again.reviewed_at, again.deny_reason) == (None, None, None)
    assert (again.mod_channel_id, again.mod_message_id) == (None, None)


async def test_match_post_switch_and_moderator_lock(links: LinkRepo, link: Link) -> None:
    server_link = await links.request(link.id, GUILD, status=LinkStatus.ACTIVE, match_posts=False)

    assert await links.set_match_posts(server_link.id, True) is True
    await links.lock_match_posts(server_link.id, 9)
    locked = await links.get_guild_link(link.id, GUILD)
    assert locked is not None
    assert (locked.match_posts, locked.match_posts_locked_by) == (False, 9)

    # The member cannot switch posts back on, but switching off still succeeds.
    assert await links.set_match_posts(server_link.id, True) is False
    assert await links.set_match_posts(server_link.id, False) is True

    # Asking again in this server does not get around the lock.
    again = await links.request(link.id, GUILD, status=LinkStatus.ACTIVE, match_posts=True)
    assert (again.match_posts, again.match_posts_locked_by) == (False, 9)

    await links.lock_match_posts(server_link.id, None)
    unlocked = await links.get_guild_link(link.id, GUILD)
    assert unlocked is not None
    assert (unlocked.match_posts, unlocked.match_posts_locked_by) == (False, None)
    assert await links.set_match_posts(server_link.id, True) is True


async def test_details_and_mod_message_lookup(links: LinkRepo, link: Link, player: Player) -> None:
    server_link = await links.request(link.id, GUILD, status=LinkStatus.PENDING, match_posts=False)
    await links.set_mod_message(server_link.id, 55, 9001)

    details = await links.details(server_link.id)
    assert details is not None
    assert details.link == link
    assert details.player == player
    assert details.guild_link.id == server_link.id
    assert (details.guild_link.mod_channel_id, details.guild_link.mod_message_id) == (55, 9001)

    assert await links.find_by_mod_message(9001) == details
    assert await links.find_by_mod_message(1234) is None
    assert await links.details(999) is None

    await links.set_mod_message(server_link.id, None, None)
    assert await links.find_by_mod_message(9001) is None


async def test_for_guild_filters_and_orders_by_request_time(
    links: LinkRepo, players: PlayerRepo, link: Link, clock: FakeClock
) -> None:
    cs2_player = await players.upsert("cs2", "76561190000000001", "rookfall")
    cs2_link = await links.create_link(100, "cs2", cs2_player.id)
    other_player = await players.upsert("aoe2", "2002", "tallpine")
    other_link = await links.create_link(200, "aoe2", other_player.id)

    await links.request(other_link.id, GUILD, status=LinkStatus.PENDING, match_posts=False)
    clock.advance(minutes=1)
    await links.request(link.id, GUILD, status=LinkStatus.ACTIVE, match_posts=False)
    clock.advance(minutes=1)
    await links.request(cs2_link.id, GUILD, status=LinkStatus.PENDING, match_posts=False)
    await links.request(link.id, OTHER_GUILD, status=LinkStatus.ACTIVE, match_posts=False)

    def names(rows: list) -> list[tuple[str, str]]:
        return [(row.link.game, row.player.name) for row in rows]

    assert names(await links.for_guild(GUILD)) == [("aoe2", "tallpine"), ("aoe2", "rookfall"), ("cs2", "rookfall")]
    assert names(await links.for_guild(GUILD, game="aoe2")) == [("aoe2", "tallpine"), ("aoe2", "rookfall")]
    assert names(await links.for_guild(GUILD, status=LinkStatus.PENDING)) == [
        ("aoe2", "tallpine"), ("cs2", "rookfall"),
    ]
    assert names(await links.for_guild(GUILD, game="cs2", status=LinkStatus.ACTIVE)) == []
    assert names(await links.for_guild(OTHER_GUILD)) == [("aoe2", "rookfall")]


async def test_for_member_and_claims_in_guild(links: LinkRepo, link: Link, player: Player) -> None:
    await links.request(link.id, GUILD, status=LinkStatus.ACTIVE, match_posts=False)
    rival = await links.create_link(200, "aoe2", player.id)
    await links.request(rival.id, GUILD, status=LinkStatus.PENDING, match_posts=False)
    await links.request(rival.id, OTHER_GUILD, status=LinkStatus.PENDING, match_posts=False)

    assert [row.link.user_id for row in await links.for_member(GUILD, 100)] == [100]
    assert await links.for_member(OTHER_GUILD, 100) == []

    claims = await links.claims_in_guild(player.id, GUILD)
    assert [(row.link.user_id, row.guild_link.status) for row in claims] == [
        (100, LinkStatus.ACTIVE), (200, LinkStatus.PENDING),
    ]
    assert [row.link.user_id for row in await links.claims_in_guild(player.id, OTHER_GUILD)] == [200]


async def test_delete_guild_link_and_remove_member(
    links: LinkRepo, players: PlayerRepo, link: Link
) -> None:
    cs2_player = await players.upsert("cs2", "76561190000000001", "rookfall")
    cs2_link = await links.create_link(100, "cs2", cs2_player.id)
    here = await links.request(link.id, GUILD, status=LinkStatus.ACTIVE, match_posts=False)
    await links.request(cs2_link.id, GUILD, status=LinkStatus.ACTIVE, match_posts=False)
    await links.request(link.id, OTHER_GUILD, status=LinkStatus.ACTIVE, match_posts=False)

    assert await links.delete_guild_link(here.id) is True
    assert await links.delete_guild_link(here.id) is False

    await links.request(link.id, GUILD, status=LinkStatus.ACTIVE, match_posts=False)
    assert await links.remove_member(GUILD, 100) == 2
    assert await links.remove_member(GUILD, 100) == 0
    # The links themselves and their use in the other server are untouched.
    assert len(await links.links_for_user(100)) == 2
    assert len(await links.for_guild(OTHER_GUILD)) == 1


# -- match posts ----------------------------------------------------------------------


async def _watching(
    links: LinkRepo, guilds: GuildRepo, link: Link, guild_id: int, channel_id: int, *, posts: bool = True
) -> None:
    await guilds.enable_game(guild_id, "aoe2", channel_id)
    await links.request(link.id, guild_id, status=LinkStatus.ACTIVE, match_posts=posts)


async def test_watchers_lists_each_server_that_wants_the_match(
    links: LinkRepo, guilds: GuildRepo, players: PlayerRepo, link: Link
) -> None:
    other = await links.create_link(200, "aoe2", (await players.upsert("aoe2", "2002", "tallpine")).id)
    await _watching(links, guilds, link, GUILD, 700)
    await _watching(links, guilds, other, GUILD, 700)
    await _watching(links, guilds, link, OTHER_GUILD, 800)
    await guilds.set_match_policy(OTHER_GUILD, "aoe2", MatchPostMode.MEMBER_ON, MatchFilter.RANKED)

    assert await links.watched_accounts("aoe2") == ("1001", "2002")
    assert await links.watched_accounts("cs2") == ()
    assert await links.watchers("aoe2", []) == []
    assert await links.watchers("aoe2", ["1001", "2002", "4004"]) == [
        Watcher(GUILD, 100, "1001", 700, MatchFilter.ALL),
        Watcher(GUILD, 200, "2002", 700, MatchFilter.ALL),
        Watcher(OTHER_GUILD, 100, "1001", 800, MatchFilter.RANKED),
    ]
    assert await links.watchers("aoe2", ["2002"]) == [Watcher(GUILD, 200, "2002", 700, MatchFilter.ALL)]


async def test_nobody_is_watched_without_every_condition(links: LinkRepo, guilds: GuildRepo, link: Link) -> None:
    async def watched() -> tuple[str, ...]:
        found = await links.watched_accounts("aoe2")
        assert [watcher.account_id for watcher in await links.watchers("aoe2", ["1001"])] == list(found)
        return found

    await _watching(links, guilds, link, GUILD, 700, posts=False)
    guild_link = await links.get_guild_link(link.id, GUILD)
    assert guild_link is not None
    assert await watched() == ()  # the member has match posts off

    await links.set_match_posts(guild_link.id, True)
    assert await watched() == ("1001",)

    await guilds.set_match_policy(GUILD, "aoe2", MatchPostMode.OFF, MatchFilter.ALL)
    assert await watched() == ()  # the server switched match posts off
    await guilds.set_match_policy(GUILD, "aoe2", MatchPostMode.MEMBER_OFF, MatchFilter.ALL)

    await guilds.disable_game(GUILD, "aoe2")
    assert await watched() == ()  # the game is off
    await guilds.enable_game(GUILD, "aoe2", 700)

    await guilds.set_active(GUILD, False)
    assert await watched() == ()  # the bot left the server
    await guilds.set_active(GUILD, True)

    await links.request(link.id, OTHER_GUILD, status=LinkStatus.PENDING, match_posts=True)
    await guilds.enable_game(OTHER_GUILD, "aoe2", 800)
    assert [watcher.guild_id for watcher in await links.watchers("aoe2", ["1001"])] == [GUILD]  # not approved there
