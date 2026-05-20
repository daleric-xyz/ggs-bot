"""Admin panel — configure channels, roles, and integration settings."""
import discord
from discord import app_commands
from discord.ext import commands

from bot.utils.checks import is_mod
from bot.utils.embeds import GOLD, error, success


class AdminChannelModal(discord.ui.Modal, title="Configure Channels"):
    events_channel = discord.ui.TextInput(
        label="Events Announcements Channel ID",
        placeholder="Where new event announcements are posted",
        required=False,
    )
    board_channel = discord.ui.TextInput(
        label="Events Board Channel ID",
        placeholder="Where the 30-day pinned events board lives",
        required=False,
    )
    reminders_channel = discord.ui.TextInput(
        label="Reminders Channel ID",
        placeholder="Where 24h/1h/10m reminders are posted",
        required=False,
    )

    async def on_submit(self, interaction: discord.Interaction):
        updates = {}
        if self.events_channel.value.strip():
            updates["events_channel_id"] = int(self.events_channel.value.strip())
        if self.board_channel.value.strip():
            updates["events_board_channel_id"] = int(self.board_channel.value.strip())
            updates["events_board_message_id"]  = None
        if self.reminders_channel.value.strip():
            updates["reminders_channel_id"] = int(self.reminders_channel.value.strip())

        if not updates:
            await interaction.response.send_message(embed=error("No values provided."), ephemeral=True)
            return

        await _upsert_config(interaction, updates)

        if "events_board_channel_id" in updates:
            await interaction.response.send_message(
                embed=success("Channels updated. The events board will post shortly."), ephemeral=True
            )
            guild = interaction.guild
            await interaction.client.get_cog("Events").refresh_board(guild)
        else:
            await interaction.response.send_message(embed=success("Channels updated."), ephemeral=True)


class AdminRoleModal(discord.ui.Modal, title="Configure Mod Roles"):
    mod_role = discord.ui.TextInput(
        label="Mod Role ID",
        placeholder="Right-click role → Copy ID",
        required=False,
    )
    admin_role = discord.ui.TextInput(
        label="Admin Role ID",
        placeholder="Right-click role → Copy ID",
        required=False,
    )

    async def on_submit(self, interaction: discord.Interaction):
        updates = {}
        if self.mod_role.value.strip():
            updates["mod_role_id"] = int(self.mod_role.value.strip())
        if self.admin_role.value.strip():
            updates["admin_role_id"] = int(self.admin_role.value.strip())

        if not updates:
            await interaction.response.send_message(embed=error("No values provided."), ephemeral=True)
            return

        await _upsert_config(interaction, updates)
        await interaction.response.send_message(embed=success("Roles updated."), ephemeral=True)


class AdminIntegrationsModal(discord.ui.Modal, title="Configure Integrations"):
    wom_group_id  = discord.ui.TextInput(label="WOM Group ID",          required=False)
    temple_id     = discord.ui.TextInput(label="TempleOSRS Group ID",   required=False)

    async def on_submit(self, interaction: discord.Interaction):
        updates = {}
        if self.wom_group_id.value.strip():
            updates["wom_group_id"]     = int(self.wom_group_id.value.strip())
        if self.temple_id.value.strip():
            updates["temple_group_id"]  = int(self.temple_id.value.strip())

        if not updates:
            await interaction.response.send_message(embed=error("No values provided."), ephemeral=True)
            return

        await _upsert_config(interaction, updates)
        await interaction.response.send_message(embed=success("Integrations updated."), ephemeral=True)


class PostPanelModal(discord.ui.Modal, title="Post Control Panel"):
    channel_id = discord.ui.TextInput(
        label="Channel ID",
        placeholder="Right-click the channel → Copy ID",
    )

    async def on_submit(self, interaction: discord.Interaction):
        try:
            channel = interaction.guild.get_channel(int(self.channel_id.value.strip()))
        except ValueError:
            channel = None

        if not channel or not isinstance(channel, discord.TextChannel):
            await interaction.response.send_message(
                embed=error("Channel not found. Make sure you copied the Channel ID (not the name)."),
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True)
        await interaction.client.get_cog("Panel").post_panels(channel)
        await interaction.followup.send(
            embed=success(f"Control panel posted to {channel.mention}."), ephemeral=True
        )


class AdminPanel(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=120)

    @discord.ui.button(label="Channels", style=discord.ButtonStyle.primary, emoji="📢")
    async def channels(self, interaction: discord.Interaction, _: discord.ui.Button):
        await interaction.response.send_modal(AdminChannelModal())

    @discord.ui.button(label="Roles", style=discord.ButtonStyle.primary, emoji="🛡️")
    async def roles(self, interaction: discord.Interaction, _: discord.ui.Button):
        await interaction.response.send_modal(AdminRoleModal())

    @discord.ui.button(label="Integrations", style=discord.ButtonStyle.primary, emoji="🔗")
    async def integrations(self, interaction: discord.Interaction, _: discord.ui.Button):
        await interaction.response.send_modal(AdminIntegrationsModal())

    @discord.ui.button(label="Post Control Panel", style=discord.ButtonStyle.success, emoji="📌")
    async def post_panel(self, interaction: discord.Interaction, _: discord.ui.Button):
        await interaction.response.send_modal(PostPanelModal())

    @discord.ui.button(label="View Config", style=discord.ButtonStyle.secondary, emoji="📋", row=1)
    async def view_config(self, interaction: discord.Interaction, _: discord.ui.Button):
        async with interaction.client.db.execute(
            "SELECT * FROM guild_config WHERE guild_id = ?", (interaction.guild_id,)
        ) as cur:
            row  = await cur.fetchone()
            cols = [d[0] for d in cur.description] if cur.description else []

        embed = discord.Embed(title="⚙️ Current Config", colour=GOLD)
        if row:
            skip = {"guild_id", "events_board_message_id"}
            for k, v in zip(cols, row):
                if k in skip:
                    continue
                embed.add_field(
                    name=k.replace("_", " ").title(),
                    value=str(v) if v is not None else "—",
                    inline=True,
                )
        else:
            embed.description = "No config set yet. Use the buttons above to configure."
        await interaction.response.send_message(embed=embed, ephemeral=True)


class Admin(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="admin", description="Open the clan bot admin panel")
    @is_mod()
    async def admin(self, interaction: discord.Interaction):
        embed = discord.Embed(
            title="⚙️ Admin Panel",
            description="Configure the bot for this server.",
            colour=GOLD,
        )
        await interaction.response.send_message(embed=embed, view=AdminPanel(), ephemeral=True)


async def _upsert_config(interaction: discord.Interaction, updates: dict) -> None:
    db   = interaction.client.db
    cols = ", ".join(updates.keys())
    placeholders = ", ".join("?" for _ in updates)
    on_conflict  = ", ".join(f"{k} = excluded.{k}" for k in updates)
    await db.execute(
        f"""
        INSERT INTO guild_config (guild_id, {cols})
        VALUES (?, {placeholders})
        ON CONFLICT(guild_id) DO UPDATE SET {on_conflict}
        """,
        (interaction.guild_id, *updates.values()),
    )
    await db.commit()


async def setup(bot: commands.Bot):
    await bot.add_cog(Admin(bot))
