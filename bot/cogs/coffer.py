"""Clan coffer management — donations with proof review, staff holdings, and balance tracking."""
import io
import logging

import discord
from discord import app_commands
from discord.ext import commands

from bot.utils.checks import is_mod, check_is_mod
from bot.utils.embeds import GOLD, error, success
from bot.utils.coffer import parse_amount, parse_signed_amount, format_gp
from bot.utils.containers import (
    coffer_donate_container,
    coffer_panel_container,
    coffer_review_container,
    coffer_log_container,
)

log = logging.getLogger("ggs-bot")


_SEED_HOLDERS = []
_SEED_BALANCE = 0


# ── Shared helpers ─────────────────────────────────────────────────────────────

async def _coffer_state(db, guild_id: int) -> tuple[int, int]:
    async with db.execute(
        "SELECT balance, cap FROM coffer_state WHERE guild_id = ?", (guild_id,)
    ) as cur:
        row = await cur.fetchone()
    return (row[0], row[1]) if row else (0, 50_000_000)


async def _get_or_create_holder(db, guild_id: int, member: discord.Member) -> tuple[int, str, int]:
    """Return (id, name, balance) for this member's holder record, linking or creating one as needed."""
    async with db.execute(
        "SELECT id, name, balance FROM coffer_holders WHERE guild_id = ? AND user_id = ?",
        (guild_id, member.id),
    ) as cur:
        row = await cur.fetchone()
    if row:
        return row

    async with db.execute(
        "SELECT id, name, balance FROM coffer_holders WHERE guild_id = ? AND user_id IS NULL AND LOWER(name) = LOWER(?)",
        (guild_id, member.display_name),
    ) as cur:
        row = await cur.fetchone()
    if row:
        await db.execute("UPDATE coffer_holders SET user_id = ? WHERE id = ?", (member.id, row[0]))
        await db.commit()
        return row

    async with db.execute(
        "INSERT INTO coffer_holders (guild_id, user_id, name, balance) VALUES (?, ?, ?, 0)",
        (guild_id, member.id, member.display_name),
    ) as cur:
        holder_id = cur.lastrowid
    await db.commit()
    return (holder_id, member.display_name, 0)


async def _refresh_panel(bot: commands.Bot, guild: discord.Guild) -> None:
    """Re-send the coffer management panel so it floats to the bottom of its channel."""
    db = bot.db
    async with db.execute(
        "SELECT coffer_panel_channel_id, coffer_panel_message_id FROM guild_config WHERE guild_id = ?",
        (guild.id,),
    ) as cur:
        row = await cur.fetchone()
    if not row or not row[0]:
        return

    channel_id, message_id = row
    channel = guild.get_channel(channel_id)
    if not channel:
        return

    balance, cap = await _coffer_state(db, guild.id)
    async with db.execute(
        "SELECT name, balance FROM coffer_holders WHERE guild_id = ? ORDER BY balance DESC, name",
        (guild.id,),
    ) as cur:
        holders = await cur.fetchall()

    view = coffer_panel_container(balance, cap, holders)

    if message_id:
        try:
            await (await channel.fetch_message(message_id)).delete()
        except (discord.NotFound, discord.HTTPException):
            pass

    msg = await channel.send(view=view)
    await db.execute(
        "UPDATE guild_config SET coffer_panel_message_id = ? WHERE guild_id = ?",
        (msg.id, guild.id),
    )
    await db.commit()


async def _refresh_donate_panel(bot: commands.Bot, guild: discord.Guild) -> None:
    db = bot.db
    async with db.execute(
        "SELECT coffer_donate_channel_id, coffer_donate_message_id FROM guild_config WHERE guild_id = ?",
        (guild.id,),
    ) as cur:
        row = await cur.fetchone()
    if not row or not row[0]:
        return

    channel_id, message_id = row
    channel = guild.get_channel(channel_id)
    if not channel:
        return

    balance, cap = await _coffer_state(db, guild.id)
    view = coffer_donate_container(balance, cap)

    if message_id:
        try:
            msg = await channel.fetch_message(message_id)
            await msg.edit(view=view)
            return
        except (discord.NotFound, discord.HTTPException):
            pass

    msg = await channel.send(view=view)
    await db.execute(
        "UPDATE guild_config SET coffer_donate_message_id = ? WHERE guild_id = ?",
        (msg.id, guild.id),
    )
    await db.commit()


async def _log_channel(bot: commands.Bot, guild: discord.Guild) -> discord.TextChannel | None:
    async with bot.db.execute(
        "SELECT coffer_log_channel_id FROM guild_config WHERE guild_id = ?", (guild.id,)
    ) as cur:
        row = await cur.fetchone()
    return guild.get_channel(row[0]) if row and row[0] else None


async def _notify_coffer_full(bot: commands.Bot, guild: discord.Guild) -> None:
    """Ping staff that the coffer needs emptying — once per full period."""
    db = bot.db
    async with db.execute(
        "SELECT full_notified FROM coffer_state WHERE guild_id = ?", (guild.id,)
    ) as cur:
        row = await cur.fetchone()
    if row and row[0]:
        return

    channel = await _log_channel(bot, guild)
    if channel:
        async with db.execute(
            "SELECT mod_role_id FROM guild_config WHERE guild_id = ?", (guild.id,)
        ) as cur:
            cfg = await cur.fetchone()
        mention = f"<@&{cfg[0]}>" if cfg and cfg[0] else None
        await channel.send(
            content=mention,
            embed=discord.Embed(
                description="🪣 **The coffer has hit its 50M cap** — donations are paused until "
                            "it's emptied. Use **Empty Coffer** on the coffer panel to free up space.",
                colour=discord.Colour.orange(),
            ),
        )

    await db.execute(
        "INSERT INTO coffer_state (guild_id, full_notified) VALUES (?, 1) "
        "ON CONFLICT(guild_id) DO UPDATE SET full_notified = 1",
        (guild.id,),
    )
    await db.commit()


# ── Donation flow ──────────────────────────────────────────────────────────────

class DonateModal(discord.ui.Modal, title="Donate to the Coffer"):
    rsn = discord.ui.TextInput(label="RSN", max_length=12)
    amount_input = discord.ui.TextInput(
        label="Amount Donated",
        placeholder="e.g. 5m, 500k, 2,500,000",
        max_length=20,
    )
    proof = discord.ui.Label(
        text="Proof Screenshot",
        description="A screenshot of the trade or coffer deposit",
        component=discord.ui.FileUpload(required=True, max_values=1),
    )

    async def on_submit(self, interaction: discord.Interaction):
        amount = parse_amount(self.amount_input.value)
        if amount is None:
            await interaction.response.send_message(
                embed=error("Invalid amount. Try formats like `5m`, `500k`, or `2,500,000`."), ephemeral=True
            )
            return

        await interaction.response.defer(ephemeral=True)

        db = interaction.client.db
        balance, cap = await _coffer_state(db, interaction.guild_id)
        if balance >= cap:
            await interaction.followup.send(
                embed=error("The coffer is currently full — please try again once staff have emptied it."),
                ephemeral=True,
            )
            await _notify_coffer_full(interaction.client, interaction.guild)
            return

        attachment = self.proof.component.values[0]
        proof_file = discord.File(io.BytesIO(await attachment.read()), filename=attachment.filename)

        rsn = self.rsn.value.strip()

        async with db.execute(
            """
            INSERT INTO coffer_transactions (guild_id, type, user_id, rsn, amount, status)
            VALUES (?, 'donation', ?, ?, ?, 'pending')
            """,
            (interaction.guild_id, interaction.user.id, rsn, amount),
        ) as cur:
            txn_id = cur.lastrowid
        await db.commit()

        channel = await _log_channel(interaction.client, interaction.guild)
        if channel:
            async with db.execute(
                "SELECT mod_role_id, admin_role_id FROM guild_config WHERE guild_id = ?",
                (interaction.guild_id,),
            ) as cur:
                cfg = await cur.fetchone()
            mention = " ".join(f"<@&{r}>" for r in (cfg or ()) if r) or None

            view = coffer_review_container(txn_id, interaction.user.mention, rsn, amount, proof_file.filename)
            if mention:
                await channel.send(content=mention)
            msg = await channel.send(view=view, files=[proof_file])
            await db.execute(
                "UPDATE coffer_transactions SET log_message_id = ?, proof_url = ?, proof_filename = ? WHERE id = ?",
                (msg.id, msg.attachments[0].url if msg.attachments else None, proof_file.filename, txn_id),
            )
            await db.commit()

        await interaction.followup.send(
            embed=success(f"Your donation of **{format_gp(amount)}** has been submitted for staff review. Thanks for chipping in!"),
            ephemeral=True,
        )


class _DenyReasonModal(discord.ui.Modal, title="Deny Donation"):
    reason = discord.ui.TextInput(
        label="Reason",
        style=discord.TextStyle.paragraph,
        placeholder="e.g. Screenshot doesn't show the amount clearly",
        max_length=300,
    )

    def __init__(self, txn_id: int):
        super().__init__()
        self.txn_id = txn_id

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        await interaction.client.get_cog("Coffer")._finish_deny(interaction, self.txn_id, self.reason.value.strip())


# ── Staff action modals ────────────────────────────────────────────────────────

class _WithdrawModal(discord.ui.Modal, title="Record Withdrawal"):
    amount_input = discord.ui.TextInput(label="Amount Withdrawn", placeholder="e.g. 5m, 500k")
    reason = discord.ui.TextInput(
        label="Reason", style=discord.TextStyle.paragraph, max_length=300, required=False,
        placeholder="e.g. Bought raid supplies for the giveaway",
    )

    async def on_submit(self, interaction: discord.Interaction):
        amount = parse_amount(self.amount_input.value)
        if amount is None:
            await interaction.response.send_message(embed=error("Invalid amount. Try formats like `5m` or `500k`."), ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        await interaction.client.get_cog("Coffer")._finish_withdraw(interaction, amount, self.reason.value.strip())


class _EmptyModal(discord.ui.Modal, title="Empty Coffer"):
    amount_input = discord.ui.TextInput(label="Amount Withdrawn From Coffer", placeholder="e.g. 10m, 500k")

    async def on_submit(self, interaction: discord.Interaction):
        amount = parse_amount(self.amount_input.value)
        if amount is None:
            await interaction.response.send_message(embed=error("Invalid amount. Try formats like `10m` or `500k`."), ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        await interaction.client.get_cog("Coffer")._finish_empty(interaction, amount)


class _AdjustModal(discord.ui.Modal, title="Adjust My Holdings"):
    amount_input = discord.ui.TextInput(
        label="Adjustment (+/-)",
        placeholder="e.g. +5m to add, -2.5m to remove",
    )
    reason = discord.ui.TextInput(
        label="Reason", style=discord.TextStyle.paragraph, max_length=300,
        placeholder="e.g. Reconciling against in-game bank count",
    )

    async def on_submit(self, interaction: discord.Interaction):
        amount = parse_signed_amount(self.amount_input.value)
        if amount is None:
            await interaction.response.send_message(
                embed=error("Invalid amount. Try formats like `+5m` or `-500k`."), ephemeral=True
            )
            return
        await interaction.response.defer(ephemeral=True)
        await interaction.client.get_cog("Coffer")._finish_adjust(interaction, amount, self.reason.value.strip())


class _AdjustCofferModal(discord.ui.Modal, title="Adjust Coffer Balance"):
    amount_input = discord.ui.TextInput(
        label="Adjustment (+/-)",
        placeholder="e.g. +5m if someone donated in-game, -2.5m if it doesn't match",
    )
    reason = discord.ui.TextInput(
        label="Reason", style=discord.TextStyle.paragraph, max_length=300,
        placeholder="e.g. Reconciling against an in-game deposit/withdrawal that bypassed the bot",
    )

    async def on_submit(self, interaction: discord.Interaction):
        amount = parse_signed_amount(self.amount_input.value)
        if amount is None:
            await interaction.response.send_message(
                embed=error("Invalid amount. Try formats like `+5m` or `-500k`."), ephemeral=True
            )
            return
        await interaction.response.defer(ephemeral=True)
        await interaction.client.get_cog("Coffer")._finish_adjust_coffer(interaction, amount, self.reason.value.strip())


# ── Cog ────────────────────────────────────────────────────────────────────────

class Coffer(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def cog_load(self):
        async with self.bot.db.execute("SELECT guild_id FROM guild_config") as cur:
            guild_ids = [r[0] for r in await cur.fetchall()]
        for guild_id in guild_ids:
            await self._seed(guild_id)

    async def _seed(self, guild_id: int) -> None:
        db = self.bot.db
        await db.execute(
            "INSERT OR IGNORE INTO coffer_state (guild_id, balance, cap) VALUES (?, ?, 50000000)",
            (guild_id, _SEED_BALANCE),
        )
        for name, balance in _SEED_HOLDERS:
            await db.execute(
                "INSERT OR IGNORE INTO coffer_holders (guild_id, name, balance) VALUES (?, ?, ?)",
                (guild_id, name, balance),
            )
        await db.commit()

    # ── Slash commands ────────────────────────────────────────────────────────

    @app_commands.command(name="post_coffer_donate_panel", description="Post the coffer donation panel to a channel")
    @is_mod()
    async def post_donate_panel(self, interaction: discord.Interaction, channel: discord.TextChannel | None = None):
        await self._post_panel(
            interaction, channel,
            channel_col="coffer_donate_channel_id", message_col="coffer_donate_message_id",
            refresh=_refresh_donate_panel, label="Donation panel",
        )

    @app_commands.command(name="post_coffer_panel", description="Post the coffer management panel to a channel")
    @is_mod()
    async def post_panel(self, interaction: discord.Interaction, channel: discord.TextChannel | None = None):
        await self._post_panel(
            interaction, channel,
            channel_col="coffer_panel_channel_id", message_col="coffer_panel_message_id",
            refresh=_refresh_panel, label="Coffer management panel",
        )

    async def _post_panel(self, interaction, channel, *, channel_col, message_col, refresh, label):
        db = interaction.client.db
        target = channel or interaction.channel
        await db.execute(
            f"""
            INSERT INTO guild_config (guild_id, {channel_col}, {message_col})
            VALUES (?, ?, NULL)
            ON CONFLICT(guild_id) DO UPDATE SET {channel_col} = excluded.{channel_col}, {message_col} = NULL
            """,
            (interaction.guild_id, target.id),
        )
        await db.commit()
        await interaction.response.defer(ephemeral=True)
        await refresh(interaction.client, interaction.guild)
        await interaction.followup.send(embed=success(f"{label} posted to {target.mention}."), ephemeral=True)

    # ── Component routing ─────────────────────────────────────────────────────

    @commands.Cog.listener()
    async def on_interaction(self, interaction: discord.Interaction):
        if interaction.type != discord.InteractionType.component:
            return
        custom_id = (interaction.data or {}).get("custom_id", "")
        if not custom_id.startswith("coffer:"):
            return

        parts = custom_id.split(":")
        action = parts[1]

        if action == "donate":
            await interaction.response.send_modal(DonateModal())
        elif action == "withdraw":
            if await self._require_mod(interaction):
                await interaction.response.send_modal(_WithdrawModal())
        elif action == "empty":
            if await self._require_mod(interaction):
                await interaction.response.send_modal(_EmptyModal())
        elif action == "adjust":
            if await self._require_mod(interaction):
                await interaction.response.send_modal(_AdjustModal())
        elif action == "adjust_coffer":
            if await self._require_mod(interaction):
                await interaction.response.send_modal(_AdjustCofferModal())
        elif action == "approve" and len(parts) == 3:
            await self._handle_approve(interaction, int(parts[2]))
        elif action == "deny" and len(parts) == 3:
            await self._handle_deny(interaction, int(parts[2]))

    async def _require_mod(self, interaction: discord.Interaction) -> bool:
        if await check_is_mod(interaction):
            return True
        await interaction.response.send_message(
            embed=error("Only mods/admins can manage the coffer."), ephemeral=True
        )
        return False

    # ── Donation review ───────────────────────────────────────────────────────

    async def _fetch_pending(self, db, guild_id: int, txn_id: int):
        async with db.execute(
            "SELECT id, user_id, rsn, amount, status, log_message_id, proof_filename FROM coffer_transactions "
            "WHERE id = ? AND guild_id = ? AND type = 'donation'",
            (txn_id, guild_id),
        ) as cur:
            return await cur.fetchone()

    async def _handle_approve(self, interaction: discord.Interaction, txn_id: int):
        if not await self._require_mod(interaction):
            return
        db = interaction.client.db
        row = await self._fetch_pending(db, interaction.guild_id, txn_id)
        if not row:
            await interaction.response.send_message(embed=error("Donation request not found."), ephemeral=True)
            return
        _, user_id, rsn, amount, status, log_message_id, proof_filename = row
        if status != "pending":
            await interaction.response.send_message(embed=error("This donation has already been reviewed."), ephemeral=True)
            return

        balance, cap = await _coffer_state(db, interaction.guild_id)
        if balance + amount > cap:
            await interaction.response.send_message(
                embed=error(
                    f"Approving this would push the coffer to {format_gp(balance + amount)}, over the {format_gp(cap)} cap. "
                    "Empty the coffer first — this request will stay pending."
                ),
                ephemeral=True,
            )
            await _notify_coffer_full(interaction.client, interaction.guild)
            return

        await interaction.response.defer()

        await db.execute(
            "UPDATE coffer_transactions SET status = 'approved', handled_by = ?, handled_at = unixepoch() WHERE id = ?",
            (interaction.user.id, txn_id),
        )
        await db.execute(
            "INSERT INTO coffer_state (guild_id, balance) VALUES (?, ?) "
            "ON CONFLICT(guild_id) DO UPDATE SET balance = balance + ?",
            (interaction.guild_id, balance + amount, amount),
        )
        await db.commit()

        donor = interaction.guild.get_member(user_id)
        donor_name = donor.mention if donor else f"<@{user_id}>"
        view = coffer_review_container(
            txn_id, donor_name, rsn, amount, proof_filename,
            status="approved", handled_by=interaction.user.mention,
        )
        await self._edit_review_message(interaction, log_message_id, view)

        if donor:
            try:
                await donor.send(embed=success(f"Your donation of **{format_gp(amount)}** to the coffer has been approved. Thanks for the support! 🎉"))
            except discord.Forbidden:
                pass

        await _refresh_donate_panel(interaction.client, interaction.guild)
        await _refresh_panel(interaction.client, interaction.guild)
        log.info("Coffer donation #%s approved (%s) by %s", txn_id, format_gp(amount), interaction.user)

    async def _handle_deny(self, interaction: discord.Interaction, txn_id: int):
        if not await self._require_mod(interaction):
            return
        db = interaction.client.db
        row = await self._fetch_pending(db, interaction.guild_id, txn_id)
        if not row:
            await interaction.response.send_message(embed=error("Donation request not found."), ephemeral=True)
            return
        if row[4] != "pending":
            await interaction.response.send_message(embed=error("This donation has already been reviewed."), ephemeral=True)
            return
        await interaction.response.send_modal(_DenyReasonModal(txn_id))

    async def _finish_deny(self, interaction: discord.Interaction, txn_id: int, reason: str):
        db = interaction.client.db
        row = await self._fetch_pending(db, interaction.guild_id, txn_id)
        if not row or row[4] != "pending":
            await interaction.followup.send(embed=error("This donation has already been reviewed."), ephemeral=True)
            return
        _, user_id, rsn, amount, _, log_message_id, proof_filename = row

        await db.execute(
            "UPDATE coffer_transactions SET status = 'denied', reason = ?, handled_by = ?, handled_at = unixepoch() WHERE id = ?",
            (reason, interaction.user.id, txn_id),
        )
        await db.commit()

        donor = interaction.guild.get_member(user_id)
        donor_name = donor.mention if donor else f"<@{user_id}>"
        view = coffer_review_container(
            txn_id, donor_name, rsn, amount, proof_filename,
            status="denied", handled_by=interaction.user.mention, reason=reason,
        )
        await self._edit_review_message(interaction, log_message_id, view)

        if donor:
            try:
                await donor.send(embed=discord.Embed(
                    title="❌ Donation Denied",
                    description=f"Your donation of **{format_gp(amount)}** wasn't approved.\n\n**Reason:** {reason}\n\nFeel free to resubmit with corrected proof.",
                    colour=discord.Colour.red(),
                ))
            except discord.Forbidden:
                pass

        await interaction.followup.send(embed=success("Donation denied and donor notified."), ephemeral=True)
        log.info("Coffer donation #%s denied by %s: %s", txn_id, interaction.user, reason)

    async def _edit_review_message(self, interaction: discord.Interaction, message_id: int | None, view) -> None:
        """Edit the original review message in place, preserving its attachment."""
        if not message_id:
            return
        channel = await _log_channel(interaction.client, interaction.guild)
        if not channel:
            return
        try:
            msg = await channel.fetch_message(message_id)
        except (discord.NotFound, discord.HTTPException):
            return
        try:
            await msg.edit(view=view, attachments=msg.attachments)
        except discord.HTTPException:
            await msg.edit(view=view)

    # ── Staff action handlers ─────────────────────────────────────────────────

    async def _finish_withdraw(self, interaction: discord.Interaction, amount: int, reason: str):
        db = interaction.client.db
        holder_id, name, balance = await _get_or_create_holder(db, interaction.guild_id, interaction.user)
        new_balance = balance - amount
        await db.execute("UPDATE coffer_holders SET balance = ? WHERE id = ?", (new_balance, holder_id))
        await db.execute(
            "INSERT INTO coffer_transactions (guild_id, type, user_id, amount, status, reason, handled_by, handled_at) "
            "VALUES (?, 'withdrawal', ?, ?, 'logged', ?, ?, unixepoch())",
            (interaction.guild_id, interaction.user.id, amount, reason or None, interaction.user.id),
        )
        await db.commit()

        lines = [f"**Holder** {name}", f"**Amount** {format_gp(amount)}", f"**New Balance** {format_gp(new_balance)}"]
        if reason:
            lines.append(f"**Reason** {reason}")
        await self._post_log(interaction, "📤 Withdrawal Recorded", lines)

        await interaction.followup.send(
            embed=success(f"Logged a withdrawal of **{format_gp(amount)}**. Your holdings are now **{format_gp(new_balance)}**."),
            ephemeral=True,
        )
        await _refresh_panel(interaction.client, interaction.guild)

    async def _finish_empty(self, interaction: discord.Interaction, amount: int):
        db = interaction.client.db
        balance, cap = await _coffer_state(db, interaction.guild_id)
        if amount > balance:
            await interaction.followup.send(
                embed=error(f"You can't empty more than what's in the coffer ({format_gp(balance)})."), ephemeral=True
            )
            return

        holder_id, name, holder_balance = await _get_or_create_holder(db, interaction.guild_id, interaction.user)
        new_coffer_balance = balance - amount
        new_holder_balance = holder_balance + amount

        await db.execute(
            "UPDATE coffer_state SET balance = ?, full_notified = 0 WHERE guild_id = ?",
            (new_coffer_balance, interaction.guild_id),
        )
        await db.execute("UPDATE coffer_holders SET balance = ? WHERE id = ?", (new_holder_balance, holder_id))
        await db.execute(
            "INSERT INTO coffer_transactions (guild_id, type, user_id, amount, status, handled_by, handled_at) "
            "VALUES (?, 'empty', ?, ?, 'logged', ?, unixepoch())",
            (interaction.guild_id, interaction.user.id, amount, interaction.user.id),
        )
        await db.commit()

        lines = [
            f"**Emptied by** {name}",
            f"**Amount** {format_gp(amount)}",
            f"**Coffer Balance Now** {format_gp(new_coffer_balance)} / {format_gp(cap)}",
            f"**{name}'s Holdings Now** {format_gp(new_holder_balance)}",
        ]
        await self._post_log(interaction, "🪣 Coffer Emptied", lines)

        await interaction.followup.send(
            embed=success(f"Moved **{format_gp(amount)}** from the coffer into your holdings. Coffer is now **{format_gp(new_coffer_balance)} / {format_gp(cap)}**."),
            ephemeral=True,
        )
        await _refresh_panel(interaction.client, interaction.guild)
        await _refresh_donate_panel(interaction.client, interaction.guild)

    async def _finish_adjust(self, interaction: discord.Interaction, amount: int, reason: str):
        db = interaction.client.db
        holder_id, name, balance = await _get_or_create_holder(db, interaction.guild_id, interaction.user)
        new_balance = balance + amount
        await db.execute("UPDATE coffer_holders SET balance = ? WHERE id = ?", (new_balance, holder_id))
        await db.execute(
            "INSERT INTO coffer_transactions (guild_id, type, user_id, amount, status, reason, handled_by, handled_at) "
            "VALUES (?, 'adjustment', ?, ?, 'logged', ?, ?, unixepoch())",
            (interaction.guild_id, interaction.user.id, amount, reason, interaction.user.id),
        )
        await db.commit()

        sign = "+" if amount > 0 else "-"
        lines = [
            f"**Holder** {name}",
            f"**Adjustment** {sign}{format_gp(abs(amount))}",
            f"**New Balance** {format_gp(new_balance)}",
            f"**Reason** {reason}",
        ]
        await self._post_log(interaction, "✏️ Holdings Adjusted", lines)

        await interaction.followup.send(
            embed=success(f"Adjusted your holdings by **{sign}{format_gp(abs(amount))}**. New balance: **{format_gp(new_balance)}**."),
            ephemeral=True,
        )
        await _refresh_panel(interaction.client, interaction.guild)

    async def _finish_adjust_coffer(self, interaction: discord.Interaction, amount: int, reason: str):
        db = interaction.client.db
        balance, cap = await _coffer_state(db, interaction.guild_id)
        new_balance = max(0, min(cap, balance + amount))

        await db.execute(
            "INSERT INTO coffer_state (guild_id, balance) VALUES (?, ?) "
            "ON CONFLICT(guild_id) DO UPDATE SET balance = ?, full_notified = CASE WHEN ? < cap THEN 0 ELSE full_notified END",
            (interaction.guild_id, new_balance, new_balance, new_balance),
        )
        await db.execute(
            "INSERT INTO coffer_transactions (guild_id, type, user_id, amount, status, reason, handled_by, handled_at) "
            "VALUES (?, 'coffer_adjustment', ?, ?, 'logged', ?, ?, unixepoch())",
            (interaction.guild_id, interaction.user.id, amount, reason, interaction.user.id),
        )
        await db.commit()

        sign = "+" if amount > 0 else "-"
        lines = [
            f"**Adjusted by** {interaction.user.mention}",
            f"**Adjustment** {sign}{format_gp(abs(amount))}",
            f"**New Coffer Balance** {format_gp(new_balance)} / {format_gp(cap)}",
            f"**Reason** {reason}",
        ]
        await self._post_log(interaction, "🛠️ Coffer Balance Adjusted", lines)

        await interaction.followup.send(
            embed=success(f"Adjusted the coffer balance by **{sign}{format_gp(abs(amount))}**. New balance: **{format_gp(new_balance)} / {format_gp(cap)}**."),
            ephemeral=True,
        )
        await _refresh_panel(interaction.client, interaction.guild)
        await _refresh_donate_panel(interaction.client, interaction.guild)
        if new_balance >= cap:
            await _notify_coffer_full(interaction.client, interaction.guild)

    async def _post_log(self, interaction: discord.Interaction, heading: str, lines: list[str]) -> None:
        channel = await _log_channel(interaction.client, interaction.guild)
        if channel:
            await channel.send(view=coffer_log_container(heading, lines, interaction.user.mention))


async def setup(bot: commands.Bot):
    await bot.add_cog(Coffer(bot))
