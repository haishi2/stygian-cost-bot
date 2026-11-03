"""Character and weapon catalogue, fetched once from Ambr (via ambr-py) at start-up."""

from __future__ import annotations

import asyncio
import difflib
import logging
from dataclasses import dataclass

import ambr

from ..cost.costs import norm
from ..emojis import character_emoji_name, constellation_emoji_name, weapon_emoji_name

log = logging.getLogger(__name__)

# Ambr lists one Traveler entry per gender and element; Enka only knows the base avatar id.
TRAVELER_IDS = frozenset({10000005, 10000007})
DETAIL_CONCURRENCY = 10

ELEMENTS: dict[str, tuple[str, str | None]] = {
    # ambr element value -> (display name, fallback emoji until the icon emojis are uploaded)
    "Fire": ("Pyro", None),
    "Water": ("Hydro", None),
    "Wind": ("Anemo", None),
    "Electric": ("Electro", None),
    "Grass": ("Dendro", None),
    "Ice": ("Cryo", None),
    "Rock": ("Geo", None),
    "None": ("Other", None),
}

WEAPON_TYPES: dict[str, str] = {
    "WEAPON_SWORD_ONE_HAND": "Sword",
    "WEAPON_CLAYMORE": "Claymore",
    "WEAPON_POLE": "Polearm",
    "WEAPON_CATALYST": "Catalyst",
    "WEAPON_BOW": "Bow",
}


@dataclass(frozen=True, slots=True)
class ConstellationInfo:
    name: str
    icon_url: str


@dataclass(frozen=True, slots=True)
class CharacterInfo:
    id: str  # Ambr id, e.g. "10000046" or "10000005-anemo"
    name: str
    rarity: int
    element: str
    weapon_type: str
    icon_url: str
    constellations: tuple[ConstellationInfo, ...] = ()

    @property
    def avatar_id(self) -> int:
        """Numeric id as used by Enka (Traveler variants collapse to 10000005/10000007)."""
        return int(self.id.split("-", 1)[0])

    @property
    def display_name(self) -> str:
        if self.avatar_id in TRAVELER_IDS:
            return f"Traveler ({ELEMENTS.get(self.element, (self.element,))[0]})"
        return self.name

    @property
    def emoji_name(self) -> str:
        return character_emoji_name(self.id)

    def constellation_emoji_name(self, n: int) -> str:
        return constellation_emoji_name(self.id, n)


@dataclass(frozen=True, slots=True)
class WeaponInfo:
    id: int
    name: str
    rarity: int
    type: str
    icon_url: str

    @property
    def emoji_name(self) -> str:
        return weapon_emoji_name(self.id)


class GameData:
    def __init__(self, characters: list[CharacterInfo], weapons: list[WeaponInfo]) -> None:
        self.characters = sorted(characters, key=lambda c: (-c.rarity, c.display_name))
        self.weapons = sorted(weapons, key=lambda w: (-w.rarity, w.name))

        self._char_by_id = {c.id: c for c in self.characters}
        self._char_by_avatar: dict[int, CharacterInfo] = {}
        for c in self.characters:
            self._char_by_avatar.setdefault(c.avatar_id, c)
        self._char_by_name: dict[str, CharacterInfo] = {}
        for c in self.characters:
            self._char_by_name.setdefault(norm(c.name), c)

        self._weapon_by_id = {w.id: w for w in self.weapons}
        self._weapon_by_name = {norm(w.name): w for w in self.weapons}

        # One entry per distinct name, for autocomplete and exception targets.
        self.character_names = sorted({c.name for c in self.characters})
        self.weapon_names = [w.name for w in self.weapons]

    @classmethod
    async def load(cls, *, include_beta: bool = False) -> GameData:
        async with ambr.AmbrAPI() as api:
            raw_chars = [c for c in await api.fetch_characters(use_cache=False) if include_beta or not c.beta]
            raw_weapons = await api.fetch_weapons(use_cache=False)
            constellations = await cls._load_constellations(api, [c.id for c in raw_chars])

        characters = [
            CharacterInfo(
                id=str(c.id),
                name=c.name,
                # Aloy is reported as rarity 105 by the game data.
                rarity=5 if c.rarity >= 5 else c.rarity,
                element=str(c.element.value),
                weapon_type=str(c.weapon_type.value),
                icon_url=c.icon,
                constellations=constellations.get(str(c.id), ()),
            )
            for c in raw_chars
        ]
        weapons = [
            WeaponInfo(id=w.id, name=w.name, rarity=w.rarity, type=w.type, icon_url=w.icon)
            for w in raw_weapons
            # Ids >= 100000 are cosmetic weapon skins ("... - Sublimation"), not real weapons.
            if w.id < 100_000
        ]
        log.info("Loaded %d characters and %d weapons from Ambr", len(characters), len(weapons))
        return cls(characters, weapons)

    @staticmethod
    async def _load_constellations(
        api: ambr.AmbrAPI, character_ids: list[str]
    ) -> dict[str, tuple[ConstellationInfo, ...]]:
        """Constellation names/icons live on each character's detail page, so fetch them all."""
        semaphore = asyncio.Semaphore(DETAIL_CONCURRENCY)

        async def fetch(character_id: str) -> tuple[str, tuple[ConstellationInfo, ...]]:
            async with semaphore:
                try:
                    detail = await api.fetch_character_detail(character_id, use_cache=False)
                except Exception:
                    log.warning("Could not load constellations for %s", character_id, exc_info=True)
                    return character_id, ()
            return character_id, tuple(ConstellationInfo(c.name, c.icon) for c in detail.constellations)

        results = dict(await asyncio.gather(*(fetch(str(i)) for i in character_ids)))
        loaded = sum(1 for v in results.values() if v)
        log.info("Loaded constellations for %d/%d characters", loaded, len(character_ids))
        return results

    def character(self, ambr_id: str) -> CharacterInfo | None:
        return self._char_by_id.get(ambr_id)

    def character_by_avatar(self, avatar_id: int) -> CharacterInfo | None:
        return self._char_by_avatar.get(avatar_id)

    def weapon(self, weapon_id: int) -> WeaponInfo | None:
        return self._weapon_by_id.get(weapon_id)

    def weapon_by_name(self, name: str) -> WeaponInfo | None:
        return self._weapon_by_name.get(norm(name))

    def weapons_of_type(self, weapon_type: str) -> list[WeaponInfo]:
        return [w for w in self.weapons if w.type == weapon_type]

    def resolve_character(self, query: str, aliases: dict[str, str] | None = None) -> CharacterInfo | None:
        """Best-effort match of user input to a character (exact, alias, prefix, substring, fuzzy)."""
        key = norm(query)
        if not key:
            return None
        if key in self._char_by_name:
            return self._char_by_name[key]
        if aliases and key in aliases:
            return self._char_by_name.get(norm(aliases[key]))

        #match up to one for all of these, if there is more than one then match is ambiguous
        prefix = [c for k, c in self._char_by_name.items() if k.startswith(key)]
        if len(prefix) == 1:
            return prefix[0]

        words = [c for c in self._char_by_name.values() if any(norm(w) == key for w in c.name.split())]
        if len(words) == 1:
            return words[0]
        contains = [c for k, c in self._char_by_name.items() if key in k]
        if len(contains) == 1:
            return contains[0]

        close = difflib.get_close_matches(key, list(self._char_by_name), n=1, cutoff=0.8)
        return self._char_by_name[close[0]] if close else None

    def resolve_weapon(self, query: str) -> WeaponInfo | None:
        key = norm(query)
        if not key:
            return None
        if key in self._weapon_by_name:
            return self._weapon_by_name[key]
        contains = [w for k, w in self._weapon_by_name.items() if key in k]
        if len(contains) == 1:
            return contains[0]
        close = difflib.get_close_matches(key, list(self._weapon_by_name), n=1, cutoff=0.8)
        return self._weapon_by_name[close[0]] if close else None

    @staticmethod
    def search(names: list[str], current: str, limit: int = 25) -> list[str]:
        """Autocomplete helper: prefix matches first, then substring matches."""
        key = norm(current)
        if not key:
            return names[:limit]
        starts = [n for n in names if norm(n).startswith(key)]
        contains = [n for n in names if key in norm(n) and n not in starts]
        return (starts + contains)[:limit]
