from __future__ import annotations

from datetime import datetime
from urllib.parse import quote

import discord

from dm4z_bot.games.aoe2.models import Aoe2Leaderboard, Aoe2MatchInfo, Aoe2MatchPlayer, Aoe2Profile
from dm4z_bot.games.aoe2.parse import PROFILE_URL
from dm4z_bot.games.base import (
    LinkButton,
    Match,
    MatchMessage,
    MatchPlayer,
    MatchRenderContext,
    ProfileSnapshot,
)
from dm4z_bot.games.text import fit_lines, flag_emoji, safe_text

COMPANION_MATCH_URL = "https://www.aoe2companion.com/match/{match_id}"
INSIGHTS_MATCH_URL = "https://www.aoe2insights.com/match/{match_id}/"
# Discord link buttons only take web addresses, so the game's own link goes through a redirect.
SPECTATE_URL = "https://httpbin.org/redirect-to?url=aoe2de://1/{match_id}"
REPLAY_URL = "https://aoe.ms/replay/?gameId={match_id}&profileId={profile_id}"
TECH_TREE_URL = "https://aoe2techtree.net/#{civ_name}"

PLATFORM_ICONS: dict[str, str] = {
    "steam": "https://cdn3.emoji.gg/emojis/steam.png",
    "playstation": "https://cdn3.emoji.gg/emojis/83525-playstationwhite.png",
    "xbox": "https://cdn3.emoji.gg/emojis/41927-xbox.png",
}

COLOR_ACTIVE = 0xFFA500
COLOR_WIN = 0x2ECC71
COLOR_LOSS = 0xE74C3C
COLOR_UNKNOWN = 0x95A5A6

MAX_NAME_LENGTH = 32
MAX_PROFILE_FIELDS = 24  # Discord allows 25 fields in one embed
MAX_TEAMS = 8  # three fields per team

_CHART_COLORS = (
    "rgb(54,162,235)",
    "rgb(255,99,132)",
    "rgb(75,192,192)",
    "rgb(255,206,86)",
    "rgb(153,102,255)",
    "rgb(255,159,64)",
)


def _show(value: int | None) -> str:
    return "?" if value is None else str(value)


# -- profile card -------------------------------------------------------------------


def _played(leaderboard: Aoe2Leaderboard) -> bool:
    return bool(leaderboard.rating.games)


def _chart_url(leaderboards: tuple[Aoe2Leaderboard, ...]) -> str | None:
    """A stacked bar chart of wins, losses and drops per ladder, drawn by quickchart.io.

    It shows at most one ladder per colour, which also keeps the address short.
    """
    played = [leaderboard for leaderboard in leaderboards if _played(leaderboard)][: len(_CHART_COLORS)]
    if not played:
        return None
    datasets = []
    for index, leaderboard in enumerate(played):
        rating = leaderboard.rating
        wins = rating.wins or 0
        losses = rating.losses or 0
        drops = (rating.games or 0) - wins - losses
        label = leaderboard.abbreviation.replace("'", "").replace("\\", "")
        color = _CHART_COLORS[index]
        datasets.append(f"{{label:'{label}',data:[{wins},{losses},{drops}],backgroundColor:'{color}'}}")
    config = (
        f"{{type:'bar',data:{{labels:['Wins','Losses','Drops'],datasets:[{','.join(datasets)}]}},"
        "options:{scales:{xAxes:[{stacked:true,ticks:{fontColor:'#fff'}}],"
        "yAxes:[{stacked:true,ticks:{fontColor:'#fff'}}]},"
        "legend:{labels:{fontColor:'#fff'}}}}"
    )
    return f"https://quickchart.io/chart?c={quote(config)}&w=500&h=200&bkg=%232b2d31"


def render_profile(snapshot: ProfileSnapshot, fetched_at: datetime) -> list[discord.Embed]:
    detail: Aoe2Profile = snapshot.detail
    profile_url = PROFILE_URL.format(profile_id=snapshot.account_id)

    author = f"[{detail.clan}] {snapshot.name}" if detail.clan else snapshot.name
    flag = detail.country_icon or flag_emoji(detail.country)
    if flag:
        author = f"{author} {flag}"

    embed = discord.Embed(description=f"[View on AoE2 Companion]({profile_url})")
    if detail.avatar_url:
        embed.set_author(name=author, icon_url=detail.avatar_url, url=profile_url)
        embed.set_thumbnail(url=detail.avatar_url)
    else:
        embed.set_author(name=author, url=profile_url)

    played = [leaderboard for leaderboard in detail.leaderboards if _played(leaderboard)]
    for leaderboard in played[:MAX_PROFILE_FIELDS]:
        rating = leaderboard.rating
        status = ":green_circle:" if rating.active else ":red_circle:"
        value = (
            f"**Rating**\n"
            f"Current: {_show(rating.rating)}\n"
            f"Peak: {_show(rating.peak)}\n\n"
            f"**Rank**\n"
            f"Global: #{_show(rating.rank)}\n"
            f"Country: #{_show(leaderboard.rank_country)}\n\n"
            f"**Performance**\n"
            f"Win: {rating.wins or 0}\n"
            f"Loss: {rating.losses or 0}\n"
            f"Streak: {rating.streak or 0}"
        )
        embed.add_field(name=f"{status} {leaderboard.abbreviation}", value=value, inline=True)

    chart_url = _chart_url(detail.leaderboards)
    if chart_url:
        embed.set_image(url=chart_url)

    platform = detail.platform or "Unknown"
    embed.set_footer(
        text=f"Platform: {platform} | Profile ID: {snapshot.account_id}",
        icon_url=PLATFORM_ICONS.get(platform.lower()),
    )
    embed.timestamp = fetched_at
    return [embed]


# -- match card ---------------------------------------------------------------------


def _player_line(player: MatchPlayer, context: MatchRenderContext) -> str:
    detail: Aoe2MatchPlayer = player.detail
    name = safe_text(player.name, limit=MAX_NAME_LENGTH)
    if player.account_id is None:
        label = name
    else:
        label = f"[{name}]({PROFILE_URL.format(profile_id=player.account_id)})"

    emoji = context.emojis.get(f"aoe2_player_{detail.color}") if detail.color else None
    prefix = f"{emoji} " if emoji else ""
    flag = flag_emoji(detail.country)
    suffix = f" {flag}" if flag else ""

    if player.account_id in context.highlighted:
        member_id = context.members.get(player.account_id)
        mention = f" (<@{member_id}>)" if member_id else ""
        return f"{prefix}**{label}**{suffix}{mention}"
    return f"{prefix}{label}{suffix}"


def _civ_line(player: MatchPlayer, context: MatchRenderContext) -> str:
    detail: Aoe2MatchPlayer = player.detail
    civ_name = detail.civ_name or "Unknown"
    link = f"[{safe_text(civ_name)}]({TECH_TREE_URL.format(civ_name=quote(civ_name))})"
    emoji = context.emojis.get(f"aoe2_civ_{detail.civ}")
    return f"{emoji} {link}" if emoji else link


def _third_column(player: MatchPlayer, match_id: str, *, final: bool) -> str:
    if not final:
        return _show(player.rating)
    if player.account_id is None:
        return "—"
    return f"[⬇️]({REPLAY_URL.format(match_id=match_id, profile_id=player.account_id)})"


def _teams(match: Match) -> dict[int, list[MatchPlayer]]:
    teams: dict[int, list[MatchPlayer]] = {}
    for player in match.players:
        teams.setdefault(player.team or 0, []).append(player)
    return dict(sorted(teams.items()))


def _team_results(match: Match) -> dict[int, bool]:
    """Which teams won, for the teams whose result is known."""
    results: dict[int, bool] = {}
    for player in match.players:
        if player.won is not None:
            results.setdefault(player.team or 0, player.won)
    return results


def _result_color(match: Match, context: MatchRenderContext, results: dict[int, bool]) -> int:
    """Green or red from the point of view of the server's own players."""
    watched_teams = {player.team or 0 for player in match.players if player.account_id in context.highlighted}
    known = [results[team] for team in watched_teams if team in results]
    if not known:
        return COLOR_UNKNOWN
    return COLOR_WIN if any(known) else COLOR_LOSS


def _duration(started: datetime, finished: datetime) -> str:
    minutes, seconds = divmod(int((finished - started).total_seconds()), 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours}h {minutes}m {seconds}s"
    return f"{minutes}m {seconds}s"


def render_match(match: Match, context: MatchRenderContext, *, final: bool) -> MatchMessage:
    info: Aoe2MatchInfo = match.detail
    results = _team_results(match) if final else {}

    map_name = safe_text(info.map_name)
    lines = [f"Map: {map_name}"]
    if info.map_size:
        lines.append(f"Map Size: {safe_text(info.map_size)}")
    if final and match.started_at and match.finished_at:
        lines.append(f"Duration: {_duration(match.started_at, match.finished_at)}")
    if final and not results:
        lines.append("Result unavailable")

    embed = discord.Embed(
        title=f"{safe_text(info.leaderboard_name)} on {map_name}",
        description="\n".join(lines),
        color=_result_color(match, context, results) if final else COLOR_ACTIVE,
    )
    if match.started_at:
        embed.timestamp = match.started_at
    if info.map_image_url:
        embed.set_thumbnail(url=info.map_image_url)

    for team_number, players in list(_teams(match).items())[:MAX_TEAMS]:
        first: Aoe2MatchPlayer = players[0].detail
        team_name = safe_text(first.team_name or f"Team {team_number}")
        if team_number in results:
            team_name = f"{'🏆' if results[team_number] else '💀'} {team_name}"
        embed.add_field(
            name=team_name,
            value=fit_lines(_player_line(player, context) for player in players),
            inline=True,
        )
        embed.add_field(
            name="Civilisation",
            value=fit_lines(_civ_line(player, context) for player in players),
            inline=True,
        )
        embed.add_field(
            name="Replay" if final else "ELO",
            value=fit_lines(_third_column(player, match.match_id, final=final) for player in players),
            inline=True,
        )

    embed.set_footer(text=f"Server: {info.server or 'unknown'}")

    companion = LinkButton("AoE2Companion", COMPANION_MATCH_URL.format(match_id=match.match_id))
    insights = LinkButton("AoE2Insights", INSIGHTS_MATCH_URL.format(match_id=match.match_id))
    if final:
        buttons = (insights, companion)
    else:
        spectate = LinkButton("Spectate", SPECTATE_URL.format(match_id=match.match_id))
        buttons = (spectate, companion, insights)
    return MatchMessage(embed=embed, buttons=buttons)
