"""Made-up Leetify and Steam answers, shaped like the real ones."""
from __future__ import annotations

from typing import Any

STEAM64_ID = "76561190000000001"  # not a real account: real IDs start at 76561197960265728


def recent_match(**overrides: Any) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "finished_at": "2026-11-09T13:11:26.000Z",
        "outcome": "win",
        "map_name": "de_dust2",
        "score": [13, 9],
    }
    entry.update(overrides)
    return entry


def profile(**overrides: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "name": "tallpine",
        "steam64_id": STEAM64_ID,
        "total_matches": 400,
        "winrate": 0.52,
        "bans": [],
        "ranks": {"leetify": -1.25, "premier": 15250, "faceit_elo": 1840},
        "rating": {
            "aim": 61.42,
            "positioning": 48.06,
            "utility": 55.5,
            "clutch": 0.0755,
            "opening": -0.0839,
            "ct_leetify": 0.02,
            "t_leetify": -0.04,
        },
        "stats": {
            "ct_opening_duel_success_percentage": 51.6,
            "t_opening_duel_success_percentage": 44.4,
            "flashbang_hit_foe_per_flashbang": 0.6655,
            "he_foes_damage_avg": 7.959,
            "he_friends_damage_avg": 0.4223,
            "traded_deaths_success_percentage": 40.0,
            "trade_kills_success_percentage": 50.0,
            "preaim": 16.6821,
            "reaction_time_ms": 635.6,
        },
        "recent_matches": [recent_match()],
    }
    data.update(overrides)
    return data


def steam_profile_xml(steam64_id: str = STEAM64_ID) -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><profile>'
        f"<steamID64>{steam64_id}</steamID64><steamID><![CDATA[tallpine]]></steamID>"
        "</profile>"
    )


STEAM_PROFILE_MISSING_XML = (
    '<?xml version="1.0" encoding="utf-8"?><response><error>'
    "<![CDATA[The specified profile could not be found.]]></error></response>"
)
