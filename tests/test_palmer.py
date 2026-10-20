import os, sys, unittest
sys.path.insert(0, os.path.dirname(__file__))
from test_gary import games
from test_brain import DEX, mon
from ou_builder import arena
from ou_builder.brain import PERSONAS, Situation, bot_name, decide
from ou_builder.predict import Memory
import random, tempfile


class Palmer(unittest.TestCase):
    def test_persona_is_noland_logic_with_garys_team_choice(self):
        p, n, g = PERSONAS["palmer"], PERSONAS["noland"], PERSONAS["gary"]
        self.assertEqual(bot_name("palmer"), "BotPalmer")
        self.assertEqual(p.avatar, "palmer")
        self.assertTrue(p.cartridge and p.best_team)
        self.assertEqual(p.fixed_team, "")
        for f in ("mixup", "explore", "noise", "predict", "cartridge"):          # same battle settings as Noland
            self.assertEqual(getattr(p, f), getattr(n, f), f)
        self.assertTrue(g.best_team and not g.cartridge)

    def test_decides_like_noland(self):
        me = mon("Snorlax", ["Return", "Earthquake", "Rest", "Self-Destruct"])
        foe = mon("Gengar", ["Thunderbolt"])
        a = decide(Situation(me, foe, bench=[]), DEX, PERSONAS["palmer"], random.Random(1), Memory())
        b = decide(Situation(me, foe, bench=[]), DEX, PERSONAS["noland"], random.Random(1), Memory())
        self.assertEqual((a.kind, a.name), (b.kind, b.name))

    def test_plays_the_best_team_after_every_game(self):
        d = tempfile.mkdtemp()
        log = os.path.join(d, "g.jsonl")
        games(log, [("a", "x", 20, 20, {}), ("b", "x", 30, 10, {})])

        class Ctx:
            persona = PERSONAS["palmer"]
            def set_team(self, t): pass

        class Ag:
            username = "BotPalmer"; team_name = "a"; log_path = log; ctx = Ctx()
            def update_team(self, t): self.t = t
        ag = Ag()
        arena._rotate(ag, [("a", "A"), ("b", "B")], 0, 0)
        self.assertEqual(ag.team_name, "b")

    def test_is_in_the_default_agent_lists(self):
        from ou_builder import cli
        page = open(os.path.join(os.path.dirname(cli.__file__), "web", "index.html"), encoding="utf-8").read()
        self.assertIn('"gary","palmer"', page)
        self.assertIn("gary,palmer", open(cli.__file__, encoding="utf-8").read())


if __name__ == "__main__":
    unittest.main()
