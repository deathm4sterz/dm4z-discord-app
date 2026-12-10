from __future__ import annotations

import discord
import pytest

from dm4z_bot.core.models import MatchFilter, MatchPostMode
from dm4z_bot.db.database import Database
from dm4z_bot.games.registry import GameRegistry
from dm4z_bot.services.container import Services, build_services
from dm4z_bot.ui.setup import Page, show_setup
from tests.support.clock import FakeClock
from tests.support.discord_fakes import FakeInteraction, Session, control, labels
from tests.support.fakes import FakeGame, FakeMessenger

GUILD, ADMIN = 1, 7
MOD_CHANNEL, AOE2_CHANNEL = 50, 70
SWITCHER = ["Home", "Games", "Match posts", "Moderation", "Status"]


@pytest.fixture
def admin() -> Session:
    return Session(ADMIN, permissions=discord.Permissions(manage_guild=True))


async def _open(
    services: Services, session: Session, page: Page = Page.HOME, game: str | None = None
) -> FakeInteraction:
    command = session.command()
    await show_setup(services, command, page, game=game)
    return command


def _fields(interaction: FakeInteraction) -> dict[str, str]:
    return {item.name: item.value for item in interaction.last.embed.fields}


# -- moving between screens ----------------------------------------------------------


async def test_home_opens_privately_with_the_screen_switcher(services: Services, admin: Session) -> None:
    home = await _open(services, admin)

    assert (home.last.how, home.last.ephemeral, home.last.embed.title) == ("send", True, "Setup")
    assert "No game is switched on." in _fields(home)["Needs attention"]
    assert labels(home.last.view) == SWITCHER
    assert [bool(item.disabled) for item in home.last.view.children] == [True, False, False, False, False]
    assert control(home.last.view, "Home").style is discord.ButtonStyle.primary


async def test_each_screen_is_shown_in_place(services: Services, admin: Session) -> None:
    home = await _open(services, admin)

    games = await admin.click(home.last.view, "Games")
    assert (games.last.how, games.last.embed.title) == ("edit", "Setup: Games")
    match_posts = await admin.click(games.last.view, "Match posts")
    assert match_posts.last.embed.title == "Setup: Match posts"
    moderation = await admin.click(match_posts.last.view, "Moderation")
    assert moderation.last.embed.title == "Setup: Moderation"
    status = await admin.click(moderation.last.view, "Status")
    assert status.last.embed.title == "Setup: Status"
    assert labels(status.last.view) == SWITCHER
    back = await admin.click(status.last.view, "Home")
    assert back.last.embed.title == "Setup"


# -- Games ---------------------------------------------------------------------------


async def test_a_game_is_picked_before_its_controls_appear(services: Services, admin: Session) -> None:
    games = await _open(services, admin, Page.GAMES)
    assert labels(games.last.view) == [*SWITCHER, "Pick a game"]

    picked = await admin.click(games.last.view, "Pick a game", "aoe2")

    assert "▶ Age of Empires II" in _fields(picked)
    assert labels(picked.last.view) == [
        *SWITCHER, "Pick a game", "Channel for Age of Empires II", "Post panel again", "Switch off",
    ]
    assert control(picked.last.view, "Post panel again").disabled is True
    assert control(picked.last.view, "Switch off").disabled is True
    assert control(picked.last.view, "Channel for Age of Empires II").type is discord.ComponentType.channel_select


async def test_the_only_game_needs_no_pick(
    db: Database, aoe2: FakeGame, messenger: FakeMessenger, clock: FakeClock, admin: Session,
) -> None:
    services = build_services(db, GameRegistry([aoe2]), messenger, clock)

    games = await _open(services, admin, Page.GAMES)

    assert labels(games.last.view) == [*SWITCHER, "Channel for Age of Empires II", "Post panel again", "Switch off"]


async def test_choosing_a_channel_switches_the_game_on_and_posts_the_panel(
    services: Services, messenger: FakeMessenger, admin: Session,
) -> None:
    games = await _open(services, admin, Page.GAMES, "aoe2")

    chosen = await admin.click(games.last.view, "Channel for Age of Empires II", AOE2_CHANNEL)

    assert chosen.response.deferred == {"ephemeral": False, "invisible": True}
    assert chosen.last.content == f"✅ Age of Empires II is set up in <#{AOE2_CHANNEL}>."
    assert _fields(chosen)["▶ Age of Empires II"] == f"On in <#{AOE2_CHANNEL}> · panel posted"
    assert messenger.panels == [(AOE2_CHANNEL, "aoe2", "Age of Empires II")]
    assert not control(chosen.last.view, "Switch off").disabled

    # Choosing the same channel again keeps the panel that is there.
    again = await admin.click(chosen.last.view, "Channel for Age of Empires II", AOE2_CHANNEL)
    assert again.last.content == f"✅ Age of Empires II is set up in <#{AOE2_CHANNEL}>."
    assert len(messenger.panels) == 1

    # Moving the game posts a panel in the new channel.
    await admin.click(again.last.view, "Channel for Age of Empires II", 75)
    assert messenger.panels[-1] == (75, "aoe2", "Age of Empires II")


async def test_a_channel_the_bot_cannot_use_is_refused(
    services: Services, messenger: FakeMessenger, admin: Session,
) -> None:
    messenger.channel_faults[72] = ("the bot cannot see the channel", "the bot cannot send messages there")
    games = await _open(services, admin, Page.GAMES, "aoe2")

    refused = await admin.click(games.last.view, "Channel for Age of Empires II", 72)

    assert refused.last.content == (
        "⚠️ <#72> cannot be used: the bot cannot see the channel; the bot cannot send messages there."
    )
    assert _fields(refused)["▶ Age of Empires II"] == "Off"


async def test_a_panel_that_cannot_be_posted_is_reported(
    services: Services, messenger: FakeMessenger, admin: Session,
) -> None:
    messenger.dead_channels.add(AOE2_CHANNEL)
    games = await _open(services, admin, Page.GAMES, "aoe2")

    chosen = await admin.click(games.last.view, "Channel for Age of Empires II", AOE2_CHANNEL)
    assert chosen.last.content.endswith("The panel could not be posted there. Press **Post panel again** to retry.")
    assert _fields(chosen)["▶ Age of Empires II"] == f"On in <#{AOE2_CHANNEL}> · panel not posted"

    failed = await admin.click(chosen.last.view, "Post panel again")
    assert failed.last.content == "⚠️ The panel could not be posted."

    messenger.dead_channels.clear()
    posted = await admin.click(failed.last.view, "Post panel again")
    assert posted.last.content == "✅ A new Age of Empires II panel is posted."
    assert _fields(posted)["▶ Age of Empires II"].endswith("panel posted")


async def test_switching_a_game_off(services: Services, messenger: FakeMessenger, admin: Session) -> None:
    games = await _open(services, admin, Page.GAMES, "aoe2")
    chosen = await admin.click(games.last.view, "Channel for Age of Empires II", AOE2_CHANNEL)

    off = await admin.click(chosen.last.view, "Switch off")

    assert off.last.content == "Age of Empires II is switched off. Members' links are kept in case it comes back."
    assert _fields(off)["▶ Age of Empires II"] == "Off"
    assert len(messenger.deleted) == 1  # the panel went with it


# -- Match posts ---------------------------------------------------------------------


async def test_match_posts_are_set_per_game(services: Services, messenger: FakeMessenger, admin: Session) -> None:
    await services.settings.set_mod_channel(GUILD, ADMIN, MOD_CHANNEL)
    await services.settings.enable_game(GUILD, ADMIN, services.registry.require("aoe2"), AOE2_CHANNEL)

    page = await _open(services, admin, Page.MATCHES)
    # Counter-Strike 2 reports no matches, so the only game with a feed needs no pick.
    assert labels(page.last.view) == [*SWITCHER, "Who gets match posts", "Which matches"]
    assert _fields(page) == {
        "▶ Age of Empires II": "Match posts: Members choose, off until they switch it on\nWhich matches: All matches"
    }
    modes = control(page.last.view, "Who gets match posts").options
    assert [(option.value, option.default) for option in modes] == [
        ("off", False), ("member_off", True), ("member_on", False),
    ]

    changed = await admin.click(page.last.view, "Who gets match posts", "member_on")
    assert changed.response.deferred == {"ephemeral": False, "invisible": True}
    assert changed.last.content is None
    filtered = await admin.click(changed.last.view, "Which matches", "ranked")

    assert _fields(filtered) == {
        "▶ Age of Empires II": (
            "Match posts: Members choose, on until they switch it off\nWhich matches: Ranked matches only"
        )
    }
    settings = await services.guilds.get_game(GUILD, "aoe2")
    assert (settings.match_posts, settings.match_filter) == (MatchPostMode.MEMBER_ON, MatchFilter.RANKED)
    assert messenger.notices[-1] == (
        MOD_CHANNEL,
        f"<@{ADMIN}> set Age of Empires II match posts to: "
        "Members choose, on until they switch it off · Ranked matches only.",
    )


async def test_match_posts_need_the_game_switched_on(services: Services, admin: Session) -> None:
    page = await _open(services, admin, Page.MATCHES)

    assert labels(page.last.view) == SWITCHER
    assert _fields(page) == {"▶ Age of Empires II": "The game is off here. Switch it on under Games first."}


async def test_a_game_switched_off_meanwhile_is_reported(services: Services, admin: Session) -> None:
    aoe2 = services.registry.require("aoe2")
    await services.settings.enable_game(GUILD, ADMIN, aoe2, AOE2_CHANNEL)
    page = await _open(services, admin, Page.MATCHES)
    await services.settings.disable_game(GUILD, ADMIN, aoe2)

    late = await admin.click(page.last.view, "Which matches", "shared")

    assert late.last.content == "⚠️ Age of Empires II is no longer switched on here."
    assert labels(late.last.view) == SWITCHER


async def test_several_games_with_matches_are_picked_from_a_list(
    db: Database, aoe2: FakeGame, messenger: FakeMessenger, clock: FakeClock, admin: Session,
) -> None:
    services = build_services(db, GameRegistry([aoe2, FakeGame("dota2", "Dota 2")]), messenger, clock)
    await services.settings.enable_game(GUILD, ADMIN, services.registry.require("dota2"), 72)

    page = await _open(services, admin, Page.MATCHES)
    assert labels(page.last.view) == [*SWITCHER, "Pick a game"]

    picked = await admin.click(page.last.view, "Pick a game", "dota2")
    assert labels(picked.last.view) == [*SWITCHER, "Pick a game", "Who gets match posts", "Which matches"]
    assert "▶ Dota 2" in _fields(picked)


async def test_a_bot_without_match_feeds_says_so(
    db: Database, cs2: FakeGame, messenger: FakeMessenger, clock: FakeClock, admin: Session,
) -> None:
    services = build_services(db, GameRegistry([cs2]), messenger, clock)

    page = await _open(services, admin, Page.MATCHES, "cs2")

    assert labels(page.last.view) == SWITCHER
    assert _fields(page) == {"No game to set up": "None of this bot's games report matches."}


# -- Moderation ----------------------------------------------------------------------


async def test_moderation_controls(services: Services, admin: Session) -> None:
    moderation = await _open(services, admin, Page.MODERATION)

    assert labels(moderation.last.view) == [
        *SWITCHER, "Mod channel", "Approver role", "Link approval: switch off",
        "Clear mod channel", "Clear approver role",
    ]
    assert control(moderation.last.view, "Mod channel").type is discord.ComponentType.channel_select
    assert control(moderation.last.view, "Approver role").type is discord.ComponentType.role_select
    assert control(moderation.last.view, "Clear mod channel").disabled is True
    assert control(moderation.last.view, "Clear approver role").disabled is True


async def test_mod_channel_can_be_set_and_cleared(
    services: Services, messenger: FakeMessenger, admin: Session,
) -> None:
    moderation = await _open(services, admin, Page.MODERATION)

    chosen = await admin.click(moderation.last.view, "Mod channel", MOD_CHANNEL)
    assert (chosen.last.content, chosen.last.embed.description.splitlines()[0]) == (
        None, f"Mod channel: <#{MOD_CHANNEL}>",
    )
    assert messenger.notices[-1] == (MOD_CHANNEL, f"<@{ADMIN}> set the mod channel to <#{MOD_CHANNEL}>.")

    messenger.channel_faults[51] = ("the bot cannot embed links there",)
    refused = await admin.click(chosen.last.view, "Mod channel", 51)
    assert refused.last.content == "⚠️ <#51> cannot be used: the bot cannot embed links there."
    assert (await services.guilds.get(GUILD)).mod_channel_id == MOD_CHANNEL

    cleared = await admin.click(refused.last.view, "Clear mod channel")
    assert cleared.last.embed.description.splitlines()[0] == "Mod channel: not set"


async def test_approver_role_and_approval_switch(services: Services, admin: Session) -> None:
    moderation = await _open(services, admin, Page.MODERATION)

    with_role = await admin.click(moderation.last.view, "Approver role", 800)
    assert "Approver role: <@&800>" in with_role.last.embed.description
    without_role = await admin.click(with_role.last.view, "Clear approver role")
    assert "Approver role: not set" in without_role.last.embed.description

    off = await admin.click(without_role.last.view, "Link approval: switch off")
    assert "Link approval: off" in off.last.embed.description
    on = await admin.click(off.last.view, "Link approval: switch on")
    assert (await services.guilds.get(GUILD)).approval_required is True
    assert "Link approval: required" in on.last.embed.description
