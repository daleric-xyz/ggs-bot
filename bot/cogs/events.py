"""Event management — Discord scheduled events, reminders, and the 30-day events board."""
import csv
import io
import json
import logging
from datetime import datetime, timezone
from pathlib import Path

import discord
from discord import app_commands
from discord.ext import commands, tasks
from discord.http import Route

from bot.utils.checks import is_mod
from bot.utils.embeds import GOLD, error, success
from bot.utils.rsn import get_link
from bot.utils.containers import EventsBoardView, events_board_container, event_announce_container, rich_event_container

LOGO_PATH = Path("assets/clan_logo.png")

log = logging.getLogger("ggs-bot")


_DT_FORMATS = ["%d/%m/%Y %H:%M", "%Y-%m-%d %H:%M", "%d-%m-%Y %H:%M"]


def _parse_dt(value: str) -> datetime | None:
    for fmt in _DT_FORMATS:
        try:
            return datetime.strptime(value.strip(), fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


class EventCreateModal(discord.ui.Modal, title="Create Event"):
    title_input = discord.ui.TextInput(label="Title", max_length=100)
    description = discord.ui.TextInput(
        label="Description",
        style=discord.TextStyle.paragraph,
        max_length=1000,
        required=False,
    )
    start_input = discord.ui.TextInput(
        label="Start (DD/MM/YYYY HH:MM UTC)",
        placeholder="25/12/2025 20:00",
        max_length=20,
    )
    end_input = discord.ui.TextInput(
        label="End (DD/MM/YYYY HH:MM UTC)",
        placeholder="25/12/2025 22:00",
        max_length=20,
    )
    location = discord.ui.TextInput(
        label="Location (optional)",
        required=False,
        max_length=100,
    )

    async def on_submit(self, interaction: discord.Interaction):
        start = _parse_dt(self.start_input.value)
        end   = _parse_dt(self.end_input.value)

        if not start or not end:
            await interaction.response.send_message(
                embed=error("Invalid date format. Use DD/MM/YYYY HH:MM (UTC)."), ephemeral=True
            )
            return
        if end <= start:
            await interaction.response.send_message(
                embed=error("End time must be after start time."), ephemeral=True
            )
            return
        if start <= datetime.now(timezone.utc):
            await interaction.response.send_message(
                embed=error("Start time must be in the future."), ephemeral=True
            )
            return

        db = interaction.client.db
        async with db.execute(
            "SELECT events_channel_id FROM guild_config WHERE guild_id = ?",
            (interaction.guild_id,),
        ) as cur:
            row = await cur.fetchone()

        if not row or not row[0]:
            await interaction.response.send_message(
                embed=error("No events channel is configured. Set one via **Admin → Events** before creating events."),
                ephemeral=True,
            )
            return

        try:
            channel = await interaction.guild.fetch_channel(row[0])
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            await interaction.response.send_message(
                embed=error("The configured events channel is not accessible. Check **Admin → Events**."),
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True)

        title    = self.title_input.value.strip()
        desc     = self.description.value.strip()
        location = self.location.value.strip() or "TBA"

        disc_event = await interaction.guild.create_scheduled_event(
            name=title,
            description=desc or None,
            start_time=start,
            end_time=end,
            entity_type=discord.EntityType.external,
            location=location,
            privacy_level=discord.PrivacyLevel.guild_only,
        )

        async with db.execute(
            """
            INSERT INTO events
                (guild_id, discord_event_id, title, description, event_type, start_time, end_time)
            VALUES (?, ?, ?, ?, 'custom', ?, ?)
            """,
            (interaction.guild_id, disc_event.id, title, desc, int(start.timestamp()), int(end.timestamp())),
        ) as cur:
            event_id = cur.lastrowid
        await db.commit()

        view = event_announce_container(title, desc or "", start, end, location or None, disc_event.url if disc_event else None, signup_event_id=event_id)
        msg  = await channel.send(view=view)
        await db.execute(
            "UPDATE events SET announcement_message_id = ? WHERE id = ?",
            (msg.id, event_id),
        )
        await db.commit()

        await interaction.client.get_cog("Events").refresh_board(interaction.guild)
        await interaction.followup.send(embed=success(f"Event **{title}** created."), ephemeral=True)


class EventPingView(discord.ui.View):
    """Pre-step before RichEventModal — lets the mod optionally select a role to ping."""
    def __init__(self):
        super().__init__(timeout=180)
        self.ping_role_id: int | None = None
        self.mention: str | None = None

    @discord.ui.select(
        placeholder="Ping @everyone or @here (optional)",
        min_values=0, max_values=1,
        options=[
            discord.SelectOption(label="@everyone — notify all members", value="everyone", emoji="📢"),
            discord.SelectOption(label="@here — notify online members", value="here", emoji="🔔"),
        ],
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
        row=1,
    )
    async def pick_role(self, interaction: discord.Interaction, select: discord.ui.RoleSelect):
        self.ping_role_id = select.values[0].id if select.values else None
        if self.ping_role_id:
            self.mention = None
        await interaction.response.defer()

    @discord.ui.button(label="Continue", style=discord.ButtonStyle.success, emoji="➡️", row=2)
    async def cont(self, interaction: discord.Interaction, _: discord.ui.Button):
        if self.mention == "everyone":
            ping_content = "@everyone"
        elif self.mention == "here":
            ping_content = "@here"
        elif self.ping_role_id:
            ping_content = f"<@&{self.ping_role_id}>"
        else:
            ping_content = None
        await interaction.response.send_modal(RichEventModal(ping_content))


class RichEventModal(discord.ui.Modal, title="Create Competition Event"):
    """Structured event post matching the multi-section competition announcement format."""
    title_input = discord.ui.TextInput(
        label="Title (emoji + name)",
        max_length=100,
        placeholder="🌿 Gathering Weekend — XP Competition",
    )
    overview = discord.ui.TextInput(
        label="Overview / Description",
        style=discord.TextStyle.paragraph,
        max_length=500,
        placeholder="Get ready for a gathering-focused XP event! All skill levels welcome.",
    )
    start_input = discord.ui.TextInput(
        label="Start (DD/MM/YYYY HH:MM UTC)",
        placeholder="25/12/2025 20:00",
        max_length=20,
    )
    end_input = discord.ui.TextInput(
        label="End (DD/MM/YYYY HH:MM UTC)",
        placeholder="28/12/2025 20:00",
        max_length=20,
    )
    details = discord.ui.TextInput(
        label="Tracked Items, Rules, Prizes, Participation",
        style=discord.TextStyle.paragraph,
        max_length=2000,
        required=False,
        placeholder="**📊 Tracked Skills**\n**⚖️ Rules**\n**🏆 Prizes**\n**📨 How to Participate**",
    )

    def __init__(self, ping_content: str | None = None):
        super().__init__()
        self.ping_content = ping_content

    async def on_submit(self, interaction: discord.Interaction):
        start = _parse_dt(self.start_input.value)
        end   = _parse_dt(self.end_input.value)
        if not start or not end:
            await interaction.response.send_message(
                embed=error("Invalid date format. Use DD/MM/YYYY HH:MM (UTC)."), ephemeral=True
            )
            return
        if end <= start:
            await interaction.response.send_message(
                embed=error("End time must be after start time."), ephemeral=True
            )
            return
        if start <= datetime.now(timezone.utc):
            await interaction.response.send_message(
                embed=error("Start time must be in the future."), ephemeral=True
            )
            return

        title    = self.title_input.value.strip()
        overview = self.overview.value.strip()
        details  = self.details.value.strip()
        ping_content = self.ping_content

        async def _finalize(inter: discord.Interaction, image_file: discord.File | None):
            db = inter.client.db
            async with db.execute(
                "SELECT events_channel_id FROM guild_config WHERE guild_id = ?",
                (inter.guild_id,),
            ) as cur:
                row = await cur.fetchone()

            if not row or not row[0]:
                await inter.followup.send(
                    embed=error("No events channel is configured. Set one via **Admin → Events** before creating events."),
                    ephemeral=True,
                )
                return

            try:
                channel = await inter.guild.fetch_channel(row[0])
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                await inter.followup.send(
                    embed=error("The configured events channel is not accessible. Check **Admin → Events**."),
                    ephemeral=True,
                )
                return

            disc_event = await inter.guild.create_scheduled_event(
                name=title,
                description=overview or None,
                start_time=start,
                end_time=end,
                entity_type=discord.EntityType.external,
                location="Online / Discord",
                privacy_level=discord.PrivacyLevel.guild_only,
            )

            async with db.execute(
                """
                INSERT INTO events
                    (guild_id, discord_event_id, title, description, event_type, start_time, end_time)
                VALUES (?, ?, ?, ?, 'custom', ?, ?)
                """,
                (inter.guild_id, disc_event.id, title, overview,
                 int(start.timestamp()), int(end.timestamp())),
            ) as cur:
                event_id = cur.lastrowid
            await db.commit()

            view = rich_event_container(
                title, overview, start, end, details, signup_event_id=event_id,
                image_filename=image_file.filename if image_file else None,
                logo_url="attachment://clan_logo.png" if LOGO_PATH.exists() else None,
            )
            files = [image_file] if image_file else []
            if LOGO_PATH.exists():
                files.append(discord.File(str(LOGO_PATH), filename="clan_logo.png"))
            if ping_content:
                await channel.send(content=ping_content)
            msg = await channel.send(
                view=view,
                files=files or None,
            )
            await db.execute(
                "UPDATE events SET announcement_message_id = ? WHERE id = ?",
                (msg.id, event_id),
            )
            await db.commit()

            await inter.client.get_cog("Events").refresh_board(inter.guild)
            log.info("Event created: '%s' (guild=%s)", title, inter.guild_id)
            await inter.followup.send(embed=success(f"Event **{title}** created."), ephemeral=True)

        await interaction.response.send_message(
            "Want to feature an image in the event post?",
            view=_EventImageChoiceView(_finalize),
            ephemeral=True,
        )


class _ImageUploadModal(discord.ui.Modal, title="Add Event Image"):
    image = discord.ui.Label(
        text="Image",
        description="Upload an image to feature in the event post",
        component=discord.ui.FileUpload(required=True, max_values=1),
    )

    def __init__(self, finalize):
        super().__init__()
        self.finalize = finalize

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        attachment = self.image.component.values[0]
        image_file = discord.File(io.BytesIO(await attachment.read()), filename=attachment.filename)
        await self.finalize(interaction, image_file)


class _EventImageChoiceView(discord.ui.View):
    """Lets the mod attach an image (or skip) before the event post is sent."""
    def __init__(self, finalize):
        super().__init__(timeout=300)
        self.finalize = finalize

    @discord.ui.button(label="Add Image", style=discord.ButtonStyle.primary, emoji="🖼️")
    async def add_image(self, interaction: discord.Interaction, _: discord.ui.Button):
        await interaction.response.send_modal(_ImageUploadModal(self.finalize))
        self.stop()

    @discord.ui.button(label="Post Without Image", style=discord.ButtonStyle.secondary, emoji="➡️")
    async def skip(self, interaction: discord.Interaction, _: discord.ui.Button):
        await interaction.response.defer(ephemeral=True)
        await self.finalize(interaction, None)
        self.stop()


# ── Event signup ──────────────────────────────────────────────────────────────

class SignupModal(discord.ui.Modal, title="Event Sign Up"):
    rsn = discord.ui.TextInput(
        label="RSN(s)",
        placeholder="Main, Alt1, Alt2 — list all accounts you might play on",
        max_length=80,
    )
    playtime = discord.ui.TextInput(
        label="Expected Playtime",
        placeholder="e.g. Friday evening, all day Saturday",
        style=discord.TextStyle.short,
        max_length=200,
    )

    def __init__(self, event_id: int):
        super().__init__()
        self.event_id = event_id

    async def on_submit(self, interaction: discord.Interaction):
        db   = interaction.client.db
        name = interaction.user.display_name
        rsn  = self.rsn.value.strip()
        pt   = self.playtime.value.strip()

        async with db.execute(
            "SELECT id FROM event_signups WHERE event_id = ? AND user_id = ?",
            (self.event_id, interaction.user.id),
        ) as cur:
            is_update = await cur.fetchone() is not None

        await db.execute(
            """
            INSERT INTO event_signups (guild_id, event_id, user_id, discord_username, rsn, playtime)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(event_id, user_id) DO UPDATE SET
                discord_username = excluded.discord_username,
                rsn              = excluded.rsn,
                playtime         = excluded.playtime,
                signed_up_at     = unixepoch()
            """,
            (interaction.guild_id, self.event_id, interaction.user.id, name, rsn, pt),
        )
        await db.commit()

        await interaction.response.send_message(
            embed=success(f"{'Signup updated' if is_update else 'You\'re signed up'}! RSN: **{rsn}**"),
            ephemeral=True,
        )

        async with db.execute(
            "SELECT title FROM events WHERE id = ?", (self.event_id,)
        ) as cur:
            row = await cur.fetchone()
        event_title = row[0] if row else f"Event #{self.event_id}"

        try:
            dm_embed = discord.Embed(
                title="✏️ Signup Updated" if is_update else "✅ Signup Confirmed",
                description=f"You've {'updated your signup for' if is_update else 'signed up for'} **{event_title}**.",
                colour=GOLD,
            )
            dm_embed.add_field(name="RSN", value=rsn, inline=True)
            dm_embed.add_field(name="Expected Playtime", value=pt, inline=True)
            dm_embed.set_footer(text="Changed your mind? Use the button below to withdraw.")
            await interaction.user.send(embed=dm_embed, view=_SignupWithdrawView(self.event_id))
        except discord.Forbidden:
            pass  # User has DMs disabled


class _SignupWithdrawView(discord.ui.View):
    """Attached to the DM confirmation — lets members withdraw their signup."""
    def __init__(self, event_id: int):
        super().__init__(timeout=None)
        self.add_item(discord.ui.Button(
            label="Withdraw Signup",
            style=discord.ButtonStyle.danger,
            emoji="❌",
            custom_id=f"signup:withdraw:{event_id}",
        ))


class _SignupManageView(discord.ui.View):
    def __init__(self, event_id: int, rsn: str, playtime: str):
        super().__init__(timeout=120)
        self.event_id = event_id
        self.rsn      = rsn
        self.playtime = playtime

    @discord.ui.button(label="Update", style=discord.ButtonStyle.primary, emoji="✏️")
    async def update(self, interaction: discord.Interaction, _: discord.ui.Button):
        modal         = SignupModal(self.event_id)
        modal.rsn.default      = self.rsn
        modal.playtime.default = self.playtime
        await interaction.response.send_modal(modal)

    @discord.ui.button(label="Withdraw", style=discord.ButtonStyle.danger, emoji="❌")
    async def withdraw(self, interaction: discord.Interaction, _: discord.ui.Button):
        await interaction.client.db.execute(
            "DELETE FROM event_signups WHERE event_id = ? AND user_id = ?",
            (self.event_id, interaction.user.id),
        )
        await interaction.client.db.commit()
        await interaction.response.send_message(
            embed=success("You've been removed from the signup list."), ephemeral=True
        )


async def _signups_csv(db, guild_id: int, event_id: int) -> tuple[str, discord.File]:
    async with db.execute(
        "SELECT title FROM events WHERE id = ? AND guild_id = ?", (event_id, guild_id)
    ) as cur:
        row = await cur.fetchone()
    event_title = row[0] if row else f"event_{event_id}"

    async with db.execute(
        """
        SELECT discord_username, rsn, playtime,
               datetime(signed_up_at, 'unixepoch') AS signed_up_at
        FROM event_signups
        WHERE event_id = ? AND guild_id = ?
        ORDER BY signed_up_at
        """,
        (event_id, guild_id),
    ) as cur:
        rows = await cur.fetchall()

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["Discord Username", "RSN", "Expected Playtime", "Signed Up At (UTC)"])
    writer.writerows(rows)
    buf.seek(0)

    safe_name = "".join(c if c.isalnum() or c in " _-" else "_" for c in event_title)
    filename  = f"signups_{safe_name}.csv"
    return event_title, discord.File(io.BytesIO(buf.getvalue().encode()), filename=filename)


class EventEditModal(discord.ui.Modal, title="Edit Event Time"):
    start_input = discord.ui.TextInput(
        label="New Start (DD/MM/YYYY HH:MM UTC)",
        placeholder="25/12/2025 20:00",
        max_length=20,
    )
    end_input = discord.ui.TextInput(
        label="New End (DD/MM/YYYY HH:MM UTC)",
        placeholder="25/12/2025 22:00",
        max_length=20,
    )

    def __init__(self, event_row: tuple):
        super().__init__()
        self.event_id, self.event_title, self.old_start_ts, self.old_end_ts, \
            self.discord_event_id, self.announcement_message_id = event_row
        old_start = datetime.fromtimestamp(self.old_start_ts, tz=timezone.utc)
        old_end = datetime.fromtimestamp(self.old_end_ts, tz=timezone.utc)
        self.start_input.default = old_start.strftime("%d/%m/%Y %H:%M")
        self.end_input.default = old_end.strftime("%d/%m/%Y %H:%M")

    async def on_submit(self, interaction: discord.Interaction):
        new_start = _parse_dt(self.start_input.value)
        new_end = _parse_dt(self.end_input.value)

        if not new_start or not new_end:
            await interaction.response.send_message(
                embed=error("Invalid date format. Use DD/MM/YYYY HH:MM (UTC)."), ephemeral=True
            )
            return
        if new_end <= new_start:
            await interaction.response.send_message(
                embed=error("End time must be after start time."), ephemeral=True
            )
            return

        await interaction.response.defer(ephemeral=True)

        db = interaction.client.db
        new_start_ts = int(new_start.timestamp())
        new_end_ts = int(new_end.timestamp())

        await db.execute(
            "UPDATE events SET start_time = ?, end_time = ? WHERE id = ?",
            (new_start_ts, new_end_ts, self.event_id),
        )
        await db.commit()

        if self.discord_event_id:
            try:
                disc_event = await interaction.guild.fetch_scheduled_event(self.discord_event_id)
                await disc_event.edit(start_time=new_start, end_time=new_end)
            except discord.NotFound:
                pass

        if self.announcement_message_id:
            try:
                async with db.execute(
                    "SELECT events_channel_id FROM guild_config WHERE guild_id = ?",
                    (interaction.guild_id,),
                ) as cur:
                    cfg = await cur.fetchone()
                if cfg and cfg[0]:
                    channel = interaction.guild.get_channel(cfg[0])
                    if channel:
                        raw = await interaction.client.http.get_message(
                            channel.id, self.announcement_message_id
                        )
                        raw_str = json.dumps(raw)
                        raw_str = raw_str.replace(
                            str(self.old_start_ts), str(new_start_ts)
                        ).replace(
                            str(self.old_end_ts), str(new_end_ts)
                        )
                        updated = json.loads(raw_str)
                        route = Route(
                            "PATCH",
                            "/channels/{channel_id}/messages/{message_id}",
                            channel_id=channel.id,
                            message_id=self.announcement_message_id,
                        )
                        await interaction.client.http.request(
                            route, json={"components": updated["components"]}
                        )
            except discord.HTTPException:
                pass

        await interaction.client.get_cog("Events").refresh_board(interaction.guild)
        await interaction.followup.send(
            embed=success(
                f"**{self.event_title}** updated.\n"
                f"New start: {discord.utils.format_dt(new_start, 'F')}\n"
                f"New end: {discord.utils.format_dt(new_end, 'F')}"
            ),
            ephemeral=True,
        )


class EventEditSelect(discord.ui.View):
    def __init__(self, events: list[tuple]):
        super().__init__(timeout=120)
        self.events = {str(e[0]): e for e in events}
        options = [
            discord.SelectOption(
                label=e[1][:100],
                value=str(e[0]),
                description=datetime.fromtimestamp(e[2], tz=timezone.utc).strftime("%d/%m/%Y %H:%M UTC"),
            )
            for e in events
        ]
        self.select.options = options

    @discord.ui.select(placeholder="Select an event to edit")
    async def select(self, interaction: discord.Interaction, select: discord.ui.Select):
        event_row = self.events[select.values[0]]
        await interaction.response.send_modal(EventEditModal(event_row))


class EventsPanel(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=120)

    @discord.ui.button(label="Create Event", style=discord.ButtonStyle.success, emoji="📅")
    async def create(self, interaction: discord.Interaction, _: discord.ui.Button):
        await interaction.response.send_modal(RichEventModal())

    @discord.ui.button(label="Upcoming Events", style=discord.ButtonStyle.secondary, emoji="📋")
    async def upcoming(self, interaction: discord.Interaction, _: discord.ui.Button):
        events = list(await interaction.guild.fetch_scheduled_events())
        await interaction.response.send_message(view=events_board_container(events), ephemeral=True)

    @discord.ui.button(label="Refresh Board", style=discord.ButtonStyle.secondary, emoji="🔄")
    async def refresh(self, interaction: discord.Interaction, _: discord.ui.Button):
        await interaction.response.defer(ephemeral=True)
        await interaction.client.get_cog("Events").refresh_board(interaction.guild)
        await interaction.followup.send(embed=success("Events board refreshed."), ephemeral=True)


class Events(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        bot.add_view(EventsBoardView())
        self.board_refresh_loop.start()

    def cog_unload(self):
        self.board_refresh_loop.cancel()

    @app_commands.command(name="events", description="Open the events management panel")
    @is_mod()
    async def events(self, interaction: discord.Interaction):
        embed = discord.Embed(
            title="📅 Events Manager",
            description="Create and manage clan events.",
            colour=GOLD,
        )
        await interaction.response.send_message(embed=embed, view=EventsPanel(), ephemeral=True)

    @app_commands.command(name="event_cancel", description="Cancel an event and remove its announcement")
    @app_commands.describe(event_id="Event to cancel")
    @is_mod()
    async def event_cancel(self, interaction: discord.Interaction, event_id: int):
        db = interaction.client.db
        async with db.execute(
            "SELECT e.title, e.discord_event_id, e.announcement_message_id, e.wom_competition_id, e.end_time, "
            "g.events_channel_id FROM events e LEFT JOIN guild_config g ON g.guild_id = e.guild_id "
            "WHERE e.id = ? AND e.guild_id = ?",
            (event_id, interaction.guild_id),
        ) as cur:
            row = await cur.fetchone()

        if not row:
            await interaction.response.send_message(embed=error("Event not found."), ephemeral=True)
            return

        title, discord_event_id, message_id, wom_id, end_time, channel_id = row
        if end_time <= datetime.now(timezone.utc).timestamp():
            await interaction.response.send_message(
                embed=error(f"**{title}** has already ended, so there's nothing to cancel."), ephemeral=True
            )
            return
        await interaction.response.defer(ephemeral=True)
        problems = []

        if discord_event_id:
            try:
                await (await interaction.guild.fetch_scheduled_event(discord_event_id)).delete()
            except discord.NotFound:
                pass
            except discord.HTTPException as e:
                problems.append(f"Discord event: {e}")

        channel = interaction.guild.get_channel(channel_id) if channel_id else None
        if message_id and channel:
            try:
                await channel.get_partial_message(message_id).delete()
            except discord.NotFound:
                pass
            except discord.HTTPException as e:
                problems.append(f"Announcement: {e}")

        if wom_id and interaction.client.wom:
            try:
                await interaction.client.wom.delete_competition(wom_id)
            except Exception as e:
                problems.append(f"WOM competition #{wom_id}: {e}")

        await db.execute("DELETE FROM events WHERE id = ?", (event_id,))
        await db.commit()
        log.info("Event cancelled: '%s' (id=%s) by %s", title, event_id, interaction.user)

        await self.refresh_board(interaction.guild)
        msg = f"Event **{title}** cancelled."
        if problems:
            msg += "\n\n⚠️ Remove these by hand:\n" + "\n".join(f"• {p}" for p in problems)
        await interaction.followup.send(embed=success(msg), ephemeral=True)

    @event_cancel.autocomplete("event_id")
    async def _event_cancel_autocomplete(self, interaction: discord.Interaction, current: str):
        async with interaction.client.db.execute(
            "SELECT id, title FROM events WHERE guild_id = ? AND end_time > unixepoch() ORDER BY start_time",
            (interaction.guild_id,),
        ) as cur:
            rows = await cur.fetchall()
        return [
            app_commands.Choice(name=title[:100], value=eid)
            for eid, title in rows if current.lower() in title.lower()
        ][:25]

    @app_commands.command(name="event_edit", description="Edit an event's start/end time")
    @is_mod()
    async def event_edit(self, interaction: discord.Interaction):
        db = interaction.client.db
        async with db.execute(
            """
            SELECT id, title, start_time, end_time, discord_event_id, announcement_message_id
            FROM events WHERE guild_id = ? ORDER BY start_time DESC LIMIT 25
            """,
            (interaction.guild_id,),
        ) as cur:
            rows = await cur.fetchall()

        if not rows:
            await interaction.response.send_message(embed=error("No events found."), ephemeral=True)
            return

        await interaction.response.send_message(
            embed=discord.Embed(title="📅 Edit Event Time", description="Select the event to edit.", colour=GOLD),
            view=EventEditSelect(rows),
            ephemeral=True,
        )

    async def refresh_board(self, guild: discord.Guild) -> None:
        """Update the pinned events board embed in the configured channel."""
        db = self.bot.db
        async with db.execute(
            "SELECT events_board_channel_id, events_board_message_id FROM guild_config WHERE guild_id = ?",
            (guild.id,),
        ) as cur:
            row = await cur.fetchone()

        if not row or not row[0]:
            return

        channel_id, message_id = row
        channel = guild.get_channel(channel_id)
        if not channel:
            return

        events = list(await guild.fetch_scheduled_events())
        board  = events_board_container(events)

        # Edit the existing board in place so frequent refreshes don't repost/ping —
        # only send a new message if the old one is gone.
        if message_id:
            try:
                await (await channel.fetch_message(message_id)).edit(view=board)
                return
            except (discord.NotFound, discord.HTTPException):
                pass

        msg = await channel.send(view=board)
        await db.execute(
            """
            INSERT INTO guild_config (guild_id, events_board_message_id)
            VALUES (?, ?)
            ON CONFLICT(guild_id) DO UPDATE SET events_board_message_id = excluded.events_board_message_id
            """,
            (guild.id, msg.id),
        )
        await db.commit()

    @tasks.loop(minutes=30)
    async def board_refresh_loop(self):
        if self.board_refresh_loop.current_loop == 0:
            return  # skip the immediate first run on startup
        db = self.bot.db
        async with db.execute(
            "SELECT guild_id FROM guild_config WHERE events_board_channel_id IS NOT NULL"
        ) as cur:
            rows = await cur.fetchall()

        for (guild_id,) in rows:
            guild = self.bot.get_guild(guild_id)
            if guild:
                await self.refresh_board(guild)

    @board_refresh_loop.before_loop
    async def before_loops(self):
        await self.bot.wait_until_ready()

    @commands.Cog.listener()
    async def on_interaction(self, interaction: discord.Interaction):
        if interaction.type != discord.InteractionType.component:
            return
        custom_id = (interaction.data or {}).get("custom_id", "")

        if custom_id.startswith("signup:withdraw:"):
            try:
                event_id = int(custom_id.split(":")[-1])
            except ValueError:
                return
            await self._handle_withdraw(interaction, event_id)
            return

        if not custom_id.startswith("event:signup:"):
            return
        try:
            event_id = int(custom_id.split(":")[-1])
        except ValueError:
            return

        db = self.bot.db
        async with db.execute(
            "SELECT rsn, playtime FROM event_signups WHERE event_id = ? AND user_id = ?",
            (event_id, interaction.user.id),
        ) as cur:
            existing = await cur.fetchone()

        if existing:
            rsn, playtime = existing
            embed = discord.Embed(
                title="✋ You're already signed up",
                description=f"**RSN:** {rsn}\n**Expected Playtime:** {playtime}",
                colour=GOLD,
            )
            await interaction.response.send_message(
                embed=embed, view=_SignupManageView(event_id, rsn, playtime), ephemeral=True
            )
        else:
            modal             = SignupModal(event_id)
            modal.rsn.default = await get_link(db, interaction.guild_id, interaction.user.id)
            await interaction.response.send_modal(modal)

    async def _handle_withdraw(self, interaction: discord.Interaction, event_id: int) -> None:
        db = self.bot.db
        async with db.execute(
            "SELECT id FROM event_signups WHERE event_id = ? AND user_id = ?",
            (event_id, interaction.user.id),
        ) as cur:
            row = await cur.fetchone()

        if not row:
            withdrawn_embed = discord.Embed(
                title="🚫 Already Withdrawn",
                description="You don't have an active signup for this event.",
                colour=discord.Colour.red(),
            )
            await interaction.response.edit_message(embed=withdrawn_embed, view=None)
            return

        await db.execute(
            "DELETE FROM event_signups WHERE event_id = ? AND user_id = ?",
            (event_id, interaction.user.id),
        )
        await db.commit()

        withdrawn_embed = discord.Embed(
            title="🚫 Signup Withdrawn",
            description="Your signup has been removed. Sign up again any time using the button in the events channel.",
            colour=discord.Colour.red(),
        )
        await interaction.response.edit_message(embed=withdrawn_embed, view=None)

    # ── Signup slash commands ─────────────────────────────────────────────────

    signups = app_commands.Group(name="signups", description="Manage event signups")

    @signups.command(name="list", description="View signups for an event")
    @app_commands.describe(event_id="Event to view (leave blank for most recent)")
    @is_mod()
    async def signups_list(self, interaction: discord.Interaction, event_id: int | None = None):
        db = interaction.client.db
        if event_id is None:
            async with db.execute(
                "SELECT id FROM events WHERE guild_id = ? ORDER BY created_at DESC LIMIT 1",
                (interaction.guild_id,),
            ) as cur:
                row = await cur.fetchone()
            if not row:
                await interaction.response.send_message(embed=error("No events found."), ephemeral=True)
                return
            event_id = row[0]

        async with db.execute(
            "SELECT title FROM events WHERE id = ? AND guild_id = ?", (event_id, interaction.guild_id)
        ) as cur:
            row = await cur.fetchone()
        if not row:
            await interaction.response.send_message(embed=error("Event not found."), ephemeral=True)
            return
        event_title = row[0]

        async with db.execute(
            "SELECT discord_username, rsn, playtime FROM event_signups WHERE event_id = ? AND guild_id = ? ORDER BY signed_up_at",
            (event_id, interaction.guild_id),
        ) as cur:
            rows = await cur.fetchall()

        total = len(rows)
        embed = discord.Embed(title=f"✋ Signups — {event_title}", colour=GOLD)
        embed.set_footer(text=f"{total} signup{'s' if total != 1 else ''} total")
        for discord_username, rsn, playtime in rows[:20]:
            embed.add_field(
                name=f"{discord_username} ({rsn})",
                value=playtime,
                inline=False,
            )
        if total > 20:
            embed.description = f"*Showing first 20 of {total}. Use `/signups export` for the full list.*"
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @signups_list.autocomplete("event_id")
    async def _signups_list_autocomplete(self, interaction: discord.Interaction, current: str):
        async with interaction.client.db.execute(
            "SELECT id, title FROM events WHERE guild_id = ? ORDER BY created_at DESC LIMIT 25",
            (interaction.guild_id,),
        ) as cur:
            rows = await cur.fetchall()
        return [
            app_commands.Choice(name=title[:100], value=eid)
            for eid, title in rows
            if not current or current.lower() in title.lower()
        ][:25]

    @signups.command(name="export", description="Export signups as CSV")
    @app_commands.describe(event_id="Event to export (leave blank for most recent)")
    @is_mod()
    async def signups_export(self, interaction: discord.Interaction, event_id: int | None = None):
        db = interaction.client.db
        if event_id is None:
            async with db.execute(
                "SELECT id FROM events WHERE guild_id = ? ORDER BY created_at DESC LIMIT 1",
                (interaction.guild_id,),
            ) as cur:
                row = await cur.fetchone()
            if not row:
                await interaction.response.send_message(embed=error("No events found."), ephemeral=True)
                return
            event_id = row[0]

        await interaction.response.defer(ephemeral=True)
        event_title, csv_file = await _signups_csv(db, interaction.guild_id, event_id)
        await interaction.followup.send(
            content=f"Signups for **{event_title}**:", file=csv_file, ephemeral=True
        )

    @signups_export.autocomplete("event_id")
    async def _signups_export_autocomplete(self, interaction: discord.Interaction, current: str):
        return await self._signups_list_autocomplete(interaction, current)


async def setup(bot: commands.Bot):
    await bot.add_cog(Events(bot))
