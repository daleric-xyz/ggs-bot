"""Group finder — button-driven groups with threads, minimum sizes, waitlists, and calendar events."""

import json
import logging
from datetime import UTC, datetime, timedelta

import discord
from discord.ext import commands, tasks

from bot.clan import LFG_NOTIFY
from bot.utils.checks import check_is_mod
from bot.utils.embeds import GOLD, error, success
from bot.utils.rsn import get_link
from bot.utils.when import TIMEZONES, parse_when

log = logging.getLogger("ggs-bot")

# name: (emoji, default group size). Roles to notify come from lfg_notify in data/clan.json
ACTIVITIES: dict[str, tuple[str, int]] = {
    "Chambers of Xeric": ("🦎", 5),
    "Theatre of Blood": ("🦇", 5),
    "Theatre of Blood: Hard": ("💀", 5),
    "Tombs of Amascut": ("🐍", 5),
    "The Fractured Archive": ("🪾", 5),
    "Nex": ("🧊", 10),
    "The Nightmare": ("😴", 5),
    "Corporeal Beast": ("👻", 5),
    "God Wars Dungeon": ("⚔️", 4),
    "The Royal Titans": ("🔥", 2),
    "Yama": ("😈", 2),
    "The Hueycoatl": ("🪶", 5),
    "Wilderness bosses": ("☠️", 5),
    "Barbarian Assault": ("🛡️", 5),
    "Minigame": ("🎮", 5),
    "Skilling": ("⛏️", 5),
    "Something else": ("🎯", 5),
}

MAX_HOSTED = 3
PING_COOLDOWN = timedelta(hours=3)  # per role
CALENDAR_NOTICE = timedelta(hours=2)  # only groups this far ahead go on the calendar
DECIDE_BEFORE = timedelta(minutes=15)
MIN_FILL_TIME = timedelta(minutes=30)
RUN_TIME = timedelta(hours=2)
NO_PINGS = discord.AllowedMentions.none()

_COLS = (
    "id, guild_id, channel_id, message_id, thread_id, host_id, activity, starts_at, deadline, size, min_size, "
    "notes, roles, confirmed, warned, reminded, event_id, created_at"
)


def _now() -> datetime:
    return datetime.now(UTC)


def _deadline(starts: datetime, now: datetime) -> datetime:
    """When the group must have its minimum — 15 min before start, but always at least 30 min to fill."""
    return max(starts - DECIDE_BEFORE, now + MIN_FILL_TIME)


async def _get_group(db, group_id: int) -> dict | None:
    """An open group as a dict, or None if it has finished."""
    async with db.execute(f"SELECT {_COLS} FROM lfg_groups WHERE id = ? AND status = 'open'", (group_id,)) as cur:
        row = await cur.fetchone()
    return dict(zip(_COLS.split(", "), row, strict=True)) if row else None


async def _member_ids(db, group_id: int) -> list[int]:
    """Everyone in join order. The first `size` are in the group; the rest are the waitlist."""
    async with db.execute("SELECT user_id FROM lfg_members WHERE group_id = ? ORDER BY id", (group_id,)) as cur:
        return [r[0] for r in await cur.fetchall()]


async def _timezone(db, user_id: int) -> str | None:
    async with db.execute("SELECT tz FROM user_timezones WHERE user_id = ?", (user_id,)) as cur:
        row = await cur.fetchone()
    return row[0] if row else None


async def _name(db, guild: discord.Guild, user_id: int) -> str:
    rsn = await get_link(db, guild.id, user_id)
    if not rsn:
        member = guild.get_member(user_id)
        rsn = member.display_name if member else "Unknown"
    return discord.utils.escape_markdown(rsn)


async def _config(db, guild_id: int) -> tuple[int | None, int | None, int | None]:
    async with db.execute(
        "SELECT lfg_channel_id, lfg_panel_message_id, lfg_note_channel_id FROM guild_config WHERE guild_id = ?",
        (guild_id,),
    ) as cur:
        return await cur.fetchone() or (None, None, None)


def _button(label: str, emoji: str, action: str, style=discord.ButtonStyle.secondary) -> discord.ui.Button:
    return discord.ui.Button(label=label, emoji=emoji, style=style, custom_id=f"lfg:{action}")


def _panel_view(open_count: int, last: tuple[str, int] | None) -> discord.ui.LayoutView:
    if open_count:
        status = f"**{open_count}** group{'s' if open_count != 1 else ''} looking for people — join above."
    elif last:
        status = f"No open groups right now. Last one: **{last[0]}**, <t:{last[1]}:R>."
    else:
        status = "No groups yet — be the first!"
    view = discord.ui.LayoutView(timeout=None)
    view.add_item(
        discord.ui.Container(
            discord.ui.TextDisplay(
                "## 🔍 Looking for Group\n"
                "Want company for a raid, boss, or minigame? Create a group and others can join with one click. "
                f"Each group gets its own thread for chatting.\n\n{status}"
            ),
            discord.ui.ActionRow(_button("Create Group", "➕", "create", discord.ButtonStyle.success)),
            accent_colour=GOLD,
        )
    )
    return view


def _card_view(g: dict, names: list[str]) -> discord.ui.LayoutView:
    emoji = ACTIVITIES.get(g["activity"], ("🎯",))[0]
    group = names[: g["size"]]
    waitlist = names[g["size"] :]
    full = len(group) >= g["size"]
    short = g["min_size"] - len(group)
    shown = [f"{n} (host)" if i == 0 else n for i, n in enumerate(group[:25])]
    if len(group) > 25:
        shown.append(f"+{len(group) - 25} more")

    lines = [
        f"🕗 <t:{g['starts_at']}:F> · <t:{g['starts_at']}:R>",
        f"👥 **{len(group)}/{g['size']}** — {', '.join(shown)}",
    ]
    if waitlist:
        lines.append(f"⏳ Waitlist: {', '.join(waitlist[:10])}")
    if short > 0:
        lines.append(f"❗ Needs **{short}** more by <t:{g['deadline']}:t> or it's cancelled")
    else:
        lines.append("✅ Going ahead" + (" — full" if full else ""))

    children: list[discord.ui.Item] = [
        discord.ui.TextDisplay(f"## {emoji} {g['activity']}"),
        discord.ui.TextDisplay("\n".join(lines)),
    ]
    if g["notes"]:
        children.append(discord.ui.TextDisplay(f"> {g['notes']}"))
    if roles := json.loads(g["roles"] or "[]"):
        children.append(discord.ui.TextDisplay("-# " + " ".join(f"<@&{r}>" for r in roles)))
    children.append(
        discord.ui.ActionRow(
            _button(
                "Join Waitlist" if full else "Join",
                "⏳" if full else "✅",
                f"join:{g['id']}",
                discord.ButtonStyle.success,
            ),
            _button("Leave", "🚪", f"leave:{g['id']}"),
            _button("Edit", "✏️", f"edit:{g['id']}"),
            _button("Close", "✖️", f"close:{g['id']}"),
        )
    )
    view = discord.ui.LayoutView(timeout=None)
    view.add_item(discord.ui.Container(*children, accent_colour=discord.Colour.green() if short <= 0 else GOLD))
    return view


def _thread_controls(group_id: int) -> discord.ui.View:
    """The same buttons inside the thread. The bot owns it, so the host has no Close Thread option there."""
    view = discord.ui.View(timeout=None)
    view.add_item(_button("Edit", "✏️", f"edit:{group_id}"))
    view.add_item(_button("Leave", "🚪", f"leave:{group_id}"))
    view.add_item(_button("Close Group", "✖️", f"close:{group_id}", discord.ButtonStyle.danger))
    return view


class CreateView(discord.ui.View):
    """Private setup step: activity, who to notify (raids only), and time zone, then the form."""

    def __init__(self, tz: str | None):
        super().__init__(timeout=600)
        self.activity: str | None = None
        self.roles: list[int] = []
        self.tz = tz
        self._build()

    def _build(self) -> None:
        self.clear_items()
        activity = discord.ui.Select(
            placeholder="What are you doing?",
            options=[
                discord.SelectOption(label=name, value=name, emoji=emoji, default=name == self.activity)
                for name, (emoji, _) in ACTIVITIES.items()
            ],
        )
        activity.callback = self._on_activity
        self.add_item(activity)

        notify = LFG_NOTIFY.get(self.activity, [])
        if notify:
            sel = discord.ui.Select(
                placeholder="Notify anyone? (optional)",
                min_values=0,
                max_values=len(notify),
                options=[
                    discord.SelectOption(
                        label=f"Notify {r['label']}",
                        value=str(r["role_id"]),
                        emoji="🔔",
                        default=r["role_id"] in self.roles,
                    )
                    for r in notify
                ],
            )
            sel.callback = self._on_notify
            self.add_item(sel)

        zone = discord.ui.Select(
            placeholder="Your time zone (remembered for next time)",
            options=[
                discord.SelectOption(label=label, value=name, emoji="🌍", default=name == self.tz)
                for label, name in TIMEZONES
            ],
        )
        zone.callback = self._on_zone
        self.add_item(zone)

        btn = discord.ui.Button(
            label="Continue",
            emoji="➡️",
            style=discord.ButtonStyle.success,
            disabled=not (self.activity and self.tz),
        )
        btn.callback = self._on_continue
        self.add_item(btn)

    async def _on_activity(self, interaction: discord.Interaction):
        self.activity, self.roles = interaction.data["values"][0], []
        self._build()
        await interaction.response.edit_message(view=self)

    async def _on_notify(self, interaction: discord.Interaction):
        self.roles = [int(v) for v in interaction.data["values"]]
        self._build()
        await interaction.response.edit_message(view=self)

    async def _on_zone(self, interaction: discord.Interaction):
        self.tz = interaction.data["values"][0]
        db = interaction.client.db
        await db.execute(
            "INSERT INTO user_timezones (user_id, tz) VALUES (?, ?) ON CONFLICT(user_id) DO UPDATE SET tz = excluded.tz",
            (interaction.user.id, self.tz),
        )
        await db.commit()
        self._build()
        await interaction.response.edit_message(view=self)

    async def _on_continue(self, interaction: discord.Interaction):
        await interaction.response.send_modal(GroupModal(self.activity, self.tz, self.roles))


class GroupModal(discord.ui.Modal):
    when = discord.ui.TextInput(
        label="When? (your local time)", placeholder="now, in 30m, 20:00, tomorrow 8pm, sat 19:30", max_length=30
    )
    size = discord.ui.TextInput(label="Group size, including you", max_length=3)
    min_size = discord.ui.TextInput(
        label="Minimum to go ahead, including you", placeholder="Cancelled automatically if fewer join", max_length=3
    )
    notes = discord.ui.TextInput(
        label="Notes (optional)",
        placeholder="Learners welcome, 150 invo, world 420…",
        style=discord.TextStyle.paragraph,
        required=False,
        max_length=200,
    )

    def __init__(self, activity: str, tz: str, roles: list[int] | None = None, group: dict | None = None):
        super().__init__(title=("Edit: " if group else "") + activity)
        self.activity, self.tz, self.roles, self.group = activity, tz, roles or [], group
        self.size.default = str(group["size"] if group else ACTIVITIES[activity][1])
        self.min_size.default = str(group["min_size"] if group else 2)
        if group:
            local = datetime.fromtimestamp(group["starts_at"], tz=UTC)
            from zoneinfo import ZoneInfo

            self.when.default = local.astimezone(ZoneInfo(tz)).strftime("%d/%m/%Y %H:%M")
            self.notes.default = group["notes"] or None

    async def on_submit(self, interaction: discord.Interaction):
        now = _now()
        starts = parse_when(self.when.value, self.tz, now)
        problem = None
        unchanged = self.group and self.when.value.strip() == self.when.default
        if unchanged:
            starts = datetime.fromtimestamp(self.group["starts_at"], tz=UTC)
        if not starts:
            problem = "I couldn't read that time. Try `now`, `in 30m`, `20:00`, `tomorrow 8pm`, or `21/12 20:00`."
        elif starts < now - timedelta(minutes=1) and not unchanged:
            problem = "That time has already passed."
        elif starts > now + timedelta(days=30):
            problem = "Groups can be at most 30 days ahead."
        try:
            size, min_size = int(self.size.value), int(self.min_size.value)
            if not 2 <= min_size <= size <= 100:
                raise ValueError
        except ValueError:
            problem = problem or "Group size must be 2–100, and the minimum must be between 2 and the group size."
        if problem:
            await interaction.response.send_message(embed=error(problem), ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True)
        notes = " ".join(self.notes.value.split())
        cog = interaction.client.get_cog("LFG")
        if self.group:
            await cog.edit_group(interaction, self.group["id"], starts, size, min_size, notes, unchanged)
        else:
            await cog.create_group(interaction, self.activity, starts, size, min_size, notes, self.roles)


class AdminLFGView(discord.ui.View):
    """Opened from /admin → Group Finder."""

    def __init__(self):
        super().__init__(timeout=300)

    @discord.ui.select(
        cls=discord.ui.ChannelSelect,
        placeholder="🔍 Group finder channel (posts the panel there)",
        channel_types=[discord.ChannelType.text],
        row=0,
    )
    async def pick_channel(self, interaction: discord.Interaction, select: discord.ui.ChannelSelect):
        channel = interaction.guild.get_channel(select.values[0].id)
        await interaction.response.defer(ephemeral=True)
        db, (old_ch, old_msg, _) = interaction.client.db, await _config(interaction.client.db, interaction.guild_id)
        try:
            await _ensure_access(channel)
            if old_ch and old_msg and (old := interaction.guild.get_channel(old_ch)):
                try:
                    await old.get_partial_message(old_msg).delete()
                except discord.HTTPException:
                    pass
            await _save_config(db, interaction.guild_id, lfg_channel_id=channel.id, lfg_panel_message_id=None)
            await interaction.client.get_cog("LFG").refresh_panel(interaction.guild, repost=True)
        except _NoAccess as e:
            await interaction.followup.send(embed=error(str(e)), ephemeral=True)
            return
        except discord.HTTPException as e:
            log.warning("LFG setup failed in #%s: %s", channel, e)
            await interaction.followup.send(embed=error(f"Couldn't set up {channel.mention}: {e}"), ephemeral=True)
            return
        await interaction.followup.send(
            embed=success(
                f"Group finder posted in {channel.mention}. Typing there still works — use **Lock Typing** when you're ready."
            ),
            ephemeral=True,
        )

    @discord.ui.select(
        cls=discord.ui.ChannelSelect,
        placeholder="💬 Post a short note about new groups in… (optional)",
        channel_types=[discord.ChannelType.text],
        min_values=0,
        max_values=1,
        row=1,
    )
    async def pick_note(self, interaction: discord.Interaction, select: discord.ui.ChannelSelect):
        await interaction.response.defer(ephemeral=True)
        channel = interaction.guild.get_channel(select.values[0].id) if select.values else None
        try:
            if channel:
                await _ensure_access(channel)
        except (_NoAccess, discord.HTTPException) as e:
            log.warning("LFG note channel setup failed in #%s: %s", channel, e)
            await interaction.followup.send(embed=error(str(e)), ephemeral=True)
            return
        await _save_config(
            interaction.client.db, interaction.guild_id, lfg_note_channel_id=channel.id if channel else None
        )
        msg = (
            f"New groups will get a short note in {channel.mention}, without pinging anyone."
            if channel
            else "Notes turned off."
        )
        await interaction.followup.send(embed=success(msg), ephemeral=True)

    @discord.ui.button(label="Lock Typing", emoji="🔒", style=discord.ButtonStyle.primary, row=2)
    async def lock(self, interaction: discord.Interaction, _: discord.ui.Button):
        await self._toggle(interaction, True)

    @discord.ui.button(label="Unlock Typing", emoji="🔓", style=discord.ButtonStyle.secondary, row=2)
    async def unlock(self, interaction: discord.Interaction, _: discord.ui.Button):
        await self._toggle(interaction, False)

    async def _toggle(self, interaction: discord.Interaction, lock: bool):
        await interaction.response.defer(ephemeral=True)
        channel = interaction.guild.get_channel((await _config(interaction.client.db, interaction.guild_id))[0] or 0)
        if not channel:
            await interaction.followup.send(embed=error("Pick the group finder channel first."), ephemeral=True)
            return
        try:
            changed = await (_lock if lock else _unlock)(interaction.client.db, channel)
        except _NoAccess as e:
            await interaction.followup.send(embed=error(str(e)), ephemeral=True)
            return
        except discord.HTTPException as e:
            log.warning("LFG %s failed in #%s: %s", "lock" if lock else "unlock", channel, e)
            await interaction.followup.send(embed=error(f"Couldn't change {channel.mention}: {e}"), ephemeral=True)
            return
        if not changed:
            msg = f"{channel.mention} is already {'locked' if lock else 'unlocked'}."
        elif lock:
            msg = f"{channel.mention} is now buttons and threads only. Members can still chat inside group threads."
        else:
            msg = f"Members can type in {channel.mention} again."
        log.info("LFG channel %s by %s", "locked" if lock else "unlocked", interaction.user)
        await interaction.followup.send(embed=success(msg), ephemeral=True)


async def _save_config(db, guild_id: int, **values) -> None:
    cols = list(values)
    await db.execute(
        f"INSERT INTO guild_config (guild_id, {', '.join(cols)}) VALUES (?{', ?' * len(cols)}) "
        f"ON CONFLICT(guild_id) DO UPDATE SET {', '.join(f'{c} = excluded.{c}' for c in cols)}",
        (guild_id, *values.values()),
    )
    await db.commit()


_NEEDS = (
    "view_channel",
    "send_messages",
    "read_message_history",
    "embed_links",
    "create_public_threads",
    "send_messages_in_threads",
    "manage_threads",
    "manage_messages",
)


class _NoAccess(Exception):
    """The bot can't post in a channel and Discord won't let it grant that itself."""


async def _ensure_access(channel: discord.TextChannel, *, explicit: bool = False) -> None:
    """Make sure the bot can post. Only writes its own overwrite when something is actually missing.

    explicit=True also requires a channel-level allow for the bot, so locking @everyone can't silence it.
    """
    me = channel.guild.me
    perms = channel.permissions_for(me)
    lacks = [p for p in _NEEDS if not getattr(perms, p)]
    if explicit:
        own = [
            o for t, o in channel.overwrites.items() if t == me or (t in me.roles and t != channel.guild.default_role)
        ]
        lacks += [
            p
            for p in ("send_messages", "create_public_threads")
            if p not in lacks and not any(getattr(o, p) for o in own)
        ]
    if not lacks:
        return
    current = channel.overwrites_for(me)
    current.update(**{p: True for p in lacks})
    try:
        await channel.set_permissions(me, overwrite=current, reason="Group finder setup")
    except discord.Forbidden:
        role = channel.guild.self_role
        names = ", ".join(f"**{p.replace('_', ' ').title()}**" for p in lacks)
        raise _NoAccess(
            f"I'm missing permissions in {channel.mention}, and Discord won't let me add them myself.\n\n"
            f"**Edit Channel** → **Permissions** → **Advanced permissions** → add **{role.name if role else me.display_name}**, "
            f"then allow: {names}. After that, try again here."
        ) from None


_LOCK_PERMS = ("send_messages", "create_public_threads", "create_private_threads")
_SAVED_PERMS = (*_LOCK_PERMS, "send_messages_in_threads")


async def _lock(db, channel: discord.TextChannel) -> bool:
    """Stop members typing in the channel itself, remembering each role's settings for _unlock."""
    async with db.execute("SELECT lfg_lock_state FROM guild_config WHERE guild_id = ?", (channel.guild.id,)) as cur:
        row = await cur.fetchone()
    if row and row[0]:
        return False
    await _ensure_access(channel, explicit=True)

    everyone = channel.guild.default_role
    targets = {everyone} | {
        t
        for t, o in channel.overwrites.items()
        if isinstance(t, discord.Role)
        and not t.managed
        and t not in channel.guild.me.roles
        and not t.permissions.manage_messages
        and any(getattr(o, p) for p in _LOCK_PERMS)
    }
    saved = {str(t.id): {p: getattr(channel.overwrites_for(t), p) for p in _SAVED_PERMS} for t in targets}
    await _save_config(db, channel.guild.id, lfg_lock_state=json.dumps({"channel": channel.id, "roles": saved}))
    original = {t: channel.overwrites_for(t) for t in targets}
    done = []
    for t in targets:
        o = channel.overwrites_for(t)
        if t != everyone and o.send_messages:
            o.update(send_messages_in_threads=True)  # anyone who could type here can still chat in group threads
        # Roles drop back to neutral so the @everyone rule applies; a role-level deny would also hit staff
        o.update(**{p: False if t == everyone else None for p in _LOCK_PERMS})
        try:
            await channel.set_permissions(t, overwrite=o, reason="Group finder: lock typing")
        except discord.HTTPException:
            # Never leave it half locked. If undoing fails too, the saved state stays so Unlock Typing can retry.
            for d in done:
                await channel.set_permissions(d, overwrite=original[d], reason="Group finder: undo failed lock")
            await _save_config(db, channel.guild.id, lfg_lock_state=None)
            raise
        done.append(t)
    return True


async def _unlock(db, channel: discord.TextChannel) -> bool:
    async with db.execute("SELECT lfg_lock_state FROM guild_config WHERE guild_id = ?", (channel.guild.id,)) as cur:
        row = await cur.fetchone()
    if not row or not row[0]:
        return False
    state = json.loads(row[0])
    channel = channel.guild.get_channel(state["channel"]) or channel
    for role_id, perms in state["roles"].items():
        if role := channel.guild.get_role(int(role_id)):
            o = channel.overwrites_for(role)
            o.update(**perms)
            await channel.set_permissions(role, overwrite=o, reason="Group finder: unlock typing")
    await _save_config(db, channel.guild.id, lfg_lock_state=None)
    return True


class LFG(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.tick.start()

    def cog_unload(self):
        self.tick.cancel()

    async def refresh_panel(self, guild: discord.Guild, *, repost: bool = False) -> None:
        """Update the Create Group panel; repost=True moves it back to the bottom of the channel."""
        db = self.bot.db
        ch_id, msg_id, _ = await _config(db, guild.id)
        channel = guild.get_channel(ch_id) if ch_id else None
        if not channel:
            return
        async with db.execute(
            "SELECT SUM(status = 'open'), MAX(id) FROM lfg_groups WHERE guild_id = ?", (guild.id,)
        ) as cur:
            open_count, last_id = await cur.fetchone()
        last = None
        if last_id:
            async with db.execute("SELECT activity, created_at FROM lfg_groups WHERE id = ?", (last_id,)) as cur:
                last = await cur.fetchone()
        view = _panel_view(open_count or 0, last)

        if msg_id:
            old = channel.get_partial_message(msg_id)
            try:
                if not repost:
                    await old.edit(view=view)
                    return
                await old.delete()
            except discord.NotFound:
                pass
        msg = await channel.send(view=view)
        await _save_config(db, guild.id, lfg_panel_message_id=msg.id)

    async def _thread_say(self, guild: discord.Guild, g: dict, text: str, view: discord.ui.View | None = None) -> None:
        if not g["thread_id"]:
            return
        try:
            thread = guild.get_thread(g["thread_id"]) or await guild.fetch_channel(g["thread_id"])
            await thread.send(
                text, view=view, allowed_mentions=discord.AllowedMentions(users=True, roles=False, everyone=False)
            )
        except discord.HTTPException as e:
            log.warning("LFG thread message failed (group %s): %s", g["id"], e)

    async def _refresh_card(self, guild: discord.Guild, g: dict) -> None:
        channel = guild.get_channel(g["channel_id"])
        if not channel or not g["message_id"]:
            return
        names = [await _name(self.bot.db, guild, uid) for uid in await _member_ids(self.bot.db, g["id"])]
        try:
            await channel.get_partial_message(g["message_id"]).edit(
                view=_card_view(g, names), allowed_mentions=NO_PINGS
            )
        except discord.NotFound:
            await self._finish(guild, g, "closed", "The group post was deleted, so this group is closed.")
        except discord.HTTPException as e:
            log.warning("LFG card update failed (group %s): %s", g["id"], e)

    async def _refresh_board(self, guild: discord.Guild) -> None:
        if events := self.bot.get_cog("Events"):
            try:
                await events.refresh_board(guild)
            except Exception as e:
                log.warning("LFG: events board refresh failed: %s", e)

    async def _add_event(self, guild: discord.Guild, g: dict) -> None:
        starts = datetime.fromtimestamp(g["starts_at"], tz=UTC)
        if g["event_id"] or starts - _now() < CALENDAR_NOTICE:
            return
        link = f"https://discord.com/channels/{guild.id}/{g['channel_id']}/{g['message_id']}"
        try:
            event = await guild.create_scheduled_event(
                name=f"{ACTIVITIES.get(g['activity'], ('🎯',))[0]} {g['activity']} — group",
                description=(f"{g['notes']}\n\n" if g["notes"] else "") + f"Join here: {link}",
                start_time=starts,
                end_time=starts + RUN_TIME,
                entity_type=discord.EntityType.external,
                location="Looking for Group",
                privacy_level=discord.PrivacyLevel.guild_only,
            )
        except discord.HTTPException as e:
            log.warning("LFG calendar event failed (group %s): %s", g["id"], e)
            return
        g["event_id"] = event.id
        await self.bot.db.execute("UPDATE lfg_groups SET event_id = ? WHERE id = ?", (event.id, g["id"]))
        await self.bot.db.commit()
        await self._refresh_board(guild)

    async def _remove_event(self, guild: discord.Guild, g: dict) -> None:
        if not g["event_id"]:
            return
        try:
            await (await guild.fetch_scheduled_event(g["event_id"])).delete()
        except discord.NotFound:
            pass
        except discord.HTTPException as e:
            log.warning("LFG calendar removal failed (group %s): %s", g["id"], e)
        g["event_id"] = None
        await self.bot.db.execute("UPDATE lfg_groups SET event_id = NULL WHERE id = ?", (g["id"],))
        await self.bot.db.commit()
        await self._refresh_board(guild)

    async def create_group(
        self,
        interaction: discord.Interaction,
        activity: str,
        starts: datetime,
        size: int,
        min_size: int,
        notes: str,
        roles: list[int],
    ) -> None:
        db, guild, host, now = self.bot.db, interaction.guild, interaction.user, _now()
        ch_id, _, note_ch = await _config(db, guild.id)
        channel = guild.get_channel(ch_id) if ch_id else None
        if not channel:
            await interaction.followup.send(embed=error("The group finder isn't set up yet."), ephemeral=True)
            return
        async with db.execute(
            "SELECT COUNT(*) FROM lfg_groups WHERE guild_id = ? AND host_id = ? AND status = 'open'",
            (guild.id, host.id),
        ) as cur:
            if (await cur.fetchone())[0] >= MAX_HOSTED:
                await interaction.followup.send(
                    embed=error(f"You're already hosting {MAX_HOSTED} groups. Close one first."), ephemeral=True
                )
                return

        ping, skipped = [], []
        for role_id in roles:
            async with db.execute("SELECT last_at FROM lfg_pings WHERE role_id = ?", (role_id,)) as cur:
                row = await cur.fetchone()
            recent = row and now.timestamp() - row[0] < PING_COOLDOWN.total_seconds()
            role = guild.get_role(role_id)
            if role:
                (skipped if recent else ping).append(role)

        async with db.execute(
            "INSERT INTO lfg_groups (guild_id, channel_id, host_id, activity, starts_at, deadline, size, min_size, notes, roles) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                guild.id,
                channel.id,
                host.id,
                activity,
                int(starts.timestamp()),
                int(_deadline(starts, now).timestamp()),
                size,
                min_size,
                notes,
                json.dumps([r.id for r in ping]),
            ),
        ) as cur:
            group_id = cur.lastrowid
        await db.execute("INSERT INTO lfg_members (group_id, user_id) VALUES (?, ?)", (group_id, host.id))
        await db.commit()

        g = await _get_group(db, group_id)
        host_name = await _name(db, guild, host.id)
        try:
            msg = await channel.send(
                view=_card_view(g, [host_name]),
                allowed_mentions=discord.AllowedMentions(roles=ping, users=False, everyone=False),
            )
        except discord.HTTPException as e:
            await db.execute("UPDATE lfg_groups SET status = 'closed' WHERE id = ?", (group_id,))
            await db.commit()
            log.error("LFG card post failed: %s", e)
            await interaction.followup.send(embed=error(f"Couldn't post your group: {e}"), ephemeral=True)
            return
        g["message_id"] = msg.id
        await db.execute("UPDATE lfg_groups SET message_id = ? WHERE id = ?", (msg.id, group_id))
        await db.executemany(
            "INSERT INTO lfg_pings (role_id, last_at) VALUES (?, ?) ON CONFLICT(role_id) DO UPDATE SET last_at = excluded.last_at",
            [(r.id, int(now.timestamp())) for r in ping],
        )
        await db.commit()

        try:
            thread = await msg.create_thread(name=f"{activity} — {host.display_name}"[:100], auto_archive_duration=1440)
            g["thread_id"] = thread.id
            await db.execute("UPDATE lfg_groups SET thread_id = ? WHERE id = ?", (thread.id, group_id))
            await db.commit()
        except discord.HTTPException as e:
            log.warning("LFG thread creation failed (group %s): %s", group_id, e)
        await self._thread_say(
            guild,
            g,
            f"{host.mention} is hosting. Sort out worlds, gear, and roles here.\n"
            f"The group needs **{min_size}** people by <t:{g['deadline']}:t>, or it's cancelled automatically.",
            _thread_controls(group_id),
        )
        log.info("LFG group %s created: %s by %s", group_id, activity, host)
        await self.refresh_panel(guild, repost=True)

        note = guild.get_channel(note_ch) if note_ch else None
        if note:
            try:
                await note.send(
                    f"🔍 **{host_name}** is looking for a group: **{activity}**, <t:{g['starts_at']}:R> → {msg.jump_url}",
                    allowed_mentions=NO_PINGS,
                    suppress_embeds=True,
                )
            except discord.HTTPException as e:
                log.warning("LFG note failed: %s", e)

        text = f"Your **{activity}** group is up: {msg.jump_url}"
        if skipped:
            text += f"\n\n{', '.join(r.name for r in skipped)} had a ping in the last 3 hours, so I didn't ping again."
        await interaction.followup.send(embed=success(text), ephemeral=True)

    async def _sync(self, guild: discord.Guild, group_id: int, before: list[int] | None = None) -> None:
        """After any change: confirm or un-confirm the group, promote from the waitlist, and redraw the card."""
        db = self.bot.db
        g = await _get_group(db, group_id)
        if not g:
            return
        ids = await _member_ids(db, group_id)
        going = ids[: g["size"]]
        enough = len(going) >= g["min_size"]

        if before is not None:
            for uid in going:
                if uid in before[g["size"] :]:
                    await self._thread_say(guild, g, f"🎉 <@{uid}>, a spot opened up — you're in!")
            if len(going) == g["size"] and len(before) < g["size"]:
                await self._thread_say(guild, g, f"👥 The group is full! {' '.join(f'<@{u}>' for u in going)}")

        if enough != bool(g["confirmed"]):
            # Conditional update so two simultaneous joins can't both confirm (and create two events)
            async with db.execute(
                "UPDATE lfg_groups SET confirmed = ? WHERE id = ? AND confirmed = ?",
                (int(enough), group_id, g["confirmed"]),
            ) as cur:
                changed = cur.rowcount
            await db.commit()
            g["confirmed"] = int(enough)
            if changed and enough:
                await self._thread_say(guild, g, f"✅ That's enough people — it's on for <t:{g['starts_at']}:F>.")
                await self._add_event(guild, g)
            elif changed:
                await self._thread_say(
                    guild,
                    g,
                    f"⚠️ Now below the minimum — needs {g['min_size'] - len(going)} more by <t:{g['deadline']}:t>.",
                )
                await self._remove_event(guild, g)
        await self._refresh_card(guild, g)

    async def edit_group(
        self,
        interaction: discord.Interaction,
        group_id: int,
        starts: datetime,
        size: int,
        min_size: int,
        notes: str,
        same_time: bool,
    ) -> None:
        db, guild = self.bot.db, interaction.guild
        g = await _get_group(db, group_id)
        if not g:
            await interaction.followup.send(embed=error("That group has finished."), ephemeral=True)
            return
        before = await _member_ids(db, group_id)
        deadline = g["deadline"] if same_time else int(_deadline(starts, _now()).timestamp())
        await db.execute(
            "UPDATE lfg_groups SET starts_at = ?, deadline = ?, size = ?, min_size = ?, notes = ?, "
            "warned = CASE WHEN ? THEN warned ELSE 0 END, reminded = CASE WHEN ? THEN reminded ELSE 0 END WHERE id = ?",
            (int(starts.timestamp()), deadline, size, min_size, notes, same_time, same_time, group_id),
        )
        await db.commit()
        if not same_time:
            await self._thread_say(
                guild, g, f"🕗 New start time: <t:{int(starts.timestamp())}:F>. {' '.join(f'<@{u}>' for u in before)}"
            )
        # Recreate the calendar entry so it matches the new details
        had_event = bool(g["event_id"])
        await self._remove_event(guild, g)
        was_confirmed = g["confirmed"]
        # A bigger group can pull people off the waitlist; compare against the old split
        going_before = set(before[: g["size"]])
        for uid in before[:size]:
            if uid not in going_before:
                await self._thread_say(guild, g, f"🎉 <@{uid}>, a spot opened up — you're in!")
        await self._sync(guild, group_id)
        g = await _get_group(db, group_id)
        if g and was_confirmed and g["confirmed"] and (had_event or not same_time):
            await self._add_event(guild, g)
        await interaction.followup.send(embed=success("Group updated."), ephemeral=True)

    async def _finish(self, guild: discord.Guild, g: dict, status: str, message: str | None) -> None:
        """Close or cancel a group: card removed, thread kept but archived, calendar entry removed."""
        db = self.bot.db
        async with db.execute(
            "UPDATE lfg_groups SET status = ? WHERE id = ? AND status = 'open'", (status, g["id"])
        ) as cur:
            changed = cur.rowcount
        await db.commit()
        if not changed:
            return
        log.info("LFG group %s %s (%s)", g["id"], status, g["activity"])
        if message:
            await self._thread_say(guild, g, message)
        await self._remove_event(guild, g)

        channel = guild.get_channel(g["channel_id"])
        if channel and g["message_id"]:
            try:
                await channel.get_partial_message(g["message_id"]).delete()
            except discord.HTTPException:
                pass
        if g["thread_id"]:
            try:
                thread = guild.get_thread(g["thread_id"]) or await guild.fetch_channel(g["thread_id"])
                await thread.edit(archived=True)
            except discord.HTTPException:
                pass
        await self.refresh_panel(guild)

    @tasks.loop(minutes=1)
    async def tick(self):
        async with self.bot.db.execute("SELECT id, guild_id FROM lfg_groups WHERE status = 'open'") as cur:
            rows = await cur.fetchall()
        for group_id, guild_id in rows:
            guild = self.bot.get_guild(guild_id)
            if guild:
                try:
                    await self._tick_group(guild, group_id)
                except Exception:
                    log.exception("LFG tick failed for group %s", group_id)

    @tick.before_loop
    async def _before(self):
        await self.bot.wait_until_ready()

    async def _tick_group(self, guild: discord.Guild, group_id: int) -> None:
        db = self.bot.db
        g = await _get_group(db, group_id)
        if not g:
            return
        now = int(_now().timestamp())
        ids = await _member_ids(db, group_id)
        going = ids[: g["size"]]
        tags = " ".join(f"<@{u}>" for u in going)
        short = g["min_size"] - len(going)

        if not g["message_id"]:
            if now - g["created_at"] > 300:  # posting was interrupted, e.g. by a restart
                await self._finish(guild, g, "closed", None)
        elif short > 0 and now >= g["deadline"]:
            await self._finish(
                guild,
                g,
                "cancelled",
                f"❌ Cancelled — only {len(going)} of the {g['min_size']} people needed signed up. {tags}\n"
                "You can create it again for another time.",
            )
        elif now >= max(g["starts_at"], g["deadline"]) + RUN_TIME.total_seconds():
            await self._finish(guild, g, "closed", None)
        elif short > 0 and not g["warned"] and now >= g["deadline"] - 2700 and g["created_at"] < g["deadline"] - 5400:
            await db.execute("UPDATE lfg_groups SET warned = 1 WHERE id = ?", (group_id,))
            await db.commit()
            await self._thread_say(
                guild,
                g,
                f"⏰ <@{g['host_id']}>, this needs {short} more by <t:{g['deadline']}:t> or it's cancelled. "
                "You can lower the minimum with **Edit**.",
            )
        elif short <= 0 and not g["reminded"] and g["starts_at"] - 600 <= now < g["starts_at"]:
            await db.execute("UPDATE lfg_groups SET reminded = 1 WHERE id = ?", (group_id,))
            await db.commit()
            if g["created_at"] < g["starts_at"] - 900:
                await self._thread_say(guild, g, f"⏰ Starting <t:{g['starts_at']}:R>! {tags}")

    @commands.Cog.listener()
    async def on_interaction(self, interaction: discord.Interaction):
        if interaction.type != discord.InteractionType.component or not interaction.guild:
            return
        parts = (interaction.data or {}).get("custom_id", "").split(":")
        if parts[0] != "lfg" or len(parts) < 2:
            return
        db, action, user = self.bot.db, parts[1], interaction.user
        log.info("LFG button %s pressed by %s", ":".join(parts[1:]), user)

        if action == "create":
            await interaction.response.send_message(
                "**New group** — pick what you're doing, then continue to set the time and size.",
                view=CreateView(await _timezone(db, user.id)),
                ephemeral=True,
            )
            return

        g = await _get_group(db, int(parts[2]))
        if not g:
            await interaction.response.send_message(embed=error("That group has finished."), ephemeral=True)
            return
        if action == "join":
            await self._join(interaction, g)
        elif action == "leave":
            await self._leave(interaction, g)
        elif action in ("edit", "close"):
            if user.id != g["host_id"] and not await check_is_mod(interaction):
                await interaction.response.send_message(
                    embed=error("Only the host or staff can do that."), ephemeral=True
                )
            elif action == "edit":
                tz = await _timezone(db, user.id) or "UTC"
                await interaction.response.send_modal(GroupModal(g["activity"], tz, group=g))
            else:
                # Reply first: _finish archives the thread, and the click may have come from inside it
                await interaction.response.send_message(embed=success("Closing the group."), ephemeral=True)
                tags = " ".join(f"<@{u}>" for u in await _member_ids(db, g["id"]) if u != user.id)
                await self._finish(
                    guild=interaction.guild, g=g, status="closed", message=f"✖️ Closed by {user.mention}. {tags}"
                )

    async def _join(self, interaction: discord.Interaction, g: dict) -> None:
        db, user = self.bot.db, interaction.user
        await interaction.response.defer(ephemeral=True)
        before = await _member_ids(db, g["id"])
        async with db.execute(
            "INSERT OR IGNORE INTO lfg_members (group_id, user_id) VALUES (?, ?)", (g["id"], user.id)
        ) as cur:
            joined = cur.rowcount > 0
        await db.commit()
        if not joined:
            await interaction.followup.send(embed=error("You're already in this group."), ephemeral=True)
            return
        place = (await _member_ids(db, g["id"])).index(user.id) + 1
        if place > g["size"]:
            text = f"You're **#{place - g['size']}** on the waitlist. I'll ping you in the thread if a spot opens."
        else:
            text = "You're in!"
            await self._thread_say(interaction.guild, g, f"👋 {user.mention} joined.")
        if g["thread_id"]:
            text += f" Chat here: <#{g['thread_id']}>"
        await interaction.followup.send(embed=success(text), ephemeral=True)
        await self._sync(interaction.guild, g["id"], before)

    async def _leave(self, interaction: discord.Interaction, g: dict) -> None:
        db, user, guild = self.bot.db, interaction.user, interaction.guild
        await interaction.response.defer(ephemeral=True)
        before = await _member_ids(db, g["id"])
        if user.id not in before:
            await interaction.followup.send(embed=error("You're not in this group."), ephemeral=True)
            return
        await db.execute("DELETE FROM lfg_members WHERE group_id = ? AND user_id = ?", (g["id"], user.id))
        await db.commit()
        after = await _member_ids(db, g["id"])
        if not after:
            await interaction.followup.send(embed=success("You left, and the empty group was closed."), ephemeral=True)
            await self._finish(guild, g, "closed", "Everyone left, so this group is closed.")
            return
        name = await _name(db, guild, user.id)
        if user.id == g["host_id"]:
            await db.execute("UPDATE lfg_groups SET host_id = ? WHERE id = ?", (after[0], g["id"]))
            await db.commit()
            await self._thread_say(guild, g, f"🚪 {name} left. <@{after[0]}>, you're the host now.")
        elif user.id in before[: g["size"]]:
            await self._thread_say(guild, g, f"🚪 {name} left.")
        await interaction.followup.send(embed=success("You've left the group."), ephemeral=True)
        await self._sync(guild, g["id"], before)


async def setup(bot: commands.Bot):
    await bot.add_cog(LFG(bot))
