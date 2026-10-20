import unittest

from ou_builder import benchmark as bm


def g(team, persona, opp, won, mirror=False, name=None):
    return {"team": team, "persona": persona, "opp_persona": opp, "won": won, "result": "win" if won else "loss",
            "opponent": name or "", "mirror": mirror}


class TestBenchmark(unittest.TestCase):
    def setUp(self):
        self._old = bm.SPARRING
        bm.SPARRING = ("noland", "abr", "zinc")

    def tearDown(self):
        bm.SPARRING = self._old

    def test_partners_weigh_equally_whatever_the_game_counts(self):
        games = [g("A", "greedy", "noland", True)] * 2 + [g("A", "greedy", "noland", False)] * 8 \
            + [g("A", "greedy", "abr", True)] * 3 + [g("A", "greedy", "zinc", True)] * 3
        sc = bm.score(bm.tally(games, "team")["A"])
        self.assertAlmostEqual(sc, (0.2 + 1.0 + 1.0) / 3)                   # not 8/16

    def test_non_partners_mirrors_and_thin_data_are_ignored(self):
        games = [g("A", "greedy", "stall", True)] * 10 + [g("A", "greedy", "noland", True, mirror=True)] * 10 \
            + [g("A", "greedy", "noland", True)] * 2
        t = bm.tally(games, "team")
        self.assertEqual(bm.total_games(t["A"]), 2)
        self.assertIsNone(bm.score(t["A"]))

    def test_opponent_found_from_old_log_names(self):
        self.assertEqual(bm.opp_label({"opponent": "BotNoland"}), "noland")
        self.assertEqual(bm.opp_label({"opponent": "BotNoland3"}), "noland")
        self.assertEqual(bm.opp_label({"opponent": "fartgpt"}), "")

    def test_rescue_needs_enough_games_and_a_good_score(self):
        good = [g("A", "x", p, i % 3 != 0) for p in bm.SPARRING for i in range(6)]
        self.assertIsNotNone(bm.rescue(bm.tally(good, "team"), "A"))
        bad = [g("B", "x", p, i % 3 == 0) for p in bm.SPARRING for i in range(6)]
        self.assertIsNone(bm.rescue(bm.tally(bad, "team"), "B"))
        few = [g("C", "x", "noland", True)] * 5
        self.assertIsNone(bm.rescue(bm.tally(few, "team"), "C"))

    def test_report_mentions_partners(self):
        games = [g("A", "greedy", p, True) for p in bm.SPARRING for _ in range(5)]
        r = bm.report(games)
        self.assertIn("noland", r)
        self.assertIn("100%", r)


if __name__ == "__main__":
    unittest.main()
