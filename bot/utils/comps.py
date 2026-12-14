"""The three kinds of weekly competition, and everything that differs between them."""
import json
from pathlib import Path
from typing import NamedTuple


def _load(name: str) -> list[dict]:
    return json.loads(Path(f"data/{name}.json").read_text())


BOSSES: list[dict]     = _load("bosses")
SKILLS: list[dict]     = _load("skills")
ACTIVITIES: list[dict] = _load("activities")


class CompType(NamedTuple):
    label: str
    short: str
    icon: str
    noun: str        # also the competition_pool pool_type
    items: list[dict]


COMP_TYPES: dict[str, CompType] = {
    "botw": CompType("Boss of the Week",     "BotW", "🗡️", "boss",     BOSSES),
    "sotw": CompType("Skill of the Week",    "SotW", "⚔️", "skill",    SKILLS),
    "aotw": CompType("Activity of the Week", "AotW", "📜", "activity", ACTIVITIES),
}

ITEMS     = {key: {i["name"]: i for i in t.items} for key, t in COMP_TYPES.items()}
BY_METRIC = {i["wom_metric"]: (key, i) for key, t in COMP_TYPES.items() for i in t.items}

# For "event_type IN (…)" — the values are fixed constants, never user input
COMP_TYPES_SQL = ", ".join(f"'{key}'" for key in COMP_TYPES)

RAID_METRICS = {
    "chambers_of_xeric", "chambers_of_xeric_challenge_mode",
    "theatre_of_blood", "theatre_of_blood_hard_mode",
    "tombs_of_amascut", "tombs_of_amascut_expert",
    "the_fractured_archive",
}


def get_item(comp_type: str | None, name: str | None) -> dict | None:
    return ITEMS.get(comp_type or "", {}).get(name)


def unit(comp_type: str, item: dict | None = None) -> str:
    """Short unit for standings: '48 kc', '120,000 xp', '12 clues'."""
    return (item or {}).get("unit") or {"botw": "kc", "sotw": "xp"}.get(comp_type, "")


def goal(comp_type: str, item: dict) -> str:
    """Completes the sentence 'Compete to …'."""
    if item.get("goal"):
        return item["goal"]
    return f"get the most {item['name']} {'XP' if comp_type == 'sotw' else 'kills'}"


def min_gain(comp_type: str, item: dict) -> int:
    """What someone must gain to qualify for leaderboard points."""
    if "min_gain" in item:
        return item["min_gain"]
    if comp_type == "sotw":
        return 100_000
    return 10 if item.get("wom_metric") in RAID_METRICS else 30
