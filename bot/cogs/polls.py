"""Poll system — button-based voting with live result embeds."""
import json
import logging
from datetime import datetime, timezone, timedelta

import discord
from discord import app_commands
from discord.ext import commands, tasks

from bot.utils.checks import is_mod
from bot.utils.embeds import GOLD, poll_embed, error, success

log = logging.getLogger("ggs-bot")


class PollCreateModal(discord.ui.Modal, title="Create a Poll"):
    question = discord.ui.TextInput(
        label="Question",
        placeholder="What should we do for next BotW?",
        max_length=200,
    )
    options_input = discord.ui.TextInput(
        label="Options (one per line, 2–10)",
        style=discord.TextStyle.paragraph,
        placeholder="Zulrah\nVorkath\nChambers of Xeric",
        max_length=600,
    )
    duration_hours = discord.ui.TextInput(
        label="Duration (hours)",
        placeholder="24",
        default="24",
        max_length=4,
    )

    def __init__(self, channel_id: int):
        super().__init__()
        self.channel_id = channel_id

    async def on_submit(self, interaction: discord.Interaction):
        options = [o.strip() for o in self.options_input.value.strip().splitlines() if o.strip()]
        if not 2 <= len(options) <= 10:
            await interaction.response.send_message(
                embed=error("Please provide between 2 and 10 options."), ephemeral=True
            )
            return

        channel = interaction.guild.get_channel(self.channel_id)
        if not channel:
            await interaction.response.send_message(embed=error("Poll channel not found."), ephemeral=True)
            return

        try:
            hours = float(self.duration_hours.value.strip())
        except ValueError:
            hours = 24

        closes_at = datetime.now(timezone.utc) + timedelta(hours=hours)
        question  = self.question.value.strip()

        db = interaction.client.db
        async with db.execute(
            "INSERT INTO polls (guild_id, channel_id, question, options, closes_at) VALUES (?, ?, ?, ?, ?)",
            (interaction.guild_id, channel.id, question, json.dumps(options), int(closes_at.timestamp())),
        ) as cur:
            poll_id = cur.lastrowid
        await db.commit()

        embed = poll_embed(poll_id, question, options, {})
        embed.add_field(name="Closes", value=discord.utils.format_dt(closes_at, "R"), inline=False)
        view = PollVoteView(poll_id, options)

        await interaction.response.defer(ephemeral=True)
        msg = await channel.send(embed=embed, view=view)

        await db.execute("UPDATE polls SET message_id = ? WHERE id = ?", (msg.id, poll_id))
        await db.commit()

        interaction.client.add_view(view, message_id=msg.id)
        log.info("Poll created: id=%s '%s' options=%d channel=%s", poll_id, question, len(options), channel.name)
        await interaction.followup.send(embed=success(f"Poll posted to {channel.mention}."), ephemeral=True)


class PollChannelView(discord.ui.View):
    """Channel picker shown before the poll modal — mirrors the announcement flow."""

    def __init__(self, default_channel_id: int | None):
        super().__init__(timeout=180)
        self.channel_id = default_channel_id

    @discord.ui.select(
        cls=discord.ui.ChannelSelect,
        placeholder="Override channel (leave blank to use default)",
        channel_types=[discord.ChannelType.text],
        min_values=0, max_values=1,
    )
    async def override_channel(self, interaction: discord.Interaction, select: discord.ui.ChannelSelect):
        if select.values:
            self.channel_id = select.values[0].id
        await interaction.response.defer()

    @discord.ui.button(label="Create Poll", style=discord.ButtonStyle.success, emoji="📊", row=1)
    async def create(self, interaction: discord.Interaction, _: discord.ui.Button):
        if not self.channel_id:
            await interaction.response.send_message(
                embed=error("No channel configured. Set one in `/admin` → Channels."), ephemeral=True
            )
            return
        await interaction.response.send_modal(PollCreateModal(self.channel_id))


class PollVoteView(discord.ui.View):
    def __init__(self, poll_id: int, options: list[str]):
        super().__init__(timeout=None)
        self.poll_id = poll_id
        for i, label in enumerate(options):
            self.add_item(VoteButton(poll_id=poll_id, option_index=i, label=label))
        self.add_item(CloseButton(poll_id=poll_id))


class VoteButton(discord.ui.Button):
    def __init__(self, poll_id: int, option_index: int, label: str):
        super().__init__(
            style=discord.ButtonStyle.primary,
            label=label[:80],
            custom_id=f"poll:{poll_id}:vote:{option_index}",
        )
        self.poll_id      = poll_id
        self.option_index = option_index

    async def callback(self, interaction: discord.Interaction):
        db = interaction.client.db

        async with db.execute("SELECT is_closed, options FROM polls WHERE id = ?", (self.poll_id,)) as cur:
            row = await cur.fetchone()

        if not row or row[0]:
            await interaction.response.send_message(
                embed=error("This poll is closed."), ephemeral=True
            )
            return

        options = json.loads(row[1])

        async with db.execute(
            "SELECT 1 FROM poll_votes WHERE poll_id = ? AND user_id = ? AND option_index = ?",
            (self.poll_id, interaction.user.id, self.option_index),
        ) as cur:
            already_voted = await cur.fetchone()

        if already_voted:
            await db.execute(
                "DELETE FROM poll_votes WHERE poll_id = ? AND user_id = ? AND option_index = ?",
                (self.poll_id, interaction.user.id, self.option_index),
            )
        else:
            await db.execute(
                "INSERT INTO poll_votes (poll_id, user_id, option_index) VALUES (?, ?, ?)",
                (self.poll_id, interaction.user.id, self.option_index),
            )
        await db.commit()

        votes = await _get_votes(db, self.poll_id)
        async with db.execute("SELECT question FROM polls WHERE id = ?", (self.poll_id,)) as cur:
            q_row = await cur.fetchone()
        question = q_row[0] if q_row else "Poll"

        embed = poll_embed(self.poll_id, question, options, votes)
        await interaction.response.edit_message(embed=embed)


class CloseButton(discord.ui.Button):
    def __init__(self, poll_id: int):
        super().__init__(
            style=discord.ButtonStyle.danger,
            label="Close Poll",
            emoji="🔒",
            custom_id=f"poll:{poll_id}:close",
        )
        self.poll_id = poll_id

    async def callback(self, interaction: discord.Interaction):
        if not await _has_mod_perms(interaction):
            await interaction.response.send_message(
                embed=error("Only mods can close polls."), ephemeral=True
            )
            return

        await _close_poll(interaction.client.db, self.poll_id, interaction.message)
        await interaction.response.send_message(embed=success("Poll closed."), ephemeral=True)


class PollsPanel(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=120)

    @discord.ui.button(label="Create Poll", style=discord.ButtonStyle.success, emoji="📊")
    async def create(self, interaction: discord.Interaction, _: discord.ui.Button):
        await _send_poll_prompt(interaction)

    @discord.ui.button(label="List Active Polls", style=discord.ButtonStyle.secondary, emoji="📋")
    async def list_active(self, interaction: discord.Interaction, _: discord.ui.Button):
        db = interaction.client.db
        async with db.execute(
            "SELECT id, question, closes_at FROM polls WHERE guild_id = ? AND is_closed = 0",
            (interaction.guild_id,),
        ) as cur:
            rows = await cur.fetchall()

        if not rows:
            await interaction.response.send_message(
                embed=error("No active polls."), ephemeral=True
            )
            return

        embed = discord.Embed(title="📋 Active Polls", colour=GOLD)
        for pid, question, closes_at in rows:
            ts = discord.utils.format_dt(datetime.fromtimestamp(closes_at, tz=timezone.utc), "R")
            embed.add_field(name=f"#{pid} — {question}", value=f"Closes {ts}", inline=False)
        await interaction.response.send_message(embed=embed, ephemeral=True)


class Polls(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.auto_close_loop.start()

    def cog_unload(self):
        self.auto_close_loop.cancel()

    @app_commands.command(name="poll", description="Open the poll management panel")
    @is_mod()
    async def poll(self, interaction: discord.Interaction):
        embed = discord.Embed(
            title="📊 Poll Manager",
            description="Create and manage polls for the clan.",
            colour=GOLD,
        )
        await interaction.response.send_message(embed=embed, view=PollsPanel(), ephemeral=True)

    async def restore_views(self):
        """Re-register persistent vote views for open polls on startup."""
        db = self.bot.db
        async with db.execute(
            "SELECT id, options, message_id FROM polls WHERE is_closed = 0 AND message_id IS NOT NULL"
        ) as cur:
            rows = await cur.fetchall()

        for poll_id, options_json, message_id in rows:
            options = json.loads(options_json)
            view = PollVoteView(poll_id, options)
            self.bot.add_view(view, message_id=message_id)

    @tasks.loop(minutes=1)
    async def auto_close_loop(self):
        now = int(datetime.now(timezone.utc).timestamp())
        db  = self.bot.db
        async with db.execute(
            "SELECT id, channel_id, message_id, question, options FROM polls WHERE is_closed = 0 AND closes_at <= ?",
            (now,),
        ) as cur:
            rows = await cur.fetchall()

        for poll_id, channel_id, message_id, question, options_json in rows:
            channel = self.bot.get_channel(channel_id)
            try:
                if channel and message_id:
                    await _close_poll(db, poll_id, await channel.fetch_message(message_id))
                    continue
            except discord.NotFound:
                pass
            except discord.HTTPException as e:
                log.warning("Could not close poll %s, will retry: %s", poll_id, e)
                continue
            # The message or channel is gone, so there's nothing to update — just close the record
            await db.execute("UPDATE polls SET is_closed = 1 WHERE id = ?", (poll_id,))
            await db.commit()

    @auto_close_loop.before_loop
    async def before_loop(self):
        await self.bot.wait_until_ready()
        await self.restore_views()


async def _get_votes(db, poll_id: int) -> dict[int, int]:
    async with db.execute(
        "SELECT option_index, COUNT(*) FROM poll_votes WHERE poll_id = ? GROUP BY option_index",
        (poll_id,),
    ) as cur:
        rows = await cur.fetchall()
    return {row[0]: row[1] for row in rows}


async def _get_voters(db, poll_id: int) -> dict[int, list[int]]:
    async with db.execute(
        "SELECT option_index, user_id FROM poll_votes WHERE poll_id = ? ORDER BY option_index, voted_at",
        (poll_id,),
    ) as cur:
        rows = await cur.fetchall()
    result: dict[int, list[int]] = {}
    for option_index, user_id in rows:
        result.setdefault(option_index, []).append(user_id)
    return result


async def _close_poll(db, poll_id: int, message: discord.Message) -> None:
    async with db.execute(
        "SELECT question, options FROM polls WHERE id = ?", (poll_id,)
    ) as cur:
        row = await cur.fetchone()
    if not row:
        return

    question, options_json = row
    options = json.loads(options_json)
    votes   = await _get_votes(db, poll_id)
    voters  = await _get_voters(db, poll_id)

    embed = poll_embed(poll_id, question, options, votes, closed=True, voters=voters)
    await message.edit(embed=embed, view=None)

    await db.execute("UPDATE polls SET is_closed = 1 WHERE id = ?", (poll_id,))
    await db.commit()
    log.info("Poll closed: id=%s '%s'", poll_id, question)


async def _send_poll_prompt(interaction: discord.Interaction) -> None:
    async with interaction.client.db.execute(
        "SELECT polls_channel_id FROM guild_config WHERE guild_id = ?",
        (interaction.guild_id,),
    ) as cur:
        row = await cur.fetchone()
    default_id = row[0] if row else None
    ch  = interaction.guild.get_channel(default_id) if default_id else None
    desc = (
        f"Default channel: {ch.mention}" if ch
        else "⚠️ No default polls channel set — configure one in `/admin` → Channels."
    )
    embed = discord.Embed(
        title="📊 Create Poll",
        description=desc + "\n\nOptionally override the channel below, then click **Create Poll**.",
        colour=GOLD,
    )
    await interaction.response.send_message(embed=embed, view=PollChannelView(default_id), ephemeral=True)


async def _has_mod_perms(interaction: discord.Interaction) -> bool:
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
    if row:
        role_ids = {r for r in row if r}
        if role_ids & {r.id for r in member.roles}:
            return True
    return False


async def setup(bot: commands.Bot):
    await bot.add_cog(Polls(bot))
