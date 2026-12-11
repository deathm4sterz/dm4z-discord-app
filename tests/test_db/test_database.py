from __future__ import annotations

import asyncio
import os
import sqlite3
import stat
from pathlib import Path

import aiosqlite
import pytest

from dm4z_bot.db.database import Database, DatabaseFileError, MigrationError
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
    assert "dm4z_write_check" not in await _table_names(again)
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


def _sqlite_refuses_to_open(monkeypatch: pytest.MonkeyPatch, complaint: str = "unable to open database file") -> None:
    async def refuse(*args: object, **kwargs: object) -> None:
        raise sqlite3.OperationalError(complaint)

    monkeypatch.setattr(aiosqlite, "connect", refuse)


def _belongs_to_someone_else(monkeypatch: pytest.MonkeyPatch, denied: Path) -> None:
    """Make one path look like the bot's user may not use it, as on a folder mounted from a Docker host."""
    real = os.access

    def access(path: str | os.PathLike[str], mode: int) -> bool:
        return Path(path) != denied.resolve() and real(path, mode)

    monkeypatch.setattr(os, "access", access)


async def test_missing_folder_is_named(tmp_path: Path) -> None:
    path = tmp_path / "missing" / "bot.db"
    db = Database(str(path))

    with pytest.raises(DatabaseFileError) as caught:
        await db.connect()

    assert str(caught.value) == (
        f"Cannot open the database file {path.resolve()} (unable to open database file). "
        f"The folder {path.resolve().parent} does not exist."
    )
    assert isinstance(caught.value.__cause__, sqlite3.OperationalError)
    assert db._conn is None


async def test_database_path_that_is_a_folder_is_named(tmp_path: Path) -> None:
    path = tmp_path / "bot.db"
    path.mkdir()

    with pytest.raises(DatabaseFileError) as caught:
        await Database(str(path)).connect()

    assert str(caught.value).endswith("That path is a folder, not a file.")


@pytest.mark.parametrize(("uid", "who"), [(1000, "user ID 1000"), (None, "the user the bot runs as")])
async def test_folder_the_bot_may_not_write_is_explained(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, uid: int | None, who: str
) -> None:
    _sqlite_refuses_to_open(monkeypatch)
    _belongs_to_someone_else(monkeypatch, tmp_path)
    if uid is None:
        monkeypatch.delattr(os, "getuid", raising=False)  # Windows has none
    else:
        monkeypatch.setattr(os, "getuid", lambda: uid, raising=False)

    with pytest.raises(DatabaseFileError) as caught:
        await Database(str(tmp_path / "bot.db")).connect()

    message = str(caught.value)
    assert f"The folder {tmp_path.resolve()} is not writable by {who}." in message
    assert "a backup copy before an upgrade" in message
    assert message.endswith("With Docker, make the mounted host folder writable for that user.")


async def test_file_the_bot_may_not_write_is_named(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "bot.db"
    path.touch()
    _sqlite_refuses_to_open(monkeypatch)
    _belongs_to_someone_else(monkeypatch, path)

    with pytest.raises(DatabaseFileError) as caught:
        await Database(str(path)).connect()

    assert "The file cannot be read and written by" in str(caught.value)


@pytest.mark.skipif(getattr(os, "geteuid", lambda: 1000)() == 0, reason="root may write any file")
async def test_read_only_database_file_is_refused_at_the_start(tmp_path: Path) -> None:
    path = tmp_path / "bot.db"
    plain = sqlite3.connect(path)
    plain.execute("PRAGMA journal_mode=WAL")  # as the bot leaves it, so that opening it writes nothing
    plain.execute("CREATE TABLE kept (id INTEGER)")
    plain.commit()
    plain.close()
    path.chmod(stat.S_IREAD)

    db = Database(str(path))
    try:
        with pytest.raises(DatabaseFileError) as caught:
            await db.connect()
    finally:
        path.chmod(stat.S_IREAD | stat.S_IWRITE)

    message = str(caught.value)
    assert message.startswith(f"Cannot open the database file {path.resolve()} (attempt to write a readonly database).")
    assert "The file cannot be read and written by" in message
    assert db._conn is None


async def test_open_error_with_nothing_wrong_on_disk_keeps_to_what_sqlite_said(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "bot.db"
    _sqlite_refuses_to_open(monkeypatch, "database is locked")

    with pytest.raises(DatabaseFileError) as caught:
        await Database(str(path)).connect()

    assert str(caught.value) == f"Cannot open the database file {path.resolve()} (database is locked)."


async def test_upgrade_stops_when_the_backup_cannot_be_written(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = str(tmp_path / "bot.db")
    legacy = await open_legacy_db(path)
    await add_guild(legacy, 1, mod_channel_id=55)
    await legacy.close()
    backup = Path(f"{path}.v3.bak")
    execute = aiosqlite.Connection.execute

    async def no_copy(conn: aiosqlite.Connection, sql: str, parameters: tuple[object, ...] = ()) -> aiosqlite.Cursor:
        if sql.startswith("VACUUM INTO"):
            raise sqlite3.OperationalError(f"unable to open database: {backup}")
        return await execute(conn, sql, parameters)

    db = Database(path)
    with monkeypatch.context() as patch:
        patch.setattr(aiosqlite.Connection, "execute", no_copy)
        with pytest.raises(DatabaseFileError) as caught:
            await db.connect()

    message = str(caught.value)
    assert message.startswith("The database was not upgraded, because the bot cannot write its backup copy")
    assert str(backup.resolve()) in message
    assert db._conn is None
    assert not backup.exists()

    untouched = await open_legacy_db(path)
    assert await untouched.schema_version() == 3
    assert await untouched.fetch_all("SELECT guild_id, mod_channel_id FROM guilds") == [
        {"guild_id": 1, "mod_channel_id": 55}
    ]
    await untouched.close()
