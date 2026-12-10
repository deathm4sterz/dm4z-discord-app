from __future__ import annotations

from types import SimpleNamespace

import discord
import pytest

from dm4z_bot.cogs import members, staff
from dm4z_bot.cogs.common import game_choices, mode_choices
from dm4z_bot.cogs.members import MemberCommands
from dm4z_bot.cogs.staff import StaffCommands
from dm4z_bot.core.models import LinkStatus
from dm4z_bot.services.container import Services
from tests.support.discord_fakes import FakeBot, FakeContext, FakeMember, Session

GUILD, AOE2_CHANNEL, CS2_CHANNEL = 1, 70, 71
USER, OTHER, ADMIN = 100, 200, 7


@pytest.fixture
def bot(services: Services) -> FakeBot:
    bot = FakeBot()
    bot.services = services
    members.setup(bot)
    staff.setup(bot)
    return bot


@pytest.fixture
def member_commands(bot: FakeBot) -> MemberCommands:
    return bot.cogs["MemberCommands"]


@pytest.fixture
def staff_commands(bot: FakeBot) -> StaffCommands:
    return bot.cogs["StaffCommands"]


@pytest.fixture
async def server(services: Services) -> None:
    await services.guilds.set_approval_required(GUILD, False)
    await services.guilds.enable_game(GUILD, "aoe2", AOE2_CHANNEL)
    await services.guilds.enable_game(GUILD, "cs2", CS2_CHANNEL)


def _ctx(user_id: int = USER, *, permissions: discord.Permissions | None = None) -> FakeContext:
    return FakeContext(Session(user_id, channel_id=AOE2_CHANNEL, permissions=permissions).command())


def test_setup_gives_each_cog_the_services(
    services: Services, member_commands: MemberCommands, staff_commands: StaffCommands,
) -> None:
    assert member_commands.services is services
    assert staff_commands.services is services


def test_commands_are_registered_for_servers_only(
    member_commands: MemberCommands, staff_commands: StaffCommands,
) -> None:
    commands = (*member_commands.get_commands(), *staff_commands.get_commands())
    registered = {command.name: command for command in commands}

    assert sorted(registered) == [
        "Game profile", "accounts", "help", "leaderboard", "link", "links", "live", "profile", "requests", "setup",
    ]
    assert all(command.contexts == {discord.InteractionContextType.guild} for command in registered.values())
    assert registered["requests"].default_member_permissions == discord.Permissions(manage_roles=True)
    assert registered["links"].default_member_permissions == discord.Permissions(manage_roles=True)
    assert registered["setup"].default_member_permissions == discord.Permissions(manage_guild=True)
    assert registered["link"].default_member_permissions is None


# -- member commands -----------------------------------------------------------------


async def test_link_accounts_and_profile(member_commands: MemberCommands, server: None) -> None:
    link = _ctx()
    await MemberCommands.link.callback(member_commands, link, None, "1001")
    assert link.interaction.last.embed.title == "Is this you? (Age of Empires II)"
    await Session(USER).click(link.interaction.last.view, "Yes, link it")

    accounts = _ctx()
    await MemberCommands.accounts.callback(member_commands, accounts)
    assert accounts.interaction.last.embed.title == "Your game accounts"

    profile = _ctx()
    await MemberCommands.profile.callback(member_commands, profile, None, None, None)
    assert profile.interaction.last.content == f"<@{USER}> · Age of Empires II"
    assert profile.interaction.response.deferred == {"ephemeral": False, "invisible": True}

    looked_up = _ctx(OTHER)
    await MemberCommands.profile.callback(member_commands, looked_up, None, "aoe2", "tallpine")
    assert looked_up.interaction.last.embeds[0].title == "tallpine"

    right_click = _ctx(OTHER)
    await MemberCommands.game_profile.callback(member_commands, right_click, FakeMember(USER))
    assert right_click.interaction.last.content == f"<@{USER}> · Age of Empires II"
    assert right_click.interaction.response.deferred == {"ephemeral": True, "invisible": True}


async def test_live_lists_matches_in_progress(member_commands: MemberCommands, server: None) -> None:
    ctx = _ctx()
    await MemberCommands.live.callback(member_commands, ctx, "aoe2")

    assert ctx.interaction.last.ephemeral is True
    assert ctx.interaction.last.content.startswith("No match is in progress")


async def test_help_shows_what_the_caller_may_use(member_commands: MemberCommands) -> None:
    ctx = _ctx()
    await MemberCommands.help.callback(member_commands, ctx)

    reply = ctx.responses[0]
    assert reply["ephemeral"] is True
    listed = reply["embed"].fields[0].value
    assert [line.split(" · ")[0] for line in listed.splitlines()] == [
        "Right-click a member → Apps → **Game profile**", "`/accounts`", "`/help`", "`/leaderboard`", "`/link`",
        "`/live`", "`/profile`",
    ]
    assert len(reply["embed"].fields) == 1

    admin = _ctx(ADMIN, permissions=discord.Permissions.all())
    await MemberCommands.help.callback(member_commands, admin)
    staff_lines = admin.responses[0]["embed"].fields[1].value
    assert [line.split(" · ")[0] for line in staff_lines.splitlines()] == ["`/links`", "`/requests`", "`/setup`"]


async def test_game_suggestions(services: Services, bot: FakeBot, server: None) -> None:
    async def suggest(typed: str | None) -> list[tuple[str, str]]:
        ctx = SimpleNamespace(bot=bot, value=typed, interaction=SimpleNamespace(guild_id=GUILD))
        return [(choice.name, choice.value) for choice in await game_choices(ctx)]

    assert await suggest("") == [("Age of Empires II", "aoe2"), ("Counter-Strike 2", "cs2")]
    assert await suggest(None) == await suggest("")
    assert await suggest("Counter") == [("Counter-Strike 2", "cs2")]
    assert await suggest("aoe") == [("Age of Empires II", "aoe2")]
    assert await suggest("chess") == []


async def test_leaderboard_posts_the_board(member_commands: MemberCommands, server: None) -> None:
    ctx = _ctx()
    await MemberCommands.leaderboard.callback(member_commands, ctx, "aoe2", "team")

    assert ctx.interaction.last.ephemeral is False
    assert ctx.interaction.last.embed.title == "Age of Empires II leaderboard · Team"


async def test_ladder_suggestions(services: Services, bot: FakeBot, server: None) -> None:
    async def suggest(typed: str | None, game: str | None = None) -> list[tuple[str, str]]:
        ctx = SimpleNamespace(
            bot=bot, value=typed, options={"game": game} if game else {}, interaction=SimpleNamespace(guild_id=GUILD)
        )
        return [(choice.name, choice.value) for choice in await mode_choices(ctx)]

    assert await suggest("", "aoe2") == [("Solo", "solo"), ("Team", "team")]
    assert await suggest("te", "aoe2") == [("Team", "team")]
    assert await suggest(None) == [
        ("Age of Empires II: Solo", "solo"), ("Age of Empires II: Team", "team"),
        ("Counter-Strike 2: Solo", "solo"), ("Counter-Strike 2: Team", "team"),
    ]
    assert await suggest("solo", "chess") == [("Age of Empires II: Solo", "solo"), ("Counter-Strike 2: Solo", "solo")]


# -- staff commands ------------------------------------------------------------------


async def test_requests_and_setup(staff_commands: StaffCommands, server: None) -> None:
    moderator = _ctx(ADMIN, permissions=discord.Permissions(manage_roles=True))
    await StaffCommands.requests.callback(staff_commands, moderator)
    assert moderator.interaction.last.content == "No link requests are waiting."

    admin = _ctx(ADMIN, permissions=discord.Permissions(manage_guild=True))
    await StaffCommands.setup_panel.callback(staff_commands, admin)
    assert admin.interaction.last.embed.title == "Setup"


async def test_links_lists_the_servers_links(staff_commands: StaffCommands, services: Services, server: None) -> None:
    for user_id, account_id, status in ((USER, "1001", LinkStatus.ACTIVE), (ADMIN, "2002", LinkStatus.PENDING)):
        player = await services.players.upsert("aoe2", account_id, f"player {account_id}")
        link = await services.links.create_link(user_id, "aoe2", player.id)
        await services.links.request(link.id, GUILD, status=status, match_posts=False)

    everything = _ctx(ADMIN, permissions=discord.Permissions(manage_roles=True))
    await StaffCommands.links.callback(staff_commands, everything)
    assert everything.interaction.last.embed.footer.text == "All links · Page 1 of 1 · 2 links"

    narrowed = _ctx(ADMIN, permissions=discord.Permissions(manage_roles=True))
    await StaffCommands.links.callback(staff_commands, narrowed, SimpleNamespace(id=USER), "aoe2", "active")
    assert narrowed.interaction.last.embed.footer.text == "Active · Page 1 of 1 · 1 link"
    assert narrowed.interaction.last.embed.description.startswith(f"<@{USER}>")

    [choices] = [option.choices for option in StaffCommands.links.options if option.name == "status"]
    assert [(choice.name, choice.value) for choice in choices] == [
        ("All links", "all"), ("Active", "active"), ("Waiting for approval", "pending"), ("Denied", "denied"),
        ("Match posts on", "match_posts"),
    ]
