"""Truant (Slaking): which turns it loafs, and what the bots do about it."""
import os
import random
import sys
import unittest
from dataclasses import replace

from ou_builder.calc import combatant_from_set                         # noqa: E402
from ou_builder.dex import Dex                                         # noqa: E402
from ou_builder.sets import parse_set                                  # noqa: E402
from ou_builder.brain import MonView                                   # noqa: E402

DEX = Dex.load(os.path.join(os.path.dirname(__file__), "..", "data", "dex.json"))


def mon(species, moves, item="Leftovers", ability="", hp=1.0):
    txt = f"{species} @ {item}\n" + (f"Ability: {ability}\n" if ability else "") + "".join(f"- {m}\n" for m in moves)
    return MonView(combatant_from_set(DEX, parse_set(txt)), hp_frac=hp, usable_moves=list(moves))

from ou_builder import globalrules as g                                # noqa: E402
from ou_builder.agents import truant_loafing                           # noqa: E402
from ou_builder.brain import PERSONAS, Action, Situation, decide       # noqa: E402
from ou_builder.predict import Memory                                  # noqa: E402

P = PERSONAS["greedy"]


class Turns(unittest.TestCase):
    def loaf(self, *lines):
        return truant_loafing(None, "p1", "Slaking", list(lines))

    def test_pattern(self):
        self.assertFalse(self.loaf("|switch|p1a: Slaking|Slaking|100/100", "|turn|1"))                      # a lead acts
        self.assertTrue(self.loaf("|move|p1a: Slaking|Return|p2a: X", "|upkeep", "|turn|2"))               # after acting: loafs
        self.assertFalse(self.loaf("|cant|p1a: Slaking|ability: Truant", "|turn|3"))                       # after loafing: acts
        self.assertFalse(self.loaf("|turn|5", "|switch|p1a: Slaking|Slaking|100/100", "|move|p2a: X|Surf|p1a: Slaking",
                                   "|upkeep", "|turn|6"))                                                   # switched in: acts next
        self.assertTrue(self.loaf("|turn|5", "|faint|p1a: Y", "|upkeep", "|switch|p1a: Slaking|Slaking|100/100", "|turn|6"))  # after a faint

    def test_sim_follows_the_same_rule(self):
        from ou_builder.sim import Battle
        from ou_builder.brain import Action as A
        slak = "Slaking @ Choice Band\nAbility: Truant\n- Return\n"
        other = "Skarmory @ Leftovers\nEVs: 252 HP / 252 Def\nImpish Nature\n- Rest\n- Protect\n"
        seen = []

        def p0(sit, forced=False):
            seen.append(sit.me_loafing)
            return A("move", "Return")

        def p1(sit, forced=False):
            return A("move", "Protect" if sit.turn % 2 else "Rest")
        b = Battle(DEX, slak, other, p0, p1, random.Random(1), max_turns=5)
        b.run()
        self.assertEqual(seen[:4], [False, True, False, True])


class Play(unittest.TestCase):
    def test_free_turn_against_a_loafing_foe(self):
        me = mon("Skarmory", ["Spikes", "Drill Peck", "Toxic", "Roar"])
        foe = mon("Slaking", ["Return", "Earthquake"])
        bench = [mon("Gengar", ["Thunderbolt"])]
        sit = Situation(me, foe, bench=bench, foe_bench_alive=5, turn=3, foe_loafing=True)
        a = decide(sit, DEX, P, random.Random(1), Memory())
        self.assertEqual(a.kind, "move")
        self.assertIn(a.name, ("Spikes", "Toxic"))

    def test_our_slaking_leaves_on_its_loafing_turn(self):
        me = mon("Slaking", ["Return", "Earthquake", "Shadow Ball", "Focus Punch"], item="Choice Band", ability="Truant")
        foe = mon("Swampert", ["Surf", "Earthquake"])
        bench = [mon("Skarmory", ["Spikes", "Drill Peck"]), mon("Zapdos", ["Thunderbolt"])]
        sit = Situation(me, foe, bench=bench, foe_bench_alive=5, turn=4, me_loafing=True)
        a = decide(sit, DEX, P, random.Random(1), Memory())
        self.assertEqual(a.kind, "switch", a)
        b = decide(replace(sit, me_loafing=False), DEX, P, random.Random(1), Memory())
        self.assertEqual(b.kind, "move")



class LadderReset(unittest.TestCase):
    def test_overnight_form_has_the_box(self):
        page = open(os.path.join(os.path.dirname(__file__), "..", "ou_builder", "web", "index.html"), encoding="utf-8").read()
        self.assertIn('id="evResetLadder"', page)
        self.assertIn('["reset_ladder","evResetLadder"]', page)        # remembered with the other run settings



if __name__ == "__main__":
    unittest.main()
