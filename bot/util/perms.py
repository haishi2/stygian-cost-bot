import discord

from typing import TYPE_CHECKING
if TYPE_CHECKING:
    from ..client import CostBot

### Helper Class for perms check

async def is_admin(interaction: discord.Interaction) -> bool:
    bot: CostBot = interaction.client  # type: ignore[assignment]
    if await bot.is_owner(interaction.user):
        return True
    if isinstance(interaction.user, discord.Member) and interaction.user.guild_permissions.manage_guild:
        return True
    return False