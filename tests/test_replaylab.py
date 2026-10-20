import unittest

from ou_builder import replaylab
from tests.test_behavior import LOG

LUCKY = """|player|p1|A|1
|player|p2|B|1
|start
|switch|p1a: Zapdos|Zapdos|100/100
|switch|p2a: Snorlax|Snorlax|100/100
|turn|1
|move|p1a: Zapdos|Thunderbolt|p2a: Snorlax
|-crit|p2a: Snorlax
|-damage|p2a: Snorlax|50/100
|-status|p2a: Snorlax|par
|move|p2a: Snorlax|Rock Slide|p1a: Zapdos
|-miss|p2a: Snorlax|p1a: Zapdos
|turn|2
|cant|p2a: Snorlax|par
|move|p1a: Zapdos|Thunderbolt|p2a: Snorlax
|-damage|p2a: Snorlax|0 fnt
|faint|p2a: Snorlax
|win|A
"""


class ReplayLab(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.res = replaylab.Res(".")

    def test_luck_counts(self):
        g = replaylab.read_game(LUCKY, self.res)
        L = g["luck"]
        self.assertEqual(L["p1"]["crit"][0], 1)
        self.assertAlmostEqual(L["p1"]["crit"][1], 2 / 16)
        self.assertEqual(L["p1"]["sec"][0], 1)              # Thunderbolt's 10% paralysis landed
        self.assertAlmostEqual(L["p1"]["sec"][1], 0.1)       # only the first hit could paralyse
        self.assertEqual(L["p2"]["miss"][0], 1)
        self.assertAlmostEqual(L["p2"]["miss"][1], 0.1)      # Rock Slide is 90% accurate
        self.assertEqual(L["p2"]["fullpara"][0], 1)
        self.assertEqual(g["winner"], "p1")

    def test_turns_and_levels(self):
        g = replaylab.read_game(LOG, self.res)
        self.assertEqual(g["turns"][0]["act"], {"p1": "tyranitar", "p2": "zapdos"})
        self.assertEqual(g["turns"][0]["do"]["p1"], ["switch", "swampert"])
        dec = replaylab.classify(g, self.res)
        self.assertTrue(dec)
        for d in dec:
            self.assertIn(d["match"], range(5))
            self.assertEqual(len(d["levels"]), 4)

    def test_ratings(self):
        games = []
        for k in range(6):
            g = replaylab.read_game(LOG, self.res)
            g["time"] = k
            games.append(g)
        r = replaylab.mon_ratings(games, {})
        self.assertGreater(r["swampert"]["elo"], replaylab.MON_START)   # always on the winning side
        self.assertLess(r["zapdos"]["elo"], replaylab.MON_START)


if __name__ == "__main__":
    unittest.main()
