"""Schema version 4: the rewrite's data model, with existing data carried over.

Accounts used to be linked per server. They become one link per person and game
(`links`) plus an opt-in row per server (`guild_links`), both pointing at a
shared `players` row. See `dm4z_bot.db.legacy_import` for the conflict rule.
"""
from __future__ import annotations

import logging
from datetime import UTC, datetime

import aiosqlite

from dm4z_bot.db.legacy_import import LEGACY_GAME_FOR_MATCHES, LegacyAccount, plan_account_import
from dm4z_bot.db.migrations.base import Migration
from dm4z_bot.db.timefmt import to_db

logger = logging.getLogger(__name__)

_RENAME_LEGACY = (
    "ALTER TABLE guilds RENAME TO legacy_guilds",
    "ALTER TABLE guild_games RENAME TO legacy_guild_games",
    "ALTER TABLE command_usage RENAME TO legacy_command_usage",
)

SCHEMA = (
    """
    CREATE TABLE guilds (
        guild_id          INTEGER PRIMARY KEY,
        mod_channel_id    INTEGER,
        approver_role_id  INTEGER,
        approval_required INTEGER NOT NULL DEFAULT 1 CHECK (approval_required IN (0, 1)),
        active            INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
        created_at        TEXT NOT NULL,
        updated_at        TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE guild_games (
        guild_id             INTEGER NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
        game                 TEXT NOT NULL,
        enabled              INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1)),
        channel_id           INTEGER,
        panel_message_id     INTEGER,
        match_posts          TEXT NOT NULL DEFAULT 'member_off'
                             CHECK (match_posts IN ('off', 'member_off', 'member_on')),
        match_filter         TEXT NOT NULL DEFAULT 'all'
                             CHECK (match_filter IN ('all', 'ranked', 'shared')),
        leaderboard_mode     TEXT,
        weekly_post_dow      INTEGER CHECK (weekly_post_dow BETWEEN 0 AND 6),
        weekly_post_hour_utc INTEGER CHECK (weekly_post_hour_utc BETWEEN 0 AND 23),
        milestones           INTEGER NOT NULL DEFAULT 0 CHECK (milestones IN (0, 1)),
        created_at           TEXT NOT NULL,
        updated_at           TEXT NOT NULL,
        PRIMARY KEY (guild_id, game)
    )
    """,
    """
    CREATE TABLE players (
        id             INTEGER PRIMARY KEY,
        game           TEXT NOT NULL,
        account_id     TEXT NOT NULL,
        name           TEXT NOT NULL,
        profile_json   TEXT,
        fetched_at     TEXT,
        checked_at     TEXT,
        fetch_failures INTEGER NOT NULL DEFAULT 0,
        created_at     TEXT NOT NULL,
        updated_at     TEXT NOT NULL,
        UNIQUE (game, account_id)
    )
    """,
    """
    CREATE TABLE links (
        id         INTEGER PRIMARY KEY,
        user_id    INTEGER NOT NULL,
        game       TEXT NOT NULL,
        player_id  INTEGER NOT NULL REFERENCES players(id),
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        UNIQUE (user_id, game)
    )
    """,
    "CREATE INDEX links_player ON links(player_id)",
    """
    CREATE TABLE guild_links (
        id                    INTEGER PRIMARY KEY,
        link_id               INTEGER NOT NULL REFERENCES links(id) ON DELETE CASCADE,
        guild_id              INTEGER NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
        status                TEXT NOT NULL CHECK (status IN ('pending', 'active', 'denied')),
        match_posts           INTEGER NOT NULL DEFAULT 0 CHECK (match_posts IN (0, 1)),
        match_posts_locked_by INTEGER,
        requested_at          TEXT NOT NULL,
        reviewed_by           INTEGER,
        reviewed_at           TEXT,
        deny_reason           TEXT,
        mod_channel_id        INTEGER,
        mod_message_id        INTEGER,
        reminded_at           TEXT,
        updated_at            TEXT NOT NULL,
        UNIQUE (link_id, guild_id)
    )
    """,
    "CREATE INDEX guild_links_guild_status ON guild_links(guild_id, status)",
    """
    CREATE UNIQUE INDEX guild_links_mod_message ON guild_links(mod_message_id)
    WHERE mod_message_id IS NOT NULL
    """,
    """
    CREATE TABLE follows (
        guild_id   INTEGER NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
        player_id  INTEGER NOT NULL REFERENCES players(id),
        label      TEXT,
        added_by   INTEGER NOT NULL,
        created_at TEXT NOT NULL,
        PRIMARY KEY (guild_id, player_id)
    )
    """,
    """
    CREATE TABLE rating_history (
        player_id   INTEGER NOT NULL REFERENCES players(id) ON DELETE CASCADE,
        mode        TEXT NOT NULL,
        recorded_at TEXT NOT NULL,
        rating      INTEGER,
        wins        INTEGER,
        losses      INTEGER,
        PRIMARY KEY (player_id, mode, recorded_at)
    ) WITHOUT ROWID
    """,
    """
    CREATE TABLE matches (
        id          INTEGER PRIMARY KEY,
        game        TEXT NOT NULL,
        external_id TEXT NOT NULL,
        status      TEXT NOT NULL CHECK (status IN ('live', 'finished', 'unresolved')),
        started_at  TEXT,
        finished_at TEXT,
        data_json   TEXT NOT NULL,
        result_json TEXT,
        created_at  TEXT NOT NULL,
        updated_at  TEXT NOT NULL,
        UNIQUE (game, external_id)
    )
    """,
    "CREATE INDEX matches_status ON matches(status)",
    """
    CREATE TABLE match_players (
        match_id  INTEGER NOT NULL REFERENCES matches(id) ON DELETE CASCADE,
        player_id INTEGER NOT NULL REFERENCES players(id) ON DELETE CASCADE,
        team      INTEGER,
        won       INTEGER CHECK (won IN (0, 1)),
        PRIMARY KEY (match_id, player_id)
    ) WITHOUT ROWID
    """,
    "CREATE INDEX match_players_player ON match_players(player_id)",
    """
    CREATE TABLE match_posts (
        match_id   INTEGER NOT NULL REFERENCES matches(id) ON DELETE CASCADE,
        guild_id   INTEGER NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
        channel_id INTEGER NOT NULL,
        message_id INTEGER,
        state      TEXT NOT NULL CHECK (state IN ('sending', 'live', 'final', 'failed')),
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        PRIMARY KEY (match_id, guild_id)
    ) WITHOUT ROWID
    """,
    """
    CREATE TABLE rank_roles (
        guild_id   INTEGER NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
        game       TEXT NOT NULL,
        mode       TEXT NOT NULL,
        role_id    INTEGER NOT NULL,
        min_rating INTEGER NOT NULL,
        PRIMARY KEY (guild_id, game, mode, role_id)
    ) WITHOUT ROWID
    """,
    """
    CREATE TABLE announcements (
        guild_id   INTEGER NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
        player_id  INTEGER NOT NULL REFERENCES players(id) ON DELETE CASCADE,
        kind       TEXT NOT NULL,
        value      TEXT NOT NULL,
        created_at TEXT NOT NULL,
        PRIMARY KEY (guild_id, player_id, kind, value)
    ) WITHOUT ROWID
    """,
    """
    CREATE TABLE job_runs (
        job_key TEXT PRIMARY KEY,
        ran_at  TEXT NOT NULL
    ) WITHOUT ROWID
    """,
    """
    CREATE TABLE audit_log (
        id             INTEGER PRIMARY KEY,
        guild_id       INTEGER NOT NULL,
        actor_id       INTEGER,
        action         TEXT NOT NULL,
        target_user_id INTEGER,
        game           TEXT,
        detail_json    TEXT,
        created_at     TEXT NOT NULL
    )
    """,
    "CREATE INDEX audit_log_guild_time ON audit_log(guild_id, created_at)",
    """
    CREATE TABLE command_usage (
        id         INTEGER PRIMARY KEY,
        guild_id   INTEGER NOT NULL,
        user_id    INTEGER NOT NULL,
        command    TEXT NOT NULL,
        created_at TEXT NOT NULL
    )
    """,
    "CREATE INDEX command_usage_time ON command_usage(created_at)",
)

_DROP_LEGACY = (
    "DROP TABLE tracked_matches",
    "DROP TABLE game_stats",
    "DROP TABLE game_accounts",
    "DROP TABLE members",
    "DROP TABLE legacy_guild_games",
    "DROP TABLE legacy_command_usage",
    "DROP TABLE legacy_guilds",
)

_ENSURE_GUILD = (
    "INSERT INTO guilds (guild_id, created_at, updated_at) VALUES (?, ?, ?) "
    "ON CONFLICT(guild_id) DO NOTHING"
)


async def _import_settings(conn: aiosqlite.Connection, now: str) -> None:
    await conn.execute(
        "INSERT INTO guilds (guild_id, mod_channel_id, created_at, updated_at) "
        "SELECT guild_id, mod_channel_id, COALESCE(created_at, ?), COALESCE(updated_at, ?) "
        "FROM legacy_guilds",
        (now, now),
    )
    await conn.execute(
        "INSERT INTO guild_games (guild_id, game, enabled, channel_id, created_at, updated_at) "
        "SELECT guild_id, game, COALESCE(enabled, 1), channel_id, "
        "COALESCE(created_at, ?), COALESCE(updated_at, ?) FROM legacy_guild_games",
        (now, now),
    )
    await conn.execute(
        "INSERT INTO command_usage (guild_id, user_id, command, created_at) "
        "SELECT guild_id, member_id, command_name, COALESCE(created_at, ?) FROM legacy_command_usage",
        (now,),
    )


async def _import_accounts(conn: aiosqlite.Connection, now: str) -> None:
    cursor = await conn.execute(
        "SELECT id, member_id, guild_id, game, account_identifier, display_name, status, "
        "reviewed_by, COALESCE(tracking, 0) AS tracking, created_at, updated_at "
        "FROM game_accounts ORDER BY id"
    )
    plan = plan_account_import(LegacyAccount.from_row(row) for row in await cursor.fetchall())

    for dropped in plan.dropped:
        account = dropped.account
        logger.warning(
            "Not carried over: member %d in guild %d had %s account %s; account %s is kept",
            account.member_id, account.guild_id, account.game,
            account.account_identifier, dropped.kept_account_identifier,
        )

    for account in plan.kept:
        await conn.execute(_ENSURE_GUILD, (account.guild_id, now, now))
        await conn.execute(
            "INSERT INTO players (game, account_id, name, created_at, updated_at) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(game, account_id) DO NOTHING",
            (
                account.game,
                account.account_identifier,
                account.display_name or account.account_identifier,
                now,
                now,
            ),
        )
        await conn.execute(
            "INSERT INTO links (user_id, game, player_id, created_at, updated_at) "
            "SELECT ?, ?, id, ?, ? FROM players WHERE game = ? AND account_id = ? "
            "ON CONFLICT(user_id, game) DO NOTHING",
            (
                account.member_id,
                account.game,
                account.created_at or now,
                now,
                account.game,
                account.account_identifier,
            ),
        )
        await conn.execute(
            "INSERT INTO guild_links "
            "(link_id, guild_id, status, match_posts, requested_at, reviewed_by, reviewed_at, updated_at) "
            "SELECT id, ?, ?, ?, ?, ?, ?, ? FROM links WHERE user_id = ? AND game = ?",
            (
                account.guild_id,
                account.new_status.value,
                int(account.tracking),
                account.created_at or now,
                account.reviewed_by,
                account.updated_at if account.reviewed_by is not None else None,
                account.updated_at or now,
                account.member_id,
                account.game,
            ),
        )


async def _import_snapshots(conn: aiosqlite.Connection, now: str) -> None:
    cursor = await conn.execute(
        "SELECT ga.game, ga.account_identifier, gs.stats_json, COALESCE(gs.updated_at, ?) AS fetched_at "
        "FROM game_stats gs JOIN game_accounts ga ON ga.id = gs.game_account_id "
        "ORDER BY fetched_at, gs.id",
        (now,),
    )
    # Rows are ordered oldest first, so the newest snapshot of a player is written last.
    for row in await cursor.fetchall():
        await conn.execute(
            "UPDATE players SET profile_json = ?, fetched_at = ?, checked_at = ? "
            "WHERE game = ? AND account_id = ?",
            (row["stats_json"], row["fetched_at"], row["fetched_at"], row["game"], str(row["account_identifier"])),
        )


async def _import_live_matches(conn: aiosqlite.Connection, now: str) -> None:
    cursor = await conn.execute(
        "SELECT match_id, guild_id, channel_id, message_id, match_data, COALESCE(created_at, ?) AS created_at "
        "FROM tracked_matches WHERE status = 'active' AND message_id IS NOT NULL ORDER BY id",
        (now,),
    )
    for row in await cursor.fetchall():
        external_id = str(row["match_id"])
        await conn.execute(_ENSURE_GUILD, (row["guild_id"], now, now))
        await conn.execute(
            "INSERT INTO matches (game, external_id, status, data_json, created_at, updated_at) "
            "VALUES (?, ?, 'live', ?, ?, ?) ON CONFLICT(game, external_id) DO NOTHING",
            (LEGACY_GAME_FOR_MATCHES, external_id, row["match_data"] or "{}", row["created_at"], now),
        )
        await conn.execute(
            "INSERT INTO match_posts (match_id, guild_id, channel_id, message_id, state, created_at, updated_at) "
            "SELECT id, ?, ?, ?, 'live', ?, ? FROM matches WHERE game = ? AND external_id = ? "
            "ON CONFLICT(match_id, guild_id) DO NOTHING",
            (
                row["guild_id"],
                row["channel_id"],
                row["message_id"],
                row["created_at"],
                now,
                LEGACY_GAME_FOR_MATCHES,
                external_id,
            ),
        )


async def apply(conn: aiosqlite.Connection) -> None:
    now = to_db(datetime.now(UTC))
    for statement in _RENAME_LEGACY:
        await conn.execute(statement)
    for statement in SCHEMA:
        await conn.execute(statement)
    await _import_settings(conn, now)
    await _import_accounts(conn, now)
    await _import_snapshots(conn, now)
    await _import_live_matches(conn, now)
    for statement in _DROP_LEGACY:
        await conn.execute(statement)


MIGRATION = Migration(version=4, name="rewrite schema", apply=apply)
