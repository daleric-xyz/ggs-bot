"""Static persistent control panel posted directly in a channel."""
import discord
from discord.ext import commands

from bot.utils.embeds import GOLD, error


# ── Permission helper ─────────────────────────────────────────────────────────

async def _is_mod(interaction: discord.Interaction) -> bool:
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


async def _deny(interaction: discord.Interaction) -> None:
    await interaction.response.send_message(
        embed=error("You need to be a Clan Mod or Admin to use this."),
        ephemeral=True,
    )


# ── Events panel ──────────────────────────────────────────────────────────────

class StaticEventsPanel(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Create Event", style=discord.ButtonStyle.success, emoji="📅",
                       custom_id="static:events:create")
    async def create(self, interaction: discord.Interaction, _: discord.ui.Button):
        if not await _is_mod(interaction):
            return await _deny(interaction)
        from bot.cogs.events import EventCreateModal
        await interaction.response.send_modal(EventCreateModal())

    @discord.ui.button(label="Upcoming Events", style=discord.ButtonStyle.secondary, emoji="📋",
                       custom_id="static:events:upcoming")
    async def upcoming(self, interaction: discord.Interaction, _: discord.ui.Button):
        from bot.utils.containers import events_board_container
        events = list(await interaction.guild.fetch_scheduled_events())
        await interaction.response.send_message(view=events_board_container(events), ephemeral=True)

    @discord.ui.button(label="Refresh Board", style=discord.ButtonStyle.secondary, emoji="🔄",
                       custom_id="static:events:refresh")
    async def refresh(self, interaction: discord.Interaction, _: discord.ui.Button):
        if not await _is_mod(interaction):
            return await _deny(interaction)
        await interaction.response.defer(ephemeral=True)
        await interaction.client.get_cog("Events").refresh_board(interaction.guild)
        await interaction.followup.send("Events board refreshed.", ephemeral=True)


# ── Competition panel ─────────────────────────────────────────────────────────

class StaticCompPanel(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Auto BotW", style=discord.ButtonStyle.success, emoji="🗡️",
                       custom_id="static:comp:auto_botw")
    async def auto_botw(self, interaction: discord.Interaction, _: discord.ui.Button):
        if not await _is_mod(interaction):
            return await _deny(interaction)
        from bot.cogs.competitions import _pick_from_pool, _run_competition, BOSSES, _next_monday_midnight
        from datetime import datetime, timezone, timedelta
        await interaction.response.defer(ephemeral=True)
        item  = await _pick_from_pool(interaction.client.db, interaction.guild_id, "boss", BOSSES)
        start = datetime.now(timezone.utc).replace(second=0, microsecond=0) + timedelta(minutes=5)
        end   = _next_monday_midnight()
        await _run_competition(interaction.client, interaction.guild, "botw", item, start, end)
        await interaction.followup.send(f"BotW auto-started: **{item['name']}**", ephemeral=True)

    @discord.ui.button(label="Pick BotW", style=discord.ButtonStyle.primary, emoji="🔍",
                       custom_id="static:comp:pick_botw")
    async def pick_botw(self, interaction: discord.Interaction, _: discord.ui.Button):
        if not await _is_mod(interaction):
            return await _deny(interaction)
        from bot.cogs.competitions import BossSelectView
        await interaction.response.send_message(
            "Choose a boss:", view=BossSelectView(interaction.guild_id), ephemeral=True
        )

    @discord.ui.button(label="Auto SotW", style=discord.ButtonStyle.success, emoji="⚔️",
                       custom_id="static:comp:auto_sotw")
    async def auto_sotw(self, interaction: discord.Interaction, _: discord.ui.Button):
        if not await _is_mod(interaction):
            return await _deny(interaction)
        from bot.cogs.competitions import _pick_from_pool, _run_competition, SKILLS, _next_monday_midnight
        from datetime import datetime, timezone, timedelta
        await interaction.response.defer(ephemeral=True)
        item  = await _pick_from_pool(interaction.client.db, interaction.guild_id, "skill", SKILLS)
        start = datetime.now(timezone.utc).replace(second=0, microsecond=0) + timedelta(minutes=5)
        end   = _next_monday_midnight()
        await _run_competition(interaction.client, interaction.guild, "sotw", item, start, end)
        await interaction.followup.send(f"SotW auto-started: **{item['name']}**", ephemeral=True)

    @discord.ui.button(label="Pick SotW", style=discord.ButtonStyle.primary, emoji="🔍",
                       custom_id="static:comp:pick_sotw")
    async def pick_sotw(self, interaction: discord.Interaction, _: discord.ui.Button):
        if not await _is_mod(interaction):
            return await _deny(interaction)
        from bot.cogs.competitions import SkillSelectView
        await interaction.response.send_message(
            "Choose a skill:", view=SkillSelectView(interaction.guild_id), ephemeral=True
        )

    @discord.ui.button(label="Results", style=discord.ButtonStyle.secondary, emoji="🏆",
                       custom_id="static:comp:results", row=1)
    async def results(self, interaction: discord.Interaction, _: discord.ui.Button):
        if not await _is_mod(interaction):
            return await _deny(interaction)
        from bot.cogs.competitions import _BOSS_MAP, _SKILL_MAP, SKILLS
        from bot.utils.embeds import competition_results, GOLD
        from bot.utils.wiki import sprite
        from datetime import datetime, timezone
        await interaction.response.defer(ephemeral=True)
        now = int(datetime.now(timezone.utc).timestamp())
        async with interaction.client.db.execute(
            """
            SELECT event_type, boss_or_skill, wom_competition_id FROM events
            WHERE guild_id = ? AND event_type IN ('botw','sotw') AND end_time > ?
            ORDER BY start_time DESC LIMIT 1
            """,
            (interaction.guild_id, now),
        ) as cur:
            row = await cur.fetchone()
        if not row:
            return await interaction.followup.send(embed=error("No active competition."), ephemeral=True)
        comp_type, item_name, wom_id = row
        participants = []
        wom = getattr(interaction.client, "wom", None)
        if wom and wom_id:
            try:
                participants = await wom.get_competition_standings(wom_id)
            except Exception:
                pass
        item_map      = _BOSS_MAP if comp_type == "botw" else _SKILL_MAP
        item          = item_map.get(item_name, {})
        wom           = getattr(interaction.client, "wom", None)
        temple        = getattr(interaction.client, "temple", None)
        from bot.utils.containers import results_container
        view = results_container(
            comp_type, item, participants,
            wom_comp_url=wom.competition_url(wom_id) if (wom and wom_id) else None,
            wom_group_url=wom.group_url() if wom else None,
            temple_url=temple.group_url() if temple else None,
        )
        await interaction.followup.send(view=view, ephemeral=True)

    @discord.ui.button(label="WOM Competitions", style=discord.ButtonStyle.secondary, emoji="📜",
                       custom_id="static:comp:wom", row=1)
    async def wom_comps(self, interaction: discord.Interaction, _: discord.ui.Button):
        if not await _is_mod(interaction):
            return await _deny(interaction)
        from bot.cogs.competitions import WOMCompetitionsView
        from datetime import datetime, timezone
        await interaction.response.defer(ephemeral=True)
        wom = getattr(interaction.client, "wom", None)
        if not wom:
            return await interaction.followup.send(embed=error("WOM not configured."), ephemeral=True)
        try:
            competitions = await wom.get_group_competitions()
        except Exception as exc:
            return await interaction.followup.send(embed=error(str(exc)), ephemeral=True)
        if not competitions:
            return await interaction.followup.send(embed=error("No competitions found."), ephemeral=True)
        now   = datetime.now(timezone.utc)
        embed = discord.Embed(title="📜 WOM Competitions", colour=GOLD)
        for comp in competitions[:10]:
            ends_at   = datetime.fromisoformat(comp["endsAt"].replace("Z", "+00:00"))
            starts_at = datetime.fromisoformat(comp["startsAt"].replace("Z", "+00:00"))
            status    = "🟢 Live" if starts_at <= now <= ends_at else ("⏳ Upcoming" if now < starts_at else "🔴 Ended")
            embed.add_field(
                name=f"{comp['title']} (#{comp['id']})",
                value=f"{status}\n{discord.utils.format_dt(starts_at, 'd')} → {discord.utils.format_dt(ends_at, 'd')}",
                inline=True,
            )
        await interaction.followup.send(embed=embed, view=WOMCompetitionsView(competitions, wom), ephemeral=True)


# ── Poll panel ────────────────────────────────────────────────────────────────

class StaticPollPanel(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Create Poll", style=discord.ButtonStyle.success, emoji="📊",
                       custom_id="static:polls:create")
    async def create(self, interaction: discord.Interaction, _: discord.ui.Button):
        if not await _is_mod(interaction):
            return await _deny(interaction)
        from bot.cogs.polls import PollCreateModal
        await interaction.response.send_modal(PollCreateModal())

    @discord.ui.button(label="Active Polls", style=discord.ButtonStyle.secondary, emoji="📋",
                       custom_id="static:polls:list")
    async def list_polls(self, interaction: discord.Interaction, _: discord.ui.Button):
        if not await _is_mod(interaction):
            return await _deny(interaction)
        from datetime import datetime, timezone
        async with interaction.client.db.execute(
            "SELECT id, question, closes_at FROM polls WHERE guild_id = ? AND is_closed = 0",
            (interaction.guild_id,),
        ) as cur:
            rows = await cur.fetchall()
        if not rows:
            return await interaction.response.send_message(embed=error("No active polls."), ephemeral=True)
        embed = discord.Embed(title="📋 Active Polls", colour=GOLD)
        for pid, question, closes_at in rows:
            ts = discord.utils.format_dt(
                discord.utils.utcnow().replace(second=0, microsecond=0)
                if not closes_at else
                __import__("datetime").datetime.fromtimestamp(closes_at, tz=timezone.utc),
                "R",
            )
            embed.add_field(name=f"#{pid} — {question}", value=f"Closes {ts}", inline=False)
        await interaction.response.send_message(embed=embed, ephemeral=True)


# ── Embed builders for each panel ─────────────────────────────────────────────

def _events_embed() -> discord.Embed:
    embed = discord.Embed(
        title="📅 Events",
        description=(
            "Create and manage clan events.\n"
            "Events are posted to the events channel and added to the 30-day board."
        ),
        colour=GOLD,
    )
    return embed


def _comp_embed() -> discord.Embed:
    embed = discord.Embed(
        title="🏆 Competitions",
        description=(
            "Manage Boss of the Week and Skill of the Week.\n"
            "**Auto** picks the least-recently-used from the rotation pool.\n"
            "**Pick** lets you choose manually."
        ),
        colour=GOLD,
    )
    return embed


def _polls_embed() -> discord.Embed:
    embed = discord.Embed(
        title="📊 Polls",
        description="Create polls for the clan. Members vote using the buttons on each poll.",
        colour=GOLD,
    )
    return embed


# ── Cog ───────────────────────────────────────────────────────────────────────

class Panel(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        bot.add_view(StaticEventsPanel())
        bot.add_view(StaticCompPanel())
        bot.add_view(StaticPollPanel())

    async def post_panels(self, channel: discord.TextChannel) -> None:
        """Post (or repost) all three panels to the given channel."""
        db = self.bot.db
        async with db.execute(
            "SELECT panel_events_message_id, panel_comp_message_id, panel_polls_message_id FROM guild_config WHERE guild_id = ?",
            (channel.guild.id,),
        ) as cur:
            row = await cur.fetchone()

        existing = dict(zip(["events", "comp", "polls"], row or [None, None, None]))

        panels = [
            ("events", _events_embed(), StaticEventsPanel()),
            ("comp",   _comp_embed(),   StaticCompPanel()),
            ("polls",  _polls_embed(),  StaticPollPanel()),
        ]

        new_ids = {}
        for key, embed, view in panels:
            msg_id = existing.get(key)
            if msg_id:
                try:
                    msg = await channel.fetch_message(msg_id)
                    await msg.edit(embed=embed, view=view)
                    new_ids[key] = msg_id
                    continue
                except discord.NotFound:
                    pass
            msg = await channel.send(embed=embed, view=view)
            new_ids[key] = msg.id

        await db.execute(
            """
            INSERT INTO guild_config (guild_id, panel_channel_id, panel_events_message_id, panel_comp_message_id, panel_polls_message_id)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(guild_id) DO UPDATE SET
                panel_channel_id        = excluded.panel_channel_id,
                panel_events_message_id = excluded.panel_events_message_id,
                panel_comp_message_id   = excluded.panel_comp_message_id,
                panel_polls_message_id  = excluded.panel_polls_message_id
            """,
            (channel.guild.id, channel.id, new_ids["events"], new_ids["comp"], new_ids["polls"]),
        )
        await db.commit()


async def setup(bot: commands.Bot):
    await bot.add_cog(Panel(bot))
