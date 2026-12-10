from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

import discord
import pytest

from dm4z_bot.cogs import extras
from dm4z_bot.cogs.extras import NO_MATCH_ID, Extras
from tests.support.discord_fakes import FakeBot, FakeChannel, FakeContext, Session

CREATED = datetime(2016, 4, 30, 11, 18, 25, tzinfo=UTC)
LINKS = [
    ("Join lobby in game", "https://httpbin.org/redirect-to?url=aoe2de://0/123456789"),
    ("Spectate match by clicking here", "https://httpbin.org/redirect-to?url=aoe2de://1/123456789"),
    ("Post-match analysis (on aoe2insights)", "https://www.aoe2insights.com/match/123456789/"),
]


@pytest.fixture
def cog() -> Extras:
    bot = FakeBot()
    extras.setup(bot)
    return bot.cogs["Extras"]


def _ctx() -> FakeContext:
    ctx = FakeContext(Session(100).command())
    ctx.author.name = "rook_fall"
    ctx.author.created_at = CREATED
    return ctx


def _buttons(view: discord.ui.View) -> list[tuple[str, str]]:
    return [(item.label, item.url) for item in view.children]


def test_the_commands_are_for_servers_only(cog: Extras) -> None:
    registered = {command.name: command for command in cog.get_commands()}

    assert sorted(registered) == ["age", "match_info"]
    assert all(command.contexts == {discord.InteractionContextType.guild} for command in registered.values())


# -- /match_info ------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    ["123456789", "aoe2de://0/123456789", "https://www.aoe2insights.com/match/123456789/#savegame", "id 123456789!"],
)
async def test_match_info_finds_the_match_id(cog: Extras, text: str) -> None:
    ctx = _ctx()
    await Extras.match_info.callback(cog, ctx, text)

    reply = ctx.responses[0]
    assert reply["content"] == "Extracted Match ID: **123456789**"
    assert _buttons(reply["view"]) == LINKS


@pytest.mark.parametrize("text", ["12345678", "1234567890", "no numbers here"])
async def test_match_info_without_a_nine_digit_number(cog: Extras, text: str) -> None:
    ctx = _ctx()
    await Extras.match_info.callback(cog, ctx, text)

    assert ctx.responses == [{"content": NO_MATCH_ID}]


# -- /age -------------------------------------------------------------------------------


async def test_age_of_the_caller_and_of_someone_else(cog: Extras) -> None:
    ctx = _ctx()
    await Extras.age.callback(cog, ctx)
    await Extras.age.callback(cog, ctx, SimpleNamespace(name="tallpine", created_at=CREATED))

    assert [reply["content"] for reply in ctx.responses] == [
        "rook\\_fall's account was created at 2016-04-30 11:18:25+00:00",
        "tallpine's account was created at 2016-04-30 11:18:25+00:00",
    ]


# -- pasted lobby links -----------------------------------------------------------------


def _message(content: str, *, bot: bool = False) -> SimpleNamespace:
    return SimpleNamespace(author=SimpleNamespace(bot=bot), content=content, channel=FakeChannel(70))


async def test_a_pasted_lobby_link_gets_buttons(cog: Extras) -> None:
    message = _message("join us: AoE2DE://0/123456789")

    await cog.on_message(message)

    sent = message.channel.sent[0]
    assert sent["content"] == "Extracted Match ID: **123456789**"
    assert _buttons(sent["view"]) == LINKS
    assert sent["allowed_mentions"].to_dict() == {"parse": []}


@pytest.mark.parametrize(
    ("content", "from_bot"),
    [
        ("aoe2de://0/123456789", True),  # another bot, or this one
        ("the match was 123456789", False),  # no lobby link
        ("aoe2de is fun", False),  # no match ID
    ],
)
async def test_other_messages_are_left_alone(cog: Extras, content: str, from_bot: bool) -> None:
    message = _message(content, bot=from_bot)

    await cog.on_message(message)

    assert message.channel.sent == []
