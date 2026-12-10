from __future__ import annotations

import re
from collections.abc import Iterable

FIELD_VALUE_LIMIT = 1024  # Discord's limit for one embed field value

# Discord shows any of these literally when a backslash comes first.
_MARKDOWN = re.compile(r"([\\*_~`|\[\]()<>#])")
# Controls that change the direction of the text after them.
_DIRECTION_CONTROLS = re.compile("[‪-‮⁦-⁩]")
_ZERO_WIDTH_SPACE = "​"
_MORE = "…"


def safe_text(text: object, *, limit: int = 64) -> str:
    """Make a name from a game API safe to show in a message or embed.

    Player names are chosen by players. This removes line breaks, escapes
    markdown, link and mention syntax, stops web addresses from becoming
    clickable and keeps the text from pinging anyone.
    """
    cleaned = _DIRECTION_CONTROLS.sub("", str(text))
    cleaned = " ".join(cleaned.split())[:limit]
    cleaned = _MARKDOWN.sub(r"\\\1", cleaned)
    cleaned = cleaned.replace("://", f":/{_ZERO_WIDTH_SPACE}/")
    return cleaned.replace("@", f"@{_ZERO_WIDTH_SPACE}")


def fit_lines(lines: Iterable[str], limit: int = FIELD_VALUE_LIMIT) -> str:
    """Join lines into one embed field value, dropping the last ones if they do not fit.

    Discord rejects the whole message when a field value is longer than 1024
    characters, so a long team list ends in "…" instead.
    """
    kept: list[str] = []
    used = 0
    for line in lines:
        needed = len(line) + 1  # the line and its line break
        if used + needed > limit - len(_MORE):
            kept.append(_MORE)
            break
        kept.append(line)
        used += needed
    return "\n".join(kept)


def flag_emoji(country_code: str | None) -> str:
    """Turn a two-letter country code into its flag emoji, or an empty string."""
    if not country_code or len(country_code) != 2 or not country_code.isascii() or not country_code.isalpha():
        return ""
    return "".join(chr(0x1F1E6 + ord(letter) - ord("a")) for letter in country_code.lower())
