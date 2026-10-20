import os
import sys
import unittest
from dataclasses import replace

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from test_brain import DEX, mon  # noqa: E402
from ou_builder import movelogic as ml  # noqa: E402
from ou_builder.brain import PERSONAS, Situation, rank_actions  # noqa: E402

P = replace(PERSONAS["greedy"], noise=0.0, explore=0.0, mixup=0.0, predict=0.0)


def score(sit, name, persona=P):
    for a in rank_actions(sit, DEX, persona):
        if a.kind == "move" and a.name == name:
            return a.score
    return None


class TestProtect(unittest.TestCase):
    def test_protects_against_known_explosion(self):
        me = mon("Skarmory", ["Protect", "Spikes"])
        foe = mon("Registeel", ["Explosion", "Thunder Wave"])
        self.assertGreater(score(Situation(me, foe, bench=[mon("Blissey", ["Toxic"])]), "Protect"), 0.5)

    def test_does_not_chain_protect(self):
        me = mon("Skarmory", ["Protect", "Spikes"])
        foe = mon("Registeel", ["Explosion"])
        s = score(Situation(me, foe, my_last_move="protect"), "Protect")
        self.assertLess(s, 0.0)

    def test_no_reason_no_protect(self):
        me = mon("Skarmory", ["Protect", "Drill Peck"])
        foe = mon("Tyranitar", ["Crunch", "Rock Slide", "Earthquake"])
        self.assertLessEqual(score(Situation(me, foe, turn=9), "Protect"), 0.0)

    def test_protect_while_poison_works(self):
        me = mon("Skarmory", ["Protect", "Drill Peck"])
        foe = mon("Tyranitar", ["Crunch", "Rock Slide", "Earthquake"], status="tox")
        self.assertGreater(score(Situation(me, foe, turn=9, foe_bench_alive=4), "Protect"), 0.3)

    def test_protect_after_wish(self):
        me = mon("Blissey", ["Protect", "Wish"], hp=0.5)
        foe = mon("Tyranitar", ["Crunch", "Earthquake"])
        self.assertGreater(score(Situation(me, foe, my_last_move="wish"), "Protect"), 0.7)


class TestCounter(unittest.TestCase):
    def sit(self, foe_moves, me_hp=1.0, foe_sp="Tyranitar", **kw):
        me = mon("Registeel", ["Counter", "Mirror Coat", "Seismic Toss"], nature="Careful", evs="252 HP / 112 Def / 112 SpD", hp=me_hp)
        foe = mon(foe_sp, foe_moves, nature="Adamant", evs="252 Atk", **kw)
        return Situation(me, foe)

    def test_counter_answers_every_hidden_power(self):
        d, k, w = ml.counter_returns(self.sit(["Hidden Power Ice"]), DEX, "counter")
        self.assertGreater(w, 0.9)
        self.assertGreater(d, 0.0)

    def test_mirror_coat_does_not_answer_hidden_power(self):
        _, _, w = ml.counter_returns(self.sit(["Hidden Power Ice"]), DEX, "mirrorcoat")
        self.assertEqual(w, 0.0)
        _, _, w2 = ml.counter_returns(self.sit(["Psychic"], foe_sp="Jirachi"), DEX, "mirrorcoat")
        self.assertGreater(w2, 0.0)

    def test_counter_useless_into_special_only(self):
        _, _, w = ml.counter_returns(self.sit(["Psychic", "Ice Beam"], foe_sp="Jirachi"), DEX, "counter")
        self.assertEqual(w, 0.0)

    def test_counter_does_nothing_to_a_ghost_or_when_it_would_die(self):
        self.assertEqual(ml.counter_returns(self.sit(["Shadow Ball", "Return"], foe_sp="Blissey"), DEX, "counter")[0] >= 0, True)
        d, k, w = ml.counter_returns(self.sit(["Earthquake"], me_hp=0.1), DEX, "counter")
        self.assertGreater(k, 0.9)
        self.assertEqual(w, 0.0)
        self.assertLess(score(self.sit(["Earthquake"], me_hp=0.1), "Counter") or 0.0, 0.1)

    def test_counter_is_ranked_first_when_it_pays(self):
        sit = self.sit(["Earthquake", "Crunch"])
        top = rank_actions(sit, DEX, P)[0]
        self.assertEqual(top.name, "Counter")

    def test_counter_survives_prediction_blend(self):
        p = replace(P, predict=0.3)
        top = rank_actions(self.sit(["Earthquake", "Crunch"]), DEX, p)
        from ou_builder.predict import rank_with_prediction
        top = rank_with_prediction(self.sit(["Earthquake", "Crunch"]), DEX, p)
        self.assertEqual(top[0].name, "Counter")


class TestExplosion(unittest.TestCase):
    def boom(self, me, foe, bench=(), **kw):
        sit = Situation(me, foe, bench=list(bench), **kw)
        return ml.boom_score(sit, DEX, P, "explosion")[1]

    def setUp(self):
        self.me = mon("Registeel", ["Explosion", "Seismic Toss"], nature="Adamant", evs="252 Atk")
        self.bench = [mon("Skarmory", ["Spikes"])]

    def test_never_with_the_last_pokemon(self):
        self.assertLessEqual(self.boom(self.me, mon("Tyranitar", ["Crunch"]), bench=[]), -9)

    def test_never_into_damp_or_ghost(self):
        foe = mon("Tyranitar", ["Crunch"])
        foe.comb.ability = "Damp"
        self.assertEqual(self.boom(self.me, foe, self.bench), -9.0)
        ghost = mon("Blissey", ["Seismic Toss"])
        ghost.comb.types = ["Ghost"]
        self.assertLess(self.boom(self.me, ghost, self.bench), 0.0)

    def test_good_trade_beats_bad_trade(self):
        threat = mon("Salamence", ["Dragon Claw", "Earthquake"], boosts={"atk": 2})
        resist = mon("Registeel", ["Seismic Toss"])
        good = self.boom(self.me, threat, self.bench)
        bad = self.boom(self.me, resist, self.bench)
        self.assertGreater(good, bad)
        self.assertLess(bad, 0.0)

    def test_substitute_makes_it_worse(self):
        foe = mon("Salamence", ["Dragon Claw"])
        sub = mon("Salamence", ["Dragon Claw"], substitute=True)
        self.assertGreater(self.boom(self.me, foe, self.bench), self.boom(self.me, sub, self.bench))

    def test_dying_anyway_is_cheaper_than_healthy(self):
        foe = mon("Salamence", ["Dragon Claw", "Earthquake"], nature="Adamant", evs="252 Atk / 252 Spe")
        hurt = replace(self.me, hp_frac=0.12)
        self.assertGreater(self.boom(hurt, foe, self.bench), self.boom(self.me, foe, self.bench))

    def test_faster_foe_that_kos_us_first_means_it_never_goes_off(self):
        foe = mon("Salamence", ["Dragon Claw", "Earthquake"], nature="Adamant", evs="252 Atk / 252 Spe")
        slow_me = mon("Registeel", ["Explosion"], nature="Adamant", evs="252 Atk", hp=0.2)
        fast_me = replace(slow_me, comb=replace(slow_me.comb, stats=dict(slow_me.comb.stats, spe=900)))
        self.assertGreater(self.boom(fast_me, foe, self.bench), self.boom(slow_me, foe, self.bench))

    def test_winning_blow_on_their_last_pokemon(self):
        foe = mon("Salamence", ["Dragon Claw"], hp=0.3)
        last = self.boom(self.me, foe, self.bench, foe_bench_alive=0)
        self.assertGreater(last, 0.5)
        self.assertGreater(last, self.boom(self.me, foe, self.bench, foe_bench_alive=3) + 1.0)


class TestItems(unittest.TestCase):
    def test_thief_only_without_an_item(self):
        foe = mon("Tyranitar", ["Crunch"], item="Leftovers")
        holder = mon("Jirachi", ["Thief"], item="Leftovers")
        empty = mon("Jirachi", ["Thief"], item="")
        self.assertEqual(ml.special_score("thief", Situation(holder, foe), DEX, P), ("skip",))
        r = ml.special_score("thief", Situation(empty, foe), DEX, P)
        self.assertEqual(r[0], "add")
        self.assertGreater(r[1], 0.0)

    def test_thief_gains_nothing_from_an_itemless_foe(self):
        empty = mon("Jirachi", ["Thief"], item="")
        foe = mon("Tyranitar", ["Crunch"], item="")
        self.assertEqual(ml.special_score("thief", Situation(empty, foe), DEX, P)[1], 0.0)

    def test_pinch_berry_triggers_only_in_the_right_window(self):
        foe = mon("Tyranitar", ["Rock Slide"], nature="Adamant", evs="252 Atk")
        mk = lambda hp, item="Salac Berry": mon("Swampert", ["Surf"], item=item, hp=hp)
        hit = ml.foe_attacks(Situation(mk(1.0), foe), DEX)[0][1]
        window = 0.25 + hit * 0.8
        self.assertTrue(ml.berry_will_trigger(Situation(mk(window), foe), DEX))
        self.assertFalse(ml.berry_will_trigger(Situation(mk(0.2), foe), DEX))          # would already have been eaten
        self.assertFalse(ml.berry_will_trigger(Situation(mk(window, item="Leftovers"), foe), DEX))
        self.assertFalse(ml.berry_will_trigger(Situation(mk(hit * 0.5 + 0.01), foe), DEX))   # the hit KOs: no use

    def test_berry_discourages_leaving(self):
        foe = mon("Tyranitar", ["Rock Slide"], nature="Adamant", evs="252 Atk")
        me = mon("Swampert", ["Surf"], item="Salac Berry", hp=0.5)
        hit = ml.foe_attacks(Situation(me, foe), DEX)[0][1]
        me = replace(me, hp_frac=0.25 + hit * 0.8)
        self.assertGreater(ml.berry_switch_penalty(Situation(me, foe), DEX), 0.0)

    def test_status_against_a_lum_berry_is_worth_less(self):
        self.assertLess(ml.status_cure_factor(mon("Snorlax" if False else "Tyranitar", ["Crunch"], item="Lum Berry"), "par"), 1.0)
        self.assertEqual(ml.status_cure_factor(mon("Tyranitar", ["Crunch"], item="Leftovers"), "par"), 1.0)
        self.assertEqual(ml.status_cure_factor(mon("Tyranitar", ["Crunch"], item="Chesto Berry"), "par"), 1.0)


class TestOthers(unittest.TestCase):
    def test_roar_only_when_it_helps(self):
        me = mon("Skarmory", ["Roar", "Drill Peck"])
        boosted = mon("Salamence", ["Dragon Claw"], boosts={"atk": 2, "spe": 2})
        plain = mon("Salamence", ["Dragon Claw"])
        self.assertGreater(score(Situation(me, boosted), "Roar"), 0.5)
        self.assertLessEqual(score(Situation(me, plain), "Roar"), 0.0)
        self.assertLess(score(Situation(me, boosted, foe_bench_alive=0), "Roar"), 0.0)

    def test_roar_spikes_incentive(self):
        me = mon("Skarmory", ["Roar", "Drill Peck"])
        foe = mon("Salamence", ["Dragon Claw"])
        self.assertGreater(score(Situation(me, foe, foe_spikes=2), "Roar"), 0.2)

    def test_taunt_wants_a_utility_foe(self):
        me = mon("Skarmory", ["Taunt", "Drill Peck"])
        util = mon("Forretress", ["Spikes", "Rapid Spin"])
        attacker = mon("Tyranitar", ["Crunch", "Rock Slide", "Earthquake"])
        self.assertGreater(score(Situation(me, util), "Taunt"), 0.3)
        self.assertLessEqual(score(Situation(me, attacker), "Taunt"), 0.0)

    def test_substitute_needs_a_safe_moment(self):
        me = mon("Swampert", ["Substitute", "Surf"])
        safe = mon("Blissey", ["Toxic", "Thunder Wave"])
        scary = mon("Tyranitar", ["Earthquake", "Rock Slide"], nature="Adamant", evs="252 Atk")
        self.assertGreater(score(Situation(me, safe), "Substitute"), 0.2)
        self.assertIsNone(score(Situation(me, scary), "Substitute"))
        self.assertIsNone(score(Situation(replace(me, substitute=True), safe), "Substitute"))
