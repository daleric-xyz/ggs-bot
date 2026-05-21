"""Event management — Discord scheduled events, reminders, and the 30-day events board."""
import logging
from datetime import datetime, timezone, timedelta

import discord

log = logging.getLogger("ggs-bot")
from discord import app_commands
from discord.ext import commands, tasks

from bot.utils.checks import is_mod
from bot.utils.embeds import GOLD, reminder, error, success
from bot.utils.containers import events_board_container, event_announce_container, rich_event_container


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

        db = interaction.client.db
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

        async with db.execute(
            "SELECT events_channel_id FROM guild_config WHERE guild_id = ?",
            (interaction.guild_id,),
        ) as cur:
            row = await cur.fetchone()

        if row and row[0]:
            channel = interaction.guild.get_channel(row[0])
            if channel:
                view = event_announce_container(title, desc or "", start, end, location or None, disc_event.url if disc_event else None)
                msg  = await channel.send(view=view)
                await db.execute(
                    "UPDATE events SET announcement_message_id = ? WHERE id = ?",
                    (msg.id, event_id),
                )
                await db.commit()

        await interaction.client.get_cog("Events").refresh_board(interaction.guild)
        await interaction.followup.send(embed=success(f"Event **{title}** created."), ephemeral=True)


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
        placeholder=(
            "**📊 Tracked Skills**\n• Farming\n• Fishing\n\n"
            "**⚖️ Rules**\n• Each skill capped at 500k XP\n\n"
            "**🏆 Prizes**\n🥇 1st place: ...\n\n"
            "**📨 How to Participate**\nEnsure WOM XP Updater is installed."
        ),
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

        await interaction.response.defer(ephemeral=True)

        title    = self.title_input.value.strip()
        overview = self.overview.value.strip()
        details  = self.details.value.strip()

        disc_event = await interaction.guild.create_scheduled_event(
            name=title,
            description=overview or None,
            start_time=start,
            end_time=end,
            entity_type=discord.EntityType.external,
            location="Online / Discord",
            privacy_level=discord.PrivacyLevel.guild_only,
        )

        db = interaction.client.db
        async with db.execute(
            """
            INSERT INTO events
                (guild_id, discord_event_id, title, description, event_type, start_time, end_time)
            VALUES (?, ?, ?, ?, 'custom', ?, ?)
            """,
            (interaction.guild_id, disc_event.id, title, overview,
             int(start.timestamp()), int(end.timestamp())),
        ) as cur:
            event_id = cur.lastrowid
        await db.commit()

        async with db.execute(
            "SELECT events_channel_id FROM guild_config WHERE guild_id = ?",
            (interaction.guild_id,),
        ) as cur:
            row = await cur.fetchone()

        if row and row[0]:
            channel = interaction.guild.get_channel(row[0])
            if channel:
                view = rich_event_container(title, overview, start, end, details)
                msg  = await channel.send(view=view)
                await db.execute(
                    "UPDATE events SET announcement_message_id = ? WHERE id = ?",
                    (msg.id, event_id),
                )
                await db.commit()

        await interaction.client.get_cog("Events").refresh_board(interaction.guild)
        log.info("Event created: '%s' (guild=%s)", title, interaction.guild_id)
        await interaction.followup.send(embed=success(f"Event **{title}** created."), ephemeral=True)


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
        self.reminder_loop.start()
        self.board_refresh_loop.start()

    def cog_unload(self):
        self.reminder_loop.cancel()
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

    @app_commands.command(name="event_cancel", description="Cancel a scheduled event by ID")
    @is_mod()
    async def event_cancel(self, interaction: discord.Interaction, event_id: int):
        db = interaction.client.db
        async with db.execute(
            "SELECT title, discord_event_id FROM events WHERE id = ? AND guild_id = ?",
            (event_id, interaction.guild_id),
        ) as cur:
            row = await cur.fetchone()

        if not row:
            await interaction.response.send_message(embed=error("Event not found."), ephemeral=True)
            return

        title, discord_event_id = row

        if discord_event_id:
            try:
                disc_event = await interaction.guild.fetch_scheduled_event(discord_event_id)
                await disc_event.cancel()
            except discord.NotFound:
                pass

        await db.execute("DELETE FROM events WHERE id = ?", (event_id,))
        await db.commit()

        await self.refresh_board(interaction.guild)
        await interaction.response.send_message(
            embed=success(f"Event **{title}** cancelled."), ephemeral=True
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

        # Delete old message so the board always floats to the bottom
        if message_id:
            try:
                await (await channel.fetch_message(message_id)).delete()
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
        db = self.bot.db
        async with db.execute(
            "SELECT guild_id FROM guild_config WHERE events_board_channel_id IS NOT NULL"
        ) as cur:
            rows = await cur.fetchall()

        for (guild_id,) in rows:
            guild = self.bot.get_guild(guild_id)
            if guild:
                await self.refresh_board(guild)

    @tasks.loop(minutes=1)
    async def reminder_loop(self):
        now = int(datetime.now(timezone.utc).timestamp())
        db  = self.bot.db

        # lower/upper bounds prevent all three reminders firing simultaneously
        # when an event starts very soon (e.g. created with start = now+5min)
        thresholds = [
            ("reminder_10m_sent", 10 * 60,   0,        10),      # 0 – 10 min before
            ("reminder_1h_sent",  60 * 60,   10 * 60,  60),      # 10 min – 1 h before
            ("reminder_24h_sent", 24 * 3600, 60 * 60,  1440),    # 1 h – 24 h before
        ]

        for col, upper, lower, minutes in thresholds:
            async with db.execute(
                f"""
                SELECT e.id, e.title, e.start_time, g.reminders_channel_id
                FROM events e
                LEFT JOIN guild_config g ON g.guild_id = e.guild_id
                WHERE e.{col} = 0 AND e.start_time > ? AND e.start_time <= ?
                """,
                (now + lower, now + upper),
            ) as cur:
                rows = await cur.fetchall()

            for event_id, title, start_ts, channel_id in rows:
                if not channel_id:
                    continue
                channel = self.bot.get_channel(channel_id)
                if not channel:
                    continue
                start = datetime.fromtimestamp(start_ts, tz=timezone.utc)
                try:
                    await channel.send(embed=reminder(title, start, minutes))
                    await db.execute(f"UPDATE events SET {col} = 1 WHERE id = ?", (event_id,))
                    await db.commit()
                    log.info("Reminder sent: '%s' (%d min) → #%s", title, minutes, channel.name)
                except Exception as e:
                    log.error("Failed to send reminder for event %s: %s", event_id, e)

    @board_refresh_loop.before_loop
    @reminder_loop.before_loop
    async def before_loops(self):
        await self.bot.wait_until_ready()


async def setup(bot: commands.Bot):
    await bot.add_cog(Events(bot))
