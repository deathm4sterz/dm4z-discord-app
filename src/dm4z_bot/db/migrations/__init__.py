from __future__ import annotations

from dm4z_bot.db.migrations import legacy, m004_rewrite_schema
from dm4z_bot.db.migrations.base import Migration, sql_migration

MIGRATIONS: tuple[Migration, ...] = (
    legacy.M001,
    legacy.M002,
    legacy.M003,
    m004_rewrite_schema.MIGRATION,
)

__all__ = ["MIGRATIONS", "Migration", "sql_migration"]
