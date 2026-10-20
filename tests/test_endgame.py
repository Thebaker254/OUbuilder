"""Endgame solver (endgame.py): QueenRainy vs Kaboom, smogtours-gen3ou-978758 turn 22, and the basic rules of the tree."""
import os
import random
import unittest
from dataclasses import replace

from ou_builder.brain import PERSONAS, MonView, Situation, decide
from ou_builder.calc import combatant_from_set
from ou_builder.dex import Dex
from ou_builder.endgame import applies, solve_endgame
from ou_builder.predict import Memory
from ou_builder.sets import parse_set

DEX = Dex.load(os.path.join(os.path.dirname(__file__), "..", "data", "dex.json"))

MENCE = """Salamence @ Leftovers
Ability: Intimidate
EVs: 4 HP / 252 Atk / 252 Spe
Naive Nature
- Dragon Dance
- Rock Slide
- Hidden Power Flying
- Earthquake"""
AERO = """Aerodactyl @ Choice Band
Ability: Rock Head
EVs: 252 Atk / 4 Def / 252 Spe
Jolly Nature
- Double-Edge
- Rock Slide
- Earthquake
- Hidden Power Flying"""


def mon(txt, hp=1.0, boosts=None, status=""):
    s = parse_set(txt)
    return MonView(combatant_from_set(DEX, s), hp_frac=hp, status=status, usable_moves=list(s.moves), boosts=dict(boosts or {}))


def turn22(**kw):
    return Situation(mon(MENCE), mon(AERO, 0.65, {"atk": -1}), bench=[], foe_bench_alive=0, weather="sandstorm", turn=22, **kw)


class Endgame(unittest.TestCase):
    def test_lews_tree(self):
        """Aerodactyl is Choice Band locked into Double-Edge: Rock Slide ~= Dragon Dance (lew: 98.4% each once the first Double-Edge
        does not crit, i.e. x15/16), both clearly above Dragon Dance -> Hidden Power Flying (94.1% x15/16)."""
        r = solve_endgame(turn22(foe_last_move="doubleedge"), DEX, budget=2.0)
        v = r["values"]
        self.assertAlmostEqual(v["rockslide"], 0.984 * 15 / 16, delta=0.015)
        self.assertAlmostEqual(v["dragondance"], v["rockslide"], delta=0.01)
        self.assertGreater(v["rockslide"], v["hiddenpowerflying"] + 0.02)
        self.assertIn(r["name"], ("Rock Slide", "Dragon Dance"))
        self.assertLess(r["secs"], 1.0)

    def test_unlocked_aerodactyl_flinches(self):
        """Not locked, the faster Aerodactyl's own Rock Slide (30% flinch, then a second Slide) is its best move: the win chance drops."""
        r = solve_endgame(turn22(), DEX, budget=2.0)
        self.assertLess(r["win"], 0.8)
        self.assertGreater(r["foe_mix"]["rockslide"], 0.5)
        self.assertLess(r["values"]["hiddenpowerflying"], 0.2)

    def test_only_one_on_one(self):
        sit = turn22()
        self.assertTrue(applies(sit))
        self.assertFalse(applies(replace(sit, foe_bench_alive=1)))
        self.assertFalse(applies(replace(sit, bench=[mon(AERO)])))
        self.assertFalse(applies(replace(sit, me=replace(sit.me, status="slp"))))

    def test_brain_uses_it(self):
        a = decide(turn22(foe_last_move="doubleedge"), DEX, PERSONAS["norman"], random.Random(1), Memory())
        self.assertIn("endgame solver", a.why)
        off = replace(PERSONAS["norman"], off=("endgame",))
        b = decide(turn22(foe_last_move="doubleedge"), DEX, off, random.Random(1), Memory())
        self.assertNotIn("endgame solver", b.why)

    def test_sure_ko_and_recovery(self):
        """A sure KO is taken; a Pokemon that loses the race without healing heals."""
        blis = mon("Blissey @ Leftovers\nEVs: 252 HP / 252 Def\nBold Nature\n- Seismic Toss\n- Soft-Boiled", hp=0.3)
        foe = mon("Snorlax @ Leftovers\nEVs: 252 HP / 252 Atk\nAdamant Nature\n- Body Slam", hp=0.9)
        r = solve_endgame(Situation(blis, foe, bench=[], foe_bench_alive=0), DEX, budget=1.0)
        self.assertEqual(r["name"], "Soft-Boiled")
        weak = replace(foe, hp_frac=0.05)
        r = solve_endgame(Situation(blis, weak, bench=[], foe_bench_alive=0), DEX, budget=1.0)
        self.assertEqual(r["name"], "Seismic Toss")
        self.assertGreater(r["win"], 0.99)

    def test_unknown_move_falls_back(self):
        m = mon("Gengar @ Leftovers\n- Hypnosis\n- Thunderbolt")
        self.assertIsNone(solve_endgame(Situation(m, mon(AERO), bench=[], foe_bench_alive=0), DEX))


if __name__ == "__main__":
    unittest.main()
