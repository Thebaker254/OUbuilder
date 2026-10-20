"""The compiled Pokemon Emerald trainer AI (emerald_ai.json) and its interpreter (emerald_ai.py)."""
import os
import random
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from test_brain import DEX, mon
from ou_builder import emerald_ai as E
from ou_builder.brain import Situation


def deltas(me, foe, move, script, runs=60, slots=None, **kw):
    """Set of score changes the named script gave `move` over many dice rolls (`slots` = the whole moveset, when it matters)."""
    seen = set()
    for s in range(runs):
        r = E.Run(Situation(me, foe, **kw), DEX, random.Random(s), E.data())
        r.slots = list(slots or [move])
        i = r.slots.index(move)
        r.run_script(script, i)
        seen.add(r.score[i] - 100)
    return seen


class Compiled(unittest.TestCase):
    def test_data_present(self):
        d = E.data()
        self.assertIsNotNone(d)
        self.assertGreater(len(d["scripts"]["prog"]), 1500)
        self.assertGreater(len(d["moves"]), 340)
        for name in ("AI_CheckBadMove", "AI_TryToFaint", "AI_CheckViability"):
            self.assertIn(name, d["scripts"]["labels"])

    def test_every_script_command_is_implemented(self):
        import inspect
        src = inspect.getsource(E.Run.run_script)
        for op in E.data()["scripts"]["ops"]:
            self.assertIn('"%s"' % op, src, op)

    def test_game_move_ids(self):
        self.assertIsNotNone(E.game_move("leer"))
        self.assertEqual(E.game_move("hiddenpowerice"), E.game_move("hiddenpowerfire"))
        self.assertIsNotNone(E.game_move("softboiled"))
        self.assertIsNotNone(E.game_move("doubleedge"))


class Leer(unittest.TestCase):
    """The worked example: Leer (Basic / Strong / Expert rules from the game's script)."""

    def test_basic_target_defense_at_minimum(self):
        me = mon("Lanturn", ["Leer"])
        foe = mon("Snorlax", ["Return"], boosts={"def": -6})
        self.assertEqual(deltas(me, foe, "Leer", "AI_CheckBadMove"), {-10})

    def test_basic_clear_body(self):
        me = mon("Lanturn", ["Leer"])
        foe = mon("Metagross", ["Meteor Mash"])
        self.assertEqual(deltas(me, foe, "Leer", "AI_CheckBadMove"), {-10})

    def test_basic_ordinary_target(self):
        me = mon("Lanturn", ["Leer"])
        foe = mon("Snorlax", ["Return"])
        self.assertEqual(deltas(me, foe, "Leer", "AI_CheckBadMove"), {0})

    def test_expert_low_target_hp(self):
        me = mon("Lanturn", ["Leer"])
        foe = mon("Snorlax", ["Return"], hp=0.5)
        self.assertEqual(deltas(me, foe, "Leer", "AI_CheckViability"), {-2})

    def test_expert_chance_when_user_is_hurt(self):
        me = mon("Lanturn", ["Leer"], hp=0.5)
        foe = mon("Snorlax", ["Return"])
        got = deltas(me, foe, "Leer", "AI_CheckViability", runs=300)
        self.assertEqual(got, {0, -2})                   # 80.5% (206/256) of the time -2, otherwise nothing

    def test_expert_healthy_everything(self):
        me = mon("Lanturn", ["Leer"])
        foe = mon("Snorlax", ["Return"])
        self.assertEqual(deltas(me, foe, "Leer", "AI_CheckViability"), {0})


class GameRules(unittest.TestCase):
    def test_immune_move_minus_ten(self):
        me = mon("Lanturn", ["Thunderbolt"])
        foe = mon("Swampert", ["Earthquake"])
        self.assertIn(-10, deltas(me, foe, "Thunderbolt", "AI_CheckBadMove"))

    def test_levitate_cancels_ground(self):
        me = mon("Gyarados", ["Earthquake"])
        foe = mon("Gengar", ["Shadow Ball"])
        self.assertIn(-10, deltas(me, foe, "Earthquake", "AI_CheckBadMove"))

    def test_strong_ko_bonus(self):
        me = mon("Lanturn", ["Surf"], evs="252 SpA")
        foe = mon("Snorlax", ["Return"], hp=0.04)
        self.assertEqual(deltas(me, foe, "Surf", "AI_TryToFaint"), {4})

    def test_strong_not_most_powerful(self):
        me = mon("Lanturn", ["Surf", "Thunderbolt", "Ice Beam"], evs="252 SpA")
        foe = mon("Snorlax", ["Return"])
        got = set()
        for mv in ("Surf", "Thunderbolt", "Ice Beam"):
            got |= deltas(me, foe, mv, "AI_TryToFaint", slots=["Surf", "Thunderbolt", "Ice Beam"])
        self.assertTrue(got <= {0, -1})
        self.assertIn(-1, got)

    def test_effectiveness_values(self):
        me = mon("Lanturn", ["Surf", "Ice Beam", "Thunderbolt"])
        foe = mon("Flygon", ["Earthquake"])
        r = E.Run(Situation(me, foe), DEX, random.Random(1), E.data())
        self.assertEqual(r.type_calc(E.game_move("icebeam")), 160)      # Ice vs Dragon/Ground: x4
        # cartridge glitch kept on purpose: Flygon is Dragon/Ground and the game's chart lists Electric->Ground (no effect) BEFORE
        # Electric->Dragon (half), so the AI's running damage goes 0 and then back up to 1: it does not see the immunity
        self.assertEqual(r.type_calc(E.game_move("thunderbolt")), 1)
        r = E.Run(Situation(me, mon("Tyranitar", ["Crunch"])), DEX, random.Random(1), E.data())
        self.assertEqual(r.type_calc(E.game_move("surf")), 80)          # Water vs Rock x2 with STAB reads 80

    def test_stab_neutral_reads_sixty(self):
        me = mon("Snorlax", ["Return"])
        foe = mon("Lanturn", ["Surf"])
        r = E.Run(Situation(me, foe), DEX, random.Random(1), E.data())
        self.assertEqual(r.type_calc(E.game_move("return")), 60)        # Normal user, Normal move: STAB x1.5 on a neutral hit

    def test_recovery_at_full_hp_is_bad(self):
        me = mon("Blissey", ["Soft-Boiled"])
        foe = mon("Snorlax", ["Return"])
        got = deltas(me, foe, "Soft-Boiled", "AI_CheckViability")        # the Expert AI's Heal rule: at full HP it subtracts
        self.assertTrue(got and max(got) < 0)

    def test_spikes_capped(self):
        me = mon("Skarmory", ["Spikes"])
        foe = mon("Snorlax", ["Return"])
        self.assertIn(-10, deltas(me, foe, "Spikes", "AI_CheckBadMove", foe_spikes=3))

    def test_scores_never_negative_and_start_at_100(self):
        me = mon("Lanturn", ["Rest", "Surf", "Thunderbolt", "Ice Beam"])
        foe = mon("Swampert", ["Earthquake"])
        sc = E.score_moves(Situation(me, foe), DEX, random.Random(3))
        self.assertTrue(all(v >= 0 for v in sc.values()))
        self.assertEqual(len(sc), 4)

    def test_every_move_runs_in_many_positions(self):
        d = E.data()
        states = []
        for st in ("", "par", "brn"):
            for hp in (1.0, 0.4, 0.05):
                for fhp in (1.0, 0.5, 0.05):
                    states.append((st, hp, fhp))
        n = 0
        for name in sorted(d["move_ids"]):
            for (st, hp, fhp) in states[::3]:
                me = mon("Gyarados", ["Dragon Dance"], hp=hp, status=st, boosts={"atk": 1} if hp < 0.5 else {})
                foe = mon("Snorlax", ["Return"], hp=fhp, boosts={"def": -3} if fhp < 0.5 else {})
                sit = Situation(me, foe, bench=[mon("Skarmory", ["Spikes"])], turn=4, my_last_move="rest", foe_last_move="return",
                                foe_used=("return",), weather="rain" if hp < 0.5 else "")
                r = E.Run(sit, DEX, random.Random(n), d)
                r.slots = [name]
                for sc in E.SCRIPTS:
                    r.run_script(sc, 0)
                self.assertGreaterEqual(r.score[0], 0)
                n += 1
        self.assertGreater(n, 1000)

    def test_missing_data_falls_back_to_the_old_rules(self):
        from ou_builder import cartridge
        saved = E._DATA
        E._DATA = False
        try:
            me = mon("Lanturn", ["Thunderbolt", "Surf"])
            foe = mon("Swampert", ["Earthquake"])
            sc = cartridge.score_moves(Situation(me, foe), DEX, random.Random(1))
            self.assertEqual(sc["Thunderbolt"], 90)
        finally:
            E._DATA = saved


if __name__ == "__main__":
    unittest.main()


class HealBellParty(unittest.TestCase):
    """Expert AI: Heal Bell / Aromatherapy score -5 unless the TARGET (the player's side) has a status somewhere in its party. This is how the
    game's script is written (it looks at the target, not at the user), so the AI's own statused teammates never make it want the move."""
    def sit(self, bench_status="", me_status="", foe_status="", foe_bench=()):
        me = mon("Blissey", ["Aromatherapy", "Seismic Toss", "Soft-Boiled", "Counter"], status=me_status)
        foe = mon("Snorlax", ["Return"], status=foe_status)
        return me, foe, dict(bench=[mon("Tyranitar", ["Crunch"], status=bench_status)], foe_bench=list(foe_bench))

    def run_d(self, **kw):
        me, foe, extra = self.sit(**kw)
        return deltas(me, foe, "Aromatherapy", "AI_CheckViability", **extra)

    def test_nobody_statused_on_the_foes_side_scores_minus_five(self):
        self.assertEqual(self.run_d(), {-5})

    def test_own_side_status_does_not_help(self):
        self.assertEqual(self.run_d(bench_status="par", me_status="slp"), {-5})

    def test_foes_active_status_removes_the_penalty(self):
        self.assertNotIn(-5, self.run_d(foe_status="par"))

    def test_foes_seen_bench_status_removes_the_penalty(self):
        self.assertNotIn(-5, self.run_d(foe_bench=[mon("Skarmory", ["Spikes"], status="brn")]))
