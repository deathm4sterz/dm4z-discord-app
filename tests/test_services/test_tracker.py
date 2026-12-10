from __future__ import annotations

import asyncio
from datetime import UTC, datetime

import pytest

from dm4z_bot.core.models import LinkStatus, MatchFilter, MatchPostMode, MatchStatus, PostState
from dm4z_bot.db.database import Database
from dm4z_bot.db.repos.guilds import GuildRepo
from dm4z_bot.db.repos.links import LinkRepo
from dm4z_bot.db.repos.matches import MatchRepo
from dm4z_bot.db.repos.players import PlayerRepo
from dm4z_bot.games.http import UpstreamUnavailable
from dm4z_bot.games.registry import GameRegistry
from dm4z_bot.services.health import Health
from dm4z_bot.services.messenger import MessageRef
from dm4z_bot.services.tracker import KeyedLocks, MatchTracker
from tests.support.clock import FakeClock
from tests.support.fakes import FakeGame, FakeMessenger, match_raw

GUILD, OTHER_GUILD = 1, 2
CHANNEL, OTHER_CHANNEL = 70, 80
USER, FRIEND = 100, 200

LIVE = match_raw("500", ["1001", "2002"], ["3003"])
OVER = match_raw("500", ["1001", "2002"], ["3003"], finished="2026-01-01T12:10:00", winner=1)


class Roster:
    """Sets up servers and members whose matches are posted."""

    def __init__(self, guilds: GuildRepo, links: LinkRepo, players: PlayerRepo) -> None:
        self.guilds = guilds
        self.links = links
        self.players = players

    async def add(
        self, account_id: str = "1001", *, user: int = USER, guild: int = GUILD, channel: int = CHANNEL,
        posts: bool = True,
    ) -> int:
        """Link a member to an account in a server. Returns the server link's ID."""
        await self.guilds.enable_game(guild, "aoe2", channel)
        player = await self.players.upsert("aoe2", account_id, f"player {account_id}")
        link = await self.links.get_link(user, "aoe2") or await self.links.create_link(user, "aoe2", player.id)
        return (await self.links.request(link.id, guild, status=LinkStatus.ACTIVE, match_posts=posts)).id


@pytest.fixture
def roster(guilds: GuildRepo, links: LinkRepo, players: PlayerRepo) -> Roster:
    return Roster(guilds, links, players)


async def states(matches: MatchRepo, match_id: str = "500") -> dict[int, PostState]:
    record = await matches.get("aoe2", match_id)
    assert record is not None
    return {post.guild_id: post.state for post in await matches.posts(record.id)}


async def status(matches: MatchRepo, match_id: str = "500") -> MatchStatus:
    record = await matches.get("aoe2", match_id)
    assert record is not None
    return record.status


# -- a match starts -------------------------------------------------------------------


async def test_a_match_is_posted_once_in_each_server_that_wants_it(
    tracker: MatchTracker, roster: Roster, matches: MatchRepo, messenger: FakeMessenger
) -> None:
    await roster.add("1001", user=USER)
    await roster.add("2002", user=FRIEND)
    await roster.add("1001", user=USER, guild=OTHER_GUILD, channel=OTHER_CHANNEL)
    messenger.app_emojis["flag"] = "🏳️"

    await tracker.started("aoe2", LIVE)

    assert [channel for channel, _ in messenger.match_posts] == [CHANNEL, OTHER_CHANNEL]
    here, there = (message for _, message in messenger.match_posts)
    assert here.embed.title == "Match 500 (live)"
    assert here.embed.description == "player 1001 <@100>\nplayer 2002 <@200>\nplayer 3003"
    assert there.embed.description == "player 1001 <@100>\nplayer 2002\nplayer 3003"

    record = await matches.get("aoe2", "500")
    assert record is not None
    assert (record.status, record.raw) == (MatchStatus.LIVE, LIVE)
    assert record.started_at == datetime(2026, 1, 1, 11, 30, tzinfo=UTC)
    posts = await matches.posts(record.id)
    assert [(post.guild_id, post.channel_id, post.state) for post in posts] == [
        (GUILD, CHANNEL, PostState.LIVE),
        (OTHER_GUILD, OTHER_CHANNEL, PostState.LIVE),
    ]
    assert all(post.message_id for post in posts)


async def test_a_match_reported_again_is_not_posted_again(
    tracker: MatchTracker, roster: Roster, messenger: FakeMessenger
) -> None:
    await roster.add()

    await tracker.started("aoe2", LIVE)
    await tracker.started("aoe2", LIVE)
    assert len(messenger.match_posts) == 1

    # A server whose member switches match posts on during the match gets its post on the next report.
    await roster.add("2002", user=FRIEND, guild=OTHER_GUILD, channel=OTHER_CHANNEL)
    await tracker.started("aoe2", LIVE)
    assert [channel for channel, _ in messenger.match_posts] == [CHANNEL, OTHER_CHANNEL]


async def test_two_reports_at_the_same_moment_make_one_post(
    tracker: MatchTracker, roster: Roster, messenger: FakeMessenger
) -> None:
    await roster.add()

    await asyncio.gather(tracker.started("aoe2", LIVE), tracker.started("aoe2", LIVE))

    assert len(messenger.match_posts) == 1


async def test_reports_that_lead_to_no_post(
    tracker: MatchTracker, roster: Roster, matches: MatchRepo, messenger: FakeMessenger, health: Health
) -> None:
    await tracker.started("aoe2", LIVE)  # nobody here plays in it
    assert await matches.get("aoe2", "500") is None

    await roster.add()
    await tracker.started("aoe2", {"players": []})  # unreadable
    assert health.failures_last_hour("aoe2") == 1
    await tracker.started("aoe2", OVER)  # already over
    await tracker.started("cs2", LIVE)  # a game without match data
    await tracker.started("chess", LIVE)  # a game this bot does not know

    assert messenger.match_posts == []
    assert await matches.live("aoe2") == []


async def test_the_server_filter_decides_which_matches_are_posted(
    tracker: MatchTracker, roster: Roster, guilds: GuildRepo, links: LinkRepo, messenger: FakeMessenger
) -> None:
    await roster.add("1001", user=USER)
    await roster.add("1001", user=USER, guild=OTHER_GUILD, channel=OTHER_CHANNEL)
    await guilds.set_match_policy(GUILD, "aoe2", MatchPostMode.MEMBER_ON, MatchFilter.RANKED)
    await guilds.set_match_policy(OTHER_GUILD, "aoe2", MatchPostMode.MEMBER_ON, MatchFilter.SHARED)

    await tracker.started("aoe2", match_raw("501", ["1001"], ["3003"], ranked=False))
    assert messenger.match_posts == []

    await tracker.started("aoe2", match_raw("502", ["1001"], ["3003"]))
    assert [channel for channel, _ in messenger.match_posts] == [CHANNEL]

    # Two people linked to one account are still one player in the match.
    twin = await links.create_link(300, "aoe2", (await links.get_link(USER, "aoe2")).player_id)
    await links.request(twin.id, OTHER_GUILD, status=LinkStatus.ACTIVE, match_posts=True)
    await tracker.started("aoe2", match_raw("503", ["1001"], ["3003"], ranked=False))
    assert len(messenger.match_posts) == 1

    await roster.add("2002", user=FRIEND, guild=OTHER_GUILD, channel=OTHER_CHANNEL)
    await tracker.started("aoe2", match_raw("504", ["1001"], ["2002"], ranked=False))
    assert [channel for channel, _ in messenger.match_posts] == [CHANNEL, OTHER_CHANNEL]


async def test_a_post_that_could_not_be_sent_is_tried_again_on_the_next_report(
    tracker: MatchTracker, roster: Roster, matches: MatchRepo, messenger: FakeMessenger
) -> None:
    await roster.add()
    messenger.dead_channels.add(CHANNEL)

    await tracker.started("aoe2", LIVE)
    assert await states(matches) == {GUILD: PostState.FAILED}

    messenger.dead_channels.clear()
    await tracker.started("aoe2", LIVE)
    assert await states(matches) == {GUILD: PostState.LIVE}
    assert len(messenger.match_posts) == 1


async def test_posts_cut_off_by_a_stop_of_the_bot_are_sent_after_recovery(
    tracker: MatchTracker, roster: Roster, matches: MatchRepo, messenger: FakeMessenger
) -> None:
    await roster.add()
    record, _ = await matches.open("aoe2", "500", LIVE, None)
    await matches.claim_post(record.id, GUILD, CHANNEL)

    await tracker.started("aoe2", LIVE)
    assert messenger.match_posts == []  # still looks as if it were being sent

    await tracker.recover()
    await tracker.recover()  # nothing left the second time
    await tracker.started("aoe2", LIVE)
    assert len(messenger.match_posts) == 1
    assert await states(matches) == {GUILD: PostState.LIVE}


# -- a match ends ---------------------------------------------------------------------


async def test_the_post_is_redrawn_with_the_result(
    tracker: MatchTracker, roster: Roster, matches: MatchRepo, messenger: FakeMessenger, aoe2: FakeGame,
    db: Database,
) -> None:
    await roster.add("1001", user=USER)
    await roster.add("3003", user=FRIEND, guild=OTHER_GUILD, channel=OTHER_CHANNEL)
    await tracker.started("aoe2", LIVE)
    aoe2.matches.results["500"] = OVER

    await tracker.ended("aoe2", "500")

    posted = {channel: message_id for channel, message_id in _message_ids(await matches.posts(1))}
    assert [(ref, message.embed.title) for ref, message in messenger.match_updates] == [
        (MessageRef(CHANNEL, posted[CHANNEL]), "Match 500 (over)"),
        (MessageRef(OTHER_CHANNEL, posted[OTHER_CHANNEL]), "Match 500 (over)"),
    ]
    assert messenger.match_updates[0][1].embed.description == (
        "player 1001 <@100> won\nplayer 2002 won\nplayer 3003 lost"
    )
    assert messenger.match_updates[1][1].embed.description == (
        "player 1001 won\nplayer 2002 won\nplayer 3003 <@200> lost"
    )
    assert await states(matches) == {GUILD: PostState.FINAL, OTHER_GUILD: PostState.FINAL}

    record = await matches.get("aoe2", "500")
    assert record is not None
    assert (record.status, record.raw) == (MatchStatus.FINISHED, OVER)
    assert record.finished_at == datetime(2026, 1, 1, 12, 10, tzinfo=UTC)
    assert aoe2.matches.finished_matches == ["500"]

    # Who played is kept for the players the bot knows, for head-to-head records.
    rows = await db.fetch_all(
        "SELECT p.account_id, mp.team, mp.won FROM match_players mp JOIN players p ON p.id = mp.player_id "
        "ORDER BY p.account_id"
    )
    assert rows == [
        {"account_id": "1001", "team": 1, "won": 1},
        {"account_id": "3003", "team": 2, "won": 0},
    ]


def _message_ids(posts: list) -> list[tuple[int, int]]:
    return [(post.channel_id, post.message_id) for post in posts]


async def test_an_end_without_a_result_yet_is_settled_later(
    tracker: MatchTracker, roster: Roster, matches: MatchRepo, messenger: FakeMessenger, aoe2: FakeGame
) -> None:
    await roster.add()
    await tracker.started("aoe2", LIVE)
    await tracker.started("aoe2", match_raw("600", ["1001"], ["4004"]))

    await tracker.settle("aoe2")  # nothing was reported over, so nothing is looked up
    assert aoe2.matches.lookups == []

    aoe2.matches.results["500"] = LIVE  # the API still shows it running
    await tracker.ended("aoe2", "500")
    await tracker.settle("aoe2")
    await tracker.settle("cs2")
    assert aoe2.matches.lookups == ["500", "500"]  # the other match is left alone
    assert await status(matches) is MatchStatus.LIVE
    assert messenger.match_updates == []

    aoe2.matches.results["500"] = OVER
    await tracker.settle("aoe2")
    assert await status(matches) is MatchStatus.FINISHED
    assert len(messenger.match_updates) == 1

    await tracker.settle("aoe2")  # settled matches are forgotten
    assert aoe2.matches.lookups == ["500", "500", "500"]


async def test_ends_that_need_nothing(
    tracker: MatchTracker, roster: Roster, messenger: FakeMessenger, aoe2: FakeGame
) -> None:
    await roster.add()
    await tracker.ended("aoe2", "999")  # never posted here

    await tracker.started("aoe2", LIVE)
    aoe2.matches.results["500"] = OVER
    await tracker.ended("aoe2", "500")
    await tracker.ended("aoe2", "500")  # reported twice

    assert aoe2.matches.lookups == ["500"]
    assert len(messenger.match_updates) == 1


async def test_two_ends_at_the_same_moment_close_the_match_once(
    tracker: MatchTracker, roster: Roster, messenger: FakeMessenger, aoe2: FakeGame
) -> None:
    await roster.add()
    await tracker.started("aoe2", LIVE)
    aoe2.matches.results["500"] = OVER

    await asyncio.gather(tracker.ended("aoe2", "500"), tracker.ended("aoe2", "500"))

    assert len(messenger.match_updates) == 1
    assert aoe2.matches.finished_matches == ["500"]


async def test_the_result_highlights_only_members_who_still_have_posts_on(
    tracker: MatchTracker, roster: Roster, links: LinkRepo, messenger: FakeMessenger, aoe2: FakeGame
) -> None:
    guild_link_id = await roster.add()
    await tracker.started("aoe2", LIVE)
    await links.set_match_posts(guild_link_id, False)
    aoe2.matches.results["500"] = OVER

    await tracker.sweep("aoe2")

    assert messenger.match_updates[0][1].embed.description == "player 1001 won\nplayer 2002 won\nplayer 3003 lost"


async def test_a_post_that_cannot_be_redrawn_does_not_keep_the_match_open(
    tracker: MatchTracker, roster: Roster, matches: MatchRepo, messenger: FakeMessenger, aoe2: FakeGame
) -> None:
    await roster.add()
    await tracker.started("aoe2", LIVE)
    messenger.dead_channels.add(CHANNEL)
    aoe2.matches.results["500"] = OVER

    await tracker.ended("aoe2", "500")

    assert await states(matches) == {GUILD: PostState.FAILED}
    assert await status(matches) is MatchStatus.FINISHED

    # The match is over, so a late report of its start does not post it again.
    messenger.dead_channels.clear()
    await tracker.started("aoe2", LIVE)
    assert len(messenger.match_posts) == 1


async def test_only_posts_that_were_sent_are_redrawn(
    tracker: MatchTracker, roster: Roster, matches: MatchRepo, messenger: FakeMessenger, aoe2: FakeGame
) -> None:
    await roster.add("1001", user=USER)
    await roster.add("2002", user=FRIEND, guild=OTHER_GUILD, channel=OTHER_CHANNEL)
    messenger.dead_channels.add(OTHER_CHANNEL)
    await tracker.started("aoe2", LIVE)
    messenger.dead_channels.clear()
    aoe2.matches.results["500"] = OVER

    await tracker.ended("aoe2", "500")

    assert [ref.channel_id for ref, _ in messenger.match_updates] == [CHANNEL]
    assert await states(matches) == {GUILD: PostState.FINAL, OTHER_GUILD: PostState.FAILED}


# -- sweeping -------------------------------------------------------------------------


async def test_a_sweep_closes_what_ended_unseen_and_leaves_running_matches(
    tracker: MatchTracker, roster: Roster, matches: MatchRepo, aoe2: FakeGame, health: Health
) -> None:
    await roster.add()
    await tracker.started("aoe2", LIVE)
    await tracker.started("aoe2", match_raw("600", ["1001"], ["4004"]))
    await tracker.started("aoe2", match_raw("700", ["1001"], ["5005"]))
    aoe2.matches.results["500"] = OVER
    aoe2.matches.results["600"] = match_raw("600", ["1001"], ["4004"])  # still running
    aoe2.matches.results["700"] = {"players": []}  # an answer the bot cannot read

    await tracker.sweep("aoe2")

    assert aoe2.matches.lookups == ["500", "600", "700"]
    assert [await status(matches, match_id) for match_id in ("500", "600", "700")] == [
        MatchStatus.FINISHED, MatchStatus.LIVE, MatchStatus.LIVE,
    ]  # fmt: skip
    assert health.failures_last_hour("aoe2") == 1


async def test_a_failed_lookup_is_counted_and_tried_again(
    tracker: MatchTracker, roster: Roster, matches: MatchRepo, aoe2: FakeGame, health: Health
) -> None:
    await roster.add()
    await tracker.started("aoe2", LIVE)
    aoe2.matches.error = UpstreamUnavailable("down")

    await tracker.sweep("aoe2")
    assert await status(matches) is MatchStatus.LIVE
    assert health.failures_last_hour("aoe2") == 1

    aoe2.matches.error = None
    aoe2.matches.results["500"] = OVER
    await tracker.sweep("aoe2")
    assert await status(matches) is MatchStatus.FINISHED


async def test_a_match_without_a_result_after_six_hours_is_closed_as_unavailable(
    tracker: MatchTracker, roster: Roster, matches: MatchRepo, messenger: FakeMessenger, aoe2: FakeGame,
    clock: FakeClock,
) -> None:
    await roster.add()
    await tracker.started("aoe2", LIVE)  # started 11:30, the clock reads 12:00
    await tracker.ended("aoe2", "500")

    clock.advance(hours=5)
    await tracker.sweep("aoe2")
    assert await status(matches) is MatchStatus.LIVE

    clock.advance(minutes=30)
    await tracker.sweep("aoe2")
    assert await status(matches) is MatchStatus.UNRESOLVED
    assert await states(matches) == {GUILD: PostState.FINAL}
    assert messenger.match_updates[0][1].embed.title == "Match 500 (over)"
    assert messenger.match_updates[0][1].embed.description == "player 1001 <@100>\nplayer 2002\nplayer 3003"
    assert aoe2.matches.finished_matches == []

    lookups = len(aoe2.matches.lookups)
    await tracker.settle("aoe2")  # no longer waiting for it
    assert len(aoe2.matches.lookups) == lookups


async def test_a_stored_match_the_bot_cannot_read_is_closed_without_a_redraw(
    tracker: MatchTracker, roster: Roster, matches: MatchRepo, messenger: FakeMessenger, clock: FakeClock
) -> None:
    await roster.add()
    record, _ = await matches.open("aoe2", "500", {}, None)  # as the import of an old database can leave it
    await matches.claim_post(record.id, GUILD, CHANNEL)
    await matches.post_sent(record.id, GUILD, 9100)

    clock.advance(hours=6)
    await tracker.sweep("aoe2")

    assert await status(matches) is MatchStatus.UNRESOLVED
    assert await states(matches) == {GUILD: PostState.FAILED}
    assert messenger.match_updates == []


async def test_a_sweep_goes_on_after_a_match_it_cannot_close(
    tracker: MatchTracker, roster: Roster, matches: MatchRepo, messenger: FakeMessenger, aoe2: FakeGame,
    caplog: pytest.LogCaptureFixture,
) -> None:
    await roster.add()
    await tracker.started("aoe2", LIVE)
    await tracker.started("aoe2", match_raw("600", ["1001"], ["4004"]))
    aoe2.matches.results["500"] = OVER
    aoe2.matches.results["600"] = match_raw("600", ["1001"], ["4004"], finished="2026-01-01T12:20:00", winner=2)
    updates = messenger.update_match

    async def broken_once(ref: MessageRef, message: object) -> bool:
        messenger.update_match = updates
        raise RuntimeError("Discord is having a moment")

    messenger.update_match = broken_once
    await tracker.sweep("aoe2")

    assert "Could not close aoe2 match 500" in caplog.text
    assert [await status(matches, match_id) for match_id in ("500", "600")] == [MatchStatus.LIVE, MatchStatus.FINISHED]

    await tracker.sweep("aoe2")  # the next sweep finishes the job
    assert await status(matches) is MatchStatus.FINISHED


async def test_matches_of_a_game_the_bot_no_longer_has_are_left_alone(
    matches: MatchRepo, links: LinkRepo, players: PlayerRepo, messenger: FakeMessenger, health: Health,
    clock: FakeClock,
) -> None:
    tracker = MatchTracker(matches, links, players, GameRegistry([]), messenger, health, clock)
    await matches.open("aoe2", "500", LIVE, None)

    await tracker.ended("aoe2", "500")
    await tracker.sweep("aoe2")

    assert await status(matches) is MatchStatus.LIVE
    assert await tracker.watched("aoe2") == ()


# -- reading --------------------------------------------------------------------------


async def test_watched_lists_the_accounts_to_follow(tracker: MatchTracker, roster: Roster) -> None:
    await roster.add("2002", user=FRIEND)
    await roster.add("1001", user=USER, posts=False)

    assert await tracker.watched("aoe2") == ("2002",)


async def test_live_in_guild_lists_what_a_servers_members_are_playing(
    tracker: MatchTracker, roster: Roster, guilds: GuildRepo, links: LinkRepo, matches: MatchRepo
) -> None:
    mine = await roster.add("1001", user=USER)
    await roster.add("2002", user=FRIEND, guild=OTHER_GUILD, channel=OTHER_CHANNEL)
    await tracker.started("aoe2", LIVE)
    await tracker.started("aoe2", match_raw("600", ["2002"], ["4004"]))
    await matches.open("aoe2", "700", {}, None)  # unreadable, skipped

    here = await tracker.live_in_guild(GUILD)
    assert [(found.adapter.key, found.match.match_id, dict(found.context.members)) for found in here] == [
        ("aoe2", "500", {"1001": USER})
    ]
    assert [found.match.match_id for found in await tracker.live_in_guild(OTHER_GUILD)] == ["500", "600"]
    assert [found.match.match_id for found in await tracker.live_in_guild(OTHER_GUILD, "aoe2")] == ["500", "600"]
    assert await tracker.live_in_guild(OTHER_GUILD, "cs2") == []

    await guilds.set_match_policy(OTHER_GUILD, "aoe2", MatchPostMode.MEMBER_ON, MatchFilter.SHARED)
    assert await tracker.live_in_guild(OTHER_GUILD) == []

    await links.set_match_posts(mine, False)  # a member with posts off is not listed either
    assert await tracker.live_in_guild(GUILD) == []


# -- one thing at a time per match ----------------------------------------------------


async def test_keyed_locks_run_one_holder_per_key_and_forget_free_keys() -> None:
    locks = KeyedLocks()
    order: list[str] = []
    release = asyncio.Event()

    async def first() -> None:
        async with locks.hold("a"):
            order.append("first in")
            await release.wait()
            order.append("first out")

    async def second() -> None:
        async with locks.hold("a"):
            order.append("second in")

    async def other() -> None:
        async with locks.hold("b"):
            order.append("other key")

    tasks = [asyncio.create_task(job()) for job in (first, second, other)]
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    assert order == ["first in", "other key"]
    assert len(locks) == 1

    release.set()
    await asyncio.gather(*tasks)
    assert order == ["first in", "other key", "first out", "second in"]
    assert len(locks) == 0
