from __future__ import annotations

import discord
import pytest

from dm4z_bot.core.models import LinkStatus
from dm4z_bot.games.http import UpstreamError
from dm4z_bot.services.container import Services
from dm4z_bot.services.resolve import NO_GAMES
from dm4z_bot.ui.help import help_card
from dm4z_bot.ui.link_flow import start_link
from dm4z_bot.ui.profile import ProfileFlow
from tests.support.clock import FakeClock
from tests.support.discord_fakes import FakeInteraction, FakeMember, Session, labels
from tests.support.fakes import FakeGame

GUILD = 1
AOE2_CHANNEL, CS2_CHANNEL, LOBBY = 70, 71, 99
USER, OTHER = 100, 200
CS2_ID = "76561190000000001"
SOURCE_DOWN = "The Age of Empires II data source is not answering right now. Try again in a few minutes."


@pytest.fixture
async def server(services: Services) -> None:
    """Approval off, with AoE2 and CS2 set up."""
    await services.guilds.set_approval_required(GUILD, False)
    await services.guilds.enable_game(GUILD, "aoe2", AOE2_CHANNEL)
    await services.guilds.enable_game(GUILD, "cs2", CS2_CHANNEL)


@pytest.fixture
def member() -> Session:
    return Session(USER, channel_id=AOE2_CHANNEL)


async def _link(services: Services, user_id: int = USER, player: str = "1001", game: str = "aoe2") -> None:
    session = Session(user_id)
    step = session.command()
    await start_link(services, step, game=game, player=player)
    await session.click(step.last.view, "Yes, link it")


async def _profile(
    services: Services, session: Session, *, private: bool = False, **options: object
) -> FakeInteraction:
    command = session.command()
    await ProfileFlow(services, private=private).start(command, **options)
    return command


# -- a member's card -----------------------------------------------------------------


async def test_your_own_card_is_posted_in_the_channel(services: Services, member: Session, server: None) -> None:
    await _link(services)

    shown = await _profile(services, member)

    assert shown.response.deferred == {"ephemeral": False, "invisible": True}
    assert (shown.last.how, shown.last.content) == ("edit_original", f"<@{USER}> · Age of Empires II")
    assert [embed.title for embed in shown.last.embeds] == ["rookfall"]
    assert shown.last.allowed_mentions.to_dict() == {"parse": []}


async def test_another_members_card(services: Services, member: Session, server: None) -> None:
    await _link(services, OTHER, "2002")

    shown = await _profile(services, member, member=FakeMember(OTHER))

    assert shown.last.content == f"<@{OTHER}> · Age of Empires II"
    assert shown.last.embeds[0].title == "tallpine"


async def test_the_right_click_entry_is_private(services: Services, member: Session, server: None) -> None:
    await _link(services, OTHER, "2002")

    shown = await _profile(services, member, private=True, member=FakeMember(OTHER))

    assert shown.response.deferred == {"ephemeral": True, "invisible": True}
    assert shown.last.embeds[0].title == "tallpine"


async def test_an_old_card_is_shown_when_the_source_is_down(
    services: Services, aoe2: FakeGame, clock: FakeClock, member: Session, server: None,
) -> None:
    await _link(services)
    stored_at = int(clock.now().timestamp())
    clock.advance(hours=2)
    aoe2.error = UpstreamError("down")

    shown = await _profile(services, member)

    assert shown.last.content == (
        f"<@{USER}> · Age of Empires II\n⚠️ The Age of Empires II data source is not answering. "
        f"This is the profile as of <t:{stored_at}:R>."
    )
    assert shown.last.embeds[0].title == "rookfall"


async def test_nothing_stored_and_the_source_is_down(
    services: Services, aoe2: FakeGame, member: Session, server: None,
) -> None:
    player = await services.players.upsert("aoe2", "1001", "rookfall")  # linked before any profile was stored
    link = await services.links.create_link(USER, "aoe2", player.id)
    await services.links.request(link.id, GUILD, status=LinkStatus.ACTIVE, match_posts=False)
    aoe2.error = UpstreamError("down")

    shown = await _profile(services, member)

    assert (shown.last.content, shown.last.embeds) == (SOURCE_DOWN, [])


# -- no card to show -----------------------------------------------------------------


async def test_without_a_link_you_get_a_link_button(services: Services, member: Session, server: None) -> None:
    shown = await _profile(services, member)

    assert (shown.last.how, shown.last.ephemeral) == ("send", True)
    assert shown.last.content == "You have no active Age of Empires II account linked in this server."
    assert labels(shown.last.view) == ["Link account"]

    started = await member.click(shown.last.view, "Link account")
    assert started.modal.title == "Link Age of Empires II"


async def test_a_request_that_is_still_waiting_does_not_count(
    services: Services, member: Session, server: None,
) -> None:
    await services.guilds.set_approval_required(GUILD, True)
    await _link(services)

    shown = await _profile(services, member)

    assert shown.last.content == "You have no active Age of Empires II account linked in this server."


async def test_another_member_without_a_link(services: Services, member: Session, server: None) -> None:
    shown = await _profile(services, member, member=FakeMember(OTHER))

    assert (shown.last.ephemeral, shown.last.view) == (True, None)
    assert shown.last.content == f"<@{OTHER}> has no active Age of Empires II account linked in this server."


async def test_no_link_and_no_game_in_sight(services: Services, server: None) -> None:
    lobby = Session(USER, channel_id=LOBBY)

    shown = await _profile(services, lobby)
    assert shown.last.content == "You have no active game account linked in this server."

    started = await lobby.click(shown.last.view, "Link account")
    assert started.last.content == "Which game do you want to link?"


async def test_problems_with_the_game(services: Services, member: Session) -> None:
    nothing = await _profile(services, member)
    assert (nothing.last.content, nothing.last.ephemeral) == (NO_GAMES, True)

    await services.guilds.enable_game(GUILD, "aoe2", AOE2_CHANNEL)
    unknown = await _profile(services, member, game="cs2")
    assert unknown.last.content == "Counter-Strike 2 is not set up in this server. Set up here: Age of Empires II."


# -- which game ----------------------------------------------------------------------


async def test_the_asked_game_wins_over_the_channel(services: Services, member: Session, server: None) -> None:
    await _link(services)
    await _link(services, USER, CS2_ID, "cs2")

    asked = await _profile(services, member, game="cs2")
    assert asked.last.content == f"<@{USER}> · Counter-Strike 2"

    await services.linking.unlink(USER, "cs2")
    missing = await _profile(services, member, game="cs2")
    assert missing.last.content == "You have no active Counter-Strike 2 account linked in this server."


async def test_what_the_member_has_wins_over_the_channels_suggestion(
    services: Services, member: Session, server: None,
) -> None:
    await _link(services, USER, CS2_ID, "cs2")

    shown = await _profile(services, member)  # asked in the AoE2 channel

    assert shown.last.content == f"<@{USER}> · Counter-Strike 2"


async def test_several_linked_games_are_offered(services: Services, server: None) -> None:
    await _link(services)
    await _link(services, USER, CS2_ID, "cs2")
    lobby = Session(USER, channel_id=LOBBY)

    asked = await _profile(services, lobby)
    assert (asked.last.how, asked.last.content, asked.last.ephemeral) == ("send", "Which game?", False)

    stranger = await Session(OTHER).click(asked.last.view, "Which game?", "cs2", private=False)
    assert stranger.last.content == "Only the member who ran the command can use this menu."

    picked = await lobby.click(asked.last.view, "Which game?", "cs2", private=False)
    assert picked.response.deferred == {"ephemeral": False, "invisible": True}
    assert (picked.last.content, picked.last.view) == (f"<@{USER}> · Counter-Strike 2", None)


async def test_a_game_that_was_switched_off_is_not_shown(services: Services, server: None) -> None:
    await _link(services)
    await _link(services, USER, CS2_ID, "cs2")
    await services.guilds.disable_game(GUILD, "cs2")

    shown = await _profile(services, Session(USER, channel_id=LOBBY))

    assert shown.last.content == f"<@{USER}> · Age of Empires II"


# -- any player ----------------------------------------------------------------------


async def test_look_up_a_player_by_name(services: Services, member: Session, server: None) -> None:
    shown = await _profile(services, member, player="rookfall")

    assert shown.response.deferred == {"ephemeral": False, "invisible": True}
    assert (shown.last.content, shown.last.embeds[0].title) == (None, "rookfall")
    assert shown.last.embeds[0].timestamp == services.clock.now()


async def test_look_up_with_several_matches(
    services: Services, aoe2: FakeGame, member: Session, server: None,
) -> None:
    found = await _profile(services, member, player="rook")
    assert found.last.content == "2 players found. Pick one:"

    picked = await member.click(found.last.view, "Pick a player", "3003", private=False)
    assert (picked.last.how, picked.last.embeds[0].title, picked.last.view) == ("edit_original", "rookery", None)

    del aoe2.profiles["1001"]
    gone = await member.click(found.last.view, "Pick a player", "1001", private=False)
    assert gone.last.content == "That Age of Empires II account does not exist any more."


async def test_look_up_that_finds_nothing(services: Services, member: Session, server: None) -> None:
    shown = await _profile(services, member, player="nobody")
    assert shown.last.content.startswith("No Age of Empires II player found for that.")


async def test_look_up_asks_for_the_game_outside_a_game_channel(services: Services, server: None) -> None:
    lobby = Session(USER, channel_id=LOBBY)

    asked = await _profile(services, lobby, player=CS2_ID)
    assert (asked.last.content, asked.last.ephemeral) == ("Which game?", False)

    picked = await lobby.click(asked.last.view, "Which game?", "cs2", private=False)
    assert picked.last.embeds[0].title == "tallpine"


# -- /help ---------------------------------------------------------------------------


def _commands() -> list[discord.ApplicationCommand]:
    async def callback(ctx: discord.ApplicationContext) -> None:
        """Never run; the commands only need to exist."""

    async def on_member(ctx: discord.ApplicationContext, user: discord.Member) -> None:
        """Never run either."""

    link = discord.SlashCommand(callback, name="link", description="Link your game account")
    profile = discord.UserCommand(on_member, name="Game profile")
    requests = discord.SlashCommand(
        callback, name="requests", description="Review link requests",
        default_member_permissions=discord.Permissions(manage_roles=True),
    )
    follow = discord.SlashCommandGroup(
        "follow", "Follow outside players", default_member_permissions=discord.Permissions(manage_roles=True)
    )
    add = follow.command(name="add", description="Follow a player")(callback)
    return [requests, follow, add, profile, link]


def test_help_lists_what_the_member_may_use() -> None:
    fields = {item.name: item.value for item in help_card(_commands(), discord.Permissions.none()).fields}
    assert fields == {
        "For everyone": "Right-click a member → Apps → **Game profile**\n`/link` · Link your game account"
    }

    moderator = help_card(_commands(), discord.Permissions(manage_roles=True))
    assert moderator.fields[1].name == "For moderators and admins"
    assert moderator.fields[1].value == "`/follow add` · Follow a player\n`/requests` · Review link requests"


def test_help_without_commands() -> None:
    assert help_card([], discord.Permissions.none()).fields[0].value == "None"
