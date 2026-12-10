"""Embeds for the bot's own screens. Pure functions: data in, embed out."""
from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime

import discord

from dm4z_bot.core.models import LinkStatus
from dm4z_bot.core.policy import account_created_at
from dm4z_bot.games.base import GameAdapter, ProfileSnapshot
from dm4z_bot.games.summary import profile_summary
from dm4z_bot.games.text import fit_lines, safe_text
from dm4z_bot.services.health import FeedState
from dm4z_bot.services.linking import AccountRow
from dm4z_bot.services.messenger import DecisionNotice, RequestCard
from dm4z_bot.services.request_cards import MAX_REASON_LENGTH
from dm4z_bot.services.settings import MATCH_FILTER_LABELS, MATCH_POST_LABELS, GameStatus, Overview, Status

COLOR_PENDING = 0xF1C40F
COLOR_APPROVED = 0x2ECC71
COLOR_DENIED = 0xE74C3C
COLOR_NEUTRAL = 0x5865F2
COLOR_INACTIVE = 0x95A5A6


def _stamp(moment: datetime, style: str = "R") -> str:
    return f"<t:{int(moment.timestamp())}:{style}>"


def _player_link(name: str, url: str) -> str:
    shown = safe_text(name)
    return f"[{shown}]({url})" if url else shown


# -- link requests ------------------------------------------------------------------


def request_card(card: RequestCard, *, joined_at: datetime | None = None) -> discord.Embed:
    """The card moderators see for a link request, in whatever state the request is."""
    if card.withdrawn is not None:
        title, color = "Link request withdrawn", COLOR_INACTIVE
    elif card.status is LinkStatus.ACTIVE:
        title, color = "Link request approved", COLOR_APPROVED
    elif card.status is LinkStatus.DENIED:
        title, color = "Link request denied", COLOR_DENIED
    else:
        title, color = "Link request", COLOR_PENDING

    member = [f"<@{card.user_id}>", f"Discord account created {_stamp(account_created_at(card.user_id))}"]
    if joined_at is not None:
        member.append(f"Joined this server {_stamp(joined_at)}")

    embed = discord.Embed(title=f"{title}: {card.game_name}", color=color)
    embed.add_field(name="Member", value="\n".join(member), inline=True)
    embed.add_field(
        name="Game account",
        value="\n".join([f"**{_player_link(card.player_name, card.profile_url)}**", f"ID `{card.account_id}`"]),
        inline=True,
    )
    if card.summary:
        embed.add_field(name="Profile", value="\n".join(card.summary), inline=False)
    embed.add_field(name="Match posts", value="Wanted" if card.wants_match_posts else "Not wanted", inline=True)
    embed.add_field(name="Requested", value=_stamp(card.requested_at), inline=True)
    if card.warnings:
        warnings = "\n".join(f"⚠️ {line}" for line in card.warnings)
        embed.add_field(name="Check before approving", value=warnings, inline=False)

    if card.withdrawn is not None:
        embed.add_field(name="Outcome", value=card.withdrawn, inline=False)
    elif card.status is not LinkStatus.PENDING:
        verb = "Approved" if card.status is LinkStatus.ACTIVE else "Denied"
        who = f" by <@{card.reviewed_by}>" if card.reviewed_by is not None else ""
        when = f" {_stamp(card.reviewed_at)}" if card.reviewed_at is not None else ""
        lines = [f"{verb}{who}{when}"]
        if card.deny_reason:
            lines.append(f"Reason: {safe_text(card.deny_reason, limit=MAX_REASON_LENGTH)}")
        embed.add_field(name="Outcome", value="\n".join(lines), inline=False)
    return embed


def decision_message(notice: DecisionNotice, guild_name: str) -> str:
    """The private message a member gets about a moderator's decision."""
    account = f"**{safe_text(notice.player_name)}** ({notice.game_name})"
    server = f"**{safe_text(guild_name)}**"
    if notice.approved:
        return f"✅ Your link to {account} was approved in {server}."
    text = f"❌ Your request to link {account} was denied in {server}."
    if notice.reason:
        text += f"\nReason: {safe_text(notice.reason, limit=MAX_REASON_LENGTH)}"
    return text + "\nYou can ask again with `/link` in that server."


# -- linking ------------------------------------------------------------------------


def confirm_card(adapter: GameAdapter, snapshot: ProfileSnapshot) -> discord.Embed:
    """The "Is this you?" card shown before a link is saved."""
    embed = discord.Embed(
        title=f"Is this you? ({adapter.name})",
        description="\n".join(
            [
                f"**{_player_link(snapshot.name, adapter.profile_url(snapshot.account_id))}**",
                f"{adapter.id_label} `{snapshot.account_id}`",
                "",
                *profile_summary(snapshot, adapter.modes),
            ]
        ),
        color=COLOR_NEUTRAL,
    )
    embed.set_footer(text="Only link an account that is yours. Moderators may check.")
    return embed


def _status_line(row: AccountRow) -> str:
    here = row.here
    if here is None:
        return "Not used in this server"
    if here.status is LinkStatus.ACTIVE:
        return "Active"
    if here.status is LinkStatus.PENDING:
        return f"Waiting for a moderator since {_stamp(here.requested_at)}"
    reason = f": {safe_text(here.deny_reason, limit=MAX_REASON_LENGTH)}" if here.deny_reason else ""
    return f"Denied{reason}"


def _match_posts_line(row: AccountRow) -> str | None:
    here = row.here
    if here is None or not row.match_posts_offered:
        return None
    if here.match_posts_locked_by is not None:
        return "Match posts: off (switched off by a moderator)"
    return f"Match posts: {'on' if here.match_posts else 'off'}"


def accounts_card(rows: Sequence[AccountRow]) -> discord.Embed:
    """A member's own links, as seen from the server they are in."""
    embed = discord.Embed(title="Your game accounts", color=COLOR_NEUTRAL)
    if not rows:
        embed.description = "You have not linked a game account yet."
        return embed
    for row in rows:
        lines = [
            f"**{_player_link(row.player.name, row.adapter.profile_url(row.player.account_id))}**",
            _status_line(row),
        ]
        match_posts = _match_posts_line(row)
        if match_posts:
            lines.append(match_posts)
        embed.add_field(name=row.adapter.name, value="\n".join(lines), inline=False)
    return embed


def panel_card(game_name: str) -> discord.Embed:
    """The message pinned in a game channel."""
    return discord.Embed(
        title=game_name,
        description=(
            "Link your game account to appear on this server's leaderboard and profile cards.\n\n"
            "**Link account** starts the link. **My accounts** shows and changes what you have linked."
        ),
        color=COLOR_NEUTRAL,
    )


# -- setup --------------------------------------------------------------------------


def setup_home(overview: Overview) -> discord.Embed:
    embed = discord.Embed(title="Setup", color=COLOR_NEUTRAL if not overview.problems else COLOR_PENDING)
    games = [
        f"{'🟢' if row.enabled else '⚪'} **{row.adapter.name}**"
        + (f" in <#{row.settings.channel_id}>" if row.enabled and row.settings and row.settings.channel_id else "")
        for row in overview.games
    ]
    embed.add_field(name="Games", value="\n".join(games) or "This bot has no games configured.", inline=False)
    embed.add_field(name="Moderation", value="\n".join(_moderation_lines(overview)), inline=False)
    if overview.problems:
        embed.add_field(
            name="Needs attention",
            value=fit_lines(f"⚠️ {problem.text}\n-# {problem.hint}" for problem in overview.problems),
            inline=False,
        )
    else:
        embed.add_field(name="Needs attention", value="✅ Nothing. Setup is complete.", inline=False)
    return embed


def _moderation_lines(overview: Overview) -> list[str]:
    guild = overview.guild
    return [
        f"Mod channel: {f'<#{guild.mod_channel_id}>' if guild.mod_channel_id is not None else 'not set'}",
        f"Approver role: {f'<@&{guild.approver_role_id}>' if guild.approver_role_id is not None else 'not set'}",
        f"Link approval: {'required' if guild.approval_required else 'off'}",
    ]


def setup_games(overview: Overview, selected: str | None) -> discord.Embed:
    embed = discord.Embed(title="Setup: Games", color=COLOR_NEUTRAL)
    for row in overview.games:
        if row.enabled and row.settings is not None:
            panel = "posted" if row.settings.panel_message_id is not None else "not posted"
            state = f"On in <#{row.settings.channel_id}> · panel {panel}"
        else:
            state = "Off"
        marker = "▶ " if row.adapter.key == selected else ""
        embed.add_field(name=f"{marker}{row.adapter.name}", value=state, inline=False)
    embed.set_footer(text="Pick a game, then choose its channel to switch it on or move it.")
    return embed


def setup_matches(overview: Overview, selected: str | None) -> discord.Embed:
    embed = discord.Embed(
        title="Setup: Match posts",
        description=(
            "A match is posted in the game's channel when it starts, and the post is updated with the result "
            "when it ends.\nMembers switch their own match posts on or off in `/accounts`."
        ),
        color=COLOR_NEUTRAL,
    )
    rows = [row for row in overview.games if row.adapter.matches is not None]
    for row in rows:
        if row.enabled and row.settings is not None:
            state = (
                f"Match posts: {MATCH_POST_LABELS[row.settings.match_posts]}\n"
                f"Which matches: {MATCH_FILTER_LABELS[row.settings.match_filter]}"
            )
        else:
            state = "The game is off here. Switch it on under Games first."
        marker = "▶ " if row.adapter.key == selected else ""
        embed.add_field(name=f"{marker}{row.adapter.name}", value=state, inline=False)
    if not rows:
        embed.add_field(name="No game to set up", value="None of this bot's games report matches.", inline=False)
    return embed


def setup_moderation(overview: Overview) -> discord.Embed:
    embed = discord.Embed(
        title="Setup: Moderation", description="\n".join(_moderation_lines(overview)), color=COLOR_NEUTRAL
    )
    embed.add_field(
        name="Who can approve",
        value=(
            "Members with Manage Roles or Manage Server, and members with the approver role.\n"
            "A role without Manage Roles also needs `/requests` and `/links` allowed under "
            "Server Settings → Integrations, because Discord decides who sees those commands."
        ),
        inline=False,
    )
    return embed


def setup_status(status: Status) -> discord.Embed:
    embed = discord.Embed(title="Setup: Status", color=COLOR_NEUTRAL)
    links = f"{status.active_links} active\n{status.pending_requests} waiting"
    embed.add_field(name="Links", value=links, inline=False)
    embed.add_field(name="Matches in progress", value=str(status.live_matches), inline=False)
    for game in status.games:
        refreshed = _stamp(game.last_refresh) if game.last_refresh is not None else "not since the bot started"
        lines = [
            f"Last stats refresh: {refreshed}",
            f"Data source failures in the last hour: {game.failures_last_hour}",
        ]
        if game.has_feed:
            lines.append(f"Match feed: {_feed_line(game)}")
        embed.add_field(name=game.adapter.name, value="\n".join(lines), inline=False)
    return embed


def _feed_line(game: GameStatus) -> str:
    if game.feed is None:
        return "starting"
    if game.feed.state is FeedState.UP:
        return f"connected since {_stamp(game.feed.since)}"
    if game.feed.state is FeedState.DOWN:
        return f"⚠️ down since {_stamp(game.feed.since)}"
    if game.feed.state is FeedState.IDLE:
        return "idle, nobody has match posts on"
    return "connecting"
