import unittest
from ou_builder import pace


def g(p, t, turns=20, won=True, opp="ev1x1"):
    return {"persona": p, "t": t, "turns": turns, "won": won, "opp_persona": opp}


class Pace(unittest.TestCase):
    def test_waiting_bot_has_long_gap_same_turns(self):
        recs = [g("noland", 1000 + i * 400) for i in range(10)] + [g("palmer", 1000 + i * 100) for i in range(40)]
        txt = pace.report(recs)
        nl = [l for l in txt.splitlines() if l.strip().startswith("noland")][0].split()
        pl = [l for l in txt.splitlines() if l.strip().startswith("palmer")][0].split()
        self.assertEqual(nl[1], "10")
        self.assertEqual(nl[5], "400")
        self.assertEqual(pl[5], "100")
        self.assertEqual(nl[4], pl[4])

    def test_empty(self):
        self.assertIn("No games", pace.report([]))


if __name__ == "__main__":
    unittest.main()
