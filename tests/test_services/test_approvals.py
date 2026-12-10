from __future__ import annotations

import pytest

from dm4z_bot.core.models import LinkStatus
from dm4z_bot.db.repos.audit import AuditRepo
from dm4z_bot.db.repos.guilds import GuildRepo
from dm4z_bot.db.repos.links import LinkRepo
from dm4z_bot.db.repos.players import PlayerRepo
from dm4z_bot.games.registry import GameRegistry
from dm4z_bot.services.approvals import ApprovalService, Decision, Outcome
from dm4z_bot.services.linking import LinkService
from dm4z_bot.services.messenger import DecisionNotice, MessageRef
from dm4z_bot.services.profiles import ProfileService
from dm4z_bot.services.request_cards import RequestCards
from tests.support.clock import FakeClock
from tests.support.fakes import FakeGame, FakeMessenger

GUILD, OTHER_GUILD = 1, 2
MOD_CHANNEL = 50
USER, RIVAL, MODERATOR = 100, 200, 9
# A Discord ID from September 2025, so the account is months old on the test clock.
OLD_ACCOUNT = 1_420_000_000_000_000_000
NEW_ACCOUNT = 1_455_000_000_000_000_000  # created in late December 2025


@pytest.fixture
async def server(guilds: GuildRepo) -> None:
    await guilds.set_mod_channel(GUILD, MOD_CHANNEL)
    await guilds.enable_game(GUILD, "aoe2", 70)


async def _request(
    linking: LinkService, profiles: ProfileService, game: FakeGame, *, user_id: int = USER,
    account_id: str = "1001", guild_id: int = GUILD,
) -> int:
    await linking.link(guild_id, user_id, game, await profiles.fetch(game, account_id), match_posts=False)
    return (await linking.state(guild_id, user_id, game.key)).here.id


# -- deciding -----------------------------------------------------------------------


async def test_approve(
    approvals: ApprovalService, linking: LinkService, profiles: ProfileService, audit: AuditRepo,
    messenger: FakeMessenger, aoe2: FakeGame, server: None, clock: FakeClock,
) -> None:
    request_id = await _request(linking, profiles, aoe2)
    clock.advance(hours=1)

    decision = await approvals.decide(GUILD, request_id, moderator_id=MODERATOR, approve=True, reason="ignored")

    assert (decision.outcome, decision.member_told) == (Outcome.DECIDED, True)
    assert (decision.card.status, decision.card.reviewed_by, decision.card.reviewed_at) == (
        LinkStatus.ACTIVE, MODERATOR, clock.now(),
    )
    assert (decision.card.deny_reason, decision.card.warnings) == (None, ())
    assert (await linking.state(GUILD, USER, "aoe2")).here.status is LinkStatus.ACTIVE

    assert messenger.card_updates == [(MessageRef(MOD_CHANNEL, 9001), decision.card)]
    assert messenger.decisions == [
        DecisionNotice(GUILD, USER, "Age of Empires II", "rookfall", approved=True, reason=None)
    ]
    entry = (await audit.recent(GUILD))[0]
    assert (entry.action, entry.actor_id, entry.target_user_id, entry.detail) == (
        "link.approved", MODERATOR, USER, {"name": "rookfall"},
    )


async def test_deny_with_a_reason_and_closed_dms(
    approvals: ApprovalService, linking: LinkService, profiles: ProfileService, audit: AuditRepo,
    messenger: FakeMessenger, aoe2: FakeGame, server: None,
) -> None:
    request_id = await _request(linking, profiles, aoe2)
    messenger.closed_dms.add(USER)

    decision = await approvals.decide(
        GUILD, request_id, moderator_id=MODERATOR, approve=False, reason="  not\nyour   account " + "x" * 400
    )

    reason = decision.card.deny_reason
    assert (decision.outcome, decision.member_told) == (Outcome.DECIDED, False)
    assert decision.card.status is LinkStatus.DENIED
    assert reason.startswith("not your account x") and len(reason) == 300
    assert messenger.decisions[0].reason == reason
    assert (await audit.recent(GUILD))[0].detail == {"name": "rookfall", "reason": reason}


async def test_deny_without_a_reason(
    approvals: ApprovalService, linking: LinkService, profiles: ProfileService, audit: AuditRepo,
    messenger: FakeMessenger, aoe2: FakeGame, server: None,
) -> None:
    request_id = await _request(linking, profiles, aoe2)
    decision = await approvals.decide(GUILD, request_id, moderator_id=MODERATOR, approve=False, reason="   ")
    assert (decision.card.status, decision.card.deny_reason) == (LinkStatus.DENIED, None)
    assert (await audit.recent(GUILD))[0].detail == {"name": "rookfall"}


async def test_only_the_first_decision_counts(
    approvals: ApprovalService, linking: LinkService, profiles: ProfileService, messenger: FakeMessenger,
    aoe2: FakeGame, server: None,
) -> None:
    request_id = await _request(linking, profiles, aoe2)
    await approvals.decide(GUILD, request_id, moderator_id=MODERATOR, approve=True)

    late = await approvals.decide(GUILD, request_id, moderator_id=8, approve=False, reason="too late")

    assert late.outcome is Outcome.ALREADY_DECIDED
    assert (late.card.status, late.card.reviewed_by) == (LinkStatus.ACTIVE, MODERATOR)
    assert len(messenger.decisions) == 1 and len(messenger.card_updates) == 1


async def test_requests_that_are_gone_or_belong_elsewhere(
    approvals: ApprovalService, linking: LinkService, profiles: ProfileService, aoe2: FakeGame, server: None,
) -> None:
    request_id = await _request(linking, profiles, aoe2)

    assert await approvals.decide(GUILD, 999, moderator_id=MODERATOR, approve=True) == Decision(Outcome.GONE)
    # A request ID from one server cannot be decided from another.
    foreign = await approvals.decide(OTHER_GUILD, request_id, moderator_id=MODERATOR, approve=True)
    assert foreign.outcome is Outcome.GONE
    assert (await linking.state(GUILD, USER, "aoe2")).here.status is LinkStatus.PENDING


async def test_a_request_withdrawn_during_the_decision_is_gone(
    approvals: ApprovalService, linking: LinkService, profiles: ProfileService, links: LinkRepo,
    aoe2: FakeGame, server: None, monkeypatch: pytest.MonkeyPatch,
) -> None:
    request_id = await _request(linking, profiles, aoe2)
    decide = links.decide

    async def withdrawn_meanwhile(*args: object, **kwargs: object) -> bool:
        await links.delete_guild_link(request_id)
        return await decide(*args, **kwargs)

    monkeypatch.setattr(links, "decide", withdrawn_meanwhile)
    assert (await approvals.decide(GUILD, request_id, moderator_id=MODERATOR, approve=True)).outcome is Outcome.GONE


async def test_a_decision_without_a_card_still_reaches_the_member(
    approvals: ApprovalService, linking: LinkService, profiles: ProfileService, guilds: GuildRepo,
    messenger: FakeMessenger, aoe2: FakeGame,
) -> None:
    request_id = await _request(linking, profiles, aoe2)  # no mod channel, so no card was posted

    decision = await approvals.decide(GUILD, request_id, moderator_id=MODERATOR, approve=True)

    assert decision.outcome is Outcome.DECIDED
    assert messenger.card_updates == [] and len(messenger.decisions) == 1


# -- looking requests up ------------------------------------------------------------


async def test_request_for_message(
    approvals: ApprovalService, linking: LinkService, profiles: ProfileService, aoe2: FakeGame, server: None,
) -> None:
    request_id = await _request(linking, profiles, aoe2)

    found = await approvals.request_for_message(GUILD, 9001)
    assert found is not None and found.guild_link.id == request_id
    assert await approvals.request_for_message(OTHER_GUILD, 9001) is None
    assert await approvals.request_for_message(GUILD, 1234) is None


async def test_pending_lists_waiting_requests_oldest_first(
    approvals: ApprovalService, linking: LinkService, profiles: ProfileService, aoe2: FakeGame,
    server: None, clock: FakeClock,
) -> None:
    assert await approvals.pending(GUILD) == []

    first = await _request(linking, profiles, aoe2, user_id=RIVAL, account_id="2002")
    clock.advance(minutes=5)
    await _request(linking, profiles, aoe2)
    await _request(linking, profiles, aoe2, user_id=300, account_id="3003", guild_id=OTHER_GUILD)
    assert [card.player_name for card in await approvals.pending(GUILD)] == ["tallpine", "rookfall"]

    await approvals.decide(GUILD, first, moderator_id=MODERATOR, approve=True)
    assert [card.player_name for card in await approvals.pending(GUILD)] == ["rookfall"]


# -- what the card warns about ------------------------------------------------------


async def test_card_warnings(
    approvals: ApprovalService, linking: LinkService, profiles: ProfileService, guilds: GuildRepo,
    aoe2: FakeGame, server: None,
) -> None:
    await guilds.set_approval_required(OTHER_GUILD, False)
    await _request(linking, profiles, aoe2, user_id=RIVAL)
    await _request(linking, profiles, aoe2, user_id=300, guild_id=OTHER_GUILD)
    denied = await _request(linking, profiles, aoe2, user_id=NEW_ACCOUNT)
    await approvals.decide(GUILD, denied, moderator_id=MODERATOR, approve=False, reason="**no**")
    await linking.use_here(GUILD, NEW_ACCOUNT, aoe2, match_posts=False)

    cards = {card.user_id: card for card in await approvals.pending(GUILD)}

    assert cards[RIVAL].warnings == (
        f"This account is already claimed in this server by <@{NEW_ACCOUNT}>.",
        "Someone in another server has linked this account too.",
    )
    claimed, elsewhere, denied_before, new_account = cards[NEW_ACCOUNT].warnings
    assert claimed == f"This account is already claimed in this server by <@{RIVAL}>."
    assert elsewhere == "Someone in another server has linked this account too."
    assert denied_before.startswith("A request by this member was denied on <t:")
    assert denied_before.endswith(": \\*\\*no\\*\\*")
    assert new_account == "This Discord account is less than 30 days old."


async def test_a_denied_claim_is_not_a_competing_claim(
    approvals: ApprovalService, linking: LinkService, profiles: ProfileService, aoe2: FakeGame, server: None,
) -> None:
    denied = await _request(linking, profiles, aoe2, user_id=RIVAL)
    await approvals.decide(GUILD, denied, moderator_id=MODERATOR, approve=False)
    await _request(linking, profiles, aoe2, user_id=OLD_ACCOUNT)

    [card] = await approvals.pending(GUILD)
    assert card.warnings == ()


async def test_card_for_a_game_the_bot_no_longer_serves(
    cards: RequestCards, links: LinkRepo, players: PlayerRepo, guilds: GuildRepo,
) -> None:
    await guilds.ensure(GUILD)
    player = await players.upsert("dota2", "5", "oldtimer")
    link = await links.create_link(OLD_ACCOUNT, "dota2", player.id)
    request = await links.request(link.id, GUILD, status=LinkStatus.PENDING, match_posts=False)

    card = await cards.build(await links.details(request.id))

    assert (card.game_name, card.profile_url, card.summary, card.warnings) == ("dota2", "", (), ())


async def test_card_summary_survives_an_unreadable_stored_profile(
    cards: RequestCards, linking: LinkService, profiles: ProfileService, links: LinkRepo, players: PlayerRepo,
    aoe2: FakeGame, server: None, registry: GameRegistry,
) -> None:
    request_id = await _request(linking, profiles, aoe2, user_id=OLD_ACCOUNT)
    details = await links.details(request_id)
    await players.save_profile(details.player.id, {"shape": "unknown"}, "rookfall")

    assert (await cards.build(details)).summary == ()


# -- reminders ----------------------------------------------------------------------


async def test_remind_tells_each_server_once_a_day(
    approvals: ApprovalService, linking: LinkService, profiles: ProfileService, guilds: GuildRepo,
    messenger: FakeMessenger, aoe2: FakeGame, server: None, clock: FakeClock,
) -> None:
    await guilds.set_mod_channel(OTHER_GUILD, 60)
    await _request(linking, profiles, aoe2)
    await _request(linking, profiles, aoe2, user_id=RIVAL, account_id="2002")
    await _request(linking, profiles, aoe2, user_id=300, account_id="3003", guild_id=OTHER_GUILD)
    await _request(linking, profiles, aoe2, user_id=400, account_id="3003", guild_id=3)  # no mod channel
    messenger.notices.clear()

    assert await approvals.remind() == 0  # nothing has waited a day yet

    clock.advance(hours=25)
    assert await approvals.remind() == 2
    assert messenger.notices == [
        (MOD_CHANNEL, "2 link requests have been waiting for more than a day. Use `/requests` to review."),
        (60, "1 link request has been waiting for more than a day. Use `/requests` to review."),
    ]

    clock.advance(hours=2)
    assert await approvals.remind() == 0  # already reminded today
    clock.advance(hours=23)
    assert await approvals.remind() == 2


async def test_a_daily_run_that_comes_a_little_early_still_reminds(
    approvals: ApprovalService, linking: LinkService, profiles: ProfileService, aoe2: FakeGame, server: None,
    clock: FakeClock,
) -> None:
    await _request(linking, profiles, aoe2)
    clock.advance(hours=25)
    assert await approvals.remind() == 1

    clock.advance(hours=23, minutes=59)  # the next day's run, a minute early
    assert await approvals.remind() == 1


async def test_a_reminder_that_cannot_be_posted_is_tried_again(
    approvals: ApprovalService, linking: LinkService, profiles: ProfileService, messenger: FakeMessenger,
    aoe2: FakeGame, server: None, clock: FakeClock,
) -> None:
    await _request(linking, profiles, aoe2)
    clock.advance(hours=25)

    messenger.dead_channels.add(MOD_CHANNEL)
    assert await approvals.remind() == 0
    messenger.dead_channels.clear()
    assert await approvals.remind() == 1


# -- requests without a card ---------------------------------------------------------


async def test_waiting_requests_without_a_card_get_one(
    approvals: ApprovalService, guilds: GuildRepo, links: LinkRepo, players: PlayerRepo,
    linking: LinkService, profiles: ProfileService, messenger: FakeMessenger, aoe2: FakeGame, server: None,
) -> None:
    with_card = await _request(linking, profiles, aoe2)  # posted when it was made
    await guilds.enable_game(OTHER_GUILD, "aoe2", 71)  # no mod channel there
    for user_id, account_id, guild_id, status in (
        (RIVAL, "1002", GUILD, LinkStatus.PENDING),
        (300, "1003", GUILD, LinkStatus.ACTIVE),
        (400, "1004", OTHER_GUILD, LinkStatus.PENDING),
    ):
        player = await players.upsert("aoe2", account_id, f"player {account_id}")
        link = await links.create_link(user_id, "aoe2", player.id)
        await links.request(link.id, guild_id, status=status, match_posts=False)
    del messenger.cards[:]

    assert await approvals.post_missing_cards() == 1

    [(channel_id, card)] = messenger.cards
    assert (channel_id, card.user_id, card.status) == (MOD_CHANNEL, RIVAL, LinkStatus.PENDING)
    assert await approvals.request_for_message(GUILD, 9002) is not None  # its buttons work
    assert (await links.details(with_card)).guild_link.mod_message_id == 9001

    assert await approvals.post_missing_cards() == 0  # nothing is posted twice
    assert len(messenger.cards) == 1


async def test_a_card_that_cannot_be_posted_is_tried_again(
    approvals: ApprovalService, links: LinkRepo, players: PlayerRepo, messenger: FakeMessenger, server: None,
) -> None:
    player = await players.upsert("aoe2", "1001", "rookfall")
    link = await links.create_link(USER, "aoe2", player.id)
    await links.request(link.id, GUILD, status=LinkStatus.PENDING, match_posts=False)
    messenger.dead_channels.add(MOD_CHANNEL)

    assert await approvals.post_missing_cards() == 0

    messenger.dead_channels.clear()
    assert await approvals.post_missing_cards() == 1
