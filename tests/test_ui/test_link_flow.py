from __future__ import annotations

import pytest

from dm4z_bot.core.models import LinkStatus, MatchFilter, MatchPostMode
from dm4z_bot.games.http import UpstreamError
from dm4z_bot.services.container import Services
from dm4z_bot.services.linking import SEARCH_LIMIT, LinkResult
from dm4z_bot.services.resolve import NO_GAMES
from dm4z_bot.ui.link_flow import LinkPromptView, describe_result, start_link
from tests.support.discord_fakes import FakeInteraction, Session, labels, message
from tests.support.fakes import FakeGame, FakeMessenger

GUILD, OTHER_GUILD = 1, 2
MOD_CHANNEL, AOE2_CHANNEL, CS2_CHANNEL, LOBBY = 50, 70, 71, 99
USER, MODERATOR = 100, 7


@pytest.fixture
async def server(services: Services) -> None:
    """Approval on, a mod channel, AoE2 with match posts allowed, and CS2."""
    await services.guilds.set_mod_channel(GUILD, MOD_CHANNEL)
    await services.guilds.enable_game(GUILD, "aoe2", AOE2_CHANNEL)
    await services.guilds.set_match_policy(GUILD, "aoe2", MatchPostMode.MEMBER_OFF, MatchFilter.ALL)
    await services.guilds.enable_game(GUILD, "cs2", CS2_CHANNEL)


@pytest.fixture
def member() -> Session:
    return Session(USER, guild_id=GUILD, channel_id=AOE2_CHANNEL)


async def _link(services: Services, session: Session, player: str = "1001") -> FakeInteraction:
    """Go through the whole flow for one account and return the last step."""
    step = session.command()
    await start_link(services, step, player=player)
    return await session.click(step.last.view, "Yes, link it")


# -- the main path -------------------------------------------------------------------


async def test_link_through_the_form(
    services: Services, messenger: FakeMessenger, member: Session, server: None,
) -> None:
    command = member.command()
    await start_link(services, command)

    form = command.modal
    assert form.title == "Link Age of Empires II"
    assert (form.children[0].label, form.children[0].placeholder) == (
        "Player name, ID or profile link", "Your profile ID",
    )

    found = await member.submit(form, "rookfall")
    assert found.response.deferred == {"ephemeral": True, "invisible": False}
    assert found.last.embed.title == "Is this you? (Age of Empires II)"
    assert "**Solo:** 1432 · 310 W / 290 L" in found.last.embed.description
    assert labels(found.last.view) == ["Yes, link it", "Post my live matches: off", "Cancel"]

    switched = await member.click(found.last.view, "Post my live matches: off")
    assert labels(switched.last.view) == ["Yes, link it", "Post my live matches: on", "Cancel"]

    done = await member.click(switched.last.view, "Yes, link it")
    assert done.response.deferred == {"ephemeral": False, "invisible": True}
    assert done.last.content.startswith("📨 Your request to link **rookfall** was sent to this server's moderators.")
    assert done.last.view is None and done.last.embed is None

    (channel_id, card), = messenger.cards
    assert (channel_id, card.user_id, card.player_name, card.wants_match_posts) == (
        MOD_CHANNEL, USER, "rookfall", True,
    )


async def test_link_by_name_with_several_matches(services: Services, member: Session, server: None) -> None:
    await services.guilds.set_approval_required(GUILD, False)
    command = member.command()
    await start_link(services, command, player="rook")

    assert command.last.content == "2 players found. Pick yours:"
    options = command.last.view.children[0].options
    assert [(option.label, option.value, option.description) for option in options] == [
        ("rookfall", "1001", "1432 rating"), ("rookery", "3003", "990 rating"),
    ]

    wrong = await member.click(command.last.view, "Pick your account", "3003")
    assert "rookery" in wrong.last.embed.description
    assert labels(wrong.last.view) == ["Yes, link it", "Post my live matches: off", "Pick another", "Cancel"]

    again = await member.click(wrong.last.view, "Pick another")
    assert again.last.content == "2 players found. Pick yours:"

    right = await member.click(again.last.view, "Pick your account", "1001")
    done = await member.click(right.last.view, "Yes, link it")
    assert done.last.content == "✅ You are linked as **rookfall** in this server."
    assert (await services.linking.state(GUILD, USER, "aoe2")).here.status is LinkStatus.ACTIVE


async def test_cancel_links_nothing(services: Services, member: Session, server: None) -> None:
    command = member.command()
    await start_link(services, command, player="1001")

    cancelled = await member.click(command.last.view, "Cancel")

    assert cancelled.last.content == "Nothing was linked."
    assert (await services.linking.state(GUILD, USER, "aoe2")).link is None


async def test_a_game_without_match_data_has_no_match_post_switch(services: Services, server: None) -> None:
    member = Session(USER, channel_id=CS2_CHANNEL)
    command = member.command()
    await start_link(services, command)

    form = command.modal
    assert (form.title, form.children[0].label) == ("Link Counter-Strike 2", "ID or profile link")
    found = await member.submit(form, "76561190000000001")
    assert labels(found.last.view) == ["Yes, link it", "Cancel"]


async def test_match_posts_start_on_when_the_server_says_so(services: Services, member: Session, server: None) -> None:
    await services.guilds.set_match_policy(GUILD, "aoe2", MatchPostMode.MEMBER_ON, MatchFilter.ALL)
    command = member.command()
    await start_link(services, command, player="1001")
    assert labels(command.last.view)[1] == "Post my live matches: on"


# -- what can go wrong while searching -----------------------------------------------


async def test_search_problems(services: Services, aoe2: FakeGame, member: Session, server: None) -> None:
    async def search(text: str) -> str:
        command = member.command()
        await start_link(services, command, player=text)
        assert command.last.view is None
        return command.last.content

    assert await search("nobody") == (
        "No Age of Empires II player found for that. Check the spelling, "
        "or enter the profile ID or a link to the profile."
    )
    aoe2.error = UpstreamError("down")
    assert await search("rookfall") == (
        "The Age of Empires II data source is not answering right now. Try again in a few minutes."
    )
    aoe2.error = None
    for _ in range(SEARCH_LIMIT - 2):
        await services.linking.search(USER, aoe2, "rookfall")
    assert await search("rookfall") == "You are searching too fast. Try again in 60 seconds."


async def test_an_empty_form_is_rejected_by_the_game(services: Services, member: Session, server: None) -> None:
    command = member.command()
    await start_link(services, command)
    submitted = await member.submit(command.modal, None)
    assert submitted.last.content == "Enter a player name or a profile ID."


async def test_an_account_that_cannot_be_fetched(
    services: Services, aoe2: FakeGame, member: Session, server: None,
) -> None:
    command = member.command()
    await start_link(services, command, player="rook")

    del aoe2.profiles["3003"]
    gone = await member.click(command.last.view, "Pick your account", "3003")
    assert gone.last.content == "That Age of Empires II account does not exist any more."

    aoe2.error = UpstreamError("down")
    down = await member.click(command.last.view, "Pick your account", "1001")
    assert down.last.content.startswith("The Age of Empires II data source is not answering")


# -- a member who already has an account ---------------------------------------------


async def test_already_linked_here(services: Services, member: Session, server: None) -> None:
    await services.guilds.set_approval_required(GUILD, False)
    await _link(services, member)

    command = member.command()
    await start_link(services, command, player="2002")  # the typed player is ignored

    assert command.last.content.startswith("You are linked as **rookfall** (Age of Empires II) in this server.")
    assert command.last.view is None


async def test_a_waiting_request_can_be_cancelled(
    services: Services, messenger: FakeMessenger, member: Session, server: None,
) -> None:
    await _link(services, member)

    command = member.command()
    await start_link(services, command)
    assert command.last.content == "Your request to link **rookfall** (Age of Empires II) is waiting for a moderator."
    assert labels(command.last.view) == ["Cancel request", "Link a different account"]

    cancelled = await member.click(command.last.view, "Cancel request")
    assert cancelled.last.content == "Your request was withdrawn. Your account stays linked for other servers."
    assert (await services.linking.state(GUILD, USER, "aoe2")).here is None
    assert messenger.card_updates[-1][1].withdrawn == "The member withdrew this request."


async def test_a_denied_member_can_ask_again(
    services: Services, messenger: FakeMessenger, member: Session, server: None,
) -> None:
    await _link(services, member)
    request = (await services.approvals.pending(GUILD))[0]
    await services.approvals.decide(
        GUILD, request.guild_link_id, moderator_id=MODERATOR, approve=False, reason="prove it is *you*"
    )

    command = member.command()
    await start_link(services, command)
    assert command.last.content == (
        "A moderator denied your request to link **rookfall** (Age of Empires II). "
        "Reason: prove it is \\*you\\*\nYou can ask again or link a different account."
    )
    assert labels(command.last.view) == ["Ask again", "Link a different account"]

    asked = await member.click(command.last.view, "Ask again")
    assert asked.last.content.startswith("📨 Your request to link **rookfall** was sent")
    assert len(messenger.cards) == 2


async def test_a_denial_without_a_reason(services: Services, member: Session, server: None) -> None:
    await _link(services, member)
    request = (await services.approvals.pending(GUILD))[0]
    await services.approvals.decide(GUILD, request.guild_link_id, moderator_id=MODERATOR, approve=False)

    command = member.command()
    await start_link(services, command)
    assert command.last.content.startswith(
        "A moderator denied your request to link **rookfall** (Age of Empires II).\nYou can ask again"
    )


async def test_an_account_linked_in_another_server_can_be_used_here(
    services: Services, member: Session, server: None,
) -> None:
    await services.guilds.enable_game(OTHER_GUILD, "aoe2", 80)
    await _link(services, Session(USER, guild_id=OTHER_GUILD, channel_id=80))

    command = member.command()
    await start_link(services, command)
    assert command.last.content == (
        "You already linked **rookfall** (Age of Empires II) in another server. Use that account here?"
    )
    assert labels(command.last.view) == ["Use it here", "Link a different account"]

    different = await member.click(command.last.view, "Link a different account")
    assert different.modal.title == "Link Age of Empires II"

    used = await member.click(command.last.view, "Use it here")
    assert used.last.content.startswith("📨 Your request to link **rookfall** was sent")
    assert (await services.linking.state(GUILD, USER, "aoe2")).here.status is LinkStatus.PENDING


# -- which game ----------------------------------------------------------------------


async def test_the_game_is_asked_for_when_the_channel_does_not_say(services: Services, server: None) -> None:
    member = Session(USER, channel_id=LOBBY)
    command = member.command()
    await start_link(services, command, player="76561190000000001")

    assert command.last.content == "Which game do you want to link?"
    options = command.last.view.children[0].options
    assert [(option.label, option.value) for option in options] == [
        ("Age of Empires II", "aoe2"), ("Counter-Strike 2", "cs2"),
    ]

    picked = await member.click(command.last.view, "Which game?", "cs2")
    assert picked.last.embed.title == "Is this you? (Counter-Strike 2)"  # the typed player is carried along


async def test_a_game_that_is_not_set_up_is_explained(services: Services, member: Session) -> None:
    command = member.command()
    await start_link(services, command)
    assert (command.last.content, command.last.ephemeral) == (NO_GAMES, True)

    await services.guilds.enable_game(GUILD, "aoe2", AOE2_CHANNEL)
    command = member.command()
    await start_link(services, command, game="cs2")
    assert command.last.content == "Counter-Strike 2 is not set up in this server. Set up here: Age of Empires II."


# -- entry from other screens ----------------------------------------------------------


async def test_the_link_button_starts_the_flow(services: Services, member: Session, server: None) -> None:
    prompt = LinkPromptView(services, command="profile", game="cs2")
    assert labels(prompt) == ["Link account"]
    assert prompt.children[0].custom_id.startswith("dm4z:menu:profile:")

    clicked = await member.click(prompt, "Link account")
    assert clicked.modal.title == "Link Counter-Strike 2"


async def test_a_click_on_a_public_message_answers_privately(services: Services, member: Session, server: None) -> None:
    await _link(services, member)
    panel_click = FakeInteraction(member.user, channel_id=AOE2_CHANNEL, message=message(private=False))

    await start_link(services, panel_click)

    assert (panel_click.last.how, panel_click.last.ephemeral) == ("send", True)


# -- wording of the result -----------------------------------------------------------


def test_describe_result() -> None:
    assert describe_result(LinkResult(LinkStatus.ACTIVE, "rook_fall", False)) == (
        "✅ You are linked as **rook\\_fall** in this server."
    )
    no_channel = describe_result(LinkResult(LinkStatus.PENDING, "rookfall", False))
    assert "moderators have no review channel set up yet" in no_channel

    one = describe_result(LinkResult(LinkStatus.PENDING, "rookfall", True, pending_elsewhere=1))
    assert one.endswith("\nThe new account also needs approval again in another server.")
    two = describe_result(LinkResult(LinkStatus.ACTIVE, "rookfall", False, pending_elsewhere=2))
    assert two.endswith("\nThe new account also needs approval again in 2 other servers.")
