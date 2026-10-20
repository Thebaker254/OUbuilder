import os
import tempfile
import unittest
from types import SimpleNamespace

from ou_builder import foemodel as fm
from ou_builder.brain import Action


def dist():
    return [(Action("move", "Earthquake", 1.0), 0.5), (Action("move", "Rock Slide", 0.8), 0.2), (Action("switch", "Skarmory", 0.5), 0.3)]


class TestFoeModel(unittest.TestCase):
    def tearDown(self):
        fm.ACTIVE = None

    def test_empty_model_changes_nothing(self):
        m = fm.FoeModel()
        d = dist()
        self.assertEqual(m.reweight(d, "tyranitar", 1.0), d)

    def test_learned_switcher_gets_more_switch_weight(self):
        m = fm.FoeModel()
        for _ in range(300):
            m.add("Tyranitar", "switch", 0.9)
        for _ in range(100):
            m.add("Tyranitar", "attack", 0.9)
        out = dict((a.name, p) for a, p in m.reweight(dist(), "tyranitar", 0.9))
        self.assertGreater(out["Skarmory"], 0.3 + 0.2)
        self.assertAlmostEqual(sum(out.values()), 1.0)
        self.assertGreater(out["Earthquake"], out["Rock Slide"])         # shape inside a kind is kept

    def test_thin_data_barely_moves_it(self):
        m = fm.FoeModel()
        for _ in range(3):
            m.add("Zapdos", "switch", 0.9)
        out = dict((a.name, p) for a, p in m.reweight(dist(), "zapdos", 0.9))
        self.assertLess(abs(out["Skarmory"] - 0.3), 0.08)

    def test_save_load_and_scan_once(self):
        d = tempfile.mkdtemp()
        rep = os.path.join(d, "replays")
        os.makedirs(rep)
        log = "\n".join(["|player|p1|A|1", "|player|p2|B|2", "|switch|p1a: X|Tyranitar, M|100/100", "|switch|p2a: Y|Skarmory, M|100/100",
                         "|turn|1", "|move|p1a: X|Earthquake|p2a: Y", "|move|p2a: Y|Spikes|p1a: X", "|turn|2", "|win|A"])
        open(os.path.join(rep, "g1.log"), "w").write(log)
        os.utime(os.path.join(rep, "g1.log"), (1, 1))
        path = os.path.join(d, "foe_model.json")
        m = fm.FoeModel(path)
        self.assertEqual(m.scan(rep), 1)
        self.assertEqual(m.scan(rep), 0)                         # read once only
        m.save()
        m2 = fm.FoeModel(path)
        self.assertEqual(m2.scan(rep), 0)
        self.assertEqual(m2.decisions, 2)
        self.assertGreater(m2.c_s["skarmory"]["hazard"], 0)
        self.assertIn("skarmory", m2.report(min_n=1))


if __name__ == "__main__":
    unittest.main()
