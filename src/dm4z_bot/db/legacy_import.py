"""Decide which pre-rewrite account rows become links.

Before the rewrite an account was linked per server, so one person could hold
different accounts for the same game in two servers. The new model allows one
account per person and game. This module picks the row that wins and lists the
rows that are not carried over. The migration and the dry-run report share it.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from dm4z_bot.core.models import LinkStatus

LEGACY_GAME_FOR_MATCHES = "aoe2"  # the old tracker only ever recorded this game

_STATUS_RANK = {"approved": 2, "pending": 1}
_STATUS_MAP = {"approved": LinkStatus.ACTIVE, "rejected": LinkStatus.DENIED}


@dataclass(frozen=True)
class LegacyAccount:
    id: int
    member_id: int
    guild_id: int
    game: str
    account_identifier: str
    display_name: str | None
    status: str
    reviewed_by: int | None
    tracking: bool
    created_at: str | None
    updated_at: str | None

    @classmethod
    def from_row(cls, row: Mapping[str, Any]) -> LegacyAccount:
        return cls(
            id=row["id"],
            member_id=row["member_id"],
            guild_id=row["guild_id"],
            game=row["game"],
            account_identifier=str(row["account_identifier"]),
            display_name=row["display_name"],
            status=row["status"],
            reviewed_by=row["reviewed_by"],
            tracking=bool(row["tracking"]),
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    @property
    def new_status(self) -> LinkStatus:
        return _STATUS_MAP.get(self.status, LinkStatus.PENDING)


@dataclass(frozen=True)
class DroppedAccount:
    """A row that loses to another account of the same person and game."""

    account: LegacyAccount
    kept_account_identifier: str


@dataclass(frozen=True)
class ImportPlan:
    kept: tuple[LegacyAccount, ...]
    dropped: tuple[DroppedAccount, ...]


def _precedence(account: LegacyAccount) -> tuple[int, str, int]:
    return (_STATUS_RANK.get(account.status, 0), account.updated_at or "", account.id)


def plan_account_import(accounts: Iterable[LegacyAccount]) -> ImportPlan:
    """Keep one account per person and game: approved first, then the newest."""
    groups: dict[tuple[int, str], list[LegacyAccount]] = {}
    for account in accounts:
        groups.setdefault((account.member_id, account.game), []).append(account)

    kept: list[LegacyAccount] = []
    dropped: list[DroppedAccount] = []
    for group in groups.values():
        winner = max(group, key=_precedence)
        for account in group:
            if account.account_identifier == winner.account_identifier:
                kept.append(account)
            else:
                dropped.append(DroppedAccount(account, winner.account_identifier))
    return ImportPlan(kept=tuple(kept), dropped=tuple(dropped))
