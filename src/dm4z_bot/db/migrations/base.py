from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass

import aiosqlite

ApplyFn = Callable[[aiosqlite.Connection], Awaitable[None]]


@dataclass(frozen=True)
class Migration:
    """One schema step. The runner wraps `apply` in a transaction."""

    version: int
    name: str
    apply: ApplyFn


def sql_migration(version: int, name: str, statements: Sequence[str]) -> Migration:
    """Build a migration that runs plain SQL statements in order."""

    async def apply(conn: aiosqlite.Connection) -> None:
        for statement in statements:
            await conn.execute(statement)

    return Migration(version=version, name=name, apply=apply)
