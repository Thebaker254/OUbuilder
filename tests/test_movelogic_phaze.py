import unittest
from test_brain import DEX, mon
from ou_builder.brain import Situation
from ou_builder import movelogic as ml


class PhazeScore(unittest.TestCase):
    def sc(self, spikes=0, alive=5, seen=0):
        foe = mon("Snorlax", ["Body Slam"]); me = mon("Skarmory", ["Roar"])
        bench = [mon("Blissey", ["Softboiled"]) for _ in range(seen)]
        sit = Situation(me=me, foe=foe, foe_bench_alive=alive, foe_bench=bench, foe_spikes=spikes)
        return ml.score_phaze(sit, DEX, None)[1]

    def test_more_layers_higher(self):
        a, b, c = self.sc(0, 3, 3), self.sc(1, 3, 3), self.sc(3, 3, 3)
        self.assertLess(a, b); self.assertLess(b, c)

    def test_more_unrevealed_higher(self):
        self.assertLess(self.sc(0, 5, 5), self.sc(0, 5, 3))
        self.assertLess(self.sc(0, 5, 3), self.sc(0, 5, 0))

    def test_unrevealed_matters_more_with_spikes(self):
        gain0 = self.sc(0, 5, 0) - self.sc(0, 5, 5)
        gain3 = self.sc(3, 5, 0) - self.sc(3, 5, 5)
        self.assertGreater(gain3, gain0)
