from __future__ import annotations

import asyncio
import logging
import os
import sqlite3
from collections.abc import Sequence
from contextlib import AbstractAsyncContextManager, nullcontext
from contextvars import ContextVar, Token
from dataclasses import dataclass
from pathlib import Path
from types import TracebackType
from typing import Any

import aiosqlite

from dm4z_bot.db.migrations import MIGRATIONS, Migration

logger = logging.getLogger(__name__)

MEMORY_PATH = ":memory:"

# The database whose transaction the current task is inside, if any.
_ACTIVE_TX: ContextVar[object | None] = ContextVar("dm4z_active_tx", default=None)


class MigrationError(RuntimeError):
    """A migration left the database in a state that fails its own checks."""


class DatabaseFileError(RuntimeError):
    """The database file, or the backup copy beside it, cannot be opened or written."""


def _current_user() -> str:
    getuid = getattr(os, "getuid", None)  # not there on Windows
    return f"user ID {getuid()}" if getuid else "the user the bot runs as"


def _access_problem(path: Path) -> str | None:
    """What the file system says is in the way of using `path`, if anything."""
    folder = path.parent
    if not folder.is_dir():
        return f"The folder {folder} does not exist."
    if not os.access(folder, os.W_OK | os.X_OK):
        return (
            f"The folder {folder} is not writable by {_current_user()}. The bot creates files beside the database: "
            "SQLite's -wal and -shm files, and a backup copy before an upgrade. "
            "With Docker, make the mounted host folder writable for that user."
        )
    if path.is_dir():
        return "That path is a folder, not a file."
    if path.exists() and not os.access(path, os.R_OK | os.W_OK):
        return f"The file cannot be read and written by {_current_user()}."
    return None


def _file_error(what: str, path: Path, error: sqlite3.OperationalError) -> DatabaseFileError:
    """Name the file and SQLite's complaint, and add the reason when the file system shows one."""
    path = path.resolve()
    message = f"{what} {path} ({error})."
    problem = _access_problem(path)
    return DatabaseFileError(f"{message} {problem}" if problem else message)


@dataclass(frozen=True)
class ExecResult:
    rowcount: int
    lastrowid: int | None


class _Transaction:
    """Holds the write lock from BEGIN to COMMIT or ROLLBACK.

    Entering it again from inside a transaction joins the outer one. Do not start
    tasks inside a transaction: a new task inherits the marker without the lock.
    """

    def __init__(self, db: Database) -> None:
        self._db = db
        self._token: Token[object | None] | None = None

    async def __aenter__(self) -> None:
        if _ACTIVE_TX.get() is self._db:
            return
        await self._db._lock.acquire()
        try:
            await self._db.conn.execute("BEGIN IMMEDIATE")
        except BaseException:
            self._db._lock.release()
            raise
        self._token = _ACTIVE_TX.set(self._db)

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        if self._token is None:
            return
        _ACTIVE_TX.reset(self._token)
        try:
            await self._db.conn.execute("ROLLBACK" if exc_type else "COMMIT")
        finally:
            self._db._lock.release()


class Database:
    """One SQLite connection shared by the whole bot.

    Statements outside a transaction commit on their own. Use `transaction()` when
    several statements must succeed or fail together.
    """

    def __init__(self, path: str, *, migrations: Sequence[Migration] = MIGRATIONS) -> None:
        self.path = path
        self._migrations = tuple(migrations)
        self._conn: aiosqlite.Connection | None = None
        self._lock = asyncio.Lock()

    @property
    def conn(self) -> aiosqlite.Connection:
        if self._conn is None:
            raise RuntimeError("Database not connected")
        return self._conn

    async def connect(self) -> None:
        try:
            await self._open()
            await self._migrate()
            await self.conn.execute("PRAGMA foreign_keys=ON")
        except BaseException:
            await self.close()
            raise
        logger.info("Database connected: %s", self.path)

    async def _open(self) -> None:
        try:
            self._conn = await aiosqlite.connect(self.path, isolation_level=None)
            self._conn.row_factory = aiosqlite.Row
            await self._conn.execute("PRAGMA journal_mode=WAL")
            # SQLite quietly opens a file it may not write as read-only, and BEGIN IMMEDIATE does not object
            # either. A write that is rolled back finds out now instead of at the first real write.
            await self._conn.execute("BEGIN IMMEDIATE")
            await self._conn.execute("CREATE TABLE dm4z_write_check (id INTEGER)")
            await self._conn.execute("ROLLBACK")
        except sqlite3.OperationalError as error:
            raise _file_error("Cannot open the database file", Path(self.path), error) from error

    async def close(self) -> None:
        if self._conn is not None:
            await self._conn.close()
            self._conn = None
            logger.info("Database connection closed")

    def transaction(self) -> _Transaction:
        return _Transaction(self)

    def _guard(self) -> AbstractAsyncContextManager[Any]:
        if _ACTIVE_TX.get() is self:
            return nullcontext()
        return self._lock

    async def execute(self, sql: str, params: Sequence[Any] = ()) -> ExecResult:
        async with self._guard():
            cursor = await self.conn.execute(sql, params)
            result = ExecResult(rowcount=cursor.rowcount, lastrowid=cursor.lastrowid)
            await cursor.close()
            return result

    async def fetch_all(self, sql: str, params: Sequence[Any] = ()) -> list[dict[str, Any]]:
        async with self._guard():
            cursor = await self.conn.execute(sql, params)
            rows = await cursor.fetchall()
            await cursor.close()
            return [dict(row) for row in rows]

    async def fetch_one(self, sql: str, params: Sequence[Any] = ()) -> dict[str, Any] | None:
        rows = await self.fetch_all(sql, params)
        return rows[0] if rows else None

    async def fetch_required(self, sql: str, params: Sequence[Any] = ()) -> dict[str, Any]:
        """Fetch a row that must exist, such as one that was just written."""
        row = await self.fetch_one(sql, params)
        if row is None:
            raise LookupError(f"Expected a row for: {sql.strip()}")
        return row

    async def schema_version(self) -> int:
        row = await self.fetch_required("SELECT COALESCE(MAX(version), 0) AS version FROM schema_version")
        return int(row["version"])

    async def _migrate(self) -> None:
        conn = self.conn
        await conn.execute("CREATE TABLE IF NOT EXISTS schema_version (version INTEGER PRIMARY KEY)")
        current = await self.schema_version()
        pending = [migration for migration in self._migrations if migration.version > current]
        if not pending:
            return

        if current > 0:
            await self._backup(current)

        # Table rebuilds need foreign keys off; each migration is checked before it commits.
        await conn.execute("PRAGMA foreign_keys=OFF")
        for migration in pending:
            logger.info("Applying migration %d (%s)", migration.version, migration.name)
            await conn.execute("BEGIN IMMEDIATE")
            try:
                await migration.apply(conn)
                cursor = await conn.execute("PRAGMA foreign_key_check")
                violations = await cursor.fetchall()
                if violations:
                    raise MigrationError(
                        f"Migration {migration.version} leaves {len(violations)} broken reference(s)"
                    )
                await conn.execute("INSERT INTO schema_version (version) VALUES (?)", (migration.version,))
            except BaseException:
                await conn.execute("ROLLBACK")
                raise
            await conn.execute("COMMIT")
        logger.info("Database schema at version %d", pending[-1].version)

    async def _backup(self, version: int) -> None:
        """Copy the database to a side file before it is upgraded."""
        if self.path == MEMORY_PATH:
            return
        target = Path(f"{self.path}.v{version}.bak")
        if target.exists():
            logger.info("Backup %s already exists, keeping it", target)
            return
        try:
            await self.conn.execute("VACUUM INTO ?", (str(target),))
        except sqlite3.OperationalError as error:
            what = "The database was not upgraded, because the bot cannot write its backup copy"
            raise _file_error(what, target, error) from error
        logger.info("Database copied to %s before upgrading", target)
