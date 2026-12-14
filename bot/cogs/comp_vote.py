"""Member vote for next week's competition — opens Thursday, settled by the Sunday preview."""
import json
import logging
from datetime import datetime, timedelta, timezone

import discord
from discord.ext import commands, tasks

from bot.cogs.competitions import (
    _next_monday_midnight, _next_rotation_type, _pick_many, _resolve_item,
)
from bot.utils.comps import BOSSES, SKILLS
from bot.utils.embeds import GOLD, error

log = logging.getLogger("ggs-bot")

OPTIONS_PER_TYPE = 3
OPEN_FOR         = timedelta(hours=74)  # Thursday 18:00 → Sunday 20:00 UTC
EMOJI            = {"botw": "🗡️", "sotw": "⚔️"}


def _vote_window() -> tuple[datetime, datetime]:
    """(opens, closes) for the vote deciding the competition that starts next Monday."""
    closes = _next_monday_midnight() - timedelta(hours=4)
    return closes - OPEN_FOR, closes


# ── Container ─────────────────────────────────────────────────────────────────

def _ballot_view(
    ballot_id: int, options: list[list[str]], tally: dict[int, int], closes_at: int,
    *, closed: bool = False, winner: list[str] | None = None,
) -> discord.ui.LayoutView:
    total = sum(tally.values())

    def lines(comp_type: str) -> str:
        out = []
        for i, (kind, name) in enumerate(options):
            if kind == comp_type:
                n   = tally.get(i, 0)
                bar = "█" * round(n / total * 10) if total else ""
                out.append(f"**{name}** — {n} vote{'s' if n != 1 else ''}" + (f"\n{bar}" if bar else ""))
        return "\n".join(out)

    if not closed:
        status = (
            f"Closes <t:{closes_at}:R> · {total} vote{'s' if total != 1 else ''} so far\n"
            "-# One vote each — click another option to change it."
        )
    elif winner:
        status = f"🏆 **{winner[1]}** wins with {total} vote{'s' if total != 1 else ''} cast. Starts Monday!"
    else:
        status = "Voting closed with no votes — the normal rotation decides this week."

    children: list[discord.ui.Item] = [
        discord.ui.TextDisplay("## 🗳️ Vote: Next Week's Competition\nA boss or a skill? You decide."),
        discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
    ]
    for comp_type, heading in (("botw", "Boss of the Week"), ("sotw", "Skill of the Week")):
        children.append(discord.ui.TextDisplay(f"### {EMOJI[comp_type]} {heading}\n{lines(comp_type)}"))
        if not closed:
            children.append(discord.ui.ActionRow(*[
                discord.ui.Button(
                    label=name[:80], emoji=EMOJI[kind],
                    style=discord.ButtonStyle.danger if kind == "botw" else discord.ButtonStyle.primary,
                    custom_id=f"cvote:{ballot_id}:{i}",
                )
                for i, (kind, name) in enumerate(options) if kind == comp_type
            ]))
    children += [
        discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
        discord.ui.TextDisplay(status),
    ]

    view = discord.ui.LayoutView(timeout=None)
    view.add_item(discord.ui.Container(*children, accent_colour=GOLD))
    return view


# ── Tallying ──────────────────────────────────────────────────────────────────

async def _tally(db, ballot_id: int) -> dict[int, int]:
    async with db.execute(
        "SELECT option_index, COUNT(*) FROM comp_ballot_votes WHERE ballot_id = ? GROUP BY option_index",
        (ballot_id,),
    ) as cur:
        return dict(await cur.fetchall())


async def ballot_winner(bot: commands.Bot, guild: discord.Guild) -> tuple[str, dict, int] | None:
    """Settle the ballot that has just finished and return (comp_type, item, votes for it).

    Safe to call repeatedly — the result is stored, so the Monday scheduler gets the same
    answer as the Sunday preview. Returns None if there was no ballot or nobody voted.
    """
    db  = bot.db
    now = int(datetime.now(timezone.utc).timestamp())
    async with db.execute(
        "SELECT id, channel_id, message_id, options, closes_at, is_closed, winner FROM comp_ballots "
        "WHERE guild_id = ? AND closes_at BETWEEN ? AND ? ORDER BY closes_at DESC LIMIT 1",
        (guild.id, now - 86_400, now + 60),
    ) as cur:
        row = await cur.fetchone()
    if not row:
        return None

    ballot_id, channel_id, message_id, options_json, closes_at, is_closed, winner_json = row
    options = json.loads(options_json)
    tally   = await _tally(db, ballot_id)
    winner  = json.loads(winner_json) if winner_json else None

    if not is_closed:
        if tally:
            # Ties go to the type that didn't run last week, then to ballot order (least recently used)
            due    = await _next_rotation_type(db, guild.id)
            winner = options[min(tally, key=lambda i: (-tally[i], options[i][0] != due, i))]
        await db.execute(
            "UPDATE comp_ballots SET is_closed = 1, winner = ? WHERE id = ?",
            (json.dumps(winner) if winner else None, ballot_id),
        )
        await db.commit()
        log.info("Competition vote %s closed: winner=%s votes=%s", ballot_id, winner, tally)

        channel = guild.get_channel(channel_id)
        if channel and message_id:
            try:
                await channel.get_partial_message(message_id).edit(
                    view=_ballot_view(ballot_id, options, tally, closes_at, closed=True, winner=winner)
                )
            except discord.HTTPException as e:
                log.warning("Could not update closed vote message: %s", e)

    resolved = _resolve_item(*winner) if winner else None
    return (*resolved, tally.get(options.index(winner), 0)) if resolved else None


# ── Cog ───────────────────────────────────────────────────────────────────────

class CompVote(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.open_vote.start()

    def cog_unload(self):
        self.open_vote.cancel()

    # Checks often rather than firing once on Thursday, so a restart or outage can't skip a week
    @tasks.loop(minutes=10)
    async def open_vote(self):
        opens, closes = _vote_window()
        if not opens <= datetime.now(timezone.utc) < closes - timedelta(hours=1):
            return
        async with self.bot.db.execute(
            "SELECT guild_id, polls_channel_id, events_channel_id FROM guild_config"
        ) as cur:
            rows = await cur.fetchall()
        for guild_id, polls_ch, events_ch in rows:
            guild   = self.bot.get_guild(guild_id)
            channel = guild and (guild.get_channel(polls_ch or 0) or guild.get_channel(events_ch or 0))
            if channel:
                try:
                    await self._open_ballot(guild, channel, int(closes.timestamp()))
                except Exception:
                    log.exception("Failed to open competition vote (guild=%s)", guild_id)

    @open_vote.before_loop
    async def _before(self):
        await self.bot.wait_until_ready()

    async def _open_ballot(self, guild: discord.Guild, channel: discord.TextChannel, closes_at: int) -> None:
        db = self.bot.db
        async with db.execute(
            "SELECT 1 FROM comp_ballots WHERE guild_id = ? AND closes_at = ?", (guild.id, closes_at)
        ) as cur:
            if await cur.fetchone():
                return

        options = [["botw", b["name"]] for b in await _pick_many(db, guild.id, "boss", BOSSES, OPTIONS_PER_TYPE)]
        options += [["sotw", s["name"]] for s in await _pick_many(db, guild.id, "skill", SKILLS, OPTIONS_PER_TYPE)]
        if len({kind for kind, _ in options}) < 2:
            log.warning("Competition vote not opened — the boss or skill pool is empty (guild=%s)", guild.id)
            return

        async with db.execute(
            "INSERT INTO comp_ballots (guild_id, channel_id, options, closes_at) VALUES (?, ?, ?, ?)",
            (guild.id, channel.id, json.dumps(options), closes_at),
        ) as cur:
            ballot_id = cur.lastrowid
        await db.commit()
        try:
            msg = await channel.send(view=_ballot_view(ballot_id, options, {}, closes_at))
        except discord.HTTPException:
            await db.execute("DELETE FROM comp_ballots WHERE id = ?", (ballot_id,))
            await db.commit()
            raise
        await db.execute("UPDATE comp_ballots SET message_id = ? WHERE id = ?", (msg.id, ballot_id))
        await db.commit()
        log.info("Competition vote %s opened in #%s: %s", ballot_id, channel.name, options)

    @commands.Cog.listener()
    async def on_interaction(self, interaction: discord.Interaction):
        if interaction.type != discord.InteractionType.component:
            return
        parts = (interaction.data or {}).get("custom_id", "").split(":")
        if parts[0] != "cvote" or len(parts) != 3:
            return
        ballot_id, choice = int(parts[1]), int(parts[2])

        db = self.bot.db
        async with db.execute(
            "SELECT options, closes_at, is_closed FROM comp_ballots WHERE id = ? AND guild_id = ?",
            (ballot_id, interaction.guild_id),
        ) as cur:
            row = await cur.fetchone()
        if not row or row[2] or row[1] <= datetime.now(timezone.utc).timestamp():
            await interaction.response.send_message(embed=error("This vote has closed."), ephemeral=True)
            return

        options = json.loads(row[0])
        await db.execute(
            "INSERT INTO comp_ballot_votes (ballot_id, user_id, option_index) VALUES (?, ?, ?) "
            "ON CONFLICT(ballot_id, user_id) DO UPDATE SET option_index = excluded.option_index",
            (ballot_id, interaction.user.id, choice),
        )
        await db.commit()
        await interaction.response.edit_message(
            view=_ballot_view(ballot_id, options, await _tally(db, ballot_id), row[1])
        )
        await interaction.followup.send(f"🗳️ You voted for **{options[choice][1]}**.", ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(CompVote(bot))
