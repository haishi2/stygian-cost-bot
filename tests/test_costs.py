import asyncio
import json
import tempfile
import unittest
from pathlib import Path

from bot.cost.costs import (
    BuildInput,
    CharacterTier,
    CostException,
    CostRules,
    ExceptionSet,
    WeaponTier,
    calculate,
)
from bot.emojis import (
    EmojiRegistry,
    character_emoji_name,
    constellation_emoji_name,
    element_emoji_name,
    weapon_emoji_name,
)
from bot.objects.gamedata import CharacterInfo, ConstellationInfo, GameData, WeaponInfo
from bot.services.storage import EditorStore, ExceptionStore, UIDStore

ROOT = Path(__file__).resolve().parent.parent
RULES = CostRules.from_dict(json.loads((ROOT / "data" / "rules.json").read_text()))
NO_EXCEPTIONS = ExceptionSet([])


def build(character, rarity=5, cons=0, weapon="Dull Blade", weapon_rarity=1):
    return BuildInput(character, rarity, cons, weapon, weapon_rarity)


class FormulaTests(unittest.TestCase):
    def test_limited_five_star_base_and_constellations(self):
        result = calculate(build("Hu Tao", cons=2), RULES, NO_EXCEPTIONS)
        self.assertEqual(result.tier, CharacterTier.LIMITED_FIVE_STAR)
        self.assertEqual(result.total, 3)

    def test_signature_weapon_costs_one(self):
        result = calculate(build("Hu Tao", cons=1, weapon="Staff of Homa", weapon_rarity=5), RULES, NO_EXCEPTIONS)
        self.assertEqual(result.weapon_tier, WeaponTier.SIGNATURE)
        self.assertEqual(result.total, 3)

    def test_other_limited_five_star_weapon_costs_half(self):
        result = calculate(build("Hu Tao", weapon="Engulfing Lightning", weapon_rarity=5), RULES, NO_EXCEPTIONS)
        self.assertEqual(result.weapon_tier, WeaponTier.LIMITED_FIVE_STAR)
        self.assertEqual(result.total, 1.5)

    def test_standard_weapon_and_four_star_weapon_cost_nothing(self):
        standard = calculate(build("Hu Tao", weapon="Skyward Spine", weapon_rarity=5), RULES, NO_EXCEPTIONS)
        four = calculate(build("Hu Tao", weapon="Deathmatch", weapon_rarity=4), RULES, NO_EXCEPTIONS)
        self.assertEqual(standard.weapon.cost, 0)
        self.assertEqual(four.weapon.cost, 0)

    def test_standard_and_four_star_characters_are_free(self):
        diluc = calculate(build("Diluc", cons=6), RULES, NO_EXCEPTIONS)
        bennett = calculate(build("Bennett", rarity=4, cons=6), RULES, NO_EXCEPTIONS)
        self.assertEqual(diluc.tier, CharacterTier.STANDARD_FIVE_STAR)
        self.assertEqual(diluc.total, 0)
        self.assertEqual(bennett.total, 0)

    def test_name_matching_ignores_case_and_punctuation(self):
        result = calculate(build("hu tao", weapon="staff of homa", weapon_rarity=5), RULES, NO_EXCEPTIONS)
        self.assertEqual(result.weapon_tier, WeaponTier.SIGNATURE)


class ExceptionTests(unittest.TestCase):
    def test_ayato_c3_exception(self):
        exc = CostException(id="x", type="constellation", cost=0, character="Kamisato Ayato", constellation=3)
        result = calculate(build("Kamisato Ayato", cons=3), RULES, ExceptionSet([exc]))
        self.assertEqual(result.total, 3)  # 1 base + C1 + C2 + C3(0)
        self.assertEqual(result.exceptions, [exc])

    def test_exception_beyond_owned_constellations_is_ignored(self):
        exc = CostException(id="x", type="constellation", cost=0, character="Kamisato Ayato", constellation=3)
        result = calculate(build("Kamisato Ayato", cons=2), RULES, ExceptionSet([exc]))
        self.assertEqual(result.total, 3)
        self.assertEqual(result.exceptions, [])

    def test_guild_overrides_global_and_specific_beats_generic(self):
        global_ = CostException(id="g", type="base", cost=2, character="Furina", scope="global")
        guild = CostException(id="s", type="base", cost=5, character="Furina", scope="guild")
        generic = CostException(id="w1", type="weapon", cost=3, weapon="Aqua Simulacra", scope="guild")
        specific = CostException(id="w2", type="weapon", cost=0, weapon="Aqua Simulacra", character="Furina")
        exceptions = ExceptionSet([guild, global_, generic, specific])

        furina = calculate(build("Furina", weapon="Aqua Simulacra", weapon_rarity=5), RULES, exceptions)
        self.assertEqual(furina.base.cost, 5)
        self.assertEqual(furina.weapon.cost, 0)

        yelan = calculate(build("Yelan", weapon="Aqua Simulacra", weapon_rarity=5), RULES, exceptions)
        self.assertEqual(yelan.weapon.cost, 3)

    def test_four_star_constellation_exception(self):
        exc = CostException(id="x", type="constellation", cost=1, character="Bennett", constellation=6)
        result = calculate(build("Bennett", rarity=4, cons=6), RULES, ExceptionSet([exc]))
        self.assertEqual(result.total, 1)


class StorageTests(unittest.TestCase):
    def test_exception_upsert_replace_and_remove(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "exceptions.json"
            store = ExceptionStore(path)

            async def run():
                first, replaced = await store.upsert(
                    scope="guild", guild_id=1, type="constellation", character="Kamisato Ayato",
                    constellation=3, cost=0,
                )
                self.assertIsNone(replaced)
                second, replaced = await store.upsert(
                    scope="guild", guild_id=1, type="constellation", character="kamisato ayato",
                    constellation=3, cost=0.5,
                )
                self.assertEqual(replaced, first)
                self.assertEqual([e.id for e in store.applicable(1)], [second.id])
                self.assertEqual(store.applicable(2), [])

                reloaded = ExceptionStore(path)
                self.assertEqual(reloaded.applicable(1)[0].cost, 0.5)

                self.assertIsNone(await store.remove(second.id, scope="guild", guild_id=2))
                self.assertIsNone(await store.remove(second.id, scope="global", guild_id=None))
                self.assertIsNotNone(await store.remove(second.id, scope="guild", guild_id=1))
                self.assertEqual(ExceptionStore(path).applicable(1), [])

            asyncio.run(run())

    def test_scopes_are_kept_apart(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = ExceptionStore(Path(tmp) / "exceptions.json")

            async def run():
                glob, _ = await store.upsert(scope="global", guild_id=None, type="base", character="Furina", cost=2)
                local, _ = await store.upsert(scope="guild", guild_id=1, type="base", character="Furina", cost=5)
                self.assertEqual(store.scoped("global", None), [glob])
                self.assertEqual(store.scoped("guild", 1), [local])
                self.assertEqual(store.scoped("guild", 2), [])
                self.assertEqual(store.applicable(1), [glob, local])
                # A server can't remove a global exception through its own scope.
                self.assertIsNone(await store.remove(glob.id, scope="guild", guild_id=1))
                self.assertEqual(await store.remove(glob.id, scope="global", guild_id=1), glob)

            asyncio.run(run())

    def test_editors(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "editors.json"
            store = EditorStore(path)

            async def run():
                self.assertTrue(await store.add(1, 42))
                self.assertFalse(await store.add(1, 42))
                self.assertTrue(EditorStore(path).is_editor(1, 42))
                self.assertFalse(store.is_editor(2, 42))
                self.assertTrue(await store.remove(1, 42))
                self.assertFalse(EditorStore(path).is_editor(1, 42))

            asyncio.run(run())

    def test_uids(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "discordUID.json"
            store = UIDStore(path)

            async def run():
                self.assertIsNone(store.get(42))
                self.assertIsNone(await store.set(42, 700000001))
                self.assertEqual(UIDStore(path).get(42), 700000001)
                self.assertEqual(await store.set(42, 700000002), 700000001)
                self.assertEqual(UIDStore(path).get(42), 700000002)
                self.assertEqual(await store.remove(42), 700000002)
                self.assertIsNone(await store.remove(42))
                self.assertIsNone(UIDStore(path).get(42))

            asyncio.run(run())


class ResolveTests(unittest.TestCase):
    def setUp(self):
        chars = [
            CharacterInfo("10000066", "Kamisato Ayato", 5, "Water", "WEAPON_SWORD_ONE_HAND", ""),
            CharacterInfo("10000002", "Kamisato Ayaka", 5, "Ice", "WEAPON_SWORD_ONE_HAND", ""),
            CharacterInfo("10000047", "Kaedehara Kazuha", 5, "Wind", "WEAPON_SWORD_ONE_HAND", ""),
            CharacterInfo("10000046", "Hu Tao", 5, "Fire", "WEAPON_POLE", ""),
            CharacterInfo("10000005-anemo", "Traveler", 5, "Wind", "WEAPON_SWORD_ONE_HAND", ""),
        ]
        weapons = [WeaponInfo(13501, "Staff of Homa", 5, "WEAPON_POLE", "")]
        self.data = GameData(chars, weapons)

    def test_resolution(self):
        r = self.data.resolve_character
        self.assertEqual(r("hutao").name, "Hu Tao")
        self.assertEqual(r("kazuha").name, "Kaedehara Kazuha")
        self.assertEqual(r("ayato", RULES.aliases).name, "Kamisato Ayato")
        self.assertIsNone(r("kamisato"))  # ambiguous
        self.assertEqual(r("Hu Toa").name, "Hu Tao")  # typo
        self.assertIsNone(r("definitely not a character"))
        self.assertEqual(self.data.character_by_avatar(10000005).name, "Traveler")
        self.assertEqual(self.data.resolve_weapon("homa").name, "Staff of Homa")


class EmojiNameTests(unittest.TestCase):
    def test_names_are_standard_and_valid(self):
        self.assertEqual(element_emoji_name("Fire"), "el_fire")
        self.assertEqual(character_emoji_name("10000046"), "c_10000046")
        self.assertEqual(weapon_emoji_name(13501), "w_13501")
        self.assertEqual(constellation_emoji_name("10000046", 1), "con_10000046_1")
        self.assertEqual(constellation_emoji_name("10000005-electro", 6), "con_10000005_electro_6")
        # The twins share icons, so Lumine maps onto Aether's emojis.
        self.assertEqual(constellation_emoji_name("10000007-electro", 6), "con_10000005_electro_6")

    def test_wanted_includes_constellations_once_per_twin(self):
        cons = tuple(ConstellationInfo(f"c{i}", f"https://x/{i}.png") for i in range(1, 7))
        chars = [
            CharacterInfo("10000046", "Hu Tao", 5, "Fire", "WEAPON_POLE", "https://x/hutao.png", cons),
            CharacterInfo("10000005-anemo", "Traveler", 5, "Wind", "WEAPON_SWORD_ONE_HAND", "", cons),
            CharacterInfo("10000007-anemo", "Traveler", 5, "Wind", "WEAPON_SWORD_ONE_HAND", "", cons),
            CharacterInfo("10000117", "Manekin", 5, "None", "WEAPON_SWORD_ONE_HAND", ""),
        ]
        data = GameData(chars, [WeaponInfo(13501, "Staff of Homa", 5, "WEAPON_POLE", "")])
        wanted = EmojiRegistry().wanted(data)
        # 2 elements (no icon for "None") + 4 characters + 1 weapon + 12 constellations
        self.assertEqual(len(wanted), 2 + 4 + 1 + 12)
        self.assertEqual(wanted["el_fire"], "https://gi.yatta.moe/assets/UI/UI_Buff_Element_Fire.png")
        self.assertNotIn("el_none", wanted)
        self.assertIn("con_10000046_6", wanted)
        self.assertNotIn("con_10000007_anemo_1", wanted)


if __name__ == "__main__":
    unittest.main()
