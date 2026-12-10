from __future__ import annotations

from datetime import timedelta

from dm4z_bot.core.models import RatingPoint
from dm4z_bot.db.database import Database
from dm4z_bot.db.repos.audit import AuditRepo
from dm4z_bot.db.repos.history import RatingHistoryRepo
from dm4z_bot.db.repos.players import PlayerRepo
from dm4z_bot.db.repos.usage import UsageRepo
from tests.support.clock import FakeClock


async def test_rating_history_latest_and_lookback(
    history: RatingHistoryRepo, players: PlayerRepo, clock: FakeClock
) -> None:
    player = await players.upsert("aoe2", "1001", "rookfall")
    assert await history.latest(player.id) == {}
    assert await history.at_or_before(player.id, "rm_1v1", clock.now()) is None

    start = clock.now()
    await history.record(player.id, "rm_1v1", rating=1200, wins=10, losses=8)
    await history.record(player.id, "rm_team", rating=1100, wins=4, losses=4)
    clock.advance(days=3)
    await history.record(player.id, "rm_1v1", rating=1232, wins=12, losses=8)

    latest = await history.latest(player.id)
    assert latest == {
        "rm_1v1": RatingPoint("rm_1v1", clock.now(), 1232, 12, 8),
        "rm_team": RatingPoint("rm_team", start, 1100, 4, 4),
    }

    assert await history.at_or_before(player.id, "rm_1v1", start + timedelta(days=1)) == RatingPoint(
        "rm_1v1", start, 1200, 10, 8
    )
    assert await history.at_or_before(player.id, "rm_1v1", start - timedelta(days=1)) is None
    assert await history.at_or_before(player.id, "ew_1v1", clock.now()) is None


async def test_rating_history_same_second_overwrites(
    history: RatingHistoryRepo, players: PlayerRepo, db: Database
) -> None:
    player = await players.upsert("aoe2", "1001", "rookfall")
    await history.record(player.id, "rm_1v1", rating=1200, wins=10, losses=8)
    await history.record(player.id, "rm_1v1", rating=None, wins=None, losses=None)
    rows = await db.fetch_all("SELECT rating FROM rating_history")
    assert rows == [{"rating": None}]


async def test_audit_record_and_read(audit: AuditRepo, clock: FakeClock) -> None:
    await audit.record(1, "link.requested", actor_id=100, target_user_id=100, game="aoe2")
    clock.advance(minutes=5)
    await audit.record(
        1, "link.denied", actor_id=9, target_user_id=100, game="aoe2", detail={"reason": "not yours"}
    )
    await audit.record(1, "settings.mod_channel", actor_id=9, detail={"channel_id": 55})
    await audit.record(2, "link.denied", actor_id=9, target_user_id=100, game="aoe2")

    recent = await audit.recent(1)
    assert [entry.action for entry in recent] == ["settings.mod_channel", "link.denied", "link.requested"]
    assert recent[0].detail == {"channel_id": 55}
    assert recent[2].detail == {}
    assert (recent[0].target_user_id, recent[0].game) == (None, None)
    assert [entry.action for entry in await audit.recent(1, limit=1)] == ["settings.mod_channel"]

    denial = await audit.latest(1, "link.denied", target_user_id=100, game="aoe2")
    assert denial is not None
    assert (denial.actor_id, denial.detail, denial.created_at) == (9, {"reason": "not yours"}, clock.now())
    assert await audit.latest(1, "link.denied", target_user_id=100, game="cs2") is None


async def test_audit_prune(audit: AuditRepo, clock: FakeClock) -> None:
    await audit.record(1, "old")
    clock.advance(days=200)
    await audit.record(1, "new")

    assert await audit.prune(clock.now() - timedelta(days=180)) == 1
    assert [entry.action for entry in await audit.recent(1)] == ["new"]


async def test_usage_record_and_prune(usage: UsageRepo, db: Database, clock: FakeClock) -> None:
    await usage.record(1, 100, "profile")
    clock.advance(days=200)
    await usage.record(1, 100, "link")

    assert await usage.prune(clock.now() - timedelta(days=180)) == 1
    rows = await db.fetch_all("SELECT guild_id, user_id, command, created_at FROM command_usage")
    assert rows == [{"guild_id": 1, "user_id": 100, "command": "link", "created_at": "2026-07-20 12:00:00"}]
