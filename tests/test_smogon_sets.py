"""Smogon RS dex sets in the Common Spreads, compendium roles for the new Pokemon, and set variety in the team builders."""
import collections
import os
import random
import tempfile
import unittest

from ou_builder import setlib, smogon_sets as ss
from ou_builder.dex import Dex
from ou_builder.roles import parse_compendium
from ou_builder.sets import parse_set

ROOT = os.path.join(os.path.dirname(__file__), "..")
FULL_DEX = os.path.join(ROOT, "data", "dex.json")
DATA = {"Absol": {"Swords Dance + Baton Pass": {"moves": ["Swords Dance", ["Shadow Ball", "Substitute"], ["Hidden Power Fighting", "Taunt"],
                                                          "Baton Pass"], "item": ["Leftovers", "Salac Berry"], "nature": "Adamant",
                                                "evs": {"hp": 252, "atk": 32, "spe": 224}}},
        "Kingdra": {"Rain Dance": {"moves": ["Rain Dance", "Surf", "Ice Beam", "Hydro Pump"], "item": "Leftovers", "ability": "Swift Swim",
                                   "nature": "Modest", "evs": {"spa": 252, "spe": 252, "hp": 4}}}}
COMP = "Spikes:\nSpinners:\n[OU] :claydol:\n[Non-OU] :donphan:\n\nSetup Sweepers:\nSwords Dance:\n[OU] :heracross:\n[Non-OU] :scizor:\n\n" \
       "Rain Sweeper:\n[Non-OU] :ludicolo:\n\nBaton Pass:\nBaton Passers:\n[OU] :zapdos:\n"


@unittest.skipUnless(os.path.exists(FULL_DEX), "needs data/dex.json")
class SmogonSets(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dex = Dex.load(FULL_DEX)

    def test_convert_first_options(self):
        sets = ss.convert(DATA, "uu", self.dex)
        absol = [s for s in sets if s.species == "Absol"][0]
        self.assertEqual(absol.moves, ["Swords Dance", "Shadow Ball", "Hidden Power [Fighting]", "Baton Pass"])
        self.assertEqual(absol.item, "Leftovers")
        self.assertEqual(absol.nickname, "Swords Dance + Baton Pass UU")
        self.assertEqual(absol.ivs["atk"] < 31 or absol.ivs["spa"] < 31 or absol.ivs["def"] < 31, True)   # Hidden Power Fighting IVs

    def test_merge_is_idempotent_and_roles_are_added(self):
        d = tempfile.mkdtemp()
        lib = os.path.join(d, "sets.txt")
        open(lib, "w").write(parse_set("Kingdra @ Leftovers\nAbility: Swift Swim\n- Rain Dance\n- Surf\n- Ice Beam\n- Hydro Pump").to_text())
        text = ss.build_text({"uu": DATA}, self.dex)
        new, new_species = ss.merge(lib, text)
        self.assertEqual([s.species for s in new], ["Absol"])        # Kingdra's set was already there
        self.assertEqual(new_species, ["absol"])
        ss.merge(lib, text)                                           # a second run rewrites its own section, never duplicates it
        self.assertEqual(open(lib).read().count("(Absol)"), 1)
        self.assertEqual(open(lib).read().count("(Kingdra)") + open(lib).read().count("Kingdra @"), 1)
        comp = os.path.join(d, "comp.txt")
        open(comp, "w", newline="").write(COMP.replace("\n", "\r\n"))
        added = ss.add_to_compendium(comp, new_species, {"absol": ss.convert(DATA, "uu", self.dex)[:1]}, self.dex)
        self.assertIn("Absol", added)
        raw = open(comp, newline="").read()
        self.assertIn("\r\n", raw)                                   # Windows line ends kept
        r = parse_compendium(raw.replace("\r\n", "\n"))
        self.assertIn("swordsdance", r.role_ids("absol"))
        self.assertIn("batonpassers", r.role_ids("absol"))
        self.assertIn("zapdos", {e.species.lower() for e in r.members("Baton Pass / Baton Passers")})
        self.assertTrue(os.path.exists(os.path.join(d, "comp_before_smogon_sets.txt")))

    def test_shipped_file_parses(self):
        lib = setlib.SetLibrary.from_file(os.path.join(ROOT, "examples", "smogon_rs_sets.txt"), self.dex)
        self.assertGreater(lib.n_sets, 400)
        self.assertFalse(lib.unknown_species)


class Variety(unittest.TestCase):
    def test_sets_take_turns(self):
        old = setlib.PICKS_PATH, setlib._picks
        setlib.PICKS_PATH, setlib._picks = os.path.join(tempfile.mkdtemp(), "p.json"), None
        try:
            sets = [parse_set(f"Tyranitar @ Leftovers\n- Rock Slide\n- Earthquake\n- {m}\n- Pursuit") for m in ("Crunch", "Fire Blast", "Ice Beam")]
            rng = random.Random(3)
            seen = collections.Counter()
            for _ in range(30):
                s = setlib.pick_set(sets, None, rng)
                setlib.remember_sets([s])
                seen[s.moves[2]] += 1
            self.assertEqual(len(seen), 3)
            self.assertLess(max(seen.values()), 20)
            setlib.VARIETY = False
            self.assertIs(setlib.pick_set(sets, None, rng), sets[0])
        finally:
            setlib.VARIETY = True
            setlib.PICKS_PATH, setlib._picks = old


if __name__ == "__main__":
    unittest.main()
