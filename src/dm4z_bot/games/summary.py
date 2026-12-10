from __future__ import annotations

from collections.abc import Iterable

from dm4z_bot.games.base import Mode, ModeRating, ProfileSnapshot


def _rating_line(mode: Mode, rating: ModeRating) -> str:
    parts = [f"**{mode.name}:** {rating.rating if rating.rating is not None else 'unrated'}"]
    if rating.peak is not None:
        parts.append(f"peak {rating.peak}")
    if rating.wins is not None and rating.losses is not None:
        parts.append(f"{rating.wins} W / {rating.losses} L")
    elif rating.games is not None:
        parts.append(f"{rating.games} games")
    return " · ".join(parts)


def profile_summary(snapshot: ProfileSnapshot, modes: Iterable[Mode]) -> tuple[str, ...]:
    """A few lines that describe a player in any game: ratings per ladder, then the last match.

    Used on the "Is this you?" card and on request cards, where a moderator needs
    enough to recognise the account without the full profile card.
    """
    lines = [
        _rating_line(mode, rating)
        for mode in modes
        if (rating := snapshot.rating_for(mode.key)) is not None and (rating.rating is not None or rating.games)
    ]
    if not lines:
        lines.append("No ranked games on record.")
    if snapshot.last_played_at is not None:
        lines.append(f"Last match <t:{int(snapshot.last_played_at.timestamp())}:R>")
    return tuple(lines)
