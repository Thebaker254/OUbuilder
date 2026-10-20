import os
import random
import unittest
from dataclasses import replace
from types import SimpleNamespace as NS

from ou_builder.agents import Context, choose, species_with_pp, any_pp_left
from ou_builder.brain import PERSONAS, Situation, stall_break, STALL_BREAK, decide
from tests.test_agents import DEX, TEAM, battle, poke
from tests.test_brain import mon


def mv(i, pp):
    return NS(id=i, current_pp=pp)


class StruggleSwitch(unittest.TestCase):
    def ctx(self):
        return Context(DEX, TEAM, None, PERSONAS["greedy"], random.Random(1))

    def b(self, bench_pp):
        spent = NS(species="lanturn", fainted=False, moves={"a": mv("surf", 0)})
        sk = NS(species="skarmory", fainted=False, moves={"b": mv("drillpeck", bench_pp)})
        return battle(available_moves=[NS(id="struggle")], team={"l": spent, "s": sk}, available_switches=[poke("skarmory")])

    def test_leaves_struggle_for_a_mon_with_pp(self):
        r = choose(self.ctx(), self.b(8))
        self.assertEqual((r[0], r[1].species), ("switch", "skarmory"))

    def test_struggles_when_nobody_has_pp(self):
        r = choose(self.ctx(), self.b(0))
        self.assertEqual((r[0], r[1].id), ("move", "struggle"))

    def test_unseen_bench_moves_count_as_pp(self):
        sk = NS(species="skarmory", fainted=False, moves={})
        b = battle(team={"s": sk})
        self.assertTrue(any_pp_left(b))
        self.assertEqual(species_with_pp(b), {"skarmory"})


class StallBreaker(unittest.TestCase):
    def sit(self, stall, **kw):
        me = mon("Blissey", ["Seismic Toss", "Soft-Boiled"], evs="252 HP")
        foe = mon("Blissey", ["Seismic Toss", "Soft-Boiled"], evs="252 HP")
        bench = [mon("Tyranitar", ["Earthquake", "Crunch", "Rock Slide", "Fire Blast"], nature="Adamant", evs="252 Atk")]
        return Situation(me, foe, bench=bench, turn=60, stall_turns=stall, **kw)

    def hits(self, sit, n=200):
        return sum(1 for s in range(n) if stall_break(sit, DEX, random.Random(s)) is not None)

    def test_nothing_before_the_threshold(self):
        self.assertEqual(self.hits(self.sit(STALL_BREAK - 1)), 0)

    def test_switches_to_a_mon_that_does_damage_and_grows_over_time(self):
        early, late = self.hits(self.sit(STALL_BREAK)), self.hits(self.sit(STALL_BREAK + 40))
        self.assertGreater(early, 10)
        self.assertGreater(late, early)
        a = stall_break(self.sit(STALL_BREAK + 60), DEX, random.Random(1)) or stall_break(self.sit(STALL_BREAK + 60), DEX, random.Random(2))
        self.assertEqual((a.kind, a.name), ("switch", "Tyranitar"))

    def test_no_back_to_back_switches(self):
        self.assertEqual(self.hits(self.sit(STALL_BREAK + 40, switch_streak=1)), 0)

    def test_no_switch_when_the_bench_does_no_better(self):
        s = self.sit(STALL_BREAK + 40)
        s = replace(s, bench=[mon("Skarmory", ["Spikes", "Roar"])])
        self.assertEqual(self.hits(s), 0)

    def test_every_bot_type_uses_it(self):
        s = self.sit(STALL_BREAK + 60)
        for name in ("noland", "greedy", "spenser"):
            got = {decide(s, DEX, PERSONAS[name], random.Random(i)).kind for i in range(40)}
            self.assertIn("switch", got, name)


if __name__ == "__main__":
    unittest.main()
