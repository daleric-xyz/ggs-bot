"""Clan-specific settings, read once at startup from data/clan.json (see clan.example.json).

Everything is optional: without the file the bot still runs, with a generic name and no rank or role lists.
"""
import json
import logging
from pathlib import Path

log = logging.getLogger("ggs-bot")

CLAN_FILE = Path("data/clan.json")
LOGO_PATH = Path("assets/clan_logo.png")


def _load(path: Path = CLAN_FILE) -> dict:
    if not path.exists():
        log.warning("%s not found — using generic clan settings. Copy clan.example.json to set it up.", path)
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


_data = _load()

NAME            = _data.get("name", "OSRS")
FULL_NAME       = _data.get("full_name", NAME)
WOM_MEMBER_ROLE = _data.get("wom_member_role", "member")

STAFF_RANKS   = _data.get("staff_ranks", [])
RANKS         = sorted(_data.get("ranks", []), key=lambda r: r["days"])   # earned by time in the clan
SPECIAL_RANKS = _data.get("special_ranks", [])                            # given by hand
OTHER_RANKS   = _data.get("other_ranks", [])

ROLE_PICKERS = _data.get("role_pickers", {})   # "general" and "raider"
LFG_NOTIFY   = _data.get("lfg_notify", {})     # activity name -> [{label, role_id}]
RULES        = _data.get("rules", [])
CONSEQUENCES = _data.get("consequences", [])
