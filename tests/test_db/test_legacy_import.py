from __future__ import annotations

from dm4z_bot.core.models import LinkStatus
from dm4z_bot.db.legacy_import import LegacyAccount, plan_account_import


def _account(
    id: int,
    *,
    member_id: int = 100,
    guild_id: int = 1,
    game: str = "aoe2",
    account: str = "1001",
    status: str = "approved",
    updated_at: str | None = "2026-03-01 10:00:00",
) -> LegacyAccount:
    return LegacyAccount(
        id=id,
        member_id=member_id,
        guild_id=guild_id,
        game=game,
        account_identifier=account,
        display_name=None,
        status=status,
        reviewed_by=None,
        tracking=False,
        created_at=None,
        updated_at=updated_at,
    )


def test_from_row_normalises_types() -> None:
    account = LegacyAccount.from_row(
        {
            "id": 7, "member_id": 100, "guild_id": 1, "game": "aoe2", "account_identifier": 1001,
            "display_name": "rookfall", "status": "approved", "reviewed_by": 9, "tracking": 1,
            "created_at": "2026-02-01 08:00:00", "updated_at": "2026-03-01 10:00:00",
        }
    )
    assert account.account_identifier == "1001"
    assert account.tracking is True


def test_status_mapping() -> None:
    assert _account(1, status="approved").new_status is LinkStatus.ACTIVE
    assert _account(1, status="rejected").new_status is LinkStatus.DENIED
    assert _account(1, status="pending").new_status is LinkStatus.PENDING
    assert _account(1, status="something else").new_status is LinkStatus.PENDING


def test_same_account_in_two_servers_is_kept_twice() -> None:
    plan = plan_account_import([_account(1, guild_id=1), _account(2, guild_id=2)])
    assert [account.id for account in plan.kept] == [1, 2]
    assert plan.dropped == ()


def test_approved_account_beats_a_newer_pending_one() -> None:
    approved = _account(1, guild_id=1, account="1001", status="approved", updated_at="2026-01-01 00:00:00")
    pending = _account(2, guild_id=2, account="2002", status="pending", updated_at="2026-06-01 00:00:00")
    plan = plan_account_import([pending, approved])
    assert plan.kept == (approved,)
    assert [(d.account.id, d.kept_account_identifier) for d in plan.dropped] == [(2, "1001")]


def test_newest_wins_between_equal_statuses() -> None:
    older = _account(1, guild_id=1, account="1001", updated_at="2026-01-01 00:00:00")
    newer = _account(2, guild_id=2, account="2002", updated_at="2026-06-01 00:00:00")
    plan = plan_account_import([older, newer])
    assert plan.kept == (newer,)
    assert plan.dropped[0].account == older


def test_highest_id_breaks_a_full_tie_and_missing_dates_sort_first() -> None:
    first = _account(1, guild_id=1, account="1001", updated_at=None)
    second = _account(2, guild_id=2, account="2002", updated_at=None)
    assert plan_account_import([first, second]).kept == (second,)


def test_people_and_games_are_independent() -> None:
    accounts = [
        _account(1, member_id=100, game="aoe2", account="1001"),
        _account(2, member_id=100, game="cs2", account="7656"),
        _account(3, member_id=200, game="aoe2", account="3003"),
    ]
    plan = plan_account_import(accounts)
    assert len(plan.kept) == 3
    assert plan.dropped == ()
