"""Clan points leaderboard — auto-awarded for weekly competitions, manually for special events."""
import logging
from datetime import datetime, timezone

import discord
from discord import app_commands
from discord.ext import commands

from bot.utils.checks import is_mod
from bot.utils.embeds import GOLD, error, success

log = logging.getLogger("ggs-bot")

WEEKLY_POINTS  = {1: 10, 2: 6, 3: 3}
SPECIAL_POINTS = {1: 25, 2: 15, 3: 8, 0: 3}  # 0 = participation


# ── Container builders ────────────────────────────────────────────────────────

def _info_container() -> discord.ui.LayoutView:
    view = discord.ui.LayoutView(timeout=None)
    view.add_item(discord.ui.Container(
        discord.ui.TextDisplay(
            "## 🏆 How Points Are Earned\n\n"
            "**⚔️ Weekly BotW / SotW**\n"
            "🥇 1st — **10 pts**  ·  🥈 2nd — **6 pts**  ·  🥉 3rd — **3 pts**\n\n"
            "**🎯 Special Events** *(Bingo, Tile Race, Pub Quiz, Hide & Seek, etc.)*\n"
            "🥇 1st — **25 pts**  ·  🥈 2nd — **15 pts**  ·  🥉 3rd — **8 pts**  ·  Participated — **3 pts**"
        ),
        accent_colour=GOLD,
    ))
    return view


def _leaderboard_container(rows: list[tuple]) -> discord.ui.LayoutView:
    """rows: list of (rsn, total_points, wins) ordered by points desc."""
    medals = ["🥇", "🥈", "🥉"]

    if not rows:
        body = "_No points awarded yet._"
    else:
        lines = []
        for i, (rsn, total_points, wins) in enumerate(rows):
            medal    = medals[i] if i < 3 else f"`{i + 1}.`"
            win_text = f"{wins} win{'s' if wins != 1 else ''}"
            lines.append(f"{medal} **{rsn}** — {total_points} pts · {win_text}")
        body = "\n".join(lines)

    now = datetime.now(timezone.utc)
    view = discord.ui.LayoutView(timeout=None)
    view.add_item(discord.ui.Container(
        discord.ui.TextDisplay(f"## 🏅 GGs Clan Leaderboard\n\n{body}"),
        discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
        discord.ui.TextDisplay(f"-# Last updated {discord.utils.format_dt(now, 'R')}"),
        accent_colour=GOLD,
    ))
    return view


# ── DB helpers ────────────────────────────────────────────────────────────────

async def _get_leaderboard(db, guild_id: int) -> list[tuple]:
    async with db.execute(
        """
        SELECT rsn,
               SUM(points)                                      AS total_points,
               SUM(CASE WHEN placement = 1 THEN 1 ELSE 0 END)  AS wins
        FROM point_awards
        WHERE guild_id = ?
        GROUP BY rsn
        ORDER BY total_points DESC, wins DESC
        """,
        (guild_id,),
    ) as cur:
        return await cur.fetchall()


async def _award_points(
    db,
    guild_id:   int,
    rsn:        str,
    event_name: str,
    event_type: str,
    placement:  int | None,
    points:     int,
    awarded_by: int | None,
) -> None:
    await db.execute(
        """
        INSERT INTO point_awards
            (guild_id, rsn, event_name, event_type, placement, points, awarded_by)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (guild_id, rsn, event_name, event_type, placement, points, awarded_by),
    )
    await db.commit()
    place_label = {1: "1st", 2: "2nd", 3: "3rd"}.get(placement, "participation")
    log.info("Points: +%d to %s (%s, %s) — %s", points, rsn, event_type, place_label, event_name)


async def _refresh_leaderboard(bot: commands.Bot, guild: discord.Guild) -> None:
    db = bot.db
    async with db.execute(
        """
        SELECT leaderboard_channel_id, leaderboard_info_message_id, leaderboard_message_id
        FROM guild_config WHERE guild_id = ?
        """,
        (guild.id,),
    ) as cur:
        row = await cur.fetchone()

    if not row or not row[0]:
        return

    ch_id, info_msg_id, lb_msg_id = row
    channel = guild.get_channel(ch_id)
    if not channel:
        return

    rows = await _get_leaderboard(db, guild.id)

    # Post info container once; never delete it so it stays pinned at top
    if not info_msg_id:
        try:
            info_msg    = await channel.send(view=_info_container())
            info_msg_id = info_msg.id
        except Exception as e:
            log.error("Failed to post leaderboard info container: %s", e)

    # Delete old leaderboard message and repost so it floats to the bottom
    if lb_msg_id:
        try:
            await (await channel.fetch_message(lb_msg_id)).delete()
        except (discord.NotFound, discord.HTTPException):
            pass

    try:
        lb_msg    = await channel.send(view=_leaderboard_container(rows))
        lb_msg_id = lb_msg.id
    except Exception as e:
        log.error("Failed to post leaderboard: %s", e)
        return

    await db.execute(
        """
        INSERT INTO guild_config (guild_id, leaderboard_info_message_id, leaderboard_message_id)
        VALUES (?, ?, ?)
        ON CONFLICT(guild_id) DO UPDATE SET
            leaderboard_info_message_id = excluded.leaderboard_info_message_id,
            leaderboard_message_id      = excluded.leaderboard_message_id
        """,
        (guild.id, info_msg_id, lb_msg_id),
    )
    await db.commit()


# ── Award modal & parsing ─────────────────────────────────────────────────────

def _parse_placements(text: str) -> list[tuple[int | None, str]]:
    """Parse placement lines into (placement, rsn) pairs.

    Accepted formats:
        1:RSN   2:RSN   3:RSN   p:RSN
        1st:RSN 2nd:RSN 3rd:RSN part:RSN
    """
    results = []
    for line in text.strip().splitlines():
        line = line.strip()
        if not line or ":" not in line:
            continue
        prefix, _, rsn = line.partition(":")
        rsn    = rsn.strip()
        prefix = prefix.strip().lower()
        if not rsn:
            continue
        if prefix in ("1", "1st"):
            results.append((1, rsn))
        elif prefix in ("2", "2nd"):
            results.append((2, rsn))
        elif prefix in ("3", "3rd"):
            results.append((3, rsn))
        elif prefix in ("p", "part", "participated", "participation"):
            results.append((None, rsn))
    return results


def _parse_custom(text: str) -> list[tuple[str, int]]:
    """Parse custom entries: RSN:points (one per line)."""
    results = []
    for line in text.strip().splitlines():
        line = line.strip()
        if not line or ":" not in line:
            continue
        rsn, _, pts_str = line.rpartition(":")
        rsn = rsn.strip()
        try:
            pts = int(pts_str.strip())
        except ValueError:
            continue
        if rsn and pts > 0:
            results.append((rsn, pts))
    return results


class AwardModal(discord.ui.Modal, title="Award Points"):
    def __init__(self, event_type: str):
        super().__init__()
        self.event_type = event_type

        self.event_name_input = discord.ui.TextInput(
            label="Event Name",
            placeholder="Boss of the Week — Abyssal Sire",
            max_length=100,
        )
        if event_type == "custom":
            self.placements_input = discord.ui.TextInput(
                label="Players & Points  (one per line)",
                style=discord.TextStyle.paragraph,
                placeholder="4s7:50\nZezima:30\nWoox:15",
                max_length=500,
            )
        else:
            self.placements_input = discord.ui.TextInput(
                label="Placements  (one per line)",
                style=discord.TextStyle.paragraph,
                placeholder="1:RSN1\n2:RSN2\n3:RSN3\np:RSN4",
                max_length=500,
            )
        self.add_item(self.event_name_input)
        self.add_item(self.placements_input)

    async def on_submit(self, interaction: discord.Interaction):
        etype      = self.event_type
        event_name = self.event_name_input.value.strip()
        db         = interaction.client.db
        awarded: list[str] = []

        if etype == "custom":
            entries = _parse_custom(self.placements_input.value)
            if not entries:
                await interaction.response.send_message(
                    embed=error("No valid entries found. Use format `RSN:points` per line."),
                    ephemeral=True,
                )
                return
            for rsn, pts in entries:
                await _award_points(db, interaction.guild_id, rsn, event_name, "custom", None, pts, interaction.user.id)
                awarded.append(f"**{rsn}** — {pts} pts")
        else:
            point_table = WEEKLY_POINTS if etype == "weekly" else SPECIAL_POINTS
            entries     = _parse_placements(self.placements_input.value)
            if not entries:
                await interaction.response.send_message(
                    embed=error("No valid entries found. Use format `1:RSN`, `2:RSN`, `p:RSN`."),
                    ephemeral=True,
                )
                return
            for placement, rsn in entries:
                if placement is None and etype == "weekly":
                    continue
                pts = point_table.get(placement if placement is not None else 0)
                if pts is None:
                    continue
                await _award_points(db, interaction.guild_id, rsn, event_name, etype, placement, pts, interaction.user.id)
                label = {1: "🥇", 2: "🥈", 3: "🥉"}.get(placement, "Participated")
                awarded.append(f"{label} **{rsn}** — {pts} pts")

        if not awarded:
            await interaction.response.send_message(embed=error("No points awarded."), ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True)
        await _refresh_leaderboard(interaction.client, interaction.guild)
        await interaction.followup.send(
            embed=success(f"Points awarded for **{event_name}**:\n" + "\n".join(awarded)),
            ephemeral=True,
        )


# ── Cog ───────────────────────────────────────────────────────────────────────

class Leaderboard(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    points = app_commands.Group(name="points", description="Manage clan points")

    @points.command(name="award", description="Award points for an event")
    @app_commands.describe(event_type="Weekly BotW/SotW, Special Event with preset tiers, or Custom (set points per player manually)")
    @app_commands.choices(event_type=[
        app_commands.Choice(name="weekly  — BotW / SotW  (🥇10  🥈6  🥉3 pts)", value="weekly"),
        app_commands.Choice(name="special — Bingo, Tile Race, etc.  (🥇25  🥈15  🥉8  participated 3 pts)", value="special"),
        app_commands.Choice(name="custom  — set points per player manually  (RSN:points)", value="custom"),
    ])
    @is_mod()
    async def award(self, interaction: discord.Interaction, event_type: str):
        await interaction.response.send_modal(AwardModal(event_type))

    @points.command(name="remove", description="Remove a points entry by award ID")
    @app_commands.describe(award_id="Search by RSN or ID to find the entry to remove")
    @is_mod()
    async def remove(self, interaction: discord.Interaction, award_id: int):
        async with interaction.client.db.execute(
            "SELECT rsn, points, event_name FROM point_awards WHERE id = ? AND guild_id = ?",
            (award_id, interaction.guild_id),
        ) as cur:
            row = await cur.fetchone()
        if not row:
            await interaction.response.send_message(
                embed=error(f"Award #{award_id} not found."), ephemeral=True
            )
            return
        rsn, points, event_name = row
        await interaction.client.db.execute("DELETE FROM point_awards WHERE id = ?", (award_id,))
        await interaction.client.db.commit()
        await interaction.response.defer(ephemeral=True)
        await _refresh_leaderboard(interaction.client, interaction.guild)
        await interaction.followup.send(
            embed=success(f"Removed #{award_id}: {points} pts from **{rsn}** ({event_name})."),
            ephemeral=True,
        )

    @remove.autocomplete("award_id")
    async def remove_autocomplete(
        self, interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[int]]:
        async with interaction.client.db.execute(
            """SELECT id, rsn, event_name, points FROM point_awards
               WHERE guild_id = ? ORDER BY awarded_at DESC LIMIT 25""",
            (interaction.guild_id,),
        ) as cur:
            rows = await cur.fetchall()
        choices = []
        for award_id, rsn, event_name, pts in rows:
            if not current or current.lower() in rsn.lower() or current in str(award_id):
                label = f"#{award_id} {rsn} — {event_name[:50]} ({pts} pts)"
                choices.append(app_commands.Choice(name=label[:100], value=award_id))
        return choices[:25]

    @points.command(name="history", description="Show point award history for a player or the whole clan")
    @is_mod()
    async def history(self, interaction: discord.Interaction, rsn: str | None = None):
        if rsn:
            query  = (
                "SELECT id, rsn, event_name, placement, points, awarded_at "
                "FROM point_awards WHERE guild_id = ? AND rsn LIKE ? "
                "ORDER BY awarded_at DESC LIMIT 15"
            )
            params = (interaction.guild_id, f"%{rsn}%")
        else:
            query  = (
                "SELECT id, rsn, event_name, placement, points, awarded_at "
                "FROM point_awards WHERE guild_id = ? ORDER BY awarded_at DESC LIMIT 15"
            )
            params = (interaction.guild_id,)

        async with interaction.client.db.execute(query, params) as cur:
            rows = await cur.fetchall()

        if not rows:
            await interaction.response.send_message(embed=error("No awards found."), ephemeral=True)
            return

        title = f"📋 Awards for {rows[0][1]}" if rsn else "📋 Recent Point Awards"
        embed = discord.Embed(title=title, colour=GOLD)
        for award_id, r, event_name, placement, pts, awarded_at in rows:
            place_label = {1: "🥇", 2: "🥈", 3: "🥉"}.get(placement, "Participated")
            ts = discord.utils.format_dt(datetime.fromtimestamp(awarded_at, tz=timezone.utc), "d")
            embed.add_field(
                name=f"#{award_id} — {r}",
                value=f"{place_label} {pts} pts · {event_name} · {ts}",
                inline=False,
            )
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @history.autocomplete("rsn")
    async def history_rsn_autocomplete(
        self, interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[str]]:
        async with interaction.client.db.execute(
            "SELECT DISTINCT rsn FROM point_awards WHERE guild_id = ? AND rsn LIKE ? ORDER BY rsn LIMIT 10",
            (interaction.guild_id, f"%{current}%"),
        ) as cur:
            rows = await cur.fetchall()
        return [app_commands.Choice(name=r[0], value=r[0]) for r in rows]

    @points.command(name="refresh", description="Manually refresh the leaderboard message")
    @is_mod()
    async def refresh(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        await _refresh_leaderboard(interaction.client, interaction.guild)
        await interaction.followup.send(embed=success("Leaderboard refreshed."), ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(Leaderboard(bot))
