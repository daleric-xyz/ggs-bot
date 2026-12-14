import discord
from discord import app_commands


async def check_is_mod(interaction: discord.Interaction) -> bool:
    """Async helper for use in View callbacks — same logic as the is_mod() decorator."""
    member = interaction.user
    if not isinstance(member, discord.Member):
        return False
    if member.id == interaction.guild.owner_id or member.guild_permissions.administrator:
        return True
    async with interaction.client.db.execute(
        "SELECT mod_role_id, admin_role_id FROM guild_config WHERE guild_id = ?",
        (interaction.guild_id,),
    ) as cur:
        row = await cur.fetchone()
    if row and ({r for r in row if r} & {r.id for r in member.roles}):
        return True
    return False


def is_mod():
    """Passes for guild owner, administrators, and users with the configured mod or admin role."""

    async def predicate(interaction: discord.Interaction) -> bool:
        member = interaction.user
        if not isinstance(member, discord.Member):
            raise app_commands.CheckFailure("This command can only be used in a server.")

        if member.id == interaction.guild.owner_id:
            return True
        if member.guild_permissions.administrator:
            return True

        async with interaction.client.db.execute(
            "SELECT mod_role_id, admin_role_id FROM guild_config WHERE guild_id = ?",
            (interaction.guild_id,),
        ) as cur:
            row = await cur.fetchone()

        if row:
            role_ids = {r for r in row if r}
            member_role_ids = {r.id for r in member.roles}
            if role_ids & member_role_ids:
                return True

        raise app_commands.MissingPermissions(["Clan Mod"])

    return app_commands.check(predicate)
