from __future__ import annotations

import pytest

from dm4z_bot.core.models import LinkStatus
from dm4z_bot.services.container import Services
from dm4z_bot.services.leaderboard import Leaderboard, Standing
from dm4z_bot.services.resolve import NO_GAMES
from dm4z_bot.ui.leaderboard import leaderboard_card, show_leaderboard
from tests.support.discord_fakes import FakeInteraction, Session, control, labels
from tests.support.fakes import FakeGame

GUILD, AOE2_CHANNEL, CS2_CHANNEL, ELSEWHERE = 1, 70, 71, 99


@pytest.fixture
def member() -> Session:
    return Session(100, channel_id=AOE2_CHANNEL)


async def _link(services: Services, user_id: int, rating: int, game: str = "aoe2") -> None:
    player = await services.players.upsert(game, str(user_id), f"player {user_id}")
    raw = {"id": str(user_id), "name": f"player {user_id}", "rating": rating, "wins": 20, "losses": 10}
    await services.players.save_profile(player.id, raw, f"player {user_id}")
    link = await services.links.create_link(user_id, game, player.id)
    await services.links.request(link.id, GUILD, status=LinkStatus.ACTIVE, match_posts=False)


@pytest.fixture
async def server(services: Services) -> None:
    """A server with both games set up and 23 ranked AoE2 members."""
    await services.guilds.enable_game(GUILD, "aoe2", AOE2_CHANNEL)
    await services.guilds.enable_game(GUILD, "cs2", CS2_CHANNEL)
    for number in range(23):
        await _link(services, 100 + number, 2000 - number * 10)


async def _open(
    services: Services, session: Session, game: str | None = None, mode: str | None = None
) -> FakeInteraction:
    command = session.command()
    await show_leaderboard(services, command, game, mode)
    return command


# -- the card ---------------------------------------------------------------------------


def _board(count: int, unrated: int = 0) -> Leaderboard:
    game = FakeGame()
    rows = tuple(
        Standing(100 + n, f"player_{n}", f"https://aoe2.example/players/{n}", 2000 - n, 20, 10) for n in range(count)
    )
    return Leaderboard(game, game.modes[0], rows, unrated)


def test_card_lists_a_page_of_ranked_members() -> None:
    card = leaderboard_card(_board(12, unrated=2), 0)
    lines = card.description.splitlines()

    assert card.title == "Age of Empires II leaderboard · Solo"
    assert len(lines) == 10
    assert lines[0] == "🥇 **2000** · <@100> · [player\\_0](https://aoe2.example/players/0) · 20W 10L"
    assert lines[3].startswith("` 4.` **1997** · <@103>")
    assert card.footer.text == "Page 1 of 2 · 12 ranked · 2 linked without a rating in this mode"

    second = leaderboard_card(_board(12), 1)
    assert [line.split(" ")[0] for line in second.description.splitlines()] == ["`11.`", "`12.`"]
    assert second.footer.text == "Page 2 of 2 · 12 ranked"


def test_card_without_win_counts_and_without_anyone() -> None:
    game = FakeGame()
    board = Leaderboard(game, game.modes[1], (Standing(100, "rook", "https://x.example/1", 1500, None, 5),), 0)
    assert leaderboard_card(board, 0).description == "🥇 **1500** · <@100> · [rook](https://x.example/1)"

    empty = leaderboard_card(_board(0, unrated=3), 0)
    assert empty.description.startswith("Nobody here has a Solo rating yet.")
    assert empty.footer.text == "Page 1 of 1 · 0 ranked · 3 linked without a rating in this mode"


# -- the command ------------------------------------------------------------------------


async def test_the_board_is_posted_in_the_channel_for_the_channels_game(
    services: Services, member: Session, server: None
) -> None:
    shown = await _open(services, member)

    assert (shown.last.how, shown.last.ephemeral) == ("send", False)
    assert shown.last.embed.title == "Age of Empires II leaderboard · Solo"
    assert shown.last.embed.description.splitlines()[0].startswith("🥇 **2000** · <@100>")
    assert shown.last.embed.footer.text == "Page 1 of 3 · 23 ranked"
    assert labels(shown.last.view) == ["Previous", "Next", "Ladder"]
    assert control(shown.last.view, "Previous").disabled is True


async def test_paging_changes_the_message_in_place(services: Services, member: Session, server: None) -> None:
    first = await _open(services, member)

    second = await member.click(first.last.view, "Next", private=False)
    assert (second.last.how, second.last.embed.footer.text) == ("edit", "Page 2 of 3 · 23 ranked")
    third = await member.click(second.last.view, "Next", private=False)
    assert third.last.embed.description.splitlines()[-1].startswith("`23.` **1780**")
    assert control(third.last.view, "Next").disabled is True

    back = await member.click(third.last.view, "Previous", private=False)
    assert back.last.embed.footer.text == "Page 2 of 3 · 23 ranked"


async def test_a_page_that_no_longer_exists_falls_back_to_the_last_one(
    services: Services, member: Session, server: None
) -> None:
    first = await _open(services, member)
    second = await member.click(first.last.view, "Next", private=False)
    for details in (await services.links.for_guild(GUILD))[8:]:
        await services.links.delete_guild_link(details.guild_link.id)

    late = await member.click(second.last.view, "Next", private=False)

    assert late.last.embed.footer.text == "Page 1 of 1 · 8 ranked"
    assert labels(late.last.view) == ["Ladder"]


async def test_the_ladder_can_be_switched(services: Services, member: Session, server: None) -> None:
    first = await _open(services, member)

    team = await member.click(first.last.view, "Ladder", "team", private=False)

    assert team.last.embed.title == "Age of Empires II leaderboard · Team"
    assert team.last.embed.footer.text == "Page 1 of 1 · 0 ranked · 23 linked without a rating in this mode"
    assert [(option.value, option.default) for option in control(team.last.view, "Ladder").options] == [
        ("solo", False), ("team", True),
    ]
    assert (await _open(services, member, mode="team")).last.embed.title.endswith("Team")


async def test_a_game_with_one_ladder_has_no_ladder_switch(services: Services, member: Session, server: None) -> None:
    aoe2 = services.registry.require("aoe2")
    aoe2.modes = aoe2.modes[:1]

    assert labels((await _open(services, member)).last.view) == ["Previous", "Next"]


async def test_only_the_caller_can_use_the_controls(services: Services, member: Session, server: None) -> None:
    first = await _open(services, member)

    other = await Session(999, channel_id=AOE2_CHANNEL).click(first.last.view, "Next", private=False)

    assert (other.last.ephemeral, other.last.content) == (
        True, "Only the member who ran the command can use this menu.",
    )


async def test_the_game_is_asked_for_when_it_cannot_be_inferred(
    services: Services, server: None
) -> None:
    elsewhere = Session(100, channel_id=ELSEWHERE)
    asked = await _open(services, elsewhere, mode="team")

    assert (asked.last.content, asked.last.ephemeral, asked.last.embed) == ("Which game?", False, None)
    assert labels(asked.last.view) == ["Which game?"]

    picked = await elsewhere.click(asked.last.view, "Which game?", "aoe2", private=False)
    assert (picked.last.how, picked.last.content) == ("edit", None)
    assert picked.last.embed.title == "Age of Empires II leaderboard · Team"

    named = await _open(services, elsewhere, game="cs2")
    assert named.last.embed.title == "Counter-Strike 2 leaderboard · Solo"


async def test_problems_are_shown_only_to_the_caller(services: Services, member: Session) -> None:
    shown = await _open(services, member)

    assert (shown.last.content, shown.last.ephemeral, shown.last.view) == (NO_GAMES, True, None)
