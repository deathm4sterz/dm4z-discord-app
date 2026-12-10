from __future__ import annotations

import pytest

from dm4z_bot.core.models import LinkStatus, MatchFilter, MatchPostMode
from dm4z_bot.db.repos.audit import AuditRepo
from dm4z_bot.db.repos.guilds import GuildRepo
from dm4z_bot.db.repos.links import LinkRepo
from dm4z_bot.db.repos.players import PlayerRepo
from dm4z_bot.games.base import InvalidPlayerQuery
from dm4z_bot.services.linking import (
    NO_MOD_CHANNEL_NOTICE,
    WITHDRAWN_ACCOUNT_CHANGED,
    WITHDRAWN_BY_MEMBER,
    WITHDRAWN_BY_MODERATOR,
    WITHDRAWN_LEFT,
    WITHDRAWN_UNLINKED,
    LinkResult,
    LinkService,
    LinkState,
    MatchPostChange,
    NotLinked,
    SearchLimited,
)
from dm4z_bot.services.messenger import MessageRef
from dm4z_bot.services.profiles import ProfileService
from tests.support.clock import FakeClock
from tests.support.fakes import FakeGame, FakeMessenger

GUILD, OTHER_GUILD = 1, 2
MOD_CHANNEL, GAME_CHANNEL = 50, 70
USER, RIVAL = 100, 200


@pytest.fixture
async def server(guilds: GuildRepo) -> None:
    """A server with approval on, a mod channel, and AoE2 set up with match posts allowed."""
    await guilds.set_mod_channel(GUILD, MOD_CHANNEL)
    await guilds.enable_game(GUILD, "aoe2", GAME_CHANNEL)
    await guilds.set_match_policy(GUILD, "aoe2", MatchPostMode.MEMBER_OFF, MatchFilter.ALL)
    await guilds.enable_game(GUILD, "cs2", 71)


async def _link(
    linking: LinkService, profiles: ProfileService, game: FakeGame, account_id: str = "1001", *,
    guild_id: int = GUILD, user_id: int = USER, match_posts: bool = False,
) -> LinkResult:
    return await linking.link(
        guild_id, user_id, game, await profiles.fetch(game, account_id), match_posts=match_posts
    )


# -- searching ----------------------------------------------------------------------


async def test_search_passes_through_to_the_game(linking: LinkService, aoe2: FakeGame) -> None:
    found = await linking.search(USER, aoe2, "rook")
    assert [candidate.name for candidate in found] == ["rookfall", "rookery"]
    with pytest.raises(InvalidPlayerQuery):
        await linking.search(USER, aoe2, "  ")


async def test_search_is_limited_per_member(linking: LinkService, aoe2: FakeGame, clock: FakeClock) -> None:
    for _ in range(5):
        await linking.search(USER, aoe2, "rook")
        clock.advance(seconds=5)

    with pytest.raises(SearchLimited) as limited:
        await linking.search(USER, aoe2, "rook")
    assert limited.value.retry_after == 35
    assert len(aoe2.searches) == 5

    await linking.search(RIVAL, aoe2, "rook")  # another member is not affected
    clock.advance(seconds=36)
    await linking.search(USER, aoe2, "rook")  # the oldest search has aged out


# -- linking ------------------------------------------------------------------------


async def test_link_with_approval_posts_a_request_card(
    linking: LinkService, profiles: ProfileService, links: LinkRepo, audit: AuditRepo,
    messenger: FakeMessenger, aoe2: FakeGame, server: None,
) -> None:
    assert await linking.state(GUILD, USER, "aoe2") == LinkState()

    result = await _link(linking, profiles, aoe2, match_posts=True)

    assert result == LinkResult(LinkStatus.PENDING, "rookfall", card_posted=True)
    state = await linking.state(GUILD, USER, "aoe2")
    assert state.player.name == "rookfall"
    assert (state.here.status, state.here.match_posts) == (LinkStatus.PENDING, True)
    assert (state.here.mod_channel_id, state.here.mod_message_id) == (MOD_CHANNEL, 9001)

    [(channel_id, card)] = messenger.cards
    assert channel_id == MOD_CHANNEL
    assert (card.user_id, card.player_name, card.account_id) == (USER, "rookfall", "1001")
    assert (card.game_name, card.profile_url) == ("Age of Empires II", "https://aoe2.example/players/1001")
    assert card.summary[0] == "**Solo:** 1432 · 310 W / 290 L"
    assert (card.wants_match_posts, card.status, card.withdrawn) == (True, LinkStatus.PENDING, None)

    assert (await profiles.stored(state.player)).snapshot.name == "rookfall"
    [entry] = await audit.recent(GUILD)
    assert (entry.action, entry.actor_id, entry.target_user_id, entry.game) == ("link.requested", USER, USER, "aoe2")
    assert entry.detail == {"name": "rookfall", "match_posts": True}


async def test_link_without_approval_is_active_at_once(
    linking: LinkService, profiles: ProfileService, guilds: GuildRepo, audit: AuditRepo,
    messenger: FakeMessenger, aoe2: FakeGame, server: None,
) -> None:
    await guilds.set_approval_required(GUILD, False)

    result = await _link(linking, profiles, aoe2)

    assert result == LinkResult(LinkStatus.ACTIVE, "rookfall", card_posted=False)
    assert messenger.cards == []
    assert (await audit.recent(GUILD))[0].action == "link.activated"


async def test_a_contested_account_needs_approval_even_when_approval_is_off(
    linking: LinkService, profiles: ProfileService, guilds: GuildRepo, messenger: FakeMessenger,
    aoe2: FakeGame, server: None,
) -> None:
    await guilds.set_approval_required(GUILD, False)
    await _link(linking, profiles, aoe2, user_id=RIVAL)

    result = await _link(linking, profiles, aoe2, user_id=USER)

    assert result.status is LinkStatus.PENDING
    [(_, card)] = messenger.cards
    assert card.warnings == (f"This account is already claimed in this server by <@{RIVAL}>.",)


async def test_match_posts_are_only_stored_where_they_are_offered(
    linking: LinkService, profiles: ProfileService, guilds: GuildRepo, aoe2: FakeGame, cs2: FakeGame, server: None,
) -> None:
    # CS2 has no match data, so the wish is dropped.
    await _link(linking, profiles, cs2, "76561190000000001", match_posts=True)
    assert (await linking.state(GUILD, USER, "cs2")).here.match_posts is False

    # The server switched match posts off for AoE2.
    await guilds.set_match_policy(GUILD, "aoe2", MatchPostMode.OFF, MatchFilter.ALL)
    await _link(linking, profiles, aoe2, match_posts=True)
    assert (await linking.state(GUILD, USER, "aoe2")).here.match_posts is False


async def test_without_a_working_mod_channel_the_game_channel_gets_one_notice_a_day(
    linking: LinkService, profiles: ProfileService, guilds: GuildRepo, messenger: FakeMessenger,
    aoe2: FakeGame, server: None, clock: FakeClock,
) -> None:
    messenger.dead_channels.add(MOD_CHANNEL)

    first = await _link(linking, profiles, aoe2)
    second = await _link(linking, profiles, aoe2, "2002", user_id=RIVAL)

    assert (first.status, first.card_posted, second.card_posted) == (LinkStatus.PENDING, False, False)
    assert messenger.notices == [(GAME_CHANNEL, NO_MOD_CHANNEL_NOTICE)]
    assert (await linking.state(GUILD, USER, "aoe2")).here.mod_message_id is None

    await guilds.set_mod_channel(GUILD, None)
    clock.advance(hours=25)
    await _link(linking, profiles, aoe2, "3003", user_id=300)
    assert len(messenger.notices) == 2


async def test_no_notice_when_the_game_has_no_channel_here(
    linking: LinkService, profiles: ProfileService, messenger: FakeMessenger, aoe2: FakeGame,
) -> None:
    result = await _link(linking, profiles, aoe2, guild_id=OTHER_GUILD)  # a server that never ran /setup
    assert (result.status, result.card_posted) == (LinkStatus.PENDING, False)
    assert messenger.notices == []


async def test_a_request_withdrawn_before_moderators_are_told_posts_no_card(
    linking: LinkService, profiles: ProfileService, links: LinkRepo, messenger: FakeMessenger,
    aoe2: FakeGame, server: None, monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def gone(guild_link_id: int) -> None:
        return None

    monkeypatch.setattr(links, "details", gone)
    result = await _link(linking, profiles, aoe2)

    assert (result.status, result.card_posted) == (LinkStatus.PENDING, False)
    assert messenger.cards == [] and messenger.notices == []


async def test_confirming_the_same_account_again_changes_nothing(
    linking: LinkService, profiles: ProfileService, links: LinkRepo, messenger: FakeMessenger,
    aoe2: FakeGame, server: None,
) -> None:
    await _link(linking, profiles, aoe2)
    again = await _link(linking, profiles, aoe2)
    assert again == LinkResult(LinkStatus.PENDING, "rookfall", card_posted=True)
    assert len(messenger.cards) == 1

    here = (await linking.state(GUILD, USER, "aoe2")).here
    await links.decide(here.id, status=LinkStatus.ACTIVE, reviewed_by=9)
    assert await _link(linking, profiles, aoe2) == LinkResult(LinkStatus.ACTIVE, "rookfall", card_posted=False)
    assert len(messenger.cards) == 1


async def test_asking_again_after_a_denial_posts_a_new_card_with_the_earlier_reason(
    linking: LinkService, profiles: ProfileService, links: LinkRepo, audit: AuditRepo,
    messenger: FakeMessenger, aoe2: FakeGame, server: None,
) -> None:
    await _link(linking, profiles, aoe2)
    here = (await linking.state(GUILD, USER, "aoe2")).here
    await links.decide(here.id, status=LinkStatus.DENIED, reviewed_by=9, reason="prove it")
    denial = {"reason": "prove it"}
    await audit.record(GUILD, "link.denied", actor_id=9, target_user_id=USER, game="aoe2", detail=denial)

    result = await _link(linking, profiles, aoe2)

    assert result.status is LinkStatus.PENDING
    assert len(messenger.cards) == 2
    [warning] = messenger.cards[1][1].warnings
    assert warning.startswith("A request by this member was denied on <t:") and warning.endswith(": prove it")


async def test_changing_the_account_applies_in_every_server(
    linking: LinkService, profiles: ProfileService, guilds: GuildRepo, links: LinkRepo,
    messenger: FakeMessenger, aoe2: FakeGame, server: None,
) -> None:
    await guilds.set_mod_channel(OTHER_GUILD, 60)
    await guilds.enable_game(OTHER_GUILD, "aoe2", 80)
    await _link(linking, profiles, aoe2, match_posts=True)
    await _link(linking, profiles, aoe2, guild_id=OTHER_GUILD, match_posts=True)
    elsewhere = (await linking.state(OTHER_GUILD, USER, "aoe2")).here
    await links.decide(elsewhere.id, status=LinkStatus.ACTIVE, reviewed_by=9)
    assert len(messenger.cards) == 2

    result = await _link(linking, profiles, aoe2, "2002")

    assert result == LinkResult(LinkStatus.PENDING, "tallpine", card_posted=True, pending_elsewhere=1)
    for guild_id in (GUILD, OTHER_GUILD):
        state = await linking.state(guild_id, USER, "aoe2")
        assert (state.player.name, state.here.status) == ("tallpine", LinkStatus.PENDING)
    # This server gets the choice made just now; the other server keeps its own.
    assert (await linking.state(GUILD, USER, "aoe2")).here.match_posts is False
    assert (await linking.state(OTHER_GUILD, USER, "aoe2")).here.match_posts is True

    # The old card that was still waiting loses its buttons; new cards go to both servers.
    [(ref, retired)] = messenger.card_updates
    assert (ref, retired.player_name, retired.withdrawn) == (
        MessageRef(MOD_CHANNEL, 9001), "rookfall", WITHDRAWN_ACCOUNT_CHANGED,
    )
    assert [(channel, card.player_name) for channel, card in messenger.cards[2:]] == [
        (60, "tallpine"), (MOD_CHANNEL, "tallpine"),
    ]
    assert len(await links.links_for_user(USER)) == 1


async def test_changing_the_account_where_other_servers_skip_approval(
    linking: LinkService, profiles: ProfileService, guilds: GuildRepo, aoe2: FakeGame, server: None,
) -> None:
    await guilds.set_approval_required(OTHER_GUILD, False)
    await _link(linking, profiles, aoe2, guild_id=OTHER_GUILD)

    result = await _link(linking, profiles, aoe2, "2002")

    assert result.pending_elsewhere == 0
    assert (await linking.state(OTHER_GUILD, USER, "aoe2")).here.status is LinkStatus.ACTIVE


# -- using an existing link in another server ---------------------------------------


async def test_use_here(
    linking: LinkService, profiles: ProfileService, links: LinkRepo, messenger: FakeMessenger,
    aoe2: FakeGame, cs2: FakeGame, server: None,
) -> None:
    with pytest.raises(NotLinked):
        await linking.use_here(GUILD, USER, cs2, match_posts=False)

    await _link(linking, profiles, aoe2, guild_id=OTHER_GUILD)
    result = await linking.use_here(GUILD, USER, aoe2, match_posts=True)
    assert result == LinkResult(LinkStatus.PENDING, "rookfall", card_posted=True)
    assert (await linking.state(GUILD, USER, "aoe2")).here.match_posts is True

    # Asking again while waiting, or once active, posts nothing new.
    cards = len(messenger.cards)
    assert (await linking.use_here(GUILD, USER, aoe2, match_posts=True)).card_posted is True
    here = (await linking.state(GUILD, USER, "aoe2")).here
    await links.decide(here.id, status=LinkStatus.ACTIVE, reviewed_by=9)
    assert (await linking.use_here(GUILD, USER, aoe2, match_posts=True)).status is LinkStatus.ACTIVE
    assert len(messenger.cards) == cards


# -- leaving ------------------------------------------------------------------------


async def test_withdrawing_a_request_retires_its_card(
    linking: LinkService, profiles: ProfileService, audit: AuditRepo, messenger: FakeMessenger,
    aoe2: FakeGame, server: None,
) -> None:
    assert await linking.stop_using_here(GUILD, USER, "aoe2") is False

    await _link(linking, profiles, aoe2)
    assert await linking.stop_using_here(GUILD, USER, "aoe2") is True

    state = await linking.state(GUILD, USER, "aoe2")
    assert state.link is not None and state.here is None
    [(ref, card)] = messenger.card_updates
    assert (ref, card.withdrawn, card.warnings) == (MessageRef(MOD_CHANNEL, 9001), WITHDRAWN_BY_MEMBER, ())
    assert (await audit.recent(GUILD))[0].action == "link.withdrawn"


async def test_stopping_an_active_link_touches_no_card(
    linking: LinkService, profiles: ProfileService, links: LinkRepo, audit: AuditRepo,
    messenger: FakeMessenger, aoe2: FakeGame, server: None,
) -> None:
    await _link(linking, profiles, aoe2)
    here = (await linking.state(GUILD, USER, "aoe2")).here
    await links.decide(here.id, status=LinkStatus.ACTIVE, reviewed_by=9)

    assert await linking.stop_using_here(GUILD, USER, "aoe2") is True
    assert messenger.card_updates == []
    assert (await audit.recent(GUILD))[0].action == "link.removed"


async def test_unlink_removes_the_link_everywhere(
    linking: LinkService, profiles: ProfileService, links: LinkRepo, audit: AuditRepo,
    messenger: FakeMessenger, aoe2: FakeGame, server: None,
) -> None:
    assert await linking.unlink(USER, "aoe2") is False

    await _link(linking, profiles, aoe2)
    await _link(linking, profiles, aoe2, guild_id=OTHER_GUILD)  # no mod channel there, so no card

    assert await linking.unlink(USER, "aoe2") is True
    assert await links.links_for_user(USER) == []
    assert [card.withdrawn for _, card in messenger.card_updates] == [WITHDRAWN_UNLINKED]
    assert (await audit.recent(GUILD))[0].detail == {"name": "rookfall", "reason": "unlinked"}
    assert (await audit.recent(OTHER_GUILD))[0].action == "link.withdrawn"


async def test_member_left(
    linking: LinkService, profiles: ProfileService, links: LinkRepo, audit: AuditRepo,
    messenger: FakeMessenger, aoe2: FakeGame, cs2: FakeGame, server: None,
) -> None:
    assert await linking.member_left(GUILD, USER) == 0

    await _link(linking, profiles, aoe2)
    await _link(linking, profiles, cs2, "76561190000000001")
    await _link(linking, profiles, aoe2, guild_id=OTHER_GUILD)

    assert await linking.member_left(GUILD, USER) == 2
    assert await links.for_member(GUILD, USER) == []
    assert len(await links.for_member(OTHER_GUILD, USER)) == 1
    assert len(await links.links_for_user(USER)) == 2  # rejoining costs one click
    assert {card.withdrawn for _, card in messenger.card_updates} == {WITHDRAWN_LEFT}
    assert (await audit.recent(GUILD))[0].actor_id is None


# -- account list and match posts ---------------------------------------------------


async def test_accounts_lists_links_with_their_state_here(
    linking: LinkService, profiles: ProfileService, players, links: LinkRepo, aoe2: FakeGame, cs2: FakeGame,
    server: None,
) -> None:
    assert await linking.accounts(GUILD, USER) == []

    await _link(linking, profiles, aoe2)
    await _link(linking, profiles, cs2, "76561190000000001", guild_id=OTHER_GUILD)
    retired = await players.upsert("dota2", "5", "from a game this bot no longer has")
    await links.create_link(USER, "dota2", retired.id)

    rows = await linking.accounts(GUILD, USER)

    assert [(row.adapter.key, row.player.name, row.match_posts_offered) for row in rows] == [
        ("aoe2", "rookfall", True), ("cs2", "tallpine", False),
    ]
    assert rows[0].here.status is LinkStatus.PENDING
    assert rows[1].here is None


async def test_set_match_posts(
    linking: LinkService, profiles: ProfileService, links: LinkRepo, aoe2: FakeGame, cs2: FakeGame, server: None,
) -> None:
    assert await linking.set_match_posts(GUILD, USER, aoe2, True) is MatchPostChange.NOT_LINKED

    await _link(linking, profiles, aoe2)
    await _link(linking, profiles, cs2, "76561190000000001")
    assert await linking.set_match_posts(GUILD, USER, cs2, True) is MatchPostChange.NOT_OFFERED
    assert await linking.set_match_posts(GUILD, USER, cs2, False) is MatchPostChange.CHANGED

    assert await linking.set_match_posts(GUILD, USER, aoe2, True) is MatchPostChange.CHANGED
    here = (await linking.state(GUILD, USER, "aoe2")).here
    assert here.match_posts is True

    await links.lock_match_posts(here.id, 9)
    assert await linking.set_match_posts(GUILD, USER, aoe2, True) is MatchPostChange.LOCKED


# -- moderators ---------------------------------------------------------------------

MODERATOR = 9


async def test_server_links_lists_and_filters(
    linking: LinkService, profiles: ProfileService, links: LinkRepo, aoe2: FakeGame, cs2: FakeGame, server: None,
) -> None:
    await _link(linking, profiles, aoe2, match_posts=True)
    await _link(linking, profiles, aoe2, "2002", user_id=RIVAL, match_posts=True)
    await _link(linking, profiles, cs2, "76561190000000001", user_id=RIVAL)
    await _link(linking, profiles, aoe2, "3003", user_id=300, guild_id=OTHER_GUILD)
    mine = (await linking.state(GUILD, USER, "aoe2")).here
    await links.decide(mine.id, status=LinkStatus.ACTIVE, reviewed_by=MODERATOR)

    def names(rows: list) -> list[tuple[int, str]]:
        return [(row.link.user_id, row.link.game) for row in rows]

    assert names(await linking.server_links(GUILD)) == [(USER, "aoe2"), (RIVAL, "aoe2"), (RIVAL, "cs2")]
    assert names(await linking.server_links(GUILD, user_id=RIVAL)) == [(RIVAL, "aoe2"), (RIVAL, "cs2")]
    assert names(await linking.server_links(GUILD, game="cs2")) == [(RIVAL, "cs2")]
    assert names(await linking.server_links(GUILD, status=LinkStatus.PENDING)) == [(RIVAL, "aoe2"), (RIVAL, "cs2")]
    # A waiting request asked for match posts but produces none yet.
    assert names(await linking.server_links(GUILD, match_posts=True)) == [(USER, "aoe2")]

    assert (await linking.server_link(GUILD, mine.id)).player.name == "rookfall"
    assert await linking.server_link(OTHER_GUILD, mine.id) is None
    assert await linking.server_link(GUILD, 999) is None


async def test_a_moderator_locks_and_unlocks_match_posts(
    linking: LinkService, profiles: ProfileService, links: LinkRepo, guilds: GuildRepo, audit: AuditRepo,
    messenger: FakeMessenger, aoe2: FakeGame, server: None,
) -> None:
    await guilds.set_approval_required(GUILD, False)
    await _link(linking, profiles, aoe2, match_posts=True)
    here = (await linking.state(GUILD, USER, "aoe2")).here
    del messenger.notices[:]

    locked = await linking.lock_match_posts(GUILD, here.id, MODERATOR, locked=True)

    assert (locked.guild_link.match_posts, locked.guild_link.match_posts_locked_by) == (False, MODERATOR)
    assert await links.watched_accounts("aoe2") == ()
    assert await linking.set_match_posts(GUILD, USER, aoe2, True) is MatchPostChange.LOCKED
    entry = (await audit.recent(GUILD))[0]
    assert (entry.action, entry.actor_id, entry.target_user_id, entry.game, entry.detail) == (
        "match_posts.locked", MODERATOR, USER, "aoe2", {"name": "rookfall"},
    )
    assert messenger.notices == [
        (MOD_CHANNEL, "<@9> switched match posts off for <@100> (Age of Empires II, rookfall).")
    ]

    # Locking twice changes nothing and says nothing.
    assert await linking.lock_match_posts(GUILD, here.id, 77, locked=True) == locked
    assert len(messenger.notices) == 1

    unlocked = await linking.lock_match_posts(GUILD, here.id, MODERATOR, locked=False)

    assert (unlocked.guild_link.match_posts, unlocked.guild_link.match_posts_locked_by) == (False, None)
    assert (await audit.recent(GUILD))[0].action == "match_posts.unlocked"
    assert messenger.notices[-1] == (
        MOD_CHANNEL, "<@9> left the choice about match posts to <@100> again (Age of Empires II, rookfall)."
    )
    assert await linking.set_match_posts(GUILD, USER, aoe2, True) is MatchPostChange.CHANGED


async def test_a_lock_on_a_link_that_is_not_used_here_does_nothing(
    linking: LinkService, profiles: ProfileService, audit: AuditRepo, aoe2: FakeGame, server: None,
) -> None:
    await _link(linking, profiles, aoe2)
    here = (await linking.state(GUILD, USER, "aoe2")).here
    before = len(await audit.recent(GUILD))

    assert await linking.lock_match_posts(OTHER_GUILD, here.id, MODERATOR, locked=True) is None
    assert await linking.lock_match_posts(GUILD, 999, MODERATOR, locked=True) is None
    assert await linking.remove_from_server(OTHER_GUILD, here.id, MODERATOR) is False
    assert len(await audit.recent(GUILD)) == before


async def test_a_moderator_removes_a_waiting_request(
    linking: LinkService, profiles: ProfileService, links: LinkRepo, audit: AuditRepo,
    messenger: FakeMessenger, aoe2: FakeGame, server: None,
) -> None:
    await _link(linking, profiles, aoe2)
    here = (await linking.state(GUILD, USER, "aoe2")).here

    assert await linking.remove_from_server(GUILD, here.id, MODERATOR) is True

    state = await linking.state(GUILD, USER, "aoe2")
    assert (state.here, state.link is not None) == (None, True)  # the member's link itself stays
    [(ref, card)] = messenger.card_updates
    assert (ref, card.withdrawn) == (MessageRef(MOD_CHANNEL, 9001), WITHDRAWN_BY_MODERATOR)
    entry = (await audit.recent(GUILD))[0]
    assert (entry.action, entry.actor_id, entry.target_user_id, entry.detail) == (
        "link.withdrawn", MODERATOR, USER, {"name": "rookfall", "reason": "moderator"},
    )
    assert messenger.notices == [
        (MOD_CHANNEL, "<@9> removed the link of <@100> (Age of Empires II, rookfall) from this server.")
    ]


async def test_moderator_actions_without_a_mod_channel_or_a_served_game(
    linking: LinkService, links: LinkRepo, players: PlayerRepo, guilds: GuildRepo, audit: AuditRepo,
    messenger: FakeMessenger, server: None,
) -> None:
    player = await players.upsert("chess", "42", "old_timer")
    link = await links.create_link(USER, "chess", player.id)
    here = await links.request(link.id, GUILD, status=LinkStatus.ACTIVE, match_posts=False)

    await linking.lock_match_posts(GUILD, here.id, MODERATOR, locked=True)
    assert messenger.notices == [(MOD_CHANNEL, "<@9> switched match posts off for <@100> (chess, old\\_timer).")]

    await guilds.set_mod_channel(GUILD, None)
    assert await linking.remove_from_server(GUILD, here.id, MODERATOR) is True
    assert len(messenger.notices) == 1
    assert (await audit.recent(GUILD))[0].action == "link.removed"

