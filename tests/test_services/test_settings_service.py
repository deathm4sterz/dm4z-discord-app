from __future__ import annotations

from datetime import timedelta

from dm4z_bot.core.models import LinkStatus, MatchFilter, MatchPostMode
from dm4z_bot.db.repos.audit import AuditRepo
from dm4z_bot.db.repos.guilds import GuildRepo
from dm4z_bot.db.repos.links import LinkRepo
from dm4z_bot.db.repos.players import PlayerRepo
from dm4z_bot.services.health import FeedState, Health
from dm4z_bot.services.messenger import MessageRef
from dm4z_bot.services.resolve import NO_GAMES, GameChoice, GameResolver
from dm4z_bot.services.settings import Problem, SettingsService
from dm4z_bot.services.tracker import MatchTracker
from tests.support.clock import FakeClock
from tests.support.fakes import FakeGame, FakeMessenger, match_raw

GUILD = 1
ADMIN = 7
MOD_CHANNEL, AOE2_CHANNEL, CS2_CHANNEL = 50, 70, 71

# -- the Home screen ----------------------------------------------------------------


async def test_overview_of_a_new_server(settings_service: SettingsService) -> None:
    overview = await settings_service.overview(GUILD)

    assert (overview.guild.guild_id, overview.guild.approval_required) == (GUILD, True)
    assert [(row.adapter.key, row.settings, row.enabled) for row in overview.games] == [
        ("aoe2", None, False), ("cs2", None, False),
    ]
    assert [problem.text for problem in overview.problems] == [
        "No game is switched on.",
        "Link requests need approval, but no mod channel is set.",
    ]
    assert all(problem.hint for problem in overview.problems)


async def test_overview_of_a_finished_setup_has_no_problems(
    settings_service: SettingsService, aoe2: FakeGame,
) -> None:
    await settings_service.set_mod_channel(GUILD, ADMIN, MOD_CHANNEL)
    await settings_service.enable_game(GUILD, ADMIN, aoe2, AOE2_CHANNEL)
    await settings_service.post_panel(GUILD, ADMIN, aoe2)

    overview = await settings_service.overview(GUILD)

    assert overview.problems == ()
    assert [row.enabled for row in overview.games] == [True, False]


async def test_overview_reports_what_needs_attention(
    settings_service: SettingsService, guilds: GuildRepo, messenger: FakeMessenger, aoe2: FakeGame, cs2: FakeGame,
) -> None:
    await settings_service.set_mod_channel(GUILD, ADMIN, MOD_CHANNEL)
    await settings_service.enable_game(GUILD, ADMIN, aoe2, AOE2_CHANNEL)
    await settings_service.enable_game(GUILD, ADMIN, cs2, CS2_CHANNEL)
    await settings_service.post_panel(GUILD, ADMIN, cs2)
    await settings_service.disable_game(GUILD, ADMIN, cs2)
    await guilds.enable_game(GUILD, "dota2", 72)  # switched on by a version of the bot that had this game
    messenger.channel_faults[AOE2_CHANNEL] = ("the bot cannot send messages there",)
    messenger.channel_faults[MOD_CHANNEL] = ("the channel no longer exists",)

    problems = (await settings_service.overview(GUILD)).problems

    assert problems == (
        Problem(
            "Age of Empires II channel: the bot cannot send messages there",
            "Pick another channel for Age of Empires II channel, or change the bot's permissions in that channel.",
        ),
        Problem(
            "Age of Empires II: the channel has no panel with the Link account button.",
            "Open Games, pick the game and press Post panel.",
        ),
        Problem(
            "`dota2` is switched on here, but this bot is not configured for it right now.",
            "The bot's operator has to set that game's API key.",
        ),
        Problem(
            "Mod channel: the channel no longer exists",
            "Pick another channel for Mod channel, or change the bot's permissions in that channel.",
        ),
    )


async def test_no_mod_channel_is_fine_when_approval_is_off(settings_service: SettingsService) -> None:
    await settings_service.set_approval_required(GUILD, ADMIN, False)
    assert [problem.text for problem in (await settings_service.overview(GUILD)).problems] == [
        "No game is switched on."
    ]


# -- games --------------------------------------------------------------------------


async def test_enable_game_checks_the_channel_first(
    settings_service: SettingsService, guilds: GuildRepo, messenger: FakeMessenger, aoe2: FakeGame,
) -> None:
    messenger.channel_faults[AOE2_CHANNEL] = ("the bot cannot see it",)

    assert await settings_service.enable_game(GUILD, ADMIN, aoe2, AOE2_CHANNEL) == ("the bot cannot see it",)
    assert await guilds.get_game(GUILD, "aoe2") is None


async def test_enable_move_and_disable_a_game(
    settings_service: SettingsService, guilds: GuildRepo, audit: AuditRepo, messenger: FakeMessenger,
    aoe2: FakeGame,
) -> None:
    await settings_service.set_mod_channel(GUILD, ADMIN, MOD_CHANNEL)

    assert await settings_service.enable_game(GUILD, ADMIN, aoe2, AOE2_CHANNEL) == ()
    assert await settings_service.post_panel(GUILD, ADMIN, aoe2) is True
    assert messenger.panels == [(AOE2_CHANNEL, "aoe2", "Age of Empires II")]
    assert (await guilds.get_game(GUILD, "aoe2")).panel_message_id == 9001

    # Enabling again in the same channel keeps the panel; moving the game removes it.
    await settings_service.enable_game(GUILD, ADMIN, aoe2, AOE2_CHANNEL)
    assert messenger.deleted == []
    await settings_service.enable_game(GUILD, ADMIN, aoe2, 75)
    assert messenger.deleted == [MessageRef(AOE2_CHANNEL, 9001)]
    moved = await guilds.get_game(GUILD, "aoe2")
    assert (moved.channel_id, moved.panel_message_id) == (75, None)

    await settings_service.post_panel(GUILD, ADMIN, aoe2)
    assert await settings_service.disable_game(GUILD, ADMIN, aoe2) is True
    assert await settings_service.disable_game(GUILD, ADMIN, aoe2) is False
    assert messenger.deleted[-1] == MessageRef(75, 9002)
    off = await guilds.get_game(GUILD, "aoe2")
    assert (off.enabled, off.panel_message_id) == (False, None)

    assert (MOD_CHANNEL, f"<@{ADMIN}> set up Age of Empires II in <#{AOE2_CHANNEL}>.") in messenger.notices
    assert (MOD_CHANNEL, f"<@{ADMIN}> switched Age of Empires II off.") in messenger.notices
    actions = [entry.action for entry in await audit.recent(GUILD)]
    assert actions.count("settings.game_enabled") == 3
    assert actions[0] == "settings.game_disabled"
    assert "settings.panel_posted" in actions


async def test_disable_a_game_that_was_never_on(settings_service: SettingsService, cs2: FakeGame) -> None:
    assert await settings_service.disable_game(GUILD, ADMIN, cs2) is False


async def test_post_panel_replaces_the_old_one(
    settings_service: SettingsService, guilds: GuildRepo, messenger: FakeMessenger, aoe2: FakeGame, cs2: FakeGame,
) -> None:
    assert await settings_service.post_panel(GUILD, ADMIN, aoe2) is False  # the game is not set up

    await settings_service.enable_game(GUILD, ADMIN, aoe2, AOE2_CHANNEL)
    await settings_service.post_panel(GUILD, ADMIN, aoe2)
    await settings_service.post_panel(GUILD, ADMIN, aoe2)
    assert messenger.deleted == [MessageRef(AOE2_CHANNEL, 9001)]
    assert (await guilds.get_game(GUILD, "aoe2")).panel_message_id == 9002

    # A failed post leaves the working panel in place.
    messenger.dead_channels.add(AOE2_CHANNEL)
    assert await settings_service.post_panel(GUILD, ADMIN, aoe2) is False
    assert (await guilds.get_game(GUILD, "aoe2")).panel_message_id == 9002

    await settings_service.enable_game(GUILD, ADMIN, cs2, CS2_CHANNEL)
    await settings_service.disable_game(GUILD, ADMIN, cs2)
    assert await settings_service.post_panel(GUILD, ADMIN, cs2) is False


# -- moderation ---------------------------------------------------------------------


async def test_moderation_settings(
    settings_service: SettingsService, guilds: GuildRepo, audit: AuditRepo, messenger: FakeMessenger,
) -> None:
    messenger.channel_faults[51] = ("the bot cannot embed links there",)
    assert await settings_service.set_mod_channel(GUILD, ADMIN, 51) == ("the bot cannot embed links there",)
    assert (await guilds.ensure(GUILD)).mod_channel_id is None

    assert await settings_service.set_mod_channel(GUILD, ADMIN, MOD_CHANNEL) == ()
    await settings_service.set_approver_role(GUILD, ADMIN, 800)
    await settings_service.set_approval_required(GUILD, ADMIN, False)
    await settings_service.set_approval_required(GUILD, ADMIN, True)
    await settings_service.set_approver_role(GUILD, ADMIN, None)

    guild = await guilds.get(GUILD)
    assert (guild.mod_channel_id, guild.approver_role_id, guild.approval_required) == (MOD_CHANNEL, None, True)
    assert [text for _, text in messenger.notices] == [
        f"<@{ADMIN}> set the mod channel to <#{MOD_CHANNEL}>.",
        f"<@{ADMIN}> set the approver role to <@&800>.",
        f"<@{ADMIN}> switched link approval off.",
        f"<@{ADMIN}> switched link approval on.",
        f"<@{ADMIN}> cleared the approver role.",
    ]

    assert await settings_service.set_mod_channel(GUILD, ADMIN, None) == ()
    assert (await guilds.get(GUILD)).mod_channel_id is None
    newest = (await audit.recent(GUILD))[0]
    assert (newest.action, newest.actor_id, newest.detail) == ("settings.mod_channel", ADMIN, {"channel_id": None})
    assert len(messenger.notices) == 5  # with the mod channel cleared there is nowhere to log to


# -- the Status screen --------------------------------------------------------------


async def test_status(
    settings_service: SettingsService, links: LinkRepo, players: PlayerRepo, guilds: GuildRepo,
    health: Health, clock: FakeClock,
) -> None:
    await guilds.ensure(GUILD)
    for user_id, status in ((100, LinkStatus.ACTIVE), (200, LinkStatus.ACTIVE), (300, LinkStatus.PENDING)):
        player = await players.upsert("aoe2", str(user_id), f"player {user_id}")
        link = await links.create_link(user_id, "aoe2", player.id)
        await links.request(link.id, GUILD, status=status, match_posts=False)
    health.record_failure("cs2")
    health.record_refresh("aoe2")

    status = await settings_service.status(GUILD)

    assert (status.active_links, status.pending_requests, status.live_matches) == (2, 1, 0)
    assert [(game.adapter.key, game.last_refresh, game.failures_last_hour) for game in status.games] == [
        ("aoe2", clock.now(), 0), ("cs2", None, 1),
    ]
    assert [(game.has_feed, game.feed) for game in status.games] == [(True, None), (False, None)]
    assert await links.counts(2) == {LinkStatus.PENDING: 0, LinkStatus.ACTIVE: 0, LinkStatus.DENIED: 0}


async def test_status_shows_the_match_feed_and_matches_in_progress(
    settings_service: SettingsService, links: LinkRepo, players: PlayerRepo, guilds: GuildRepo,
    health: Health, tracker: MatchTracker, clock: FakeClock,
) -> None:
    await guilds.enable_game(GUILD, "aoe2", AOE2_CHANNEL)
    player = await players.upsert("aoe2", "1001", "rookfall")
    link = await links.create_link(100, "aoe2", player.id)
    await links.request(link.id, GUILD, status=LinkStatus.ACTIVE, match_posts=True)
    await tracker.started("aoe2", match_raw("500", ["1001"], ["3003"]))
    health.set_feed("aoe2", FeedState.UP)
    clock.advance(minutes=5)
    health.set_feed("aoe2", FeedState.UP)  # no change, so "since" stays

    status = await settings_service.status(GUILD)

    assert status.live_matches == 1
    feed = status.games[0].feed
    assert (feed.state, clock.now() - feed.since) == (FeedState.UP, timedelta(minutes=5))
    assert (await settings_service.status(2)).live_matches == 0


# -- match posts --------------------------------------------------------------------


async def test_match_posts_policy_and_filter_change_separately(
    settings_service: SettingsService, guilds: GuildRepo, audit: AuditRepo, messenger: FakeMessenger,
    aoe2: FakeGame,
) -> None:
    await settings_service.set_mod_channel(GUILD, ADMIN, MOD_CHANNEL)
    await settings_service.enable_game(GUILD, ADMIN, aoe2, AOE2_CHANNEL)

    assert await settings_service.set_match_posts(GUILD, ADMIN, aoe2, mode=MatchPostMode.OFF) is True
    assert await settings_service.set_match_posts(GUILD, ADMIN, aoe2, match_filter=MatchFilter.SHARED) is True

    settings = await guilds.get_game(GUILD, "aoe2")
    assert (settings.match_posts, settings.match_filter) == (MatchPostMode.OFF, MatchFilter.SHARED)
    assert messenger.notices[-1] == (
        MOD_CHANNEL, f"<@{ADMIN}> set Age of Empires II match posts to: Off · Only matches with two or more members."
    )
    entry = (await audit.recent(GUILD, limit=1))[0]
    assert (entry.action, entry.detail) == (
        "settings.match_posts", {"game": "aoe2", "mode": "off", "filter": "shared"}
    )


async def test_match_posts_cannot_be_set_where_they_cannot_happen(
    settings_service: SettingsService, guilds: GuildRepo, aoe2: FakeGame, cs2: FakeGame,
) -> None:
    assert await settings_service.set_match_posts(GUILD, ADMIN, aoe2, mode=MatchPostMode.MEMBER_ON) is False

    await settings_service.enable_game(GUILD, ADMIN, cs2, CS2_CHANNEL)  # a game that reports no matches
    assert await settings_service.set_match_posts(GUILD, ADMIN, cs2, mode=MatchPostMode.MEMBER_ON) is False

    await settings_service.enable_game(GUILD, ADMIN, aoe2, AOE2_CHANNEL)
    await settings_service.disable_game(GUILD, ADMIN, aoe2)
    assert await settings_service.set_match_posts(GUILD, ADMIN, aoe2, mode=MatchPostMode.MEMBER_ON) is False
    assert (await guilds.get_game(GUILD, "aoe2")).match_posts is MatchPostMode.MEMBER_OFF


# -- the daily report -----------------------------------------------------------------


async def test_moderators_are_told_once_about_each_set_of_problems(
    settings_service: SettingsService, guilds: GuildRepo, messenger: FakeMessenger, aoe2: FakeGame,
) -> None:
    await settings_service.set_mod_channel(GUILD, ADMIN, MOD_CHANNEL)
    await guilds.ensure(2)  # no mod channel: nobody to tell
    messenger.notices.clear()

    assert await settings_service.report_problems() == 1
    assert await settings_service.report_problems() == 0  # nothing changed since
    assert messenger.notices == [
        (
            MOD_CHANNEL,
            "⚠️ **The bot's setup needs attention**\n"
            "- No game is switched on. Open Games, pick a game and choose its channel.\n"
            "An admin can fix this with `/setup`.",
        )
    ]

    await guilds.enable_game(GUILD, "aoe2", AOE2_CHANNEL)  # switched on, but without a panel
    assert await settings_service.report_problems() == 1
    assert "has no panel" in messenger.notices[-1][1]

    await settings_service.post_panel(GUILD, ADMIN, aoe2)
    assert await settings_service.report_problems() == 0  # all fixed, nothing to say

    await guilds.disable_game(GUILD, "aoe2")
    assert await settings_service.report_problems() == 1  # the old problem is back and is news again


async def test_a_report_that_cannot_be_posted_is_tried_again(
    settings_service: SettingsService, messenger: FakeMessenger,
) -> None:
    await settings_service.set_mod_channel(GUILD, ADMIN, MOD_CHANNEL)
    messenger.dead_channels.add(MOD_CHANNEL)
    assert await settings_service.report_problems() == 0

    messenger.dead_channels.clear()
    assert await settings_service.report_problems() == 1


# -- working out the game -----------------------------------------------------------


async def test_resolve_without_any_game(resolver: GameResolver) -> None:
    assert await resolver.resolve(GUILD, AOE2_CHANNEL, None) == GameChoice(problem=NO_GAMES)
    assert await resolver.resolve(GUILD, None, "aoe2") == GameChoice(problem=NO_GAMES)


async def test_resolve_prefers_request_then_channel_then_the_only_game(
    resolver: GameResolver, guilds: GuildRepo, aoe2: FakeGame, cs2: FakeGame,
) -> None:
    await guilds.enable_game(GUILD, "aoe2", AOE2_CHANNEL)
    only = await resolver.resolve(GUILD, 999, None)
    assert (only.adapter, only.settings.channel_id) == (aoe2, AOE2_CHANNEL)

    await guilds.enable_game(GUILD, "cs2", CS2_CHANNEL)
    assert (await resolver.resolve(GUILD, AOE2_CHANNEL, "cs2")).adapter is cs2
    assert (await resolver.resolve(GUILD, CS2_CHANNEL, None)).adapter is cs2
    elsewhere = await resolver.resolve(GUILD, 999, None)
    assert elsewhere == GameChoice(options=(aoe2, cs2))
    assert (await resolver.resolve(GUILD, None, None)).options == (aoe2, cs2)


async def test_resolve_explains_a_game_that_is_not_set_up(
    resolver: GameResolver, guilds: GuildRepo,
) -> None:
    await guilds.enable_game(GUILD, "aoe2", AOE2_CHANNEL)
    await guilds.enable_game(GUILD, "cs2", CS2_CHANNEL)
    await guilds.disable_game(GUILD, "cs2")
    await guilds.enable_game(GUILD, "dota2", 72)  # not a game this bot serves

    assert [adapter.key for adapter, _ in await resolver.enabled(GUILD)] == ["aoe2"]
    assert (await resolver.resolve(GUILD, None, "cs2")).problem == (
        "Counter-Strike 2 is not set up in this server. Set up here: Age of Empires II."
    )
    assert (await resolver.resolve(GUILD, None, "dota2")).problem == (
        "That game is not set up in this server. Set up here: Age of Empires II."
    )
