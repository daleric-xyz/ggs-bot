"""Admin panel — configure channels, roles, and integration settings."""
from datetime import datetime, timezone

import discord
from discord import app_commands
from discord.ext import commands

from bot.utils.backup import create_backup
from bot.utils.checks import is_mod, check_is_mod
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
        placeholder="📣 Announcements channel (default for announcements)",
        channel_types=[discord.ChannelType.text],
        min_values=1, max_values=1,
        row=2,
    )
    async def announcements_channel(self, interaction: discord.Interaction, select: discord.ui.ChannelSelect):
        channel = select.values[0]
        await _upsert_config(interaction, {"announcements_channel_id": channel.id})
        await interaction.response.send_message(
            embed=success(f"Announcements → {channel.mention}"), ephemeral=True
        )

    @discord.ui.select(
        cls=discord.ui.ChannelSelect,
        placeholder="📊 Polls channel (default channel for new polls)",
        channel_types=[discord.ChannelType.text],
        min_values=1, max_values=1,
        row=3,
    )
    async def polls_channel(self, interaction: discord.Interaction, select: discord.ui.ChannelSelect):
        channel = select.values[0]
        await _upsert_config(interaction, {"polls_channel_id": channel.id})
        await interaction.response.send_message(
            embed=success(f"Polls → {channel.mention}"), ephemeral=True
        )

    @discord.ui.select(
        cls=discord.ui.ChannelSelect,
        placeholder="🏅 Leaderboard channel",
        channel_types=[discord.ChannelType.text],
        min_values=1, max_values=1,
        row=4,
    )
    async def leaderboard_channel(self, interaction: discord.Interaction, select: discord.ui.ChannelSelect):
        channel = select.values[0]
        await _upsert_config(interaction, {
            "leaderboard_channel_id":      channel.id,
            "leaderboard_info_message_id": None,
            "leaderboard_message_id":      None,
        })
        await interaction.response.send_message(
            embed=success(f"Leaderboard → {channel.mention}\nUse `/points refresh` to post the initial messages."),
            ephemeral=True,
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
        placeholder="💎 Member role (granted on application approval)",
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


# ── Coffer configuration ──────────────────────────────────────────────────────

class AdminCofferView(discord.ui.View):
    """Channel selects for the clan coffer feature — each saves immediately when picked."""

    def __init__(self):
        super().__init__(timeout=180)

    @discord.ui.select(
        cls=discord.ui.ChannelSelect,
        placeholder="💰 Donation channel (members click Donate here)",
        channel_types=[discord.ChannelType.text],
        min_values=1, max_values=1,
        row=0,
    )
    async def donate_channel(self, interaction: discord.Interaction, select: discord.ui.ChannelSelect):
        channel = select.values[0]
        await _upsert_config(interaction, {"coffer_donate_channel_id": channel.id, "coffer_donate_message_id": None})
        await interaction.response.send_message(
            embed=success(f"Coffer donation channel → {channel.mention}\nUse `/post_coffer_donate_panel` to post it."),
            ephemeral=True,
        )

    @discord.ui.select(
        cls=discord.ui.ChannelSelect,
        placeholder="📜 Transaction log channel (staff only — donation review + records post here)",
        channel_types=[discord.ChannelType.text],
        min_values=1, max_values=1,
        row=1,
    )
    async def log_channel(self, interaction: discord.Interaction, select: discord.ui.ChannelSelect):
        channel = select.values[0]
        await _upsert_config(interaction, {"coffer_log_channel_id": channel.id})
        await interaction.response.send_message(embed=success(f"Coffer transaction log channel → {channel.mention}"), ephemeral=True)

    @discord.ui.select(
        cls=discord.ui.ChannelSelect,
        placeholder="📊 Coffer management panel channel (staff only)",
        channel_types=[discord.ChannelType.text],
        min_values=1, max_values=1,
        row=2,
    )
    async def panel_channel(self, interaction: discord.Interaction, select: discord.ui.ChannelSelect):
        channel = select.values[0]
        await _upsert_config(interaction, {"coffer_panel_channel_id": channel.id, "coffer_panel_message_id": None})
        await interaction.response.send_message(
            embed=success(f"Coffer management panel channel → {channel.mention}\nUse `/post_coffer_panel` to post it."),
            ephemeral=True,
        )


# ── Competition review channel configuration ──────────────────────────────────

class AdminCompView(discord.ui.View):
    """Configure the channel where Sunday competition previews are posted for review."""

    def __init__(self):
        super().__init__(timeout=180)

    @discord.ui.select(
        cls=discord.ui.ChannelSelect,
        placeholder="📋 Competition review channel (Sunday preview + Approve/Amend/Cancel buttons)",
        channel_types=[discord.ChannelType.text],
        min_values=1, max_values=1,
        row=0,
    )
    async def comp_review_channel(self, interaction: discord.Interaction, select: discord.ui.ChannelSelect):
        channel = select.values[0]
        await _upsert_config(interaction, {"comp_review_channel_id": channel.id})
        await interaction.response.send_message(
            embed=success(
                f"Competition review → {channel.mention}\n"
                "Sunday 8pm UTC previews will now be posted here."
            ),
            ephemeral=True,
        )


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
        await interaction.response.send_message(embed=success("Integrations saved — restart the bot to apply them. Values in `.env` take priority."), ephemeral=True)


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
        try:
            db_path = await create_backup(interaction.client.config.database_path)
        except Exception as e:
            await interaction.followup.send(embed=error(f"Backup failed: {e}"), ephemeral=True)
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

    @discord.ui.button(label="Coffer", style=discord.ButtonStyle.primary, emoji="💰", row=1)
    async def coffer(self, interaction: discord.Interaction, _: discord.ui.Button):
        embed = discord.Embed(
            title="💰 Configure Clan Coffer",
            description=(
                "Pick channels for the donation panel, the staff transaction log, and the "
                "coffer management panel. Selections save immediately.\n\n"
                "Once set, post the panels with `/post_coffer_donate_panel` and `/post_coffer_panel`."
            ),
            colour=GOLD,
        )
        await interaction.response.send_message(embed=embed, view=AdminCofferView(), ephemeral=True)

    @discord.ui.button(label="Competitions", style=discord.ButtonStyle.primary, emoji="🏆", row=2)
    async def competitions(self, interaction: discord.Interaction, _: discord.ui.Button):
        embed = discord.Embed(
            title="🏆 Competition Settings",
            description=(
                "Configure the channel where Sunday 8pm competition previews are posted.\n\n"
                "Mods and admins will be pinged there with an upcoming BotW/SotW preview "
                "and can Approve, Amend, or Cancel before Monday."
            ),
            colour=GOLD,
        )
        await interaction.response.send_message(embed=embed, view=AdminCompView(), ephemeral=True)

    @discord.ui.button(label="Group Finder", style=discord.ButtonStyle.primary, emoji="🔍", row=2)
    async def group_finder(self, interaction: discord.Interaction, _: discord.ui.Button):
        from bot.cogs.lfg import AdminLFGView
        embed = discord.Embed(
            title="🔍 Group Finder",
            description=(
                "**1.** Pick a channel — the Create Group panel is posted there straight away.\n"
                "**2.** Optionally pick a channel for a short note whenever a group opens.\n"
                "**3.** **Lock Typing** makes the channel buttons and threads only. **Unlock Typing** puts every "
                "role's permissions back as they were.\n\n"
                "The bot needs permission to post in the channels you pick — it tells you what to allow if anything is missing."
            ),
            colour=GOLD,
        )
        await interaction.response.send_message(embed=embed, view=AdminLFGView(), ephemeral=True)

    @discord.ui.button(label="Debug", style=discord.ButtonStyle.secondary, emoji="🔍", row=1)
    async def debug(self, interaction: discord.Interaction, _: discord.ui.Button):
        await interaction.response.defer(ephemeral=True)

        async with interaction.client.db.execute(
            "SELECT * FROM guild_config WHERE guild_id = ?", (interaction.guild_id,)
        ) as cur:
            row  = await cur.fetchone()
            cols = [d[0] for d in cur.description] if cur.description else []

        if not row:
            await interaction.followup.send(embed=error("No config found for this server."), ephemeral=True)
            return

        cfg   = dict(zip(cols, row))
        guild = interaction.guild
        me    = guild.me

        embed = discord.Embed(title="🔍 Permission Debug", colour=GOLD)
        all_ok = True

        # ── Channel checks ────────────────────────────────────────────────────
        CHANNEL_CHECKS = [
            ("events_channel_id",              "Events Announcements", ["view_channel", "send_messages", "embed_links", "attach_files"]),
            ("events_board_channel_id",         "Events Board",        ["view_channel", "send_messages", "embed_links", "manage_messages"]),
            ("announcements_channel_id",        "Announcements",       ["view_channel", "send_messages", "embed_links"]),
            ("polls_channel_id",                "Polls",               ["view_channel", "send_messages", "embed_links"]),
            ("applications_channel_id",         "Applications Panel",  ["view_channel", "send_messages", "embed_links", "attach_files"]),
            ("applications_review_channel_id",  "App Review",          ["view_channel", "send_messages", "embed_links"]),
            ("ticket_panel_channel_id",         "Ticket Panel",        ["view_channel", "send_messages", "embed_links", "attach_files"]),
            ("ticket_log_channel_id",           "Ticket Logs",         ["view_channel", "send_messages", "embed_links", "attach_files"]),
            ("coffer_donate_channel_id",        "Coffer Donate",       ["view_channel", "send_messages", "embed_links"]),
            ("coffer_log_channel_id",           "Coffer Log",          ["view_channel", "send_messages", "embed_links", "attach_files"]),
            ("coffer_panel_channel_id",         "Coffer Panel",        ["view_channel", "send_messages", "embed_links"]),
            ("comp_review_channel_id",          "Comp Review",         ["view_channel", "send_messages", "embed_links"]),
        ]

        for key, label, perms in CHANNEL_CHECKS:
            channel_id = cfg.get(key)
            if not channel_id:
                embed.add_field(name=f"⚠️ {label}", value="Not configured", inline=True)
                continue
            ch = guild.get_channel(int(channel_id))
            if not ch:
                embed.add_field(name=f"❌ {label}", value=f"Channel not found\n`{channel_id}`", inline=True)
                all_ok = False
                continue
            bp      = ch.permissions_for(me)
            missing = [p for p in perms if not getattr(bp, p, False)]
            if missing:
                all_ok = False
                embed.add_field(
                    name=f"❌ {label}",
                    value=f"{ch.mention}\nMissing: {', '.join(p.replace('_', ' ').title() for p in missing)}",
                    inline=True,
                )
            else:
                embed.add_field(name=f"✅ {label}", value=ch.mention, inline=True)

        # ── Ticket category ───────────────────────────────────────────────────
        cat_id = cfg.get("tickets_category_id")
        if cat_id:
            cat = guild.get_channel(int(cat_id))
            if not cat:
                embed.add_field(name="❌ Ticket Category", value=f"Not found\n`{cat_id}`", inline=True)
                all_ok = False
            else:
                bp      = cat.permissions_for(me)
                needed  = ["view_channel", "manage_channels", "send_messages", "embed_links", "manage_messages"]
                missing = [p for p in needed if not getattr(bp, p, False)]
                if missing:
                    all_ok = False
                    embed.add_field(
                        name="❌ Ticket Category",
                        value=f"**{cat.name}**\nMissing: {', '.join(p.replace('_', ' ').title() for p in missing)}",
                        inline=True,
                    )
                else:
                    embed.add_field(name="✅ Ticket Category", value=f"**{cat.name}**", inline=True)
        else:
            embed.add_field(name="⚠️ Ticket Category", value="Not configured", inline=True)

        # ── Role hierarchy checks ─────────────────────────────────────────────
        bot_top = me.top_role.position
        for key, label in [("non_member_role_id", "Non-Member Role"), ("member_role_id", "Member Role")]:
            role_id = cfg.get(key)
            if not role_id:
                embed.add_field(name=f"⚠️ {label}", value="Not configured", inline=True)
                continue
            role = guild.get_role(int(role_id))
            if not role:
                embed.add_field(name=f"❌ {label}", value=f"Role not found\n`{role_id}`", inline=True)
                all_ok = False
            elif role.position >= bot_top:
                all_ok = False
                embed.add_field(
                    name=f"❌ {label}",
                    value=f"{role.mention}\nBot role is too low — move **{me.top_role.name}** above this role",
                    inline=True,
                )
            else:
                embed.add_field(name=f"✅ {label}", value=role.mention, inline=True)

        embed.set_footer(text="✅ Everything looks good!" if all_ok else "❌ Fix the issues above, then run debug again.")
        await interaction.followup.send(embed=embed, ephemeral=True)

    @discord.ui.button(label="View Config", style=discord.ButtonStyle.secondary, emoji="📋", row=1)
    async def view_config(self, interaction: discord.Interaction, _: discord.ui.Button):
        await interaction.response.defer(ephemeral=True)
        async with interaction.client.db.execute(
            "SELECT * FROM guild_config WHERE guild_id = ?", (interaction.guild_id,)
        ) as cur:
            row  = await cur.fetchone()
            cols = [d[0] for d in cur.description] if cur.description else []

        if not row:
            await interaction.followup.send(
                embed=discord.Embed(
                    title="⚙️ Current Config",
                    description="No config set yet. Use the buttons above to configure.",
                    colour=GOLD,
                ),
                ephemeral=True,
            )
            return

        skip = {
            "guild_id", "events_board_message_id", "leaderboard_message_id",
            "leaderboard_info_message_id", "panel_header_message_id",
            "panel_events_message_id", "panel_comp_message_id",
            "panel_polls_message_id", "panel_announce_message_id",
            "lfg_panel_message_id", "lfg_lock_state",
        }
        fields = []
        for k, v in zip(cols, row):
            if k in skip:
                continue
            if v and k.endswith("_channel_id"):
                ch = interaction.guild.get_channel(int(v))
                display = ch.mention if ch else str(v)
            elif v and k.endswith("_role_id"):
                ro = interaction.guild.get_role(int(v))
                display = ro.mention if ro else str(v)
            else:
                display = str(v) if v is not None else "—"
            fields.append((k.replace("_", " ").title(), display))

        # Discord max 25 fields per embed — split into pages
        embeds = []
        for i in range(0, max(1, len(fields)), 25):
            chunk = fields[i:i + 25]
            emb   = discord.Embed(title="⚙️ Current Config" if i == 0 else "", colour=GOLD)
            for name, value in chunk:
                emb.add_field(name=name, value=value, inline=True)
            embeds.append(emb)

        await interaction.followup.send(embeds=embeds, ephemeral=True)


class Admin(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.ctx_menu = app_commands.ContextMenu(name="Edit Message", callback=self._edit_message_ctx)
        bot.tree.add_command(self.ctx_menu)

    def cog_unload(self):
        self.bot.tree.remove_command(self.ctx_menu.name, type=self.ctx_menu.type)

    async def _edit_message_ctx(self, interaction: discord.Interaction, message: discord.Message):
        if not await check_is_mod(interaction):
            await interaction.response.send_message(embed=error("Mod access required."), ephemeral=True)
            return
        if message.author.id != interaction.client.user.id:
            await interaction.response.send_message(embed=error("Can only edit messages posted by this bot."), ephemeral=True)
            return

        if message.embeds:
            emb = message.embeds[0]
            await interaction.response.send_modal(
                _EditEmbedModal(message, emb.title or "", emb.description or "")
            )
            return

        # LayoutView / Components v2 — extract all TextDisplay content
        texts = [t for t in _extract_text(message.components) if not t.startswith("-#")]
        current = "\n\n".join(texts)
        await interaction.response.send_modal(_EditMessageModal(message, current))

    @app_commands.command(name="admin", description="Open the clan bot admin panel")
    @is_mod()
    async def admin(self, interaction: discord.Interaction):
        embed = discord.Embed(
            title="⚙️ Admin Panel",
            description="Configure the bot for this server.",
            colour=GOLD,
        )
        await interaction.response.send_message(embed=embed, view=AdminPanel(), ephemeral=True)


# ── Generic message editor ────────────────────────────────────────────────────

def _extract_text(components) -> list[str]:
    """Recursively pull TextDisplay content strings out of a component tree."""
    texts = []
    for comp in components or []:
        content = getattr(comp, "content", None)
        if isinstance(content, str):
            texts.append(content)
        for attr in ("children", "components", "accessory"):
            child = getattr(comp, attr, None)
            if child is None:
                continue
            if isinstance(child, list):
                texts.extend(_extract_text(child))
            else:
                texts.extend(_extract_text([child]))
    return texts


class _EditMessageModal(discord.ui.Modal, title="Edit Message"):
    content = discord.ui.TextInput(
        label="Content",
        style=discord.TextStyle.paragraph,
        max_length=4000,
        required=True,
    )

    def __init__(self, target: discord.Message, current: str):
        super().__init__()
        self.target = target
        self.content.default = current[:4000] if current else ""

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        new_text = self.content.value.strip()
        try:
            if self.target.embeds:
                old = self.target.embeds[0]
                new_embed = old.copy()
                new_embed.description = new_text
                await self.target.edit(embeds=[new_embed])
            else:
                # LayoutView — rebuild as a simple container preserving the text
                from bot.utils.containers import _rebuild_with_text
                view = _rebuild_with_text(self.target, new_text)
                await self.target.edit(view=view)
        except discord.Forbidden:
            await interaction.followup.send(embed=error("Missing permission to edit that message."), ephemeral=True)
            return
        except Exception as e:
            await interaction.followup.send(embed=error(f"Failed to edit: {e}"), ephemeral=True)
            return
        await interaction.followup.send(embed=success("Message updated."), ephemeral=True)


class _EditEmbedModal(discord.ui.Modal, title="Edit Message"):
    emb_title = discord.ui.TextInput(label="Title", max_length=256, required=False)
    emb_body  = discord.ui.TextInput(
        label="Body",
        style=discord.TextStyle.paragraph,
        max_length=4000,
        required=False,
    )

    def __init__(self, target: discord.Message, current_title: str, current_body: str):
        super().__init__()
        self.target = target
        self.emb_title.default = current_title[:256] if current_title else ""
        self.emb_body.default  = current_body[:4000]  if current_body  else ""

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        old = self.target.embeds[0]
        new_embed = old.copy()
        if self.emb_title.value:
            new_embed.title = self.emb_title.value.strip()
        if self.emb_body.value:
            new_embed.description = self.emb_body.value.strip()
        try:
            await self.target.edit(embeds=[new_embed])
        except discord.Forbidden:
            await interaction.followup.send(embed=error("Missing permission to edit that message."), ephemeral=True)
            return
        await interaction.followup.send(embed=success("Message updated."), ephemeral=True)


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
