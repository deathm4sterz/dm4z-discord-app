from __future__ import annotations

from datetime import datetime

import discord

from dm4z_bot.games.base import ProfileSnapshot
from dm4z_bot.games.cs2.models import Cs2Profile, Cs2RecentMatch
from dm4z_bot.games.cs2.parse import PROFILE_URL
from dm4z_bot.games.text import safe_text

LEETIFY_LOGO = "https://leetify.com/assets/images/meta/logo.png"
LEETIFY_PINK = 0xF84982

NOT_AVAILABLE = "N/A"


def _fmt(value: float | None, decimals: int = 1) -> str:
    return NOT_AVAILABLE if value is None else f"{value:.{decimals}f}"


def _signed(value: float | None) -> str:
    return NOT_AVAILABLE if value is None else f"{value:+.2f}"


def _percent(value: float | None) -> str:
    return "?" if value is None else str(round(value))


def _overall_rating(detail: Cs2Profile) -> float | None:
    """Leetify rating: the mean of the CT-side and T-side ratings that are known."""
    sides = [value for key in ("ct_leetify", "t_leetify") if (value := detail.rating.get(key)) is not None]
    return sum(sides) / len(sides) if sides else None


def _peak_label(detail: Cs2Profile) -> str:
    if detail.premier is not None:
        return f"🔷 {detail.premier:,}"
    if detail.faceit_elo is not None:
        return f"⚡ {detail.faceit_elo}"
    if detail.leetify_rank is not None:
        return f"~{abs(detail.leetify_rank):.2f} (Leetify)"
    return NOT_AVAILABLE


def _last_match_line(match: Cs2RecentMatch | None) -> str | None:
    if match is None:
        return None
    score = f" {match.score[0]}-{match.score[1]}" if match.score else ""
    when = f" (<t:{int(match.finished_at.timestamp())}:D>)" if match.finished_at else ""
    return f"Last match: **{safe_text(match.map_name)}** — {safe_text(match.outcome.capitalize())}{score}{when}"


def render_profile(snapshot: ProfileSnapshot, fetched_at: datetime) -> list[discord.Embed]:
    detail: Cs2Profile = snapshot.detail
    rating = detail.rating
    stats = detail.stats

    matches = detail.total_matches
    ban_share = detail.ban_count / matches * 100 if matches > 0 else 0.0
    traded_deaths = stats.get("traded_deaths_success_percentage")
    trade_kills = stats.get("trade_kills_success_percentage")
    trade_ratio = _fmt(trade_kills / traded_deaths, 2) if trade_kills is not None and traded_deaths else NOT_AVAILABLE
    opening_duels = (
        f"{_percent(stats.get('ct_opening_duel_success_percentage'))}% / "
        f"{_percent(stats.get('t_opening_duel_success_percentage'))}%"
    )
    he_damage = f"{_fmt(stats.get('he_foes_damage_avg'))} / {_fmt(stats.get('he_friends_damage_avg'))}"
    reaction = stats.get("reaction_time_ms")

    embed = discord.Embed(description=_last_match_line(detail.last_match), color=LEETIFY_PINK)
    embed.set_author(
        name=snapshot.name, icon_url=LEETIFY_LOGO, url=PROFILE_URL.format(steam64_id=snapshot.account_id)
    )

    fields = (
        (":chart_with_upwards_trend: RATING", _signed(_overall_rating(detail))),
        (":mountain_snow: PEAK RATING", _peak_label(detail)),
        (":trophy: WINRATE", opening_duels),
        (":dart: AIM", _fmt(rating.get("aim"))),
        (":round_pushpin: POSITIONING", _fmt(rating.get("positioning"))),
        (":triangular_ruler: PREAIM", f"{_fmt(stats.get('preaim'), 2)}°"),
        (":crossed_swords: OPENING", _signed(rating.get("opening"))),
        (":ice_cube: CLUTCH", _signed(rating.get("clutch"))),
        (":skull: KD", trade_ratio),
        (":bomb: UTILITY", _fmt(rating.get("utility"))),
        (":tada: PARTY", _fmt(stats.get("flashbang_hit_foe_per_flashbang"), 2)),
        (":boom: AVG HE DMG", he_damage),
        (":video_game: MATCHES", f"__{matches}__ / {ban_share:.1f}%"),
        (":zap: TIME TO DMG", NOT_AVAILABLE if reaction is None else f"{round(reaction)}ms"),
        (":no_entry_sign: BANNED MATES", f"{ban_share:.2f}%"),
    )
    for name, value in fields:
        embed.add_field(name=name, value=value, inline=True)

    embed.set_footer(text=f"Steam64: {snapshot.account_id}")
    embed.timestamp = fetched_at
    return [embed]
