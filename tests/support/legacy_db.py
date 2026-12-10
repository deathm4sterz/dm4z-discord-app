"""Build a database as the pre-rewrite bot left it (schema version 3)."""
from __future__ import annotations

from dm4z_bot.db.database import Database
from dm4z_bot.db.migrations import MIGRATIONS

LEGACY_MIGRATIONS = MIGRATIONS[:3]


async def open_legacy_db(path: str) -> Database:
    db = Database(path, migrations=LEGACY_MIGRATIONS)
    await db.connect()
    return db


async def add_guild(db: Database, guild_id: int, mod_channel_id: int | None = None) -> None:
    await db.execute(
        "INSERT INTO guilds (guild_id, mod_channel_id) VALUES (?, ?)", (guild_id, mod_channel_id)
    )


async def add_account(
    db: Database,
    *,
    member_id: int,
    guild_id: int,
    game: str = "aoe2",
    account: str = "1001",
    display_name: str | None = "rookfall",
    status: str = "approved",
    reviewed_by: int | None = 9,
    tracking: int | None = 0,
    updated_at: str = "2026-03-01 10:00:00",
) -> int:
    await db.execute(
        "INSERT OR IGNORE INTO members (member_id, guild_id) VALUES (?, ?)", (member_id, guild_id)
    )
    result = await db.execute(
        "INSERT INTO game_accounts "
        "(member_id, guild_id, game, account_identifier, display_name, status, reviewed_by, tracking, "
        "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, '2026-02-01 08:00:00', ?)",
        (member_id, guild_id, game, account, display_name, status, reviewed_by, tracking, updated_at),
    )
    assert result.lastrowid is not None
    return result.lastrowid
