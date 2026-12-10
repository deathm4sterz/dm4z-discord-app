from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace

import discord
import pytest

from dm4z_bot.core.models import LinkStatus
from dm4z_bot.games.base import LinkButton, MatchMessage
from dm4z_bot.services.messenger import DecisionNotice, MessageRef
from dm4z_bot.ui.messenger import DiscordMessenger
from tests.support.discord_fakes import JOINED_AT, FakeBot, FakeChannel, FakeGuild, FakeMember
from tests.test_ui.test_cards import CARD, USER

GUILD, MOD_CHANNEL = 1, 50


class _Buttons:
    """Stands in for a view; the messenger only passes it along."""

    def __init__(self, kind: str) -> None:
        self.kind = kind


@pytest.fixture
def channel() -> FakeChannel:
    return FakeChannel(MOD_CHANNEL)


@pytest.fixture
def guild(channel: FakeChannel) -> FakeGuild:
    guild = FakeGuild(GUILD)
    guild.add_channel(channel)
    return guild


@pytest.fixture
def bot(guild: FakeGuild) -> FakeBot:
    return FakeBot(guild)


@pytest.fixture
def messenger(bot: FakeBot) -> DiscordMessenger:
    messenger = DiscordMessenger(bot)
    messenger.bind(request_view=lambda: _Buttons("request"), panel_view=lambda: _Buttons("panel"))
    return messenger


# -- checking a channel ---------------------------------------------------------------


def test_channel_problems(messenger: DiscordMessenger, guild: FakeGuild) -> None:
    guild.add_channel(FakeChannel(51, permissions=discord.Permissions(view_channel=True)))
    guild.add_channel(FakeChannel(52, permissions=discord.Permissions.none()))

    assert messenger.channel_problems(GUILD, MOD_CHANNEL) == ()
    assert messenger.channel_problems(GUILD, 51) == (
        "the bot cannot send messages there", "the bot cannot embed links there",
    )
    assert messenger.channel_problems(GUILD, 52)[0] == "the bot cannot see the channel"
    gone = ("the channel no longer exists or the bot cannot see it",)
    assert messenger.channel_problems(GUILD, 404) == gone
    assert messenger.channel_problems(2, MOD_CHANNEL) == gone


# -- request cards -------------------------------------------------------------------


async def test_post_request_card(messenger: DiscordMessenger, channel: FakeChannel, guild: FakeGuild) -> None:
    guild.add_member(FakeMember(USER))

    assert await messenger.post_request_card(MOD_CHANNEL, CARD) == 7001

    sent = channel.sent[0]
    assert sent["embed"].title == "Link request: Age of Empires II"
    assert f"Joined this server <t:{int(JOINED_AT.timestamp())}:R>" in sent["embed"].fields[0].value
    assert sent["view"].kind == "request"
    assert sent["allowed_mentions"].to_dict() == {"parse": []}


async def test_post_request_card_for_someone_the_bot_cannot_see(
    messenger: DiscordMessenger, channel: FakeChannel,
) -> None:
    await messenger.post_request_card(MOD_CHANNEL, replace(CARD, guild_id=2))
    assert "Joined this server" not in channel.sent[0]["embed"].fields[0].value


async def test_posting_fails_quietly(messenger: DiscordMessenger, channel: FakeChannel) -> None:
    assert await messenger.post_request_card(404, CARD) is None
    channel.fail = True
    assert await messenger.post_request_card(MOD_CHANNEL, CARD) is None
    assert await messenger.notice(MOD_CHANNEL, "hello") is False
    assert await messenger.post_panel(MOD_CHANNEL, "aoe2", "Age of Empires II") is None


async def test_update_request_card(messenger: DiscordMessenger, channel: FakeChannel) -> None:
    ref = MessageRef(MOD_CHANNEL, 7001)

    assert await messenger.update_request_card(ref, CARD) is True
    assert await messenger.update_request_card(ref, replace(CARD, status=LinkStatus.ACTIVE, reviewed_by=7)) is True
    assert await messenger.update_request_card(ref, replace(CARD, withdrawn="The member left the server.")) is True

    (_, still_open), (_, approved), (_, withdrawn) = channel.edits
    assert still_open["view"].kind == "request"
    assert approved["view"] is None and approved["embed"].title.startswith("Link request approved")
    assert withdrawn["view"] is None and withdrawn["embed"].title.startswith("Link request withdrawn")
    assert [message_id for message_id, _ in channel.edits] == [7001, 7001, 7001]


async def test_update_request_card_that_is_gone(messenger: DiscordMessenger, channel: FakeChannel) -> None:
    assert await messenger.update_request_card(MessageRef(404, 7001), CARD) is False
    channel.fail = True
    assert await messenger.update_request_card(MessageRef(MOD_CHANNEL, 7001), CARD) is False


# -- private messages ----------------------------------------------------------------

NOTICE = DecisionNotice(
    guild_id=GUILD, user_id=USER, game_name="Age of Empires II", player_name="rookfall", approved=True, reason=None
)


async def test_dm_decision(messenger: DiscordMessenger, bot: FakeBot) -> None:
    cached = bot.users[USER] = FakeMember(USER)

    assert await messenger.dm_decision(NOTICE) is True
    assert cached.sent == ["✅ Your link to **rookfall** (Age of Empires II) was approved in **Rook & Co**."]


async def test_dm_decision_fetches_a_user_that_is_not_cached(messenger: DiscordMessenger, bot: FakeBot) -> None:
    fetched = bot.fetchable[USER] = FakeMember(USER)

    assert await messenger.dm_decision(replace(NOTICE, guild_id=2)) is True
    assert fetched.sent[0].endswith("was approved in **a server**.")


async def test_dm_decision_with_closed_dms_or_an_unknown_user(messenger: DiscordMessenger, bot: FakeBot) -> None:
    assert await messenger.dm_decision(NOTICE) is False  # Discord does not know the user

    bot.users[USER] = FakeMember(USER)
    bot.users[USER].dms_closed = True
    assert await messenger.dm_decision(NOTICE) is False


# -- notices, panels, deleting -------------------------------------------------------


async def test_notice(messenger: DiscordMessenger, channel: FakeChannel) -> None:
    assert await messenger.notice(MOD_CHANNEL, "<@7> switched link approval off.") is True
    assert channel.sent[0]["content"] == "<@7> switched link approval off."
    assert channel.sent[0]["allowed_mentions"].to_dict() == {"parse": []}


async def test_post_panel_pins_when_it_can(messenger: DiscordMessenger, channel: FakeChannel) -> None:
    assert await messenger.post_panel(MOD_CHANNEL, "aoe2", "Age of Empires II") == 7001
    assert channel.pinned == [7001]
    assert (channel.sent[0]["embed"].title, channel.sent[0]["view"].kind) == ("Age of Empires II", "panel")

    channel.cannot_pin = True
    assert await messenger.post_panel(MOD_CHANNEL, "aoe2", "Age of Empires II") == 7002
    assert channel.pinned == [7001]


async def test_delete_message(messenger: DiscordMessenger, channel: FakeChannel) -> None:
    assert await messenger.delete_message(MessageRef(MOD_CHANNEL, 7001)) is True
    assert channel.deleted == [7001]
    assert await messenger.delete_message(MessageRef(404, 7001)) is False
    channel.fail = True
    assert await messenger.delete_message(MessageRef(MOD_CHANNEL, 7002)) is False


# -- match cards -----------------------------------------------------------------------

MATCH = MatchMessage(
    discord.Embed(title="1v1 Random Map on Arabia"),
    (LinkButton("Spectate", "https://aoe2.example/spectate/500"), LinkButton("Details", "https://aoe2.example/500")),
)


def _buttons(view: discord.ui.View) -> list[tuple[str, str]]:
    return [(item.label, item.url) for item in view.children]


async def test_post_match_sends_the_card_with_its_link_buttons(
    messenger: DiscordMessenger, channel: FakeChannel
) -> None:
    assert await messenger.post_match(MOD_CHANNEL, MATCH) == 7001

    sent = channel.sent[0]
    assert sent["embed"] is MATCH.embed
    assert sent["allowed_mentions"].to_dict() == {"parse": []}
    assert _buttons(sent["view"]) == [
        ("Spectate", "https://aoe2.example/spectate/500"), ("Details", "https://aoe2.example/500"),
    ]
    assert sent["view"].is_dispatchable() is False  # link buttons need nothing listening


async def test_a_match_card_without_links_has_no_buttons_and_extra_links_are_cut(
    messenger: DiscordMessenger, channel: FakeChannel
) -> None:
    await messenger.post_match(MOD_CHANNEL, MatchMessage(MATCH.embed, ()))
    many = tuple(LinkButton(f"Link {number}", f"https://aoe2.example/{number}") for number in range(7))
    await messenger.post_match(MOD_CHANNEL, MatchMessage(MATCH.embed, many))

    assert channel.sent[0]["view"] is None
    assert len(channel.sent[1]["view"].children) == 5


async def test_update_match_replaces_the_card(messenger: DiscordMessenger, channel: FakeChannel) -> None:
    final = MatchMessage(discord.Embed(title="Result"), MATCH.buttons[1:])

    assert await messenger.update_match(MessageRef(MOD_CHANNEL, 7001), final) is True

    message_id, edit = channel.edits[0]
    assert (message_id, edit["embed"].title, _buttons(edit["view"])) == (
        7001, "Result", [("Details", "https://aoe2.example/500")],
    )


async def test_match_cards_fail_quietly(messenger: DiscordMessenger, channel: FakeChannel) -> None:
    assert await messenger.post_match(404, MATCH) is None
    assert await messenger.update_match(MessageRef(404, 7001), MATCH) is False
    channel.fail = True
    assert await messenger.post_match(MOD_CHANNEL, MATCH) is None
    assert await messenger.update_match(MessageRef(MOD_CHANNEL, 7001), MATCH) is False


async def test_emojis_are_loaded_once(messenger: DiscordMessenger, bot: FakeBot) -> None:
    bot.app_emojis = [SimpleNamespace(name="aoe2_civ_huns"), SimpleNamespace(name="aoe2_player_1")]

    first = await messenger.emojis()
    second = await messenger.emojis()

    assert list(first) == ["aoe2_civ_huns", "aoe2_player_1"]
    assert first["aoe2_civ_huns"] is bot.app_emojis[0]
    assert (second is first, bot.emoji_fetches) == (True, 1)


async def test_emojis_that_cannot_be_loaded_are_tried_again_later(messenger: DiscordMessenger, bot: FakeBot) -> None:
    bot.emojis_fail = True
    assert await messenger.emojis() == {}

    bot.emojis_fail = False
    bot.app_emojis = [SimpleNamespace(name="aoe2_civ_huns")]
    assert list(await messenger.emojis()) == ["aoe2_civ_huns"]
    assert bot.emoji_fetches == 2
