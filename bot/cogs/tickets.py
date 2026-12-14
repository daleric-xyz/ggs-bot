"""Ticket system — private channels, transcript export, close/open/delete controls."""
import html as html_module
import io
import logging
import re

import discord
from discord import app_commands
from discord.ext import commands

from bot.clan import NAME
from bot.utils.checks import is_mod, check_is_mod
from bot.utils.embeds import GOLD, error, success

log = logging.getLogger("ggs-bot")


# ── Transcript generator ───────────────────────────────────────────────────────

async def generate_transcript(channel: discord.TextChannel) -> tuple[discord.File, dict[str, int]]:
    messages: list[discord.Message] = []
    async for msg in channel.history(limit=1000, oldest_first=True):
        messages.append(msg)

    user_counts: dict[str, int] = {}
    for msg in messages:
        user_counts[msg.author.display_name] = user_counts.get(msg.author.display_name, 0) + 1

    parts = [
        '<!DOCTYPE html><html><head><meta charset="utf-8">',
        f'<title>Transcript — #{html_module.escape(channel.name)}</title>',
        "<style>",
        "body{margin:0;background:#313338;color:#dcddde;font-family:'Helvetica Neue',Helvetica,Arial,sans-serif}",
        ".hdr{background:#1e1f22;padding:14px 20px;border-bottom:1px solid #232428}",
        ".hdr h1{margin:0;color:#fff;font-size:1.1em}",
        ".hdr p{margin:4px 0 0;color:#b5bac1;font-size:.8em}",
        ".msgs{padding:16px 20px}",
        ".msg{display:flex;gap:12px;padding:2px 0;margin-bottom:4px}",
        ".msg:hover{background:#2e3035;border-radius:4px;padding:2px 6px;margin-left:-6px;margin-right:-6px}",
        ".avi{width:40px;height:40px;border-radius:50%;flex-shrink:0;background:#5865f2;display:flex;align-items:center;justify-content:center;color:#fff;font-weight:700;font-size:1.1em}",
        ".bd{flex:1;min-width:0}",
        ".auth{font-weight:600;color:#fff;font-size:.95em}",
        ".ts{color:#949ba4;font-size:.73em;margin-left:8px}",
        ".cnt{white-space:pre-wrap;word-break:break-word;font-size:.9em;margin-top:2px;line-height:1.4}",
        ".emb{border-left:4px solid #5865f2;background:#2b2d31;padding:8px 12px;border-radius:0 4px 4px 0;margin-top:4px;font-size:.85em}",
        ".att{color:#949ba4;font-size:.8em;margin-top:2px}",
        ".sys{color:#949ba4;font-style:italic;font-size:.8em;text-align:center;padding:6px 0}",
        "</style></head><body>",
        f'<div class="hdr"><h1>#{html_module.escape(channel.name)}</h1>',
        f'<p>{html_module.escape(channel.guild.name)} &bull; {len(messages)} messages</p></div>',
        '<div class="msgs">',
    ]

    prev_author: int | None = None
    for msg in messages:
        if msg.type not in (discord.MessageType.default, discord.MessageType.reply):
            parts.append(f'<div class="sys">{html_module.escape(getattr(msg, "system_content", "") or "")}</div>')
            prev_author = None
            continue

        ts      = msg.created_at.strftime("%d %b %Y, %H:%M")
        compact = msg.author.id == prev_author

        if compact:
            parts.append('<div class="msg"><div style="width:40px;flex-shrink:0"></div><div class="bd">')
        else:
            init = (msg.author.display_name[:1].upper() if msg.author.display_name else "?")
            parts.append(f'<div class="msg"><div class="avi">{html_module.escape(init)}</div><div class="bd">')
            parts.append(
                f'<span class="auth">{html_module.escape(msg.author.display_name)}</span>'
                f'<span class="ts">{ts}</span>'
            )

        if msg.content:
            parts.append(f'<div class="cnt">{html_module.escape(msg.content)}</div>')

        for emb in msg.embeds:
            emb_html = []
            if emb.title:
                emb_html.append(f"<strong>{html_module.escape(emb.title)}</strong>")
            if emb.description:
                emb_html.append(html_module.escape(emb.description[:500]))
            parts.append(f'<div class="emb">{"<br>".join(emb_html)}</div>')

        for att in msg.attachments:
            parts.append(f'<div class="att">📎 {html_module.escape(att.filename)}</div>')

        parts.append("</div></div>")
        prev_author = msg.author.id

    parts.append("</div></body></html>")

    html_bytes = "\n".join(parts).encode("utf-8")
    return (
        discord.File(fp=io.BytesIO(html_bytes), filename=f"transcript-{channel.name}.html"),
        user_counts,
    )


# ── Channel name helpers ───────────────────────────────────────────────────────

def _slug(display_name: str, max_len: int = 20) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", display_name.lower()).strip("-")
    return s[:max_len].strip("-") or "user"

def _channel_name(ticket_type: str, display_name: str, ticket_num: int, *, closed: bool = False) -> str:
    base = f"{ticket_type}-{_slug(display_name)}-{ticket_num:04d}"
    return f"closed-{base}" if closed else base


# ── Ticket creation helper (also called from applications.py) ──────────────────

async def create_ticket(
    bot: commands.Bot,
    guild: discord.Guild,
    user: discord.Member,
    ticket_type: str,
    description: str,
) -> discord.TextChannel:
    db = bot.db

    async with db.execute(
        "SELECT tickets_category_id, mod_role_id, admin_role_id FROM guild_config WHERE guild_id = ?",
        (guild.id,),
    ) as cur:
        cfg = await cur.fetchone()

    async with db.execute(
        "SELECT COALESCE(MAX(ticket_number), 0) + 1 FROM tickets WHERE guild_id = ?",
        (guild.id,),
    ) as cur:
        ticket_num = (await cur.fetchone())[0]

    category  = guild.get_channel(cfg[0]) if cfg and cfg[0] else None
    mod_role  = guild.get_role(cfg[1])    if cfg and cfg[1] else None
    admin_role = guild.get_role(cfg[2])   if cfg and cfg[2] else None

    overwrites: dict = {
        guild.default_role: discord.PermissionOverwrite(view_channel=False),
        guild.me: discord.PermissionOverwrite(
            view_channel=True, send_messages=True,
            manage_channels=True, manage_messages=True, read_message_history=True,
        ),
        user: discord.PermissionOverwrite(
            view_channel=True, send_messages=True,
            read_message_history=True, attach_files=True, embed_links=True,
        ),
    }
    for role in filter(None, [mod_role, admin_role]):
        overwrites[role] = discord.PermissionOverwrite(
            view_channel=True, send_messages=True,
            manage_messages=True, read_message_history=True,
        )

    channel = await guild.create_text_channel(
        name=_channel_name(ticket_type, user.display_name, ticket_num),
        category=category,
        overwrites=overwrites,
        topic=f"Ticket #{ticket_num:04d} | {user.display_name} | {ticket_type.title()} | {description[:80]}",
        reason=f"Ticket #{ticket_num:04d} opened by {user}",
    )

    async with db.execute(
        "INSERT INTO tickets (guild_id, channel_id, user_id, ticket_type, ticket_number, description) VALUES (?, ?, ?, ?, ?, ?)",
        (guild.id, channel.id, user.id, ticket_type, ticket_num, description),
    ) as cur:
        ticket_id = cur.lastrowid
    await db.commit()

    label   = "Event" if ticket_type == "event" else "Support"
    welcome = discord.Embed(
        title=f"🎫 {label} Ticket #{ticket_num:04d}",
        description=(
            f"{user.mention} — welcome! Our team will be with you shortly.\n\n"
            f"**Your request:**\n{description}\n\n"
            "-# Click **Close** when your issue has been resolved."
        ),
        colour=GOLD,
    )
    close_view = TicketCloseView(ticket_id)
    msg        = await channel.send(content=user.mention, embed=welcome, view=close_view)
    bot.add_view(close_view, message_id=msg.id)

    await db.execute("UPDATE tickets SET welcome_message_id = ? WHERE id = ?", (msg.id, ticket_id))
    await db.commit()

    return channel


# ── Ticket panel (persistent) ──────────────────────────────────────────────────

class TicketTypeSelect(discord.ui.Select):
    def __init__(self):
        super().__init__(
            placeholder="Select ticket type…",
            options=[
                discord.SelectOption(label="Event Ticket",   value="event",   emoji="📅",
                                     description="Event help, suggestions, or scheduling"),
                discord.SelectOption(label="Support Ticket", value="support", emoji="🛡️",
                                     description="General support, questions, and other requests"),
            ],
            custom_id="ticket:panel:select",
        )

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.send_modal(TicketCreateModal(self.values[0], interaction.message))


class TicketPanelView(discord.ui.LayoutView):
    def __init__(self):
        super().__init__(timeout=None)
        self.add_item(discord.ui.Container(
            discord.ui.TextDisplay(
                f"# 🎫 {NAME} Support\n"
                "Need help or want to raise something with the team? "
                "Use the menu below to open a ticket and we'll get back to you as soon as possible."
            ),
            discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
            discord.ui.ActionRow(TicketTypeSelect()),
            accent_colour=GOLD,
        ))


# ── Ticket creation modal ──────────────────────────────────────────────────────

class TicketCreateModal(discord.ui.Modal):
    description = discord.ui.TextInput(
        label="Briefly describe your request",
        style=discord.TextStyle.paragraph,
        max_length=1000,
        placeholder="Provide as much detail as possible so we can help you efficiently.",
    )

    def __init__(self, ticket_type: str, panel_message: discord.Message | None = None):
        label = "Event" if ticket_type == "event" else "Support"
        super().__init__(title=f"Create {label} Ticket")
        self.ticket_type    = ticket_type
        self.panel_message  = panel_message

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        channel = await create_ticket(
            interaction.client, interaction.guild,
            interaction.user, self.ticket_type, self.description.value.strip(),
        )
        await interaction.followup.send(embed=success(f"Ticket created: {channel.mention}"), ephemeral=True)

        if self.panel_message:
            try:
                await self.panel_message.edit(view=TicketPanelView())
            except discord.HTTPException:
                pass


# ── Close button (persistent) ─────────────────────────────────────────────────

class TicketCloseView(discord.ui.View):
    def __init__(self, ticket_id: int):
        super().__init__(timeout=None)
        self.ticket_id = ticket_id
        btn            = discord.ui.Button(
            label="Close", style=discord.ButtonStyle.danger,
            emoji="🔒", custom_id=f"ticket:close:{ticket_id}",
        )
        btn.callback = self._close
        self.add_item(btn)

    async def _close(self, interaction: discord.Interaction):
        async with interaction.client.db.execute(
            "SELECT user_id, status, ticket_type, ticket_number FROM tickets WHERE id = ?", (self.ticket_id,)
        ) as cur:
            row = await cur.fetchone()

        if not row or row[1] != "open":
            await interaction.response.send_message(embed=error("This ticket is not open."), ephemeral=True)
            return

        user = interaction.guild.get_member(row[0])
        if user:
            try:
                await interaction.channel.set_permissions(
                    user, send_messages=False, view_channel=True, read_message_history=True
                )
            except discord.Forbidden:
                pass

        await interaction.client.db.execute(
            "UPDATE tickets SET status = 'closed', closed_by = ?, closed_at = unixepoch() WHERE id = ?",
            (interaction.user.id, self.ticket_id),
        )
        await interaction.client.db.commit()

        if user:
            try:
                await interaction.channel.edit(name=_channel_name(row[2], user.display_name, row[3], closed=True))
            except discord.HTTPException:
                pass

        await interaction.response.defer()

        for child in self.children:
            child.disabled = True
        await interaction.message.edit(view=self)

        await interaction.channel.send(embed=discord.Embed(
            description=f"🔒 Ticket closed by {interaction.user.mention}.",
            colour=0xED4245,
        ))

        controls_view = TicketControlsView(self.ticket_id)
        ctrl_msg      = await interaction.channel.send(
            embed=discord.Embed(title="Staff Controls", description="Use the buttons below to manage this ticket.", colour=GOLD),
            view=controls_view,
        )
        interaction.client.add_view(controls_view, message_id=ctrl_msg.id)
        await interaction.client.db.execute(
            "UPDATE tickets SET controls_message_id = ? WHERE id = ?", (ctrl_msg.id, self.ticket_id)
        )
        await interaction.client.db.commit()


# ── Staff controls (persistent) ───────────────────────────────────────────────

class TicketControlsView(discord.ui.View):
    def __init__(self, ticket_id: int):
        super().__init__(timeout=None)
        self.ticket_id = ticket_id

        for label, emoji, style, suffix, cb in [
            ("Transcript", "📄", discord.ButtonStyle.secondary, "transcript", self._transcript),
            ("Open",       "🔓", discord.ButtonStyle.success,   "open",       self._open),
            ("Delete",     "🗑️", discord.ButtonStyle.danger,    "delete",     self._delete),
        ]:
            btn          = discord.ui.Button(label=label, emoji=emoji, style=style, custom_id=f"ticket:{suffix}:{ticket_id}")
            btn.callback = cb
            self.add_item(btn)

    async def _transcript(self, interaction: discord.Interaction):
        if not await check_is_mod(interaction):
            await interaction.response.send_message(embed=error("Mod access required."), ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True)

        async with interaction.client.db.execute(
            "SELECT channel_id, user_id, ticket_type, ticket_number FROM tickets WHERE id = ?",
            (self.ticket_id,),
        ) as cur:
            row = await cur.fetchone()

        if not row:
            await interaction.followup.send(embed=error("Ticket record not found."), ephemeral=True)
            return

        channel_id, user_id, ticket_type, ticket_num = row
        channel = interaction.guild.get_channel(channel_id)
        if not channel:
            await interaction.followup.send(embed=error("Channel not found — may already be deleted."), ephemeral=True)
            return

        transcript_file, user_counts = await generate_transcript(channel)

        async with interaction.client.db.execute(
            "SELECT ticket_log_channel_id FROM guild_config WHERE guild_id = ?",
            (interaction.guild_id,),
        ) as cur:
            cfg = await cur.fetchone()

        log_channel = interaction.guild.get_channel(cfg[0]) if cfg and cfg[0] else None
        user        = interaction.guild.get_member(user_id) or await interaction.client.fetch_user(user_id)

        top_users = "\n".join(
            f"`{count}` {name}"
            for name, count in sorted(user_counts.items(), key=lambda x: -x[1])[:8]
        ) or "—"
        summary = discord.Embed(
            title=f"📄 Transcript — {ticket_type.title()} #{ticket_num:04d}",
            colour=GOLD,
        )
        summary.add_field(name="Ticket Owner",      value=user.mention if user else f"<@{user_id}>", inline=True)
        summary.add_field(name="Channel",           value=channel.mention,                            inline=True)
        summary.add_field(name="Type",              value=ticket_type.title(),                        inline=True)
        summary.add_field(name="Top Contributors",  value=top_users,                                  inline=False)

        if log_channel:
            await log_channel.send(embed=summary, file=transcript_file)
            await interaction.followup.send(embed=success(f"Transcript saved to {log_channel.mention}."), ephemeral=True)
        else:
            await interaction.followup.send(embed=summary, file=transcript_file, ephemeral=True)

    async def _open(self, interaction: discord.Interaction):
        if not await check_is_mod(interaction):
            await interaction.response.send_message(embed=error("Mod access required."), ephemeral=True)
            return

        async with interaction.client.db.execute(
            "SELECT user_id, status, ticket_type, ticket_number FROM tickets WHERE id = ?", (self.ticket_id,)
        ) as cur:
            row = await cur.fetchone()

        if not row or row[1] != "closed":
            await interaction.response.send_message(embed=error("Ticket is not closed."), ephemeral=True)
            return

        user = interaction.guild.get_member(row[0])
        if user:
            try:
                await interaction.channel.set_permissions(
                    user, send_messages=True, view_channel=True, read_message_history=True
                )
            except discord.Forbidden:
                pass

        await interaction.client.db.execute(
            "UPDATE tickets SET status = 'open', closed_by = NULL, closed_at = NULL WHERE id = ?",
            (self.ticket_id,),
        )
        await interaction.client.db.commit()

        if user:
            try:
                await interaction.channel.edit(name=_channel_name(row[2], user.display_name, row[3]))
            except discord.HTTPException:
                pass

        # Re-enable the Close button on the welcome message
        async with interaction.client.db.execute(
            "SELECT welcome_message_id FROM tickets WHERE id = ?", (self.ticket_id,)
        ) as cur:
            msg_row = await cur.fetchone()

        if msg_row and msg_row[0]:
            try:
                welcome_msg = await interaction.channel.fetch_message(msg_row[0])
                close_view  = TicketCloseView(self.ticket_id)
                await welcome_msg.edit(view=close_view)
                interaction.client.add_view(close_view, message_id=msg_row[0])
                log.info("Re-enabled close button for ticket %s", self.ticket_id)
            except Exception as e:
                log.error("Failed to re-enable close button for ticket %s: %s", self.ticket_id, e)
        else:
            log.warning("No welcome_message_id stored for ticket %s", self.ticket_id)

        await interaction.response.send_message(embed=success(f"Ticket reopened by {interaction.user.mention}."))

    async def _delete(self, interaction: discord.Interaction):
        if not await check_is_mod(interaction):
            await interaction.response.send_message(embed=error("Mod access required."), ephemeral=True)
            return

        await interaction.response.send_message(
            embed=discord.Embed(
                description="⚠️ Are you sure you want to **delete** this ticket channel? This cannot be undone.",
                colour=0xED4245,
            ),
            view=_DeleteConfirmView(self.ticket_id),
            ephemeral=True,
        )


class _DeleteConfirmView(discord.ui.View):
    def __init__(self, ticket_id: int):
        super().__init__(timeout=60)
        self.ticket_id = ticket_id

    @discord.ui.button(label="Delete Ticket", style=discord.ButtonStyle.danger, emoji="🗑️")
    async def confirm(self, interaction: discord.Interaction, _: discord.ui.Button):
        await interaction.response.defer(ephemeral=True)

        async with interaction.client.db.execute(
            "SELECT channel_id FROM tickets WHERE id = ?", (self.ticket_id,)
        ) as cur:
            row = await cur.fetchone()

        if row:
            ch = interaction.guild.get_channel(row[0])
            if ch:
                try:
                    await ch.delete(reason=f"Ticket deleted by {interaction.user}")
                except discord.Forbidden:
                    await interaction.followup.send(embed=error("Missing permission to delete this channel."), ephemeral=True)
                    return

        await interaction.client.db.execute("DELETE FROM tickets WHERE id = ?", (self.ticket_id,))
        await interaction.client.db.commit()

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary, emoji="✖️")
    async def cancel(self, interaction: discord.Interaction, _: discord.ui.Button):
        await interaction.response.send_message(embed=error("Cancelled."), ephemeral=True)


# ── Cog ───────────────────────────────────────────────────────────────────────

class Tickets(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        bot.add_view(TicketPanelView())

    async def cog_load(self):
        async with self.bot.db.execute(
            "SELECT id, welcome_message_id, controls_message_id, status FROM tickets WHERE status IN ('open', 'closed')"
        ) as cur:
            rows = await cur.fetchall()

        for ticket_id, welcome_msg_id, controls_msg_id, status in rows:
            if status == "open" and welcome_msg_id:
                self.bot.add_view(TicketCloseView(ticket_id), message_id=welcome_msg_id)
            if controls_msg_id:
                self.bot.add_view(TicketControlsView(ticket_id), message_id=controls_msg_id)

    @app_commands.command(name="ticket_panel", description="Post the ticket panel in the configured channel")
    @is_mod()
    async def ticket_panel_cmd(self, interaction: discord.Interaction):
        async with interaction.client.db.execute(
            "SELECT ticket_panel_channel_id FROM guild_config WHERE guild_id = ?",
            (interaction.guild_id,),
        ) as cur:
            row = await cur.fetchone()

        if not row or not row[0]:
            await interaction.response.send_message(
                embed=error("No ticket panel channel set — configure it in `/admin` → Applications & Tickets."),
                ephemeral=True,
            )
            return

        channel = interaction.guild.get_channel(row[0])
        if not channel:
            await interaction.response.send_message(embed=error("Channel not found."), ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True)
        await channel.send(view=TicketPanelView())
        await interaction.followup.send(embed=success(f"Ticket panel posted to {channel.mention}."), ephemeral=True)

    # ── Ticket management slash commands ─────────────────────────────────────

    async def _get_ticket(self, interaction: discord.Interaction) -> tuple | None:
        """Return (ticket_id, status) for the ticket in the current channel, or None."""
        async with interaction.client.db.execute(
            "SELECT id, status FROM tickets WHERE channel_id = ? AND guild_id = ?",
            (interaction.channel_id, interaction.guild_id),
        ) as cur:
            return await cur.fetchone()

    @app_commands.command(name="ticket_close", description="Close the current ticket")
    @is_mod()
    async def ticket_close_cmd(self, interaction: discord.Interaction):
        row = await self._get_ticket(interaction)
        if not row or row[1] != "open":
            await interaction.response.send_message(embed=error("No open ticket in this channel."), ephemeral=True)
            return
        ticket_id = row[0]

        async with interaction.client.db.execute(
            "SELECT user_id, welcome_message_id, ticket_type, ticket_number FROM tickets WHERE id = ?", (ticket_id,)
        ) as cur:
            t = await cur.fetchone()

        user = interaction.guild.get_member(t[0]) if t else None
        if user:
            try:
                await interaction.channel.set_permissions(user, send_messages=False, view_channel=True, read_message_history=True)
            except discord.Forbidden:
                pass

        await interaction.client.db.execute(
            "UPDATE tickets SET status = 'closed', closed_by = ?, closed_at = unixepoch() WHERE id = ?",
            (interaction.user.id, ticket_id),
        )
        await interaction.client.db.commit()

        if t and t[1]:
            try:
                msg = await interaction.channel.fetch_message(t[1])
                cv  = TicketCloseView(ticket_id)
                for child in cv.children:
                    child.disabled = True
                await msg.edit(view=cv)
            except Exception:
                pass

        if user and t:
            try:
                await interaction.channel.edit(name=_channel_name(t[2], user.display_name, t[3], closed=True))
            except discord.HTTPException:
                pass

        await interaction.response.send_message(embed=discord.Embed(
            description=f"🔒 Ticket closed by {interaction.user.mention}.", colour=0xED4245
        ))
        controls_view = TicketControlsView(ticket_id)
        ctrl_msg = await interaction.channel.send(
            embed=discord.Embed(title="Staff Controls", description="Use the buttons below to manage this ticket.", colour=GOLD),
            view=controls_view,
        )
        interaction.client.add_view(controls_view, message_id=ctrl_msg.id)
        await interaction.client.db.execute(
            "UPDATE tickets SET controls_message_id = ? WHERE id = ?", (ctrl_msg.id, ticket_id)
        )
        await interaction.client.db.commit()

    @app_commands.command(name="ticket_open", description="Reopen the current ticket")
    @is_mod()
    async def ticket_open_cmd(self, interaction: discord.Interaction):
        row = await self._get_ticket(interaction)
        if not row or row[1] != "closed":
            await interaction.response.send_message(embed=error("No closed ticket in this channel."), ephemeral=True)
            return
        ticket_id = row[0]

        async with interaction.client.db.execute(
            "SELECT user_id, welcome_message_id, ticket_type, ticket_number FROM tickets WHERE id = ?", (ticket_id,)
        ) as cur:
            t = await cur.fetchone()

        user = interaction.guild.get_member(t[0]) if t else None
        if user:
            try:
                await interaction.channel.set_permissions(user, send_messages=True, view_channel=True, read_message_history=True)
            except discord.Forbidden:
                pass

        await interaction.client.db.execute(
            "UPDATE tickets SET status = 'open', closed_by = NULL, closed_at = NULL WHERE id = ?", (ticket_id,)
        )
        await interaction.client.db.commit()

        if user and t:
            try:
                await interaction.channel.edit(name=_channel_name(t[2], user.display_name, t[3]))
            except discord.HTTPException:
                pass

        if t and t[1]:
            try:
                msg        = await interaction.channel.fetch_message(t[1])
                close_view = TicketCloseView(ticket_id)
                await msg.edit(view=close_view)
                interaction.client.add_view(close_view, message_id=t[1])
            except Exception as e:
                log.error("ticket_open_cmd: failed to re-enable close button: %s", e)

        await interaction.response.send_message(embed=success(f"Ticket reopened by {interaction.user.mention}."))

    @app_commands.command(name="ticket_rename", description="Rename the current ticket channel")
    @is_mod()
    async def ticket_rename_cmd(self, interaction: discord.Interaction, name: str):
        row = await self._get_ticket(interaction)
        if not row:
            await interaction.response.send_message(embed=error("No ticket in this channel."), ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        try:
            await interaction.channel.edit(name=name)
            await interaction.followup.send(embed=success(f"Channel renamed to **{name}**."), ephemeral=True)
        except discord.Forbidden:
            await interaction.followup.send(embed=error("Missing permission to rename this channel."), ephemeral=True)

    @app_commands.command(name="ticket_add", description="Add a user to the current ticket")
    @is_mod()
    async def ticket_add_cmd(self, interaction: discord.Interaction, user: discord.Member):
        row = await self._get_ticket(interaction)
        if not row:
            await interaction.response.send_message(embed=error("No ticket in this channel."), ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        try:
            await interaction.channel.set_permissions(user, view_channel=True, send_messages=True, read_message_history=True)
            await interaction.followup.send(embed=success(f"{user.mention} added to ticket."), ephemeral=True)
        except discord.Forbidden:
            await interaction.followup.send(embed=error("Missing permission to update channel permissions."), ephemeral=True)

    @app_commands.command(name="ticket_remove", description="Remove a user from the current ticket")
    @is_mod()
    async def ticket_remove_cmd(self, interaction: discord.Interaction, user: discord.Member):
        row = await self._get_ticket(interaction)
        if not row:
            await interaction.response.send_message(embed=error("No ticket in this channel."), ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        try:
            await interaction.channel.set_permissions(user, overwrite=None)
            await interaction.followup.send(embed=success(f"{user.mention} removed from ticket."), ephemeral=True)
        except discord.Forbidden:
            await interaction.followup.send(embed=error("Missing permission to update channel permissions."), ephemeral=True)

    @app_commands.command(name="ticket_delete", description="Delete the current ticket channel")
    @is_mod()
    async def ticket_delete_cmd(self, interaction: discord.Interaction):
        row = await self._get_ticket(interaction)
        if not row:
            await interaction.response.send_message(embed=error("No ticket in this channel."), ephemeral=True)
            return
        await interaction.response.send_message(
            embed=discord.Embed(description="⚠️ Delete this ticket channel? This cannot be undone.", colour=0xED4245),
            view=_DeleteConfirmView(row[0]),
            ephemeral=True,
        )


async def setup(bot: commands.Bot):
    await bot.add_cog(Tickets(bot))
