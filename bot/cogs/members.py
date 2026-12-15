"""Member tools — RSN linking, standings, points lookup, ranks due, and the inactivity report."""

import csv
import io
import logging
from datetime import UTC, datetime

import discord
from discord import app_commands
from discord.ext import commands, tasks

from bot.clan import RANKS, SPECIAL_RANKS, STAFF_RANKS
from bot.utils.checks import check_is_mod, is_mod
from bot.utils.comps import COMP_TYPES, COMP_TYPES_SQL, get_item
from bot.utils.comps import unit as comp_unit
from bot.utils.embeds import GOLD, error, success
from bot.utils.renames import apply_name_changes
from bot.utils.rsn import auto_link, get_link, get_links, member_name, rsn_key, set_link, valid_rsn

log = logging.getLogger("ggs-bot")

# Staff and hand-given ranks aren't on the time-based ladder
EXCLUDED_ROLES = {r["role_id"] for r in STAFF_RANKS + SPECIAL_RANKS}

PAGE_SIZE = 15


def _days_since(iso: str | None, now: datetime) -> int | None:
    return (now - datetime.fromisoformat(iso.replace("Z", "+00:00"))).days if iso else None


def _inactive_days(m: dict, now: datetime) -> int:
    """Days since WOM last saw the player gain anything, never longer than they've been in the group."""
    tenure = _days_since(m["createdAt"], now)
    idle = _days_since(m["player"].get("lastChangedAt"), now)
    return tenure if idle is None else min(idle, tenure)


def _ranks_due(guild: discord.Guild, memberships: list[dict], links: dict[str, int], now: datetime) -> list[dict]:
    """Linked members whose time in the clan has passed the requirement for a higher rank."""
    due = []
    for m in memberships:
        rsn = m["player"]["displayName"]
        member = guild.get_member(links.get(rsn_key(rsn), 0))
        if not member:
            continue
        role_ids = {r.id for r in member.roles}
        if role_ids & EXCLUDED_ROLES:
            continue
        tenure = _days_since(m["createdAt"], now)
        held = max((i for i, r in enumerate(RANKS) if r["role_id"] in role_ids), default=-1)
        earned = max((i for i, r in enumerate(RANKS) if r["days"] <= tenure), default=-1)
        if earned > held:
            due.append(
                {
                    "member": member,
                    "rsn": rsn,
                    "tenure": tenure,
                    "idle": _inactive_days(m, now),
                    "current": RANKS[held]["name"] if held >= 0 else "No rank",
                    "next": RANKS[earned]["name"],
                    "role_id": RANKS[earned]["role_id"],
                }
            )
    # Active members first — ranks need activity as well as time
    due.sort(key=lambda d: (d["idle"] >= 30, -d["tenure"]))
    return due


def _tenure_text(days: int) -> str:
    return f"{days} days" if days < 60 else f"{days // 30.44:.0f} months"


async def _group(bot: commands.Bot) -> dict:
    return await bot.wom.cached("group", bot.wom.get_group)


async def _find_in_wom(bot: commands.Bot, rsn: str) -> str | None:
    """Return the WOM spelling of an RSN if it's in the clan's group."""
    for m in (await _group(bot))["memberships"]:
        if rsn_key(m["player"]["displayName"]) == rsn_key(rsn):
            return m["player"]["displayName"]
    return None


class LinkRSNModal(discord.ui.Modal, title="Link RSN"):
    rsn = discord.ui.TextInput(label="Main account RSN", placeholder="e.g. Zezima", max_length=12)

    def __init__(self, default: str | None = None, target: discord.Member | None = None):
        """target is set when staff link someone else; staff links can take over an existing one."""
        super().__init__()
        self.target = target
        self.rsn.default = default

    async def on_submit(self, interaction: discord.Interaction):
        rsn = self.rsn.value.strip()
        if not valid_rsn(rsn):
            await interaction.response.send_message(embed=error("That isn't a valid RSN."), ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)

        note = ""
        try:
            in_wom = await _find_in_wom(interaction.client, rsn)
            rsn = in_wom or rsn
            if not in_wom:
                note = "\n\n⚠️ This RSN isn't in the clan's WOM group yet, so competitions won't count until it is."
        except Exception as e:
            log.warning("RSN link: WOM lookup failed: %s", e)

        member = self.target or interaction.user
        holder = await set_link(
            interaction.client.db,
            interaction.guild_id,
            member.id,
            rsn,
            "staff" if self.target else "self",
            override=self.target is not None,
        )
        if holder:
            await interaction.followup.send(
                embed=error(
                    f"**{rsn}** is already linked to **{member_name(interaction.guild, holder)}**. If that's wrong, open a support ticket."
                ),
                ephemeral=True,
            )
            return
        log.info("RSN linked: %s → %s by %s", member, rsn, interaction.user)
        who = f"**{discord.utils.escape_markdown(member.display_name)}** is" if self.target else "You're"
        await interaction.followup.send(embed=success(f"{who} now linked to **{rsn}**.{note}"), ephemeral=True)


class _LinkPromptView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=300)
        self.add_item(
            discord.ui.Button(
                label="Link RSN",
                style=discord.ButtonStyle.primary,
                emoji="🔗",
                custom_id="member:link",
            )
        )


class StaffLinkView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=180)

    @discord.ui.select(cls=discord.ui.UserSelect, placeholder="Select a member to link")
    async def pick(self, interaction: discord.Interaction, select: discord.ui.UserSelect):
        member = select.values[0]
        current = await get_link(interaction.client.db, interaction.guild_id, member.id)
        await interaction.response.send_modal(LinkRSNModal(current, member))


async def _post_to_log(bot: commands.Bot, guild: discord.Guild, message: str) -> None:
    """Post to the log channel set in /admin (the ticket transcripts channel)."""
    async with bot.db.execute("SELECT ticket_log_channel_id FROM guild_config WHERE guild_id = ?", (guild.id,)) as cur:
        row = await cur.fetchone()
    channel = guild.get_channel(row[0]) if row and row[0] else None
    if channel:
        try:
            await channel.send(embed=discord.Embed(description=message, colour=GOLD))
        except discord.HTTPException as e:
            log.error("Could not post to the log channel: %s", e)


class _SearchModal(discord.ui.Modal):
    query = discord.ui.TextInput(label="In-game or Discord name (blank shows all)", required=False, max_length=32)

    def __init__(self, view: "RanksDueView | InactiveView", title: str):
        super().__init__(title=title)
        self.view = view
        self.query.default = view.query

    async def on_submit(self, interaction: discord.Interaction):
        self.view.search(self.query.value.strip())
        await interaction.response.edit_message(embed=self.view.embed(), view=self.view)


class RanksDueView(discord.ui.View):
    """Paged, searchable list of due ranks with a multi-select and a Promote button."""

    def __init__(self, due: list[dict], unlinked: int, query: str = ""):
        super().__init__(timeout=600)
        self.due, self.unlinked, self.page = due, unlinked, 0
        self.selected: set[int] = set()
        self.query = query
        self._build()

    def search(self, query: str) -> None:
        self.query, self.page = query, 0
        self._build()

    def _shown(self) -> list[dict]:
        if not self.query:
            return self.due
        q = rsn_key(self.query)
        return [d for d in self.due if q in rsn_key(d["rsn"]) or q in rsn_key(d["member"].display_name)]

    @property
    def _pages(self) -> int:
        return max(1, -(-len(self._shown()) // PAGE_SIZE))

    def _rows(self) -> list[dict]:
        return self._shown()[self.page * PAGE_SIZE : (self.page + 1) * PAGE_SIZE]

    def _build(self) -> None:
        self.clear_items()
        self.selected &= {d["member"].id for d in self.due}
        self.page = min(self.page, self._pages - 1)
        rows = self._rows()
        if rows:
            sel = discord.ui.Select(
                placeholder="Select members to promote…",
                min_values=0,
                max_values=len(rows),
                options=[
                    discord.SelectOption(
                        label=d["rsn"],
                        value=str(d["member"].id),
                        description=f"{d['current']} → {d['next']}",
                        default=d["member"].id in self.selected,
                    )
                    for d in rows
                ],
            )
            sel.callback = self._on_select
            self.add_item(sel)
        page_ids = {d["member"].id for d in rows}
        whole_page = bool(page_ids) and page_ids <= self.selected
        search = f"“{self.query[:20]}”" if self.query else "Search"
        for label, emoji, style, cb, off in [
            (f"Promote ({len(self.selected)})", "⬆️", discord.ButtonStyle.success, self._on_promote, not self.selected),
            (
                "Clear Page" if whole_page else "Select Page",
                "☑️",
                discord.ButtonStyle.secondary,
                self._on_page,
                not rows,
            ),
            ("Previous", "◀️", discord.ButtonStyle.secondary, self._on_prev, self.page == 0),
            ("Next", "▶️", discord.ButtonStyle.secondary, self._on_next, self.page >= self._pages - 1),
            (search, "🔍", discord.ButtonStyle.primary, self._on_search, False),
        ]:
            btn = discord.ui.Button(label=label, emoji=emoji, style=style, disabled=off, row=1)
            btn.callback = cb
            self.add_item(btn)

    def embed(self) -> discord.Embed:
        lines = []
        for d in self._rows():
            tick = "✅ " if d["member"].id in self.selected else ""
            line = f"{tick}**{d['rsn']}** · {d['current']} → **{d['next']}** · {_tenure_text(d['tenure'])}"
            if d["idle"] >= 30:
                line += f" · ⚠️ idle {d['idle']}d"
            if rsn_key(d["rsn"]) not in rsn_key(d["member"].display_name):
                line += f"\n-# Discord name: {discord.utils.escape_markdown(d['member'].display_name)}"
            lines.append(line)
        embed = discord.Embed(
            title=f"⬆️ Ranks Due ({len(self.due)})" + (f" · {len(self._shown())} matching" if self.query else ""),
            description="\n".join(lines)
            or (
                f"Nobody due matches **{discord.utils.escape_markdown(self.query)}**."
                if self.query
                else "Nobody is due a rank right now."
            ),
            colour=GOLD,
        )
        embed.set_footer(
            text=(
                f"Page {self.page + 1}/{self._pages} · {len(self.selected)} selected · Time is from the WOM join date · "
                f"{self.unlinked} WOM members aren't linked to Discord, so aren't checked"
            )
        )
        return embed

    async def _on_select(self, interaction: discord.Interaction):
        page_ids = {d["member"].id for d in self._rows()}
        self.selected = (self.selected - page_ids) | {int(v) for v in interaction.data["values"]}
        self._build()
        await interaction.response.edit_message(embed=self.embed(), view=self)

    async def _on_search(self, interaction: discord.Interaction):
        await interaction.response.send_modal(_SearchModal(self, "Search Ranks Due"))

    async def _on_page(self, interaction: discord.Interaction):
        page_ids = {d["member"].id for d in self._rows()}
        self.selected = self.selected - page_ids if page_ids <= self.selected else self.selected | page_ids
        self._build()
        await interaction.response.edit_message(embed=self.embed(), view=self)

    async def _on_prev(self, interaction: discord.Interaction):
        self.page -= 1
        self._build()
        await interaction.response.edit_message(embed=self.embed(), view=self)

    async def _on_next(self, interaction: discord.Interaction):
        self.page += 1
        self._build()
        await interaction.response.edit_message(embed=self.embed(), view=self)

    async def _on_promote(self, interaction: discord.Interaction):
        if not await check_is_mod(interaction):
            await interaction.response.send_message(embed=error("Mod access required."), ephemeral=True)
            return
        if not self.selected:
            await interaction.response.send_message(embed=error("Select at least one member first."), ephemeral=True)
            return
        await interaction.response.defer()

        done, failed = await _promote(interaction, [d for d in self.due if d["member"].id in self.selected])
        self.due = [d for d in self.due if d not in done]
        self.selected -= {d["member"].id for d in done}
        self._build()
        await interaction.edit_original_response(embed=self.embed(), view=self)

        await _report_promotions(interaction, done, failed)


async def _promote(interaction: discord.Interaction, due: list[dict]) -> tuple[list[dict], list[str]]:
    done, failed = [], []
    for d in due:
        role = interaction.guild.get_role(d["role_id"])
        try:
            if not role:
                raise LookupError(f"{d['next']} role not found")
            await d["member"].add_roles(role, reason=f"Rank due — promoted by {interaction.user}")
            done.append(d)
            log.info("Promoted %s (%s) to %s by %s", d["member"], d["rsn"], d["next"], interaction.user)
        except (discord.HTTPException, LookupError) as e:
            failed.append(f"**{d['rsn']}** — {e}")
    return done, failed


async def _report_promotions(interaction: discord.Interaction, done: list[dict], failed: list[str]) -> None:
    if done:
        lines = "\n".join(f"**{d['rsn']}** → {d['next']}" for d in done)
        await interaction.followup.send(
            embed=success(f"{lines}\n\nDiscord roles updated. Remember to change their rank in-game too."),
            ephemeral=True,
        )
    if failed:
        await interaction.followup.send(embed=error("Couldn't promote:\n" + "\n".join(failed)), ephemeral=True)


class InactiveView(discord.ui.View):
    def __init__(
        self, guild: discord.Guild, memberships: list[dict], links: dict[str, int], days: int = 30, query: str = ""
    ):
        super().__init__(timeout=600)
        self.guild, self.query = guild, query
        now = datetime.now(UTC)
        self.days = days
        self.rows = sorted(
            ((_inactive_days(m, now), m, links.get(rsn_key(m["player"]["displayName"]))) for m in memberships),
            key=lambda r: -r[0],
        )
        self._sync_options()
        self.search(query)

    def _matching(self) -> list[tuple[int, dict, int | None]]:
        q = rsn_key(self.query)
        return [r for r in self.rows if r[0] >= self.days and (not q or q in self._names(r))]

    def _names(self, row: tuple[int, dict, int | None]) -> str:
        member = self.guild.get_member(row[2]) if row[2] else None
        return rsn_key(row[1]["player"]["displayName"]) + " " + (rsn_key(member.display_name) if member else "")

    def search(self, query: str) -> None:
        self.query = query
        self.find.label = f"“{query[:20]}”" if query else "Search"

    def _sync_options(self) -> None:
        self.threshold.options = [
            discord.SelectOption(label=f"{d}+ days without gains", value=str(d), default=d == self.days)
            for d in (30, 60, 90, 180)
        ]

    def embed(self) -> discord.Embed:
        rows = self._matching()
        lines = []
        for idle, m, uid in rows[:25]:
            rsn, line = m["player"]["displayName"], f"**{m['player']['displayName']}** · {idle} days"
            member = self.guild.get_member(uid) if uid else None
            if member and rsn_key(rsn) not in rsn_key(member.display_name):
                line += f" · {discord.utils.escape_markdown(member.display_name)}"
            lines.append(line)
        if len(rows) > 25:
            lines.append(f"*…and {len(rows) - 25} more — download the CSV for everyone.*")
        embed = discord.Embed(
            title=f"💤 {len(rows)} of {len(self.rows)} members inactive for {self.days}+ days"
            + (f" matching “{self.query}”" if self.query else ""),
            description="\n".join(lines)
            or ("Nobody matches that search." if self.query else "Nobody — everyone has been active."),
            colour=GOLD,
        )
        embed.set_footer(text="Based on the last XP or KC gain seen by WOM. Nobody is removed automatically.")
        return embed

    @discord.ui.select(placeholder="Inactive for…", options=[discord.SelectOption(label="30+ days")])
    async def threshold(self, interaction: discord.Interaction, select: discord.ui.Select):
        self.days = int(select.values[0])
        self._sync_options()
        await interaction.response.edit_message(embed=self.embed(), view=self)

    @discord.ui.button(label="Search", style=discord.ButtonStyle.primary, emoji="🔍", row=1)
    async def find(self, interaction: discord.Interaction, _: discord.ui.Button):
        await interaction.response.send_modal(_SearchModal(self, "Search Inactive"))

    @discord.ui.button(label="Download CSV", style=discord.ButtonStyle.secondary, emoji="📥", row=1)
    async def download(self, interaction: discord.Interaction, _: discord.ui.Button):
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(["RSN", "Discord", "Days Inactive", "Last Gain (UTC)", "Joined WOM Group (UTC)", "WOM Rank"])
        for idle, m, uid in self._matching():
            member = interaction.guild.get_member(uid) if uid else None
            writer.writerow(
                [
                    m["player"]["displayName"],
                    member.name if member else "",
                    idle,
                    (m["player"].get("lastChangedAt") or "")[:10],
                    m["createdAt"][:10],
                    m.get("role", ""),
                ]
            )
        await interaction.response.send_message(
            file=discord.File(io.BytesIO(buf.getvalue().encode()), filename=f"inactive_{self.days}d.csv"),
            ephemeral=True,
        )


class Members(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.link_sync.start()

    def cog_unload(self):
        self.link_sync.cancel()

    @tasks.loop(hours=6)
    async def link_sync(self):
        """Pick up new WOM members and nickname changes."""
        if not self.bot.wom:
            return
        try:
            memberships = (await _group(self.bot))["memberships"]
            async with self.bot.db.execute("SELECT guild_id FROM guild_config") as cur:
                guild_ids = [r[0] for r in await cur.fetchall()]
            for guild in filter(None, map(self.bot.get_guild, guild_ids)):
                await self._follow_renames(guild, memberships)
                added = await auto_link(self.bot.db, guild, memberships)
                if added:
                    log.info("Auto-linked %d member(s) to their RSN (guild=%s)", added, guild.id)
        except Exception as e:
            log.warning("RSN link sync failed: %s", e)

    async def _follow_renames(self, guild: discord.Guild, memberships: list[dict]) -> None:
        db = self.bot.db
        async with db.execute("SELECT name_change_cursor FROM guild_config WHERE guild_id = ?", (guild.id,)) as cur:
            row = await cur.fetchone()
        changes = await self.bot.wom.get_name_changes(row[0] if row else None)
        if not changes:
            return
        current = {rsn_key(m["player"]["displayName"]) for m in memberships}
        lines = await apply_name_changes(db, guild.id, changes, current)
        await db.execute(
            "UPDATE guild_config SET name_change_cursor = ? WHERE guild_id = ?",
            (max(c["resolvedAt"] or c["createdAt"] for c in changes), guild.id),
        )
        await db.commit()
        if lines:
            from bot.cogs.leaderboard import _refresh_leaderboard

            await _refresh_leaderboard(self.bot, guild)
            text = "\n".join(lines)
            if len(text) > 3500:
                text = text[:3500].rsplit("\n", 1)[0] + "\n…and more (see the bot log)"
            await _post_to_log(self.bot, guild, f"🔁 **Name changes picked up from WOM**\n{text}")

    @link_sync.before_loop
    async def _before(self):
        await self.bot.wait_until_ready()

    async def _load(self, interaction: discord.Interaction) -> tuple[list[dict], dict[str, int]] | None:
        try:
            memberships = (await _group(self.bot))["memberships"]
        except Exception as e:
            await interaction.followup.send(embed=error(f"Couldn't reach WOM: {e}"), ephemeral=True)
            return None
        await auto_link(self.bot.db, interaction.guild, memberships)
        return memberships, await get_links(self.bot.db, interaction.guild_id)

    async def show_ranks_due(self, interaction: discord.Interaction, query: str = "") -> None:
        await interaction.response.defer(ephemeral=True)
        loaded = await self._load(interaction)
        if not loaded:
            return
        memberships, links = loaded
        due = _ranks_due(interaction.guild, memberships, links, datetime.now(UTC))
        unlinked = sum(rsn_key(m["player"]["displayName"]) not in links for m in memberships)
        view = RanksDueView(due, unlinked, query)
        await interaction.followup.send(embed=view.embed(), view=view, ephemeral=True)

    async def show_inactive(self, interaction: discord.Interaction, days: int = 30, query: str = "") -> None:
        await interaction.response.defer(ephemeral=True)
        loaded = await self._load(interaction)
        if loaded:
            view = InactiveView(interaction.guild, *loaded, days=days, query=query)
            await interaction.followup.send(embed=view.embed(), view=view, ephemeral=True)

    ranks = app_commands.Group(name="ranks", description="Members due a rank")

    @ranks.command(name="due", description="List members due a rank, with search and multi-select promote")
    @app_commands.describe(search="Only show names containing this")
    @is_mod()
    async def ranks_due_cmd(self, interaction: discord.Interaction, search: str = ""):
        await self.show_ranks_due(interaction, search.strip())

    @ranks.command(name="promote", description="Promote one member who is due a rank")
    @app_commands.describe(member="Start typing a name — only members due a rank are listed")
    @is_mod()
    async def ranks_promote_cmd(self, interaction: discord.Interaction, member: str):
        await interaction.response.defer(ephemeral=True)
        try:
            due = await self._due_now(interaction.guild)
        except Exception as e:
            await interaction.followup.send(embed=error(f"Couldn't reach WOM: {e}"), ephemeral=True)
            return
        pick = next((d for d in due if str(d["member"].id) == member), None)
        if not pick:
            pick = next(
                (d for d in due if rsn_key(member) in (rsn_key(d["rsn"]), rsn_key(d["member"].display_name))), None
            )
        if not pick:
            await interaction.followup.send(
                embed=error("That member isn't due a rank. Pick a name from the list as you type."), ephemeral=True
            )
            return
        await _report_promotions(interaction, *await _promote(interaction, [pick]))

    @ranks_promote_cmd.autocomplete("member")
    async def _promote_autocomplete(self, interaction: discord.Interaction, current: str):
        try:
            due = await self._due_now(interaction.guild)
        except Exception:
            return []
        q = rsn_key(current)
        hits = [d for d in due if not q or q in rsn_key(d["rsn"]) or q in rsn_key(d["member"].display_name)]
        return [
            app_commands.Choice(name=f"{d['rsn']} · {d['current']} → {d['next']}"[:100], value=str(d["member"].id))
            for d in hits[:25]
        ]

    async def _due_now(self, guild: discord.Guild) -> list[dict]:
        memberships = (await _group(self.bot))["memberships"]
        return _ranks_due(guild, memberships, await get_links(self.bot.db, guild.id), datetime.now(UTC))

    @app_commands.command(name="inactive", description="Members with no XP or KC gains for a while")
    @app_commands.describe(days="Minimum days without gains", search="Only show names containing this")
    @app_commands.choices(days=[app_commands.Choice(name=f"{d}+ days", value=d) for d in (30, 60, 90, 180)])
    @is_mod()
    async def inactive_cmd(self, interaction: discord.Interaction, days: int = 30, search: str = ""):
        await self.show_inactive(interaction, days, search.strip())

    @commands.Cog.listener()
    async def on_interaction(self, interaction: discord.Interaction):
        if interaction.type != discord.InteractionType.component or not interaction.guild:
            return
        action = (interaction.data or {}).get("custom_id", "")
        if action == "member:link":
            rsn = await get_link(self.bot.db, interaction.guild_id, interaction.user.id)
            await interaction.response.send_modal(LinkRSNModal(rsn))
        elif action == "member:points":
            await self._show_points(interaction)
        elif action == "member:standings":
            await self._show_standings(interaction)

    async def _show_points(self, interaction: discord.Interaction) -> None:
        db = self.bot.db
        rsn = await get_link(db, interaction.guild_id, interaction.user.id)
        if not rsn:
            await interaction.response.send_message(
                embed=error("Link your RSN first so I know which points are yours."),
                view=_LinkPromptView(),
                ephemeral=True,
            )
            return

        async with db.execute(
            "SELECT rsn, event_name, placement, points, awarded_at FROM point_awards "
            "WHERE guild_id = ? ORDER BY awarded_at DESC, id DESC",
            (interaction.guild_id,),
        ) as cur:
            awards = await cur.fetchall()
        totals: dict[str, int] = {}
        for name, _, _, pts, _ in awards:
            totals[rsn_key(name)] = totals.get(rsn_key(name), 0) + pts

        key = rsn_key(rsn)
        mine = [a for a in awards if rsn_key(a[0]) == key]
        embed = discord.Embed(title=f"🏅 {rsn}", colour=GOLD)
        if not mine:
            embed.description = "No points yet — take part in a weekly competition to earn some."
        else:
            rank = 1 + sum(t > totals[key] for t in totals.values())
            wins = sum(a[2] == 1 for a in mine)
            embed.description = (
                f"**{totals[key]} points** · rank **#{rank}** of {len(totals)} · {wins} win{'s' if wins != 1 else ''}"
            )
            medals = {1: "🥇 ", 2: "🥈 ", 3: "🥉 "}
            embed.add_field(
                name="Recent",
                value="\n".join(
                    f"{medals.get(place, '')}{event} — {pts:+d} · <t:{ts}:d>" for _, event, place, pts, ts in mine[:5]
                ),
            )
        await interaction.response.send_message(embed=embed, ephemeral=True)

    async def _show_standings(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        db, wom = self.bot.db, self.bot.wom
        now = int(datetime.now(UTC).timestamp())
        async with db.execute(
            "SELECT event_type, boss_or_skill, wom_competition_id, end_time FROM events "
            f"WHERE guild_id = ? AND event_type IN ({COMP_TYPES_SQL}) AND wom_competition_id IS NOT NULL "
            "AND start_time <= ? ORDER BY end_time DESC LIMIT 5",
            (interaction.guild_id, now),
        ) as cur:
            comps = await cur.fetchall()
        comps = [c for c in comps if c[3] > now] or comps[:1]
        if not comps or not wom:
            await interaction.followup.send(embed=error("There's no competition to show yet."), ephemeral=True)
            return

        rsn = await get_link(db, interaction.guild_id, interaction.user.id)
        medals = ["🥇", "🥈", "🥉"]
        embeds = []
        for comp_type, name, wom_id, end_ts in comps:
            try:
                standings = await wom.cached(f"comp:{wom_id}", lambda i=wom_id: wom.get_competition_standings(i))
            except Exception as e:
                log.warning("Standings lookup failed for %s: %s", wom_id, e)
                embeds.append(error(f"Couldn't load **{name}** from WOM — try again in a minute."))
                continue
            unit = comp_unit(comp_type, get_item(comp_type, name))
            active = [p for p in standings if p["gained"] > 0]
            lines = [
                f"{medals[i] if i < 3 else f'`{i + 1}.`'} **{p['username']}** — {p['gained']:,} {unit}"
                for i, p in enumerate(active[:10])
            ]
            if rsn:
                me = next((p for p in standings if rsn_key(p["username"]) == rsn_key(rsn)), None)
                if not me:
                    lines.append(f"\n**You:** {rsn} isn't in this competition")
                elif me["gained"] > 0:
                    lines.append(f"\n**You:** #{me['rank']} with {me['gained']:,} {unit}")
                else:
                    lines.append("\n**You:** nothing gained yet")
            embed = discord.Embed(
                title=f"{COMP_TYPES[comp_type].icon} {name}",
                url=wom.competition_url(wom_id),
                description="\n".join(lines) or "Nobody has gained anything yet — you could be first!",
                colour=GOLD,
            )
            embed.add_field(name="Ends" if end_ts > now else "Ended", value=f"<t:{end_ts}:R>")
            embed.set_footer(
                text="WOM updates when you log out or use the WOM RuneLite plugin. Refreshes every 5 minutes."
            )
            embeds.append(embed)

        view = _LinkPromptView() if not rsn else discord.utils.MISSING
        await interaction.followup.send(embeds=embeds, view=view, ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(Members(bot))
