"""Clan application system — persistent panel, two-step modal, staff review with approve/deny/ticket."""
import json
import logging
from datetime import datetime, timezone
from pathlib import Path

import discord
from discord import app_commands
from discord.ext import commands

from bot.utils.checks import is_mod, check_is_mod
from bot.utils.embeds import GOLD, error, success
from bot.utils.rsn import member_name, set_link, valid_rsn

log = logging.getLogger("ggs-bot")

LOGO_PATH        = Path("assets/clan_logo.png")
APPLICATION_NAME = "GGs Clan Application"
REVIEW_PING_ROLES = (1252196010718138429, 1225120722968383608)

QUESTIONS = [
    "What is your Runescape username?",
    "What is your time zone?",
    "What is your total level?",
    "What level of PvM experience do you have?",
    "What clan events interest you and how did you hear about us?",
]


# ── Review embed ───────────────────────────────────────────────────────────────

def _review_embed(
    user: discord.Member | discord.User,
    answers: list[str],
    submitted_at: int,
    duration: int,
    status: str = "pending",
    reviewer: discord.Member | None = None,
) -> discord.Embed:
    colour = {"pending": GOLD, "approved": 0x57F287, "denied": 0xED4245}.get(status, GOLD)
    icon   = {"pending": "📋",  "approved": "✅",       "denied": "❌"}.get(status, "📋")

    embed = discord.Embed(title=f"{icon} {user.display_name}'s Clan Application", colour=colour)
    embed.set_thumbnail(url=user.display_avatar.url)

    for i, question in enumerate(QUESTIONS):
        embed.add_field(name=f"{i + 1}. {question}", value=answers[i] if i < len(answers) else "—", inline=False)

    joined_at = getattr(user, "joined_at", None)
    embed.add_field(
        name="Submission Stats",
        value=(
            f"UserID: `{user.id}`\n"
            f"Username: `{user.name}`\n"
            f"User: {user.mention}\n"
            f"Duration: {duration}s\n"
            + (f"Joined guild: {discord.utils.format_dt(joined_at, 'R')}\n" if joined_at else "")
            + f"Submitted: {discord.utils.format_dt(datetime.fromtimestamp(submitted_at, tz=timezone.utc), 'R')}"
        ),
        inline=False,
    )

    if reviewer:
        embed.add_field(name="Reviewed By", value=reviewer.mention, inline=False)

    if status != "pending":
        embed.set_footer(text="✅ Application Approved" if status == "approved" else "❌ Application Denied")

    return embed


# ── Application panel (persistent) ────────────────────────────────────────────

class ApplicationPanelView(discord.ui.LayoutView):
    def __init__(self, logo_url: str | None = None):
        super().__init__(timeout=None)

        apply_btn          = discord.ui.Button(
            label="Apply Now", style=discord.ButtonStyle.success,
            emoji="📋", custom_id="app:panel:apply",
        )
        apply_btn.callback = self._on_apply

        header_text = discord.ui.TextDisplay(
            "# GGs Clan Application\n"
            "Think you've got what it takes to join the clan? "
            "Click **Apply Now** to submit your application — our staff team reviews every submission and will get back to you as soon as possible.\n\n"
            "-# Make sure your Discord DMs are open so we can send you the outcome."
        )
        header = (
            discord.ui.Section(header_text, accessory=discord.ui.Thumbnail(media=logo_url))
            if logo_url else header_text
        )

        self.add_item(discord.ui.Container(
            header,
            discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
            discord.ui.ActionRow(apply_btn),
            accent_colour=GOLD,
        ))

    async def _on_apply(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)

        async with interaction.client.db.execute(
            "SELECT id FROM applications WHERE guild_id = ? AND user_id = ? AND status = 'pending'",
            (interaction.guild_id, interaction.user.id),
        ) as cur:
            if await cur.fetchone():
                await interaction.followup.send(
                    embed=error("You already have a pending application — please wait for the team to review it."),
                    ephemeral=True,
                )
                return

        embed = discord.Embed(
            title="📋 GGs Clan Application",
            description=(
                "Are you sure you want to apply to join the GGs clan?\n\n"
                "You'll be asked **5 short questions** — "
                "our staff team reviews every application personally.\n\n"
                "-# Click **Cancel** at any time if you change your mind."
            ),
            colour=GOLD,
        )
        await interaction.followup.send(embed=embed, view=_ConfirmView(), ephemeral=True)


# ── Confirmation ───────────────────────────────────────────────────────────────

class _ConfirmView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=300)

    @discord.ui.button(label="Begin Application", style=discord.ButtonStyle.success, emoji="📋")
    async def begin(self, interaction: discord.Interaction, _: discord.ui.Button):
        started_at = int(datetime.now(timezone.utc).timestamp())
        await interaction.response.send_modal(_ApplicationModal(started_at))

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary, emoji="✖️")
    async def cancel(self, interaction: discord.Interaction, _: discord.ui.Button):
        await interaction.response.edit_message(
            embed=discord.Embed(description="Application cancelled.", colour=0xED4245), view=None
        )


# ── Application modal ──────────────────────────────────────────────────────────

class _ApplicationModal(discord.ui.Modal, title="GGs Clan Application"):
    q1 = discord.ui.TextInput(label="What is your Runescape username?",                 placeholder="e.g. Zezima",   max_length=12)
    q2 = discord.ui.TextInput(label="What is your time zone?",                          placeholder="e.g. GMT, EST", max_length=50)
    q3 = discord.ui.TextInput(label="What is your total level?",                        placeholder="e.g. 2277",     max_length=10)
    q4 = discord.ui.TextInput(label="What level of PvM experience do you have?",        style=discord.TextStyle.paragraph, max_length=500)
    q5 = discord.ui.TextInput(label="Events interest & how did you hear about us?",     style=discord.TextStyle.paragraph, max_length=500)

    def __init__(self, started_at: int):
        super().__init__()
        self.started_at = started_at

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        now      = int(datetime.now(timezone.utc).timestamp())
        duration = now - self.started_at
        answers  = [self.q1.value.strip(), self.q2.value.strip(), self.q3.value.strip(),
                    self.q4.value.strip(), self.q5.value.strip()]

        db = interaction.client.db
        async with db.execute(
            "INSERT INTO applications (guild_id, user_id, rs_username, answers, duration_seconds) VALUES (?, ?, ?, ?, ?)",
            (interaction.guild_id, interaction.user.id, answers[0], json.dumps(answers), duration),
        ) as cur:
            app_id = cur.lastrowid
        await db.commit()

        async with db.execute(
            "SELECT applications_review_channel_id FROM guild_config WHERE guild_id = ?",
            (interaction.guild_id,),
        ) as cur:
            cfg = await cur.fetchone()

        if cfg and cfg[0]:
            review_ch = interaction.guild.get_channel(cfg[0])
            if review_ch:
                embed   = _review_embed(interaction.user, answers, now, duration)
                view    = ApplicationReviewView(app_id)
                pings   = " ".join(f"<@&{r}>" for r in REVIEW_PING_ROLES)
                msg     = await review_ch.send(content=pings, embed=embed, view=view)
                interaction.client.add_view(view, message_id=msg.id)
                await db.execute("UPDATE applications SET review_message_id = ? WHERE id = ?", (msg.id, app_id))
                await db.commit()

        log.info("Application submitted: user=%s rs_username=%s guild=%s duration=%ds",
                 interaction.user, answers[0], interaction.guild_id, duration)
        await interaction.followup.send(
            embed=success("Your application has been submitted! Our team will review it and get back to you soon."),
            ephemeral=True,
        )

        try:
            await interaction.user.send(embed=discord.Embed(
                title="✅ Application Submitted",
                description=(
                    "Thanks for applying to join **GGs**! "
                    "Our staff team will review your application and get back to you via DM as soon as possible."
                ),
                colour=GOLD,
            ))
        except discord.Forbidden:
            pass


# ── Staff review view (persistent) ────────────────────────────────────────────

async def _register_rsn(interaction: discord.Interaction, user_id: int, rsn: str) -> list[str]:
    """Link an approved applicant's RSN and add it to the WOM group. Returns a line per step for staff."""
    bot = interaction.client
    if not valid_rsn(rsn):
        return [f"⚠️ **{rsn}** isn't a valid RSN, so it wasn't linked or added to WOM. Use **Link RSN** on the control panel."]

    holder = await set_link(bot.db, interaction.guild_id, user_id, rsn, "application")
    lines  = [
        f"⚠️ **{rsn}** is already linked to **{member_name(interaction.guild, holder)}**, so it wasn't linked." if holder
        else f"🔗 Linked to **{rsn}**."
    ]
    if not bot.wom:
        return lines
    try:
        added = await bot.wom.add_member(rsn)
        lines.append("📈 Added to the WOM group." if added else "📈 Already in the WOM group.")
        log.info("WOM group: %s %s", rsn, "added" if added else "already a member")
    except Exception as e:
        log.error("Could not add %s to the WOM group: %s", rsn, e)
        lines.append(f"⚠️ Couldn't add them to the WOM group — please add them by hand.\n`{e}`")
    return lines


class ApplicationReviewView(discord.ui.View):
    def __init__(self, app_id: int):
        super().__init__(timeout=None)
        self.app_id = app_id

        for label, emoji, style, suffix, cb in [
            ("Approve",     "✅", discord.ButtonStyle.success, "approve", self._approve),
            ("Deny",        "❌", discord.ButtonStyle.danger,  "deny",    self._deny),
            ("Open Ticket", "🎫", discord.ButtonStyle.primary, "ticket",  self._ticket),
        ]:
            btn          = discord.ui.Button(label=label, emoji=emoji, style=style, custom_id=f"app:{suffix}:{app_id}")
            btn.callback = cb
            self.add_item(btn)

    def _disable_all(self) -> None:
        for child in self.children:
            child.disabled = True

    async def _approve(self, interaction: discord.Interaction):
        if not await check_is_mod(interaction):
            await interaction.response.send_message(embed=error("Mod access required."), ephemeral=True)
            return

        async with interaction.client.db.execute(
            "SELECT user_id, answers, submitted_at, duration_seconds, status FROM applications WHERE id = ?",
            (self.app_id,),
        ) as cur:
            row = await cur.fetchone()

        if not row or row[4] != "pending":
            await interaction.response.send_message(embed=error("This application has already been reviewed."), ephemeral=True)
            return

        user_id, answers_json, submitted_at, duration, _ = row
        answers = json.loads(answers_json)
        db      = interaction.client.db

        await interaction.response.defer()
        async with db.execute(
            "UPDATE applications SET status = 'approved', reviewer_id = ? WHERE id = ? AND status = 'pending'",
            (interaction.user.id, self.app_id),
        ) as cur:
            claimed = cur.rowcount
        await db.commit()
        if not claimed:
            await interaction.followup.send(embed=error("This application has already been reviewed."), ephemeral=True)
            return

        async with db.execute(
            "SELECT non_member_role_id, member_role_id FROM guild_config WHERE guild_id = ?",
            (interaction.guild_id,),
        ) as cur:
            cfg = await cur.fetchone()

        member = interaction.guild.get_member(user_id)
        if not member:
            try:
                member = await interaction.guild.fetch_member(user_id)
            except discord.NotFound:
                log.warning("Application approved but member %s not found in guild", user_id)

        if member:
            if cfg:
                nm_role  = interaction.guild.get_role(cfg[0]) if cfg[0] else None
                mem_role = interaction.guild.get_role(cfg[1]) if cfg[1] else None
                if not nm_role and cfg[0]:
                    log.warning("Non-member role %s not found in guild", cfg[0])
                if not mem_role and cfg[1]:
                    log.warning("Member role %s not found in guild", cfg[1])
                try:
                    if nm_role:
                        await member.remove_roles(nm_role, reason="Clan application approved")
                    if mem_role:
                        await member.add_roles(mem_role, reason="Clan application approved")
                    log.info("Roles updated for %s: removed=%s added=%s", member, nm_role, mem_role)
                except discord.Forbidden as e:
                    log.error("Failed to update roles for %s (check bot role hierarchy / Manage Roles): %s", member, e)
                except discord.HTTPException as e:
                    log.error("HTTP error updating roles for %s: %s", member, e)
            else:
                log.warning("No guild config — non_member_role_id / member_role_id not configured")
            try:
                await member.send(embed=discord.Embed(
                    description=(
                        f"Your application for `{APPLICATION_NAME}` has been accepted by {interaction.user.mention}.\n"
                        "Feel free to browse through the Discord channels, and let us know if you have any questions or concerns!"
                    ),
                    colour=0x57F287,
                ))
            except discord.Forbidden:
                pass

        user  = member or await interaction.client.fetch_user(user_id)
        embed = _review_embed(user, answers, submitted_at, duration, status="approved", reviewer=interaction.user)
        self._disable_all()
        log.info("Application approved: app_id=%s user=%s reviewer=%s", self.app_id, user_id, interaction.user)
        await interaction.edit_original_response(embed=embed, view=self)
        await interaction.followup.send(
            embed=discord.Embed(
                title="✅ Application Approved",
                description="\n".join(await _register_rsn(interaction, user_id, answers[0])),
                colour=GOLD,
            ),
            ephemeral=True,
        )

    async def _deny(self, interaction: discord.Interaction):
        if not await check_is_mod(interaction):
            await interaction.response.send_message(embed=error("Mod access required."), ephemeral=True)
            return

        async with interaction.client.db.execute(
            "SELECT status FROM applications WHERE id = ?", (self.app_id,)
        ) as cur:
            row = await cur.fetchone()

        if not row or row[0] != "pending":
            await interaction.response.send_message(embed=error("Already reviewed."), ephemeral=True)
            return

        await interaction.response.send_message(
            embed=discord.Embed(description="⚠️ Are you sure you want to **deny** this application?", colour=0xED4245),
            view=_DenyConfirmView(self.app_id, interaction.message, self),
            ephemeral=True,
        )

    async def _ticket(self, interaction: discord.Interaction):
        if not await check_is_mod(interaction):
            await interaction.response.send_message(embed=error("Mod access required."), ephemeral=True)
            return

        async with interaction.client.db.execute(
            "SELECT user_id FROM applications WHERE id = ?", (self.app_id,)
        ) as cur:
            row = await cur.fetchone()

        if not row:
            await interaction.response.send_message(embed=error("Application not found."), ephemeral=True)
            return

        applicant = interaction.guild.get_member(row[0])
        if not applicant:
            await interaction.response.send_message(embed=error("Applicant is no longer in the server."), ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True)
        from bot.cogs.tickets import create_ticket
        channel = await create_ticket(
            interaction.client, interaction.guild, applicant, "support",
            f"Application review — opened by {interaction.user.display_name}",
        )
        await interaction.followup.send(embed=success(f"Ticket opened: {channel.mention}"), ephemeral=True)


class _DenyConfirmView(discord.ui.View):
    def __init__(self, app_id: int, review_message: discord.Message, review_view: ApplicationReviewView):
        super().__init__(timeout=60)
        self.app_id         = app_id
        self.review_message = review_message
        self.review_view    = review_view

    @discord.ui.button(label="Deny Application", style=discord.ButtonStyle.danger, emoji="❌")
    async def confirm(self, interaction: discord.Interaction, _: discord.ui.Button):
        await interaction.response.defer(ephemeral=True)

        db = interaction.client.db
        async with db.execute(
            "SELECT user_id, answers, submitted_at, duration_seconds FROM applications WHERE id = ?",
            (self.app_id,),
        ) as cur:
            row = await cur.fetchone()

        if not row:
            await interaction.followup.send(embed=error("Application not found."), ephemeral=True)
            return

        user_id, answers_json, submitted_at, duration = row
        answers = json.loads(answers_json)

        async with db.execute(
            "UPDATE applications SET status = 'denied', reviewer_id = ? WHERE id = ? AND status = 'pending'",
            (interaction.user.id, self.app_id),
        ) as cur:
            claimed = cur.rowcount
        await db.commit()
        if not claimed:
            await interaction.followup.send(embed=error("This application has already been reviewed."), ephemeral=True)
            return

        member = interaction.guild.get_member(user_id)
        if member:
            try:
                await member.send(embed=discord.Embed(
                    description=(
                        f"Your application for `{APPLICATION_NAME}` has been denied by {interaction.user.mention}.\n"
                        "Feel free to DM one of the Owners if you feel that this wasn't the right decision."
                    ),
                    colour=0xED4245,
                ))
            except discord.Forbidden:
                pass

        user  = member or await interaction.client.fetch_user(user_id)
        embed = _review_embed(user, answers, submitted_at, duration, status="denied", reviewer=interaction.user)
        self.review_view._disable_all()
        await self.review_message.edit(embed=embed, view=self.review_view)
        log.info("Application denied: app_id=%s user=%s reviewer=%s", self.app_id, user_id, interaction.user)
        await interaction.followup.send(embed=success("Application denied."), ephemeral=True)

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary, emoji="✖️")
    async def cancel(self, interaction: discord.Interaction, _: discord.ui.Button):
        await interaction.response.send_message(embed=error("Cancelled."), ephemeral=True)


# ── Cog ───────────────────────────────────────────────────────────────────────

class Applications(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        bot.add_view(ApplicationPanelView())

    async def cog_load(self):
        async with self.bot.db.execute(
            "SELECT id, review_message_id FROM applications WHERE status = 'pending' AND review_message_id IS NOT NULL"
        ) as cur:
            rows = await cur.fetchall()
        for app_id, msg_id in rows:
            self.bot.add_view(ApplicationReviewView(app_id), message_id=msg_id)

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member) -> None:
        async with self.bot.db.execute(
            "SELECT non_member_role_id FROM guild_config WHERE guild_id = ?",
            (member.guild.id,),
        ) as cur:
            row = await cur.fetchone()
        if not row or not row[0]:
            return
        role = member.guild.get_role(row[0])
        if not role:
            return
        try:
            await member.add_roles(role, reason="Auto-assigned on join")
            log.info("Assigned non-member role to %s (guild=%s)", member, member.guild.id)
        except discord.Forbidden:
            log.warning("Missing permissions to assign non-member role to %s", member)
        except discord.HTTPException as e:
            log.error("Failed to assign non-member role to %s: %s", member, e)

    @app_commands.command(name="application_panel", description="Post the clan application panel in the configured channel")
    @is_mod()
    async def application_panel_cmd(self, interaction: discord.Interaction):
        async with interaction.client.db.execute(
            "SELECT applications_channel_id FROM guild_config WHERE guild_id = ?",
            (interaction.guild_id,),
        ) as cur:
            row = await cur.fetchone()

        if not row or not row[0]:
            await interaction.response.send_message(
                embed=error("No applications channel set — configure it in `/admin` → Applications & Tickets."),
                ephemeral=True,
            )
            return

        channel = interaction.guild.get_channel(row[0])
        if not channel:
            await interaction.response.send_message(embed=error("Channel not found."), ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True)
        if LOGO_PATH.exists():
            try:
                view = ApplicationPanelView(logo_url="attachment://clan_logo.png")
                await channel.send(view=view, file=discord.File(str(LOGO_PATH), filename="clan_logo.png"))
            except discord.Forbidden:
                await channel.send(view=ApplicationPanelView())
        else:
            await channel.send(view=ApplicationPanelView())

        await interaction.followup.send(embed=success(f"Application panel posted to {channel.mention}."), ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(Applications(bot))
