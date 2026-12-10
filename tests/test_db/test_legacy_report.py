from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from dm4z_bot.db.database import Database
from dm4z_bot.db.legacy_report import NotLegacyDatabase, build_report, format_report, main
from tests.support.legacy_db import add_account, add_guild, open_legacy_db


async def _legacy_file(tmp_path: Path, *, conflict: bool) -> str:
    path = str(tmp_path / "copy.db")
    legacy = await open_legacy_db(path)
    await add_guild(legacy, 1)
    await add_guild(legacy, 2)
    account = await add_account(legacy, member_id=100, guild_id=1, account="1001", tracking=1)
    await add_account(legacy, member_id=200, guild_id=1, account="3003", status="pending", reviewed_by=None)
    if conflict:
        await add_account(legacy, member_id=100, guild_id=2, account="2002", status="pending", reviewed_by=None)
    insert = (
        "INSERT INTO tracked_matches (match_id, guild_id, channel_id, message_id, account_id, status) "
        "VALUES (?, 1, 700, ?, ?, ?)"
    )
    await legacy.execute(insert, ("500", 9001, account, "active"))
    await legacy.execute(insert, ("500", 9002, account, "active"))
    await legacy.execute(insert, ("400", 9003, account, "finished"))
    await legacy.close()
    return path


async def test_report_counts_what_the_migration_will_create(tmp_path: Path) -> None:
    report = build_report(await _legacy_file(tmp_path, conflict=True))

    assert report.table_counts == {
        "guilds": 2, "guild_games": 0, "members": 3, "game_accounts": 3, "game_stats": 0,
        "tracked_matches": 3, "command_usage": 0,
    }
    assert report.players == 2
    assert report.links == 2
    assert report.guild_links == {"active": 1, "pending": 1}
    assert report.match_posts_on == 1
    assert report.live_match_posts == 1
    assert [(d.account.account_identifier, d.kept_account_identifier) for d in report.dropped] == [
        ("2002", "1001")
    ]


async def test_report_does_not_change_the_file(tmp_path: Path) -> None:
    path = await _legacy_file(tmp_path, conflict=False)
    before = Path(path).read_bytes()
    build_report(path)
    assert Path(path).read_bytes() == before


async def test_format_lists_conflicts(tmp_path: Path) -> None:
    text = format_report(build_report(await _legacy_file(tmp_path, conflict=True)))
    assert "  game_accounts: 3" in text
    assert "  server links, active: 1" in text
    assert "Not carried over (1):" in text
    assert "member 100, guild 2, aoe2: account 2002 (pending) loses to account 1001" in text


async def test_format_without_conflicts(tmp_path: Path) -> None:
    text = format_report(build_report(await _legacy_file(tmp_path, conflict=False)))
    assert "Conflicts: none. Every account row is carried over." in text
    assert "Not carried over" not in text


async def test_migrated_database_is_refused(tmp_path: Path) -> None:
    path = str(tmp_path / "new.db")
    db = Database(path)
    await db.connect()
    await db.close()
    with pytest.raises(NotLegacyDatabase, match="already migrated"):
        build_report(path)


def test_database_without_schema_version_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "other.db"
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE something (id INTEGER)")
    conn.commit()
    conn.close()
    with pytest.raises(NotLegacyDatabase, match="schema version 0: expected 3"):
        build_report(str(path))


async def test_main_prints_the_report(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = await _legacy_file(tmp_path, conflict=False)
    assert main([path]) == 0
    assert "After the migration:" in capsys.readouterr().out


def test_main_needs_exactly_one_path(capsys: pytest.CaptureFixture[str]) -> None:
    assert main([]) == 2
    assert "usage:" in capsys.readouterr().err


def test_main_reads_sys_argv(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr("sys.argv", ["legacy_report", "one", "two"])
    assert main() == 2
    assert "usage:" in capsys.readouterr().err


def test_main_reports_a_missing_file(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main([str(tmp_path / "missing.db")]) == 1
    assert "Cannot report on" in capsys.readouterr().err
