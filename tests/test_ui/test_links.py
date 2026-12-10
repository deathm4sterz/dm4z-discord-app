from __future__ import annotations

import discord
import pytest

from dm4z_bot.core.models import LinkStatus, MatchFilter, MatchPostMode
from dm4z_bot.services.container import Services
from dm4z_bot.ui.links import GONE, NO_LINKS, NOT_ALLOWED, Listing, Show, show_links
from tests.support.discord_fakes import FakeGuild, FakeInteraction, FakeMember, Session, control, labels
from tests.support.fakes import FakeMessenger

GUILD, OTHER_GUILD = 1, 2
MOD_CHANNEL, AOE2_CHANNEL, CS2_CHANNEL = 50, 70, 71
MODERATOR, USER, RIVAL, CS_PLAYER = 9, 100, 200, 300


@pytest.fixture
def guild() -> FakeGuild:
    guild = FakeGuild(GUILD)
    member = guild.add_member(FakeMember(USER))
    member.display_name = "Rook"
    return guild


@pytest.fixture
def moderator(guild: FakeGuild) -> Session:
    return Session(MODERATOR, permissions=discord.Permissions(manage_roles=True), guild=guild)


async def _add(
    services: Services, user_id: int, game: str, account_id: str, name: str, *,
    status: LinkStatus = LinkStatus.ACTIVE, match_posts: bool = False, guild_id: int = GUILD,
) -> int:
    player = await services.players.upsert(game, account_id, name)
    link = await services.links.create_link(user_id, game, player.id)
    return (await services.links.request(link.id, guild_id, status=status, match_posts=match_posts)).id


@pytest.fixture
async def server(services: Services) -> dict[str, int]:
    """A server with three links: one active with match posts on, one waiting, one for a game without matches."""
    await services.guilds.set_mod_channel(GUILD, MOD_CHANNEL)
    await services.guilds.enable_game(GUILD, "aoe2", AOE2_CHANNEL)
    await services.guilds.set_match_policy(GUILD, "aoe2", MatchPostMode.MEMBER_OFF, MatchFilter.ALL)
    await services.guilds.enable_game(GUILD, "cs2", CS2_CHANNEL)
    return {
        "rook": await _add(services, USER, "aoe2", "1001", "rook_fall", match_posts=True),
        "rival": await _add(services, RIVAL, "aoe2", "2002", "tallpine", status=LinkStatus.PENDING),
        "cs": await _add(services, CS_PLAYER, "cs2", "76561190000000001", "tallpine"),
    }


async def _open(services: Services, session: Session, listing: Listing | None = None) -> FakeInteraction:
    command = session.command()
    await show_links(services, command, listing)
    return command


# -- the list ---------------------------------------------------------------------------


async def test_the_list_shows_every_link_privately(
    services: Services, moderator: Session, server: dict[str, int]
) -> None:
    shown = await _open(services, moderator)

    assert (shown.last.how, shown.last.ephemeral, shown.last.content) == ("send", True, None)
    assert shown.last.embed.title == "Links in this server"
    assert shown.last.embed.description.splitlines() == [
        "<@100> · Age of Empires II · [rook\\_fall](https://aoe2.example/players/1001) · active · match posts on",
        "<@200> · Age of Empires II · [tallpine](https://aoe2.example/players/2002)"
        " · waiting for approval · match posts off",
        "<@300> · Counter-Strike 2 · [tallpine](https://cs2.example/players/76561190000000001) · active",
    ]
    assert shown.last.embed.footer.text == "All links · Page 1 of 1 · 3 links"
    assert labels(shown.last.view) == ["Pick a link to manage", "Show"]
    pick_list = control(shown.last.view, "Pick a link to manage")
    assert [(option.label, option.description) for option in pick_list.options] == [
        ("Rook · rook_fall", "Age of Empires II"),
        ("Member 200 · tallpine", "Age of Empires II"),
        ("Member 300 · tallpine", "Counter-Strike 2"),
    ]


async def test_the_list_can_be_filtered(services: Services, moderator: Session, server: dict[str, int]) -> None:
    shown = await _open(services, moderator)

    posts = await moderator.click(shown.last.view, "Show", "match_posts")
    assert (posts.last.how, posts.last.embed.footer.text) == ("edit", "Match posts on · Page 1 of 1 · 1 link")
    assert posts.last.embed.description.startswith("<@100>")
    assert [option.default for option in control(posts.last.view, "Show").options] == [False, False, False, False, True]

    waiting = await moderator.click(posts.last.view, "Show", "pending")
    assert waiting.last.embed.description.startswith("<@200>")

    denied = await moderator.click(waiting.last.view, "Show", "denied")
    assert denied.last.embed.description == NO_LINKS
    assert denied.last.embed.footer.text == "Denied · Page 1 of 1 · 0 links"
    assert labels(denied.last.view) == ["Show"]


async def test_the_command_options_narrow_the_list(
    services: Services, moderator: Session, server: dict[str, int]
) -> None:
    by_member = await _open(services, moderator, Listing(user_id=RIVAL))
    assert by_member.last.embed.footer.text == "All links · Page 1 of 1 · 1 link"

    by_game = await _open(services, moderator, Listing(show=Show.ACTIVE, game="cs2"))
    assert by_game.last.embed.description.startswith("<@300>")
    assert by_game.last.embed.footer.text == "Active · Page 1 of 1 · 1 link"


async def test_a_long_list_is_paged(services: Services, moderator: Session, server: dict[str, int]) -> None:
    for number in range(20):
        await _add(services, 1000 + number, "aoe2", str(5000 + number), f"player {number}")

    first = await _open(services, moderator)
    assert first.last.embed.footer.text == "All links · Page 1 of 3 · 23 links"
    assert labels(first.last.view) == ["Previous", "Next", "Pick a link to manage", "Show"]
    assert control(first.last.view, "Previous").disabled is True
    assert len(control(first.last.view, "Pick a link to manage").options) == 10

    second = await moderator.click(first.last.view, "Next")
    third = await moderator.click(second.last.view, "Next")
    assert third.last.embed.footer.text == "All links · Page 3 of 3 · 23 links"
    assert control(third.last.view, "Next").disabled is True
    assert len(third.last.embed.description.splitlines()) == 3

    back = await moderator.click(third.last.view, "Previous")
    assert back.last.embed.footer.text == "All links · Page 2 of 3 · 23 links"

    # A filter that leaves fewer pages starts again at the first one.
    waiting = await moderator.click(back.last.view, "Show", "pending")
    assert waiting.last.embed.footer.text == "Waiting for approval · Page 1 of 1 · 1 link"


async def test_only_moderators_see_the_list(services: Services, guild: FakeGuild, server: dict[str, int]) -> None:
    shown = await _open(services, Session(USER, guild=guild))

    assert (shown.last.content, shown.last.ephemeral, shown.last.embed, shown.last.view) == (
        NOT_ALLOWED, True, None, None,
    )


async def test_a_moderator_who_lost_the_permission_cannot_go_on(
    services: Services, moderator: Session, server: dict[str, int]
) -> None:
    shown = await _open(services, moderator)
    moderator.user.guild_permissions = discord.Permissions.none()

    refused = await moderator.click(shown.last.view, "Show", "active")

    assert (refused.last.content, refused.last.embed, refused.last.view) == (NOT_ALLOWED, None, None)


# -- one link ---------------------------------------------------------------------------


async def _pick(services: Services, moderator: Session, link_id: int) -> FakeInteraction:
    shown = await _open(services, moderator)
    return await moderator.click(shown.last.view, "Pick a link to manage", link_id)


async def test_picking_a_link_shows_it_with_its_actions(
    services: Services, moderator: Session, server: dict[str, int]
) -> None:
    await services.links.decide(server["rival"], status=LinkStatus.DENIED, reviewed_by=MODERATOR)

    link = await _pick(services, moderator, server["rook"])
    lines = link.last.embed.description.splitlines()
    assert lines[:4] == [
        "Member: <@100>",
        "Game: Age of Empires II",
        "Account: [rook\\_fall](https://aoe2.example/players/1001)",
        "Status: active · match posts on",
    ]
    assert lines[4].startswith("Asked to use it here: <t:") and len(lines) == 5
    assert labels(link.last.view) == ["Switch match posts off", "Remove from this server", "Back to the list"]

    denied = await _pick(services, moderator, server["rival"])
    assert denied.last.embed.description.splitlines()[3:] == [
        "Status: denied · match posts off", denied.last.embed.description.splitlines()[4], "Decided by: <@9>",
    ]

    # A game without match data has no match-post switch.
    cs = await _pick(services, moderator, server["cs"])
    assert "Status: active" in cs.last.embed.description.splitlines()
    assert labels(cs.last.view) == ["Remove from this server", "Back to the list"]

    back = await moderator.click(cs.last.view, "Back to the list")
    assert back.last.embed.title == "Links in this server"


async def test_a_moderator_switches_match_posts_off_and_lifts_it_again(
    services: Services, moderator: Session, messenger: FakeMessenger, server: dict[str, int]
) -> None:
    link = await _pick(services, moderator, server["rook"])

    locked = await moderator.click(link.last.view, "Switch match posts off")
    assert locked.last.content == "Match posts are off for this member until a moderator lifts this."
    assert "Status: active · match posts switched off by <@9>" in locked.last.embed.description
    assert labels(locked.last.view)[0] == "Let the member choose match posts"
    assert await services.links.watched_accounts("aoe2") == ()
    assert messenger.notices == [
        (MOD_CHANNEL, "<@9> switched match posts off for <@100> (Age of Empires II, rook\\_fall).")
    ]

    lifted = await moderator.click(locked.last.view, "Let the member choose match posts")
    assert lifted.last.content == "The member can switch match posts on again in `/accounts`."
    assert "Status: active · match posts off" in lifted.last.embed.description
    assert labels(lifted.last.view)[0] == "Switch match posts off"


async def test_a_moderator_removes_a_link_after_confirming(
    services: Services, moderator: Session, messenger: FakeMessenger, server: dict[str, int]
) -> None:
    link = await _pick(services, moderator, server["rook"])

    asked = await moderator.click(link.last.view, "Remove from this server")
    assert asked.last.content.startswith("Remove the link of <@100> from this server?")
    assert (asked.last.embed, labels(asked.last.view)) == (None, ["Yes, remove", "Keep it"])

    kept = await moderator.click(asked.last.view, "Keep it")
    assert kept.last.embed.title == "Link"

    asked = await moderator.click(kept.last.view, "Remove from this server")
    removed = await moderator.click(asked.last.view, "Yes, remove")
    assert removed.last.content == "The link of <@100> was removed from this server."
    assert removed.last.embed.footer.text == "All links · Page 1 of 1 · 2 links"
    assert await services.linking.server_link(GUILD, server["rook"]) is None
    assert (await services.links.get_link(USER, "aoe2")) is not None  # the member keeps the link itself


async def test_a_link_that_went_away_meanwhile_leads_back_to_the_list(
    services: Services, moderator: Session, server: dict[str, int]
) -> None:
    shown = await _open(services, moderator)
    link = await moderator.click(shown.last.view, "Pick a link to manage", server["rook"])
    asked = await moderator.click(link.last.view, "Remove from this server")
    await services.linking.stop_using_here(GUILD, USER, "aoe2")

    for view, button in ((link.last.view, "Switch match posts off"), (asked.last.view, "Yes, remove")):
        late = await moderator.click(view, button)
        assert (late.last.content, late.last.embed.title) == (GONE, "Links in this server")

    stale = await moderator.click(shown.last.view, "Pick a link to manage", server["rook"])
    assert stale.last.content == GONE


async def test_links_of_a_game_the_bot_no_longer_serves_are_still_listed(
    services: Services, moderator: Session, server: dict[str, int]
) -> None:
    link_id = await _add(services, 400, "chess", "42", "old_timer")

    shown = await _open(services, moderator, Listing(game="chess"))
    assert shown.last.embed.description == "<@400> · chess · old\\_timer · active"

    link = await moderator.click(shown.last.view, "Pick a link to manage", link_id)
    assert "Account: old\\_timer" in link.last.embed.description
    assert labels(link.last.view) == ["Remove from this server", "Back to the list"]


async def test_the_list_works_without_the_server_object(services: Services, server: dict[str, int]) -> None:
    session = Session(MODERATOR, permissions=discord.Permissions(manage_guild=True))

    shown = await _open(services, session)

    assert control(shown.last.view, "Pick a link to manage").options[0].label == "Member 100 · rook_fall"
