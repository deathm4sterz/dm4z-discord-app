from __future__ import annotations

import pytest

from dm4z_bot.core.models import LinkStatus, MatchFilter, MatchPostMode
from dm4z_bot.services.container import Services
from dm4z_bot.ui.accounts import show_accounts
from dm4z_bot.ui.link_flow import start_link
from tests.support.discord_fakes import FakeInteraction, Session, labels
from tests.support.fakes import FakeMessenger

GUILD, OTHER_GUILD = 1, 2
MOD_CHANNEL, AOE2_CHANNEL, CS2_CHANNEL = 50, 70, 71
USER, MODERATOR = 100, 7
CS2_ID = "76561190000000001"


@pytest.fixture
async def server(services: Services) -> None:
    """Approval off, AoE2 with match posts allowed, and CS2."""
    await services.guilds.set_mod_channel(GUILD, MOD_CHANNEL)
    await services.guilds.set_approval_required(GUILD, False)
    await services.guilds.enable_game(GUILD, "aoe2", AOE2_CHANNEL)
    await services.guilds.set_match_policy(GUILD, "aoe2", MatchPostMode.MEMBER_OFF, MatchFilter.ALL)
    await services.guilds.enable_game(GUILD, "cs2", CS2_CHANNEL)


@pytest.fixture
def member() -> Session:
    return Session(USER, guild_id=GUILD, channel_id=AOE2_CHANNEL)


async def _link(services: Services, session: Session, player: str = "1001", game: str = "aoe2") -> None:
    step = session.command()
    await start_link(services, step, game=game, player=player)
    await session.click(step.last.view, "Yes, link it")


async def _open(services: Services, session: Session) -> FakeInteraction:
    command = session.command()
    await show_accounts(services, command)
    return command


def _field(interaction: FakeInteraction, game: str = "Age of Empires II") -> str:
    return next(item.value for item in interaction.last.embed.fields if item.name == game)


# -- the list ------------------------------------------------------------------------


async def test_nothing_linked_yet(services: Services, member: Session, server: None) -> None:
    opened = await _open(services, member)

    assert (opened.last.how, opened.last.ephemeral) == ("send", True)
    assert opened.last.embed.description == "You have not linked a game account yet."
    assert labels(opened.last.view) == ["Link account"]

    started = await member.click(opened.last.view, "Link account")
    assert started.modal.title == "Link Age of Empires II"


async def test_one_account_is_selected_straight_away(services: Services, member: Session, server: None) -> None:
    await _link(services, member)

    opened = await _open(services, member)

    assert _field(opened).endswith("Active\nMatch posts: off")
    assert labels(opened.last.view) == [
        "Stop using here", "Match posts: switch on", "Change account", "Unlink everywhere",
    ]


async def test_several_accounts_need_a_pick(services: Services, member: Session, server: None) -> None:
    await _link(services, member)
    await _link(services, member, CS2_ID, "cs2")

    opened = await _open(services, member)
    assert labels(opened.last.view) == ["Pick an account to manage"]

    picked = await member.click(opened.last.view, "Pick an account to manage", "cs2")
    assert labels(picked.last.view) == [
        "Pick an account to manage", "Stop using here", "Change account", "Unlink everywhere",
    ]
    selected = picked.last.view.children[0].options
    assert [(option.value, option.default) for option in selected] == [("aoe2", False), ("cs2", True)]


# -- match posts ---------------------------------------------------------------------


async def test_match_posts_can_be_switched(services: Services, member: Session, server: None) -> None:
    await _link(services, member)
    opened = await _open(services, member)

    on = await member.click(opened.last.view, "Match posts: switch on")
    assert (on.last.how, on.last.content) == ("edit", None)
    assert _field(on).endswith("Match posts: on")

    off = await member.click(on.last.view, "Match posts: switch off")
    assert _field(off).endswith("Match posts: off")


async def test_match_posts_switched_off_by_a_moderator_stay_off(
    services: Services, member: Session, server: None,
) -> None:
    await _link(services, member)
    opened = await _open(services, member)
    here = (await services.linking.state(GUILD, USER, "aoe2")).here
    await services.links.lock_match_posts(here.id, MODERATOR)

    stale = await member.click(opened.last.view, "Match posts: switch on")  # the menu was opened before the lock
    assert stale.last.content == "A moderator switched your match posts off in this server."
    assert _field(stale).endswith("Match posts: off (switched off by a moderator)")
    switch = next(item for item in stale.last.view.children if item.label.startswith("Match posts"))
    assert switch.disabled is True


# -- this server ---------------------------------------------------------------------


async def test_stop_using_here_and_use_again(services: Services, member: Session, server: None) -> None:
    await _link(services, member)
    opened = await _open(services, member)

    stopped = await member.click(opened.last.view, "Stop using here")
    assert stopped.response.deferred == {"ephemeral": False, "invisible": True}
    assert _field(stopped).endswith("Not used in this server")
    assert labels(stopped.last.view) == ["Use in this server", "Change account", "Unlink everywhere"]

    used = await member.click(stopped.last.view, "Use in this server")
    assert used.last.content == "✅ You are linked as **rookfall** in this server."


async def test_a_waiting_request_can_be_cancelled(
    services: Services, messenger: FakeMessenger, member: Session, server: None,
) -> None:
    await services.guilds.set_approval_required(GUILD, True)
    await _link(services, member)

    opened = await _open(services, member)
    assert "Waiting for a moderator" in _field(opened)
    assert labels(opened.last.view)[0] == "Cancel request"

    cancelled = await member.click(opened.last.view, "Cancel request")
    assert _field(cancelled).endswith("Not used in this server")
    assert messenger.card_updates[-1][1].withdrawn == "The member withdrew this request."


async def test_a_denied_request_can_be_asked_again(services: Services, member: Session, server: None) -> None:
    await services.guilds.set_approval_required(GUILD, True)
    await _link(services, member)
    request = (await services.approvals.pending(GUILD))[0]
    await services.approvals.decide(GUILD, request.guild_link_id, moderator_id=MODERATOR, approve=False)

    opened = await _open(services, member)
    assert labels(opened.last.view) == ["Ask again", "Change account", "Unlink everywhere"]

    asked = await member.click(opened.last.view, "Ask again")
    assert asked.last.content.startswith("📨 Your request to link **rookfall** was sent")


async def test_a_game_that_is_off_here_cannot_be_used_or_changed(
    services: Services, member: Session, server: None,
) -> None:
    await services.guilds.enable_game(OTHER_GUILD, "aoe2", 80)
    await _link(services, Session(USER, guild_id=OTHER_GUILD, channel_id=80))
    await services.guilds.disable_game(GUILD, "aoe2")
    opened = await _open(services, member)
    problem = "Age of Empires II is not set up in this server. Set up here: Counter-Strike 2."

    assert (await member.click(opened.last.view, "Use in this server")).last.content == problem
    assert (await member.click(opened.last.view, "Change account")).last.content == problem


# -- changing and unlinking ----------------------------------------------------------


async def test_change_account_restarts_the_search(services: Services, member: Session, server: None) -> None:
    await _link(services, member)
    opened = await _open(services, member)

    change = await member.click(opened.last.view, "Change account")
    found = await member.submit(change.modal, "tallpine", on=change.message)
    assert found.response.deferred == {"ephemeral": False, "invisible": True}
    done = await member.click(found.last.view, "Yes, link it")

    assert done.last.content == "✅ You are linked as **tallpine** in this server."
    assert (await services.linking.state(GUILD, USER, "aoe2")).player.account_id == "2002"


async def test_unlink_everywhere_asks_first(services: Services, member: Session, server: None) -> None:
    await _link(services, member)
    opened = await _open(services, member)

    asked = await member.click(opened.last.view, "Unlink everywhere")
    assert asked.last.content.startswith("Unlink your Age of Empires II account in every server?")
    assert asked.last.embed is None
    assert labels(asked.last.view) == ["Yes, unlink everywhere", "Keep it"]

    kept = await member.click(asked.last.view, "Keep it")
    assert _field(kept).endswith("Match posts: off")

    gone = await member.click(asked.last.view, "Yes, unlink everywhere")
    assert gone.last.content == "Your Age of Empires II account was unlinked everywhere."
    assert gone.last.embed.description == "You have not linked a game account yet."
    assert (await services.linking.state(GUILD, USER, "aoe2")).link is None


async def test_status_after_linking_with_approval(services: Services, member: Session, server: None) -> None:
    await services.guilds.set_approval_required(GUILD, True)
    await _link(services, member)
    assert (await services.linking.state(GUILD, USER, "aoe2")).here.status is LinkStatus.PENDING
