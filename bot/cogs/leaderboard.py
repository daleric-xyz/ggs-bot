"""Clan points leaderboard — auto-awarded for weekly competitions, manually via /points add."""
import logging
from datetime import datetime, timezone

import discord
from discord import app_commands
from discord.ext import commands

from bot.clan import NAME
from bot.utils.checks import is_mod
from bot.utils.embeds import GOLD, error, success

log = logging.getLogger("ggs-bot")

WEEKLY_POINTS        = {1: 10, 2: 6, 3: 3}
PARTICIPATION_POINTS = 1


# ── Container builders ────────────────────────────────────────────────────────

def _info_container() -> discord.ui.LayoutView:
    view = discord.ui.LayoutView(timeout=None)
    view.add_item(discord.ui.Container(
        discord.ui.TextDisplay(
            "## 🏆 How Points Are Earned\n\n"
            "**⚔️ Weekly Competitions**\n"
            "🥇 1st — **10 pts**  ·  🥈 2nd — **6 pts**  ·  🥉 3rd — **3 pts**\n"
            "Participation (meet threshold) — **1 pt**\n"
            "*Threshold: 30kc boss · 10kc raid · 100k XP skill*\n"
            "*Activities: 3 collection log slots · 5 clues · 15 rifts*\n\n"
            "**🎯 Special Events** *(Bingo, Tile Race, Pub Quiz, Hide & Seek, etc.)*\n"
            "Points awarded by mods — amount varies by event."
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
        discord.ui.TextDisplay(f"## 🏅 {NAME} Clan Leaderboard\n\n{body}"),
        discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
        discord.ui.TextDisplay(f"-# Last updated {discord.utils.format_dt(now, 'R')}"),
        discord.ui.ActionRow(
            discord.ui.Button(label="Standings", style=discord.ButtonStyle.primary,   emoji="📊", custom_id="member:standings"),
            discord.ui.Button(label="My Points", style=discord.ButtonStyle.primary,   emoji="🏅", custom_id="member:points"),
            discord.ui.Button(label="Link RSN",  style=discord.ButtonStyle.secondary, emoji="🔗", custom_id="member:link"),
        ),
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
        LIMIT 25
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
    log.info("Points: +%d to %s — %s", points, rsn, event_name)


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

    # Post info container once — stays pinned at top, never deleted
    if not info_msg_id:
        try:
            info_msg    = await channel.send(view=_info_container())
            info_msg_id = info_msg.id
        except Exception as e:
            log.error("Failed to post leaderboard info container: %s", e)

    # Delete old leaderboard and repost so it floats to the bottom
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


# ── Panel award modal (button flow only) ─────────────────────────────────────

class AddPointsModal(discord.ui.Modal, title="Add Points"):
    rsn_input    = discord.ui.TextInput(label="Player RSN", max_length=50)
    amount_input = discord.ui.TextInput(label="Points", max_length=6, placeholder="10")
    reason_input = discord.ui.TextInput(
        label="Reason", max_length=100, required=False,
        placeholder="Bingo winner, hide & seek 1st, etc."
    )
    win_input    = discord.ui.TextInput(
        label="Count as a win? (yes / no)", max_length=3, default="no"
    )

    async def on_submit(self, interaction: discord.Interaction):
        try:
            amount = int(self.amount_input.value.strip())
        except ValueError:
            await interaction.response.send_message(embed=error("Points must be a number."), ephemeral=True)
            return
        if amount == 0:
            await interaction.response.send_message(embed=error("Points must be non-zero."), ephemeral=True)
            return

        rsn       = self.rsn_input.value.strip()
        reason    = self.reason_input.value.strip() or "Manual award"
        win       = self.win_input.value.strip().lower() in ("yes", "y", "true", "1")
        placement = 1 if win else None

        await _award_points(
            interaction.client.db, interaction.guild_id,
            rsn, reason, "manual", placement, amount, interaction.user.id,
        )
        await interaction.response.defer(ephemeral=True)
        await _refresh_leaderboard(interaction.client, interaction.guild)
        win_note = " (counted as a win)" if win else ""
        await interaction.followup.send(
            embed=success(f"+{amount} pts to **{rsn}** ({reason}){win_note}."), ephemeral=True
        )


# ── Cog ───────────────────────────────────────────────────────────────────────

class Leaderboard(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._synced = False

    @commands.Cog.listener()
    async def on_ready(self):
        """Edit the live leaderboard and points guide in place once per start, so layout changes show without a repost."""
        if self._synced:
            return
        self._synced = True
        async with self.bot.db.execute(
            "SELECT guild_id, leaderboard_channel_id, leaderboard_message_id, leaderboard_info_message_id FROM guild_config "
            "WHERE leaderboard_channel_id IS NOT NULL AND leaderboard_message_id IS NOT NULL"
        ) as cur:
            rows = await cur.fetchall()
        for guild_id, ch_id, msg_id, info_id in rows:
            channel = self.bot.get_channel(ch_id)
            if channel:
                try:
                    await channel.get_partial_message(msg_id).edit(
                        view=_leaderboard_container(await _get_leaderboard(self.bot.db, guild_id))
                    )
                except discord.HTTPException as e:
                    log.warning("Could not update the leaderboard message: %s", e)
                if info_id:
                    try:
                        await channel.get_partial_message(info_id).edit(view=_info_container())
                    except discord.HTTPException as e:
                        log.warning("Could not update the points guide: %s", e)

    points = app_commands.Group(name="points", description="Manage clan points")

    @points.command(name="add", description="Add points to a player")
    @app_commands.describe(
        rsn="Player's RSN",
        amount="Points to add",
        reason="Why (optional)",
        win="Count this as a win on the leaderboard (default: no)",
    )
    @is_mod()
    async def add(self, interaction: discord.Interaction, rsn: str, amount: int, reason: str = "Manual award", win: bool = False):
        if amount == 0:
            await interaction.response.send_message(embed=error("Points must be non-zero."), ephemeral=True)
            return
        placement = 1 if win else None
        await _award_points(
            interaction.client.db, interaction.guild_id,
            rsn, reason, "manual", placement, amount, interaction.user.id,
        )
        await interaction.response.defer(ephemeral=True)
        await _refresh_leaderboard(interaction.client, interaction.guild)
        win_note = " (counted as a win)" if win else ""
        await interaction.followup.send(
            embed=success(f"+{amount} pts to **{rsn}** ({reason}){win_note}."), ephemeral=True
        )

    @points.command(name="remove", description="Remove a points entry")
    @app_commands.describe(award_id="Search by RSN or ID to find the entry")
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
            "SELECT id, rsn, event_name, points FROM point_awards WHERE guild_id = ? ORDER BY awarded_at DESC LIMIT 25",
            (interaction.guild_id,),
        ) as cur:
            rows = await cur.fetchall()
        choices = []
        for award_id, rsn, event_name, pts in rows:
            if not current or current.lower() in rsn.lower() or current in str(award_id):
                label = f"#{award_id} {rsn} — {event_name[:50]} ({pts} pts)"
                choices.append(app_commands.Choice(name=label[:100], value=award_id))
        return choices[:25]

    @points.command(name="history", description="Show point history for a player or the whole clan")
    @app_commands.describe(rsn="Leave blank to show all recent awards")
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
            place_label = {1: "🥇", 2: "🥈", 3: "🥉"}.get(placement, "")
            ts = discord.utils.format_dt(datetime.fromtimestamp(awarded_at, tz=timezone.utc), "d")
            embed.add_field(
                name=f"#{award_id} — {r}",
                value=f"{place_label} {pts} pts · {event_name} · {ts}".strip(),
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
