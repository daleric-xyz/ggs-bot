"""Miscellaneous commands — /roll and other general-purpose utilities."""
import re
import random
import logging

import discord
from discord import app_commands
from discord.ext import commands

log = logging.getLogger("ggs-bot")

_DICE_RE = re.compile(r'^(\d+)?[dD](\d+)([+-]\d+)?$')

MAX_DICE  = 100
MAX_SIDES = 1_000_000


def _parse_dice(value: str) -> tuple[int, int, int] | None:
    """Parse NdX+M notation. Returns (count, sides, modifier) or None."""
    m = _DICE_RE.match(value.strip())
    if not m:
        return None
    count    = int(m.group(1)) if m.group(1) else 1
    sides    = int(m.group(2))
    modifier = int(m.group(3)) if m.group(3) else 0
    return count, sides, modifier


class Misc(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(
        name="roll",
        description="Roll dice — plain max (e.g. 30) or D&D notation (e.g. 2d6, 1d20+5)",
    )
    @app_commands.describe(dice="Number to roll up to (e.g. 30) or dice notation (e.g. 2d6, 1d20+5, d20)")
    async def roll(self, interaction: discord.Interaction, dice: str = "20"):
        parsed = _parse_dice(dice)

        if parsed:
            count, sides, modifier = parsed

            if not (1 <= count <= MAX_DICE):
                await interaction.response.send_message(
                    f"Number of dice must be between 1 and {MAX_DICE}.", ephemeral=True
                )
                return
            if not (2 <= sides <= MAX_SIDES):
                await interaction.response.send_message(
                    f"Die sides must be between 2 and {MAX_SIDES:,}.", ephemeral=True
                )
                return

            rolls = [random.randint(1, sides) for _ in range(count)]
            total = sum(rolls) + modifier

            mod_str      = (f" + {modifier}" if modifier > 0 else f" - {abs(modifier)}") if modifier else ""
            notation     = f"{count}d{sides}" + (f"+{modifier}" if modifier > 0 else str(modifier) if modifier < 0 else "")
            rolls_display = ", ".join(str(r) for r in rolls)
            if len(rolls_display) > 60:
                rolls_display = rolls_display[:60] + "…"

            if count == 1:
                msg = f"🎲 **{interaction.user.display_name}** rolled `{notation}` → **{total}**"
            else:
                msg = f"🎲 **{interaction.user.display_name}** rolled `{notation}` → [{rolls_display}]{mod_str} = **{total}**"

        else:
            try:
                max_val = int(dice)
            except ValueError:
                await interaction.response.send_message(
                    "Invalid input. Use a number (e.g. `30`) or dice notation (e.g. `2d6`, `1d20+5`).",
                    ephemeral=True,
                )
                return

            if max_val < 2:
                await interaction.response.send_message(
                    "Maximum must be at least 2.", ephemeral=True
                )
                return
            if max_val > MAX_SIDES:
                await interaction.response.send_message(
                    f"Maximum is {MAX_SIDES:,}.", ephemeral=True
                )
                return

            result = random.randint(1, max_val)
            msg    = f"🎲 **{interaction.user.display_name}** rolled a **{result}** *(1–{max_val})*"

        await interaction.response.send_message(msg)


async def setup(bot: commands.Bot):
    await bot.add_cog(Misc(bot))
