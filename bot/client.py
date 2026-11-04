from __future__ import annotations

import logging

import discord
from discord import app_commands
from discord.ext import commands

from .env.config import DATA_DIR, Settings
from .cost.costs import BuildInput, CharacterCost, CostRules, calculate_team
from .emojis import EmojiRegistry
from .services.enka_service import EnkaService
from .objects.gamedata import GameData
from .services.storage import EditorStore, ExceptionStore, UIDStore, load_rules, seed_file

log = logging.getLogger(__name__)

EXTENSIONS = ("bot.cogs.cost", "bot.cogs.uid", "bot.cogs.admin", "bot.cogs.owner", "bot.cogs.help")
STATUS = discord.Status.online
ACTIVITY = discord.CustomActivity(name="🐳 /help")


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
        self.uids = UIDStore(settings.uids_path)
        self.icons = EmojiRegistry()
        self.enka = EnkaService(user_agent=settings.enka_user_agent, redis_url=settings.redis_url)
        self.command_mentions: dict[str, str] = {}

    def _remember_mentions(self, synced: list[app_commands.AppCommand]) -> None:
        def traverse(options):
            for opt in options:
                if isinstance(opt, app_commands.AppCommandGroup):
                    self.command_mentions[opt.qualified_name] = opt.mention
                    traverse(opt.options)
        for cmd in synced:
            self.command_mentions[cmd.name] = cmd.mention
            traverse(cmd.options)


    async def setup_hook(self) -> None:
        # The one Ambr call per start-up; everything else reads from memory.
        self.gamedata = await GameData.load(include_beta=self.settings.include_beta)
        await self.enka.start()

        for ext in EXTENSIONS:
            await self.load_extension(ext)
        self.tree.on_error = self.on_app_command_error

        await self._sync_commands()

        if self.settings.sync_emojis:
            self.loop.create_task(self.icons.sync(self, self.gamedata))
        else:
            self.icons.ready.set()

    async def _sync_commands(self) -> None:
        dev_guild, owner_guild = self.settings.dev_guild_id, self.settings.owner_guild_id
        if dev_guild:
            # Testing: put every command in the dev server only, so changes show up instantly.
            self.tree.copy_global_to(guild=discord.Object(id=dev_guild))
        else:
            synced = await self.tree.sync()
            self._remember_mentions(synced)
            log.info("Synced %d global commands", len(synced))
        # The dev server gets the copied commands; the owner server gets /dev (see cogs/owner.py).
        for guild_id in sorted({g for g in (dev_guild, owner_guild) if g}):
            synced = await self.tree.sync(guild=discord.Object(id=guild_id))
            self._remember_mentions(synced)
            log.info("Synced %d commands to server %s", len(synced), guild_id)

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
        self.uids.reload()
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
