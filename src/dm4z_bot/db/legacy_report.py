"""Preview what the rewrite migration will do to a pre-rewrite database.

Usage: python -m dm4z_bot.db.legacy_report path/to/copy-of-dm4z_bot.db

The file is opened read-only and is never changed.
"""
from __future__ import annotations

import sqlite3
import sys
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from dm4z_bot.db.legacy_import import DroppedAccount, LegacyAccount, plan_account_import

LEGACY_VERSION = 3

_LEGACY_TABLES = (
    "guilds",
    "guild_games",
    "members",
    "game_accounts",
    "game_stats",
    "tracked_matches",
    "command_usage",
)


class NotLegacyDatabase(Exception):
    """The file is not a database at the last pre-rewrite schema version."""


@dataclass(frozen=True)
class LegacyReport:
    table_counts: dict[str, int]
    players: int
    links: int
    guild_links: dict[str, int]
    match_posts_on: int
    live_match_posts: int
    dropped: tuple[DroppedAccount, ...]


def _schema_version(conn: sqlite3.Connection) -> int:
    try:
        row = conn.execute("SELECT COALESCE(MAX(version), 0) FROM schema_version").fetchone()
    except sqlite3.OperationalError:
        return 0
    return int(row[0])


def build_report(path: str) -> LegacyReport:
    conn = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        version = _schema_version(conn)
        if version > LEGACY_VERSION:
            raise NotLegacyDatabase(f"schema version {version}: this database is already migrated")
        if version < LEGACY_VERSION:
            raise NotLegacyDatabase(
                f"schema version {version}: expected {LEGACY_VERSION}; "
                "start the pre-rewrite bot once against this file first"
            )

        table_counts = {
            table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] for table in _LEGACY_TABLES
        }
        accounts = [
            LegacyAccount.from_row(row)
            for row in conn.execute(
                "SELECT id, member_id, guild_id, game, account_identifier, display_name, status, "
                "reviewed_by, COALESCE(tracking, 0) AS tracking, created_at, updated_at "
                "FROM game_accounts ORDER BY id"
            )
        ]
        live_match_posts = conn.execute(
            "SELECT COUNT(*) FROM (SELECT DISTINCT match_id, guild_id FROM tracked_matches "
            "WHERE status = 'active' AND message_id IS NOT NULL)"
        ).fetchone()[0]
    finally:
        conn.close()

    plan = plan_account_import(accounts)
    return LegacyReport(
        table_counts=table_counts,
        players=len({(account.game, account.account_identifier) for account in plan.kept}),
        links=len({(account.member_id, account.game) for account in plan.kept}),
        guild_links=dict(Counter(account.new_status.value for account in plan.kept)),
        match_posts_on=sum(1 for account in plan.kept if account.tracking),
        live_match_posts=live_match_posts,
        dropped=plan.dropped,
    )


def format_report(report: LegacyReport) -> str:
    lines = ["Rows today:"]
    lines += [f"  {table}: {count}" for table, count in report.table_counts.items()]
    lines += [
        "",
        "After the migration:",
        f"  players (distinct game accounts): {report.players}",
        f"  links (one per person and game): {report.links}",
    ]
    lines += [f"  server links, {status}: {count}" for status, count in sorted(report.guild_links.items())]
    lines += [
        f"  server links with match posts on: {report.match_posts_on}",
        f"  live match posts carried over: {report.live_match_posts}",
        "",
    ]
    if report.dropped:
        lines.append(f"Not carried over ({len(report.dropped)}):")
        for dropped in report.dropped:
            account = dropped.account
            lines.append(
                f"  member {account.member_id}, guild {account.guild_id}, {account.game}: "
                f"account {account.account_identifier} ({account.status}) loses to "
                f"account {dropped.kept_account_identifier}"
            )
    else:
        lines.append("Conflicts: none. Every account row is carried over.")
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 1:
        print("usage: python -m dm4z_bot.db.legacy_report <path-to-database-copy>", file=sys.stderr)
        return 2
    try:
        report = build_report(args[0])
    except (NotLegacyDatabase, sqlite3.Error) as error:
        print(f"Cannot report on {args[0]}: {error}", file=sys.stderr)
        return 1
    print(format_report(report))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
