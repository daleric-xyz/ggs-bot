"""Event creation — Discord scheduled events, WOM competitions, Google Calendar."""
from datetime import datetime, timezone, timedelta
import re

import discord
from discord import app_commands
from discord.ext import commands, tasks

from bot.utils.checks import is_mod
from bot.utils.embeds import GOLD, event_announce, reminder, error, success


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
        label="Location / voice channel (optional)",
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

        title       = self.title_input.value.strip()
        description = self.description.value.strip()
        location    = self.location.value.strip() or None

        discord_event_id = None
        wom_id           = None
        gcal_id          = None

        # Discord scheduled event
        try:
            entity_type = discord.EntityType.external
            metadata    = discord.EntityMetadata(location=location or "TBA")
            disc_event  = await interaction.guild.create_scheduled_event(
                name=title,
                description=description or None,
                start_time=start,
                end_time=end,
                entity_type=entity_type,
                entity_metadata=metadata,
                privacy_level=discord.PrivacyLevel.guild_only,
            )
            discord_event_id = disc_event.id
        except Exception as exc:
            pass  # non-fatal

        # Google Calendar
        gcal = getattr(interaction.client, "gcal", None)
        if gcal and gcal.calendar_id:
            try:
                gcal_id = await gcal.create_event(title, description, start, end)
            except Exception:
                pass

        # Persist
        db = interaction.client.db
        async with db.execute(
            """
            INSERT INTO events
                (guild_id, discord_event_id, gcal_event_id, title, description, event_type, start_time, end_time)
            VALUES (?, ?, ?, ?, ?, 'custom', ?, ?)
            """,
            (
                interaction.guild_id,
                discord_event_id,
                gcal_id,
                title,
                description,
                int(start.timestamp()),
                int(end.timestamp()),
            ),
        ) as cur:
            event_id = cur.lastrowid
        await db.commit()

        # Announce
        embed = event_announce(title, description or "No description provided.", start, end)
        announce_msg = None

        async with db.execute(
            "SELECT events_channel_id FROM guild_config WHERE guild_id = ?",
            (interaction.guild_id,),
        ) as cur:
            row = await cur.fetchone()

        if row and row[0]:
            channel = interaction.guild.get_channel(row[0])
            if channel:
                announce_msg = await channel.send(embed=embed)
                await db.execute(
                    "UPDATE events SET announcement_message_id = ? WHERE id = ?",
                    (announce_msg.id, event_id),
                )
                await db.commit()

        await interaction.followup.send(embed=success(f"Event **{title}** created."), ephemeral=True)


class EventsPanel(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=120)

    @discord.ui.button(label="Create Event", style=discord.ButtonStyle.success, emoji="📅")
    async def create(self, interaction: discord.Interaction, _: discord.ui.Button):
        await interaction.response.send_modal(EventCreateModal())

    @discord.ui.button(label="Upcoming Events", style=discord.ButtonStyle.secondary, emoji="📋")
    async def upcoming(self, interaction: discord.Interaction, _: discord.ui.Button):
        now = int(datetime.now(timezone.utc).timestamp())
        db  = interaction.client.db
        async with db.execute(
            """
            SELECT title, start_time, end_time, event_type FROM events
            WHERE guild_id = ? AND end_time > ?
            ORDER BY start_time ASC LIMIT 10
            """,
            (interaction.guild_id, now),
        ) as cur:
            rows = await cur.fetchall()

        if not rows:
            await interaction.response.send_message(
                embed=error("No upcoming events."), ephemeral=True
            )
            return

        embed = discord.Embed(title="📋 Upcoming Events", colour=GOLD)
        for title, start_ts, end_ts, etype in rows:
            start = datetime.fromtimestamp(start_ts, tz=timezone.utc)
            end   = datetime.fromtimestamp(end_ts,   tz=timezone.utc)
            embed.add_field(
                name=f"{title} ({etype})",
                value=f"{discord.utils.format_dt(start, 'F')} → {discord.utils.format_dt(end, 'f')}",
                inline=False,
            )
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @discord.ui.button(label="Cancel Event", style=discord.ButtonStyle.danger, emoji="🗑️")
    async def cancel(self, interaction: discord.Interaction, _: discord.ui.Button):
        await interaction.response.send_message(
            embed=error("Select the event to cancel with `/event cancel <id>`."),
            ephemeral=True,
        )


class Events(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.reminder_loop.start()

    def cog_unload(self):
        self.reminder_loop.cancel()

    @app_commands.command(name="events", description="Open the events panel")
    @is_mod()
    async def events(self, interaction: discord.Interaction):
        embed = discord.Embed(
            title="📅 Events Manager",
            description="Create and manage clan events.",
            colour=GOLD,
        )
        await interaction.response.send_message(embed=embed, view=EventsPanel(), ephemeral=True)

    @app_commands.command(name="event_cancel", description="Cancel an event by ID")
    @is_mod()
    async def event_cancel(self, interaction: discord.Interaction, event_id: int):
        db = interaction.client.db
        async with db.execute(
            "SELECT title, discord_event_id, gcal_event_id FROM events WHERE id = ? AND guild_id = ?",
            (event_id, interaction.guild_id),
        ) as cur:
            row = await cur.fetchone()

        if not row:
            await interaction.response.send_message(
                embed=error("Event not found."), ephemeral=True
            )
            return

        title, discord_event_id, gcal_event_id = row

        if discord_event_id:
            try:
                disc_event = await interaction.guild.fetch_scheduled_event(discord_event_id)
                await disc_event.delete()
            except Exception:
                pass

        gcal = getattr(interaction.client, "gcal", None)
        if gcal and gcal_event_id:
            try:
                await gcal.delete_event(gcal_event_id)
            except Exception:
                pass

        await db.execute("DELETE FROM events WHERE id = ?", (event_id,))
        await db.commit()
        await interaction.response.send_message(
            embed=success(f"Event **{title}** cancelled."), ephemeral=True
        )

    @tasks.loop(minutes=1)
    async def reminder_loop(self):
        now = int(datetime.now(timezone.utc).timestamp())
        db  = self.bot.db

        thresholds = [
            ("reminder_10m_sent", 10  * 60, 10),
            ("reminder_1h_sent",  60  * 60, 60),
            ("reminder_24h_sent", 24  * 3600, 1440),
        ]

        for col, window, minutes in thresholds:
            async with db.execute(
                f"""
                SELECT e.id, e.title, e.start_time, g.reminders_channel_id
                FROM events e
                LEFT JOIN guild_config g ON g.guild_id = e.guild_id
                WHERE e.{col} = 0
                  AND e.start_time BETWEEN ? AND ?
                """,
                (now, now + window),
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
                except Exception:
                    pass

    @reminder_loop.before_loop
    async def before_loop(self):
        await self.bot.wait_until_ready()


async def setup(bot: commands.Bot):
    await bot.add_cog(Events(bot))
