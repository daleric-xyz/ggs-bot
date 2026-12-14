import logging

import discord
from discord.ext import commands

from bot.config import load_config
from bot.database import init_db, connect
from bot.integrations.wom import WOMClient
from bot.integrations.temple import TempleClient

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
log = logging.getLogger("ggs-bot")

COGS = [
    "bot.cogs.admin",
    "bot.cogs.events",
    "bot.cogs.competitions",
    "bot.cogs.polls",
    "bot.cogs.panel",
    "bot.cogs.applications",
    "bot.cogs.tickets",
    "bot.cogs.leaderboard",
    "bot.cogs.misc",
    "bot.cogs.info_panel",
    "bot.cogs.coffer",
    "bot.cogs.members",
    "bot.cogs.comp_vote",
    "bot.cogs.maintenance",
    "bot.cogs.lfg",
]


class GGSBot(commands.Bot):
    def __init__(self):
        self.config = load_config()
        intents = discord.Intents.default()
        intents.message_content = True
        intents.members = True
        intents.guild_scheduled_events = True
        super().__init__(
            command_prefix="!",
            intents=intents,
            help_command=None,
        )
        # Bot has no on_app_command_error event — the handler must be attached to the tree
        self.tree.error(self.on_app_command_error)
        self.db = None
        self.wom: WOMClient | None = None
        self.temple: TempleClient | None = None

    async def setup_hook(self):
        await init_db(self.config.database_path)
        self.db = await connect(self.config.database_path)

        # .env wins; otherwise use the group IDs set in /admin → Integrations
        async with self.db.execute("SELECT MAX(wom_group_id), MAX(temple_group_id) FROM guild_config") as cur:
            wom_id, temple_id = await cur.fetchone()
        wom_id    = self.config.wom_group_id or wom_id
        temple_id = self.config.temple_group_id or temple_id
        if wom_id:
            self.wom = WOMClient(wom_id, self.config.wom_verification_code)
        if temple_id:
            self.temple = TempleClient(temple_id)

        for cog in COGS:
            await self.load_extension(cog)
            log.info("Loaded %s", cog)

        if self.config.test_guild_id:
            guild = discord.Object(id=self.config.test_guild_id)
            self.tree.copy_global_to(guild=guild)
            await self.tree.sync(guild=guild)
            log.info("Synced commands to test guild %d", self.config.test_guild_id)
        else:
            await self.tree.sync()
            log.info("Synced global slash commands")

    async def close(self):
        if self.db:
            await self.db.close()
        if self.wom:
            await self.wom.close()
        if self.temple:
            await self.temple.close()
        await super().close()

    async def on_ready(self):
        log.info("Logged in as %s (ID: %d)", self.user, self.user.id)
        await self.change_presence(
            activity=discord.Activity(
                type=discord.ActivityType.playing,
                name="Old School RuneScape",
            )
        )

    async def on_app_command_error(
        self, interaction: discord.Interaction, error: discord.app_commands.AppCommandError
    ):
        from bot.utils.embeds import error as err_embed
        if isinstance(error, discord.app_commands.MissingPermissions):
            msg = "You need to be a Clan Mod or Admin to use this."
        elif isinstance(error, discord.app_commands.CheckFailure):
            msg = str(error)
        else:
            log.exception("Unhandled app command error", exc_info=error)
            msg = "Something went wrong. Check the logs."

        if interaction.response.is_done():
            await interaction.followup.send(embed=err_embed(msg), ephemeral=True)
        else:
            await interaction.response.send_message(embed=err_embed(msg), ephemeral=True)


def main():
    bot = GGSBot()
    bot.run(bot.config.discord_token, log_handler=None)


if __name__ == "__main__":
    main()
