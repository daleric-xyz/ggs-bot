"""Single persistent control panel — one message, all panels combined in one LayoutView."""
import io
import logging

import discord
from discord import app_commands
from discord.ext import commands
from pathlib import Path

from bot.utils.checks import is_mod
from bot.utils.embeds import GOLD, error, success
from bot.utils.containers import announcement_container

LOGO_PATH = Path("assets/clan_logo.png")

log = logging.getLogger("ggs-bot")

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




# ── Event export picker ───────────────────────────────────────────────────────

class EventExportView(discord.ui.View):
    """Two-step export: pick event from select, then click Export."""

    def __init__(self, events: list[tuple]):
        super().__init__(timeout=180)
        self.events_map: dict[str, str] = {str(eid): title for eid, title in events}
        self.selected_id: str | None = None

        options = [
            discord.SelectOption(label=title[:100], value=str(eid))
            for eid, title in events
        ]
        sel = discord.ui.Select(placeholder="Select an event…", min_values=1, max_values=1, options=options)
        sel.callback = self._on_select
        self.add_item(sel)

        btn = discord.ui.Button(label="Export CSV", style=discord.ButtonStyle.success, emoji="📥", row=1)
        btn.callback = self._on_export
        self.add_item(btn)

    async def _on_select(self, interaction: discord.Interaction):
        self.selected_id = interaction.data["values"][0]
        await interaction.response.defer()

    async def _on_export(self, interaction: discord.Interaction):
        if not self.selected_id:
            await interaction.response.send_message(
                embed=error("Please select an event first."), ephemeral=True
            )
            return
        await interaction.response.defer(ephemeral=True)
        from bot.cogs.events import _signups_csv
        event_title, csv_file = await _signups_csv(
            interaction.client.db, interaction.guild_id, int(self.selected_id)
        )
        await interaction.followup.send(
            content=f"Signups for **{event_title}**:", file=csv_file, ephemeral=True
        )


# ── Single combined panel ─────────────────────────────────────────────────────

class ClanManagementPanel(discord.ui.LayoutView):
    """All management panels in one message. Discord allows 40 components in total — this is close to it."""

    def __init__(self, logo_url: str | None = None):
        super().__init__(timeout=None)

        SEP_LG = discord.ui.Separator(spacing=discord.SeparatorSpacing.large)

        header_text = discord.ui.TextDisplay(
            "# GGs Clan Management\n"
            "Manage clan events, competitions, polls, and announcements. "
            "All actions are mod-only."
        )
        header = (
            discord.ui.Section(header_text, accessory=discord.ui.Thumbnail(media=logo_url))
            if logo_url else header_text
        )

        self.add_item(discord.ui.Container(
            # ── Header ────────────────────────────────────────────────────────
            header,

            # ── Events ────────────────────────────────────────────────────────
            discord.ui.TextDisplay(
                "## 📅 Events\n"
                "Create and manage clan events — bingo, tile race, XP gathering, and more. "
                "New events are announced in the events channel and added to the 30-day board."
            ),
            discord.ui.ActionRow(
                _btn("Create Event",    S.success,   "📅", "static:events:create",   self._on_create),
                _btn("Upcoming Events", S.secondary, "📋", "static:events:upcoming", self._on_upcoming),
                _btn("Refresh Board",   S.secondary, "🔄", "static:events:refresh",  self._on_refresh),
                _btn("Export Signups",  S.secondary, "📥", "static:events:signups",  self._on_signups),
            ),
            SEP_LG,

            # ── Competitions ──────────────────────────────────────────────────
            discord.ui.TextDisplay(
                "## 🏆 Competitions\n"
                "Manage Boss of the Week and Skill of the Week.\n"
                "**Pick** lets you choose the boss or skill manually — a confirmation step lets you set custom dates before posting. "
                "Members vote from Thursday to Sunday, and the winner starts automatically on Monday."
            ),
            discord.ui.ActionRow(
                _btn("Pick BotW",        S.success,   "🗡️", "static:comp:pick_botw", self._on_pick_botw),
                _btn("Pick SotW",        S.success,   "⚔️", "static:comp:pick_sotw", self._on_pick_sotw),
                _btn("Results",          S.secondary, "🏆", "static:comp:results",   self._on_results),
                _btn("WOM Competitions", S.secondary, "📜", "static:comp:wom",       self._on_wom),
            ),
            SEP_LG,

            # ── Polls ─────────────────────────────────────────────────────────
            discord.ui.TextDisplay(
                "## 📊 Polls\n"
                "Create polls for the clan. "
                "Members vote using the buttons on each poll message."
            ),
            discord.ui.ActionRow(
                _btn("Create Poll",  S.success,   "📊", "static:polls:create", self._on_create_poll),
                _btn("Active Polls", S.secondary, "📋", "static:polls:list",   self._on_list_polls),
            ),
            SEP_LG,

            # ── Announcements ─────────────────────────────────────────────────
            discord.ui.TextDisplay(
                "## 📣 Announcements\n"
                "Post a clan announcement. "
                "Defaults to the configured announcements channel — override per post if needed."
            ),
            discord.ui.ActionRow(
                _btn("Post Announcement", S.success, "📣", "static:announce:post", self._on_announce),
            ),
            SEP_LG,

            # ── Leaderboard ───────────────────────────────────────────────────
            discord.ui.TextDisplay(
                "## 🏅 Leaderboard\n"
                "Clan points leaderboard. Points are awarded automatically for BotW/SotW top 3, "
                "and manually for special events (bingo, tile race, etc.).\n"
                "**Setup:** configure the leaderboard channel in `/admin` → Channels, then click **Post Leaderboard**."
            ),
            discord.ui.ActionRow(
                _btn("Award Points",      S.success,   "🏅", "static:lb:award",   self._on_lb_award),
                _btn("Post Leaderboard",  S.secondary, "📤", "static:lb:post",    self._on_lb_post),
                _btn("Point History",     S.secondary, "📋", "static:lb:history", self._on_lb_history),
            ),
            SEP_LG,

            # ── Members ───────────────────────────────────────────────────────
            discord.ui.TextDisplay(
                "## 👥 Members\n"
                "See who has earned a new rank, who has gone quiet, and link members to their RSN."
            ),
            discord.ui.ActionRow(
                _btn("Ranks Due",  S.success,   "⬆️", "static:members:ranks",    self._on_ranks_due),
                _btn("Inactive",   S.secondary, "💤", "static:members:inactive", self._on_inactive),
                _btn("Link RSN",   S.secondary, "🔗", "static:members:link",     self._on_link_rsn),
                _btn("Help",       S.secondary, "❓", "static:panel:help",       self._on_help),
            ),

            accent_colour=GOLD,
        ))

    # ── Event callbacks ───────────────────────────────────────────────────────

    async def _on_create(self, interaction: discord.Interaction):
        if not await _is_mod(interaction):
            return await _deny(interaction)
        from bot.cogs.events import EventPingView
        embed = discord.Embed(
            title="📅 Create Event",
            description="Optionally select a role to ping when the event is posted, then click **Continue**.",
            colour=GOLD,
        )
        await interaction.response.send_message(embed=embed, view=EventPingView(), ephemeral=True)

    async def _on_upcoming(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        from bot.utils.containers import events_board_container
        events = list(await interaction.guild.fetch_scheduled_events())
        await interaction.followup.send(view=events_board_container(events), ephemeral=True)

    async def _on_refresh(self, interaction: discord.Interaction):
        if not await _is_mod(interaction):
            return await _deny(interaction)
        await interaction.response.defer(ephemeral=True)
        await interaction.client.get_cog("Events").refresh_board(interaction.guild)
        await interaction.followup.send("Events board refreshed.", ephemeral=True)

    async def _on_signups(self, interaction: discord.Interaction):
        if not await _is_mod(interaction):
            return await _deny(interaction)
        await interaction.response.defer(ephemeral=True)
        db = interaction.client.db
        async with db.execute(
            "SELECT id, title FROM events WHERE guild_id = ? ORDER BY created_at DESC LIMIT 25",
            (interaction.guild_id,),
        ) as cur:
            rows = await cur.fetchall()
        if not rows:
            await interaction.followup.send(embed=error("No events found."), ephemeral=True)
            return
        embed = discord.Embed(
            title="📥 Export Signups",
            description="Pick an event below, then click **Export CSV**.",
            colour=GOLD,
        )
        await interaction.followup.send(embed=embed, view=EventExportView(rows), ephemeral=True)

    # ── Competition callbacks ─────────────────────────────────────────────────

    async def _on_pick_botw(self, interaction: discord.Interaction):
        if not await _is_mod(interaction):
            return await _deny(interaction)
        from bot.cogs.competitions import BossCategoryView
        await interaction.response.defer(ephemeral=True)
        await interaction.followup.send("Select a category:", view=BossCategoryView(interaction.guild_id), ephemeral=True)

    async def _on_pick_sotw(self, interaction: discord.Interaction):
        if not await _is_mod(interaction):
            return await _deny(interaction)
        from bot.cogs.competitions import SkillPickView
        await interaction.response.defer(ephemeral=True)
        await interaction.followup.send("Select a skill:", view=SkillPickView(interaction.guild_id), ephemeral=True)

    async def _on_results(self, interaction: discord.Interaction):
        if not await _is_mod(interaction):
            return await _deny(interaction)
        from bot.cogs.competitions import _show_results
        await _show_results(interaction)

    async def _on_wom(self, interaction: discord.Interaction):
        if not await _is_mod(interaction):
            return await _deny(interaction)
        from bot.cogs.competitions import _show_wom_competitions
        await _show_wom_competitions(interaction)

    # ── Poll callbacks ────────────────────────────────────────────────────────

    async def _on_create_poll(self, interaction: discord.Interaction):
        if not await _is_mod(interaction):
            return await _deny(interaction)
        from bot.cogs.polls import _send_poll_prompt
        await _send_poll_prompt(interaction)

    async def _on_list_polls(self, interaction: discord.Interaction):
        if not await _is_mod(interaction):
            return await _deny(interaction)
        from datetime import timezone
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
        if not await _is_mod(interaction):
            return await _deny(interaction)
        await _send_announce_prompt(interaction)

    # ── Leaderboard callbacks ─────────────────────────────────────────────────

    async def _on_lb_award(self, interaction: discord.Interaction):
        if not await _is_mod(interaction):
            return await _deny(interaction)
        from bot.cogs.leaderboard import AddPointsModal
        await interaction.response.send_modal(AddPointsModal())

    async def _on_lb_post(self, interaction: discord.Interaction):
        if not await _is_mod(interaction):
            return await _deny(interaction)
        await interaction.response.defer(ephemeral=True)
        from bot.cogs.leaderboard import _refresh_leaderboard
        await _refresh_leaderboard(interaction.client, interaction.guild)
        await interaction.followup.send("Leaderboard posted/refreshed.", ephemeral=True)

    async def _on_lb_history(self, interaction: discord.Interaction):
        if not await _is_mod(interaction):
            return await _deny(interaction)
        from bot.cogs.leaderboard import _get_leaderboard
        rows = await _get_leaderboard(interaction.client.db, interaction.guild_id)
        if not rows:
            return await interaction.response.send_message(embed=error("No points awarded yet."), ephemeral=True)
        embed = discord.Embed(title="📋 Points Summary", colour=GOLD)
        for rsn, total, wins in rows[:15]:
            embed.add_field(name=rsn, value=f"{total} pts · {wins} win{'s' if wins != 1 else ''}", inline=True)
        await interaction.response.send_message(embed=embed, ephemeral=True)

    # ── Member callbacks ──────────────────────────────────────────────────────

    async def _on_ranks_due(self, interaction: discord.Interaction):
        if not await _is_mod(interaction):
            return await _deny(interaction)
        await interaction.client.get_cog("Members").show_ranks_due(interaction)

    async def _on_inactive(self, interaction: discord.Interaction):
        if not await _is_mod(interaction):
            return await _deny(interaction)
        await interaction.client.get_cog("Members").show_inactive(interaction)

    async def _on_link_rsn(self, interaction: discord.Interaction):
        if not await _is_mod(interaction):
            return await _deny(interaction)
        from bot.cogs.members import StaffLinkView
        await interaction.response.send_message("Who do you want to link?", view=StaffLinkView(), ephemeral=True)

    async def _on_help(self, interaction: discord.Interaction):
        embeds = [
            discord.Embed(
                title="❓ GGs Bot — Staff Help",
                description=(
                    "Quick reference for the clan management panel. "
                    "All buttons are mod/admin only. Use `/admin` to configure channels, roles, and integrations."
                ),
                colour=GOLD,
            ).add_field(
                name="📅 Events",
                value=(
                    "**Create Event** — opens a form (title, overview, start/end, details). "
                    "You'll be asked to optionally select a role to ping before the form.\n"
                    "**Upcoming Events** — shows the next 30 days of events (ephemeral).\n"
                    "**Refresh Board** — reposts the events board to the bottom of the board channel.\n"
                    "**Export Signups** — pick an event from a list, then download a CSV of signups. "
                    "Members sign up via the **Sign Up** button on each event announcement.\n"
                    "Slash: `/signups list [event]` · `/signups export [event]` · `/event_cancel <id>`"
                ),
                inline=False,
            ).add_field(
                name="🏆 Competitions",
                value=(
                    "**Pick BotW / Pick SotW** — choose a boss or skill manually; confirm and optionally set custom dates. "
                    "Members vote on next week's boss or skill from Thursday 18:00 to Sunday 20:00 UTC. The winner is "
                    "previewed for staff, then starts Monday at midnight UTC. With no votes, the normal rotation runs.\n"
                    "**Results** — fetch current standings from WOM and optionally post publicly.\n"
                    "**WOM Competitions** — view active WOM competitions for your group.\n"
                    "Minimum to qualify for points: 30 kc (boss) · 10 kc (raid) · 100k XP (skill) · 3 collection log slots · 5 clues · 15 rifts.\n"
                    "**Clues & Minigames** (inside Pick BotW) — Collection Log, Clue Scrolls, or Guardians of the Rift. "
                    "These are never picked by the vote or rotation."
                ),
                inline=False,
            ),
            discord.Embed(colour=GOLD).add_field(
                name="📊 Polls",
                value=(
                    "**Create Poll** — set a question, 2–4 options, and an optional closing time. "
                    "Members vote via buttons; votes can be changed while the poll is open.\n"
                    "**Active Polls** — lists all open polls with their closing times.\n"
                    "When a poll closes, the full voter breakdown is revealed on the poll message."
                ),
                inline=False,
            ).add_field(
                name="📣 Announcements",
                value=(
                    "**Post Announcement** — select a channel (defaults to the configured announcements channel), "
                    "optionally pick a role to ping, then write the title and body.\n"
                    "Slash: `/announce` does the same thing."
                ),
                inline=False,
            ).add_field(
                name="🏅 Leaderboard",
                value=(
                    "**Award Points** — add points to a player (RSN, amount, reason, optional win flag).\n"
                    "**Post Leaderboard** — posts/refreshes the leaderboard in the configured channel. "
                    "Run this once after setting the leaderboard channel in `/admin`.\n"
                    "**Point History** — shows the top 15 players by total points.\n"
                    "Slash: `/points add` · `/points remove` · `/points history` · `/points refresh`\n"
                    "Points awarded automatically: 🥇 10 · 🥈 6 · 🥉 3 per weekly BotW/SotW."
                ),
                inline=False,
            ).add_field(
                name="👥 Members",
                value=(
                    "**Ranks Due** — members whose time in the clan has earned a higher rank; select and promote.\n"
                    "**Inactive** — members with no recent WOM gains, with a CSV download.\n"
                    "**Link RSN** — connect a member to their RSN. Most are matched automatically by nickname, "
                    "and members can link themselves from the leaderboard.\n"
                    "Approving an application links the RSN and adds it to the WOM group."
                ),
                inline=False,
            ).add_field(
                name="💰 Clan Coffer",
                value=(
                    "Members donate via a public **Donate** button (RSN, amount, proof screenshot); requests post to "
                    "the staff log channel for **Approve**/**Deny**.\n"
                    "Staff coffer panel: **Empty Coffer** (move GP from the in-game coffer into your personal holdings), "
                    "**Adjust My Holdings** (correct your personal ledger with `+5m`/`-2.5m`), and **Adjust Coffer Balance** "
                    "(correct the central in-game balance when GP moves outside the bot's flows).\n"
                    "The coffer is capped at 50M — donations pause and staff are pinged when it's full.\n"
                    "Setup: `/admin` → **Coffer** to set the donate/log/panel channels, then run "
                    "`/post_coffer_donate_panel` and `/post_coffer_panel`."
                ),
                inline=False,
            ).add_field(
                name="⚙️ First-time setup",
                value=(
                    "1. `/admin` → **Roles** — set Mod, Admin, Non-Member, Member roles\n"
                    "2. `/admin` → **Channels** — set events, board, announcements, leaderboard channels\n"
                    "3. `/admin` → **Applications & Tickets** — set application and ticket channels\n"
                    "4. `/admin` → **Post Control Panel** — post this panel to your staff channel\n"
                    "5. **Post Leaderboard** — initialise the leaderboard in its channel\n"
                    "6. `/application_panel` — post the Apply Now button in your applications channel\n"
                    "7. `/ticket_panel` — post the ticket menu in your tickets channel\n"
                    "8. `/admin` → **Coffer** — set donate/log/panel channels, then run `/post_coffer_donate_panel` "
                    "and `/post_coffer_panel`"
                ),
                inline=False,
            ),
        ]
        await interaction.response.send_message(embeds=embeds, ephemeral=True)


# ── Announcement flow ─────────────────────────────────────────────────────────

async def _send_announce_prompt(interaction: discord.Interaction) -> None:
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


class AnnouncementChannelView(discord.ui.View):
    def __init__(self, default_channel_id: int | None):
        super().__init__(timeout=180)
        self.channel_id   = default_channel_id
        self.ping_role_id: int | None = None
        self.mention: str | None = None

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

    @discord.ui.select(
        placeholder="Ping @everyone or @here (optional)",
        min_values=0, max_values=1,
        options=[
            discord.SelectOption(label="@everyone — notify all members", value="everyone", emoji="📢"),
            discord.SelectOption(label="@here — notify online members", value="here", emoji="🔔"),
        ],
        row=1,
    )
    async def mention_select(self, interaction: discord.Interaction, select: discord.ui.Select):
        self.mention = select.values[0] if select.values else None
        if self.mention:
            self.ping_role_id = None
        await interaction.response.defer()

    @discord.ui.select(
        cls=discord.ui.RoleSelect,
        placeholder="Or ping a specific role (optional)",
        min_values=0, max_values=1,
        row=2,
    )
    async def ping_role(self, interaction: discord.Interaction, select: discord.ui.RoleSelect):
        self.ping_role_id = select.values[0].id if select.values else None
        if self.ping_role_id:
            self.mention = None
        await interaction.response.defer()

    @discord.ui.button(label="Write Announcement", style=discord.ButtonStyle.success, emoji="✍️", row=3)
    async def write(self, interaction: discord.Interaction, _: discord.ui.Button):
        if not self.channel_id:
            await interaction.response.send_message(
                embed=error("No channel configured. Set one in `/admin` → Channels."), ephemeral=True
            )
            return
        if self.mention == "everyone":
            ping_content = "@everyone"
        elif self.mention == "here":
            ping_content = "@here"
        elif self.ping_role_id:
            ping_content = f"<@&{self.ping_role_id}>"
        else:
            ping_content = None
        await interaction.response.send_modal(AnnouncementModal(self.channel_id, ping_content))


class AnnouncementModal(discord.ui.Modal, title="Post Announcement"):
    ann_title = discord.ui.TextInput(label="Title", max_length=100)
    body      = discord.ui.TextInput(label="Body", style=discord.TextStyle.paragraph, max_length=2000)
    image     = discord.ui.Label(
        text="Image (optional)",
        description="Attach an image to feature in the announcement",
        component=discord.ui.FileUpload(required=False, max_values=1),
    )

    def __init__(self, channel_id: int, ping_content: str | None = None):
        super().__init__()
        self.channel_id   = channel_id
        self.ping_content = ping_content

    async def on_submit(self, interaction: discord.Interaction):
        channel = interaction.guild.get_channel(self.channel_id)
        if not channel:
            await interaction.response.send_message(embed=error("Channel not found."), ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)

        files: list[discord.File] = []
        image_filename: str | None = None
        upload = self.image.component
        if upload.values:
            attachment = upload.values[0]
            image_filename = attachment.filename
            files.append(discord.File(io.BytesIO(await attachment.read()), filename=image_filename))

        view = announcement_container(
            self.ann_title.value.strip(), self.body.value.strip(), interaction.user,
            logo_url="attachment://clan_logo.png" if LOGO_PATH.exists() else None,
            image_filename=image_filename,
        )
        if LOGO_PATH.exists():
            files.append(discord.File(str(LOGO_PATH), filename="clan_logo.png"))
        if self.ping_content:
            await channel.send(content=self.ping_content)
        await channel.send(view=view, files=files or None)
        await interaction.followup.send(embed=success(f"Announcement posted to {channel.mention}."), ephemeral=True)


# ── Cog ───────────────────────────────────────────────────────────────────────

class Panel(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        bot.add_view(ClanManagementPanel())
        self._synced = False

    @commands.Cog.listener()
    async def on_ready(self):
        """Edit the live panel in place once per start, so new buttons show without a repost."""
        if self._synced:
            return
        self._synced = True
        async with self.bot.db.execute(
            "SELECT panel_channel_id, panel_header_message_id FROM guild_config WHERE panel_header_message_id IS NOT NULL"
        ) as cur:
            rows = await cur.fetchall()
        for ch_id, msg_id in rows:
            channel = self.bot.get_channel(ch_id)
            if not channel:
                continue
            has_logo = LOGO_PATH.exists()
            try:
                await channel.get_partial_message(msg_id).edit(
                    view=ClanManagementPanel(logo_url="attachment://clan_logo.png" if has_logo else None),
                    attachments=[discord.File(str(LOGO_PATH), filename="clan_logo.png")] if has_logo else [],
                )
            except discord.HTTPException as e:
                log.warning("Could not update the control panel message: %s", e)

    @app_commands.command(name="announce", description="Post a clan announcement")
    @is_mod()
    async def announce_cmd(self, interaction: discord.Interaction):
        await _send_announce_prompt(interaction)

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
