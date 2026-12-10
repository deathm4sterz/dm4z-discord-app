from __future__ import annotations

from datetime import UTC, datetime
from urllib.parse import unquote

import discord

from dm4z_bot.games.aoe2.parse import parse_match, parse_profile
from dm4z_bot.games.aoe2.render import (
    COLOR_ACTIVE,
    COLOR_LOSS,
    COLOR_UNKNOWN,
    COLOR_WIN,
    render_match,
    render_profile,
)
from dm4z_bot.games.base import MatchRenderContext
from tests.support import aoe2_data

FETCHED_AT = datetime(2026, 12, 1, 8, 30, tzinfo=UTC)
PROFILE_LINK = "https://www.aoe2companion.com/players/1001"


def _profile_embed(**overrides: object) -> discord.Embed:
    embeds = render_profile(parse_profile(aoe2_data.profile(**overrides)), FETCHED_AT)
    assert len(embeds) == 1
    return embeds[0]


def _fields(embed: discord.Embed) -> list[tuple[str, str]]:
    return [(field.name, field.value) for field in embed.fields]


# -- profile card -------------------------------------------------------------------


def test_profile_card() -> None:
    embed = _profile_embed()

    assert embed.author.name == "[OAK] rookfall 🇳🇿"
    assert embed.author.url == PROFILE_LINK
    assert embed.author.icon_url == "https://avatars.example/rookfall_medium.jpg"
    assert embed.thumbnail.url == "https://avatars.example/rookfall_medium.jpg"
    assert embed.description == f"[View on AoE2 Companion]({PROFILE_LINK})"
    assert embed.timestamp == FETCHED_AT
    assert embed.footer.text == "Platform: Steam | Profile ID: 1001"
    assert embed.footer.icon_url == "https://cdn3.emoji.gg/emojis/steam.png"

    # One field per ladder that has games; the unplayed Empire Wars ladder is left out.
    names = [name for name, _ in _fields(embed)]
    assert names == [":green_circle: RM 1v1", ":red_circle: RM Team"]
    solo = embed.fields[0].value
    assert "Current: 1432\nPeak: 1490" in solo
    assert "Global: #4210\nCountry: #37" in solo
    assert "Win: 310\nLoss: 290\nStreak: -2" in solo


def test_profile_chart_counts_wins_losses_and_drops() -> None:
    chart = unquote(_profile_embed().image.url)

    assert chart.startswith("https://quickchart.io/chart?c={type:'bar'")
    assert "{label:'RM 1v1',data:[310,290,12],backgroundColor:'rgb(54,162,235)'}" in chart
    assert "{label:'RM Team',data:[120,100,0],backgroundColor:'rgb(255,99,132)'}" in chart
    assert "EW 1v1" not in chart


def test_profile_card_without_optional_parts() -> None:
    embed = _profile_embed(clan=None, countryIcon=None, country=None, avatarMediumUrl=None, platformName=None,
                           leaderboards=[])

    assert embed.author.name == "rookfall"
    assert embed.author.icon_url is None
    assert embed.thumbnail is None
    assert embed.image is None
    assert embed.fields == []
    assert embed.footer.text == "Platform: Unknown | Profile ID: 1001"
    assert embed.footer.icon_url is None


def test_profile_card_uses_the_country_code_when_there_is_no_icon() -> None:
    assert _profile_embed(countryIcon=None).author.name == "[OAK] rookfall 🇳🇿"


def test_profile_card_shows_gaps_as_question_marks() -> None:
    sparse = aoe2_data.ladder(rating=None, maxRating=None, rank=None, rankCountry=None, wins=None, losses=None,
                              streak=None, abbreviation="It's \\RM")
    embed = _profile_embed(leaderboards=[sparse])

    value = embed.fields[0].value
    assert "Current: ?\nPeak: ?" in value
    assert "Global: #?\nCountry: #?" in value
    assert "Win: 0\nLoss: 0\nStreak: 0" in value
    # Quotes and backslashes would break the chart definition, so the label loses them.
    assert "{label:'Its RM',data:[0,0,612]" in unquote(embed.image.url)


def test_profile_card_stays_within_discord_limits() -> None:
    many = [aoe2_data.ladder(f"mode_{index}", f"Mode {index}") for index in range(30)]
    embed = _profile_embed(leaderboards=many)

    assert len(embed.fields) == 24
    chart = embed.image.url
    assert unquote(chart).count("label:") == 6
    assert len(chart) < 2048


# -- match card: while it runs ------------------------------------------------------

CONTEXT = MatchRenderContext(
    members={"1001": 500},
    followed=frozenset({"3003"}),
    emojis={"aoe2_player_1": "<:p1:11>", "aoe2_civ_franks": "<:franks:22>"},
)


def test_live_match_card() -> None:
    message = render_match(parse_match(aoe2_data.live_match()), CONTEXT, final=False)
    embed = message.embed

    assert embed.title == "Team Random Map on Arabia"
    assert embed.description == "Map: Arabia\nMap Size: Medium \\(4 player\\)"
    assert embed.color.value == COLOR_ACTIVE
    assert embed.timestamp == datetime(2026, 12, 9, 19, 17, 23, tzinfo=UTC)
    assert embed.thumbnail.url == aoe2_data.MAP_IMAGE
    assert embed.footer.text == "Server: australiasoutheast"

    assert [name for name, _ in _fields(embed)] == [
        "Team 1", "Civilisation", "ELO",
        "Team 2", "Civilisation", "ELO",
    ]
    team_one, civs_one, elo_one, team_two, civs_two, elo_two = (value for _, value in _fields(embed))

    # A member is bold and mentioned; their colour and civilisation emojis are shown.
    assert team_one.splitlines() == [
        f"<:p1:11> **[rookfall]({PROFILE_LINK})** 🇳🇿 (<@500>)",
        "[tallpine](https://www.aoe2companion.com/players/2002) 🇳🇿",
    ]
    assert civs_one.splitlines() == [
        "<:franks:22> [Franks](https://aoe2techtree.net/#Franks)",
        "[Mayans](https://aoe2techtree.net/#Mayans)",
    ]
    assert elo_one.splitlines() == ["1432", "?"]

    # A followed outside player is bold without a mention; a computer player has no link.
    assert team_two.splitlines() == [
        "**[emberwake](https://www.aoe2companion.com/players/3003)** 🇨🇦",
        "AI \\(Hard\\)",
    ]
    assert civs_two.splitlines()[1] == "[Goths](https://aoe2techtree.net/#Goths)"
    assert elo_two.splitlines() == ["1432", "?"]

    assert [(button.label, button.url) for button in message.buttons] == [
        ("Spectate", "https://httpbin.org/redirect-to?url=aoe2de://1/9000001"),
        ("AoE2Companion", "https://www.aoe2companion.com/match/9000001"),
        ("AoE2Insights", "https://www.aoe2insights.com/match/9000001/"),
    ]


def test_live_match_card_ignores_results_and_missing_details() -> None:
    raw = aoe2_data.finished_match(mapSizeName=None, mapImageUrl=None, server=None, started=None)
    embed = render_match(parse_match(raw), MatchRenderContext(), final=False).embed

    assert embed.description == "Map: Arabia"
    assert embed.color.value == COLOR_ACTIVE
    assert embed.timestamp is None
    assert embed.thumbnail is None
    assert embed.footer.text == "Server: unknown"
    # Without the feed's team names the teams are numbered, and nobody is marked as winner.
    assert [name for name, _ in _fields(embed)][::3] == ["Team 1", "Team 2"]


def test_player_names_cannot_inject_formatting() -> None:
    raw = aoe2_data.live_match(mapName="**Loud** [map](https://bad.example)")
    raw["players"][1]["name"] = "@here x](https://b.example) [y"
    raw["players"][1]["civName"] = None
    embed = render_match(parse_match(raw), MatchRenderContext(), final=False).embed

    # The only link in the line is the bot's own, and the name cannot close its label early.
    line = embed.fields[0].value.splitlines()[1]
    assert line == (
        "[@​here x\\]\\(https:/​/b.example\\) \\[y]"
        "(https://www.aoe2companion.com/players/2002) 🇳🇿"
    )
    assert "https://bad.example" not in embed.title
    assert "\\*\\*Loud\\*\\*" in embed.description
    assert embed.fields[1].value.splitlines()[1] == "[Unknown](https://aoe2techtree.net/#Unknown)"


def test_free_for_all_and_oversized_matches_fit_in_one_card() -> None:
    crowd = [aoe2_data.match_player(100 + index, "x" * 32, None, teamName=None) for index in range(40)]
    embed = render_match(parse_match(aoe2_data.live_match(players=crowd)), MatchRenderContext(), final=False).embed

    assert [field.name for field in embed.fields] == ["Team 0", "Civilisation", "ELO"]
    assert all(len(field.value) <= 1024 for field in embed.fields)
    assert embed.fields[0].value.endswith("\n…")

    many_teams = [aoe2_data.match_player(100 + index, f"p{index}", index + 1) for index in range(12)]
    embed = render_match(parse_match(aoe2_data.live_match(players=many_teams)), MatchRenderContext(), final=False).embed
    assert len(embed.fields) == 24


# -- match card: when it is over ----------------------------------------------------


def test_finished_match_card() -> None:
    message = render_match(parse_match(aoe2_data.finished_match(team_one_won=True)), CONTEXT, final=True)
    embed = message.embed

    assert embed.color.value == COLOR_WIN
    assert embed.description == "Map: Arabia\nMap Size: Medium \\(4 player\\)\nDuration: 28m 40s"
    assert [name for name, _ in _fields(embed)] == [
        "🏆 Team 1", "Civilisation", "Replay",
        "💀 Team 2", "Civilisation", "Replay",
    ]
    replays_one, replays_two = embed.fields[2].value, embed.fields[5].value
    assert replays_one.splitlines() == [
        "[⬇️](https://aoe.ms/replay/?gameId=9000001&profileId=1001)",
        "[⬇️](https://aoe.ms/replay/?gameId=9000001&profileId=2002)",
    ]
    assert replays_two.splitlines() == ["[⬇️](https://aoe.ms/replay/?gameId=9000001&profileId=3003)", "—"]
    assert [button.label for button in message.buttons] == ["AoE2Insights", "AoE2Companion"]


def test_finished_match_colour_follows_the_servers_own_players() -> None:
    lost = parse_match(aoe2_data.finished_match(team_one_won=False))
    members_only = MatchRenderContext(members={"1001": 500})

    assert render_match(lost, members_only, final=True).embed.color.value == COLOR_LOSS
    # With watched players on both sides, one of them won.
    assert render_match(lost, CONTEXT, final=True).embed.color.value == COLOR_WIN
    # Nobody from this server took part.
    assert render_match(lost, MatchRenderContext(), final=True).embed.color.value == COLOR_UNKNOWN


def test_finished_match_without_a_known_result() -> None:
    raw = aoe2_data.finished_match(team_one_won=None, finished=None)
    embed = render_match(parse_match(raw), CONTEXT, final=True).embed

    assert embed.color.value == COLOR_UNKNOWN
    assert "Duration" not in embed.description
    assert embed.description.endswith("Result unavailable")
    assert [name for name, _ in _fields(embed)][::3] == ["Team 1", "Team 2"]


def test_long_matches_show_hours() -> None:
    raw = aoe2_data.finished_match(finished="2026-12-09T21:20:30.000Z")
    embed = render_match(parse_match(raw), CONTEXT, final=True).embed
    assert embed.description.endswith("Duration: 2h 3m 7s")
