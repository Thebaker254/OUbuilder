"""BotThorton: the cartridge AI (Noland) plus the Thorton scoring script and a switch layer (thorton.py)."""
import os
import random
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))
from test_brain import DEX, mon                                       # noqa: E402

from ou_builder import thorton                                         # noqa: E402
from ou_builder.brain import PERSONAS, Situation, bot_name, decide     # noqa: E402
from ou_builder.predict import Memory                                  # noqa: E402

TH = PERSONAS["thorton"]


class Persona(unittest.TestCase):
    def test_persona(self):
        self.assertEqual(bot_name("thorton"), "BotThorton")
        self.assertEqual(TH.avatar, "thorton")
        self.assertTrue(TH.cartridge and TH.cart_plus)
        self.assertFalse(PERSONAS["noland"].cart_plus)
        self.assertFalse(PERSONAS["palmer"].cart_plus)
        self.assertEqual(TH.fixed_team, "")                           # plays the pool like Noland

    def test_in_the_default_agent_lists(self):
        from ou_builder import cli
        self.assertIn("palmer,thorton", open(cli.__file__, encoding="utf-8").read())
        page = os.path.join(os.path.dirname(cli.__file__), "web", "index.html")
        if os.path.exists(page):
            self.assertIn('"thorton"', open(page, encoding="utf-8").read())


class Scoring(unittest.TestCase):
    def scores(self, sit, seed=1):
        return thorton.thorton_scores(sit, DEX, random.Random(seed), {})

    def test_no_status_into_a_statused_foe(self):
        me = mon("Blissey", ["Toxic", "Seismic Toss", "Soft-Boiled", "Ice Beam"])
        foe = mon("Swampert", ["Earthquake"], status="par")
        sc = self.scores(Situation(me, foe, bench=[]))
        self.assertLess(sc["Toxic"], max(sc.values()) - 10)

    def test_no_spikes_with_no_foe_left(self):
        me = mon("Skarmory", ["Spikes", "Drill Peck", "Toxic", "Protect"])
        foe = mon("Blissey", ["Seismic Toss"])
        sc = self.scores(Situation(me, foe, bench=[], foe_bench_alive=0))
        self.assertLess(sc["Spikes"], max(sc.values()) - 10)

    def test_never_returns_nothing(self):
        me = mon("Snorlax", ["Return", "Earthquake", "Rest", "Self-Destruct"])
        foe = mon("Gengar", ["Thunderbolt"])
        a = decide(Situation(me, foe, bench=[]), DEX, TH, random.Random(1), Memory())
        self.assertIsNotNone(a)


class Switching(unittest.TestCase):
    def test_leaves_a_hopeless_matchup(self):
        """The cartridge stays in and dies; Thorton brings in what survives the hit."""
        me = mon("Zapdos", ["Thunderbolt", "Hidden Power Grass", "Rest", "Sleep Talk"], hp=0.4)
        foe = mon("Tyranitar", ["Rock Slide", "Earthquake", "Dragon Dance", "Hidden Power Bug"], boosts={"atk": 2, "spe": 2})
        bench = [mon("Skarmory", ["Spikes", "Drill Peck", "Toxic", "Protect"]), mon("Swampert", ["Surf", "Earthquake", "Ice Beam", "Protect"])]
        a = decide(Situation(me, foe, bench=bench, foe_bench_alive=5, turn=5, foe_used=("rockslide",)), DEX, TH, random.Random(2), Memory())
        n = decide(Situation(me, foe, bench=bench, foe_bench_alive=5, turn=5, foe_used=("rockslide",)), DEX, PERSONAS["noland"],
                   random.Random(2), Memory())
        self.assertEqual(n.kind, "move")
        self.assertEqual(a.kind, "switch", a)


if __name__ == "__main__":
    unittest.main()
