"""Clan info panel — stats, ranks, and self-assignable roles."""
import logging
from datetime import datetime, timezone

import discord
from discord import app_commands
from discord.ext import commands, tasks

from bot import clan
from bot.utils.checks import is_mod
from bot.utils.comps import COMP_TYPES_SQL
from bot.utils.embeds import GOLD, error, success

log = logging.getLogger("ggs-bot")

# ── Dynamic role select (ephemeral, per-user) ─────────────────────────────────

class _RoleSelectView(discord.ui.View):
    def __init__(self, roles: list[dict], current_ids: set[int]):
        super().__init__(timeout=120)
        self._all_ids = {r["role_id"] for r in roles}
        options = [
            discord.SelectOption(
                label=f"{r['emoji']}  {r['name']}", value=str(r["role_id"]), description=r["description"],
                default=r["role_id"] in current_ids,
            )
            for r in roles
        ]
        sel = discord.ui.Select(
            placeholder="Select all roles you want — unselecting removes them…",
            min_values=0, max_values=len(options), options=options,
        )
        sel.callback = self._on_submit
        self.add_item(sel)

    async def _on_submit(self, interaction: discord.Interaction):
        member = interaction.user
        if not isinstance(member, discord.Member):
            await interaction.response.send_message("Must be used in a server.", ephemeral=True)
            return

        selected = {int(v) for v in interaction.data["values"]}
        added, removed = [], []

        for role_id in self._all_ids:
            role = interaction.guild.get_role(role_id)
            if not role:
                continue
            has_role = role in member.roles
            if role_id in selected and not has_role:
                await member.add_roles(role, reason="Self-assigned via info panel")
                added.append(role.name)
            elif role_id not in selected and has_role:
                await member.remove_roles(role, reason="Self-removed via info panel")
                removed.append(role.name)

        parts = []
        if added:   parts.append("✅ Added: " + ", ".join(f"**{r}**" for r in added))
        if removed: parts.append("🗑️ Removed: " + ", ".join(f"**{r}**" for r in removed))
        await interaction.response.send_message(
            "\n".join(parts) if parts else "No changes made.", ephemeral=True
        )


# ── Persistent panel views ────────────────────────────────────────────────────

def _action_btn(label, style, emoji, custom_id, cb):
    b = discord.ui.Button(label=label, style=style, emoji=emoji, custom_id=custom_id)
    b.callback = cb
    return b


class RolePickerView(discord.ui.LayoutView):
    """A panel listing self-assignable roles, with one button that opens the picker."""

    def __init__(self, key: str, title: str, intro: str, button: str, emoji: str, custom_id: str):
        super().__init__(timeout=None)
        picker     = clan.ROLE_PICKERS.get(key, {})
        self.roles = picker.get("roles", [])
        note       = picker.get("note")
        lines      = "\n".join(
            f"{r['emoji']} **{r['name']}** — {r.get('panel_text', r['description'])}" for r in self.roles
        )
        self.add_item(discord.ui.Container(
            discord.ui.TextDisplay(f"## {title}\n{intro}\n\n{lines}" + (f"\n\n-# {note}" if note else "")),
            discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
            discord.ui.ActionRow(_action_btn(button, discord.ButtonStyle.primary, emoji, custom_id, self._on_click)),
            accent_colour=GOLD,
        ))

    async def _on_click(self, interaction: discord.Interaction):
        if not isinstance(interaction.user, discord.Member):
            return
        if not self.roles:
            await interaction.response.send_message(embed=error("No roles are set up here yet."), ephemeral=True)
            return
        await interaction.response.send_message(
            "Select all the roles you want. Unselecting a role you currently have will remove it.",
            view=_RoleSelectView(self.roles, {r.id for r in interaction.user.roles}),
            ephemeral=True,
        )


class InfoRolesView(RolePickerView):
    def __init__(self):
        super().__init__(
            "general", "🎭 Clan Roles",
            "Pick up roles to access special channels and get notified about events. "
            "Click the button below — your current roles will already be selected, "
            "so just adjust what you want and confirm.",
            "Get Your Roles", "🎭", "static:info:get_roles",
        )


class InfoRaiderView(RolePickerView):
    def __init__(self):
        super().__init__(
            "raider", "⚔️ Raider Roles",
            "Gain access to raid-specific channels for learners and teachers. "
            "Click the button — your current roles will already be ticked.",
            "Get Raider Roles", "⚔️", "static:info:get_raider_roles",
        )


# ── Static content builders ───────────────────────────────────────────────────

def _build_stats_view(
    member_count: int | None,
    wom_stats: dict | None,
    comp_title: str | None,
    temple_url: str | None,
) -> discord.ui.LayoutView:
    if member_count is not None:
        lines = [f"**👥 Members:** {member_count}"]
        if wom_stats:
            avg_level  = wom_stats.get("averageStats", {}).get("data", {}).get("skills", {}).get("overall", {}).get("level")
            maxed_cb   = wom_stats.get("maxedCombatCount")
            maxed_tot  = wom_stats.get("maxedTotalCount")
            if avg_level:  lines.append(f"**📊 Avg Total Level:** {avg_level:,}")
            if maxed_cb:   lines.append(f"**⚔️ Maxed Combat:** {maxed_cb}")
            if maxed_tot:  lines.append(f"**🏆 Maxed Total:** {maxed_tot}")
        body = "\n".join(lines)
    else:
        body = "*Clan stats unavailable — WOM not configured or unreachable.*"

    if comp_title:
        body += f"\n**🏆 Active Competition:** {comp_title}"

    links = []
    if temple_url:
        links.append(f"[TempleOSRS Group]({temple_url})")
    if links:
        body += "\n\n" + " · ".join(links)

    now  = datetime.now(timezone.utc)
    view = discord.ui.LayoutView(timeout=None)
    view.add_item(discord.ui.Container(
        discord.ui.TextDisplay(f"## 🛡️ {clan.FULL_NAME}\n\n{body}"),
        discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
        discord.ui.TextDisplay(f"-# Last updated {discord.utils.format_dt(now, 'R')}"),
        accent_colour=GOLD,
    ))
    return view


def _rank_lines(ranks: list[dict]) -> str:
    return "\n".join(f"{r.get('emoji', '•')} <@&{r['role_id']}> — {r['description']}" for r in ranks)


def _build_ranks_view(apply_channel_id: int | None) -> discord.ui.LayoutView:
    parts = ["## 🏅 Clan Ranks"]
    if clan.STAFF_RANKS:
        parts.append(f"**Staff**\n{_rank_lines(clan.STAFF_RANKS)}")
    if clan.RANKS or clan.SPECIAL_RANKS:
        parts.append(
            "**Member Ranks**\n"
            "*Earned through loyalty, activity, and contribution to the clan.*\n\n"
            + _rank_lines(clan.RANKS + clan.SPECIAL_RANKS)
        )
    if clan.OTHER_RANKS:
        parts.append(f"**Other**\n{_rank_lines(clan.OTHER_RANKS)}")
    parts.append(
        "**Obtaining Ranks**\n"
        "Ranks are earned through loyalty, contribution, and activity within the clan. "
        "If you feel you meet the criteria for the next rank, open a **support ticket** to request a review. "
        "Begging for ranks will not be tolerated."
    )
    if apply_channel_id:
        parts.append(f"**New to the clan?** Apply in <#{apply_channel_id}>.")

    view = discord.ui.LayoutView(timeout=None)
    view.add_item(discord.ui.Container(discord.ui.TextDisplay("\n\n".join(parts)), accent_colour=GOLD))
    return view


# ── Rules builder ────────────────────────────────────────────────────────────

def _build_rules_view() -> discord.ui.LayoutView:
    rules = "\n\n".join(f"**{i}. {r['title']}**\n{r['text']}" for i, r in enumerate(clan.RULES, 1))
    items = [discord.ui.TextDisplay(f"## 📜 Clan Rules\n\n{rules}")]
    if clan.CONSEQUENCES:
        lines = "\n".join(f"**{c['title']}** — {c['text']}" for c in clan.CONSEQUENCES)
        items += [
            discord.ui.Separator(spacing=discord.SeparatorSpacing.large),
            discord.ui.TextDisplay(f"## ⚖️ Consequences\n\n{lines}"),
        ]
    view = discord.ui.LayoutView(timeout=None)
    view.add_item(discord.ui.Container(*items, accent_colour=GOLD))
    return view


# ── Cog ───────────────────────────────────────────────────────────────────────

class InfoPanel(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        bot.add_view(InfoRolesView())
        bot.add_view(InfoRaiderView())
        self.stats_refresh.start()

    def cog_unload(self):
        self.stats_refresh.cancel()

    # ── Stats auto-refresh ────────────────────────────────────────────────────

    @tasks.loop(hours=2)
    async def stats_refresh(self):
        if self.stats_refresh.current_loop == 0:
            return
        db = self.bot.db
        async with db.execute(
            "SELECT guild_id, info_panel_channel_id, info_stats_message_id "
            "FROM guild_config WHERE info_panel_channel_id IS NOT NULL"
        ) as cur:
            rows = await cur.fetchall()
        for guild_id, channel_id, msg_id in rows:
            guild = self.bot.get_guild(guild_id)
            if guild:
                await self._refresh_stats(guild, channel_id, msg_id)

    @stats_refresh.before_loop
    async def _before(self):
        await self.bot.wait_until_ready()

    async def _refresh_stats(self, guild: discord.Guild, channel_id: int, msg_id: int | None) -> int | None:
        channel = guild.get_channel(channel_id)
        if not channel:
            return msg_id

        member_count, wom_stats, comp_title = None, None, None
        if self.bot.wom:
            try:
                group        = await self.bot.wom.get_group()
                member_count = group.get("memberCount")
                wom_stats    = await self.bot.wom.get_group_statistics()
            except Exception as e:
                log.warning("Info panel WOM fetch failed: %s", e)

        db = self.bot.db
        async with db.execute(
            f"SELECT title FROM events WHERE guild_id = ? AND event_type IN ({COMP_TYPES_SQL}) "
            "AND end_time > ? ORDER BY end_time ASC LIMIT 1",
            (guild.id, int(datetime.now(timezone.utc).timestamp())),
        ) as cur:
            row = await cur.fetchone()
        if row:
            comp_title = row[0]

        temple_url = self.bot.temple.group_url() if self.bot.temple else None
        view = _build_stats_view(member_count, wom_stats, comp_title, temple_url)

        if msg_id:
            try:
                msg = await channel.fetch_message(msg_id)
                await msg.edit(view=view)
                return msg_id
            except (discord.NotFound, discord.HTTPException):
                pass

        msg = await channel.send(view=view)
        return msg.id

    # ── Command ───────────────────────────────────────────────────────────────

    @app_commands.command(name="post_info_panel", description="Post the clan info panel to a channel")
    @app_commands.describe(channel="Channel to post in (defaults to previously configured channel)")
    @is_mod()
    async def post_info_panel(self, interaction: discord.Interaction, channel: discord.TextChannel | None = None):
        await interaction.response.defer(ephemeral=True)

        db    = self.bot.db
        guild = interaction.guild

        async with db.execute(
            "SELECT info_panel_channel_id, applications_channel_id FROM guild_config WHERE guild_id = ?",
            (guild.id,),
        ) as cur:
            row = await cur.fetchone()

        stored_channel_id = row[0] if row else None
        apply_id          = row[1] if row else None

        target = channel or (guild.get_channel(stored_channel_id) if stored_channel_id else None)
        if not target:
            await interaction.followup.send(
                embed=error("No channel specified and none previously configured."), ephemeral=True
            )
            return

        # 1 — Stats (fetched inside _refresh_stats)
        stats_msg_id = await self._refresh_stats(guild, target.id, None)

        # 2 — Ranks
        ranks_msg = await target.send(view=_build_ranks_view(apply_id))

        # 3 & 4 — General and raider role pickers (persistent), if any roles are set up
        picker_ids = []
        for picker in (InfoRolesView(), InfoRaiderView()):
            picker_ids.append((await target.send(view=picker)).id if picker.roles else None)

        await db.execute(
            """
            INSERT INTO guild_config
                (guild_id, info_panel_channel_id, info_stats_message_id,
                 info_ranks_message_id, info_roles_message_id, info_raider_message_id)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(guild_id) DO UPDATE SET
                info_panel_channel_id  = excluded.info_panel_channel_id,
                info_stats_message_id  = excluded.info_stats_message_id,
                info_ranks_message_id  = excluded.info_ranks_message_id,
                info_roles_message_id  = excluded.info_roles_message_id,
                info_raider_message_id = excluded.info_raider_message_id
            """,
            (guild.id, target.id, stats_msg_id,
             ranks_msg.id, *picker_ids),
        )
        await db.commit()

        await interaction.followup.send(
            embed=success(f"Info panel posted to {target.mention}. Stats will auto-refresh every 2 hours."),
            ephemeral=True,
        )


    @app_commands.command(name="post_rules_panel", description="Post the clan rules to a channel")
    @app_commands.describe(channel="Channel to post in (defaults to previously configured channel)")
    @is_mod()
    async def post_rules_panel(self, interaction: discord.Interaction, channel: discord.TextChannel | None = None):
        await interaction.response.defer(ephemeral=True)

        db    = self.bot.db
        guild = interaction.guild

        async with db.execute(
            "SELECT rules_panel_channel_id FROM guild_config WHERE guild_id = ?",
            (guild.id,),
        ) as cur:
            row = await cur.fetchone()

        stored = row[0] if row else None
        target = channel or (guild.get_channel(stored) if stored else None)
        if not target:
            await interaction.followup.send(
                embed=error("No channel specified and none previously configured."), ephemeral=True
            )
            return

        if not clan.RULES:
            await interaction.followup.send(embed=error("No rules are set up in `data/clan.json`."), ephemeral=True)
            return

        msg = await target.send(view=_build_rules_view())

        await db.execute(
            """
            INSERT INTO guild_config (guild_id, rules_panel_channel_id, rules_message_id)
            VALUES (?, ?, ?)
            ON CONFLICT(guild_id) DO UPDATE SET
                rules_panel_channel_id = excluded.rules_panel_channel_id,
                rules_message_id       = excluded.rules_message_id
            """,
            (guild.id, target.id, msg.id),
        )
        await db.commit()

        await interaction.followup.send(
            embed=success(f"Rules posted to {target.mention}."), ephemeral=True
        )


async def setup(bot: commands.Bot):
    await bot.add_cog(InfoPanel(bot))
