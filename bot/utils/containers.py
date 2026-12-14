"""Components v2 container builders for channel announcements.

Used for posted messages (BotW/SotW, events). Interactive panels stay as embeds.
Pass the returned LayoutView directly to channel.send(view=...) — discord.py sets
the components_v2 flag automatically.
"""
from datetime import datetime, timezone

import discord

from bot.utils.wiki import sprite
from bot.utils.embeds import GOLD
from bot.utils.coffer import format_gp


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

    thumb = sprite(item["wiki_image"]) if item.get("wiki_image") else None
    header = (
        discord.ui.Section(
            discord.ui.TextDisplay(heading),
            accessory=discord.ui.Thumbnail(media=thumb),
        ) if thumb else discord.ui.TextDisplay(heading)
    )

    children: list = [
        header,
        discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
        discord.ui.TextDisplay(
            f"**Starts** {discord.utils.format_dt(start, 'F')}  /  "
            f"{discord.utils.format_dt(start, 'R')}\n"
            f"**Ends** {discord.utils.format_dt(end, 'F')}  /  "
            f"{discord.utils.format_dt(end, 'R')} ⏳"
        ),
        discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
        discord.ui.TextDisplay(
            f"Compete for the most {item['name']} {unit} before the competition ends. "
            f"Your progress is tracked automatically via WOM."
        ),
    ]

    links = _links_text([
        ("Competition Leaderboard", wom_comp_url),
        ("WOM Group", wom_group_url),
        ("TempleOSRS", temple_url),
    ])
    if links:
        children += [
            discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
            discord.ui.TextDisplay(links),
        ]
    children.append(discord.ui.ActionRow(discord.ui.Button(
        label="Standings", style=discord.ButtonStyle.secondary, emoji="📊", custom_id="member:standings",
    )))

    view.add_item(discord.ui.Container(*children, accent_colour=colour))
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
    participants = [p for p in participants if p.get("gained", 0) > 0]
    if participants:
        lines = []
        for i, p in enumerate(participants[:10]):
            medal = medals[i] if i < 3 else f"`{i + 1}.`"
            lines.append(f"{medal} **{p['username']}** — {p['gained']:,} {unit}")
        board = "\n".join(lines)
    else:
        board = "_No participants recorded._"

    thumb = sprite(item["wiki_image"]) if item.get("wiki_image") else None
    header_text = discord.ui.TextDisplay(f"## 🏆 {label} Results\n### {item['name']}")
    header = (
        discord.ui.Section(header_text, accessory=discord.ui.Thumbnail(media=thumb))
        if thumb else header_text
    )

    children: list = [
        header,
        discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
        discord.ui.TextDisplay(board),
    ]

    links = _links_text([
        ("Full Leaderboard", wom_comp_url),
        ("WOM Group", wom_group_url),
        ("TempleOSRS", temple_url),
    ])
    if links:
        children += [
            discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
            discord.ui.TextDisplay(links),
        ]

    view = discord.ui.LayoutView(timeout=None)
    view.add_item(discord.ui.Container(*children, accent_colour=colour))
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

        events = events or []
        now    = datetime.now(timezone.utc)
        cutoff = now + timedelta(days=30)

        live = sorted(
            [e for e in events if e.status == discord.EventStatus.active],
            key=lambda e: e.start_time,
        )
        upcoming = sorted(
            [
                e for e in events
                if e.status == discord.EventStatus.scheduled
                and e.start_time and e.start_time <= cutoff
            ],
            key=lambda e: e.start_time,
        )

        # Discord allows 40 components per message and each event uses two
        live, more = live[:4], max(0, len(upcoming) - 10)
        upcoming   = upcoming[:10]

        children: list = [
            discord.ui.TextDisplay("## 📅 Clan Events"),
            discord.ui.Separator(spacing=discord.SeparatorSpacing.large),
        ]

        if live:
            children.append(discord.ui.TextDisplay("### 🔴 Live Now"))
            for i, event in enumerate(live):
                end_part = (
                    f"Ends {discord.utils.format_dt(event.end_time, 'R')}"
                    if event.end_time else "No end time set"
                )
                children.append(discord.ui.TextDisplay(f"**{event.name}**\n{end_part}"))
                if i < len(live) - 1:
                    children.append(discord.ui.Separator(spacing=discord.SeparatorSpacing.small))
            children.append(discord.ui.Separator(spacing=discord.SeparatorSpacing.large))

        children.append(discord.ui.TextDisplay("### 📅 Upcoming — Next 30 Days"))
        if not upcoming:
            children.append(discord.ui.TextDisplay(
                (f"_Nothing else scheduled in the next 30 days._\n" if live else
                 f"_No events scheduled in the next 30 days._\n")
                + "Mods can create events from the control panel."
            ))
        else:
            for i, event in enumerate(upcoming):
                line = (
                    f"**{event.name}**\n"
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
            discord.ui.TextDisplay(
                (f"-# +{more} more in the server's Events tab\n" if more else "")
                + f"-# Last updated {discord.utils.format_dt(now, 'R')}"
            ),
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
    logo_url: str | None = None,
) -> discord.ui.LayoutView:
    """Container for structured event posts.

    `details` is rendered as-is — use Discord markdown for sections, e.g.:
      **📊 Tracked Skills**\\n• Farming\\n• Fishing
      **⚖️ Rules**\\n• Each skill capped at 500k XP
      **🏆 Prizes**\\n🥇 1st place: ...
      **📨 How to Participate**\\nEnsure WOM XP Updater is installed.
    """
    view = discord.ui.LayoutView(timeout=None)

    heading = discord.ui.TextDisplay(f"## {title}")
    header = (
        discord.ui.Section(heading, accessory=discord.ui.Thumbnail(media=logo_url))
        if logo_url else heading
    )

    children: list[discord.ui.Item] = [
        header,
        discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
        discord.ui.TextDisplay(overview),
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

    if image_filename:
        view.add_item(discord.ui.MediaGallery(
            discord.MediaGalleryItem(media=f"attachment://{image_filename}")
        ))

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


# ── Clan coffer ────────────────────────────────────────────────────────────────

def coffer_donate_container(balance: int, cap: int) -> discord.ui.LayoutView:
    """Public donation channel — shows the live coffer total and a Donate button."""
    full = balance >= cap
    status = "🔴 **The coffer is currently full** — donations are paused until staff empty it." if full else (
        f"There's room for **{format_gp(cap - balance)}** more before the coffer is full."
    )

    view = discord.ui.LayoutView(timeout=None)
    container = discord.ui.Container(
        discord.ui.TextDisplay("## 💰 Clan Coffer"),
        discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
        discord.ui.TextDisplay(
            f"**Current Balance** {format_gp(balance)} / {format_gp(cap)}\n{status}"
        ),
        discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
        discord.ui.TextDisplay(
            "Want to chip in? Click **Donate** below — you'll need your RSN, the amount you "
            "handed over, and a screenshot of the trade as proof. Staff will review and log it shortly after."
        ),
        discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
        discord.ui.ActionRow(
            discord.ui.Button(
                label="Donate", style=discord.ButtonStyle.success, emoji="💰",
                custom_id="coffer:donate",
            )
        ),
        accent_colour=GOLD,
    )
    view.add_item(container)
    return view


def coffer_panel_container(balance: int, cap: int, holders: list[tuple[str, int]]) -> discord.ui.LayoutView:
    """Staff coffer management panel — totals, holdings breakdown, and action buttons."""
    pct = min(100, round(balance / cap * 100)) if cap else 0
    filled = round(pct / 10)
    bar = "🟩" * filled + "⬜" * (10 - filled)

    if holders:
        lines = "\n".join(f"**{name}** — {format_gp(amount)}" for name, amount in holders)
    else:
        lines = "_No holders recorded._"

    view = discord.ui.LayoutView(timeout=None)
    container = discord.ui.Container(
        discord.ui.TextDisplay("## 💰 Coffer Management"),
        discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
        discord.ui.TextDisplay(
            f"**In-Game Coffer** {format_gp(balance)} / {format_gp(cap)}\n{bar}  {pct}%"
        ),
        discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
        discord.ui.TextDisplay(f"**Staff Holdings**\n{lines}"),
        discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
        discord.ui.ActionRow(
            discord.ui.Button(label="Empty Coffer", style=discord.ButtonStyle.primary, emoji="🪣", custom_id="coffer:empty"),
            discord.ui.Button(label="Adjust My Holdings", style=discord.ButtonStyle.secondary, emoji="✏️", custom_id="coffer:adjust"),
        ),
        discord.ui.ActionRow(
            discord.ui.Button(label="Adjust Coffer Balance", style=discord.ButtonStyle.secondary, emoji="🛠️", custom_id="coffer:adjust_coffer"),
        ),
        accent_colour=GOLD,
    )
    view.add_item(container)
    return view


def coffer_review_container(
    txn_id: int,
    donor_name: str,
    rsn: str,
    amount: int,
    proof_filename: str,
    status: str = "pending",
    handled_by: str | None = None,
    reason: str | None = None,
) -> discord.ui.LayoutView:
    """Donation record posted to the (private) transaction log — doubles as the review queue."""
    lines = [
        f"**Donor** {donor_name}",
        f"**RSN** {rsn}",
        f"**Amount** {format_gp(amount)}",
    ]

    if status == "approved":
        heading = "## ✅ Donation Approved"
        colour  = discord.Colour.green()
        lines.append(f"**Approved by** {handled_by}")
    elif status == "denied":
        heading = "## ❌ Donation Denied"
        colour  = discord.Colour.red()
        lines.append(f"**Denied by** {handled_by}")
        if reason:
            lines.append(f"**Reason** {reason}")
    else:
        heading = "## 💰 Donation Pending Review"
        colour  = GOLD

    children: list[discord.ui.Item] = [
        discord.ui.TextDisplay(heading),
        discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
        discord.ui.TextDisplay("\n".join(lines)),
        discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
        discord.ui.MediaGallery(discord.MediaGalleryItem(media=f"attachment://{proof_filename}")),
    ]

    if status == "pending":
        children += [
            discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
            discord.ui.ActionRow(
                discord.ui.Button(label="Approve", style=discord.ButtonStyle.success, emoji="✅", custom_id=f"coffer:approve:{txn_id}"),
                discord.ui.Button(label="Deny", style=discord.ButtonStyle.danger, emoji="❌", custom_id=f"coffer:deny:{txn_id}"),
            ),
        ]

    view = discord.ui.LayoutView(timeout=None)
    view.add_item(discord.ui.Container(*children, accent_colour=colour))
    return view


def coffer_log_container(heading: str, lines: list[str], performed_by: str) -> discord.ui.LayoutView:
    """Generic record for staff coffer actions (empties, adjustments)."""
    view = discord.ui.LayoutView(timeout=None)
    container = discord.ui.Container(
        discord.ui.TextDisplay(f"## {heading}"),
        discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
        discord.ui.TextDisplay("\n".join(lines)),
        discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
        discord.ui.TextDisplay(f"-# Logged by {performed_by} • {discord.utils.format_dt(discord.utils.utcnow(), 'F')}"),
        accent_colour=GOLD,
    )
    view.add_item(container)
    return view
