from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone

import pytest

from dm4z_bot.games.base import (
    Match,
    MatchPlayer,
    MatchRenderContext,
    ModeRating,
    ProfileSnapshot,
    SchemaError,
)
from dm4z_bot.games.http import UpstreamError
from dm4z_bot.games.parsing import (
    opt_float,
    opt_int,
    opt_str,
    opt_time,
    require_id,
    require_list,
    require_mapping,
)
from dm4z_bot.games.text import fit_lines, flag_emoji, safe_text

# -- shared models ------------------------------------------------------------------


def test_snapshot_finds_a_rating_by_mode() -> None:
    solo = ModeRating(mode="rm_1v1", rating=1400)
    snapshot = ProfileSnapshot("aoe2", "1001", "rookfall", (solo,), None, detail=None)
    assert snapshot.rating_for("rm_1v1") is solo
    assert snapshot.rating_for("rm_team") is None


def test_match_account_ids_skip_computer_players() -> None:
    players = (
        MatchPlayer("1001", "rookfall", 1, None, 1400, None),
        MatchPlayer(None, "AI (Hard)", 2, None, None, None),
    )
    match = Match("aoe2", "9", None, None, False, None, players, detail=None)
    assert match.account_ids == frozenset({"1001"})


def test_render_context_highlights_members_and_followed_players() -> None:
    assert MatchRenderContext().highlighted == frozenset()
    context = MatchRenderContext(members={"1001": 500}, followed=frozenset({"2002"}))
    assert context.highlighted == frozenset({"1001", "2002"})


def test_schema_error_is_an_upstream_error() -> None:
    assert issubclass(SchemaError, UpstreamError)


# -- reading loose values -----------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (5, 5), (0, 0), (-3, -3), (7.0, 7), ("11307", 11307), ("-2", -2),
        (7.5, None), (True, None), ("7.5", None), ("", None), ("many", None), ("٣", None), (None, None),
    ],
)
def test_opt_int(value: object, expected: int | None) -> None:
    assert opt_int(value) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [(5, 5.0), (0.25, 0.25), (False, None), ("0.25", None), (None, None)],
)
def test_opt_float(value: object, expected: float | None) -> None:
    assert opt_float(value) == expected


@pytest.mark.parametrize(("value", "expected"), [("x", "x"), ("", None), (5, None), (None, None)])
def test_opt_str(value: object, expected: str | None) -> None:
    assert opt_str(value) == expected


def test_opt_time() -> None:
    assert opt_time("2026-12-09T19:46:03.000Z") == datetime(2026, 12, 9, 19, 46, 3, tzinfo=UTC)
    assert opt_time("2026-12-09T19:46:03") == datetime(2026, 12, 9, 19, 46, 3, tzinfo=UTC)
    plus_two = opt_time("2026-12-09T21:46:03+02:00")
    assert plus_two == datetime(2026, 12, 9, 21, 46, 3, tzinfo=timezone(timedelta(hours=2)))
    for unusable in ("yesterday", "", None, 1765309563):
        assert opt_time(unusable) is None


def test_require_helpers_accept_the_right_shapes() -> None:
    assert require_mapping({"a": 1}, "thing") == {"a": 1}
    assert require_list([1], "things") == [1]
    assert require_id(42, "id") == "42"
    assert require_id("abc", "id") == "abc"


@pytest.mark.parametrize(
    ("check", "value", "message"),
    [
        (require_mapping, [], "thing is not an object"),
        (require_list, {}, "thing is not a list"),
        (require_id, None, "thing is missing"),
        (require_id, "", "thing is missing"),
        (require_id, True, "thing is missing"),
        (require_id, 4.5, "thing is missing"),
    ],
)
def test_require_helpers_reject_everything_else(check: object, value: object, message: str) -> None:
    with pytest.raises(SchemaError, match=message):
        check(value, "thing")  # type: ignore[operator]


# -- text ---------------------------------------------------------------------------


def test_safe_text_leaves_ordinary_names_alone() -> None:
    assert safe_text("rookfall") == "rookfall"
    assert safe_text(1001) == "1001"


def test_safe_text_escapes_markdown_and_links() -> None:
    assert safe_text("**bold** _name_ `code` ~~gone~~ ||spoiler||") == (
        "\\*\\*bold\\*\\* \\_name\\_ \\`code\\` \\~\\~gone\\~\\~ \\|\\|spoiler\\|\\|"
    )
    assert safe_text("# big > quote \\ slash") == "\\# big \\> quote \\\\ slash"
    # Every bracket is escaped exactly once, so the text cannot form a link of its own.
    assert safe_text("[free skins](https://bad.example)") == "\\[free skins\\]\\(https:/\u200b/bad.example\\)"
    assert safe_text("x](https://bad.example) [y") == "x\\]\\(https:/\u200b/bad.example\\) \\[y"


def test_safe_text_cannot_ping_or_break_lines() -> None:
    assert safe_text("@everyone and @here") == "@\u200beveryone and @\u200bhere"
    assert safe_text("<@123456789012345678>") == "\\<@\u200b123456789012345678\\>"
    assert safe_text("<#123456789012345678>") == "\\<\\#123456789012345678\\>"
    assert safe_text("two\nlines\tand   gaps") == "two lines and gaps"
    assert safe_text("abc\u202edef\u2066") == "abcdef"


def test_safe_text_limits_length_before_escaping() -> None:
    assert safe_text("a" * 100) == "a" * 64
    assert safe_text("abcdef", limit=3) == "abc"


def test_fit_lines_keeps_everything_that_fits() -> None:
    assert fit_lines(["one", "two"]) == "one\ntwo"
    assert fit_lines([]) == ""


def test_fit_lines_cuts_a_long_list_short() -> None:
    lines = [f"player {index:02d}" for index in range(200)]
    fitted = fit_lines(lines)
    assert len(fitted) <= 1024
    assert fitted.endswith("\n…")
    assert fitted.startswith("player 00\nplayer 01")

    assert fit_lines(["x" * 30, "y" * 30], limit=40) == "x" * 30 + "\n…"
    assert fit_lines(["x" * 2000]) == "…"


@pytest.mark.parametrize(
    ("code", "flag"),
    [("nz", "🇳🇿"), ("DE", "🇩🇪"), ("", ""), (None, ""), ("nzl", ""), ("n1", ""), ("ñz", "")],
)
def test_flag_emoji(code: str | None, flag: str) -> None:
    assert flag_emoji(code) == flag
