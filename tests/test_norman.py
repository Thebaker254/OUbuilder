import random
import unittest
from dataclasses import replace

from ou_builder import arena, botevo, benchmark
from ou_builder.brain import PERSONAS, is_evolved_name, bot_name


class Names(unittest.TestCase):
    def test_hex_names_count_up_per_parent(self):
        bots = {"active": {}, "retired": {}}
        got = []
        for _ in range(18):
            n = botevo._new_name(bots, "stall")
            bots["active"][n] = {}
            got.append(n)
        self.assertEqual(got[:3], ["stall00", "stall01", "stall02"])
        self.assertEqual(got[15:17], ["stall0f", "stall10"])
        self.assertEqual(botevo._new_name(bots, "greedy"), "greedy00")
        self.assertEqual(botevo.nick_of("stall0f"), "Stall0f")

    def test_retired_names_are_not_reused(self):
        bots = {"active": {}, "retired": {"greedy00": {}}}
        self.assertEqual(botevo._new_name(bots, "greedy"), "greedy01")

    def test_born_bot_is_flagged_and_logs_in_under_its_name(self):
        bots = {"active": {}, "retired": {}}
        made = botevo.seed(bots, 3, 1, random.Random(1))
        botevo.register(bots)
        try:
            for n in made:
                self.assertTrue(PERSONAS[n].evolved)
                self.assertTrue(is_evolved_name(n))
                self.assertEqual(bot_name(n), "Bot" + n.capitalize())
                self.assertFalse(arena.is_preset(type("A", (), {"ctx": type("C", (), {"persona": PERSONAS[n]})()})()))
        finally:
            for n in made:
                PERSONAS.pop(n, None)

    def test_presets_and_old_names(self):
        self.assertFalse(is_evolved_name("gary"))
        self.assertFalse(is_evolved_name("lookahead"))
        self.assertTrue(is_evolved_name("ev3x2"))


class Norman(unittest.TestCase):
    def test_persona_is_neutral(self):
        p = PERSONAS["norman"]
        self.assertEqual((p.attack_bias, p.status_bias, p.switch_bias, p.boom_bias), (1.0, 1.0, 1.0, 1.0))
        self.assertEqual((p.avatar, p.nick, p.pro_bias, p.fav), ("norman-gen3", "Norman", 0.0, ()))
        self.assertTrue(p.even_team)
        self.assertIn("norman", botevo.BASES)
        self.assertEqual(benchmark.SPARRING, ("norman",))
        self.assertNotIn("slop", PERSONAS)
        self.assertNotIn("tigersuit", PERSONAS)

    def test_variants_of_norman_pick_a_sticky_team_not_the_even_one(self):
        v = botevo.make_persona("norman00", {"base": "norman", "params": botevo.params_of(PERSONAS["norman"])})
        self.assertFalse(v.even_team)

    def test_team_closest_to_even(self):
        import json, os, tempfile
        d = tempfile.mkdtemp()
        log = os.path.join(d, "games.jsonl")
        rows = []
        for team, wins, n in (("hi", 45, 60), ("even", 31, 60), ("low", 10, 60), ("thin", 1, 5)):
            rows += [{"team": team, "won": i < wins, "persona": "greedy"} for i in range(n)]
        with open(log, "w") as fh:
            fh.write("\n".join(json.dumps(r) for r in rows))
        pool = [(n, n + "-text") for n in ("hi", "even", "low", "thin")]
        self.assertEqual(arena.even_team(pool, log)[0], "even")
        self.assertEqual(arena.rate_team(PERSONAS["norman"], pool, log)[0], "even")
        self.assertEqual(arena.rate_team(PERSONAS["gary"], pool, log)[0], "hi")
        self.assertIn(arena.even_team(pool, os.path.join(d, "none.jsonl"), rng=random.Random(1))[0], {"hi", "even", "low", "thin"})


if __name__ == "__main__":
    unittest.main()
