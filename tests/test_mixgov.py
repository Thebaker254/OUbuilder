import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))
from collections import Counter
from ou_builder import mixgov, promine
from ou_builder.brain import Action
from ou_builder.predict import Memory
from test_promine import game


class TestMixGov(unittest.TestCase):
    def setUp(self):
        promine.ACTIVE = None

    def ranked(self):
        return [Action("move", "Earthquake", 0.80), Action("move", "Spikes", 0.62, "lay spikes"), Action("switch", "Blissey", 0.55),
                Action("move", "Rest", 0.20)]

    def test_quiet_until_enough_turns(self):
        m = Memory()
        m.mixc = Counter(attack=4)
        self.assertEqual([a.name for a in mixgov.nudge(self.ranked(), m)][0], "Earthquake")

    def test_nudges_near_plays_when_over_attacking(self):
        m = Memory()
        m.mixc = Counter(attack=9, switch=1)
        out = mixgov.nudge(self.ranked(), m)
        by = {a.name: a.score for a in out}
        self.assertGreater(by["Spikes"], 0.62)
        self.assertGreater(by["Blissey"], 0.55)
        self.assertEqual(by["Rest"], 0.20)                    # far from the best: untouched
        self.assertEqual(by["Earthquake"], 0.80)
        self.assertLessEqual(by["Spikes"] - 0.62, mixgov.MAX_LIFT + 1e-9)

    def test_does_not_override_a_clear_best_play(self):
        m = Memory()
        m.mixc = Counter(attack=10)
        r = [Action("move", "Earthquake", 1.6), Action("move", "Spikes", 0.62)]
        self.assertEqual(mixgov.nudge(r, m)[0].name, "Earthquake")

    def test_record_counts_kinds(self):
        m = Memory()
        mixgov.STATS.clear()
        mixgov.record(m, "greedy", Action("move", "Spikes"))
        mixgov.record(m, "greedy", Action("switch", "Blissey"))
        mixgov.record(m, "greedy", Action("move", "Earthquake"))
        self.assertEqual(m.mixc, Counter(hazard=1, switch=1, attack=1))
        self.assertEqual(mixgov.STATS["greedy"]["switch"], 1)

    def test_targets_from_pro_replays_when_enough(self):
        u = promine.ProUse()
        self.assertEqual(mixgov.targets(), mixgov.DEFAULT)
        for _ in range(30):
            u.add_log(game())
        promine.ACTIVE = u
        self.assertNotEqual(mixgov.targets(), mixgov.DEFAULT)
        self.assertIn("attack", mixgov.targets())

    def test_pro_mix_skips_forced_switches(self):
        extra = "|move|p1a: Skarmory|Drill Peck|p2a: Snorlax\n|faint|p2a: Snorlax\n|switch|p2a: Zapdos|Zapdos, L100|100/100\n|turn|4\n|switch|p1a: Blissey|Blissey, L100, F|100/100"
        u = promine.ProUse()
        u.add_log(game(extra=extra))
        self.assertEqual(u.mix["switch"], 1)                  # only the voluntary one


if __name__ == "__main__":
    unittest.main()
