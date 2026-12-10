from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime

import pytest

from dm4z_bot.core.models import Guild, GuildGame, GuildLink, Link, LinkStatus, MatchFilter, MatchPostMode, Player
from dm4z_bot.games.base import ModeRating, ProfileSnapshot
from dm4z_bot.services.health import FeedState, FeedStatus
from dm4z_bot.services.linking import AccountRow
from dm4z_bot.services.messenger import DecisionNotice, RequestCard
from dm4z_bot.services.settings import GameRow, GameStatus, Overview, Problem, Status
from dm4z_bot.ui import cards
from tests.support.fakes import FakeGame

NOW = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
STAMP = int(NOW.timestamp())
USER = 175928847299117063  # Discord's documented example ID, created 2016-04-30
CREATED = 1462015105

CARD = RequestCard(
    guild_link_id=1,
    guild_id=1,
    user_id=USER,
    game="aoe2",
    game_name="Age of Empires II",
    player_name="rook_fall",
    account_id="1001",
    profile_url="https://aoe2.example/players/1001",
    summary=("**Solo:** 1432",),
    wants_match_posts=True,
    warnings=(),
    status=LinkStatus.PENDING,
    requested_at=NOW,
    reviewed_by=None,
    reviewed_at=None,
    deny_reason=None,
    withdrawn=None,
)


def _fields(embed: object) -> dict[str, str]:
    return {item.name: item.value for item in embed.fields}


# -- request cards -------------------------------------------------------------------


def test_request_card_while_pending() -> None:
    card = replace(CARD, warnings=("Also claimed by <@200>.", "This Discord account is less than 30 days old."))
    embed = cards.request_card(card, joined_at=NOW)

    assert (embed.title, embed.color.value) == ("Link request: Age of Empires II", cards.COLOR_PENDING)
    assert _fields(embed) == {
        "Member": f"<@{USER}>\nDiscord account created <t:{CREATED}:R>\nJoined this server <t:{STAMP}:R>",
        "Game account": "**[rook\\_fall](https://aoe2.example/players/1001)**\nID `1001`",
        "Profile": "**Solo:** 1432",
        "Match posts": "Wanted",
        "Requested": f"<t:{STAMP}:R>",
        "Check before approving": "⚠️ Also claimed by <@200>.\n⚠️ This Discord account is less than 30 days old.",
    }


def test_request_card_without_optional_parts() -> None:
    embed = cards.request_card(replace(CARD, summary=(), wants_match_posts=False, profile_url=""))

    assert _fields(embed) == {
        "Member": f"<@{USER}>\nDiscord account created <t:{CREATED}:R>",
        "Game account": "**rook\\_fall**\nID `1001`",
        "Match posts": "Not wanted",
        "Requested": f"<t:{STAMP}:R>",
    }


def test_request_card_after_a_decision() -> None:
    approved = cards.request_card(replace(CARD, status=LinkStatus.ACTIVE, reviewed_by=7, reviewed_at=NOW))
    assert (approved.title, approved.color.value) == ("Link request approved: Age of Empires II", cards.COLOR_APPROVED)
    assert _fields(approved)["Outcome"] == f"Approved by <@7> <t:{STAMP}:R>"

    denied = cards.request_card(
        replace(CARD, status=LinkStatus.DENIED, reviewed_by=7, reviewed_at=NOW, deny_reason="not *your* account")
    )
    assert (denied.title, denied.color.value) == ("Link request denied: Age of Empires II", cards.COLOR_DENIED)
    assert _fields(denied)["Outcome"] == f"Denied by <@7> <t:{STAMP}:R>\nReason: not \\*your\\* account"

    imported = cards.request_card(replace(CARD, status=LinkStatus.DENIED))  # decided before the rewrite
    assert _fields(imported)["Outcome"] == "Denied"


def test_request_card_once_withdrawn() -> None:
    embed = cards.request_card(replace(CARD, withdrawn="The member withdrew this request."))

    assert (embed.title, embed.color.value) == ("Link request withdrawn: Age of Empires II", cards.COLOR_INACTIVE)
    assert _fields(embed)["Outcome"] == "The member withdrew this request."


def test_decision_message() -> None:
    notice = DecisionNotice(
        guild_id=1, user_id=USER, game_name="Age of Empires II", player_name="rook_fall", approved=True, reason=None
    )
    assert cards.decision_message(notice, "Rook & Co") == (
        "✅ Your link to **rook\\_fall** (Age of Empires II) was approved in **Rook & Co**."
    )
    assert cards.decision_message(replace(notice, approved=False), "Rook & Co") == (
        "❌ Your request to link **rook\\_fall** (Age of Empires II) was denied in **Rook & Co**.\n"
        "You can ask again with `/link` in that server."
    )
    with_reason = cards.decision_message(replace(notice, approved=False, reason="see @everyone"), "Rook & Co")
    assert "\nReason: see @​everyone\n" in with_reason


# -- member screens ------------------------------------------------------------------


def test_confirm_card() -> None:
    game = FakeGame()
    snapshot = ProfileSnapshot("aoe2", "1001", "rook_fall", (ModeRating("solo", rating=1432, games=600),), NOW, None)

    embed = cards.confirm_card(game, snapshot)

    assert embed.title == "Is this you? (Age of Empires II)"
    assert embed.description == (
        "**[rook\\_fall](https://aoe2.example/players/1001)**\n"
        "profile ID `1001`\n\n"
        f"**Solo:** 1432 · 600 games\nLast match <t:{STAMP}:R>"
    )
    assert "Only link an account that is yours" in embed.footer.text


def _row(game: FakeGame, here: GuildLink | None, *, offered: bool = True) -> AccountRow:
    player = Player(1, game.key, "1001", "rook_fall", NOW, NOW, 0)
    return AccountRow(game, Link(1, USER, game.key, 1, NOW), player, here, offered)


def _here(status: LinkStatus, **changes: object) -> GuildLink:
    base = GuildLink(
        id=1, link_id=1, guild_id=1, status=status, match_posts=False, match_posts_locked_by=None,
        requested_at=NOW, reviewed_by=None, reviewed_at=None, deny_reason=None, mod_channel_id=None,
        mod_message_id=None, reminded_at=None,
    )
    return replace(base, **changes)


def test_accounts_card() -> None:
    aoe2, cs2 = FakeGame(), FakeGame("cs2", "Counter-Strike 2", has_matches=False)
    name = "**[rook\\_fall](https://{}.example/players/1001)**"

    assert cards.accounts_card([]).description == "You have not linked a game account yet."

    embed = cards.accounts_card(
        [_row(aoe2, _here(LinkStatus.ACTIVE, match_posts=True)), _row(cs2, None, offered=False)]
    )
    assert _fields(embed) == {
        "Age of Empires II": f"{name.format('aoe2')}\nActive\nMatch posts: on",
        "Counter-Strike 2": f"{name.format('cs2')}\nNot used in this server",
    }

    def line(here: GuildLink, offered: bool = True) -> str:
        return _fields(cards.accounts_card([_row(aoe2, here, offered=offered)]))["Age of Empires II"]

    assert line(_here(LinkStatus.PENDING)).endswith(f"Waiting for a moderator since <t:{STAMP}:R>\nMatch posts: off")
    assert line(_here(LinkStatus.DENIED), offered=False).endswith("\nDenied")
    assert line(_here(LinkStatus.DENIED, deny_reason="wrong account"), offered=False).endswith("Denied: wrong account")
    assert line(_here(LinkStatus.ACTIVE, match_posts_locked_by=7)).endswith(
        "Active\nMatch posts: off (switched off by a moderator)"
    )


def test_panel_card() -> None:
    embed = cards.panel_card("Age of Empires II")
    assert embed.title == "Age of Empires II"
    assert "**Link account**" in embed.description and "**My accounts**" in embed.description


# -- setup screens -------------------------------------------------------------------


def _settings(game: str, *, enabled: bool = True, panel: int | None = 9001) -> GuildGame:
    return GuildGame(
        guild_id=1, game=game, enabled=enabled, channel_id=70, panel_message_id=panel,
        match_posts=MatchPostMode.OFF, match_filter=MatchFilter.ALL, leaderboard_mode=None,
        weekly_post_dow=None, weekly_post_hour_utc=None, milestones=False,
    )


def _overview(*problems: Problem, guild: Guild | None = None) -> Overview:
    aoe2, cs2, dota = FakeGame(), FakeGame("cs2", "Counter-Strike 2"), FakeGame("dota2", "Dota 2")
    rows = (
        GameRow(aoe2, _settings("aoe2")),
        GameRow(cs2, _settings("cs2", enabled=False)),
        GameRow(dota, None),
    )
    return Overview(guild or Guild(1, 50, 800, True, True), rows, problems)


def test_setup_home() -> None:
    done = cards.setup_home(_overview())
    assert done.color.value == cards.COLOR_NEUTRAL
    assert _fields(done) == {
        "Games": "🟢 **Age of Empires II** in <#70>\n⚪ **Counter-Strike 2**\n⚪ **Dota 2**",
        "Moderation": "Mod channel: <#50>\nApprover role: <@&800>\nLink approval: required",
        "Needs attention": "✅ Nothing. Setup is complete.",
    }

    open_points = cards.setup_home(
        _overview(Problem("No panel.", "Press Post panel."), guild=Guild(1, None, None, False, True))
    )
    assert open_points.color.value == cards.COLOR_PENDING
    assert _fields(open_points)["Moderation"] == "Mod channel: not set\nApprover role: not set\nLink approval: off"
    assert _fields(open_points)["Needs attention"] == "⚠️ No panel.\n-# Press Post panel."


def test_setup_home_without_games() -> None:
    embed = cards.setup_home(Overview(Guild(1, None, None, True, True), (), ()))
    assert _fields(embed)["Games"] == "This bot has no games configured."


def test_setup_games() -> None:
    overview = _overview()
    embed = cards.setup_games(overview, "cs2")
    assert _fields(embed) == {
        "Age of Empires II": "On in <#70> · panel posted",
        "▶ Counter-Strike 2": "Off",
        "Dota 2": "Off",
    }

    no_panel = Overview(overview.guild, (GameRow(FakeGame(), _settings("aoe2", panel=None)),), ())
    assert _fields(cards.setup_games(no_panel, None)) == {"Age of Empires II": "On in <#70> · panel not posted"}


def test_setup_moderation_and_status() -> None:
    moderation = cards.setup_moderation(_overview())
    assert moderation.description == "Mod channel: <#50>\nApprover role: <@&800>\nLink approval: required"
    assert "Server Settings → Integrations" in _fields(moderation)["Who can approve"]

    status = cards.setup_status(
        Status(
            (
                GameStatus(FakeGame(), NOW, 0, has_feed=True, feed=FeedStatus(FeedState.UP, NOW)),
                GameStatus(FakeGame("cs2", "Counter-Strike 2"), None, 3, has_feed=False, feed=None),
            ),
            active_links=12,
            pending_requests=2,
            live_matches=4,
        )
    )
    assert _fields(status) == {
        "Links": "12 active\n2 waiting",
        "Matches in progress": "4",
        "Age of Empires II": (
            f"Last stats refresh: <t:{STAMP}:R>\nData source failures in the last hour: 0\n"
            f"Match feed: connected since <t:{STAMP}:R>"
        ),
        "Counter-Strike 2": (
            "Last stats refresh: not since the bot started\nData source failures in the last hour: 3"
        ),
    }


@pytest.mark.parametrize(
    ("feed", "line"),
    [
        (None, "starting"),
        (FeedStatus(FeedState.CONNECTING, NOW), "connecting"),
        (FeedStatus(FeedState.IDLE, NOW), "idle, nobody has match posts on"),
        (FeedStatus(FeedState.DOWN, NOW), f"⚠️ down since <t:{STAMP}:R>"),
    ],
)
def test_setup_status_says_how_the_match_feed_is_doing(feed: FeedStatus | None, line: str) -> None:
    status = cards.setup_status(Status((GameStatus(FakeGame(), NOW, 0, has_feed=True, feed=feed),), 0, 0, 0))
    assert _fields(status)["Age of Empires II"].endswith(f"\nMatch feed: {line}")


def test_setup_matches() -> None:
    aoe2, cs2, dota = FakeGame(), FakeGame("cs2", "Counter-Strike 2", has_matches=False), FakeGame("dota2", "Dota 2")
    rows = (GameRow(aoe2, _settings("aoe2")), GameRow(cs2, _settings("cs2")), GameRow(dota, None))
    embed = cards.setup_matches(Overview(Guild(1, 50, 800, True, True), rows, ()), "aoe2")

    assert embed.title == "Setup: Match posts"
    assert "`/accounts`" in embed.description
    assert _fields(embed) == {
        "▶ Age of Empires II": "Match posts: Off\nWhich matches: All matches",
        "Dota 2": "The game is off here. Switch it on under Games first.",
    }

    none = cards.setup_matches(Overview(Guild(1, 50, 800, True, True), (GameRow(cs2, None),), ()), None)
    assert _fields(none) == {"No game to set up": "None of this bot's games report matches."}
