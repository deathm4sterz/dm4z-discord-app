from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from dm4z_bot.core.models import LinkStatus, MatchFilter, MatchPostMode
from dm4z_bot.core.policy import (
    account_created_at,
    can_review,
    initial_link_status,
    is_fresh,
    is_new_account,
    match_posts_default,
    match_posts_offered,
    match_wanted,
)
from dm4z_bot.games.base import Mode, ModeRating, ProfileSnapshot
from dm4z_bot.games.summary import profile_summary

NOW = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)


@pytest.mark.parametrize(
    ("manage_roles", "manage_guild", "roles", "approver", "allowed"),
    [
        (True, False, [], None, True),
        (False, True, [], None, True),
        (False, False, [5, 6], 6, True),
        (False, False, [5, 6], 7, False),
        (False, False, [5, 6], None, False),
        (False, False, [], None, False),
    ],
)
def test_can_review(
    manage_roles: bool, manage_guild: bool, roles: list[int], approver: int | None, allowed: bool
) -> None:
    assert can_review(
        manage_roles=manage_roles, manage_guild=manage_guild, role_ids=roles, approver_role_id=approver
    ) is allowed


def test_initial_link_status() -> None:
    assert initial_link_status(approval_required=False, contested=False) is LinkStatus.ACTIVE
    assert initial_link_status(approval_required=True, contested=False) is LinkStatus.PENDING
    assert initial_link_status(approval_required=False, contested=True) is LinkStatus.PENDING


def test_match_post_rules() -> None:
    assert match_posts_offered(game_has_matches=True, mode=MatchPostMode.MEMBER_OFF) is True
    assert match_posts_offered(game_has_matches=True, mode=MatchPostMode.OFF) is False
    assert match_posts_offered(game_has_matches=False, mode=MatchPostMode.MEMBER_ON) is False
    assert match_posts_default(MatchPostMode.MEMBER_ON) is True
    assert match_posts_default(MatchPostMode.MEMBER_OFF) is False


def test_is_fresh() -> None:
    assert is_fresh(NOW - timedelta(minutes=29), NOW) is True
    assert is_fresh(NOW - timedelta(minutes=30), NOW) is False
    assert is_fresh(NOW - timedelta(hours=2), NOW, max_age=timedelta(hours=3)) is True


def test_account_age_is_read_from_the_id() -> None:
    # Discord's documented example ID.
    assert account_created_at(175928847299117063) == datetime(2016, 4, 30, 11, 18, 25, 796000, tzinfo=UTC)
    assert is_new_account(175928847299117063, NOW) is False
    assert is_new_account(1_455_000_000_000_000_000, NOW) is True


# -- the short description of a player ----------------------------------------------

MODES = (Mode("solo", "Solo"), Mode("team", "Team", team=True), Mode("blitz", "Blitz"))


def _snapshot(*ratings: ModeRating, last_played: datetime | None = None) -> ProfileSnapshot:
    return ProfileSnapshot("aoe2", "1001", "rookfall", ratings, last_played, detail=None)


def test_profile_summary_lists_ladders_in_the_games_order() -> None:
    snapshot = _snapshot(
        ModeRating("team", rating=1380, peak=1401, games=220),
        ModeRating("solo", rating=1432, peak=1490, wins=310, losses=290),
        ModeRating("unranked", rating=1700, games=4000),  # not one of the game's ladders
        ModeRating("blitz", games=0),  # never played
        last_played=NOW,
    )
    assert profile_summary(snapshot, MODES) == (
        "**Solo:** 1432 · peak 1490 · 310 W / 290 L",
        "**Team:** 1380 · peak 1401 · 220 games",
        f"Last match <t:{int(NOW.timestamp())}:R>",
    )


def test_profile_summary_of_a_player_without_ranked_games() -> None:
    assert profile_summary(_snapshot(), MODES) == ("No ranked games on record.",)
    placement = _snapshot(ModeRating("solo", games=3))
    assert profile_summary(placement, MODES) == ("**Solo:** unrated · 3 games",)
    bare = _snapshot(ModeRating("solo", rating=15250))
    assert profile_summary(bare, MODES) == ("**Solo:** 15250",)


def test_match_wanted_follows_the_server_filter() -> None:
    assert match_wanted(MatchFilter.ALL, ranked=False, members=1) is True
    assert match_wanted(MatchFilter.ALL, ranked=True, members=0) is False
    assert match_wanted(MatchFilter.RANKED, ranked=True, members=1) is True
    assert match_wanted(MatchFilter.RANKED, ranked=False, members=3) is False
    assert match_wanted(MatchFilter.SHARED, ranked=False, members=2) is True
    assert match_wanted(MatchFilter.SHARED, ranked=True, members=1) is False
