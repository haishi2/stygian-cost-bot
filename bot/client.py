from __future__ import annotations

import logging

import discord
from discord import app_commands
from discord.ext import commands

from .config import DATA_DIR, Settings
from .costs import BuildInput, CharacterCost, CostRules, calculate_team
from .emojis import EmojiRegistry
from .enka_service import EnkaService
from .gamedata import GameData
from .storage import EditorStore, ExceptionStore, load_rules, seed_file

log = logging.getLogger(__name__)

EXTENSIONS = ("bot.cogs.cost", "bot.cogs.admin")
STATUS = discord.Status.online
ACTIVITY = discord.CustomActivity(name="🐳")


class CostBot(commands.Bot):
    gamedata: GameData

    def __init__(self, settings: Settings) -> None:
        intents = discord.Intents.none()
        intents.guilds = True
        super().__init__(
            command_prefix=commands.when_mentioned,
            intents=intents,
            owner_ids=set(settings.owner_ids) or None,
            allowed_mentions=discord.AllowedMentions.none(),
        )
        self.settings = settings
        self.rules: CostRules = load_rules(settings.rules_path)
        seed_file(settings.exceptions_path, DATA_DIR / "exceptions.json")
        seed_file(settings.editors_path, DATA_DIR / "editors.json")
        self.exceptions = ExceptionStore(settings.exceptions_path)
        self.editors = EditorStore(settings.editors_path)
        self.icons = EmojiRegistry()
        self.enka = EnkaService(user_agent=settings.enka_user_agent, redis_url=settings.redis_url)

    async def setup_hook(self) -> None:
        # The one Ambr call per start-up; everything else reads from memory.
        self.gamedata = await GameData.load(include_beta=self.settings.include_beta)
        await self.enka.start()

        for ext in EXTENSIONS:
            await self.load_extension(ext)
        self.tree.on_error = self.on_app_command_error

        if self.settings.dev_guild_id:
            guild = discord.Object(id=self.settings.dev_guild_id)
            self.tree.copy_global_to(guild=guild)
            synced = await self.tree.sync(guild=guild)
        else:
            synced = await self.tree.sync()
        log.info("Synced %d application commands", len(synced))

        if self.settings.sync_emojis:
            self.loop.create_task(self.icons.sync(self, self.gamedata))
        else:
            self.icons.ready.set()

    async def close(self) -> None:
        try:
            await self.enka.close()
        finally:
            await super().close()

    async def on_ready(self) -> None:
        log.info("Logged in as %s (%s)", self.user, getattr(self.user, "id", "?"))

        await self.change_presence(status=STATUS, activity=ACTIVITY)

    def reload_files(self) -> None:
        rules = load_rules(self.settings.rules_path)
        self.exceptions.reload()
        self.editors.reload()
        self.rules = rules

    def calculate(self, builds: list[BuildInput], guild_id: int | None) -> list[CharacterCost]:
        return calculate_team(builds, self.rules, self.exceptions.exception_set(guild_id))

    async def can_edit_exceptions(self, interaction: discord.Interaction) -> bool:
        """Bot owner, server admins (Manage Server) and editors chosen by those admins."""
        user = interaction.user
        if await self.is_owner(user):
            return True
        if interaction.guild is None or not isinstance(user, discord.Member):
            return False
        if user.guild_permissions.manage_guild:
            return True
        return self.editors.is_editor(interaction.guild.id, user.id)

    async def on_app_command_error(
        self, interaction: discord.Interaction, error: app_commands.AppCommandError
    ) -> None:
        from .embeds import error_embed

        if isinstance(error, app_commands.CheckFailure):
            message = str(error) or "You don't have permission to use this command."
        else:
            log.exception("Unhandled error in /%s", getattr(interaction.command, "qualified_name", "?"), exc_info=error)
            message = "An unexpected error occurred. It has been logged."
        embed = error_embed(message)
        if interaction.response.is_done():
            await interaction.followup.send(embed=embed, ephemeral=True)
        else:
            await interaction.response.send_message(embed=embed, ephemeral=True)
