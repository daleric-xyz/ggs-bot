"""OSRS-themed embed builders used across all cogs."""
import discord
from datetime import datetime, timezone

# Palette
GOLD   = 0xC5A028
DARK   = 0x2C1810
GREEN  = 0x3C6E3C
RED    = 0x8B0000
BLUE   = 0x3A5F7A
GREY   = 0x708090

FOOTER_TEXT = "GGS Clan Bot"
FOOTER_ICON = "https://oldschool.runescape.wiki/w/Special:FilePath/Clan_icon.png"


def _base(colour: int) -> discord.Embed:
    embed = discord.Embed(colour=colour, timestamp=datetime.now(timezone.utc))
    embed.set_footer(text=FOOTER_TEXT, icon_url=FOOTER_ICON)
    return embed


def event_announce(
    title: str,
    description: str,
    start: datetime,
    end: datetime,
    event_type: str = "custom",
    thumbnail: str | None = None,
    colour: int = GOLD,
) -> discord.Embed:
    embed = _base(colour)
    embed.title = f"📅 {title}"
    embed.description = description
    embed.add_field(name="Starts", value=discord.utils.format_dt(start, "F"), inline=True)
    embed.add_field(name="Ends",   value=discord.utils.format_dt(end,   "F"), inline=True)
    embed.add_field(name="Type",   value=event_type.replace("_", " ").title(),  inline=True)
    if thumbnail:
        embed.set_thumbnail(url=thumbnail)
    return embed


def competition_announce(
    comp_type: str,
    item_name: str,
    start: datetime,
    end: datetime,
    wom_url: str | None = None,
    thumbnail: str | None = None,
    colour: int = GOLD,
) -> discord.Embed:
    label = "Boss of the Week" if comp_type == "botw" else "Skill of the Week"
    icon  = "🗡️" if comp_type == "botw" else "⚔️"
    embed = _base(colour)
    embed.title = f"{icon} {label}: {item_name}"
    embed.description = (
        f"The competition has begun! Compete with your fellow clan members "
        f"to rack up the most **{item_name}** {'kills' if comp_type == 'botw' else 'XP'} "
        f"by the end of the week."
    )
    embed.add_field(name="Starts", value=discord.utils.format_dt(start, "F"), inline=True)
    embed.add_field(name="Ends",   value=discord.utils.format_dt(end,   "F"), inline=True)
    if wom_url:
        embed.add_field(name="Track on WOM", value=f"[View leaderboard]({wom_url})", inline=False)
    if thumbnail:
        embed.set_thumbnail(url=thumbnail)
    return embed


def competition_results(
    comp_type: str,
    item_name: str,
    participants: list[dict],
    thumbnail: str | None = None,
    colour: int = GOLD,
) -> discord.Embed:
    label = "Boss of the Week" if comp_type == "botw" else "Skill of the Week"
    embed = _base(colour)
    embed.title = f"🏆 {label} Results: {item_name}"

    medals = ["🥇", "🥈", "🥉"]
    if not participants:
        embed.description = "No participants recorded."
    else:
        lines = []
        for i, p in enumerate(participants[:10]):
            medal = medals[i] if i < 3 else f"`{i + 1}.`"
            gained = p.get("gained", 0)
            unit = "kc" if comp_type == "botw" else "xp"
            lines.append(f"{medal} **{p['username']}** — {gained:,} {unit}")
        embed.description = "\n".join(lines)

    if thumbnail:
        embed.set_thumbnail(url=thumbnail)
    return embed


def poll_embed(
    poll_id: int,
    question: str,
    options: list[str],
    votes: dict[int, int] | None = None,
    closed: bool = False,
    voters: dict[int, list[int]] | None = None,
) -> discord.Embed:
    embed = _base(GREY if closed else GOLD)
    status = "📊 Poll Closed" if closed else "📊 Active Poll"
    embed.title = f"{status}: {question}"

    total = sum(votes.values()) if votes else 0
    lines = []
    for i, opt in enumerate(options):
        count = votes.get(i, 0) if votes else 0
        if total:
            pct = count / total * 100
            bar = _progress_bar(pct)
            line = f"**{opt}**\n{bar} {count} vote{'s' if count != 1 else ''} ({pct:.0f}%)"
        else:
            line = f"**{i + 1}.** {opt}"
        if closed and voters:
            option_voters = voters.get(i, [])
            if option_voters:
                mentions = " ".join(f"<@{uid}>" for uid in option_voters[:15])
                if len(option_voters) > 15:
                    mentions += f" +{len(option_voters) - 15} more"
                line += f"\n-# {mentions}"
        lines.append(line)

    embed.description = "\n\n".join(lines)
    if not closed:
        embed.set_footer(text=f"Poll #{poll_id} • Click a button to vote • {FOOTER_TEXT}")
    else:
        embed.set_footer(text=f"Poll #{poll_id} • Voting closed • {FOOTER_TEXT}")
    return embed


def error(message: str) -> discord.Embed:
    embed = _base(RED)
    embed.title = "❌ Error"
    embed.description = message
    return embed


def success(message: str) -> discord.Embed:
    embed = _base(GREEN)
    embed.title = "✅ Done"
    embed.description = message
    return embed


def _progress_bar(pct: float, width: int = 10) -> str:
    filled = round(pct / 100 * width)
    return "█" * filled + "░" * (width - filled)
