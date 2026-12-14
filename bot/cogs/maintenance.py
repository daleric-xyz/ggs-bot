"""Background upkeep — nightly database backups."""

import logging
from datetime import UTC
from datetime import time as dt_time

from discord.ext import commands, tasks

from bot.utils.backup import create_backup

log = logging.getLogger("ggs-bot")


class Maintenance(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.nightly_backup.start()

    def cog_unload(self):
        self.nightly_backup.cancel()

    @tasks.loop(time=dt_time(4, 0, tzinfo=UTC))
    async def nightly_backup(self):
        try:
            path = await create_backup(self.bot.config.database_path)
            log.info("Nightly backup written: %s (%d KB)", path, path.stat().st_size // 1024)
        except Exception:
            log.exception("Nightly backup failed")


async def setup(bot: commands.Bot):
    await bot.add_cog(Maintenance(bot))
