from __future__ import annotations

import asyncio
import sqlite3
from pathlib import Path

import aiosqlite
import pytest

from dm4z_bot.db.database import Database, MigrationError
from dm4z_bot.db.migrations import MIGRATIONS, Migration, sql_migration
from tests.support.legacy_db import LEGACY_MIGRATIONS, add_guild, open_legacy_db

NEW_TABLES = {
    "guilds", "guild_games", "players", "links", "guild_links", "follows", "rating_history",
    "matches", "match_players", "match_posts", "rank_roles", "announcements", "job_runs",
    "audit_log", "command_usage", "schema_version",
}
LEGACY_ONLY_TABLES = {"members", "game_accounts", "game_stats", "tracked_matches"}


async def _table_names(db: Database) -> set[str]:
    rows = await db.fetch_all("SELECT name FROM sqlite_master WHERE type = 'table'")
    return {row["name"] for row in rows if not row["name"].startswith("sqlite_")}


async def test_new_database_reaches_latest_schema(db: Database) -> None:
    assert await db.schema_version() == MIGRATIONS[-1].version
    assert await _table_names(db) == NEW_TABLES


async def test_conn_requires_connect() -> None:
    db = Database(":memory:")
    with pytest.raises(RuntimeError, match="not connected"):
        _ = db.conn


async def test_close_is_safe_when_never_connected() -> None:
    await Database(":memory:").close()


async def test_execute_reports_rowcount_and_lastrowid(db: Database) -> None:
    inserted = await db.execute(
        "INSERT INTO command_usage (guild_id, user_id, command, created_at) VALUES (1, 2, 'help', 'now')"
    )
    assert inserted.rowcount == 1
    assert inserted.lastrowid == 1

    updated = await db.execute("UPDATE command_usage SET command = 'link' WHERE guild_id = 99")
    assert updated.rowcount == 0


async def test_fetch_helpers(db: Database) -> None:
    await db.execute(
        "INSERT INTO command_usage (guild_id, user_id, command, created_at) VALUES (1, 2, 'help', 'now')"
    )
    assert await db.fetch_one("SELECT command FROM command_usage WHERE guild_id = ?", (1,)) == {"command": "help"}
    assert await db.fetch_one("SELECT command FROM command_usage WHERE guild_id = ?", (2,)) is None
    assert await db.fetch_all("SELECT user_id FROM command_usage") == [{"user_id": 2}]
    assert await db.fetch_required("SELECT user_id FROM command_usage") == {"user_id": 2}
    with pytest.raises(LookupError, match="Expected a row"):
        await db.fetch_required("SELECT user_id FROM command_usage WHERE guild_id = 2")


async def test_foreign_keys_are_enforced(db: Database) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        await db.execute(
            "INSERT INTO links (user_id, game, player_id, created_at, updated_at) VALUES (1, 'aoe2', 999, 'a', 'b')"
        )


async def test_transaction_commits(db: Database) -> None:
    async with db.transaction():
        await db.execute("INSERT INTO job_runs (job_key, ran_at) VALUES ('a', 'now')")
        await db.execute("INSERT INTO job_runs (job_key, ran_at) VALUES ('b', 'now')")
    assert len(await db.fetch_all("SELECT job_key FROM job_runs")) == 2


async def test_transaction_rolls_back_on_error(db: Database) -> None:
    with pytest.raises(ValueError, match="boom"):
        async with db.transaction():
            await db.execute("INSERT INTO job_runs (job_key, ran_at) VALUES ('a', 'now')")
            raise ValueError("boom")
    assert await db.fetch_all("SELECT job_key FROM job_runs") == []
    # The lock is free again and the database still works.
    await db.execute("INSERT INTO job_runs (job_key, ran_at) VALUES ('c', 'now')")


async def test_nested_transaction_joins_the_outer_one(db: Database) -> None:
    with pytest.raises(ValueError, match="outer"):
        async with db.transaction():
            async with db.transaction():
                await db.execute("INSERT INTO job_runs (job_key, ran_at) VALUES ('inner', 'now')")
            # The inner block did not commit on its own.
            raise ValueError("outer")
    assert await db.fetch_all("SELECT job_key FROM job_runs") == []


async def test_transaction_on_unconnected_database_releases_the_lock() -> None:
    db = Database(":memory:")
    with pytest.raises(RuntimeError, match="not connected"):
        async with db.transaction():
            pytest.fail("the block must not run")  # pragma: no cover
    assert not db._lock.locked()


async def test_other_tasks_wait_for_a_running_transaction(db: Database) -> None:
    inside = asyncio.Event()
    release = asyncio.Event()
    order: list[str] = []

    async def holder() -> None:
        async with db.transaction():
            await db.execute("INSERT INTO job_runs (job_key, ran_at) VALUES ('held', 'now')")
            inside.set()
            await release.wait()
            order.append("holder commits")

    async def outsider() -> None:
        await inside.wait()
        rows = await db.fetch_all("SELECT job_key FROM job_runs")
        order.append(f"outsider sees {len(rows)} row(s)")

    tasks = [asyncio.create_task(holder()), asyncio.create_task(outsider())]
    await inside.wait()
    await asyncio.sleep(0.01)
    assert order == []
    release.set()
    await asyncio.gather(*tasks)
    assert order == ["holder commits", "outsider sees 1 row(s)"]


async def test_failed_migration_rolls_back_and_closes(tmp_path: Path) -> None:
    path = str(tmp_path / "bot.db")

    async def broken(conn: aiosqlite.Connection) -> None:
        await conn.execute("CREATE TABLE half_done (id INTEGER)")
        raise RuntimeError("migration exploded")

    good = sql_migration(1, "first", ("CREATE TABLE kept (id INTEGER)",))
    bad = Migration(version=2, name="broken", apply=broken)

    db = Database(path, migrations=(good, bad))
    with pytest.raises(RuntimeError, match="migration exploded"):
        await db.connect()
    assert db._conn is None

    reopened = Database(path, migrations=(good,))
    await reopened.connect()
    assert await reopened.schema_version() == 1
    assert await _table_names(reopened) == {"kept", "schema_version"}
    await reopened.close()


async def test_migration_with_broken_references_is_rejected() -> None:
    orphan = sql_migration(
        1,
        "orphan",
        (
            "CREATE TABLE parent (id INTEGER PRIMARY KEY)",
            "CREATE TABLE child (parent_id INTEGER REFERENCES parent(id))",
            "INSERT INTO child (parent_id) VALUES (42)",
        ),
    )
    db = Database(":memory:", migrations=(orphan,))
    with pytest.raises(MigrationError, match="1 broken reference"):
        await db.connect()


async def test_upgrade_copies_the_database_first(tmp_path: Path) -> None:
    path = str(tmp_path / "bot.db")
    legacy = await open_legacy_db(path)
    await add_guild(legacy, 1, mod_channel_id=55)
    await legacy.close()
    backup = Path(f"{path}.v3.bak")
    assert not backup.exists()

    db = Database(path)
    await db.connect()
    assert await db.schema_version() == 4
    await db.close()

    assert backup.exists()
    copy = sqlite3.connect(backup)
    try:
        assert copy.execute("SELECT guild_id, mod_channel_id FROM guilds").fetchall() == [(1, 55)]
        assert copy.execute("SELECT MAX(version) FROM schema_version").fetchone() == (3,)
    finally:
        copy.close()


async def test_new_file_database_needs_no_backup(tmp_path: Path) -> None:
    path = str(tmp_path / "fresh.db")
    db = Database(path)
    await db.connect()
    await db.close()
    assert [item.name for item in tmp_path.iterdir() if item.name.endswith(".bak")] == []

    # Opening it again finds nothing to migrate.
    again = Database(path)
    await again.connect()
    assert await again.schema_version() == 4
    await again.close()


async def test_existing_backup_is_kept(tmp_path: Path) -> None:
    path = str(tmp_path / "bot.db")
    legacy = await open_legacy_db(path)
    await legacy.close()
    backup = Path(f"{path}.v3.bak")
    backup.write_text("earlier backup")

    db = Database(path)
    await db.connect()
    await db.close()
    assert backup.read_text() == "earlier backup"


async def test_memory_database_upgrade_skips_the_backup() -> None:
    db = Database(":memory:", migrations=LEGACY_MIGRATIONS)
    await db.connect()
    db._migrations = MIGRATIONS
    await db._migrate()
    assert await db.schema_version() == 4
    await db.close()
