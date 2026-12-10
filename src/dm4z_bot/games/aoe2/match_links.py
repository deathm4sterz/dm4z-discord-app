"""Links for an AoE2 match that someone names by its ID, used by `/match_info` and the `aoe2de` link reply."""
from __future__ import annotations

import re

from dm4z_bot.games.aoe2.render import INSIGHTS_MATCH_URL, SPECTATE_URL
from dm4z_bot.games.base import LinkButton

LOBBY_URL = "https://httpbin.org/redirect-to?url=aoe2de://0/{match_id}"

_MATCH_ID = re.compile(r"\b\d{9}\b")


def extract_match_id(text: str) -> str | None:
    """The first nine-digit number in a lobby link, an aoe2insights link or plain text."""
    found = _MATCH_ID.search(text)
    return found.group(0) if found else None


def match_links_text(match_id: str) -> str:
    return f"Extracted Match ID: **{match_id}**"


def match_links(match_id: str) -> tuple[LinkButton, ...]:
    return (
        LinkButton("Join lobby in game", LOBBY_URL.format(match_id=match_id)),
        LinkButton("Spectate match by clicking here", SPECTATE_URL.format(match_id=match_id)),
        LinkButton("Post-match analysis (on aoe2insights)", INSIGHTS_MATCH_URL.format(match_id=match_id)),
    )
