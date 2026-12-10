from __future__ import annotations

from datetime import UTC, datetime

from dm4z_bot.core.models import MatchPost, MatchStatus, PostState
from dm4z_bot.db.database import Database
from dm4z_bot.db.repos.guilds import GuildRepo
from dm4z_bot.db.repos.matches import MatchRepo
from dm4z_bot.db.repos.players import PlayerRepo
from tests.support.clock import FakeClock

STARTED = datetime(2026, 1, 1, 11, 30, tzinfo=UTC)
FINISHED = datetime(2026, 1, 1, 12, 5, tzinfo=UTC)


async def test_open_creates_a_live_match_once(matches: MatchRepo, clock: FakeClock) -> None:
    record, created = await matches.open("aoe2", "500", {"map": "Arabia"}, STARTED)
    assert created is True
    assert (record.game, record.external_id, record.status) == ("aoe2", "500", MatchStatus.LIVE)
    assert (record.started_at, record.finished_at, record.raw) == (STARTED, None, {"map": "Arabia"})
    assert record.created_at == clock.now()

    again, created_again = await matches.open("aoe2", "500", {"map": "Changed"}, None)
    assert created_again is False
    assert again == record

    other_game, created_other = await matches.open("cs2", "500", {}, None)
    assert created_other is True
    assert (other_game.id != record.id, other_game.started_at) == (True, None)


async def test_get_and_live(matches: MatchRepo) -> None:
    assert await matches.get("aoe2", "500") is None
    first, _ = await matches.open("aoe2", "500", {}, STARTED)
    second, _ = await matches.open("aoe2", "501", {}, STARTED)
    await matches.open("cs2", "900", {}, STARTED)

    assert await matches.get("aoe2", "500") == first
    assert [record.id for record in await matches.live("aoe2")] == [first.id, second.id]

    await matches.close_unresolved(first.id)
    assert [record.id for record in await matches.live("aoe2")] == [second.id]


async def test_finish_stores_the_result_and_works_once(matches: MatchRepo) -> None:
    record, _ = await matches.open("aoe2", "500", {"map": "Arabia"}, STARTED)

    assert await matches.finish(record.id, {"map": "Arabia", "won": True}, FINISHED) is True
    assert await matches.finish(record.id, {"other": 1}, FINISHED) is False
    assert await matches.close_unresolved(record.id) is False

    stored = await matches.get("aoe2", "500")
    assert stored is not None
    assert (stored.status, stored.finished_at) == (MatchStatus.FINISHED, FINISHED)
    assert stored.raw == {"map": "Arabia", "won": True}


async def test_close_unresolved_keeps_the_start_record(matches: MatchRepo) -> None:
    record, _ = await matches.open("aoe2", "500", {"map": "Arabia"}, STARTED)

    assert await matches.close_unresolved(record.id) is True
    assert await matches.finish(record.id, {}, FINISHED) is False

    stored = await matches.get("aoe2", "500")
    assert stored is not None
    assert (stored.status, stored.finished_at, stored.raw) == (MatchStatus.UNRESOLVED, None, {"map": "Arabia"})


async def test_record_players_writes_and_updates(matches: MatchRepo, players: PlayerRepo, db: Database) -> None:
    record, _ = await matches.open("aoe2", "500", {}, STARTED)
    one = await players.upsert("aoe2", "1001", "rookfall")
    two = await players.upsert("aoe2", "2002", "tallpine")

    await matches.record_players(record.id, [(one.id, 1, None), (two.id, 2, None)])
    await matches.record_players(record.id, [(one.id, 1, True), (two.id, 2, False)])

    rows = await db.fetch_all("SELECT player_id, team, won FROM match_players ORDER BY player_id")
    assert rows == [
        {"player_id": one.id, "team": 1, "won": 1},
        {"player_id": two.id, "team": 2, "won": 0},
    ]


async def test_a_post_is_claimed_once_per_server(matches: MatchRepo, guilds: GuildRepo) -> None:
    await guilds.ensure(1)
    await guilds.ensure(2)
    record, _ = await matches.open("aoe2", "500", {}, STARTED)

    assert await matches.claim_post(record.id, 1, 700) is True
    assert await matches.claim_post(record.id, 1, 700) is False
    assert await matches.claim_post(record.id, 2, 800) is True
    assert await matches.posts(record.id) == [
        MatchPost(record.id, 1, 700, None, PostState.SENDING),
        MatchPost(record.id, 2, 800, None, PostState.SENDING),
    ]

    await matches.post_sent(record.id, 1, 9001)
    assert await matches.claim_post(record.id, 1, 700) is False
    assert (await matches.posts(record.id))[0] == MatchPost(record.id, 1, 700, 9001, PostState.LIVE)


async def test_a_failed_post_can_be_claimed_again_unless_it_was_sent(matches: MatchRepo, guilds: GuildRepo) -> None:
    await guilds.ensure(1)
    await guilds.ensure(2)
    record, _ = await matches.open("aoe2", "500", {}, STARTED)

    await matches.claim_post(record.id, 1, 700)
    await matches.set_post_state(record.id, 1, PostState.FAILED)
    assert await matches.claim_post(record.id, 1, 701) is True
    assert (await matches.posts(record.id))[0] == MatchPost(record.id, 1, 701, None, PostState.SENDING)

    # A post that exists but could not be edited is never sent a second time.
    await matches.claim_post(record.id, 2, 800)
    await matches.post_sent(record.id, 2, 9002)
    await matches.set_post_state(record.id, 2, PostState.FAILED)
    assert await matches.claim_post(record.id, 2, 800) is False


async def test_fail_unsent_gives_up_on_claimed_posts(matches: MatchRepo, guilds: GuildRepo) -> None:
    await guilds.ensure(1)
    await guilds.ensure(2)
    record, _ = await matches.open("aoe2", "500", {}, STARTED)
    await matches.claim_post(record.id, 1, 700)
    await matches.claim_post(record.id, 2, 800)
    await matches.post_sent(record.id, 2, 9002)

    assert await matches.fail_unsent() == 1
    assert [post.state for post in await matches.posts(record.id)] == [PostState.FAILED, PostState.LIVE]
    assert await matches.fail_unsent() == 0
