"""Rules that decide who may do what, kept free of Discord and database code."""
from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, datetime, timedelta

from dm4z_bot.core.models import LinkStatus, MatchFilter, MatchPostMode

SNAPSHOT_MAX_AGE = timedelta(minutes=30)  # older stored profiles are fetched again
NEW_ACCOUNT_AGE = timedelta(days=30)  # younger Discord accounts get a warning on request cards
REMINDER_AGE = timedelta(hours=24)  # pending requests older than this are worth a reminder
REMINDER_GAP = timedelta(hours=20)  # a request is not mentioned again sooner, so a daily job never skips a day
RETENTION = timedelta(days=180)  # audit and usage rows older than this are pruned
UNRESOLVED_AFTER = timedelta(hours=6)  # a match with no result by then is closed as "result unavailable"
FEED_ALERT_AFTER = timedelta(minutes=5)  # a match feed down for this long is worth telling moderators

_DISCORD_EPOCH_MS = 1_420_070_400_000


def can_review(
    *, manage_roles: bool, manage_guild: bool, role_ids: Iterable[int], approver_role_id: int | None
) -> bool:
    """Whether a member may approve or deny link requests."""
    if manage_roles or manage_guild:
        return True
    return approver_role_id is not None and approver_role_id in set(role_ids)


def initial_link_status(*, approval_required: bool, contested: bool) -> LinkStatus:
    """A new link is active at once only when the server skips approval and nobody else claims the account."""
    if approval_required or contested:
        return LinkStatus.PENDING
    return LinkStatus.ACTIVE


def match_posts_offered(*, game_has_matches: bool, mode: MatchPostMode) -> bool:
    """Whether a member gets a match-post switch for this game in this server."""
    return game_has_matches and mode is not MatchPostMode.OFF


def match_posts_default(mode: MatchPostMode) -> bool:
    return mode is MatchPostMode.MEMBER_ON


def match_wanted(match_filter: MatchFilter, *, ranked: bool, members: int) -> bool:
    """Whether a server wants a match posted, given how many of its members are in it."""
    if members < 1:
        return False
    if match_filter is MatchFilter.RANKED:
        return ranked
    if match_filter is MatchFilter.SHARED:
        return members >= 2
    return True


def is_fresh(fetched_at: datetime, now: datetime, max_age: timedelta = SNAPSHOT_MAX_AGE) -> bool:
    return now - fetched_at < max_age


def account_created_at(user_id: int) -> datetime:
    """When a Discord account was created, read from its ID."""
    return datetime.fromtimestamp(((user_id >> 22) + _DISCORD_EPOCH_MS) / 1000, tz=UTC)


def is_new_account(user_id: int, now: datetime) -> bool:
    return now - account_created_at(user_id) < NEW_ACCOUNT_AGE
