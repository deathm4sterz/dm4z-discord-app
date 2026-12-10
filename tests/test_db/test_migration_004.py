from __future__ import annotations

import logging
from pathlib import Path

import pytest

from dm4z_bot.db.database import Database
from tests.support.legacy_db import add_account, add_guild, open_legacy_db


async def _upgrade(tmp_path: Path, fill) -> Database:
    """Create a version 3 database, fill it, and reopen it with every migration."""
    path = str(tmp_path / "bot.db")
    legacy = await open_legacy_db(path)
    await fill(legacy)
    await legacy.close()
    db = Database(path)
    await db.connect()
    return db


async def test_settings_and_usage_are_carried_over(tmp_path: Path) -> None:
    async def fill(legacy: Database) -> None:
        await add_guild(legacy, 1, mod_channel_id=55)
        await add_guild(legacy, 2)
        await legacy.execute("INSERT INTO guild_games (guild_id, game, channel_id) VALUES (1, 'aoe2', 700)")
        await legacy.execute(
            "INSERT INTO guild_games (guild_id, game, channel_id, enabled) VALUES (1, 'cs2', 701, 0)"
        )
        await legacy.execute(
            "INSERT INTO command_usage (guild_id, member_id, command_name, created_at) "
            "VALUES (1, 100, 'profile', '2026-03-01 09:00:00')"
        )

    db = await _upgrade(tmp_path, fill)
    try:
        guilds = await db.fetch_all(
            "SELECT guild_id, mod_channel_id, approver_role_id, approval_required, active FROM guilds "
            "ORDER BY guild_id"
        )
        assert guilds == [
            {"guild_id": 1, "mod_channel_id": 55, "approver_role_id": None, "approval_required": 1, "active": 1},
            {"guild_id": 2, "mod_channel_id": None, "approver_role_id": None, "approval_required": 1, "active": 1},
        ]
        games = await db.fetch_all(
            "SELECT game, enabled, channel_id, match_posts, match_filter, milestones FROM guild_games "
            "WHERE guild_id = 1 ORDER BY game"
        )
        assert games == [
            {"game": "aoe2", "enabled": 1, "channel_id": 700, "match_posts": "member_off",
             "match_filter": "all", "milestones": 0},
            {"game": "cs2", "enabled": 0, "channel_id": 701, "match_posts": "member_off",
             "match_filter": "all", "milestones": 0},
        ]
        usage = await db.fetch_all("SELECT guild_id, user_id, command, created_at FROM command_usage")
        assert usage == [
            {"guild_id": 1, "user_id": 100, "command": "profile", "created_at": "2026-03-01 09:00:00"}
        ]
    finally:
        await db.close()


async def test_accounts_become_players_links_and_server_links(tmp_path: Path) -> None:
    async def fill(legacy: Database) -> None:
        await add_guild(legacy, 1)
        await add_guild(legacy, 2)
        # The same person uses one account in two servers.
        await add_account(legacy, member_id=100, guild_id=1, account="1001", tracking=1)
        await add_account(
            legacy, member_id=100, guild_id=2, account="1001", status="pending", reviewed_by=None, tracking=None
        )
        # Another person, denied, with no display name stored.
        await add_account(
            legacy, member_id=200, guild_id=1, game="cs2", account="76561190000000001",
            display_name=None, status="rejected", reviewed_by=9,
        )

    db = await _upgrade(tmp_path, fill)
    try:
        players = await db.fetch_all("SELECT game, account_id, name FROM players ORDER BY id")
        assert players == [
            {"game": "aoe2", "account_id": "1001", "name": "rookfall"},
            {"game": "cs2", "account_id": "76561190000000001", "name": "76561190000000001"},
        ]
        links = await db.fetch_all("SELECT user_id, game, created_at FROM links ORDER BY id")
        assert links == [
            {"user_id": 100, "game": "aoe2", "created_at": "2026-02-01 08:00:00"},
            {"user_id": 200, "game": "cs2", "created_at": "2026-02-01 08:00:00"},
        ]
        server_links = await db.fetch_all(
            "SELECT l.user_id, gl.guild_id, gl.status, gl.match_posts, gl.requested_at, gl.reviewed_by, "
            "gl.reviewed_at FROM guild_links gl JOIN links l ON l.id = gl.link_id ORDER BY gl.id"
        )
        assert server_links == [
            {"user_id": 100, "guild_id": 1, "status": "active", "match_posts": 1,
             "requested_at": "2026-02-01 08:00:00", "reviewed_by": 9, "reviewed_at": "2026-03-01 10:00:00"},
            {"user_id": 100, "guild_id": 2, "status": "pending", "match_posts": 0,
             "requested_at": "2026-02-01 08:00:00", "reviewed_by": None, "reviewed_at": None},
            {"user_id": 200, "guild_id": 1, "status": "denied", "match_posts": 0,
             "requested_at": "2026-02-01 08:00:00", "reviewed_by": 9, "reviewed_at": "2026-03-01 10:00:00"},
        ]
    finally:
        await db.close()


async def test_conflicting_account_is_dropped_and_logged(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    async def fill(legacy: Database) -> None:
        await add_guild(legacy, 1)
        await add_guild(legacy, 2)
        await add_account(legacy, member_id=100, guild_id=1, account="1001", status="approved")
        await add_account(legacy, member_id=100, guild_id=2, account="2002", status="pending", reviewed_by=None)

    with caplog.at_level(logging.WARNING, logger="dm4z_bot.db.migrations.m004_rewrite_schema"):
        db = await _upgrade(tmp_path, fill)
    try:
        assert await db.fetch_all("SELECT account_id FROM players") == [{"account_id": "1001"}]
        assert await db.fetch_all("SELECT guild_id FROM guild_links") == [{"guild_id": 1}]
        assert "member 100 in guild 2 had aoe2 account 2002; account 1001 is kept" in caplog.text
    finally:
        await db.close()


async def test_newest_snapshot_of_a_player_is_kept(tmp_path: Path) -> None:
    async def fill(legacy: Database) -> None:
        await add_guild(legacy, 1)
        await add_guild(legacy, 2)
        first = await add_account(legacy, member_id=100, guild_id=1, account="1001")
        second = await add_account(legacy, member_id=100, guild_id=2, account="1001")
        without_stats = await add_account(legacy, member_id=200, guild_id=1, account="3003")
        assert without_stats
        await legacy.execute(
            "INSERT INTO game_stats (game_account_id, stats_json, updated_at) VALUES (?, ?, ?)",
            (second, '{"name": "new"}', "2026-03-05 10:00:00"),
        )
        await legacy.execute(
            "INSERT INTO game_stats (game_account_id, stats_json, updated_at) VALUES (?, ?, ?)",
            (first, '{"name": "old"}', "2026-03-01 10:00:00"),
        )

    db = await _upgrade(tmp_path, fill)
    try:
        rows = await db.fetch_all(
            "SELECT account_id, profile_json, fetched_at, checked_at FROM players ORDER BY account_id"
        )
        assert rows == [
            {"account_id": "1001", "profile_json": '{"name": "new"}',
             "fetched_at": "2026-03-05 10:00:00", "checked_at": "2026-03-05 10:00:00"},
            {"account_id": "3003", "profile_json": None, "fetched_at": None, "checked_at": None},
        ]
    finally:
        await db.close()


async def test_live_matches_are_carried_over_once_per_server(tmp_path: Path) -> None:
    async def fill(legacy: Database) -> None:
        await add_guild(legacy, 1)
        await add_guild(legacy, 2)
        account = await add_account(legacy, member_id=100, guild_id=1, account="1001")
        insert = (
            "INSERT INTO tracked_matches (match_id, guild_id, channel_id, message_id, account_id, status, "
            "match_data, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, '2026-03-10 20:00:00')"
        )
        await legacy.execute(insert, ("500", 1, 700, 9001, account, "active", '{"matchId": 500}'))
        # The old bot could post the same match twice in one server.
        await legacy.execute(insert, ("500", 1, 700, 9002, account, "active", '{"matchId": 500}'))
        await legacy.execute(insert, ("500", 2, 800, 9003, account, "active", None))
        await legacy.execute(insert, ("400", 1, 700, 9004, account, "finished", '{"matchId": 400}'))
        await legacy.execute(insert, ("600", 1, 700, None, account, "active", '{"matchId": 600}'))

    db = await _upgrade(tmp_path, fill)
    try:
        matches = await db.fetch_all("SELECT game, external_id, status, data_json, created_at FROM matches")
        assert matches == [
            {"game": "aoe2", "external_id": "500", "status": "live", "data_json": '{"matchId": 500}',
             "created_at": "2026-03-10 20:00:00"}
        ]
        posts = await db.fetch_all(
            "SELECT guild_id, channel_id, message_id, state FROM match_posts ORDER BY guild_id"
        )
        assert posts == [
            {"guild_id": 1, "channel_id": 700, "message_id": 9001, "state": "live"},
            {"guild_id": 2, "channel_id": 800, "message_id": 9003, "state": "live"},
        ]
    finally:
        await db.close()


async def test_match_without_stored_data_gets_an_empty_object(tmp_path: Path) -> None:
    async def fill(legacy: Database) -> None:
        await add_guild(legacy, 1)
        account = await add_account(legacy, member_id=100, guild_id=1, account="1001")
        await legacy.execute(
            "INSERT INTO tracked_matches (match_id, guild_id, channel_id, message_id, account_id, status) "
            "VALUES ('700', 1, 700, 9001, ?, 'active')",
            (account,),
        )

    db = await _upgrade(tmp_path, fill)
    try:
        assert await db.fetch_all("SELECT data_json FROM matches") == [{"data_json": "{}"}]
    finally:
        await db.close()


async def test_legacy_tables_are_gone(tmp_path: Path) -> None:
    async def fill(legacy: Database) -> None:
        await add_guild(legacy, 1)

    db = await _upgrade(tmp_path, fill)
    try:
        rows = await db.fetch_all("SELECT name FROM sqlite_master WHERE type = 'table'")
        names = {row["name"] for row in rows}
        assert names.isdisjoint({"members", "game_accounts", "game_stats", "tracked_matches"})
        assert not any(name.startswith("legacy_") for name in names)
    finally:
        await db.close()
