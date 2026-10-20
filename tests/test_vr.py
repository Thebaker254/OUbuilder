"""Viability Rankings (vr.py): parsing a round, relevance, blending rounds, and the lab's use of them."""
import os
import tempfile
import unittest

from ou_builder import vr

CSV = """With Outliers,Rank,Average,A,B,C,D,diff rank,diff avg,,
Tyranitar,1,1,1,1,1,1,0,0,1,1
Skarmory,2,2.5,2,3,2,3,0,0,2,2
Ninetales,3,39,,,39,,NEW,NEW,NEW,NEW
Donphan,4,30,30,30,,,1,1,1,1
"""
OLD = """With Outliers,Average,A,B
Tyranitar,1,1,1
Donphan,50,50,50
"""


class VR(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        d = os.path.join(self.root, "data", "vr")
        os.makedirs(d)
        open(os.path.join(d, "ADV Viability Rankings - R2.csv"), "w").write(CSV)
        open(os.path.join(d, "ADV Viability Rankings - R1.csv"), "w").write(OLD)

    def test_parse(self):
        rs = vr.load(self.root)
        self.assertEqual([r.n for r in rs], [1, 2])
        r = rs[1]
        self.assertEqual(r.voters, ["A", "B", "C", "D"])                  # the diff columns are not voters
        self.assertEqual(r.entries["ninetales"].votes, 1)
        self.assertAlmostEqual(r.entries["tyranitar"].relevance, 1.0)
        self.assertLess(r.entries["ninetales"].relevance, 0.1)            # one voter of four is not a consensus
        self.assertEqual(r.entries["donphan"].rank, 3)                     # 2 of 4 voters at #30 beats 1 of 4 at #39

    def test_blend_and_report(self):
        rs = vr.load(self.root)
        rel = vr.current_relevance(rs)
        self.assertGreater(rel["donphan"], 0.1)
        self.assertEqual(vr.current_rank(rs)["tyranitar"], 1)
        text = vr.report(rs)
        self.assertIn("Tyranitar", text)
        self.assertIn("Rising", text) if len(rs) >= 3 else None

    def test_real_files(self):
        here = os.path.join(os.path.dirname(__file__), "..")
        rs = vr.load(here)
        if not rs:
            self.skipTest("no data/vr")
        self.assertEqual(vr.current_rank(rs)["tyranitar"], 1)

    def test_lab_skips_the_top(self):
        from ou_builder import lab
        rel, rank = lab.vr_maps(os.path.join(os.path.dirname(__file__), ".."))
        if not rel:
            self.skipTest("no data/vr")
        self.assertGreaterEqual(rel["skarmory"], lab.VR_TOP)               # not something the lab needs to discover


if __name__ == "__main__":
    unittest.main()


class ThreatBlend(unittest.TestCase):
    def test_vr_lifts_a_tournament_pick(self):
        from types import SimpleNamespace as NS
        from ou_builder.core_builder import threat_order
        ents = [NS(name="Tyranitar", usage=0.5), NS(name="Charizard", usage=0.10), NS(name="Dugtrio", usage=0.08)]
        st = NS(ranked=lambda: ents)
        plain = [e.name for e, _ in threat_order(st, None)]
        self.assertEqual(plain, ["Tyranitar", "Charizard", "Dugtrio"])
        mixed = [e.name for e, _ in threat_order(st, {"tyranitar": 0.99, "dugtrio": 0.8, "charizard": 0.3})]
        self.assertEqual(mixed, ["Tyranitar", "Dugtrio", "Charizard"])
