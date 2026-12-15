"""Follow WOM name changes so points and RSN links move with the player."""

import logging
from datetime import datetime

from bot.utils.rsn import rsn_key

log = logging.getLogger("ggs-bot")


def _ts(iso: str) -> int:
    return int(datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp())


async def apply_name_changes(db, guild_id: int, changes: list[dict], current_names: set[str]) -> list[str]:
    """Apply approved WOM name changes, oldest first. Returns a line per change that moved anything.

    Only points and links that existed before the rename move: if someone else later took the
    old name, what they've earned since stays theirs.
    """
    lines = []
    for change in sorted(changes, key=lambda c: c["resolvedAt"] or c["createdAt"]):
        old, new = change["oldName"], change["newName"]
        when = _ts(change["resolvedAt"] or change["createdAt"])
        if change.get("status") != "approved" or rsn_key(old) == rsn_key(new):
            continue

        async with db.execute(
            "SELECT id, rsn, points FROM point_awards WHERE guild_id = ? AND awarded_at <= ?", (guild_id, when)
        ) as cur:
            awards = [(i, p) for i, rsn, p in await cur.fetchall() if rsn_key(rsn) == rsn_key(old)]
        await db.executemany("UPDATE point_awards SET rsn = ? WHERE id = ?", [(new, i) for i, _ in awards])

        moved_link = False
        if rsn_key(old) not in current_names:
            async with db.execute(
                "SELECT user_id, rsn FROM rsn_links WHERE guild_id = ? AND linked_at <= ?", (guild_id, when)
            ) as cur:
                user = next((u for u, rsn in await cur.fetchall() if rsn_key(rsn) == rsn_key(old)), None)
            async with db.execute(
                "SELECT 1 FROM rsn_links WHERE guild_id = ? AND rsn_key = ?", (guild_id, rsn_key(new))
            ) as cur:
                taken = await cur.fetchone()
            if user and not taken:
                await db.execute(
                    "UPDATE rsn_links SET rsn = ?, rsn_key = ? WHERE guild_id = ? AND user_id = ?",
                    (new, rsn_key(new), guild_id, user),
                )
                moved_link = True

        if awards or moved_link:
            parts = [f"{sum(p for _, p in awards)} pts"] if awards else []
            parts += ["Discord link"] if moved_link else []
            lines.append(f"**{old}** → **{new}** ({', '.join(parts)})")
            log.info("Name change %s -> %s: %d award(s), link %s", old, new, len(awards), moved_link)
    await db.commit()
    return lines
