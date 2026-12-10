from __future__ import annotations

from dataclasses import replace

import discord
import pytest

from dm4z_bot.core.models import LinkStatus
from dm4z_bot.services.approvals import Decision, Outcome
from dm4z_bot.services.container import Services
from dm4z_bot.ui.link_flow import start_link
from dm4z_bot.ui.panel import ACCOUNTS_ID, LINK_ID, PanelView
from dm4z_bot.ui.requests import (
    APPROVE_ID,
    DENY_ID,
    NO_LONGER_OPEN,
    NOT_ALLOWED,
    RequestCardView,
    decide,
    describe_decision,
    show_queue,
)
from tests.support.discord_fakes import JOINED_AT, FakeGuild, FakeInteraction, FakeMember, Session, labels, message
from tests.support.fakes import FakeMessenger
from tests.test_ui.test_cards import CARD

GUILD = 1
MOD_CHANNEL, AOE2_CHANNEL, CS2_CHANNEL, LOBBY = 50, 70, 71, 99
USER, RIVAL, MODERATOR = 100, 200, 7
CARD_MESSAGE = 9001  # the first message the fake messenger posts
APPROVER_ROLE = 800


@pytest.fixture
async def server(services: Services) -> None:
    await services.guilds.set_mod_channel(GUILD, MOD_CHANNEL)
    await services.guilds.enable_game(GUILD, "aoe2", AOE2_CHANNEL)
    await services.guilds.enable_game(GUILD, "cs2", CS2_CHANNEL)


@pytest.fixture
def moderator() -> Session:
    return Session(MODERATOR, channel_id=MOD_CHANNEL, permissions=discord.Permissions(manage_roles=True))


async def _request(services: Services, user_id: int = USER, player: str = "1001") -> None:
    session = Session(user_id, channel_id=AOE2_CHANNEL)
    step = session.command()
    await start_link(services, step, player=player)
    await session.click(step.last.view, "Yes, link it")


async def _status(services: Services, user_id: int = USER) -> LinkStatus | None:
    here = (await services.linking.state(GUILD, user_id, "aoe2")).here
    return here.status if here else None


def _on_card(session: Session, view: RequestCardView, label: str, message_id: int = CARD_MESSAGE) -> object:
    return session.click(view, label, private=False, message_id=message_id)


# -- the card in the mod channel -----------------------------------------------------


async def test_the_card_buttons_have_fixed_ids(services: Services) -> None:
    view = RequestCardView(services)
    assert view.timeout is None
    assert [(item.label, item.custom_id) for item in view.children] == [("Approve", APPROVE_ID), ("Deny", DENY_ID)]


async def test_approve_from_the_card(
    services: Services, messenger: FakeMessenger, moderator: Session, server: None,
) -> None:
    await _request(services)

    clicked = await _on_card(moderator, RequestCardView(services), "Approve")

    assert clicked.response.deferred == {"ephemeral": True, "invisible": False}
    assert clicked.last.content == f"You approved <@{USER}>'s link. They were told by DM."
    assert await _status(services) is LinkStatus.ACTIVE
    assert messenger.card_updates[-1][1].reviewed_by == MODERATOR
    assert messenger.decisions[-1].approved is True


async def test_deny_from_the_card_asks_for_a_reason(
    services: Services, messenger: FakeMessenger, moderator: Session, server: None,
) -> None:
    await _request(services)
    messenger.closed_dms.add(USER)

    clicked = await _on_card(moderator, RequestCardView(services), "Deny")
    form = clicked.modal
    assert form.title == "Deny link request"
    assert (form.children[0].required, form.children[0].max_length) == (False, 300)
    assert form.to_dict()["components"][0]["components"][0]["required"] is False  # what Discord receives

    denied = await moderator.submit(form, "That is not your account.", on=message(private=False))
    assert denied.last.content == (
        f"You denied <@{USER}>'s link. Their DMs are closed, so `/accounts` will tell them."
    )
    assert (denied.last.how, denied.response.deferred["ephemeral"]) == ("edit_original", True)
    assert await _status(services) is LinkStatus.DENIED
    assert messenger.decisions[-1].reason == "That is not your account."


async def test_only_moderators_may_decide(services: Services, server: None) -> None:
    await _request(services)
    view = RequestCardView(services)

    for label in ("Approve", "Deny"):
        refused = await _on_card(Session(RIVAL), view, label)
        assert (refused.last.content, refused.last.ephemeral) == (NOT_ALLOWED, True)
    assert await _status(services) is LinkStatus.PENDING

    await services.guilds.set_approver_role(GUILD, APPROVER_ROLE)
    helper = Session(RIVAL, role_ids=(APPROVER_ROLE,))
    assert (await _on_card(helper, view, "Approve")).last.content.startswith("You approved")

    admin = Session(MODERATOR, permissions=discord.Permissions(manage_guild=True))
    assert (await _on_card(admin, view, "Approve")).last.content == NO_LONGER_OPEN  # already decided


async def test_a_card_without_an_open_request(services: Services, moderator: Session, server: None) -> None:
    view = RequestCardView(services)
    for label in ("Approve", "Deny"):
        clicked = await _on_card(moderator, view, label, message_id=4040)
        assert clicked.last.content == NO_LONGER_OPEN


async def test_the_second_of_two_decisions_is_told_who_was_first(
    services: Services, moderator: Session, server: None,
) -> None:
    await _request(services)
    request = (await services.approvals.pending(GUILD))[0]
    await decide(services, moderator.command(), request.guild_link_id, approve=True)

    late = Session(8, permissions=discord.Permissions(manage_roles=True)).command()
    await decide(services, late, request.guild_link_id, approve=False, reason="too late")

    assert late.last.content == f"This request was already approved by <@{MODERATOR}>."
    assert await _status(services) is LinkStatus.ACTIVE


async def test_deciding_a_request_that_was_withdrawn(services: Services, moderator: Session, server: None) -> None:
    command = moderator.command()
    await decide(services, command, 999, approve=True)
    assert command.last.content == NO_LONGER_OPEN


def test_describe_decision_without_a_known_reviewer() -> None:
    imported = replace(CARD, status=LinkStatus.DENIED)
    assert describe_decision(Decision(Outcome.ALREADY_DECIDED, imported)) == "This request was already denied."


# -- /requests -----------------------------------------------------------------------


async def test_the_queue_is_for_moderators(services: Services, server: None) -> None:
    command = Session(RIVAL).command()
    await show_queue(services, command)
    assert (command.last.content, command.last.ephemeral) == (NOT_ALLOWED, True)


async def test_an_empty_queue(services: Services, moderator: Session, server: None) -> None:
    command = moderator.command()
    await show_queue(services, command)
    assert (command.last.content, command.last.view) == ("No link requests are waiting.", None)


async def test_working_through_the_queue(
    services: Services, messenger: FakeMessenger, server: None,
) -> None:
    guild = FakeGuild(GUILD)
    guild.add_member(FakeMember(USER))
    moderator = Session(MODERATOR, permissions=discord.Permissions(manage_roles=True), guild=guild)
    await _request(services, USER, "1001")
    await _request(services, RIVAL, "2002")

    first = moderator.command()
    await show_queue(services, first)
    assert first.last.embed.footer.text == "Request 1 of 2"
    assert f"<@{USER}>" in first.last.embed.fields[0].value
    assert f"Joined this server <t:{int(JOINED_AT.timestamp())}:R>" in first.last.embed.fields[0].value
    assert labels(first.last.view) == ["Approve", "Deny", "Next"]

    second = await moderator.click(first.last.view, "Next")
    assert second.last.embed.footer.text == "Request 2 of 2"
    assert f"<@{RIVAL}>" in second.last.embed.fields[0].value
    assert "Joined this server" not in second.last.embed.fields[0].value  # not in the member cache
    wrapped = await moderator.click(second.last.view, "Next")
    assert wrapped.last.embed.footer.text == "Request 1 of 2"

    approved = await moderator.click(wrapped.last.view, "Approve")
    assert approved.last.content == f"You approved <@{USER}>'s link. They were told by DM."
    assert approved.last.embed.footer.text == "Request 1 of 1"
    assert labels(approved.last.view) == ["Approve", "Deny"]

    deny = await moderator.click(approved.last.view, "Deny")
    denied = await moderator.submit(deny.modal, None, on=deny.message)
    assert denied.last.content == (
        f"You denied <@{RIVAL}>'s link. They were told by DM.\nNo link requests are waiting."
    )
    assert (denied.last.embed, denied.last.view) == (None, None)
    assert messenger.decisions[-1].reason is None


async def test_the_queue_position_is_kept_in_range(services: Services, moderator: Session, server: None) -> None:
    await _request(services)
    command = moderator.command()
    await show_queue(services, command, position=5)
    assert command.last.embed.footer.text == "Request 1 of 1"


# -- the channel panel ---------------------------------------------------------------


async def test_the_panel_buttons_have_fixed_ids(services: Services) -> None:
    view = PanelView(services)
    assert view.timeout is None
    assert [(item.label, item.custom_id) for item in view.children] == [
        ("Link account", LINK_ID), ("My accounts", ACCOUNTS_ID),
    ]


async def test_the_panel_links_the_game_of_its_channel(services: Services, server: None) -> None:
    view = PanelView(services)

    in_cs2 = await Session(USER, channel_id=CS2_CHANNEL).click(view, "Link account", private=False)
    assert in_cs2.modal.title == "Link Counter-Strike 2"

    stray = await Session(USER, channel_id=LOBBY).click(view, "Link account", private=False)
    assert (stray.last.content, stray.last.ephemeral) == ("Which game do you want to link?", True)


async def test_the_panel_shows_my_accounts_privately(services: Services, server: None) -> None:
    clicked = await Session(USER, channel_id=AOE2_CHANNEL).click(PanelView(services), "My accounts", private=False)

    assert (clicked.last.how, clicked.last.ephemeral) == ("send", True)
    assert clicked.last.embed.title == "Your game accounts"


async def test_fake_interaction_guard() -> None:
    interaction = FakeInteraction()
    await interaction.response.defer()
    with pytest.raises(AssertionError):
        await interaction.response.defer()
