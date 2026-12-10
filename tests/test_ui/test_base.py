from __future__ import annotations

import logging

import discord
import pytest

from dm4z_bot.ui.base import (
    FAILURE,
    MENU_TIMEOUT,
    Form,
    Menu,
    PermanentView,
    answer_orphaned_click,
    defer_screen,
    on_private_menu,
    picked,
    report_failure,
    screen,
)
from tests.support.discord_fakes import FakeInteraction, FakeMember, Session, labels, message

COMPONENT = discord.InteractionType.component


def _click(*, private: bool = True, **kwargs: object) -> FakeInteraction:
    return FakeInteraction(message=message(private=private), kind=COMPONENT, **kwargs)


# -- where a screen appears ----------------------------------------------------------


async def test_a_command_gets_a_private_reply() -> None:
    interaction = FakeInteraction()
    assert on_private_menu(interaction) is False

    await screen(interaction, "hello <@5>")

    shown = interaction.last
    assert (shown.how, shown.content, shown.ephemeral) == ("send", "hello <@5>", True)
    assert shown.allowed_mentions.to_dict() == {"parse": []}


async def test_a_click_on_a_private_menu_replaces_that_menu() -> None:
    interaction = _click()
    embed = discord.Embed(title="Next")

    await screen(interaction, embed=embed)

    assert (interaction.last.how, interaction.last.content, interaction.last.embed) == ("edit", None, embed)


async def test_a_click_on_a_public_message_gets_a_private_reply() -> None:
    interaction = _click(private=False)
    await screen(interaction, "only for you")
    assert (interaction.last.how, interaction.last.ephemeral) == ("send", True)


async def test_after_deferring_the_pending_reply_is_filled_in() -> None:
    interaction = FakeInteraction()
    await defer_screen(interaction)
    assert interaction.response.deferred == {"ephemeral": True, "invisible": False}

    await screen(interaction, "done")
    assert (interaction.last.how, interaction.last.content, interaction.last.view) == ("edit_original", "done", None)


async def test_deferring_on_a_private_menu_keeps_the_menu_in_place() -> None:
    interaction = _click()
    await defer_screen(interaction)
    assert interaction.response.deferred == {"ephemeral": False, "invisible": True}

    public = _click(private=False)
    await defer_screen(public)
    assert public.response.deferred == {"ephemeral": True, "invisible": False}


# -- menus ---------------------------------------------------------------------------


async def test_menu_controls_carry_the_command_in_their_ids() -> None:
    async def handler(interaction: discord.Interaction) -> None:
        await screen(interaction, f"picked {picked(interaction)}")

    menu = Menu(command="accounts")
    button = menu.add_button("Go", handler, style=discord.ButtonStyle.danger, row=1, disabled=True)
    select = menu.add_select(handler, placeholder="Which?", options=[discord.SelectOption(label="A", value="a")])
    channels = menu.add_select(handler, placeholder="Where?", kind=discord.ComponentType.channel_select)
    roles = menu.add_select(handler, placeholder="Who?", kind=discord.ComponentType.role_select)

    assert menu.timeout == MENU_TIMEOUT
    assert labels(menu) == ["Go", "Which?", "Where?", "Who?"]
    stem = button.custom_id.rsplit(":", 1)[0]
    assert stem.startswith("dm4z:menu:accounts:")
    assert [item.custom_id for item in (button, select, channels, roles)] == [f"{stem}:{n}" for n in range(4)]
    assert (button.style, button.row, button.disabled) == (discord.ButtonStyle.danger, 1, True)
    assert channels.channel_types == [discord.ChannelType.text]
    assert roles.channel_types == []
    assert Menu(command="accounts").add_button("Go", handler).custom_id != button.custom_id  # unique per menu

    clicked = await Session().click(menu, "Which?", "a")
    assert clicked.last.content == "picked a"


async def test_a_public_menu_belongs_to_the_member_who_opened_it() -> None:
    reached: list[int] = []

    async def handler(interaction: discord.Interaction) -> None:
        reached.append(interaction.user.id)

    menu = Menu(command="profile", owner_id=100)
    menu.add_button("Go", handler)

    stranger = await Session(200).click(menu, "Go", private=False)
    assert (stranger.last.content, stranger.last.ephemeral) == (
        "Only the member who ran the command can use this menu.", True,
    )
    await Session(100).click(menu, "Go", private=False)
    assert reached == [100]


# -- clicks that nothing listens to ----------------------------------------------------


@pytest.mark.parametrize(
    ("custom_id", "expected"),
    [
        ("dm4z:menu:accounts:0f3a9c1d2b4e5f60:2", "This menu has expired. Use `/accounts` to open it again."),
        ("dm4z:request:approve", "These buttons no longer work."),
        ("0f3a9c1d2b4e5f60", "These buttons no longer work."),
    ],
)
async def test_an_orphaned_click_is_answered(custom_id: str, expected: str) -> None:
    interaction = _click(data={"custom_id": custom_id})

    assert await answer_orphaned_click(interaction) is True
    assert (interaction.last.how, interaction.last.content, interaction.last.view) == ("edit", expected, None)


async def test_other_interactions_are_left_alone() -> None:
    handled = _click(data={"custom_id": "dm4z:menu:link:aa:0"}, view=Menu(command="link"))
    command = FakeInteraction(data={"name": "link"})
    without_data = _click()

    assert await answer_orphaned_click(handled) is False
    assert await answer_orphaned_click(command) is False
    assert handled.screens == [] and command.screens == []
    assert await answer_orphaned_click(without_data) is True


# -- failures ------------------------------------------------------------------------


async def test_a_failure_is_logged_and_shown(caplog: pytest.LogCaptureFixture) -> None:
    interaction = FakeInteraction()
    with caplog.at_level(logging.ERROR, logger="dm4z_bot.ui.base"):
        await report_failure(interaction, RuntimeError("boom"))

    assert interaction.last.content == FAILURE
    assert caplog.records[0].exc_info[1].args == ("boom",)


async def test_a_failure_that_cannot_be_shown_is_swallowed() -> None:
    interaction = FakeInteraction(fail_edits=True)
    await interaction.response.defer()

    await report_failure(interaction, RuntimeError("boom"))

    assert interaction.screens == []


async def test_every_kind_of_control_reports_its_failures() -> None:
    error = RuntimeError("boom")
    for owner in (Menu(command="link"), PermanentView()):
        interaction = FakeInteraction(FakeMember())
        await owner.on_error(error, None, interaction)
        assert interaction.last.content == FAILURE

    interaction = FakeInteraction()
    await Form(title="Form").on_error(error, interaction)
    assert interaction.last.content == FAILURE
    assert PermanentView().timeout is None
