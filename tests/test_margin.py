import os
import random
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))
from dataclasses import replace
from ou_builder import botevo, margin
from ou_builder import cartridge as cart
from ou_builder.avatars import is_evolved
from ou_builder.brain import PERSONAS, Situation
from test_brain import DEX, mon
from test_liveevo import Env


class TestMarginScore(unittest.TestCase):
    def test_wins_always_beat_losses_and_bigger_is_better(self):
        wins = [margin.game_score(True, a, 0) for a in range(1, 7)]
        losses = [margin.game_score(False, 0, f) for f in range(1, 7)]
        self.assertEqual(wins, sorted(wins))
        self.assertEqual(losses, sorted(losses, reverse=True))        # a close loss is better than a blowout
        self.assertGreater(min(wins), max(losses))
        self.assertAlmostEqual(wins[-1], 1.0)
        self.assertAlmostEqual(losses[-1], 0.0)

    def test_every_step_up_is_rewarded(self):
        wins = [margin.game_score(True, a, 0) for a in range(1, 7)]
        for lo, hi in zip(wins, wins[1:]):
            self.assertGreater(hi - lo, 0.03)                # 5-0 beats 4-0 beats 3-0 ... by a real margin
        self.assertAlmostEqual(wins[0], 0.80)
        self.assertAlmostEqual(wins[-1], 1.00)

    def test_draw_and_missing_data_fall_back_to_plain(self):
        self.assertEqual(margin.game_score(None, 3, 3), 0.5)
        self.assertEqual(margin.game_score(True, None, None), 1.0)
        self.assertEqual(margin.game_score(False, None, None), 0.0)
        self.assertEqual(margin.game_score(True, 1, 0, weight=0), 1.0)


class TestNolandMutation(unittest.TestCase):
    def test_norman_parents_noland_does_not(self):
        self.assertIn("norman", botevo.BASES)
        self.assertNotIn("noland", botevo.BASES)
        e = Env(bot_pop=6)
        self.assertTrue(e.live.mutable_bot("norman"))
        self.assertFalse(e.live.mutable_bot("noland"))
        self.assertFalse(e.live.mutable_bot("lookahead"))
        e.live.bots["active"]["noland03"] = {"base": "noland", "params": botevo.params_of(PERSONAS["noland"])}
        self.assertFalse(e.live.mutable_bot("noland03"))             # an existing Noland-family bot has no children either
        e.live.bots["active"]["norman00"] = {"base": "norman", "params": botevo.params_of(PERSONAS["norman"])}
        self.assertTrue(e.live.mutable_bot("norman00"))

    def test_variant_stays_a_cartridge_bot_without_noland_avatar(self):
        info = {"base": "noland", "params": botevo.params_of(PERSONAS["noland"])}
        p = botevo.make_persona("ev1x1", info)
        self.assertTrue(p.cartridge)
        self.assertEqual(p.avatar, "")
        from types import SimpleNamespace
        self.assertTrue(is_evolved(SimpleNamespace(ctx=SimpleNamespace(persona=p))))

    def test_cart_mix_only_mutates_for_cartridge_variants(self):
        plain = botevo.params_of(PERSONAS["greedy"])
        self.assertNotIn("cart_mix", botevo.mutable_keys(plain))
        self.assertIn("cart_mix", botevo.mutable_keys(botevo.params_of(PERSONAS["noland"])))
        rng = random.Random(3)
        seen = set()
        for _ in range(200):
            _, ch = botevo.mutate_params(botevo.params_of(PERSONAS["noland"]), rng, 1.5)
            seen.update(c.split()[0] for c in ch)
        self.assertIn("cart_mix", seen)
        for _ in range(200):
            _, ch = botevo.mutate_params(plain, rng, 1.5)
            self.assertFalse(any(c.startswith("cart_mix") for c in ch))

    def test_cart_mix_zero_never_uses_the_cartridge(self):
        me, foe = mon("Lanturn", ["Thunderbolt", "Surf"]), mon("Snorlax", ["Return"])
        p = replace(PERSONAS["noland"], cart_mix=0.0)
        for i in range(10):
            a = cart.cartridge_decide(Situation(me, foe), DEX, p, random.Random(i))
            self.assertNotIn("cartridge", a.why)
        a = cart.cartridge_decide(Situation(me, foe), DEX, PERSONAS["noland"], random.Random(1))
        self.assertIn("cartridge", a.why)

    def test_set_sparring(self):
        from ou_builder import benchmark as bm
        old = bm.SPARRING
        try:
            self.assertEqual(bm.set_sparring(["zinc", "abr", "nonsense", "zinc"]), ["zinc", "abr"])
            self.assertEqual(bm.set_sparring([]), ["zinc", "abr"])        # too few: unchanged
        finally:
            bm.SPARRING = old

    def test_set_bases(self):
        old = botevo.BASES
        try:
            self.assertEqual(botevo.set_bases(["greedy", "noland", "nonsense", "lookahead"]), ["greedy", "noland"])
            e = Env(bot_pop=6)
            made = botevo.seed({"active": {}, "retired": {}}, 8, 1, random.Random(1))
            self.assertEqual(len(made), 8)
        finally:
            botevo.BASES = old


class TestNarrowWins(unittest.TestCase):
    def run_window(self, alive):
        e = Env(bot_pop=6)
        info = {"mine_alive": alive, "foe_alive": 0}
        for won in [True] * 8 + [False] * 2:
            e.live.on_game("greedy", e.names[0], won, info if won else {"mine_alive": 0, "foe_alive": 3})
        return e, e.live.drain_events()[0]

    def test_narrow_winner_gets_a_mutated_child(self):
        e, spawn = self.run_window(1)
        self.assertEqual(len(spawn), 1)
        self.assertIn("narrow", e.live.bots["active"][spawn[0]]["why"])

    def test_comfortable_winner_does_not(self):
        e, spawn = self.run_window(5)
        self.assertEqual(spawn, [])

    def test_report_lists_average_left(self):
        e, _ = self.run_window(3)
        self.assertIn("greedy", e.live.margin_report())
        self.assertIn("3.00", e.live.margin_report())


if __name__ == "__main__":
    unittest.main()
