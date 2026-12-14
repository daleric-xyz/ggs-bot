"""RSN ↔ Discord member linking helpers."""
import re

import discord

_SPLIT_RE = re.compile(r"[|/\\,()\[\]&•·]+")


def rsn_key(rsn: str) -> str:
    """Normalise an RSN the way OSRS does — case-insensitive, with space/_/- interchangeable."""
    return re.sub(r"[\s_\-]+", " ", rsn.replace(" ", " ")).strip().lower()


def valid_rsn(rsn: str) -> bool:
    return bool(re.fullmatch(r"[A-Za-z0-9 _\-]{1,12}", rsn.strip()))


def member_name(guild: discord.Guild, user_id: int) -> str:
    """Plain display name — mentions in embeds show as raw IDs when the viewer's client hasn't cached the member."""
    member = guild.get_member(user_id)
    return discord.utils.escape_markdown(member.display_name) if member else "someone who has left the server"


async def get_link(db, guild_id: int, user_id: int) -> str | None:
    async with db.execute(
        "SELECT rsn FROM rsn_links WHERE guild_id = ? AND user_id = ?", (guild_id, user_id)
    ) as cur:
        row = await cur.fetchone()
    return row[0] if row else None


async def get_links(db, guild_id: int) -> dict[str, int]:
    """Return {rsn_key: user_id} for every linked member."""
    async with db.execute("SELECT rsn_key, user_id FROM rsn_links WHERE guild_id = ?", (guild_id,)) as cur:
        return {key: uid for key, uid in await cur.fetchall()}


async def set_link(
    db, guild_id: int, user_id: int, rsn: str, source: str, *, override: bool = False
) -> int | None:
    """Link a member to an RSN, replacing their previous link.

    Returns None on success, or the user ID already holding that RSN. override=True
    (staff only) moves the RSN to this member instead.
    """
    rsn, key = rsn.strip(), rsn_key(rsn)
    async with db.execute(
        "SELECT user_id FROM rsn_links WHERE guild_id = ? AND rsn_key = ?", (guild_id, key)
    ) as cur:
        row = await cur.fetchone()
    if row and row[0] != user_id:
        if not override:
            return row[0]
        await db.execute("DELETE FROM rsn_links WHERE guild_id = ? AND rsn_key = ?", (guild_id, key))
    await db.execute(
        """
        INSERT INTO rsn_links (guild_id, user_id, rsn, rsn_key, source) VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(guild_id, user_id) DO UPDATE SET
            rsn = excluded.rsn, rsn_key = excluded.rsn_key,
            source = excluded.source, linked_at = unixepoch()
        """,
        (guild_id, user_id, rsn, key, source),
    )
    await db.commit()
    return None


async def auto_link(db, guild: discord.Guild, memberships: list[dict]) -> int:
    """Link unlinked members whose approved application or server nickname matches a WOM group member."""
    wom   = {rsn_key(m["player"]["displayName"]): m["player"]["displayName"] for m in memberships}
    links = await get_links(db, guild.id)
    linked_users, added = set(links.values()), 0

    async with db.execute(
        "SELECT user_id, rs_username FROM applications WHERE guild_id = ? AND status = 'approved' ORDER BY id DESC",
        (guild.id,),
    ) as cur:
        applied = await cur.fetchall()

    candidates = [(uid, [rsn or ""], "application") for uid, rsn in applied if guild.get_member(uid)]
    for m in guild.members:
        if not m.bot:
            candidates.append((m.id, [m.display_name, *_SPLIT_RE.split(m.display_name)], "nickname"))

    for uid, names, source in candidates:
        if uid in linked_users:
            continue
        key = next((k for k in map(rsn_key, names) if k in wom and k not in links), None)
        if key and await set_link(db, guild.id, uid, wom[key], source) is None:
            links[key] = uid
            linked_users.add(uid)
            added += 1
    return added
