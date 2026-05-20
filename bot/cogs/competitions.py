"""BotW / SotW — auto-scheduler, pool management, WOM integration, results posting."""
import json
import random
from datetime import datetime, timezone, timedelta
from pathlib import Path

import discord
from discord import app_commands
from discord.ext import commands, tasks

from bot.utils.checks import is_mod
from bot.utils.embeds import GOLD, competition_announce, competition_results, error, success
from bot.utils.wiki import sprite


BOSSES: list[dict] = json.loads(Path("data/bosses.json").read_text())
SKILLS: list[dict] = json.loads(Path("data/skills.json").read_text())

_BOSS_MAP = {b["name"]: b for b in BOSSES}
_SKILL_MAP = {s["name"]: s for s in SKILLS}


def _next_monday_midnight() -> datetime:
    now  = datetime.now(timezone.utc)
    days = (7 - now.weekday()) % 7 or 7
    return (now + timedelta(days=days)).replace(hour=0, minute=0, second=0, microsecond=0)


async def _pick_from_pool(db, guild_id: int, pool_type: str, items: list[dict]) -> dict:
    """Return the least-recently-used item not excluded from the pool."""
    async with db.execute(
        """
        SELECT item_name, last_used_at FROM competition_pool
        WHERE guild_id = ? AND pool_type = ? AND excluded = 0
        ORDER BY last_used_at ASC NULLS FIRST
        LIMIT 1
        """,
        (guild_id, pool_type),
    ) as cur:
        row = await cur.fetchone()

    if row:
        name = row[0]
        item_map = _BOSS_MAP if pool_type == "boss" else _SKILL_MAP
        return item_map.get(name, items[0])

    # Pool not seeded yet — seed it, then pick first
    for item in items:
        await db.execute(
            """
            INSERT INTO competition_pool (guild_id, pool_type, item_name)
            VALUES (?, ?, ?)
            ON CONFLICT DO NOTHING
            """,
            (guild_id, pool_type, item["name"]),
        )
    await db.commit()
    return items[0]


async def _mark_used(db, guild_id: int, pool_type: str, item_name: str) -> None:
    now = int(datetime.now(timezone.utc).timestamp())
    await db.execute(
        """
        INSERT INTO competition_pool (guild_id, pool_type, item_name, last_used_at, use_count)
        VALUES (?, ?, ?, ?, 1)
        ON CONFLICT(guild_id, pool_type, item_name)
        DO UPDATE SET last_used_at = excluded.last_used_at, use_count = use_count + 1
        """,
        (guild_id, pool_type, item_name, now),
    )
    await db.commit()


async def _run_competition(
    bot: commands.Bot,
    guild: discord.Guild,
    comp_type: str,
    item: dict,
    start: datetime,
    end: datetime,
) -> None:
    db  = bot.db
    wom = getattr(bot, "wom", None)

    wom_id  = None
    wom_url = None

    if wom and wom.group_id:
        try:
            data   = await wom.create_competition(
                title=f"{item['name']} {'BotW' if comp_type == 'botw' else 'SotW'}",
                metric=item["wom_metric"],
                starts_at=start,
                ends_at=end,
            )
            wom_id  = data.get("id")
            wom_url = wom.competition_url(wom_id) if wom_id else None
        except Exception:
            pass

    thumb = sprite(item["wiki_image"])
    embed = competition_announce(
        comp_type, item["name"], start, end, wom_url=wom_url, thumbnail=thumb, colour=item.get("colour", GOLD)
    )

    async with db.execute(
        "SELECT events_channel_id FROM guild_config WHERE guild_id = ?", (guild.id,)
    ) as cur:
        cfg = await cur.fetchone()

    if cfg and cfg[0]:
        channel = guild.get_channel(cfg[0])
        if channel:
            await channel.send(embed=embed)

    async with db.execute(
        """
        INSERT INTO events (guild_id, wom_competition_id, title, event_type, boss_or_skill, start_time, end_time)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            guild.id,
            wom_id,
            f"{item['name']} {'BotW' if comp_type == 'botw' else 'SotW'}",
            comp_type,
            item["name"],
            int(start.timestamp()),
            int(end.timestamp()),
        ),
    ) as cur:
        pass
    await db.commit()
    await _mark_used(db, guild.id, "boss" if comp_type == "botw" else "skill", item["name"])


class BossSelectView(discord.ui.View):
    def __init__(self, guild_id: int):
        super().__init__(timeout=60)
        options = [
            discord.SelectOption(label=b["name"], value=b["name"])
            for b in BOSSES[:25]
        ]
        self.add_item(BossSelect(guild_id, options))


class BossSelect(discord.ui.Select):
    def __init__(self, guild_id: int, options: list[discord.SelectOption]):
        super().__init__(placeholder="Choose a boss…", options=options)
        self.guild_id = guild_id

    async def callback(self, interaction: discord.Interaction):
        item  = _BOSS_MAP[self.values[0]]
        start = datetime.now(timezone.utc).replace(second=0, microsecond=0) + timedelta(minutes=5)
        end   = _next_monday_midnight()
        await _run_competition(interaction.client, interaction.guild, "botw", item, start, end)
        await interaction.response.send_message(
            embed=success(f"BotW started: **{item['name']}**"), ephemeral=True
        )


class SkillSelectView(discord.ui.View):
    def __init__(self, guild_id: int):
        super().__init__(timeout=60)
        options = [
            discord.SelectOption(label=s["name"], value=s["name"])
            for s in SKILLS
        ]
        self.add_item(SkillSelect(guild_id, options))


class SkillSelect(discord.ui.Select):
    def __init__(self, guild_id: int, options: list[discord.SelectOption]):
        super().__init__(placeholder="Choose a skill…", options=options)
        self.guild_id = guild_id

    async def callback(self, interaction: discord.Interaction):
        item  = _SKILL_MAP[self.values[0]]
        start = datetime.now(timezone.utc).replace(second=0, microsecond=0) + timedelta(minutes=5)
        end   = _next_monday_midnight()
        await _run_competition(interaction.client, interaction.guild, "sotw", item, start, end)
        await interaction.response.send_message(
            embed=success(f"SotW started: **{item['name']}**"), ephemeral=True
        )


class CompPanel(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=120)

    @discord.ui.button(label="Auto BotW", style=discord.ButtonStyle.success, emoji="🗡️")
    async def auto_botw(self, interaction: discord.Interaction, _: discord.ui.Button):
        item  = await _pick_from_pool(interaction.client.db, interaction.guild_id, "boss", BOSSES)
        start = datetime.now(timezone.utc).replace(second=0, microsecond=0) + timedelta(minutes=5)
        end   = _next_monday_midnight()
        await _run_competition(interaction.client, interaction.guild, "botw", item, start, end)
        await interaction.response.send_message(
            embed=success(f"BotW auto-started: **{item['name']}**"), ephemeral=True
        )

    @discord.ui.button(label="Pick BotW Boss", style=discord.ButtonStyle.primary, emoji="🔍")
    async def pick_botw(self, interaction: discord.Interaction, _: discord.ui.Button):
        await interaction.response.send_message(
            "Choose a boss:", view=BossSelectView(interaction.guild_id), ephemeral=True
        )

    @discord.ui.button(label="Auto SotW", style=discord.ButtonStyle.success, emoji="⚔️")
    async def auto_sotw(self, interaction: discord.Interaction, _: discord.ui.Button):
        item  = await _pick_from_pool(interaction.client.db, interaction.guild_id, "skill", SKILLS)
        start = datetime.now(timezone.utc).replace(second=0, microsecond=0) + timedelta(minutes=5)
        end   = _next_monday_midnight()
        await _run_competition(interaction.client, interaction.guild, "sotw", item, start, end)
        await interaction.response.send_message(
            embed=success(f"SotW auto-started: **{item['name']}**"), ephemeral=True
        )

    @discord.ui.button(label="Pick SotW Skill", style=discord.ButtonStyle.primary, emoji="🔍")
    async def pick_sotw(self, interaction: discord.Interaction, _: discord.ui.Button):
        await interaction.response.send_message(
            "Choose a skill:", view=SkillSelectView(interaction.guild_id), ephemeral=True
        )

    @discord.ui.button(label="Current Results", style=discord.ButtonStyle.secondary, emoji="🏆", row=1)
    async def results(self, interaction: discord.Interaction, _: discord.ui.Button):
        await interaction.response.defer(ephemeral=True)
        now = int(datetime.now(timezone.utc).timestamp())
        db  = interaction.client.db

        async with db.execute(
            """
            SELECT id, title, event_type, boss_or_skill, wom_competition_id, start_time, end_time
            FROM events
            WHERE guild_id = ? AND event_type IN ('botw','sotw') AND end_time > ?
            ORDER BY start_time DESC LIMIT 1
            """,
            (interaction.guild_id, now),
        ) as cur:
            row = await cur.fetchone()

        if not row:
            await interaction.followup.send(embed=error("No active competition found."), ephemeral=True)
            return

        _, title, comp_type, item_name, wom_id, *_ = row
        participants = []

        wom = getattr(interaction.client, "wom", None)
        if wom and wom_id:
            try:
                participants = await wom.get_competition_top5(wom_id)
            except Exception:
                pass

        item_map = _BOSS_MAP if comp_type == "botw" else _SKILL_MAP
        item     = item_map.get(item_name, {})
        thumb    = sprite(item.get("wiki_image", "")) if item else None
        embed    = competition_results(comp_type, item_name, participants, thumbnail=thumb, colour=item.get("colour", GOLD))

        await interaction.followup.send(embed=embed, ephemeral=True)


class Competitions(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.weekly_scheduler.start()

    def cog_unload(self):
        self.weekly_scheduler.cancel()

    @app_commands.command(name="competition", description="Open the competition management panel")
    @is_mod()
    async def competition(self, interaction: discord.Interaction):
        embed = discord.Embed(
            title="🏆 Competition Manager",
            description=(
                "Manage Boss of the Week and Skill of the Week.\n\n"
                "**Auto** picks the least-recently-used from the pool.\n"
                "**Pick** lets you choose manually."
            ),
            colour=GOLD,
        )
        await interaction.response.send_message(embed=embed, view=CompPanel(), ephemeral=True)

    @tasks.loop(hours=24)
    async def weekly_scheduler(self):
        """Auto-start BotW and SotW every Monday at midnight UTC if enabled."""
        now = datetime.now(timezone.utc)
        if now.weekday() != 0 or now.hour != 0:
            return

        db = self.bot.db
        async with db.execute(
            "SELECT guild_id, botw_enabled, sotw_enabled FROM guild_config"
        ) as cur:
            rows = await cur.fetchall()

        start = now.replace(minute=0, second=0, microsecond=0)
        end   = start + timedelta(days=7)

        for guild_id, botw_enabled, sotw_enabled in rows:
            guild = self.bot.get_guild(guild_id)
            if not guild:
                continue
            if botw_enabled:
                item = await _pick_from_pool(db, guild_id, "boss", BOSSES)
                await _run_competition(self.bot, guild, "botw", item, start, end)
            if sotw_enabled:
                item = await _pick_from_pool(db, guild_id, "skill", SKILLS)
                await _run_competition(self.bot, guild, "sotw", item, start, end)

    @weekly_scheduler.before_loop
    async def before_scheduler(self):
        await self.bot.wait_until_ready()


async def setup(bot: commands.Bot):
    await bot.add_cog(Competitions(bot))
