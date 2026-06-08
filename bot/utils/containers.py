"""Components v2 container builders for channel announcements.

Used for posted messages (BotW/SotW, events). Interactive panels stay as embeds.
Pass the returned LayoutView directly to channel.send(view=...) — discord.py sets
the components_v2 flag automatically.
"""
from datetime import datetime, timezone

import discord

from bot.utils.wiki import sprite
from bot.utils.embeds import GOLD


PANEL_ICONS = {
    "header":       "Clan_vexillum.png",
    "events":       "Papyrus.png",
    "competitions": "Rune_2h_sword.png",
    "polls":        "Poll_booth.png",
    "announce":     "Bullhorn.png",
}


def _links_text(pairs: list[tuple[str, str]]) -> str:
    return "  |  ".join(f"[{label}]({url})" for label, url in pairs if url)


# ── Competition announcement ───────────────────────────────────────────────────

def competition_container(
    comp_type: str,
    item: dict,
    start: datetime,
    end: datetime,
    wom_comp_url: str | None = None,
    wom_group_url: str | None = None,
    temple_url: str | None = None,
) -> discord.ui.LayoutView:
    icon    = "🗡️" if comp_type == "botw" else "⚔️"
    label   = "Boss of the Week" if comp_type == "botw" else "Skill of the Week"
    noun    = "boss" if comp_type == "botw" else "skill"
    unit    = "kills" if comp_type == "botw" else "XP"
    colour  = item.get("colour", GOLD)
    now     = datetime.now(timezone.utc)
    heading = f"## {icon} {label} {'has started!' if start <= now else 'is coming up!'}\n### This week's {noun} is **{item['name']}**"

    view = discord.ui.LayoutView(timeout=None)

    container = discord.ui.Container(
        # Header with thumbnail
        discord.ui.Section(
            discord.ui.TextDisplay(heading),
            accessory=discord.ui.Thumbnail(media=sprite(item["wiki_image"])),
        ),
        discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
        # Timing
        discord.ui.TextDisplay(
            f"**Starts** {discord.utils.format_dt(start, 'F')}  /  "
            f"{discord.utils.format_dt(start, 'R')}\n"
            f"**Ends** {discord.utils.format_dt(end, 'F')}  /  "
            f"{discord.utils.format_dt(end, 'R')} ⏳"
        ),
        discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
        # Call to action
        discord.ui.TextDisplay(
            f"Compete for the most {item['name']} {unit} before the competition ends. "
            f"Your progress is tracked automatically via WOM."
        ),
        discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
        # Footer links
        discord.ui.TextDisplay(
            _links_text([
                ("Competition Leaderboard", wom_comp_url),
                ("WOM Group", wom_group_url),
                ("TempleOSRS", temple_url),
            ])
        ),
        accent_colour=colour,
    )

    view.add_item(container)
    return view


# ── Competition results ────────────────────────────────────────────────────────

def results_container(
    comp_type: str,
    item: dict,
    participants: list[dict],
    wom_comp_url: str | None = None,
    wom_group_url: str | None = None,
    temple_url: str | None = None,
) -> discord.ui.LayoutView:
    label  = "Boss of the Week" if comp_type == "botw" else "Skill of the Week"
    unit   = "kc" if comp_type == "botw" else "xp"
    colour = item.get("colour", GOLD)

    medals = ["🥇", "🥈", "🥉"]
    if participants:
        lines = []
        for i, p in enumerate(participants[:10]):
            medal = medals[i] if i < 3 else f"`{i + 1}.`"
            lines.append(f"{medal} **{p['username']}** — {p['gained']:,} {unit}")
        board = "\n".join(lines)
    else:
        board = "_No participants recorded._"

    view = discord.ui.LayoutView(timeout=None)
    container = discord.ui.Container(
        discord.ui.Section(
            discord.ui.TextDisplay(
                f"## 🏆 {label} Results\n"
                f"### {item['name']}"
            ),
            accessory=discord.ui.Thumbnail(media=sprite(item["wiki_image"])),
        ),
        discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
        discord.ui.TextDisplay(board),
        discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
        discord.ui.TextDisplay(
            _links_text([
                ("Full Leaderboard", wom_comp_url),
                ("WOM Group", wom_group_url),
                ("TempleOSRS", temple_url),
            ])
        ),
        accent_colour=colour,
    )
    view.add_item(container)
    return view


# ── Events board (30-day schedule) ────────────────────────────────────────────

def announcement_container(
    title: str,
    body: str,
    author: discord.Member,
    logo_url: str | None = None,
    image_filename: str | None = None,
) -> discord.ui.LayoutView:
    heading = discord.ui.TextDisplay(f"## 📣 {title}")
    header = (
        discord.ui.Section(heading, accessory=discord.ui.Thumbnail(media=logo_url))
        if logo_url else heading
    )
    children: list[discord.ui.Item] = [
        header,
        discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
        discord.ui.TextDisplay(body),
    ]

    if image_filename:
        children += [
            discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
            discord.ui.MediaGallery(discord.MediaGalleryItem(media=f"attachment://{image_filename}")),
        ]

    children += [
        discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
        discord.ui.TextDisplay(
            f"-# Posted by {author.display_name} • "
            f"{discord.utils.format_dt(discord.utils.utcnow(), 'F')}"
        ),
    ]

    view = discord.ui.LayoutView(timeout=None)
    view.add_item(discord.ui.Container(*children, accent_colour=GOLD))
    return view


class EventsBoardView(discord.ui.LayoutView):
    """Persistent 30-day events board with a Help button."""

    def __init__(self, events: list[discord.ScheduledEvent] | None = None):
        super().__init__(timeout=None)
        from datetime import timedelta

        events   = events or []
        now      = datetime.now(timezone.utc)
        cutoff   = now + timedelta(days=30)
        upcoming = sorted(
            [
                e for e in events
                if e.start_time and e.start_time <= cutoff
                and e.status not in (discord.EventStatus.completed, discord.EventStatus.cancelled)
            ],
            key=lambda e: e.start_time,
        )

        children: list = [
            discord.ui.TextDisplay("## 📅 Upcoming Events — Next 30 Days"),
            discord.ui.Separator(spacing=discord.SeparatorSpacing.large),
        ]

        if not upcoming:
            children.append(discord.ui.TextDisplay(
                "_No events scheduled in the next 30 days._\n"
                "Mods can create events from the control panel."
            ))
        else:
            for i, event in enumerate(upcoming):
                name_part = f"**{event.name}**"
                line = (
                    f"{name_part}\n"
                    f"{discord.utils.format_dt(event.start_time, 'f')}  /  "
                    f"{discord.utils.format_dt(event.start_time, 'R')}"
                )
                children.append(discord.ui.TextDisplay(line))
                if i < len(upcoming) - 1:
                    children.append(discord.ui.Separator(spacing=discord.SeparatorSpacing.small))

        help_btn          = discord.ui.Button(
            label="Help", style=discord.ButtonStyle.secondary, emoji="❓",
            custom_id="static:events:board_help",
        )
        help_btn.callback = self._on_help

        children += [
            discord.ui.Separator(spacing=discord.SeparatorSpacing.large),
            discord.ui.TextDisplay(f"-# Last updated {discord.utils.format_dt(now, 'R')}"),
            discord.ui.ActionRow(help_btn),
        ]

        self.add_item(discord.ui.Container(*children, accent_colour=GOLD))

    async def _on_help(self, interaction: discord.Interaction):
        embed = discord.Embed(title="❓ Events & Competitions", colour=GOLD)
        embed.add_field(
            name="📅 Clan Events",
            value=(
                "Events like bingos, tile races, and XP competitions are posted here by mods.\n"
                "Click the **event name** to open it in Discord and RSVP — you'll get a notification when it starts."
            ),
            inline=False,
        )
        embed.add_field(
            name="🏆 Boss & Skill of the Week",
            value=(
                "Weekly competitions tracked automatically via **Wise Old Man**.\n"
                "Your kills and XP are counted as long as your RSN is in the clan's WOM group.\n"
                "A new post goes out when the competition starts and again when results are in."
            ),
            inline=False,
        )
        embed.add_field(
            name="📊 Polls",
            value=(
                "Vote using the buttons on each poll. You can change your vote at any time while it's open.\n"
                "When a poll closes, the full voter breakdown is revealed."
            ),
            inline=False,
        )
        embed.add_field(
            name="🏅 Clan Leaderboard",
            value=(
                "Points are earned automatically for BotW/SotW placements and manually by mods for special events.\n"
                "**Weekly BotW/SotW:** 🥇 10 · 🥈 6 · 🥉 3 pts\n"
                "**Special Events:** points vary by event"
            ),
            inline=False,
        )
        embed.add_field(
            name="📋 How to participate",
            value=(
                "• Click an event name to RSVP via Discord\n"
                "• Ensure your RSN is in the WOM group for automatic competition tracking\n"
                "• Check the announcements channel for full event details and prizes"
            ),
            inline=False,
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)


def events_board_container(events: list[discord.ScheduledEvent]) -> discord.ui.LayoutView:
    return EventsBoardView(events)


# ── Structured competition / custom event announcement ─────────────────────────

def rich_event_container(
    title: str,
    overview: str,
    start: datetime,
    end: datetime,
    details: str,
    signup_event_id: int | None = None,
    image_filename: str | None = None,
) -> discord.ui.LayoutView:
    """Container for structured event posts.

    `details` is rendered as-is — use Discord markdown for sections, e.g.:
      **📊 Tracked Skills**\\n• Farming\\n• Fishing
      **⚖️ Rules**\\n• Each skill capped at 500k XP
      **🏆 Prizes**\\n🥇 1st place: ...
      **📨 How to Participate**\\nEnsure WOM XP Updater is installed.
    """
    view = discord.ui.LayoutView(timeout=None)

    children: list[discord.ui.Item] = [
        discord.ui.TextDisplay(f"## {title}"),
        discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
        discord.ui.TextDisplay(overview),
    ]

    if image_filename:
        children += [
            discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
            discord.ui.MediaGallery(discord.MediaGalleryItem(media=f"attachment://{image_filename}")),
        ]

    children += [
        discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
        discord.ui.TextDisplay(
            f"**📅 Event Duration**\n"
            f"Starts: **{discord.utils.format_dt(start, 'F')}**\n"
            f"Ends:   **{discord.utils.format_dt(end, 'F')}**"
        ),
    ]

    if details.strip():
        children += [
            discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
            discord.ui.TextDisplay(details),
        ]

    children += [
        discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
        discord.ui.TextDisplay(f"-# Event starts {discord.utils.format_dt(start, 'R')}"),
    ]

    if signup_event_id is not None:
        btn = discord.ui.Button(
            label="Sign Up", style=discord.ButtonStyle.success, emoji="✋",
            custom_id=f"event:signup:{signup_event_id}",
        )
        children += [
            discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
            discord.ui.ActionRow(btn),
        ]

    view.add_item(discord.ui.Container(*children, accent_colour=GOLD))
    return view


# ── Single event announcement ──────────────────────────────────────────────────

def event_announce_container(
    title: str,
    description: str,
    start: datetime,
    end: datetime,
    location: str | None = None,
    event_url: str | None = None,
    signup_event_id: int | None = None,
    image_filename: str | None = None,
) -> discord.ui.LayoutView:
    view = discord.ui.LayoutView(timeout=None)

    body = (
        f"**Starts** {discord.utils.format_dt(start, 'F')}  /  {discord.utils.format_dt(start, 'R')}\n"
        f"**Ends** {discord.utils.format_dt(end, 'F')}  /  {discord.utils.format_dt(end, 'R')}"
    )
    if location:
        body += f"\n📍 {location}"

    children: list[discord.ui.Item] = [
        discord.ui.TextDisplay(f"## 📅 {title}"),
        discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
        discord.ui.TextDisplay(body),
    ]

    if description:
        children += [
            discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
            discord.ui.TextDisplay(description),
        ]

    if image_filename:
        children += [
            discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
            discord.ui.MediaGallery(discord.MediaGalleryItem(media=f"attachment://{image_filename}")),
        ]

    if event_url:
        children += [
            discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
            discord.ui.TextDisplay(f"[View in Discord]({event_url})"),
        ]

    if signup_event_id is not None:
        btn = discord.ui.Button(
            label="Sign Up", style=discord.ButtonStyle.success, emoji="✋",
            custom_id=f"event:signup:{signup_event_id}",
        )
        children += [
            discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
            discord.ui.ActionRow(btn),
        ]

    container = discord.ui.Container(*children, accent_colour=GOLD)
    view.add_item(container)
    return view


# ── Generic message rebuilder (used by the edit-message context menu) ──────────

def _rebuild_with_text(message: discord.Message, new_text: str) -> discord.ui.LayoutView:
    """Return a LayoutView with new_text, preserving accent colour and thumbnail from the original."""
    accent        = GOLD
    thumbnail_url = None

    for comp in message.components:
        if hasattr(comp, "accent_colour") and comp.accent_colour:
            accent = comp.accent_colour
        for child in getattr(comp, "children", None) or []:
            accessory = getattr(child, "accessory", None)
            if accessory is None:
                continue
            media = getattr(accessory, "media", None)
            if media:
                url = getattr(media, "url", None) or str(media)
                if isinstance(url, str) and url.startswith(("https://", "http://")):
                    thumbnail_url = url

    view = discord.ui.LayoutView(timeout=None)
    if thumbnail_url:
        body = discord.ui.Section(
            discord.ui.TextDisplay(new_text),
            accessory=discord.ui.Thumbnail(media=thumbnail_url),
        )
    else:
        body = discord.ui.TextDisplay(new_text)
    view.add_item(discord.ui.Container(body, accent_colour=accent))
    return view
