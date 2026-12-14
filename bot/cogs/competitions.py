"""BotW / SotW — auto-scheduler, pool management, WOM integration, results posting."""
import logging
from datetime import datetime, time as dt_time, timezone, timedelta

import discord
from discord import app_commands
from discord.ext import commands, tasks

from bot.utils.checks import is_mod, check_is_mod
from bot.utils.comps import (
    ACTIVITIES, BOSSES, BY_METRIC, COMP_TYPES, COMP_TYPES_SQL, SKILLS, get_item, goal, min_gain,
    unit as comp_unit,
)
from bot.utils.embeds import FOOTER_TEXT, GOLD, competition_results, error, success
from bot.utils.containers import competition_container, results_container
from bot.utils.wiki import sprite

log = logging.getLogger("ggs-bot")


RESULTS_RETRY_FOR = timedelta(days=2)


_BOSS_MAP   = {b["name"]:      b for b in BOSSES}
_BOSS_BY_M  = {b["wom_metric"]: b for b in BOSSES}
_SKILL_MAP  = {s["name"]:      s for s in SKILLS}

_DT_FORMATS = ["%d/%m/%Y %H:%M", "%Y-%m-%d %H:%M", "%d-%m-%Y %H:%M"]


def _parse_dt(value: str) -> datetime | None:
    for fmt in _DT_FORMATS:
        try:
            return datetime.strptime(value.strip(), fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def _next_monday_midnight() -> datetime:
    now  = datetime.now(timezone.utc)
    days = (7 - now.weekday()) % 7 or 7
    return (now + timedelta(days=days)).replace(hour=0, minute=0, second=0, microsecond=0)


async def _pick_many(
    db, guild_id: int, pool_type: str, items: list[dict], count: int, exclude: str | None = None
) -> list[dict]:
    """Return up to `count` items — random never-used ones first, then least-recently-used."""
    # Ensure every item for this pool has a row — otherwise items that have never been
    # picked, excluded, or marked used are invisible to the WHERE excluded = 0 filter below,
    # which can leave a single already-used item as the only candidate forever.
    for item in items:
        await db.execute(
            "INSERT INTO competition_pool (guild_id, pool_type, item_name) VALUES (?, ?, ?) ON CONFLICT DO NOTHING",
            (guild_id, pool_type, item["name"]),
        )
    await db.commit()

    async with db.execute(
        """
        SELECT item_name FROM competition_pool
        WHERE guild_id = ? AND pool_type = ? AND excluded = 0
          AND (? IS NULL OR item_name != ?)
        ORDER BY (last_used_at IS NOT NULL),
                 CASE WHEN last_used_at IS NULL THEN RANDOM() ELSE last_used_at END
        """,
        (guild_id, pool_type, exclude, exclude),
    ) as cur:
        rows = await cur.fetchall()

    item_map = {i["name"]: i for i in items}
    return [item_map[name] for (name,) in rows if name in item_map][:count]


async def _pick_from_pool(
    db, guild_id: int, pool_type: str, items: list[dict], exclude: str | None = None
) -> dict:
    """Return a random never-used item if any remain, else the least-recently-used one."""
    picked = await _pick_many(db, guild_id, pool_type, items, 1, exclude)
    return picked[0] if picked else items[0]


async def _next_rotation_type(db, guild_id: int) -> str:
    """BotW and SotW alternate — return whichever type didn't run last."""
    async with db.execute(
        "SELECT event_type FROM events WHERE guild_id = ? AND event_type IN ('botw','sotw') ORDER BY created_at DESC LIMIT 1",
        (guild_id,),
    ) as cur:
        last = await cur.fetchone()
    return "sotw" if (last and last[0] == "botw") else "botw"


def _resolve_item(comp_type: str | None, name: str | None) -> tuple[str, dict] | None:
    item = get_item(comp_type, name)
    return (comp_type, item) if comp_type and item else None


def _resolve_override(override: str | None) -> tuple[str, dict] | None:
    """Parse a stored 'botw:Zulrah' style override. Returns None if unset or no longer valid."""
    if not override:
        return None
    if ":" in override:
        return _resolve_item(*override.split(":", 1))
    return _resolve_item("botw", override) or _resolve_item("sotw", override)


async def _choose_next(bot: commands.Bot, guild: discord.Guild) -> tuple[str, dict, int]:
    """Decide the next competition: the member vote's winner, else the normal rotation.

    Returns (comp_type, item, votes) — votes is 0 when the rotation decided.
    """
    from bot.cogs.comp_vote import ballot_winner
    winner = await ballot_winner(bot, guild)
    if winner:
        return winner
    comp_type = await _next_rotation_type(bot.db, guild.id)
    is_skill  = comp_type == "sotw"
    item = await _pick_from_pool(bot.db, guild.id, "skill" if is_skill else "boss", SKILLS if is_skill else BOSSES)
    return comp_type, item, 0


async def _check_recent_use(
    db, guild_id: int, pool_type: str, item_name: str, days: int = 14
) -> bool:
    cutoff = int((datetime.now(timezone.utc) - timedelta(days=days)).timestamp())
    async with db.execute(
        "SELECT last_used_at FROM competition_pool WHERE guild_id = ? AND pool_type = ? AND item_name = ?",
        (guild_id, pool_type, item_name),
    ) as cur:
        row = await cur.fetchone()
    return bool(row and row[0] and row[0] > cutoff)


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
    *,
    force: bool = False,
) -> tuple[str | None, bool]:
    """Start a competition.

    Returns (wom_error, skipped). skipped=True means an overlapping competition of this
    type already existed and force=False, so nothing was created — checked up front,
    before any WOM/Discord/channel side effects, so a skip never leaves orphaned state.
    Pass force=True to start anyway (e.g. running two BotWs concurrently on purpose).
    """
    db  = bot.db
    wom = getattr(bot, "wom", None)

    if not force:
        # Compare against the new competition's own dates, not the current time: last week's
        # ends at 00:05, the same moment this week's starts, and the scheduler runs at 00:00.
        async with db.execute(
            "SELECT id FROM events WHERE guild_id = ? AND event_type = ? AND end_time > ? AND start_time < ?",
            (guild.id, comp_type, int(start.timestamp()), int(end.timestamp())),
        ) as cur:
            if await cur.fetchone():
                log.warning("_run_competition: skipping %s — active competition already exists (guild=%s)", comp_type.upper(), guild.id)
                return None, True

    wom_id        = None
    wom_comp_url  = None
    wom_error     = None
    wom_group_url = wom.group_url() if wom else None
    temple_url    = bot.temple.group_url() if getattr(bot, "temple", None) else None

    if wom and wom.group_id:
        try:
            data         = await wom.create_competition(
                title=f"{item['name']} {COMP_TYPES[comp_type].short}",
                metric=item["wom_metric"],
                starts_at=start,
                ends_at=end,
            )
            wom_id       = data.get("id")
            wom_comp_url = wom.competition_url(wom_id) if wom_id else None
            if wom_id:
                log.info("WOM competition created: %s (id=%s)", item["name"], wom_id)
            else:
                log.error("WOM competition created for %s but response contained no ID — results will post empty. Check WOM manually.", item["name"])
        except Exception as e:
            wom_error = str(e)
            log.error("Failed to create WOM competition for %s: %s", item["name"], e)

    view = competition_container(
        comp_type, item, start, end,
        wom_comp_url=wom_comp_url,
        wom_group_url=wom_group_url,
        temple_url=temple_url,
    )

    async with db.execute(
        "SELECT events_channel_id FROM guild_config WHERE guild_id = ?", (guild.id,)
    ) as cur:
        cfg = await cur.fetchone()

    announce_msg_id  = None
    discord_event_id = None

    if cfg and cfg[0]:
        channel = guild.get_channel(cfg[0])
        if channel:
            msg             = await channel.send(view=view)
            announce_msg_id = msg.id

    # Create a Discord Scheduled Event so it appears on the 30-day board
    label = COMP_TYPES[comp_type].label
    noun  = COMP_TYPES[comp_type].noun
    try:
        disc_event = await guild.create_scheduled_event(
            name=f"{label} — {item['name']}",
            description=(
                f"This week's {noun} is **{item['name']}**. "
                f"Compete to {goal(comp_type, item)} before the competition ends. "
                f"Progress is tracked automatically via WOM."
                + (f"\n\n{wom_comp_url}" if wom_comp_url else "")
            ),
            start_time=start,
            end_time=end,
            entity_type=discord.EntityType.external,
            location="Wise Old Man",
            privacy_level=discord.PrivacyLevel.guild_only,
        )
        discord_event_id = disc_event.id
        log.info("Discord event created for %s (id=%s)", comp_type.upper(), disc_event.id)
    except Exception as e:
        log.warning("Failed to create Discord event for %s: %s", item["name"], e)

    async with db.execute(
        """
        INSERT INTO events (guild_id, discord_event_id, wom_competition_id, title, event_type, boss_or_skill, start_time, end_time, announcement_message_id)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            guild.id, discord_event_id, wom_id,
            f"{item['name']} {COMP_TYPES[comp_type].short}",
            comp_type, item["name"],
            int(start.timestamp()), int(end.timestamp()),
            announce_msg_id,
        ),
    ) as cur:
        pass
    await db.commit()
    await _mark_used(db, guild.id, COMP_TYPES[comp_type].noun, item["name"])
    log.info("%s started: %s — %s to %s (guild=%s)", comp_type.upper(), item["name"], start, end, guild.id)

    events_cog = bot.get_cog("Events")
    if events_cog:
        await events_cog.refresh_board(guild)

    return wom_error, False


# ── Confirmation flow ──────────────────────────────────────────────────────────

def _confirm_embed(comp_type: str, item: dict, recently_used: bool) -> discord.Embed:
    label    = COMP_TYPES[comp_type].label
    noun     = COMP_TYPES[comp_type].noun
    icon     = COMP_TYPES[comp_type].icon
    next_end = _next_monday_midnight()
    desc = (
        f"**{item['name']}** has been selected as this week's {noun}.\n\n"
        + (f"> ⚠️ **{item['name']}** was used within the last 14 days.\n\n" if recently_used else "")
        + f"Default schedule ends {discord.utils.format_dt(next_end, 'F')}.\n"
        "Confirm to start with the default schedule, or customise the dates."
    )
    return discord.Embed(
        title=f"{icon} Start {label}?",
        description=desc,
        colour=item.get("colour", GOLD),
    )


class CompConfirmView(discord.ui.View):
    def __init__(self, comp_type: str, item: dict, guild_id: int):
        super().__init__(timeout=120)
        self.comp_type = comp_type
        self.item      = item
        self.guild_id  = guild_id

    @discord.ui.button(label="Confirm", style=discord.ButtonStyle.success, emoji="✅", row=0)
    async def confirm(self, interaction: discord.Interaction, _: discord.ui.Button):
        await interaction.response.defer(ephemeral=True)
        start  = datetime.now(timezone.utc).replace(second=0, microsecond=0) + timedelta(minutes=5)
        end    = _next_monday_midnight()
        label  = COMP_TYPES[self.comp_type].short
        wom_error, skipped = await _run_competition(interaction.client, interaction.guild, self.comp_type, self.item, start, end)
        if skipped:
            await interaction.followup.send(
                embed=error(f"An active {label} already exists and hasn't ended yet."),
                view=ForceStartView(self.comp_type, self.item, start, end),
                ephemeral=True,
            )
            return
        msg = f"{label} started: **{self.item['name']}**"
        if wom_error:
            msg += f"\n\n⚠️ WOM competition creation failed — results won't be tracked automatically.\nError: `{wom_error}`"
        await interaction.followup.send(embed=success(msg), ephemeral=True)

    @discord.ui.button(label="Custom Dates", style=discord.ButtonStyle.primary, emoji="📅", row=0)
    async def custom_dates(self, interaction: discord.Interaction, _: discord.ui.Button):
        await interaction.response.send_modal(CompDateModal(self.comp_type, self.item))

    @discord.ui.button(label="Re-roll", style=discord.ButtonStyle.secondary, emoji="🎲", row=0)
    async def reroll(self, interaction: discord.Interaction, _: discord.ui.Button):
        await interaction.response.defer(ephemeral=True)
        pool_type = COMP_TYPES[self.comp_type].noun
        items     = COMP_TYPES[self.comp_type].items
        new_item  = await _pick_from_pool(
            interaction.client.db, self.guild_id, pool_type, items, exclude=self.item["name"]
        )
        recently = await _check_recent_use(interaction.client.db, self.guild_id, pool_type, new_item["name"])
        await interaction.followup.send(
            embed=_confirm_embed(self.comp_type, new_item, recently),
            view=CompConfirmView(self.comp_type, new_item, self.guild_id),
            ephemeral=True,
        )

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.danger, emoji="✖️", row=0)
    async def cancel(self, interaction: discord.Interaction, _: discord.ui.Button):
        await interaction.response.send_message(embed=error("Cancelled."), ephemeral=True)


class ForceStartView(discord.ui.View):
    """Shown when a start would be blocked by an already-active competition of the same type."""

    def __init__(self, comp_type: str, item: dict, start: datetime, end: datetime):
        super().__init__(timeout=120)
        self.comp_type = comp_type
        self.item      = item
        self.start     = start
        self.end       = end

    @discord.ui.button(label="Start Anyway", style=discord.ButtonStyle.danger, emoji="⚠️")
    async def start_anyway(self, interaction: discord.Interaction, _: discord.ui.Button):
        await interaction.response.defer(ephemeral=True)
        wom_error, _ = await _run_competition(
            interaction.client, interaction.guild, self.comp_type, self.item, self.start, self.end, force=True,
        )
        label = COMP_TYPES[self.comp_type].short
        msg   = f"{label} started: **{self.item['name']}** (running alongside the existing one)"
        if wom_error:
            msg += f"\n\n⚠️ WOM competition creation failed — results won't be tracked automatically.\nError: `{wom_error}`"
        await interaction.followup.send(embed=success(msg), ephemeral=True)

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary, emoji="✖️")
    async def cancel(self, interaction: discord.Interaction, _: discord.ui.Button):
        await interaction.response.send_message(embed=error("Cancelled."), ephemeral=True)


class CompDateModal(discord.ui.Modal, title="Set Competition Dates"):
    start_input = discord.ui.TextInput(
        label="Start (DD/MM/YYYY HH:MM UTC)",
        placeholder="25/12/2025 20:00",
        max_length=20,
    )
    end_input = discord.ui.TextInput(
        label="End (DD/MM/YYYY HH:MM UTC)",
        placeholder="01/01/2026 20:00",
        max_length=20,
    )

    def __init__(self, comp_type: str, item: dict):
        super().__init__()
        self.comp_type = comp_type
        self.item      = item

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
        await interaction.response.defer(ephemeral=True)
        label = COMP_TYPES[self.comp_type].short
        wom_error, skipped = await _run_competition(interaction.client, interaction.guild, self.comp_type, self.item, start, end)
        if skipped:
            await interaction.followup.send(
                embed=error(f"An active {label} already exists and hasn't ended yet."),
                view=ForceStartView(self.comp_type, self.item, start, end),
                ephemeral=True,
            )
            return
        msg = f"{label} started: **{self.item['name']}**\n{discord.utils.format_dt(start, 'f')} → {discord.utils.format_dt(end, 'f')}"
        if wom_error:
            msg += f"\n\n⚠️ WOM competition creation failed — results won't be tracked automatically.\nError: `{wom_error}`"
        await interaction.followup.send(embed=success(msg), ephemeral=True)


# ── Post results flow ──────────────────────────────────────────────────────────

class PostResultsView(discord.ui.View):
    def __init__(
        self, comp_type: str, item: dict, participants: list,
        wom_comp_url, wom_group_url, temple_url,
    ):
        super().__init__(timeout=120)
        self.comp_type     = comp_type
        self.item          = item
        self.participants  = participants
        self.wom_comp_url  = wom_comp_url
        self.wom_group_url = wom_group_url
        self.temple_url    = temple_url
        self.channel_id: int | None = None

    @discord.ui.select(
        cls=discord.ui.ChannelSelect,
        placeholder="Select channel to post results",
        channel_types=[discord.ChannelType.text],
        min_values=0, max_values=1,
        row=0,
    )
    async def channel_select(self, interaction: discord.Interaction, select: discord.ui.ChannelSelect):
        self.channel_id = select.values[0].id if select.values else None
        await interaction.response.defer()

    @discord.ui.button(label="Post Results", style=discord.ButtonStyle.success, emoji="📤", row=1)
    async def post(self, interaction: discord.Interaction, _: discord.ui.Button):
        if not self.channel_id:
            await interaction.response.send_message(embed=error("Select a channel first."), ephemeral=True)
            return
        channel = interaction.guild.get_channel(self.channel_id)
        if not channel:
            await interaction.response.send_message(embed=error("Channel not found."), ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        await channel.send(view=results_container(
            self.comp_type, self.item, self.participants,
            self.wom_comp_url, self.wom_group_url, self.temple_url,
        ))
        await interaction.followup.send(embed=success(f"Results posted to {channel.mention}."), ephemeral=True)


# ── Boss category navigation ───────────────────────────────────────────────────

BOSS_CATEGORIES: list[tuple[str, list[str]]] = [
    ("🏆 Raids",             ["chambers_of_xeric", "chambers_of_xeric_challenge_mode",
                               "theatre_of_blood", "theatre_of_blood_hard_mode",
                               "tombs_of_amascut", "tombs_of_amascut_expert",
                               "the_fractured_archive"]),
    ("🎮 Minigames",         ["the_gauntlet", "the_corrupted_gauntlet",
                               "tztok_jad", "tzkal_zuk",
                               "wintertodt", "tempoross", "zalcano", "lunar_chests"]),
    ("⚔️ God Wars",          ["general_graardor", "commander_zilyana",
                               "kreearra", "kril_tsutsaroth", "nex"]),
    ("☠️ Wilderness",        ["artio", "callisto", "calvarion",
                               "chaos_elemental", "chaos_fanatic",
                               "crazy_archaeologist", "deranged_archaeologist",
                               "king_black_dragon", "scorpia", "spindel",
                               "venenatis", "vetion"]),
    ("🗡️ Slayer",            ["abyssal_sire", "alchemical_hydra", "araxxor",
                               "cerberus", "grotesque_guardians", "kraken",
                               "shellbane_gryphon", "thermonuclear_smoke_devil"]),
    ("🌿 Varlamore",         ["sol_heredit", "amoxliatl", "the_hueycoatl", "doom_of_mokhaiotl"]),
    ("💀 Desert Treasure 2", ["duke_sucellus", "the_leviathan", "the_whisperer", "vardorvis"]),
    ("🎯 Other",             ["barrows_chests", "brutus", "bryophyta", "corporeal_beast",
                               "dagannoth_prime", "dagannoth_rex", "dagannoth_supreme",
                               "giant_mole", "kalphite_queen", "mad_angel", "maggot_king", "nightmare", "phosanis_nightmare",
                               "obor", "phantom_muspah", "sarachnis", "scurrius",
                               "the_royal_titans", "vorkath", "yama", "zulrah"]),
]


ACTIVITY_LABEL = "📜 Clues & Minigames"


class _ActivityPickView(discord.ui.View):
    """Select for clues, collection log, and minigames; calls on_pick(interaction, item)."""

    def __init__(self, on_pick):
        super().__init__(timeout=60)
        sel = discord.ui.Select(
            placeholder="Choose an activity…",
            options=[
                discord.SelectOption(
                    label=a["name"], value=a["name"], description=f"{a['min_gain']}+ {a['unit']} to earn points",
                )
                for a in ACTIVITIES
            ],
        )
        async def on_select(interaction: discord.Interaction):
            await on_pick(interaction, get_item("aotw", sel.values[0]))
        sel.callback = on_select
        self.add_item(sel)


class _BossCategorySelect(discord.ui.Select):
    def __init__(self, guild_id: int, bosses: list[dict]):
        options = [discord.SelectOption(label=b["name"], value=b["name"]) for b in bosses]
        super().__init__(placeholder="Choose a boss…", options=options)
        self.guild_id = guild_id

    async def callback(self, interaction: discord.Interaction):
        item     = _BOSS_MAP[self.values[0]]
        recently = await _check_recent_use(interaction.client.db, self.guild_id, "boss", item["name"])
        await interaction.response.send_message(
            embed=_confirm_embed("botw", item, recently),
            view=CompConfirmView("botw", item, self.guild_id),
            ephemeral=True,
        )


class BossCategoryView(discord.ui.View):
    """Category buttons — click one to get a select with that category's bosses, or the activities."""

    def __init__(self, guild_id: int):
        super().__init__(timeout=120)
        self.guild_id = guild_id
        for i, (label, metrics) in enumerate(BOSS_CATEGORIES):
            btn          = discord.ui.Button(label=label, style=discord.ButtonStyle.primary, row=i // 4)
            btn.callback = self._make_callback(metrics)
            self.add_item(btn)
        btn          = discord.ui.Button(label=ACTIVITY_LABEL, style=discord.ButtonStyle.success, row=2)
        btn.callback = self._on_activities
        self.add_item(btn)

    async def _on_activities(self, interaction: discord.Interaction):
        async def picked(inter: discord.Interaction, item: dict):
            recently = await _check_recent_use(inter.client.db, self.guild_id, "activity", item["name"])
            await inter.response.send_message(
                embed=_confirm_embed("aotw", item, recently),
                view=CompConfirmView("aotw", item, self.guild_id),
                ephemeral=True,
            )
        await interaction.response.send_message("Choose an activity:", view=_ActivityPickView(picked), ephemeral=True)

    def _make_callback(self, metrics: list[str]):
        guild_id = self.guild_id
        async def cb(interaction: discord.Interaction):
            bosses = sorted([_BOSS_BY_M[m] for m in metrics if m in _BOSS_BY_M], key=lambda b: b["name"])
            view   = discord.ui.View(timeout=60)
            view.add_item(_BossCategorySelect(guild_id, bosses))
            await interaction.response.send_message("Choose a boss:", view=view, ephemeral=True)
        return cb


class _SkillSelect(discord.ui.Select):
    def __init__(self, guild_id: int):
        options = [discord.SelectOption(label=s["name"], value=s["name"]) for s in sorted(SKILLS, key=lambda s: s["name"])]
        super().__init__(placeholder="Choose a skill…", options=options)
        self.guild_id = guild_id

    async def callback(self, interaction: discord.Interaction):
        item     = _SKILL_MAP[self.values[0]]
        recently = await _check_recent_use(interaction.client.db, self.guild_id, "skill", item["name"])
        await interaction.response.send_message(
            embed=_confirm_embed("sotw", item, recently),
            view=CompConfirmView("sotw", item, self.guild_id),
            ephemeral=True,
        )


class SkillPickView(discord.ui.View):
    def __init__(self, guild_id: int):
        super().__init__(timeout=60)
        self.add_item(_SkillSelect(guild_id))


# ── Boss / Skill search modals (kept for /competition panel fallback) ───────────

class BossSearchModal(discord.ui.Modal, title="Pick Boss of the Week"):
    name = discord.ui.TextInput(
        label="Boss name (partial match)",
        placeholder="e.g. Zulrah, Vorkath, Cox, Chambers…",
        min_length=2,
        max_length=60,
    )

    def __init__(self, guild_id: int):
        super().__init__()
        self.guild_id = guild_id

    async def on_submit(self, interaction: discord.Interaction):
        if not await check_is_mod(interaction):
            await interaction.response.send_message(embed=error("Mod access required."), ephemeral=True)
            return
        query   = self.name.value.strip().lower()
        matches = [b for b in BOSSES if b["name"].lower() == query] or \
                  [b for b in BOSSES if query in b["name"].lower()]
        if not matches:
            await interaction.response.send_message(
                embed=error(f"No boss found matching **{self.name.value}**. Try a shorter term."),
                ephemeral=True,
            )
            return
        item  = matches[0]
        recently = await _check_recent_use(interaction.client.db, self.guild_id, "boss", item["name"])
        embed = _confirm_embed("botw", item, recently)
        if len(matches) > 1:
            embed.set_footer(text=f"{len(matches)} matches — showing best. Re-search to pick a different one.")
        await interaction.response.send_message(embed=embed, view=CompConfirmView("botw", item, self.guild_id), ephemeral=True)


class SkillSearchModal(discord.ui.Modal, title="Pick Skill of the Week"):
    name = discord.ui.TextInput(
        label="Skill name (partial match)",
        placeholder="e.g. Fishing, Mining, Sailing…",
        min_length=2,
        max_length=40,
    )

    def __init__(self, guild_id: int):
        super().__init__()
        self.guild_id = guild_id

    async def on_submit(self, interaction: discord.Interaction):
        if not await check_is_mod(interaction):
            await interaction.response.send_message(embed=error("Mod access required."), ephemeral=True)
            return
        query   = self.name.value.strip().lower()
        matches = [s for s in SKILLS if s["name"].lower() == query] or \
                  [s for s in SKILLS if query in s["name"].lower()]
        if not matches:
            await interaction.response.send_message(
                embed=error(f"No skill found matching **{self.name.value}**."),
                ephemeral=True,
            )
            return
        item  = matches[0]
        recently = await _check_recent_use(interaction.client.db, self.guild_id, "skill", item["name"])
        embed = _confirm_embed("sotw", item, recently)
        if len(matches) > 1:
            embed.set_footer(text=f"{len(matches)} matches — showing best. Re-search to pick a different one.")
        await interaction.response.send_message(embed=embed, view=CompConfirmView("sotw", item, self.guild_id), ephemeral=True)


BossSelectView  = BossSearchModal
SkillSelectView = SkillSearchModal


# ── WOM query views ────────────────────────────────────────────────────────────

class WOMCompetitionsView(discord.ui.View):
    def __init__(self, competitions: list[dict], wom):
        super().__init__(timeout=120)
        now     = datetime.now(timezone.utc)
        options = []
        for comp in competitions[:25]:
            ends_at = datetime.fromisoformat(comp["endsAt"].replace("Z", "+00:00"))
            status  = "🟢" if ends_at > now else "🔴"
            options.append(discord.SelectOption(
                label=f"{status} {comp['title']}"[:100],
                value=str(comp["id"]),
            ))
        if options:
            self.add_item(WOMCompSelect(options, wom))


class WOMCompSelect(discord.ui.Select):
    def __init__(self, options: list[discord.SelectOption], wom):
        super().__init__(placeholder="Select a competition to view…", options=options)
        self.wom = wom

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        comp_id = int(self.values[0])
        try:
            participants = await self.wom.get_competition_standings(comp_id)
            comp         = await self.wom.get_competition(comp_id)
        except Exception as exc:
            await interaction.followup.send(embed=error(f"WOM error: {exc}"), ephemeral=True)
            return

        metric    = comp.get("metric", "")
        comp_type, item = BY_METRIC.get(metric, ("botw", {}))
        thumb     = sprite(item["wiki_image"]) if item.get("wiki_image") else None

        ends_at = datetime.fromisoformat(comp["endsAt"].replace("Z", "+00:00"))
        is_live = ends_at > datetime.now(timezone.utc)

        embed = competition_results(
            comp_type, comp.get("title", metric), participants,
            thumbnail=thumb, colour=item.get("colour", GOLD), unit=comp_unit(comp_type, item),
        )
        embed.add_field(
            name="Status",
            value=f"{'🟢 Live' if is_live else '🔴 Ended'} • [View on WOM]({self.wom.competition_url(comp_id)})",
            inline=False,
        )
        action_view = WOMCompActionView(comp_id, self.wom) if is_live else None
        await interaction.followup.send(embed=embed, view=action_view, ephemeral=True)


class WOMCompActionView(discord.ui.View):
    def __init__(self, comp_id: int, wom):
        super().__init__(timeout=60)
        self.comp_id = comp_id
        self.wom     = wom

    @discord.ui.button(label="Delete Competition", style=discord.ButtonStyle.danger, emoji="🗑️")
    async def delete_comp(self, interaction: discord.Interaction, _: discord.ui.Button):
        if not self.wom.verification_code:
            await interaction.response.send_message(
                embed=error("WOM verification code not set — add `WOM_VERIFICATION_CODE` to your `.env`."),
                ephemeral=True,
            )
            return
        try:
            await self.wom.delete_competition(self.comp_id)
            await interaction.response.send_message(
                embed=success(f"Competition `{self.comp_id}` deleted from WOM."), ephemeral=True
            )
        except Exception as exc:
            await interaction.response.send_message(embed=error(str(exc)), ephemeral=True)


# ── /competition slash-command panel ──────────────────────────────────────────

class CompPanel(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=120)

    @discord.ui.button(label="Pick BotW Boss", style=discord.ButtonStyle.success, emoji="🗡️")
    async def pick_botw(self, interaction: discord.Interaction, _: discord.ui.Button):
        await interaction.response.defer(ephemeral=True)
        await interaction.followup.send("Select a category:", view=BossCategoryView(interaction.guild_id), ephemeral=True)

    @discord.ui.button(label="Pick SotW Skill", style=discord.ButtonStyle.success, emoji="⚔️")
    async def pick_sotw(self, interaction: discord.Interaction, _: discord.ui.Button):
        await interaction.response.defer(ephemeral=True)
        await interaction.followup.send("Select a skill:", view=SkillPickView(interaction.guild_id), ephemeral=True)

    @discord.ui.button(label="Current Results", style=discord.ButtonStyle.secondary, emoji="🏆", row=1)
    async def results(self, interaction: discord.Interaction, _: discord.ui.Button):
        await _show_results(interaction)

    @discord.ui.button(label="WOM Competitions", style=discord.ButtonStyle.secondary, emoji="📜", row=1)
    async def wom_competitions(self, interaction: discord.Interaction, _: discord.ui.Button):
        await _show_wom_competitions(interaction)


# ── Shared result/WOM helpers ──────────────────────────────────────────────────

async def _show_results(interaction: discord.Interaction) -> None:
    await interaction.response.defer(ephemeral=True)
    now_ts = int(datetime.now(timezone.utc).timestamp())
    async with interaction.client.db.execute(
        "SELECT event_type, boss_or_skill, wom_competition_id FROM events "
        f"WHERE guild_id = ? AND event_type IN ({COMP_TYPES_SQL}) AND end_time > ? "
        "ORDER BY start_time DESC",
        (interaction.guild_id, now_ts),
    ) as cur:
        active_rows = await cur.fetchall()

    if not active_rows:
        # Fall back to most recent ended competition
        async with interaction.client.db.execute(
            "SELECT event_type, boss_or_skill, wom_competition_id FROM events "
            f"WHERE guild_id = ? AND event_type IN ({COMP_TYPES_SQL}) "
            "ORDER BY start_time DESC LIMIT 1",
            (interaction.guild_id,),
        ) as cur:
            fallback = await cur.fetchone()
        active_rows = [fallback] if fallback else []

    if not active_rows:
        await interaction.followup.send(embed=error("No competition found."), ephemeral=True)
        return

    if len(active_rows) > 1:
        options = [
            discord.SelectOption(
                label=f"{COMP_TYPES[r[0]].short} — {r[1]}",
                value=f"{r[0]}:{r[1]}:{r[2] or ''}",
            )
            for r in active_rows
        ]
        view = _ActiveCompSelect(options)
        await interaction.followup.send(
            embed=discord.Embed(
                title="🏆 Multiple Active Competitions",
                description="Select which competition to view results for.",
                colour=GOLD,
            ),
            view=view,
            ephemeral=True,
        )
        return

    await _send_results_for(interaction, *active_rows[0])


class _ActiveCompSelect(discord.ui.View):
    def __init__(self, options: list[discord.SelectOption]):
        super().__init__(timeout=60)
        select = discord.ui.Select(placeholder="Choose a competition…", options=options)
        select.callback = self._on_select
        self.add_item(select)

    async def _on_select(self, interaction: discord.Interaction):
        comp_type, item_name, wom_id_str = interaction.data["values"][0].split(":", 2)
        wom_id = int(wom_id_str) if wom_id_str else None
        await interaction.response.defer(ephemeral=True)
        await _send_results_for(interaction, comp_type, item_name, wom_id)


async def _send_results_for(
    interaction: discord.Interaction,
    comp_type: str,
    item_name: str,
    wom_id: int | None,
) -> None:
    wom    = getattr(interaction.client, "wom", None)
    temple = getattr(interaction.client, "temple", None)
    participants: list = []
    if wom and wom_id:
        try:
            participants = await wom.get_competition_standings(wom_id)
        except Exception:
            pass

    item          = get_item(comp_type, item_name) or {}
    wom_comp_url  = wom.competition_url(wom_id) if (wom and wom_id) else None
    wom_group_url = wom.group_url() if wom else None
    temple_url    = temple.group_url() if temple else None

    await interaction.followup.send(
        view=results_container(comp_type, item, participants, wom_comp_url, wom_group_url, temple_url),
        ephemeral=True,
    )
    await interaction.followup.send(
        embed=discord.Embed(
            title="📤 Post Results",
            description="Select a channel and click **Post Results** to publish the leaderboard.",
            colour=GOLD,
        ),
        view=PostResultsView(comp_type, item, participants, wom_comp_url, wom_group_url, temple_url),
        ephemeral=True,
    )


async def _show_wom_competitions(interaction: discord.Interaction) -> None:
    await interaction.response.defer(ephemeral=True)
    wom = getattr(interaction.client, "wom", None)
    if not wom:
        await interaction.followup.send(embed=error("WOM not configured."), ephemeral=True)
        return
    try:
        competitions = await wom.get_group_competitions()
    except Exception as exc:
        await interaction.followup.send(embed=error(str(exc)), ephemeral=True)
        return
    if not competitions:
        await interaction.followup.send(embed=error("No competitions found for this group."), ephemeral=True)
        return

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


# ── Automated results posting ──────────────────────────────────────────────────

def _weekly_awards(comp_type: str, item: dict, participants: list[dict]) -> list[tuple[str, int, int]]:
    """(rsn, placement, points) for everyone who met the threshold — top 3 get placement points, others 1."""
    from bot.cogs.leaderboard import WEEKLY_POINTS, PARTICIPATION_POINTS
    needed = min_gain(comp_type, item)
    return [
        (p["username"], place, WEEKLY_POINTS.get(place, PARTICIPATION_POINTS))
        for place, p in enumerate(participants, 1)
        if p.get("gained", 0) >= needed
    ]


async def _alert_staff(bot: commands.Bot, guild: discord.Guild, message: str) -> None:
    """Post a problem to the competition review channel, if one is configured."""
    async with bot.db.execute(
        "SELECT comp_review_channel_id FROM guild_config WHERE guild_id = ?", (guild.id,)
    ) as cur:
        row = await cur.fetchone()
    channel = guild.get_channel(row[0]) if row and row[0] else None
    if channel:
        try:
            await channel.send(embed=error(message))
        except discord.HTTPException as e:
            log.error("Could not post staff alert: %s", e)


async def _post_results(bot: commands.Bot, guild: discord.Guild, event_id: int,
                        comp_type: str, item_name: str, wom_id: int | None) -> None:
    """Fetch final standings from WOM and post the results container to the events channel."""
    db     = bot.db
    wom    = getattr(bot, "wom", None)
    temple = getattr(bot, "temple", None)

    item = get_item(comp_type, item_name) or {}

    # Fetch start/end times so we can fall back to group gained if there's no WOM comp
    async with db.execute(
        "SELECT start_time, end_time FROM events WHERE id = ?", (event_id,)
    ) as cur:
        times = await cur.fetchone()
    start_dt = datetime.fromtimestamp(times[0], tz=timezone.utc) if times else None
    end_dt   = datetime.fromtimestamp(times[1], tz=timezone.utc) if times else None

    participants: list = []
    fetch_error: str | None = None
    if wom_id:
        try:
            if not wom:
                raise RuntimeError("WOM is not configured")
            participants = await wom.get_competition_standings(wom_id)
            if not participants:
                raise RuntimeError("WOM returned no participants")
            log.info("WOM standings fetched for competition %s: %d participants", wom_id, len(participants))
        except Exception as e:
            fetch_error = str(e) or type(e).__name__
            log.error("Failed to fetch WOM standings for competition %s: %s", wom_id, fetch_error)
    elif wom and item.get("wom_metric") and start_dt and end_dt:
        # No competition was created — fall back to querying group gains directly
        log.warning("_post_results: no WOM comp for event %s — falling back to group gained (%s)", event_id, item["wom_metric"])
        try:
            participants = await wom.get_group_gained(item["wom_metric"], start_dt, end_dt)
            log.info("Group gained fallback: %d participants with gains for event %s", len(participants), event_id)
        except Exception as e:
            fetch_error = str(e) or type(e).__name__
            log.error("Group gained fallback failed for event %s: %s", event_id, fetch_error)
    else:
        log.error("_post_results: no WOM comp and no fallback available for event %s", event_id)

    # Don't post empty results or lose points over a WOM outage — results_loop tries again
    # every 30 minutes. After two days, give up and tell staff instead.
    if fetch_error:
        if end_dt and datetime.now(timezone.utc) - end_dt < RESULTS_RETRY_FOR:
            log.warning("_post_results: will retry event %s (%s)", event_id, item_name)
            return
        await db.execute("UPDATE events SET results_posted = 1 WHERE id = ?", (event_id,))
        await db.commit()
        await _alert_staff(
            bot, guild,
            f"**Couldn't load results** for **{item_name}** after two days of trying, so no results "
            f"were posted and no points were awarded.\n\nError: `{fetch_error}`",
        )
        return

    wom_comp_url  = wom.competition_url(wom_id) if (wom and wom_id) else None
    wom_group_url = wom.group_url() if wom else None
    temple_url    = temple.group_url() if temple else None

    async with db.execute(
        "SELECT events_channel_id FROM guild_config WHERE guild_id = ?", (guild.id,)
    ) as cur:
        cfg = await cur.fetchone()

    if cfg and cfg[0]:
        channel = guild.get_channel(cfg[0])
        if channel:
            await channel.send(view=results_container(
                comp_type, item, participants, wom_comp_url, wom_group_url, temple_url
            ))

    # Points and the results_posted flag go in one transaction, before anything else that can fail
    event_label = f"{COMP_TYPES[comp_type].short} — {item_name}"
    awards      = _weekly_awards(comp_type, item, participants)
    await db.executemany(
        "INSERT INTO point_awards (guild_id, rsn, event_name, event_type, placement, points) "
        "VALUES (?, ?, ?, 'weekly', ?, ?)",
        [(guild.id, rsn, event_label, placement, pts) for rsn, placement, pts in awards],
    )
    await db.execute("UPDATE events SET results_posted = 1 WHERE id = ?", (event_id,))
    await db.commit()
    log.info("Results posted for %s event %s (%s) — %d participants, %d awarded points",
             comp_type.upper(), event_id, item_name, len(participants), len(awards))

    # End the Discord scheduled event so it's removed from the events board
    async with db.execute(
        "SELECT discord_event_id FROM events WHERE id = ?", (event_id,)
    ) as cur:
        row = await cur.fetchone()
    if row and row[0]:
        disc_event = guild.get_scheduled_event(row[0])
        if disc_event and disc_event.status not in (
            discord.EventStatus.completed, discord.EventStatus.cancelled
        ):
            try:
                await disc_event.delete()
            except Exception as e:
                log.warning("Could not delete Discord event %s: %s", row[0], e)

    # Refresh events board to remove the ended competition
    events_cog = bot.get_cog("Events")
    if events_cog:
        await events_cog.refresh_board(guild)

    if awards:
        from bot.cogs.leaderboard import _refresh_leaderboard
        await _refresh_leaderboard(bot, guild)


# ── Cog ───────────────────────────────────────────────────────────────────────

class Competitions(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.weekly_scheduler.start()
        self.results_loop.start()
        self.sunday_preview.start()

    def cog_unload(self):
        self.weekly_scheduler.cancel()
        self.results_loop.cancel()
        self.sunday_preview.cancel()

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

    @app_commands.command(name="results", description="View current competition results")
    @is_mod()
    async def results_cmd(self, interaction: discord.Interaction):
        await _show_results(interaction)

    # ── Pool management ───────────────────────────────────────────────────────

    pool = app_commands.Group(name="pool", description="Manage the BotW/SotW rotation pool")

    @pool.command(name="exclude", description="Exclude a boss or skill from the rotation")
    @is_mod()
    async def pool_exclude(self, interaction: discord.Interaction, name: str):
        pool_type = "boss" if name in _BOSS_MAP else ("skill" if name in _SKILL_MAP else None)
        if not pool_type:
            await interaction.response.send_message(embed=error(f"**{name}** not found."), ephemeral=True)
            return
        db = interaction.client.db
        await db.execute(
            "INSERT INTO competition_pool (guild_id, pool_type, item_name, excluded) VALUES (?, ?, ?, 1) "
            "ON CONFLICT(guild_id, pool_type, item_name) DO UPDATE SET excluded = 1",
            (interaction.guild_id, pool_type, name),
        )
        await db.commit()
        log.info("Pool exclude: %s (%s) by %s", name, pool_type, interaction.user)
        await interaction.response.send_message(embed=success(f"**{name}** excluded from the rotation pool."), ephemeral=True)

    @pool_exclude.autocomplete("name")
    async def pool_exclude_autocomplete(self, interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
        all_items = sorted([b["name"] for b in BOSSES] + [s["name"] for s in SKILLS])
        return [app_commands.Choice(name=n, value=n) for n in all_items if current.lower() in n.lower()][:25]

    @pool.command(name="include", description="Re-add a boss or skill to the rotation")
    @is_mod()
    async def pool_include(self, interaction: discord.Interaction, name: str):
        pool_type = "boss" if name in _BOSS_MAP else ("skill" if name in _SKILL_MAP else None)
        if not pool_type:
            await interaction.response.send_message(embed=error(f"**{name}** not found."), ephemeral=True)
            return
        db = interaction.client.db
        await db.execute(
            "INSERT INTO competition_pool (guild_id, pool_type, item_name, excluded) VALUES (?, ?, ?, 0) "
            "ON CONFLICT(guild_id, pool_type, item_name) DO UPDATE SET excluded = 0",
            (interaction.guild_id, pool_type, name),
        )
        await db.commit()
        log.info("Pool include: %s (%s) by %s", name, pool_type, interaction.user)
        await interaction.response.send_message(embed=success(f"**{name}** added back to the rotation pool."), ephemeral=True)

    @pool_include.autocomplete("name")
    async def pool_include_autocomplete(self, interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
        all_items = sorted([b["name"] for b in BOSSES] + [s["name"] for s in SKILLS])
        return [app_commands.Choice(name=n, value=n) for n in all_items if current.lower() in n.lower()][:25]

    @pool.command(name="list", description="Show all excluded bosses and skills")
    @is_mod()
    async def pool_list(self, interaction: discord.Interaction):
        async with interaction.client.db.execute(
            "SELECT item_name, pool_type FROM competition_pool WHERE guild_id = ? AND excluded = 1 ORDER BY pool_type, item_name",
            (interaction.guild_id,),
        ) as cur:
            rows = await cur.fetchall()
        embed = discord.Embed(title="🚫 Excluded from Rotation", colour=GOLD)
        if not rows:
            embed.description = "Nothing excluded — all bosses and skills are in the pool."
        else:
            boss_list  = [r[0] for r in rows if r[1] == "boss"]
            skill_list = [r[0] for r in rows if r[1] == "skill"]
            if boss_list:
                embed.add_field(name="Bosses", value="\n".join(f"• {b}" for b in boss_list), inline=False)
            if skill_list:
                embed.add_field(name="Skills", value="\n".join(f"• {s}" for s in skill_list), inline=False)
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @tasks.loop(minutes=30)
    async def results_loop(self):
        """Flip 'coming up' announcements to 'has started', and post results when competitions end."""
        now = int(datetime.now(timezone.utc).timestamp())
        db  = self.bot.db

        # Flip announcement from "coming up" to "has started"
        async with db.execute(
            f"""
            SELECT e.id, e.guild_id, e.event_type, e.boss_or_skill, e.wom_competition_id,
                   e.start_time, e.end_time, e.announcement_message_id,
                   g.events_channel_id
            FROM events e
            LEFT JOIN guild_config g ON g.guild_id = e.guild_id
            WHERE e.event_type IN ({COMP_TYPES_SQL})
              AND e.start_time  <= ?
              AND e.start_notified = 0
              AND e.announcement_message_id IS NOT NULL
            """,
            (now,),
        ) as cur:
            start_rows = await cur.fetchall()

        for event_id, guild_id, comp_type, item_name, wom_id, start_ts, end_ts, msg_id, ch_id in start_rows:
            guild = self.bot.get_guild(guild_id)
            if not guild or not ch_id:
                continue
            channel = guild.get_channel(ch_id)
            if not channel:
                continue
            wom    = getattr(self.bot, "wom", None)
            temple = getattr(self.bot, "temple", None)
            item   = get_item(comp_type, item_name) or {}
            start  = datetime.fromtimestamp(start_ts, tz=timezone.utc)
            end    = datetime.fromtimestamp(end_ts, tz=timezone.utc)
            view   = competition_container(
                comp_type, item, start, end,
                wom_comp_url=wom.competition_url(wom_id) if (wom and wom_id) else None,
                wom_group_url=wom.group_url() if wom else None,
                temple_url=temple.group_url() if temple else None,
            )
            try:
                old = await channel.fetch_message(msg_id)
                await old.delete()
            except (discord.NotFound, discord.HTTPException):
                pass
            try:
                new_msg = await channel.send(view=view)
                await db.execute(
                    "UPDATE events SET announcement_message_id = ?, start_notified = 1 WHERE id = ?",
                    (new_msg.id, event_id),
                )
                log.info("Posted 'has started' for %s (event %s)", item_name, event_id)
            except Exception as e:
                log.error("results_loop: failed to post start announcement for event %s: %s", event_id, e)
                await db.execute("UPDATE events SET start_notified = 1 WHERE id = ?", (event_id,))
            await db.commit()

        # Post results when competitions end
        async with db.execute(
            f"""
            SELECT e.id, e.guild_id, e.event_type, e.boss_or_skill, e.wom_competition_id
            FROM events e
            WHERE e.event_type IN ({COMP_TYPES_SQL})
              AND e.end_time  <= ?
              AND e.results_posted = 0
            """,
            (now,),
        ) as cur:
            rows = await cur.fetchall()

        for event_id, guild_id, comp_type, item_name, wom_id in rows:
            guild = self.bot.get_guild(guild_id)
            if guild:
                try:
                    await _post_results(self.bot, guild, event_id, comp_type, item_name, wom_id)
                except Exception as e:
                    log.error("results_loop: failed to post results for event %s: %s", event_id, e)

    @tasks.loop(time=dt_time(0, 0, tzinfo=timezone.utc))
    async def weekly_scheduler(self):
        """Auto-start BotW and SotW every Monday at midnight UTC."""
        now = datetime.now(timezone.utc)
        if now.weekday() != 0:
            return

        db    = self.bot.db
        # WOM and Discord both reject start times that have already passed by the time the
        # API request lands — a few seconds of processing is enough to trip that. Pad forward.
        start = now.replace(minute=0, second=0, microsecond=0) + timedelta(minutes=5)
        end   = start + timedelta(days=7)

        async with db.execute("SELECT guild_id FROM guild_config") as cur:
            guild_rows = await cur.fetchall()

        log.info("weekly_scheduler: running for %d guild(s)", len(guild_rows))
        for (guild_id,) in guild_rows:
            guild = self.bot.get_guild(guild_id)
            if not guild:
                continue

            async with db.execute(
                "SELECT comp_next_skip, comp_next_override, comp_pending_message_id, comp_review_channel_id, "
                "comp_pending_comp_type, comp_pending_item FROM guild_config WHERE guild_id = ?",
                (guild_id,),
            ) as cur:
                skip, override, pending_id, review_ch, pending_type, pending_item = await cur.fetchone()

            # Everything set up for this week is consumed now, whichever path is taken below
            await db.execute(
                "UPDATE guild_config SET comp_next_skip = 0, comp_next_override = NULL, "
                "comp_pending_message_id = NULL, comp_pending_comp_type = NULL, comp_pending_item = NULL "
                "WHERE guild_id = ?",
                (guild_id,),
            )
            await db.commit()

            # Clean up the Sunday preview message if it wasn't actioned
            channel = guild.get_channel(review_ch) if review_ch else None
            if pending_id and channel:
                try:
                    await channel.get_partial_message(pending_id).delete()
                except discord.HTTPException:
                    pass

            if skip:
                log.info("weekly_scheduler: skipping guild %s (comp_next_skip set)", guild_id)
                continue

            # Staff's choice first, then whatever the preview showed, then the vote / rotation
            chosen = _resolve_override(override) or _resolve_item(pending_type, pending_item)
            comp_type, item = chosen or (await _choose_next(self.bot, guild))[:2]

            log.info("weekly_scheduler: %s → %s (guild=%s)", comp_type.upper(), item["name"], guild_id)
            label = COMP_TYPES[comp_type].label
            wom_error, skipped = await _run_competition(self.bot, guild, comp_type, item, start, end)
            if skipped:
                await _alert_staff(
                    self.bot, guild,
                    f"**{label} — {item['name']}** didn't start because another {label} is still running. "
                    "Use the control panel to start it manually if you want both.",
                )
            elif wom_error:
                await _alert_staff(
                    self.bot, guild,
                    f"**WOM competition creation failed** for {label} — **{item['name']}**.\n\n"
                    f"The competition has been posted without WOM tracking. "
                    f"Please create the competition manually on WOM and update the event.\n\n"
                    f"Error: `{wom_error}`",
                )

    @tasks.loop(time=dt_time(20, 0, tzinfo=timezone.utc))
    async def sunday_preview(self):
        """Post the upcoming comp preview every Sunday at 20:00 UTC for mod review."""
        now = datetime.now(timezone.utc)
        if now.weekday() != 6:
            return

        db = self.bot.db
        next_monday = _next_monday_midnight()
        start = next_monday + timedelta(minutes=5)
        end   = start + timedelta(days=7)

        async with db.execute(
            "SELECT guild_id, comp_review_channel_id, mod_role_id, admin_role_id FROM guild_config WHERE comp_review_channel_id IS NOT NULL"
        ) as cur:
            guild_rows = await cur.fetchall()

        for guild_id, ch_id, mod_role_id, admin_role_id in guild_rows:
            guild = self.bot.get_guild(guild_id)
            if not guild:
                continue
            channel = guild.get_channel(ch_id)
            if not channel:
                continue

            async with db.execute(
                "SELECT comp_next_override FROM guild_config WHERE guild_id = ?", (guild_id,)
            ) as cur:
                cfg = await cur.fetchone()

            # Always settle the vote, even if staff have already locked something else in
            comp_type, item, votes = await _choose_next(self.bot, guild)
            override = _resolve_override(cfg[0] if cfg else None)
            if override:
                (comp_type, item), votes = override, 0

            pings = []
            if mod_role_id:
                pings.append(f"<@&{mod_role_id}>")
            if admin_role_id and admin_role_id != mod_role_id:
                pings.append(f"<@&{admin_role_id}>")
            ping_content = " ".join(pings) or None

            label = COMP_TYPES[comp_type].label
            icon  = COMP_TYPES[comp_type].icon
            embed = discord.Embed(
                title=f"{icon} Upcoming {label} — Review Required",
                description=(
                    f"**{item['name']}** is scheduled for next week's {label}.\n"
                    + (f"🗳️ Chosen by member vote ({votes} vote{'s' if votes != 1 else ''}).\n\n" if votes else "\n") +
                    f"📅 Starts: {discord.utils.format_dt(start, 'F')}\n"
                    f"🏁 Ends: {discord.utils.format_dt(end, 'F')}\n\n"
                    "This runs on Monday unless you amend or cancel it."
                ),
                colour=item.get("colour", GOLD),
            )
            if item.get("wiki_image"):
                embed.set_thumbnail(url=sprite(item["wiki_image"]))

            view = CompReviewView(guild_id, comp_type, item)
            try:
                msg = await channel.send(content=ping_content, embed=embed, view=view)
                self.bot.add_view(view, message_id=msg.id)
                await db.execute(
                    "UPDATE guild_config SET comp_pending_message_id = ?, comp_pending_comp_type = ?, comp_pending_item = ? WHERE guild_id = ?",
                    (msg.id, comp_type, item["name"], guild_id),
                )
                await db.commit()
                log.info("sunday_preview: posted %s (%s) for guild %s", comp_type.upper(), item["name"], guild_id)
            except Exception as e:
                log.error("sunday_preview: failed for guild %s: %s", guild_id, e)

    async def restore_preview_views(self) -> None:
        db = self.bot.db
        async with db.execute(
            "SELECT guild_id, comp_pending_comp_type, comp_pending_item, comp_pending_message_id FROM guild_config WHERE comp_pending_message_id IS NOT NULL"
        ) as cur:
            rows = await cur.fetchall()
        for guild_id, comp_type, item_name, msg_id in rows:
            if not comp_type or not item_name:
                continue
            item = get_item(comp_type, item_name) or {"name": item_name}
            view = CompReviewView(guild_id, comp_type, item)
            self.bot.add_view(view, message_id=msg_id)
            log.info("restore_preview_views: restored CompReviewView guild=%s msg=%s", guild_id, msg_id)

    @results_loop.before_loop
    @weekly_scheduler.before_loop
    @sunday_preview.before_loop
    async def before_loops(self):
        await self.bot.wait_until_ready()
        if not hasattr(self, "_restored"):
            self._restored = True
            await self.restore_preview_views()


async def _post_transcript_log(
    bot: commands.Bot,
    action: str,
    comp_type: str,
    item_name: str,
    user: discord.Member,
) -> None:
    async with bot.db.execute(
        "SELECT ticket_log_channel_id FROM guild_config WHERE guild_id = ?", (user.guild.id,)
    ) as cur:
        row = await cur.fetchone()
    channel = bot.get_channel(row[0]) if row and row[0] else None
    if not channel:
        return
    label   = COMP_TYPES[comp_type].label
    colours = {"approved": 0x3C6E3C, "amended": 0x3A5F7A, "cancelled": 0x8B0000}
    embed   = discord.Embed(
        title=f"📋 Competition Review — {action.title()}",
        colour=colours.get(action, GOLD),
        timestamp=datetime.now(timezone.utc),
    )
    embed.add_field(name="Competition", value=f"{label} — **{item_name}**", inline=False)
    embed.add_field(name="Action by",   value=user.mention,                  inline=True)
    embed.set_footer(text=FOOTER_TEXT)
    await channel.send(embed=embed)


# ── Competition weekly preview (Sunday 8pm UTC) ────────────────────────────────

class CompReviewView(discord.ui.View):
    """Posted Sunday 8pm — lets mods approve, amend, or cancel the upcoming comp."""

    def __init__(self, guild_id: int, comp_type: str, item: dict):
        super().__init__(timeout=None)
        self.guild_id  = guild_id
        self.comp_type = comp_type
        self.item      = item

        for label, style, emoji, cid, cb in [
            ("Approve", discord.ButtonStyle.success, "✅", f"cr:approve:{guild_id}", self._approve),
            ("Amend",   discord.ButtonStyle.primary,  "📝", f"cr:amend:{guild_id}",   self._amend),
            ("Cancel",  discord.ButtonStyle.danger,   "✖️", f"cr:cancel:{guild_id}",  self._cancel),
        ]:
            btn          = discord.ui.Button(label=label, style=style, emoji=emoji, custom_id=cid)
            btn.callback = cb
            self.add_item(btn)

    async def _is_pending(self, db) -> bool:
        async with db.execute(
            "SELECT comp_pending_message_id FROM guild_config WHERE guild_id = ?", (self.guild_id,)
        ) as cur:
            row = await cur.fetchone()
        return bool(row and row[0])

    async def _mark_done(self, db, interaction: discord.Interaction) -> None:
        await db.execute(
            """UPDATE guild_config
               SET comp_pending_message_id = NULL, comp_pending_comp_type = NULL, comp_pending_item = NULL
               WHERE guild_id = ?""",
            (self.guild_id,),
        )
        await db.commit()
        await interaction.message.delete()

    async def _approve(self, interaction: discord.Interaction):
        db = interaction.client.db
        if not await self._is_pending(db):
            await interaction.response.send_message(embed=error("Already actioned."), ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        # Lock in the previewed item so the scheduler uses it exactly (pool picks can vary)
        await db.execute(
            "UPDATE guild_config SET comp_next_override = ? WHERE guild_id = ?",
            (f"{self.comp_type}:{self.item['name']}", self.guild_id),
        )
        await db.commit()
        await self._mark_done(db, interaction)
        await _post_transcript_log(interaction.client, "approved", self.comp_type, self.item["name"], interaction.user)
        label = COMP_TYPES[self.comp_type].short
        await interaction.followup.send(
            embed=success(f"**{self.item['name']}** {label} approved — runs as planned next Monday."),
            ephemeral=True,
        )

    async def _amend(self, interaction: discord.Interaction):
        db = interaction.client.db
        if not await self._is_pending(db):
            await interaction.response.send_message(embed=error("Already actioned."), ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        await interaction.followup.send(
            "What type of competition should run next week?",
            view=_AmendTypeView(self, interaction.message),
            ephemeral=True,
        )

    async def _cancel(self, interaction: discord.Interaction):
        db = interaction.client.db
        if not await self._is_pending(db):
            await interaction.response.send_message(embed=error("Already actioned."), ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        await db.execute("UPDATE guild_config SET comp_next_skip = 1 WHERE guild_id = ?", (self.guild_id,))
        await self._mark_done(db, interaction)
        await _post_transcript_log(interaction.client, "cancelled", self.comp_type, self.item["name"], interaction.user)
        await interaction.followup.send(
            embed=success("Competition cancelled — no comp will run next Monday."), ephemeral=True
        )


async def _apply_amend(
    interaction: discord.Interaction,
    review_view: CompReviewView,
    review_msg: discord.Message,
    new_item: dict,
    new_comp_type: str,
) -> None:
    db = interaction.client.db
    if not await review_view._is_pending(db):
        await interaction.response.send_message(embed=error("Already actioned."), ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True)
    await db.execute(
        "UPDATE guild_config SET comp_next_override = ? WHERE guild_id = ?",
        (f"{new_comp_type}:{new_item['name']}", review_view.guild_id),
    )
    await db.execute(
        """UPDATE guild_config
           SET comp_pending_message_id = NULL, comp_pending_comp_type = NULL, comp_pending_item = NULL
           WHERE guild_id = ?""",
        (review_view.guild_id,),
    )
    await db.commit()
    await review_msg.delete()
    await _post_transcript_log(interaction.client, "amended", new_comp_type, new_item["name"], interaction.user)
    label = COMP_TYPES[new_comp_type].short
    await interaction.followup.send(
        embed=success(f"Amended — **{new_item['name']}** will run as next week's {label}."), ephemeral=True
    )


class _AmendTypeView(discord.ui.View):
    def __init__(self, review_view: CompReviewView, review_msg: discord.Message):
        super().__init__(timeout=120)
        self.review_view = review_view
        self.review_msg  = review_msg
        for label, emoji, comp_type in [
            ("Boss of the Week", "🗡️", "botw"),
            ("Skill of the Week", "⚔️", "sotw"),
            ("Clues & Minigames", "📜", "aotw"),
        ]:
            btn          = discord.ui.Button(label=label, style=discord.ButtonStyle.primary, emoji=emoji)
            btn.callback = self._make_cb(comp_type)
            self.add_item(btn)

    def _make_cb(self, comp_type: str):
        async def cb(interaction: discord.Interaction):
            if comp_type == "botw":
                await interaction.response.send_message(
                    "Pick a boss category:",
                    view=_BossAmendCategoryView(self.review_view, self.review_msg, comp_type),
                    ephemeral=True,
                )
            elif comp_type == "aotw":
                async def picked(inter: discord.Interaction, item: dict):
                    await _apply_amend(inter, self.review_view, self.review_msg, item, comp_type)
                await interaction.response.send_message(
                    "Pick an activity:", view=_ActivityPickView(picked), ephemeral=True,
                )
            else:
                await interaction.response.send_message(
                    "Pick a skill:",
                    view=_SkillAmendView(self.review_view, self.review_msg, comp_type),
                    ephemeral=True,
                )
        return cb


class _BossAmendCategoryView(discord.ui.View):
    def __init__(self, review_view: CompReviewView, review_msg: discord.Message, comp_type: str = "botw"):
        super().__init__(timeout=120)
        self.review_view = review_view
        self.review_msg  = review_msg
        self.comp_type   = comp_type
        for i, (label, metrics) in enumerate(BOSS_CATEGORIES):
            btn          = discord.ui.Button(label=label, style=discord.ButtonStyle.primary, row=i // 4)
            btn.callback = self._make_cb(metrics)
            self.add_item(btn)

    def _make_cb(self, metrics):
        async def cb(interaction: discord.Interaction):
            bosses = sorted([_BOSS_BY_M[m] for m in metrics if m in _BOSS_BY_M], key=lambda b: b["name"])
            sel    = discord.ui.Select(
                placeholder="Choose a boss…",
                options=[discord.SelectOption(label=b["name"], value=b["name"]) for b in bosses],
            )
            async def on_select(inter: discord.Interaction):
                await _apply_amend(inter, self.review_view, self.review_msg, _BOSS_MAP[sel.values[0]], self.comp_type)
            sel.callback = on_select
            v = discord.ui.View(timeout=60)
            v.add_item(sel)
            await interaction.response.send_message("Choose a boss:", view=v, ephemeral=True)
        return cb


class _SkillAmendView(discord.ui.View):
    def __init__(self, review_view: CompReviewView, review_msg: discord.Message, comp_type: str = "sotw"):
        super().__init__(timeout=60)
        self.review_view = review_view
        self.review_msg  = review_msg
        self.comp_type   = comp_type
        sel = discord.ui.Select(
            placeholder="Choose a skill…",
            options=[
                discord.SelectOption(label=s["name"], value=s["name"])
                for s in sorted(SKILLS, key=lambda s: s["name"])
            ],
        )
        async def on_select(inter: discord.Interaction):
            await _apply_amend(inter, review_view, review_msg, _SKILL_MAP[sel.values[0]], comp_type)
        sel.callback = on_select
        self.add_item(sel)


async def setup(bot: commands.Bot):
    await bot.add_cog(Competitions(bot))
