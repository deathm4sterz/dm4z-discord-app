from __future__ import annotations

import pytest

from dm4z_bot.core.models import LinkStatus
from dm4z_bot.services.container import Services
from dm4z_bot.services.health import FeedState
from dm4z_bot.ui.live import FEED_DOWN_NOTE, NOTHING_LIVE, show_live
from tests.support.discord_fakes import FakeInteraction, Session, control, labels
from tests.support.fakes import match_raw

GUILD, CHANNEL = 1, 70
DOWN = FEED_DOWN_NOTE.format(game="Age of Empires II")


@pytest.fixture
def member() -> Session:
    return Session(100, channel_id=CHANNEL)


@pytest.fixture
async def playing(services: Services) -> None:
    """Two members of the server, each in a match of their own."""
    await services.guilds.enable_game(GUILD, "aoe2", CHANNEL)
    for user_id, account_id in ((100, "1001"), (200, "2002")):
        player = await services.players.upsert("aoe2", account_id, f"player {account_id}")
        link = await services.links.create_link(user_id, "aoe2", player.id)
        await services.links.request(link.id, GUILD, status=LinkStatus.ACTIVE, match_posts=True)
    await services.tracker.started("aoe2", match_raw("500", ["1001"], ["3003"]))
    await services.tracker.started("aoe2", match_raw("600", ["2002"], ["4004"]))


async def _open(services: Services, session: Session, game: str | None = None) -> FakeInteraction:
    command = session.command()
    await show_live(services, command, game)
    return command


async def test_nothing_in_progress_says_so_privately(services: Services, member: Session) -> None:
    shown = await _open(services, member)

    assert (shown.last.how, shown.last.ephemeral) == ("send", True)
    assert shown.last.content == NOTHING_LIVE
    assert (shown.last.embed, shown.last.view) == (None, None)


async def test_matches_are_shown_one_at_a_time(services: Services, member: Session, playing: None) -> None:
    first = await _open(services, member)

    assert first.last.ephemeral is True
    assert first.last.content == "Match 1 of 2 in progress."
    assert first.last.embed.title == "Match 500 (live)"
    assert first.last.embed.description == "player 1001 <@100>\nplayer 3003"
    assert labels(first.last.view) == ["Previous", "Next", "Refresh", "Watch"]
    assert control(first.last.view, "Previous").disabled is True
    assert control(first.last.view, "Watch").url == "https://aoe2.example/matches/500"

    second = await member.click(first.last.view, "Next")
    assert (second.last.how, second.last.content) == ("edit", "Match 2 of 2 in progress.")
    assert second.last.embed.title == "Match 600 (live)"
    assert control(second.last.view, "Next").disabled is True

    back = await member.click(second.last.view, "Previous")
    assert back.last.embed.title == "Match 500 (live)"


async def test_a_single_match_has_no_paging(services: Services, member: Session, playing: None) -> None:
    await services.tracker.sweep("aoe2")  # nothing ended
    services.registry.require("aoe2").matches.results["600"] = match_raw(
        "600", ["2002"], ["4004"], finished="2026-01-01T12:10:00", winner=1
    )
    await services.tracker.sweep("aoe2")

    shown = await _open(services, member, "aoe2")

    assert shown.last.content == "Match 1 of 1 in progress."
    assert labels(shown.last.view) == ["Refresh", "Watch"]


async def test_refresh_reads_the_list_again(services: Services, member: Session, playing: None) -> None:
    first = await _open(services, member)
    second = await member.click(first.last.view, "Next")

    # The second match ends while the member looks at it.
    services.registry.require("aoe2").matches.results["600"] = match_raw(
        "600", ["2002"], ["4004"], finished="2026-01-01T12:10:00", winner=1
    )
    await services.tracker.sweep("aoe2")
    refreshed = await member.click(second.last.view, "Refresh")

    assert refreshed.last.content == "Match 1 of 1 in progress."
    assert refreshed.last.embed.title == "Match 500 (live)"

    services.registry.require("aoe2").matches.results["500"] = match_raw(
        "500", ["1001"], ["3003"], finished="2026-01-01T12:20:00", winner=2
    )
    await services.tracker.sweep("aoe2")
    empty = await member.click(refreshed.last.view, "Refresh")
    assert (empty.last.content, empty.last.embed, empty.last.view) == (NOTHING_LIVE, None, None)


async def test_the_game_option_narrows_the_list(services: Services, member: Session, playing: None) -> None:
    assert (await _open(services, member, "aoe2")).last.content == "Match 1 of 2 in progress."
    assert (await _open(services, member, "cs2")).last.content == NOTHING_LIVE


async def test_a_disconnected_feed_is_mentioned(services: Services, member: Session, playing: None) -> None:
    services.health.set_feed("aoe2", FeedState.DOWN)

    assert (await _open(services, member)).last.content == f"Match 1 of 2 in progress.\n{DOWN}"
    assert (await _open(services, Session(100, guild_id=2))).last.content == f"{NOTHING_LIVE}\n{DOWN}"
    assert (await _open(services, member, "cs2")).last.content == NOTHING_LIVE  # another game's feed is not its concern

    services.health.set_feed("aoe2", FeedState.UP)
    assert (await _open(services, member)).last.content == "Match 1 of 2 in progress."
