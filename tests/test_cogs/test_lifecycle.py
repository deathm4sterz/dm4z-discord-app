from __future__ import annotations

import logging

import discord
import pytest

from dm4z_bot.cogs import lifecycle
from dm4z_bot.cogs.lifecycle import WELCOME, Lifecycle
from dm4z_bot.core.models import LinkStatus
from dm4z_bot.db.database import Database
from dm4z_bot.services.container import Services
from dm4z_bot.ui.base import FAILURE
from dm4z_bot.ui.link_flow import start_link
from tests.support.discord_fakes import (
    FakeBot,
    FakeChannel,
    FakeContext,
    FakeGuild,
    FakeInteraction,
    FakeMember,
    Session,
    message,
)
from tests.support.fakes import FakeMessenger

GUILD, OTHER_GUILD, USER = 1, 2, 100
MOD_CHANNEL, AOE2_CHANNEL = 50, 70


@pytest.fixture
def bot(services: Services) -> FakeBot:
    bot = FakeBot(FakeGuild(GUILD))
    bot.services = services
    lifecycle.setup(bot)
    return bot


@pytest.fixture
def cog(bot: FakeBot) -> Lifecycle:
    return bot.cogs["Lifecycle"]


# -- servers -------------------------------------------------------------------------


async def test_ready_records_which_servers_the_bot_is_in(services: Services, cog: Lifecycle) -> None:
    await services.guilds.ensure(OTHER_GUILD)  # the bot was removed from this one while it was offline

    await cog.on_ready()

    assert (await services.guilds.get(GUILD)).active is True
    assert (await services.guilds.get(OTHER_GUILD)).active is False


async def _waiting_request(services: Services) -> None:
    await services.guilds.set_mod_channel(GUILD, MOD_CHANNEL)
    player = await services.players.upsert("aoe2", "1001", "rookfall")
    link = await services.links.create_link(USER, "aoe2", player.id)
    await services.links.request(link.id, GUILD, status=LinkStatus.PENDING, match_posts=False)


async def test_ready_posts_cards_for_requests_that_have_none(
    services: Services, messenger: FakeMessenger, cog: Lifecycle, caplog: pytest.LogCaptureFixture,
) -> None:
    await _waiting_request(services)

    with caplog.at_level(logging.INFO, logger="dm4z_bot.cogs.lifecycle"):
        await cog.on_ready()
        await cog.on_ready()  # Discord sends this again after a reconnect

    assert [(channel_id, card.user_id) for channel_id, card in messenger.cards] == [(MOD_CHANNEL, USER)]
    assert [record.getMessage() for record in caplog.records] == [
        "Ready in 1 server(s)", "Posted 1 card(s) for link requests that had none", "Ready in 1 server(s)",
    ]


async def test_ready_survives_cards_that_cannot_be_built(
    services: Services, cog: Lifecycle, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    async def broken() -> int:
        raise RuntimeError("database is locked")

    monkeypatch.setattr(services.approvals, "post_missing_cards", broken)
    with caplog.at_level(logging.ERROR, logger="dm4z_bot.cogs.lifecycle"):
        await cog.on_ready()

    assert caplog.records[0].getMessage() == "Cards for waiting link requests could not be posted"
    assert (await services.guilds.get(GUILD)).active is True


async def test_joining_a_server_points_admins_to_setup(
    services: Services, messenger: FakeMessenger, cog: Lifecycle,
) -> None:
    await services.guilds.set_active(OTHER_GUILD, False)

    await cog.on_guild_join(FakeGuild(OTHER_GUILD, system_channel=FakeChannel(30)))
    assert (await services.guilds.get(OTHER_GUILD)).active is True
    assert messenger.notices == [(30, WELCOME)]

    await cog.on_guild_join(FakeGuild(3))  # no system channel
    assert (await services.guilds.get(3)).active is True
    assert len(messenger.notices) == 1


async def test_being_removed_marks_the_server_inactive(services: Services, cog: Lifecycle) -> None:
    await services.guilds.ensure(GUILD)
    await cog.on_guild_remove(FakeGuild(GUILD))
    assert (await services.guilds.get(GUILD)).active is False


async def test_a_member_who_leaves_stops_using_their_links(
    services: Services, messenger: FakeMessenger, cog: Lifecycle, caplog: pytest.LogCaptureFixture,
) -> None:
    await services.guilds.set_mod_channel(GUILD, MOD_CHANNEL)
    await services.guilds.enable_game(GUILD, "aoe2", AOE2_CHANNEL)
    session = Session(USER, channel_id=AOE2_CHANNEL)
    step = session.command()
    await start_link(services, step, player="1001")
    await session.click(step.last.view, "Yes, link it")
    guild = FakeGuild(GUILD)

    with caplog.at_level(logging.INFO, logger="dm4z_bot.cogs.lifecycle"):
        await cog.on_member_remove(FakeMember(USER, guild=guild))
        await cog.on_member_remove(FakeMember(200, guild=guild))  # had nothing linked

    assert (await services.linking.state(GUILD, USER, "aoe2")).here is None
    assert messenger.card_updates[-1][1].withdrawn == "The member left the server."
    assert len(caplog.records) == 1


# -- commands and clicks ---------------------------------------------------------------


async def test_command_usage_is_counted(services: Services, db: Database, cog: Lifecycle) -> None:
    await cog.on_application_command_completion(FakeContext(Session(USER).command(), command="link"))

    outside = FakeContext(Session(USER).command(), command="link")
    outside.guild_id = None  # a command used outside a server is not counted
    await cog.on_application_command_completion(outside)

    rows = await db.fetch_all("SELECT guild_id, user_id, command FROM command_usage")
    assert rows == [{"guild_id": GUILD, "user_id": USER, "command": "link"}]


async def test_a_failed_command_is_logged_and_answered(cog: Lifecycle, caplog: pytest.LogCaptureFixture) -> None:
    ctx = FakeContext(Session(USER).command(), command="profile")
    with caplog.at_level(logging.ERROR, logger="dm4z_bot.cogs.lifecycle"):
        await cog.on_application_command_error(ctx, RuntimeError("boom"))

    assert ctx.responses == [{"content": FAILURE, "ephemeral": True}]
    assert caplog.records[0].getMessage() == "/profile failed"

    ctx.respond_fails = True
    await cog.on_application_command_error(ctx, RuntimeError("boom"))  # must not raise
    assert len(ctx.responses) == 1


async def test_a_click_on_an_expired_menu_is_answered(cog: Lifecycle) -> None:
    click = FakeInteraction(
        message=message(), data={"custom_id": "dm4z:menu:setup:0f3a9c1d2b4e5f60:1"},
        kind=discord.InteractionType.component,
    )
    await cog.on_interaction(click)
    assert click.last.content == "This menu has expired. Use `/setup` to open it again."

    command = FakeInteraction()
    await cog.on_interaction(command)
    assert command.screens == []
