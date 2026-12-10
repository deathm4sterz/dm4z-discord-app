"""Schema versions 1 to 3, as shipped by the bot before the rewrite.

Existing databases already have these applied. They stay in the chain so a new
database and an old one reach version 4 by the same path. The table definitions
must not change.
"""
from __future__ import annotations

from dm4z_bot.db.migrations.base import sql_migration

M001 = sql_migration(
    1,
    "initial schema",
    (
        """
        CREATE TABLE IF NOT EXISTS guilds (
            guild_id INTEGER PRIMARY KEY,
            created_at TEXT DEFAULT (datetime('now')),
            updated_at TEXT DEFAULT (datetime('now'))
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS guild_games (
            guild_id INTEGER NOT NULL,
            game TEXT NOT NULL,
            channel_id INTEGER,
            enabled INTEGER DEFAULT 1,
            created_at TEXT DEFAULT (datetime('now')),
            updated_at TEXT DEFAULT (datetime('now')),
            PRIMARY KEY (guild_id, game),
            FOREIGN KEY (guild_id) REFERENCES guilds(guild_id)
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS members (
            member_id INTEGER NOT NULL,
            guild_id INTEGER NOT NULL,
            created_at TEXT DEFAULT (datetime('now')),
            updated_at TEXT DEFAULT (datetime('now')),
            PRIMARY KEY (member_id, guild_id),
            FOREIGN KEY (guild_id) REFERENCES guilds(guild_id)
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS game_accounts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            member_id INTEGER NOT NULL,
            guild_id INTEGER NOT NULL,
            game TEXT NOT NULL,
            account_identifier TEXT NOT NULL,
            display_name TEXT,
            status TEXT NOT NULL DEFAULT 'pending',
            reviewed_by INTEGER,
            created_at TEXT DEFAULT (datetime('now')),
            updated_at TEXT DEFAULT (datetime('now')),
            FOREIGN KEY (member_id, guild_id) REFERENCES members(member_id, guild_id),
            UNIQUE(member_id, guild_id, game)
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS game_stats (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            game_account_id INTEGER NOT NULL,
            stats_json TEXT NOT NULL,
            created_at TEXT DEFAULT (datetime('now')),
            updated_at TEXT DEFAULT (datetime('now')),
            FOREIGN KEY (game_account_id) REFERENCES game_accounts(id)
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS command_usage (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            guild_id INTEGER NOT NULL,
            member_id INTEGER NOT NULL,
            command_name TEXT NOT NULL,
            created_at TEXT DEFAULT (datetime('now')),
            updated_at TEXT DEFAULT (datetime('now'))
        )
        """,
    ),
)

M002 = sql_migration(
    2,
    "mod channel",
    ("ALTER TABLE guilds ADD COLUMN mod_channel_id INTEGER",),
)

M003 = sql_migration(
    3,
    "match tracking",
    (
        "ALTER TABLE game_accounts ADD COLUMN tracking INTEGER DEFAULT 0",
        """
        CREATE TABLE IF NOT EXISTS tracked_matches (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            match_id TEXT NOT NULL,
            guild_id INTEGER NOT NULL,
            channel_id INTEGER NOT NULL,
            message_id INTEGER,
            account_id INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            match_data TEXT,
            created_at TEXT DEFAULT (datetime('now')),
            updated_at TEXT DEFAULT (datetime('now')),
            FOREIGN KEY (guild_id) REFERENCES guilds(guild_id),
            FOREIGN KEY (account_id) REFERENCES game_accounts(id)
        )
        """,
    ),
)
