import json, os, random, sys, tempfile, unittest
sys.path.insert(0, os.path.dirname(__file__))
from ou_builder import arena
from ou_builder.brain import PERSONAS, bot_name


def games(path, rows):
    with open(path, "w") as f:
        for team, persona, wins, losses, extra in rows:
            for i in range(wins + losses):
                f.write(json.dumps(dict({"team": team, "persona": persona, "won": i < wins, "result": "win" if i < wins else "loss"}, **extra)) + "\n")


class Gary(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.log = os.path.join(self.d.name, "games.jsonl")
        self.pool = [("a", "A"), ("b", "B"), ("c", "C")]

    def tearDown(self):
        self.d.cleanup()

    def test_persona(self):
        p = PERSONAS["gary"]
        self.assertEqual(bot_name("gary"), "BotGary")
        self.assertEqual(p.avatar, "blue-gen3two")
        self.assertTrue(p.best_team)
        self.assertEqual(p.fixed_team, "")

    def test_picks_best_rate_with_enough_games(self):
        games(self.log, [("a", "x", 20, 20, {}), ("b", "x", 30, 10, {}), ("c", "x", 5, 0, {})])      # c: 100% but only 5 games
        self.assertEqual(arena.best_team(self.pool, self.log)[0], "b")

    def test_garys_own_games_count_but_mirrors_do_not(self):
        games(self.log, [("a", "x", 20, 20, {}), ("b", "x", 15, 25, {}), ("b", "gary", 40, 0, {}), ("c", "x", 40, 0, {"mirror": True})])
        self.assertEqual(arena.best_team(self.pool, self.log)[0], "b")          # b: 55/80 with Gary's wins; c's mirror games ignored
        games(self.log, [("a", "x", 20, 20, {}), ("b", "x", 15, 25, {}), ("b", "gary", 0, 40, {})])
        self.assertEqual(arena.best_team(self.pool, self.log)[0], "a")          # Gary losing with b pulls it down

    def test_no_established_team_means_a_random_one(self):
        games(self.log, [("a", "x", 3, 7, {}), ("b", "x", 6, 4, {}), ("c", "x", 20, 0, {})])      # nobody has 30 games
        seen = {arena.best_team(self.pool, self.log, rng=random.Random(i))[0] for i in range(30)}
        self.assertGreater(len(seen), 1)
        empty = os.path.join(self.d.name, "none.jsonl")
        self.assertIn(arena.best_team(self.pool, empty, rng=random.Random(1))[0], "abc")

    def test_teams_not_in_the_pool_are_ignored(self):
        games(self.log, [("gone", "x", 40, 0, {}), ("a", "x", 20, 20, {})])
        self.assertEqual(arena.best_team(self.pool, self.log)[0], "a")

    def test_rotate_moves_gary_to_the_current_best_team(self):
        games(self.log, [("a", "x", 20, 20, {}), ("b", "x", 30, 10, {})])

        class Ctx:
            persona = PERSONAS["gary"]
            def set_team(self, t): self.t = t

        class Ag:
            username = "BotGary"; team_name = "a"; log_path = self.log; ctx = Ctx()
            def update_team(self, t): self.t = t
        ag = Ag()
        arena._rotate(ag, self.pool, 0, 0)
        self.assertEqual(ag.team_name, "b")
        self.assertEqual(ag.t, "B")


if __name__ == "__main__":
    unittest.main()
