import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from dataclasses import replace
from ou_builder.brain import PERSONAS, Situation, rank_actions, pick_forced_switch
from ou_builder import movelogic as ml
sys.path.insert(0, os.path.dirname(__file__))
from test_brain import DEX, mon

P = replace(PERSONAS["greedy"], noise=0.0, explore=0.0, mixup=0.0)


def ranked(sit):
    return rank_actions(sit, DEX, P)


def score(sit, name):
    return next((a.score for a in ranked(sit) if a.name == name), None)


class TestSpikes(unittest.TestCase):
    def test_spiker_lays_spikes_before_attacking(self):
        me, foe = mon("Skarmory", ["Drill Peck", "Spikes"]), mon("Snorlax", ["Return"])
        r = ranked(Situation(me, foe, foe_bench_alive=5, turn=1))
        self.assertEqual(r[0].name, "Spikes")

    def test_worth_more_with_more_foes_left_and_first_layer(self):
        me, foe = mon("Skarmory", ["Drill Peck", "Spikes"]), mon("Snorlax", ["Return"])
        many = score(Situation(me, foe, foe_bench_alive=5, turn=1), "Spikes")
        few = score(Situation(me, foe, foe_bench_alive=1, turn=30), "Spikes")
        second = score(Situation(me, foe, foe_bench_alive=5, turn=1, foe_spikes=1), "Spikes")
        self.assertGreater(many, second)
        self.assertGreater(many, few)

    def test_never_offered_with_three_layers_or_no_foes_left(self):
        me, foe = mon("Skarmory", ["Drill Peck", "Spikes"]), mon("Snorlax", ["Return"])
        self.assertIsNone(score(Situation(me, foe, foe_bench_alive=5, foe_spikes=3), "Spikes"))
        self.assertIsNone(score(Situation(me, foe, foe_bench_alive=0), "Spikes"))

    def test_a_ko_still_beats_spikes(self):
        me, foe = mon("Skarmory", ["Drill Peck", "Spikes"]), mon("Snorlax", ["Return"], hp=0.05)
        self.assertEqual(ranked(Situation(me, foe, foe_bench_alive=5, turn=1))[0].name, "Drill Peck")

    def test_rapid_spin_clears_when_we_have_spikes(self):
        me = mon("Starmie", ["Surf", "Rapid Spin"])
        foe = mon("Snorlax", ["Return"])
        bench = [mon("Celebi", ["Gigadrain"])]
        with_h = ranked(Situation(me, foe, bench=bench, my_spikes=2))
        self.assertEqual(with_h[0].name, "Rapid Spin")
        self.assertEqual(ranked(Situation(me, foe, bench=bench))[0].name, "Surf")

    def test_rapid_spin_not_offered_into_a_ghost(self):
        me = mon("Starmie", ["Surf", "Rapid Spin"])
        r = ranked(Situation(me, mon("Gengar", ["Shadow Ball"]), bench=[mon("Celebi", ["Gigadrain"])], my_spikes=2))
        self.assertNotIn("Rapid Spin", [a.name for a in r])


class TestSleep(unittest.TestCase):
    def sit(self, bench_status=""):
        me, foe = mon("Gengar", ["Hypnosis", "Shadow Ball"]), mon("Snorlax", ["Return"])
        return Situation(me, foe, foe_bench=[mon("Celebi", [], status=bench_status)], foe_bench_alive=3)

    def test_puts_foe_to_sleep(self):
        self.assertEqual(ranked(self.sit())[0].name, "Hypnosis")

    def test_sleep_clause_blocks_a_second_sleeper(self):
        self.assertNotIn("Hypnosis", [a.name for a in ranked(self.sit("slp"))])

    def test_rest_on_the_bench_is_not_our_sleep(self):
        s = self.sit("slp")
        s.foe_bench[0].comb.moves = ["Rest"]
        self.assertIn("Hypnosis", [a.name for a in ranked(s)])

    def test_not_into_an_already_statused_foe(self):
        me, foe = mon("Gengar", ["Hypnosis", "Shadow Ball"]), mon("Snorlax", ["Return"], status="par")
        self.assertNotIn("Hypnosis", [a.name for a in ranked(Situation(me, foe, foe_bench_alive=3))])

    def test_rest_users_are_a_worse_target(self):
        a = mon("Snorlax", ["Return"])
        b = mon("Snorlax", ["Return", "Rest"])
        me = mon("Gengar", ["Hypnosis", "Shadow Ball"])
        self.assertGreater(score(Situation(me, a, foe_bench_alive=3), "Hypnosis"),
                           score(Situation(me, b, foe_bench_alive=3), "Hypnosis"))


class TestStatusTime(unittest.TestCase):
    def test_status_worth_more_early_with_foes_left(self):
        me, foe = mon("Magneton", ["Thunder Wave", "Thunderbolt"]), mon("Gyarados", ["Earthquake"])
        early = score(Situation(me, foe, foe_bench_alive=5, turn=2), "Thunder Wave")
        late = score(Situation(me, foe, foe_bench_alive=1, turn=40), "Thunder Wave")
        self.assertGreater(early, late)

    def test_toxic_worth_less_on_a_nearly_dead_foe(self):
        me = mon("Skarmory", ["Toxic", "Drill Peck"])
        from dataclasses import replace as _r
        lax = lambda **k: (lambda v: _r(v, comb=_r(v.comb, ability="Thick Fat")))(mon("Snorlax", ["Return"], **k))   # not Immunity
        full = score(Situation(me, lax(), foe_bench_alive=3), "Toxic")
        low = score(Situation(me, lax(hp=0.15), foe_bench_alive=3), "Toxic")
        self.assertGreater(full, low)


class TestSetup(unittest.TestCase):
    def test_sets_up_against_a_foe_that_cannot_punish(self):
        me, foe = mon("Gyarados", ["Dragon Dance", "Earthquake"]), mon("Blissey", ["Seismic Toss"])
        self.assertEqual(ranked(Situation(me, foe, foe_bench_alive=4))[0].name, "Dragon Dance")

    def test_stops_at_plus_four(self):
        me = mon("Gyarados", ["Dragon Dance", "Earthquake"], boosts={"atk": 4})
        self.assertNotIn("Dragon Dance", [a.name for a in ranked(Situation(me, mon("Blissey", ["Seismic Toss"]), foe_bench_alive=4))])

    def test_no_setup_without_an_attack_that_uses_it(self):
        me = mon("Snorlax", ["Calm Mind", "Return"])
        self.assertNotIn("Calm Mind", [a.name for a in ranked(Situation(me, mon("Blissey", ["Seismic Toss"]), foe_bench_alive=4))])

    def test_no_setup_when_it_would_be_knocked_out(self):
        me = mon("Gyarados", ["Dragon Dance", "Earthquake"], hp=0.2)
        foe = mon("Raikou", ["Thunderbolt"])
        self.assertNotIn("Dragon Dance", [a.name for a in ranked(Situation(me, foe, foe_bench_alive=4))])

    def test_a_ko_beats_setting_up(self):
        me, foe = mon("Gyarados", ["Dragon Dance", "Earthquake"]), mon("Blissey", ["Seismic Toss"], hp=0.05)
        self.assertEqual(ranked(Situation(me, foe, foe_bench_alive=4))[0].name, "Earthquake")


class TestBatonPass(unittest.TestCase):
    bench = [mon("Snorlax", ["Return"])]

    def test_boosted_passes(self):
        me = mon("Celebi", ["Baton Pass", "Swords Dance", "Gigadrain"], boosts={"atk": 2})
        r = ranked(Situation(me, mon("Blissey", ["Seismic Toss"]), bench=self.bench, foe_bench_alive=4))
        self.assertEqual(r[0].name, "Baton Pass")

    def test_unboosted_sets_up_first(self):
        me = mon("Celebi", ["Baton Pass", "Swords Dance", "Gigadrain"])
        s = Situation(me, mon("Blissey", ["Seismic Toss"]), bench=self.bench, foe_bench_alive=4)
        self.assertGreater(score(s, "Swords Dance"), score(s, "Baton Pass") or 0)

    def test_dry_pass_out_of_a_bad_spot(self):
        me = mon("Celebi", ["Baton Pass", "Gigadrain"], hp=0.2)
        s = Situation(me, mon("Tyranitar", ["Rock Slide", "Earthquake"]), bench=self.bench, foe_bench_alive=4)
        self.assertIn("Baton Pass", [a.name for a in ranked(s)])

    def test_no_pass_with_nobody_to_pass_to(self):
        me = mon("Celebi", ["Baton Pass", "Gigadrain"], boosts={"atk": 2})
        self.assertNotIn("Baton Pass", [a.name for a in ranked(Situation(me, mon("Blissey", ["Seismic Toss"])))])

    def test_receiver_prefers_a_matching_attacker(self):
        me = mon("Celebi", ["Baton Pass"], boosts={"atk": 2}, )
        s = Situation(me, mon("Blissey", ["Seismic Toss"]), bench=[mon("Starmie", ["Surf"]), mon("Snorlax", ["Return"])])
        s.my_last_move = "batonpass"
        self.assertEqual(pick_forced_switch(s, DEX, P), "Snorlax")


class TestSwitching(unittest.TestCase):
    def test_boosted_foe_makes_us_leave_for_a_phazer(self):
        me = mon("Lanturn", ["Surf"])
        foe = mon("Gyarados", ["Earthquake", "Dragon Dance"], boosts={"atk": 2})
        bench = [mon("Skarmory", ["Whirlwind", "Drill Peck"]), mon("Snorlax", ["Return"])]
        r = ranked(Situation(me, foe, bench=bench, foe_bench_alive=4))
        self.assertEqual((r[0].kind, r[0].name), ("switch", "Skarmory"))

    def test_faster_but_not_killing_is_still_danger(self):
        # Gyarados hits Blissey... use a faster mon that cannot KO and will be KO'd
        me = mon("Starmie", ["Surf"], hp=0.3)
        foe = mon("Raikou", ["Thunderbolt"])
        bench = [mon("Swampert", ["Earthquake"])]
        r = ranked(Situation(me, foe, bench=bench, foe_bench_alive=3))
        self.assertTrue(any(a.kind == "switch" for a in r))


if __name__ == "__main__":
    unittest.main()
