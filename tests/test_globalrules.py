"""Logic from the custom bots made global (globalrules.py)."""
import os
import random
import sys
import unittest
from dataclasses import replace

sys.path.insert(0, os.path.dirname(__file__))
from test_brain import DEX, mon                                       # noqa: E402

from ou_builder import globalrules as g                                # noqa: E402
from ou_builder.brain import PERSONAS, Action, Situation, decide, pick_forced_switch, score_switches   # noqa: E402
from ou_builder.predict import Memory                                  # noqa: E402

P = PERSONAS["greedy"]


class Facts(unittest.TestCase):
    def test_never_switches_into_death_by_spikes(self):
        me = mon("Zapdos", ["Thunderbolt"], hp=0.2)
        foe = mon("Tyranitar", ["Rock Slide", "Earthquake"])
        low = mon("Swampert", ["Earthquake", "Surf"], hp=0.2)                 # 3 layers = 25%: dies on the way in
        sit = Situation(me, foe, bench=[low], my_spikes=3, foe_bench_alive=3)
        self.assertEqual([a.name for a in score_switches(sit, DEX, P, 1.0)], [])
        self.assertNotEqual(pick_forced_switch(Situation(me, foe, bench=[low, mon("Skarmory", ["Spikes"])], my_spikes=3), DEX, P), "Swampert")

    def test_flying_takes_no_spikes(self):
        sit = Situation(mon("Zapdos", ["Thunderbolt"]), mon("Tyranitar", ["Rock Slide"]), my_spikes=3)
        self.assertEqual(g.entry_cost(sit, mon("Skarmory", ["Spikes"])), 0.0)
        self.assertAlmostEqual(g.entry_cost(sit, mon("Swampert", ["Surf"])), 0.25)

    def test_resting_foe_is_a_free_turn(self):
        mem = Memory()
        me = mon("Gyarados", ["Dragon Dance", "Earthquake", "Hidden Power Flying", "Double-Edge"])
        bench = [mon("Skarmory", ["Spikes", "Drill Peck"])]
        foe = mon("Claydol", ["Earthquake", "Rest"], status="slp")
        sit = Situation(me, foe, bench=bench, foe_bench_alive=4, turn=6, foe_last_move="rest", foe_used=("rest",))
        a = decide(sit, DEX, P, random.Random(1), mem)
        self.assertEqual(a.kind, "move")
        self.assertEqual(a.name, "Dragon Dance")

    def test_last_resort_instead_of_random(self):
        me = mon("Skarmory", ["Roar", "Spikes"])
        sit = Situation(me, mon("Claydol", ["Earthquake"]), foe_bench_alive=0, foe_spikes=3)
        a = decide(sit, DEX, PERSONAS["greedy"], random.Random(1), Memory())
        self.assertIsNotNone(a)

    def test_fallback_uses_thortons_scoring(self):
        me = mon("Blissey", ["Toxic", "Soft-Boiled", "Seismic Toss", "Aromatherapy"], hp=0.4)
        sit = Situation(me, mon("Skarmory", ["Drill Peck"]), foe_bench_alive=3)
        a = g.last_resort(sit, DEX, Memory(), random.Random(1))
        self.assertEqual(a.kind, "move")
        self.assertIn("Thorton", a.why)
        self.assertNotEqual(a.name, "Toxic")                 # Skarmory is Steel: Toxic cannot work

    def test_phaze_at_plus_one(self):
        from ou_builder import movelogic as ml
        me = mon("Skarmory", ["Roar", "Drill Peck"])
        foe = mon("Tyranitar", ["Dragon Dance", "Rock Slide"], boosts={"atk": 1})
        sit = Situation(me, foe, foe_bench_alive=4)
        self.assertGreater(ml.score_phaze(sit, DEX, P)[1], 0.3)
        self.assertLess(ml.score_phaze(sit, DEX, replace(P, off=("phaze",)))[1], 0.3)

    def test_no_scouting_protect_into_a_setup_lead(self):
        from ou_builder import movelogic as ml
        me = mon("Lanturn", ["Protect", "Surf"])
        foe = mon("Tyranitar", ["Dragon Dance", "Rock Slide", "Earthquake"])
        sit = Situation(me, foe, foe_bench_alive=5, turn=1)
        self.assertLess(ml.score_protect(sit, DEX, P, "protect")[1], ml.score_protect(sit, DEX, replace(P, off=("protect",)), "protect")[1])


class Style(unittest.TestCase):
    def test_wall_breaker_raises_the_switch(self):
        me = mon("Blissey", ["Seismic Toss", "Soft-Boiled"])
        foe = mon("Blissey", ["Seismic Toss", "Soft-Boiled"])
        tar = mon("Tyranitar", ["Rock Slide", "Earthquake", "Focus Punch"], evs="252 Atk")
        sit = Situation(me, foe, bench=[tar], foe_bench_alive=3, turn=20, foe_used=("softboiled",))
        ranked = [Action("move", "Seismic Toss", 0.5, "damage"), Action("switch", "Tyranitar", 0.3, "switch")]
        out = g.style(ranked, sit, DEX, P, Memory())
        self.assertEqual(out[0].name, "Tyranitar")

    def test_natural_cure_after_three_poisoned_turns(self):
        mem = Memory()
        me = replace(mon("Blissey", ["Seismic Toss", "Soft-Boiled"], hp=0.4, status="tox"))
        me = replace(me, comb=replace(me.comb, ability="Natural Cure"))
        sit = Situation(me, mon("Skarmory", ["Drill Peck"]), bench=[mon("Swampert", ["Earthquake"])], foe_bench_alive=3)
        ranked = [Action("move", "Soft-Boiled", 0.6, "recover")]
        for i in range(2):
            self.assertEqual(g.style(ranked, sit, DEX, P, mem)[0].kind, "move")
        self.assertEqual(g.style(ranked, sit, DEX, P, mem)[0].kind, "switch")

    def test_sure_move_when_a_miss_is_fatal(self):
        me = mon("Lanturn", ["Hydro Pump", "Surf"], hp=0.2)
        foe = mon("Tyranitar", ["Earthquake", "Rock Slide"], hp=0.5)
        sit = Situation(me, foe, foe_bench_alive=3)
        ranked = [Action("move", "Hydro Pump", 0.8, "damage"), Action("move", "Surf", 0.7, "damage")]
        out = g.style(ranked, sit, DEX, P, Memory())
        self.assertEqual(out[0].name, "Surf")


if __name__ == "__main__":
    unittest.main()
