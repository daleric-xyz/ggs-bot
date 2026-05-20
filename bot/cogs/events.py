"""Event management — Discord scheduled events, reminders, and the 30-day events board."""
from datetime import datetime, timezone, timedelta

import discord
from discord import app_commands
from discord.ext import commands, tasks

from bot.utils.checks import is_mod
from bot.utils.embeds import GOLD, DARK, event_announce, reminder, error, success


_DT_FORMATS = ["%d/%m/%Y %H:%M", "%Y-%m-%d %H:%M", "%d-%m-%Y %H:%M"]


def _parse_dt(value: str) -> datetime | None:
    for fmt in _DT_FORMATS:
        try:
            return datetime.strptime(value.strip(), fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def _build_board_embed(events: list[discord.ScheduledEvent]) -> discord.Embed:
    now      = datetime.now(timezone.utc)
    cutoff   = now + timedelta(days=30)
    upcoming = [
        e for e in events
        if e.start_time and now <= e.start_time <= cutoff
        and e.status not in (discord.EventStatus.completed, discord.EventStatus.cancelled)
    ]
    upcoming.sort(key=lambda e: e.start_time)

    embed = discord.Embed(
        title="📅 Upcoming Events — Next 30 Days",
        colour=GOLD,
        timestamp=datetime.now(timezone.utc),
    )
    embed.set_footer(text="Updates every 30 minutes • GGS Clan Bot")

    if not upcoming:
        embed.description = "No events scheduled in the next 30 days.\nMods can use `/events` to create one."
        return embed

    for event in upcoming:
        name  = event.name
        start = discord.utils.format_dt(event.start_time, "F")
        rel   = discord.utils.format_dt(event.start_time, "R")
        desc  = (event.description or "").strip()
        value = f"{start} ({rel})"
        if desc:
            value += f"\n{desc[:100]}{'…' if len(desc) > 100 else ''}"
        if event.url:
            value += f"\n[View event]({event.url})"
        embed.add_field(name=name, value=value, inline=False)

    return embed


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
            entity_metadata=discord.EntityMetadata(location=location),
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
                embed = event_announce(title, desc or "No description.", start, end)
                msg   = await channel.send(embed=embed)
                await db.execute(
                    "UPDATE events SET announcement_message_id = ? WHERE id = ?",
                    (msg.id, event_id),
                )
                await db.commit()

        await interaction.client.get_cog("Events").refresh_board(interaction.guild)
        await interaction.followup.send(embed=success(f"Event **{title}** created."), ephemeral=True)


class EventsPanel(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=120)

    @discord.ui.button(label="Create Event", style=discord.ButtonStyle.success, emoji="📅")
    async def create(self, interaction: discord.Interaction, _: discord.ui.Button):
        await interaction.response.send_modal(EventCreateModal())

    @discord.ui.button(label="Upcoming Events", style=discord.ButtonStyle.secondary, emoji="📋")
    async def upcoming(self, interaction: discord.Interaction, _: discord.ui.Button):
        events = await interaction.guild.fetch_scheduled_events()
        embed  = _build_board_embed(list(events))
        await interaction.response.send_message(embed=embed, ephemeral=True)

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
        embed  = _build_board_embed(events)

        if message_id:
            try:
                msg = await channel.fetch_message(message_id)
                await msg.edit(embed=embed)
                return
            except discord.NotFound:
                pass

        msg = await channel.send(embed=embed)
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

        thresholds = [
            ("reminder_10m_sent", 10 * 60,    10),
            ("reminder_1h_sent",  60 * 60,    60),
            ("reminder_24h_sent", 24 * 3600, 1440),
        ]

        for col, window, minutes in thresholds:
            async with db.execute(
                f"""
                SELECT e.id, e.title, e.start_time, g.reminders_channel_id
                FROM events e
                LEFT JOIN guild_config g ON g.guild_id = e.guild_id
                WHERE e.{col} = 0 AND e.start_time BETWEEN ? AND ?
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

    @board_refresh_loop.before_loop
    @reminder_loop.before_loop
    async def before_loops(self):
        await self.bot.wait_until_ready()


async def setup(bot: commands.Bot):
    await bot.add_cog(Events(bot))
