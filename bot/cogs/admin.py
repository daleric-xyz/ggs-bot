"""Admin panel — configure channels, roles, and integration settings."""
from datetime import datetime, timezone
from pathlib import Path

import discord
from discord import app_commands
from discord.ext import commands

from bot.utils.checks import is_mod
from bot.utils.embeds import GOLD, error, success


# ── Channel configuration ─────────────────────────────────────────────────────

class AdminChannelView(discord.ui.View):
    """Three channel selects — each saves immediately when picked."""

    def __init__(self):
        super().__init__(timeout=180)

    @discord.ui.select(
        cls=discord.ui.ChannelSelect,
        placeholder="📢 Events announcements channel",
        channel_types=[discord.ChannelType.text],
        min_values=1, max_values=1,
        row=0,
    )
    async def events_channel(self, interaction: discord.Interaction, select: discord.ui.ChannelSelect):
        channel = select.values[0]
        await _upsert_config(interaction, {"events_channel_id": channel.id})
        await interaction.response.send_message(
            embed=success(f"Events announcements → {channel.mention}"), ephemeral=True
        )

    @discord.ui.select(
        cls=discord.ui.ChannelSelect,
        placeholder="📅 Events board channel (30-day schedule)",
        channel_types=[discord.ChannelType.text],
        min_values=1, max_values=1,
        row=1,
    )
    async def board_channel(self, interaction: discord.Interaction, select: discord.ui.ChannelSelect):
        channel = select.values[0]
        await _upsert_config(interaction, {
            "events_board_channel_id": channel.id,
            "events_board_message_id": None,
        })
        await interaction.response.send_message(
            embed=success(f"Events board → {channel.mention}"), ephemeral=True
        )
        await interaction.client.get_cog("Events").refresh_board(interaction.guild)

    @discord.ui.select(
        cls=discord.ui.ChannelSelect,
        placeholder="⏰ Reminders channel (24h / 1h / 10min pings)",
        channel_types=[discord.ChannelType.text],
        min_values=1, max_values=1,
        row=2,
    )
    async def reminders_channel(self, interaction: discord.Interaction, select: discord.ui.ChannelSelect):
        channel = select.values[0]
        await _upsert_config(interaction, {"reminders_channel_id": channel.id})
        await interaction.response.send_message(
            embed=success(f"Reminders → {channel.mention}"), ephemeral=True
        )

    @discord.ui.select(
        cls=discord.ui.ChannelSelect,
        placeholder="📣 Announcements channel (default for announcements)",
        channel_types=[discord.ChannelType.text],
        min_values=1, max_values=1,
        row=3,
    )
    async def announcements_channel(self, interaction: discord.Interaction, select: discord.ui.ChannelSelect):
        channel = select.values[0]
        await _upsert_config(interaction, {"announcements_channel_id": channel.id})
        await interaction.response.send_message(
            embed=success(f"Announcements → {channel.mention}"), ephemeral=True
        )


# ── Role configuration ────────────────────────────────────────────────────────

class AdminRoleView(discord.ui.View):
    """Four role selects — each saves immediately when picked."""

    def __init__(self):
        super().__init__(timeout=180)

    @discord.ui.select(
        cls=discord.ui.RoleSelect,
        placeholder="🛡️ Mod role (can use all clan bot commands)",
        min_values=1, max_values=1,
        row=0,
    )
    async def mod_role(self, interaction: discord.Interaction, select: discord.ui.RoleSelect):
        role = select.values[0]
        await _upsert_config(interaction, {"mod_role_id": role.id})
        await interaction.response.send_message(embed=success(f"Mod role → {role.mention}"), ephemeral=True)

    @discord.ui.select(
        cls=discord.ui.RoleSelect,
        placeholder="👑 Admin role (optional, also grants mod access)",
        min_values=1, max_values=1,
        row=1,
    )
    async def admin_role(self, interaction: discord.Interaction, select: discord.ui.RoleSelect):
        role = select.values[0]
        await _upsert_config(interaction, {"admin_role_id": role.id})
        await interaction.response.send_message(embed=success(f"Admin role → {role.mention}"), ephemeral=True)

    @discord.ui.select(
        cls=discord.ui.RoleSelect,
        placeholder="🚫 Non-Member role (removed on application approval)",
        min_values=1, max_values=1,
        row=2,
    )
    async def non_member_role(self, interaction: discord.Interaction, select: discord.ui.RoleSelect):
        role = select.values[0]
        await _upsert_config(interaction, {"non_member_role_id": role.id})
        await interaction.response.send_message(embed=success(f"Non-Member role → {role.mention}"), ephemeral=True)

    @discord.ui.select(
        cls=discord.ui.RoleSelect,
        placeholder="💎 Member role (Sapphire — granted on application approval)",
        min_values=1, max_values=1,
        row=3,
    )
    async def member_role(self, interaction: discord.Interaction, select: discord.ui.RoleSelect):
        role = select.values[0]
        await _upsert_config(interaction, {"member_role_id": role.id})
        await interaction.response.send_message(embed=success(f"Member role → {role.mention}"), ephemeral=True)


# ── Applications & tickets configuration ──────────────────────────────────────

class AdminAppTicketView(discord.ui.View):
    """Channel and category selects for the application and ticket systems."""

    def __init__(self):
        super().__init__(timeout=180)

    @discord.ui.select(
        cls=discord.ui.ChannelSelect,
        placeholder="📋 Applications panel channel (where members click Apply)",
        channel_types=[discord.ChannelType.text],
        min_values=1, max_values=1,
        row=0,
    )
    async def applications_channel(self, interaction: discord.Interaction, select: discord.ui.ChannelSelect):
        channel = select.values[0]
        await _upsert_config(interaction, {"applications_channel_id": channel.id})
        await interaction.response.send_message(embed=success(f"Applications panel channel → {channel.mention}"), ephemeral=True)

    @discord.ui.select(
        cls=discord.ui.ChannelSelect,
        placeholder="🔍 Applications review channel (staff only — submitted applications post here)",
        channel_types=[discord.ChannelType.text],
        min_values=1, max_values=1,
        row=1,
    )
    async def applications_review_channel(self, interaction: discord.Interaction, select: discord.ui.ChannelSelect):
        channel = select.values[0]
        await _upsert_config(interaction, {"applications_review_channel_id": channel.id})
        await interaction.response.send_message(embed=success(f"Applications review channel → {channel.mention}"), ephemeral=True)

    @discord.ui.select(
        cls=discord.ui.ChannelSelect,
        placeholder="🎫 Ticket panel channel (where members open tickets)",
        channel_types=[discord.ChannelType.text],
        min_values=1, max_values=1,
        row=2,
    )
    async def ticket_panel_channel(self, interaction: discord.Interaction, select: discord.ui.ChannelSelect):
        channel = select.values[0]
        await _upsert_config(interaction, {"ticket_panel_channel_id": channel.id})
        await interaction.response.send_message(embed=success(f"Ticket panel channel → {channel.mention}"), ephemeral=True)

    @discord.ui.select(
        cls=discord.ui.ChannelSelect,
        placeholder="📄 Ticket transcripts channel (HTML transcripts saved here)",
        channel_types=[discord.ChannelType.text],
        min_values=1, max_values=1,
        row=3,
    )
    async def ticket_log_channel(self, interaction: discord.Interaction, select: discord.ui.ChannelSelect):
        channel = select.values[0]
        await _upsert_config(interaction, {"ticket_log_channel_id": channel.id})
        await interaction.response.send_message(embed=success(f"Ticket transcripts channel → {channel.mention}"), ephemeral=True)

    @discord.ui.select(
        cls=discord.ui.ChannelSelect,
        placeholder="📁 Ticket channels category (new ticket channels created here)",
        channel_types=[discord.ChannelType.category],
        min_values=1, max_values=1,
        row=4,
    )
    async def tickets_category(self, interaction: discord.Interaction, select: discord.ui.ChannelSelect):
        category = select.values[0]
        await _upsert_config(interaction, {"tickets_category_id": category.id})
        await interaction.response.send_message(embed=success(f"Tickets category → **{category.name}**"), ephemeral=True)


# ── Integrations configuration ────────────────────────────────────────────────

class AdminIntegrationsModal(discord.ui.Modal, title="Configure Integrations"):
    wom_group_id = discord.ui.TextInput(label="WOM Group ID",        required=False)
    temple_id    = discord.ui.TextInput(label="TempleOSRS Group ID", required=False)

    async def on_submit(self, interaction: discord.Interaction):
        updates = {}
        if self.wom_group_id.value.strip():
            updates["wom_group_id"]    = int(self.wom_group_id.value.strip())
        if self.temple_id.value.strip():
            updates["temple_group_id"] = int(self.temple_id.value.strip())

        if not updates:
            await interaction.response.send_message(embed=error("No values provided."), ephemeral=True)
            return

        await _upsert_config(interaction, updates)
        await interaction.response.send_message(embed=success("Integrations updated."), ephemeral=True)


# ── Post control panel ────────────────────────────────────────────────────────

class PostPanelView(discord.ui.View):
    def __init__(self, current_channel: discord.TextChannel | None = None):
        super().__init__(timeout=180)
        self.current_channel = current_channel
        if current_channel:
            btn = discord.ui.Button(
                label=f"Repost to #{current_channel.name}",
                style=discord.ButtonStyle.success,
                emoji="🔄",
                row=1,
            )
            btn.callback = self._on_repost
            self.add_item(btn)

    @discord.ui.select(
        cls=discord.ui.ChannelSelect,
        placeholder="Change channel",
        channel_types=[discord.ChannelType.text],
        min_values=1, max_values=1,
        row=0,
    )
    async def channel_select(self, interaction: discord.Interaction, select: discord.ui.ChannelSelect):
        channel = interaction.guild.get_channel(select.values[0].id)
        if not channel:
            await interaction.response.send_message(embed=error("Channel not found."), ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        await interaction.client.get_cog("Panel").post_panels(channel)
        await interaction.followup.send(
            embed=success(f"Control panel posted to {channel.mention}."), ephemeral=True
        )

    async def _on_repost(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        await interaction.client.get_cog("Panel").post_panels(self.current_channel)
        await interaction.followup.send(
            embed=success(f"Control panel reposted to {self.current_channel.mention}."), ephemeral=True
        )


# ── Admin panel ───────────────────────────────────────────────────────────────

class AdminPanel(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=120)

    @discord.ui.button(label="Channels", style=discord.ButtonStyle.primary, emoji="📢")
    async def channels(self, interaction: discord.Interaction, _: discord.ui.Button):
        embed = discord.Embed(
            title="📢 Configure Channels",
            description="Pick a channel from each dropdown. Selections save immediately.",
            colour=GOLD,
        )
        await interaction.response.send_message(embed=embed, view=AdminChannelView(), ephemeral=True)

    @discord.ui.button(label="Roles", style=discord.ButtonStyle.primary, emoji="🛡️")
    async def roles(self, interaction: discord.Interaction, _: discord.ui.Button):
        embed = discord.Embed(
            title="🛡️ Configure Roles",
            description="Pick roles from the dropdowns. Selections save immediately.",
            colour=GOLD,
        )
        await interaction.response.send_message(embed=embed, view=AdminRoleView(), ephemeral=True)

    @discord.ui.button(label="Integrations", style=discord.ButtonStyle.primary, emoji="🔗")
    async def integrations(self, interaction: discord.Interaction, _: discord.ui.Button):
        await interaction.response.send_modal(AdminIntegrationsModal())

    @discord.ui.button(label="Post Control Panel", style=discord.ButtonStyle.success, emoji="📌")
    async def post_panel(self, interaction: discord.Interaction, _: discord.ui.Button):
        async with interaction.client.db.execute(
            "SELECT panel_channel_id FROM guild_config WHERE guild_id = ?",
            (interaction.guild_id,),
        ) as cur:
            row = await cur.fetchone()

        channel_id = row[0] if row else None
        channel    = interaction.guild.get_channel(channel_id) if channel_id else None

        if channel:
            desc = (
                f"Panel is currently posted in {channel.mention}.\n"
                "Click **Repost** to refresh it, or pick a different channel below."
            )
        else:
            desc = "Select the channel to post the control panel in."

        embed = discord.Embed(title="📌 Post Control Panel", description=desc, colour=GOLD)
        await interaction.response.send_message(embed=embed, view=PostPanelView(channel), ephemeral=True)

    @discord.ui.button(label="Backup DB", style=discord.ButtonStyle.secondary, emoji="💾", row=1)
    async def backup_db(self, interaction: discord.Interaction, _: discord.ui.Button):
        await interaction.response.defer(ephemeral=True)
        db_path = Path(interaction.client.config.database_path)
        if not db_path.exists():
            await interaction.followup.send(embed=error("Database file not found."), ephemeral=True)
            return
        now      = datetime.now(timezone.utc)
        filename = f"ggs-backup-{now.strftime('%Y%m%d-%H%M%S')}.db"
        await interaction.followup.send(
            embed=success(f"Database backup — {now.strftime('%d %b %Y, %H:%M UTC')}"),
            file=discord.File(str(db_path), filename=filename),
            ephemeral=True,
        )

    @discord.ui.button(label="Applications & Tickets", style=discord.ButtonStyle.primary, emoji="📋", row=1)
    async def app_ticket(self, interaction: discord.Interaction, _: discord.ui.Button):
        embed = discord.Embed(
            title="📋 Applications & Tickets",
            description="Configure channels for the application and ticket systems. Selections save immediately.",
            colour=GOLD,
        )
        await interaction.response.send_message(embed=embed, view=AdminAppTicketView(), ephemeral=True)

    @discord.ui.button(label="View Config", style=discord.ButtonStyle.secondary, emoji="📋", row=1)
    async def view_config(self, interaction: discord.Interaction, _: discord.ui.Button):
        async with interaction.client.db.execute(
            "SELECT * FROM guild_config WHERE guild_id = ?", (interaction.guild_id,)
        ) as cur:
            row  = await cur.fetchone()
            cols = [d[0] for d in cur.description] if cur.description else []

        embed = discord.Embed(title="⚙️ Current Config", colour=GOLD)
        if row:
            skip = {
                "guild_id", "events_board_message_id", "panel_header_message_id",
                "panel_events_message_id", "panel_comp_message_id",
                "panel_polls_message_id", "panel_announce_message_id",
            }
            for k, v in zip(cols, row):
                if k in skip:
                    continue
                # Resolve channel/role IDs to mentions where possible
                if v and k.endswith("_channel_id"):
                    ch = interaction.guild.get_channel(int(v))
                    display = ch.mention if ch else str(v)
                elif v and k.endswith("_role_id"):
                    ro = interaction.guild.get_role(int(v))
                    display = ro.mention if ro else str(v)
                else:
                    display = str(v) if v is not None else "—"
                embed.add_field(name=k.replace("_", " ").title(), value=display, inline=True)
        else:
            embed.description = "No config set yet. Use the buttons above to configure."
        await interaction.response.send_message(embed=embed, ephemeral=True)


class Admin(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="admin", description="Open the clan bot admin panel")
    @is_mod()
    async def admin(self, interaction: discord.Interaction):
        embed = discord.Embed(
            title="⚙️ Admin Panel",
            description="Configure the bot for this server.",
            colour=GOLD,
        )
        await interaction.response.send_message(embed=embed, view=AdminPanel(), ephemeral=True)


async def _upsert_config(interaction: discord.Interaction, updates: dict) -> None:
    db   = interaction.client.db
    cols = ", ".join(updates.keys())
    placeholders = ", ".join("?" for _ in updates)
    on_conflict  = ", ".join(f"{k} = excluded.{k}" for k in updates)
    await db.execute(
        f"""
        INSERT INTO guild_config (guild_id, {cols})
        VALUES (?, {placeholders})
        ON CONFLICT(guild_id) DO UPDATE SET {on_conflict}
        """,
        (interaction.guild_id, *updates.values()),
    )
    await db.commit()


async def setup(bot: commands.Bot):
    await bot.add_cog(Admin(bot))
