from __future__ import annotations

from dm4z_bot.core.models import Guild, MatchFilter, MatchPostMode
from dm4z_bot.db.database import Database
from dm4z_bot.db.repos.guilds import GuildRepo
from tests.support.clock import FakeClock


async def test_ensure_creates_a_server_with_defaults(guilds: GuildRepo) -> None:
    assert await guilds.get(1) is None
    created = await guilds.ensure(1)
    assert created == Guild(
        guild_id=1, mod_channel_id=None, approver_role_id=None, approval_required=True, active=True
    )
    assert await guilds.get(1) == created


async def test_ensure_keeps_existing_settings(guilds: GuildRepo) -> None:
    await guilds.set_mod_channel(1, 55)
    assert (await guilds.ensure(1)).mod_channel_id == 55


async def test_server_setters(guilds: GuildRepo, db: Database, clock: FakeClock) -> None:
    await guilds.ensure(1)
    clock.advance(hours=1)

    await guilds.set_mod_channel(1, 55)
    await guilds.set_approver_role(1, 77)
    await guilds.set_approval_required(1, False)
    await guilds.set_active(1, False)

    assert await guilds.get(1) == Guild(
        guild_id=1, mod_channel_id=55, approver_role_id=77, approval_required=False, active=False
    )
    row = await db.fetch_required("SELECT created_at, updated_at FROM guilds WHERE guild_id = 1")
    assert row == {"created_at": "2026-01-01 12:00:00", "updated_at": "2026-01-01 13:00:00"}

    await guilds.set_mod_channel(1, None)
    await guilds.set_approver_role(1, None)
    restored = await guilds.get(1)
    assert restored is not None
    assert (restored.mod_channel_id, restored.approver_role_id) == (None, None)


async def test_setter_creates_the_server_when_needed(guilds: GuildRepo) -> None:
    await guilds.set_approval_required(9, False)
    created = await guilds.get(9)
    assert created is not None
    assert created.approval_required is False


async def test_enable_game_creates_then_moves(guilds: GuildRepo) -> None:
    game = await guilds.enable_game(1, "aoe2", 700)
    assert (game.enabled, game.channel_id) == (True, 700)
    assert game.match_posts is MatchPostMode.MEMBER_OFF
    assert game.match_filter is MatchFilter.ALL
    assert (game.panel_message_id, game.leaderboard_mode, game.milestones) == (None, None, False)
    assert await guilds.get(1) is not None

    moved = await guilds.enable_game(1, "aoe2", 701)
    assert moved.channel_id == 701
    assert await guilds.get_game(1, "aoe2") == moved


async def test_disable_and_reenable_game(guilds: GuildRepo) -> None:
    await guilds.enable_game(1, "aoe2", 700)
    assert await guilds.disable_game(1, "aoe2") is True
    assert await guilds.disable_game(1, "aoe2") is False
    assert await guilds.disable_game(1, "cs2") is False

    off = await guilds.get_game(1, "aoe2")
    assert off is not None
    assert off.enabled is False

    assert (await guilds.enable_game(1, "aoe2", 700)).enabled is True


async def test_list_games(guilds: GuildRepo) -> None:
    await guilds.enable_game(1, "cs2", 701)
    await guilds.enable_game(1, "aoe2", 700)
    await guilds.enable_game(2, "aoe2", 900)
    await guilds.disable_game(1, "cs2")

    assert [game.game for game in await guilds.list_games(1)] == ["aoe2", "cs2"]
    assert [game.game for game in await guilds.list_games(1, enabled_only=True)] == ["aoe2"]
    assert await guilds.list_games(3) == []
    assert await guilds.get_game(1, "dota2") is None


async def test_game_for_channel_ignores_disabled_games(guilds: GuildRepo) -> None:
    await guilds.enable_game(1, "aoe2", 700)
    await guilds.enable_game(1, "cs2", 701)
    await guilds.disable_game(1, "cs2")

    found = await guilds.game_for_channel(1, 700)
    assert found is not None
    assert found.game == "aoe2"
    assert await guilds.game_for_channel(1, 701) is None
    assert await guilds.game_for_channel(1, 999) is None


async def test_panel_message_and_match_policy(guilds: GuildRepo) -> None:
    await guilds.enable_game(1, "aoe2", 700)

    assert await guilds.set_panel_message(1, "aoe2", 4242) is True
    assert await guilds.set_match_policy(1, "aoe2", MatchPostMode.MEMBER_ON, MatchFilter.RANKED) is True
    game = await guilds.get_game(1, "aoe2")
    assert game is not None
    assert game.panel_message_id == 4242
    assert game.match_posts is MatchPostMode.MEMBER_ON
    assert game.match_filter is MatchFilter.RANKED

    assert await guilds.set_panel_message(1, "aoe2", None) is True
    cleared = await guilds.get_game(1, "aoe2")
    assert cleared is not None
    assert cleared.panel_message_id is None

    assert await guilds.set_panel_message(1, "cs2", 1) is False


async def test_sync_present_marks_exactly_the_servers_the_bot_is_in(guilds: GuildRepo) -> None:
    await guilds.ensure(1)  # still there
    await guilds.ensure(2)  # removed while the bot was offline
    await guilds.set_active(3, False)  # came back
    await guilds.set_active(4, False)  # still gone

    await guilds.sync_present([1, 3, 5])

    active = {guild_id: (await guilds.get(guild_id)).active for guild_id in (1, 2, 3, 4, 5)}
    assert active == {1: True, 2: False, 3: True, 4: False, 5: True}


async def test_with_mod_channel_lists_servers_that_can_be_told(guilds: GuildRepo) -> None:
    await guilds.set_mod_channel(1, 55)
    await guilds.ensure(2)
    await guilds.set_mod_channel(3, 66)
    await guilds.set_active(3, False)

    assert [guild.guild_id for guild in await guilds.with_mod_channel()] == [1]


async def test_match_alert_channels_are_the_mod_channels_of_servers_with_match_posts(guilds: GuildRepo) -> None:
    for guild_id in (1, 2, 3, 4, 5):
        await guilds.set_mod_channel(guild_id, guild_id * 11)
        await guilds.enable_game(guild_id, "aoe2", guild_id * 100)
    await guilds.set_match_policy(2, "aoe2", MatchPostMode.OFF, MatchFilter.ALL)
    await guilds.disable_game(3, "aoe2")
    await guilds.set_active(4, False)
    await guilds.set_mod_channel(5, None)
    await guilds.enable_game(6, "aoe2", 600)

    assert await guilds.match_alert_channels("aoe2") == [11]
    assert await guilds.match_alert_channels("cs2") == []
