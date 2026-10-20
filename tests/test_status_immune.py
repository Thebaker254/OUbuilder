"""No status move into a foe whose shown ability blocks it (live: Flygon clicked Toxic again and again into an Immunity Snorlax)."""
import os
import sys
import unittest
from dataclasses import replace

sys.path.insert(0, os.path.dirname(__file__))
from test_brain import DEX, mon                                   # noqa: E402

from ou_builder import agents, rules                               # noqa: E402
from ou_builder.brain import PERSONAS, Situation, decide, score_moves   # noqa: E402


class StatusImmune(unittest.TestCase):
    def sit(self, ability):
        me = mon("Flygon", ["Earthquake", "Rock Slide", "Toxic", "Protect"])
        foe = mon("Snorlax", ["Body Slam"])
        foe = replace(foe, comb=replace(foe.comb, ability=ability))
        return Situation(me, foe, bench=[], foe_bench_alive=5, turn=6, foe_used=("bodyslam",))

    def test_brain_scores_toxic_zero_into_immunity(self):
        tox = {a.name: a.score for a in score_moves(self.sit("Immunity"), DEX, PERSONAS["greedy"])}.get("Toxic", 0.0)
        self.assertLessEqual(tox, 0.0)
        tox2 = {a.name: a.score for a in score_moves(self.sit("Thick Fat"), DEX, PERSONAS["greedy"])}.get("Toxic", 0.0)
        self.assertGreater(tox2, 0.0)

    def test_never_picked(self):
        import random
        for seed in range(20):
            a = decide(self.sit("Immunity"), DEX, PERSONAS["stall"], random.Random(seed))
            self.assertNotEqual(a.name, "Toxic")

    def test_rules_ban(self):
        self.assertTrue(rules.status_immune("toxic", self.sit("Immunity").foe))
        self.assertFalse(rules.status_immune("toxic", self.sit("Thick Fat").foe))
        self.assertTrue(rules.status_immune("thunderwave", replace(self.sit("Limber").foe)))

    def test_ability_read_from_the_battle_log(self):
        class Obs:
            events = [["", "move", "p1a: Flygon", "Toxic", "p2a: Lax"], ["", "-immune", "p2a: Lax", "[from] ability: Immunity"]]

        class Mon:
            species = "snorlax"

        class Battle:
            player_role = "p1"
            observations = {5: Obs()}
            current_observation = None
            opponent_team = {"p2: Lax": Mon()}
        self.assertEqual(agents.revealed_abilities(Battle()), {"snorlax": "Immunity"})


if __name__ == "__main__":
    unittest.main()
