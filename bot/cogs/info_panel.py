"""Clan info panel — stats, ranks, and self-assignable roles."""
import logging
from datetime import datetime, timezone

import discord
from discord import app_commands
from discord.ext import commands, tasks

from bot.utils.checks import is_mod
from bot.utils.comps import COMP_TYPES_SQL
from bot.utils.embeds import GOLD, error, success

log = logging.getLogger("ggs-bot")

# ── Self-assignable role definitions ──────────────────────────────────────────

_GENERAL_ROLES = [
    ("⚫  Ironman",   1225092647127875684, "You play as an Ironman account"),
    ("🎉  Events",   1225819572209193084, "Get pinged for clan events"),
    ("🏅  Leagues",  1305919248786395218, "Interested in seasonal Leagues"),
    ("🧑‍🏫  Teacher", 1225062331168325694, "Teach raids/bossing — be confident before taking this"),
]

_RAIDER_ROLES = [
    ("🧙‍♂️  ToA Support & Teachers", 1418202658765799525, "Help guide others through Tombs of Amascut"),
    ("🧙  ToA Learners",            1418202741817479314, "Learning Tombs of Amascut"),
    ("🐉  CoX Support & Teachers",  1418202229600550968, "Assist CoX learners with Chambers of Xeric"),
    ("🏹  CoX Learners",            1418202323473403925, "Learning Chambers of Xeric"),
    ("🦇  ToB Support & Teachers",  1417946290574196857, "Support learners in Theatre of Blood"),
    ("🧛  ToB Learners",            1417948226451148840, "Learning Theatre of Blood"),
    ("💀  Hard Mode ToB",           1474149885434400799, "Theatre of Blood — Hard Mode"),
]

_ALL_GENERAL_IDS = {t[1] for t in _GENERAL_ROLES}
_ALL_RAIDER_IDS  = {t[1] for t in _RAIDER_ROLES}


# ── Dynamic role select (ephemeral, per-user) ─────────────────────────────────

class _RoleSelectView(discord.ui.View):
    def __init__(self, all_ids: set[int], options_def: list[tuple], current_ids: set[int]):
        super().__init__(timeout=120)
        self._all_ids = all_ids
        options = [
            discord.SelectOption(
                label=label, value=str(rid), description=desc,
                default=rid in current_ids,
            )
            for label, rid, desc in options_def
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


class InfoRolesView(discord.ui.LayoutView):
    def __init__(self):
        super().__init__(timeout=None)
        self.add_item(discord.ui.Container(
            discord.ui.TextDisplay(
                "## 🎭 Clan Roles\n"
                "Pick up roles to access special channels and get notified about events. "
                "Click the button below — your current roles will already be selected, "
                "so just adjust what you want and confirm.\n\n"
                "⚫ **Ironman** — You play as an Ironman account\n"
                "🎉 **Events** — Get pinged for clan events and announcements\n"
                "🏅 **Leagues** — Interested in seasonal Leagues\n"
                "🧑‍🏫 **Teacher** — You can teach raids or bossing content\n\n"
                "-# Teachers are expected to help guide events when needed. "
                "Only take this if you're confident in the content."
            ),
            discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
            discord.ui.ActionRow(
                _action_btn("Get Your Roles", discord.ButtonStyle.primary, "🎭",
                            "static:info:get_roles", self._on_get_roles),
            ),
            accent_colour=GOLD,
        ))

    async def _on_get_roles(self, interaction: discord.Interaction):
        if not isinstance(interaction.user, discord.Member):
            return
        current = {r.id for r in interaction.user.roles}
        await interaction.response.send_message(
            "Select all the roles you want. Unselecting a role you currently have will remove it.",
            view=_RoleSelectView(_ALL_GENERAL_IDS, _GENERAL_ROLES, current),
            ephemeral=True,
        )


class InfoRaiderView(discord.ui.LayoutView):
    def __init__(self):
        super().__init__(timeout=None)
        self.add_item(discord.ui.Container(
            discord.ui.TextDisplay(
                "## ⚔️ Raider Roles\n"
                "Gain access to raid-specific channels for learners and teachers. "
                "Click the button — your current roles will already be ticked.\n\n"
                "🧙‍♂️ **ToA Support & Teachers** — Help guide others through Tombs of Amascut\n"
                "🧙 **ToA Learners** — Learning Tombs of Amascut\n"
                "🐉 **CoX Support & Teachers** — Assist CoX learners with Chambers of Xeric\n"
                "🏹 **CoX Learners** — Learning Chambers of Xeric\n"
                "🦇 **ToB Support & Teachers** — Support learners in Theatre of Blood\n"
                "🧛 **ToB Learners** — Learning Theatre of Blood\n"
                "💀 **Hard Mode ToB** — Theatre of Blood Hard Mode\n\n"
                "-# These roles connect raiders of all levels. "
                "Be patient, supportive, and respectful — everyone starts somewhere."
            ),
            discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
            discord.ui.ActionRow(
                _action_btn("Get Raider Roles", discord.ButtonStyle.primary, "⚔️",
                            "static:info:get_raider_roles", self._on_get_raider),
            ),
            accent_colour=GOLD,
        ))

    async def _on_get_raider(self, interaction: discord.Interaction):
        if not isinstance(interaction.user, discord.Member):
            return
        current = {r.id for r in interaction.user.roles}
        await interaction.response.send_message(
            "Select all raider roles you want. Unselecting a role you currently have will remove it.",
            view=_RoleSelectView(_ALL_RAIDER_IDS, _RAIDER_ROLES, current),
            ephemeral=True,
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
        discord.ui.TextDisplay(f"## 🛡️ Gielinor Guardians\n\n{body}"),
        discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
        discord.ui.TextDisplay(f"-# Last updated {discord.utils.format_dt(now, 'R')}"),
        accent_colour=GOLD,
    ))
    return view


def _build_ranks_view(apply_channel_id: int | None) -> discord.ui.LayoutView:
    apply_line = (
        f"\n\n**New to the clan?** Apply in <#{apply_channel_id}>."
        if apply_channel_id else ""
    )

    view = discord.ui.LayoutView(timeout=None)
    view.add_item(discord.ui.Container(
        discord.ui.TextDisplay(
            "## 🏅 Clan Ranks\n\n"

            "**Staff**\n"
            "<:quester:1275843087712780349> <@&776521890915287041> — Owner of the clan.\n"
            "<:Moderator:1240976951234002944> <@&1225120722968383608> — Administrative staff.\n"
            "<:Gamer:1275843125289418752> <@&1252196010718138429> — Moderates the Discord and clan chat.\n"
            "<:wom:1225222910281781341> <@&1392118325852766238> — Retired staff. Always welcome back!\n\n"

            "**Member Ranks**\n"
            "*Earned through loyalty, activity, and contribution to the clan.*\n\n"
            "<:Sapphire:1252185647687663660> <@&1225080666929233931> — New member of the Gielinor Guardians.\n"
            "<:Opal:1421588273922576466> <@&1421591889634791577> — 1 month. Getting settled in and showing consistency.\n"
            "<:Emerald:1252185623889055825> <@&1252195333937823796> — 3 months. Active in Discord or clan chat, engaging in events.\n"
            "<:Jade:1252185478850154557> <@&1421604477936603286> — 6 months. Regularly seen in clan chat and Discord, supporting others.\n"
            "<:Ruby:1252185585444065380> <@&1252195469791068202> — 9 months. Consistently active, participating in events.\n"
            "<:Diamond:1252185559972184124> <@&1252195619225997352> — 1 year. Noticeably active, helpful toward members.\n"
            "<:Dragonstone:1286249785388699720> <@&1286258680114843658> — 15 months. Active in clan chat and regularly attending events.\n"
            "<:Onyx:1252185533870899223> <@&1252195765728837632> — 18 months. Frequently attending and helping with events.\n"
            "<:Zenyte:1252185502480728084> <@&1225057744847900712> — 2 years. Strong presence in Discord and clan chat. Veteran rank.\n"
            "<:RedTopaz:1421588490646196294> <@&1421591724068704296> — Trusted long-term member. Reliably helps others — a step above standard member ranks.\n\n"

            "**Other**\n"
            "<:guest:1225350635352883241> <@&1228711267481419918> — Guest in clan chat.\n\n"

            "**Obtaining Ranks**\n"
            "Ranks are earned through loyalty, contribution, and activity within the clan. "
            "If you feel you meet the criteria for the next rank, open a **support ticket** to request a review. "
            "Begging for ranks will not be tolerated."
            f"{apply_line}"
        ),
        accent_colour=GOLD,
    ))
    return view


# ── Rules builder ────────────────────────────────────────────────────────────

def _build_rules_view() -> discord.ui.LayoutView:
    view = discord.ui.LayoutView(timeout=None)
    view.add_item(discord.ui.Container(
        discord.ui.TextDisplay(
            "## 📜 Clan Rules\n\n"

            "**1. Be Civil & Respectful**\n"
            "Treat everyone with respect. Harassment, hate speech, sexism, and racism "
            "will not be tolerated under any circumstances.\n\n"

            "**2. Mind Your Content**\n"
            "No sexual or offensive content. This is a clan for adults (18+), "
            "but keep it appropriate for a shared space.\n\n"

            "**3. No Scamming or Account Sharing**\n"
            "All members must be clear from RuneWatch. Any scams will be reported to Jagex. "
            "Discussion of third-party software or account sharing is strictly prohibited.\n\n"

            "**4. No Begging**\n"
            "Ranks are earned through loyalty and activity over time — they are not granted on request.\n\n"

            "**5. No Botting or Real World Trading**\n"
            "Promoting bots or RWT violates Jagex's rules and will result in an immediate ban from the clan.\n\n"

            "**6. Members Only**\n"
            "This Discord is for current or prospective clan members only.\n\n"

            "**7. Match Your Nickname to Your RSN**\n"
            "Keep your Discord nickname set to your in-game RuneScape name so staff can identify you.\n\n"

            "**8. No Friendly Fire**\n"
            "Do not target clan members in the Wilderness unless it has been agreed upon beforehand "
            "as part of a clan event.\n\n"

            "**9. Speak Up**\n"
            "Report any rule violations or concerns to staff. We rely on the community to keep "
            "this a welcoming place for everyone.\n\n"

            "**10. Split Your Drops**\n"
            "All drops in duo or group content must be split between everyone taking part, "
            "unless explicitly agreed otherwise **before** the activity begins."
        ),
        discord.ui.Separator(spacing=discord.SeparatorSpacing.large),
        discord.ui.TextDisplay(
            "## ⚖️ Consequences\n\n"
            "**1st Offence** — A formal warning regarding your conduct.\n"
            "**2nd Offence** — A second warning. Continued misconduct may result in removal from the clan.\n"
            "**3rd Offence** — Permanent ban from both the clan and Discord.\n"
            "**Serious Offences** — Staff reserve the right to immediately remove any member "
            "for severe infractions without prior warning."
        ),
        accent_colour=GOLD,
    ))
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

        # 3 — General roles (persistent)
        roles_msg = await target.send(view=InfoRolesView())

        # 4 — Raider roles (persistent)
        raider_msg = await target.send(view=InfoRaiderView())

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
             ranks_msg.id, roles_msg.id, raider_msg.id),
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
