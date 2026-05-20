"""Single persistent control panel — one message, all panels combined in one LayoutView."""
import discord
from discord.ext import commands
from pathlib import Path

from bot.utils.embeds import GOLD, error, success
from bot.utils.containers import announcement_container

LOGO_PATH = Path("assets/clan_logo.png")

S = discord.ButtonStyle
B = discord.ui.Button


# ── Permission helper ─────────────────────────────────────────────────────────

async def _is_mod(interaction: discord.Interaction) -> bool:
    member = interaction.user
    if not isinstance(member, discord.Member):
        return False
    if member.id == interaction.guild.owner_id or member.guild_permissions.administrator:
        return True
    async with interaction.client.db.execute(
        "SELECT mod_role_id, admin_role_id FROM guild_config WHERE guild_id = ?",
        (interaction.guild_id,),
    ) as cur:
        row = await cur.fetchone()
    if row and ({r for r in row if r} & {r.id for r in member.roles}):
        return True
    return False


async def _deny(interaction: discord.Interaction) -> None:
    await interaction.response.send_message(
        embed=error("You need to be a Clan Mod or Admin to use this."), ephemeral=True
    )


def _btn(label: str, style: discord.ButtonStyle, emoji: str, custom_id: str, cb) -> discord.ui.Button:
    b = B(label=label, style=style, emoji=emoji, custom_id=custom_id)
    b.callback = cb
    return b


# ── Single combined panel ─────────────────────────────────────────────────────

class ClanManagementPanel(discord.ui.LayoutView):
    """All four management panels in one message."""

    def __init__(self, logo_url: str | None = None):
        super().__init__(timeout=None)

        # ── Header ────────────────────────────────────────────────────────────
        header_text = discord.ui.TextDisplay(
            "# GGs Clan Management\n"
            "Manage clan events, competitions, polls, and announcements. "
            "All actions are mod-only."
        )
        if logo_url:
            header_inner = discord.ui.Section(
                header_text,
                accessory=discord.ui.Thumbnail(media=logo_url),
            )
        else:
            header_inner = header_text

        self.add_item(discord.ui.Container(header_inner, accent_colour=GOLD))

        # ── Events ────────────────────────────────────────────────────────────
        self.add_item(discord.ui.Container(
            discord.ui.TextDisplay(
                "## 📅 Events\n"
                "Create and manage clan events. "
                "New events are announced in the events channel and added to the 30-day board."
            ),
            discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
            discord.ui.ActionRow(
                _btn("Create Event",    S.success,   "📅", "static:events:create",   self._on_create),
                _btn("Upcoming Events", S.secondary, "📋", "static:events:upcoming", self._on_upcoming),
                _btn("Refresh Board",   S.secondary, "🔄", "static:events:refresh",  self._on_refresh),
            ),
            accent_colour=GOLD,
        ))

        # ── Competitions ──────────────────────────────────────────────────────
        self.add_item(discord.ui.Container(
            discord.ui.TextDisplay(
                "## 🏆 Competitions\n"
                "Manage Boss of the Week and Skill of the Week.\n"
                "**Auto** picks the least-recently-used from the rotation pool. "
                "**Pick** lets you choose manually."
            ),
            discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
            discord.ui.ActionRow(
                _btn("Auto BotW", S.success,  "🗡️", "static:comp:auto_botw", self._on_auto_botw),
                _btn("Pick BotW", S.primary,  "🔍", "static:comp:pick_botw", self._on_pick_botw),
                _btn("Auto SotW", S.success,  "⚔️", "static:comp:auto_sotw", self._on_auto_sotw),
                _btn("Pick SotW", S.primary,  "🔍", "static:comp:pick_sotw", self._on_pick_sotw),
            ),
            discord.ui.ActionRow(
                _btn("Results",          S.secondary, "🏆", "static:comp:results", self._on_results),
                _btn("WOM Competitions", S.secondary, "📜", "static:comp:wom",     self._on_wom),
            ),
            accent_colour=GOLD,
        ))

        # ── Polls ─────────────────────────────────────────────────────────────
        self.add_item(discord.ui.Container(
            discord.ui.TextDisplay(
                "## 📊 Polls\n"
                "Create polls for the clan. "
                "Members vote using the buttons on each poll message."
            ),
            discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
            discord.ui.ActionRow(
                _btn("Create Poll",  S.success,   "📊", "static:polls:create", self._on_create_poll),
                _btn("Active Polls", S.secondary, "📋", "static:polls:list",   self._on_list_polls),
            ),
            accent_colour=GOLD,
        ))

        # ── Announcements ─────────────────────────────────────────────────────
        self.add_item(discord.ui.Container(
            discord.ui.TextDisplay(
                "## 📣 Announcements\n"
                "Post a clan announcement. "
                "Defaults to the configured announcements channel — override per post if needed."
            ),
            discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
            discord.ui.ActionRow(
                _btn("Post Announcement", S.success, "📣", "static:announce:post", self._on_announce),
            ),
            accent_colour=GOLD,
        ))

    # ── Event callbacks ───────────────────────────────────────────────────────

    async def _on_create(self, interaction: discord.Interaction):
        if not await _is_mod(interaction): return await _deny(interaction)
        from bot.cogs.events import EventCreateModal
        await interaction.response.send_modal(EventCreateModal())

    async def _on_upcoming(self, interaction: discord.Interaction):
        from bot.utils.containers import events_board_container
        events = list(await interaction.guild.fetch_scheduled_events())
        await interaction.response.send_message(view=events_board_container(events), ephemeral=True)

    async def _on_refresh(self, interaction: discord.Interaction):
        if not await _is_mod(interaction): return await _deny(interaction)
        await interaction.response.defer(ephemeral=True)
        await interaction.client.get_cog("Events").refresh_board(interaction.guild)
        await interaction.followup.send("Events board refreshed.", ephemeral=True)

    # ── Competition callbacks ─────────────────────────────────────────────────

    async def _on_auto_botw(self, interaction: discord.Interaction):
        if not await _is_mod(interaction): return await _deny(interaction)
        from bot.cogs.competitions import _pick_from_pool, _run_competition, BOSSES, _next_monday_midnight
        from datetime import datetime, timezone, timedelta
        await interaction.response.defer(ephemeral=True)
        item  = await _pick_from_pool(interaction.client.db, interaction.guild_id, "boss", BOSSES)
        start = datetime.now(timezone.utc).replace(second=0, microsecond=0) + timedelta(minutes=5)
        await _run_competition(interaction.client, interaction.guild, "botw", item, start, _next_monday_midnight())
        await interaction.followup.send(f"BotW auto-started: **{item['name']}**", ephemeral=True)

    async def _on_pick_botw(self, interaction: discord.Interaction):
        if not await _is_mod(interaction): return await _deny(interaction)
        from bot.cogs.competitions import BossSelectView
        await interaction.response.send_message("Choose a boss:", view=BossSelectView(interaction.guild_id), ephemeral=True)

    async def _on_auto_sotw(self, interaction: discord.Interaction):
        if not await _is_mod(interaction): return await _deny(interaction)
        from bot.cogs.competitions import _pick_from_pool, _run_competition, SKILLS, _next_monday_midnight
        from datetime import datetime, timezone, timedelta
        await interaction.response.defer(ephemeral=True)
        item  = await _pick_from_pool(interaction.client.db, interaction.guild_id, "skill", SKILLS)
        start = datetime.now(timezone.utc).replace(second=0, microsecond=0) + timedelta(minutes=5)
        await _run_competition(interaction.client, interaction.guild, "sotw", item, start, _next_monday_midnight())
        await interaction.followup.send(f"SotW auto-started: **{item['name']}**", ephemeral=True)

    async def _on_pick_sotw(self, interaction: discord.Interaction):
        if not await _is_mod(interaction): return await _deny(interaction)
        from bot.cogs.competitions import SkillSelectView
        await interaction.response.send_message("Choose a skill:", view=SkillSelectView(interaction.guild_id), ephemeral=True)

    async def _on_results(self, interaction: discord.Interaction):
        if not await _is_mod(interaction): return await _deny(interaction)
        from bot.cogs.competitions import _BOSS_MAP, _SKILL_MAP
        from bot.utils.containers import results_container
        from datetime import datetime, timezone
        await interaction.response.defer(ephemeral=True)
        now = int(datetime.now(timezone.utc).timestamp())
        async with interaction.client.db.execute(
            "SELECT event_type, boss_or_skill, wom_competition_id FROM events "
            "WHERE guild_id = ? AND event_type IN ('botw','sotw') AND end_time > ? "
            "ORDER BY start_time DESC LIMIT 1",
            (interaction.guild_id, now),
        ) as cur:
            row = await cur.fetchone()
        if not row:
            return await interaction.followup.send(embed=error("No active competition."), ephemeral=True)
        comp_type, item_name, wom_id = row
        wom    = getattr(interaction.client, "wom", None)
        temple = getattr(interaction.client, "temple", None)
        participants = []
        if wom and wom_id:
            try: participants = await wom.get_competition_standings(wom_id)
            except Exception: pass
        item = (_BOSS_MAP if comp_type == "botw" else _SKILL_MAP).get(item_name, {})
        await interaction.followup.send(view=results_container(
            comp_type, item, participants,
            wom_comp_url=wom.competition_url(wom_id) if (wom and wom_id) else None,
            wom_group_url=wom.group_url() if wom else None,
            temple_url=temple.group_url() if temple else None,
        ), ephemeral=True)

    async def _on_wom(self, interaction: discord.Interaction):
        if not await _is_mod(interaction): return await _deny(interaction)
        from bot.cogs.competitions import WOMCompetitionsView
        from datetime import datetime, timezone
        await interaction.response.defer(ephemeral=True)
        wom = getattr(interaction.client, "wom", None)
        if not wom:
            return await interaction.followup.send(embed=error("WOM not configured."), ephemeral=True)
        try:
            competitions = await wom.get_group_competitions()
        except Exception as exc:
            return await interaction.followup.send(embed=error(str(exc)), ephemeral=True)
        if not competitions:
            return await interaction.followup.send(embed=error("No competitions found."), ephemeral=True)
        now   = datetime.now(timezone.utc)
        embed = discord.Embed(title="📜 WOM Competitions", colour=GOLD)
        for comp in competitions[:10]:
            ends_at   = datetime.fromisoformat(comp["endsAt"].replace("Z", "+00:00"))
            starts_at = datetime.fromisoformat(comp["startsAt"].replace("Z", "+00:00"))
            status    = "🟢 Live" if starts_at <= now <= ends_at else ("⏳ Upcoming" if now < starts_at else "🔴 Ended")
            embed.add_field(
                name=f"{comp['title']} (#{comp['id']})",
                value=f"{status}\n{discord.utils.format_dt(starts_at, 'd')} → {discord.utils.format_dt(ends_at, 'd')}",
                inline=True,
            )
        await interaction.followup.send(embed=embed, view=WOMCompetitionsView(competitions, wom), ephemeral=True)

    # ── Poll callbacks ────────────────────────────────────────────────────────

    async def _on_create_poll(self, interaction: discord.Interaction):
        if not await _is_mod(interaction): return await _deny(interaction)
        from bot.cogs.polls import PollCreateModal
        await interaction.response.send_modal(PollCreateModal())

    async def _on_list_polls(self, interaction: discord.Interaction):
        if not await _is_mod(interaction): return await _deny(interaction)
        from datetime import datetime, timezone
        async with interaction.client.db.execute(
            "SELECT id, question, closes_at FROM polls WHERE guild_id = ? AND is_closed = 0",
            (interaction.guild_id,),
        ) as cur:
            rows = await cur.fetchall()
        if not rows:
            return await interaction.response.send_message(embed=error("No active polls."), ephemeral=True)
        embed = discord.Embed(title="📋 Active Polls", colour=GOLD)
        for pid, question, closes_at in rows:
            ts = discord.utils.format_dt(
                __import__("datetime").datetime.fromtimestamp(closes_at, tz=timezone.utc), "R"
            ) if closes_at else "No end time"
            embed.add_field(name=f"#{pid} — {question}", value=f"Closes {ts}", inline=False)
        await interaction.response.send_message(embed=embed, ephemeral=True)

    # ── Announcement callbacks ────────────────────────────────────────────────

    async def _on_announce(self, interaction: discord.Interaction):
        if not await _is_mod(interaction): return await _deny(interaction)
        async with interaction.client.db.execute(
            "SELECT announcements_channel_id FROM guild_config WHERE guild_id = ?",
            (interaction.guild_id,),
        ) as cur:
            row = await cur.fetchone()
        default_id = row[0] if row else None
        ch = interaction.guild.get_channel(default_id) if default_id else None
        desc = (
            f"Default channel: {ch.mention}" if ch
            else "⚠️ No default channel set — configure one in `/admin` → Channels."
        )
        embed = discord.Embed(
            title="📣 Post Announcement",
            description=desc + "\n\nOptionally override the channel below, then click **Write Announcement**.",
            colour=GOLD,
        )
        await interaction.response.send_message(embed=embed, view=AnnouncementChannelView(default_id), ephemeral=True)


# ── Announcement flow ─────────────────────────────────────────────────────────

class AnnouncementChannelView(discord.ui.View):
    def __init__(self, default_channel_id: int | None):
        super().__init__(timeout=180)
        self.channel_id = default_channel_id

    @discord.ui.select(
        cls=discord.ui.ChannelSelect,
        placeholder="Override channel (leave to use default)",
        channel_types=[discord.ChannelType.text],
        min_values=0, max_values=1,
    )
    async def override_channel(self, interaction: discord.Interaction, select: discord.ui.ChannelSelect):
        if select.values:
            self.channel_id = select.values[0].id
        await interaction.response.defer()

    @discord.ui.button(label="Write Announcement", style=discord.ButtonStyle.success, emoji="✍️", row=1)
    async def write(self, interaction: discord.Interaction, _: discord.ui.Button):
        if not self.channel_id:
            await interaction.response.send_message(
                embed=error("No channel configured. Set one in `/admin` → Channels."), ephemeral=True
            )
            return
        await interaction.response.send_modal(AnnouncementModal(self.channel_id))


class AnnouncementModal(discord.ui.Modal, title="Post Announcement"):
    ann_title = discord.ui.TextInput(label="Title", max_length=100)
    body      = discord.ui.TextInput(label="Body", style=discord.TextStyle.paragraph, max_length=2000)

    def __init__(self, channel_id: int):
        super().__init__()
        self.channel_id = channel_id

    async def on_submit(self, interaction: discord.Interaction):
        channel = interaction.guild.get_channel(self.channel_id)
        if not channel:
            await interaction.response.send_message(embed=error("Channel not found."), ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        await channel.send(view=announcement_container(
            self.ann_title.value.strip(), self.body.value.strip(), interaction.user
        ))
        await interaction.followup.send(embed=success(f"Announcement posted to {channel.mention}."), ephemeral=True)


# ── Cog ───────────────────────────────────────────────────────────────────────

class Panel(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        bot.add_view(ClanManagementPanel())

    async def post_panels(self, channel: discord.TextChannel) -> None:
        db = self.bot.db
        async with db.execute(
            "SELECT panel_header_message_id FROM guild_config WHERE guild_id = ?",
            (channel.guild.id,),
        ) as cur:
            row = await cur.fetchone()

        if row and row[0]:
            try:
                await (await channel.fetch_message(row[0])).delete()
            except (discord.NotFound, discord.HTTPException):
                pass

        if LOGO_PATH.exists():
            try:
                file = discord.File(str(LOGO_PATH), filename="clan_logo.png")
                view = ClanManagementPanel(logo_url="attachment://clan_logo.png")
                msg  = await channel.send(view=view, file=file)
            except discord.Forbidden:
                msg = await channel.send(view=ClanManagementPanel())
        else:
            msg = await channel.send(view=ClanManagementPanel())

        await db.execute(
            """
            INSERT INTO guild_config (guild_id, panel_channel_id, panel_header_message_id)
            VALUES (?, ?, ?)
            ON CONFLICT(guild_id) DO UPDATE SET
                panel_channel_id        = excluded.panel_channel_id,
                panel_header_message_id = excluded.panel_header_message_id
            """,
            (channel.guild.id, channel.id, msg.id),
        )
        await db.commit()


async def setup(bot: commands.Bot):
    await bot.add_cog(Panel(bot))
