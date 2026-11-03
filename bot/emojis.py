"""Uploads character, weapon and constellation icons from Ambr as Discord application emojis.

Select-menu options can only show Discord emojis, not image URLs, so each icon is uploaded once
as an application emoji and reused on later start-ups.

Emoji names (Discord allows [A-Za-z0-9_], 2-32 chars):
    element         el_<ambr element>          el_fire, el_water, el_wind, el_electric, ...
    character       c_<ambr id>                c_10000046, c_10000005_anemo
    weapon          w_<weapon id>              w_13501
    constellation   con_<ambr id>_<1-6>        con_10000046_1, con_10000005_anemo_6

On start-up the names the current game data needs are diffed against the emojis already on the
application; only new ones are uploaded, so new characters/weapons get icons automatically.
"""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING

import aiohttp
import discord

if TYPE_CHECKING:
    from .objects.gamedata import GameData

log = logging.getLogger(__name__)

MAX_EMOJI_BYTES = 256 * 1024
MAX_APPLICATION_EMOJIS = 2000
MANAGED_PREFIXES = ("el_", "c_", "w_", "con_")
ELEMENT_ICON_URL = "https://gi.yatta.moe/assets/UI/UI_Buff_Element_{}.png"
# Both Traveler twins share constellation icons, so only Aether's (10000005) are uploaded.
_TWIN_ID = ("10000007", "10000005")


def element_emoji_name(element: str) -> str:
    return f"el_{element.lower()}"


def character_emoji_name(ambr_id: str) -> str:
    return "c_" + ambr_id.replace("-", "_")


def weapon_emoji_name(weapon_id: int) -> str:
    return f"w_{weapon_id}"


def constellation_emoji_name(ambr_id: str, n: int) -> str:
    return f"con_{ambr_id.replace(*_TWIN_ID).replace('-', '_')}_{n}"


class EmojiRegistry:
    def __init__(self) -> None:
        self._emojis: dict[str, discord.Emoji] = {}
        self.ready = asyncio.Event()

    def get(self, name: str) -> discord.Emoji | None:
        return self._emojis.get(name)

    def mention(self, name: str) -> str:
        emoji = self._emojis.get(name)
        return f"{emoji} " if emoji else ""

    def wanted(self, data: GameData) -> dict[str, str]:
        """Emoji name -> icon URL for everything the current game data needs, in upload priority order."""
        # Manekin/Manekina have no element ("None"), so there is no icon for it.
        elements = sorted({c.element for c in data.characters} - {"None"})
        wanted = {element_emoji_name(e): ELEMENT_ICON_URL.format(e) for e in elements}
        wanted |= {character_emoji_name(c.id): c.icon_url for c in data.characters}
        wanted |= {weapon_emoji_name(w.id): w.icon_url for w in data.weapons}
        for c in data.characters:
            for n, con in enumerate(c.constellations, start=1):
                wanted.setdefault(constellation_emoji_name(c.id, n), con.icon_url)
        return wanted

    async def sync(self, client: discord.Client, data: GameData) -> None:
        try:
            await self._sync(client, data)
        except Exception:
            log.exception("Emoji sync failed; icons may be missing")
        finally:
            self.ready.set()

    async def _sync(self, client: discord.Client, data: GameData) -> None:
        existing = await client.fetch_application_emojis()
        self._emojis = {e.name: e for e in existing}

        wanted = self.wanted(data)
        missing = {name: url for name, url in wanted.items() if name not in self._emojis}
        stale = [n for n in self._emojis if n.startswith(MANAGED_PREFIXES) and n not in wanted]
        log.info(
            "Emoji diff: %d needed, %d already uploaded, %d new, %d no longer used",
            len(wanted), len(wanted) - len(missing), len(missing), len(stale),
        )
        if stale:
            log.info("Unused icon emojis (left in place): %s", ", ".join(sorted(stale)[:20]))
        if not missing:
            return

        room = MAX_APPLICATION_EMOJIS - len(self._emojis)
        if len(missing) > room:
            log.error("Only room for %d more application emojis; %d icons will be skipped", room, len(missing) - room)
            missing = dict(list(missing.items())[: max(room, 0)])

        log.info("Uploading %d new icon emojis", len(missing))
        uploaded = 0
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30)) as session:
            for name, url in missing.items():
                image = await self._download(session, url)
                if image is None:
                    continue
                try:
                    # discord.py waits out rate limits for us.
                    self._emojis[name] = await client.create_application_emoji(name=name, image=image)
                    uploaded += 1
                except discord.HTTPException as e:
                    log.warning("Failed to upload emoji %s: %s", name, e)
        log.info("Uploaded %d/%d new icon emojis", uploaded, len(missing))

    @staticmethod
    async def _download(session: aiohttp.ClientSession, url: str) -> bytes | None:
        try:
            async with session.get(url) as resp:
                if resp.status != 200:
                    log.warning("Icon %s returned HTTP %d", url, resp.status)
                    return None
                body = await resp.read()
        except (aiohttp.ClientError, TimeoutError):
            log.warning("Could not download icon %s", url, exc_info=True)
            return None
        if len(body) > MAX_EMOJI_BYTES:
            log.warning("Icon %s is too large for an emoji (%d bytes)", url, len(body))
            return None
        return body
