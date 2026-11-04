from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import discord
from discord.app_commands import Command, Group

from ..embeds import COLOR

if TYPE_CHECKING:
    from ..cogs.help import HelpCog

log = logging.getLogger(__name__)


class HelpView(discord.ui.View):
    def __init__(self, cog: HelpCog, visible: dict, *, owner_id: int) -> None:
        super().__init__(timeout=600)
        self.cog = cog
        self.visible = visible
        self.owner_id = owner_id
        self.message: discord.InteractionMessage | None = None
        self.add_item(CategorySelect(self))
        self._last_interaction: discord.Interaction | None = None

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.owner_id:
            return True
        await interaction.response.send_message("Run `/help` to get your own.", ephemeral=True)
        return False

    async def on_timeout(self) -> None:
        for item in self.children:
            item.disabled = True
        try:
            if self._last_interaction is not None:
                await self._last_interaction.edit_original_response(view=self)
            elif self.message is not None:
                await self.message.edit(view=self)
        except discord.HTTPException:
            log.exception("Could not mark timed-out help view as closed.", exc_info=True)


class CategorySelect(discord.ui.Select["HelpView"]):
    def __init__(self, view: HelpView, selected: str | None = None) -> None:
        options = [
            discord.SelectOption(label=f"/{name}", value=name, description=(top.description or "")[:100], default=name == selected)
            for name, (top, _) in view.visible.items()
        ]
        super().__init__(placeholder="Choose a category", options=options[:25])

    async def callback(self, interaction: discord.Interaction) -> None:
        view = self.view
        name = self.values[0]
        top, cmds = view.visible[name]
        # Re-check: permissions may have changed since /help was opened (e.g. editor removed).
        cmds = [c for c in cmds if await view.cog.can_use(c, interaction)]
        if not cmds:
            await interaction.response.send_message("You no longer have access to that category. "
                                                    "If you have recently changed permissions, run /help again", ephemeral=True)
            return
        view.clear_items()
        view.add_item(CategorySelect(view, selected=name))
        await interaction.response.edit_message(
            embed=category_embed(name, top, cmds, view.cog.bot.command_mentions), view=view
        )
        view._last_interaction = interaction


def overview_embed(visible: dict[str, tuple[Command | Group, list[Command]]]) -> discord.Embed:
    lines = [f"**/{name}** — {top.description}" for name, (top, _) in visible.items()]
    embed = discord.Embed(
        title="Help",
        description="Pick a category below to see its commands.\n\n" + "\n".join(lines),
        color=COLOR,
    )
    embed.set_footer(text="Does a command look different than expected? Try refreshing discord with ctrl + R (windows) and cmd + r (mac)")
    return embed


def category_embed(name: str, top: Command | Group, cmds: list[Command], mentions: dict[str, str]) -> discord.Embed:
    blocks = []
    for c in cmds:
        mention = mentions.get(c.qualified_name, f"`/{c.qualified_name}`")
        block = [f"{mention} — {c.description}"]
        for p in c.parameters:
            optional = "" if p.required else " *(optional)*"
            block.append(f"\u2003• `{p.display_name}`{optional} — {p.description}")
        blocks.append("\n".join(block))
    return discord.Embed(title=f"/{name}", description=f"{top.description}\n\n" + "\n\n".join(blocks)[:4000],
                         color=COLOR)
