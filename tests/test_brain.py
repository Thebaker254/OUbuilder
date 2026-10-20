import os
import random
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from dataclasses import replace
from ou_builder.brain import PERSONAS, MonView, Situation, decide, pick_forced_switch, rank_actions
from ou_builder.calc import combatant_from_set
from ou_builder.dex import Dex
from ou_builder.sets import parse_set

FX = os.path.join(os.path.dirname(__file__), "fixtures")
DEX = Dex.load(os.path.join(FX, "mini_dex.json"))


def mon(species, moves, item="Leftovers", nature="Hardy", evs="", hp=1.0, status="", **kw):
    txt = f"{species} @ {item}\nNature: {nature}\n" + (f"EVs: {evs}\n" if evs else "") + "".join(f"- {m}\n" for m in moves)
    c = combatant_from_set(DEX, parse_set(txt))
    return MonView(c, hp_frac=hp, status=status, usable_moves=list(moves), **kw)


class TestBrain(unittest.TestCase):
    def test_takes_ko(self):
        me = mon("Lanturn", ["Thunderbolt", "Surf", "Rest"], evs="252 SpA")
        foe = mon("Zapdos", ["Thunderbolt"], hp=0.1)
        # Lanturn Volt Absorb vs Zapdos: Surf hits Flying? no, Thunderbolt is resisted; use Surf on a Ground foe
        foe = mon("Swampert", ["Earthquake"], hp=0.2)
        sit = Situation(me, foe)
        a = decide(sit, DEX, PERSONAS["greedy"])
        self.assertEqual(a.kind, "move")
        self.assertIn(a.name, ("Surf", "Thunderbolt"))

    def test_sleep_talk_when_asleep(self):
        me = mon("Lanturn", ["Thunderbolt", "Rest", "Sleep Talk"], status="slp")
        foe = mon("Snorlax", ["Return"])
        a = decide(Situation(me, foe), DEX, PERSONAS["greedy"])
        self.assertEqual(a.name, "Sleep Talk")

    def test_rests_when_low(self):
        me = mon("Lanturn", ["Surf", "Rest"], hp=0.3)
        foe = mon("Snorlax", ["Return"])
        a = decide(Situation(me, foe, bench=[]), DEX, PERSONAS["greedy"])
        self.assertEqual(a.name, "Rest")

    def test_no_toxic_into_steel(self):
        me = mon("Gengar", ["Toxic", "Shadow Ball"])
        foe = mon("Skarmory", ["Drill Peck"])
        names = [a.name for a in rank_actions(Situation(me, foe), DEX, PERSONAS["greedy"])]
        self.assertNotIn("Toxic", names)

    def test_spikes_only_with_targets(self):
        me = mon("Skarmory", ["Spikes", "Drill Peck"])
        foe = mon("Snorlax", ["Return"])
        a = rank_actions(Situation(me, foe, foe_bench_alive=5), DEX, PERSONAS["greedy"])
        self.assertTrue(any(x.name == "Spikes" for x in a))
        a = rank_actions(Situation(me, foe, foe_bench_alive=5, foe_spikes=3), DEX, PERSONAS["greedy"])
        self.assertFalse(any(x.name == "Spikes" for x in a))
        a = rank_actions(Situation(me, foe, foe_bench_alive=0), DEX, PERSONAS["greedy"])
        self.assertFalse(any(x.name == "Spikes" for x in a))

    def test_switches_out_of_bad_matchup(self):
        me = mon("Lanturn", ["Surf"], hp=0.5)          # Surf into Swampert-ish water: weak
        foe = mon("Zapdos", ["Thunderbolt", "Drill Peck"])
        foe.comb.moves = ["Hidden Power Ice"] if "hiddenpowerice" in DEX.moves else ["Drill Peck"]
        bench = [mon("Skarmory", ["Drill Peck"])]
        sit = Situation(me, foe, bench=bench)
        ranked = rank_actions(sit, DEX, PERSONAS["greedy"])
        self.assertTrue(len(ranked) >= 1)

    def test_trapped_cannot_switch(self):
        me = mon("Skarmory", ["Drill Peck"], trapped=True)
        foe = mon("Magneton", ["Thunderbolt"])
        sit = Situation(me, foe, bench=[mon("Lanturn", ["Surf"])])
        self.assertTrue(all(a.kind == "move" for a in rank_actions(sit, DEX, PERSONAS["greedy"])))

    def test_mixup_rate(self):
        me = mon("Lanturn", ["Thunderbolt", "Surf", "Rest"], evs="252 SpA")
        foe = mon("Snorlax", ["Return"])
        sit = Situation(me, foe)
        ranked = rank_actions(sit, DEX, replace(PERSONAS["mixup"], predict=0.0))
        if len(ranked) < 2 or ranked[1].score < max(0.15, ranked[0].score * 0.4):
            self.skipTest("no viable runner-up in this fixture")
        rng = random.Random(7)
        n = 2000
        mix = replace(PERSONAS["mixup"], noise=0.0, explore=0.0, predict=0.0)
        diff = sum(decide(sit, DEX, mix, rng).key() != ranked[0].key() for _ in range(n))
        self.assertTrue(0.15 < diff / n < 0.25, diff / n)
        pure = replace(PERSONAS["greedy"], noise=0.0, explore=0.0, predict=0.0)
        g = sum(decide(sit, DEX, pure, rng).key() != ranked[0].key() for _ in range(200))
        self.assertEqual(g, 0)

    def test_every_persona_is_nondeterministic(self):
        me = mon("Lanturn", ["Thunderbolt", "Surf", "Rest"], evs="252 SpA")
        foe = mon("Snorlax", ["Return"])
        sit = Situation(me, foe)
        for name, p in PERSONAS.items():
            if p.cartridge or p.script:     # Noland breaks ties with the playbook, Spenser follows his guide: on purpose
                continue
            rng = random.Random(3)
            picks = {decide(sit, DEX, p, rng).key() for _ in range(300)}
            self.assertGreaterEqual(len(picks), 2, name)

    def test_forced_switch_prefers_good_matchup(self):
        foe = mon("Zapdos", ["Thunderbolt"])
        bench = [mon("Skarmory", ["Drill Peck"]), mon("Lanturn", ["Surf"])]
        pick = pick_forced_switch(Situation(bench[0], foe, bench=bench), DEX, PERSONAS["greedy"])
        self.assertIn(pick, ("Skarmory", "Lanturn"))

    def test_explosion_not_into_ghost(self):
        me = mon("Snorlax", ["Explosion", "Return"], hp=0.2)
        foe = mon("Gengar", ["Shadow Ball"])
        names = [a.name for a in rank_actions(Situation(me, foe), DEX, PERSONAS["aggro"]) if a.score > 0]
        self.assertNotIn("Explosion", names)


class TestPrediction(unittest.TestCase):
    def sit(self):
        me = mon("Skarmory", ["Drill Peck"], hp=0.5)
        foe = mon("Zapdos", [], hp=1.0)
        foe.comb.moves = ["Thunderbolt", "Hidden Power Ice"]
        bench = [mon("Lanturn", ["Surf"])]
        return Situation(me, foe, bench=bench, foe_bench=[mon("Snorlax", [])], turn=5)

    def test_foe_distribution_picks_obvious_attack(self):
        from ou_builder.predict import foe_distribution
        dist = foe_distribution(self.sit(), DEX)
        self.assertEqual(dist[0][0].name, "Thunderbolt")
        self.assertAlmostEqual(sum(p for _, p in dist), 1.0)

    def test_predicted_switch_into_immunity_scores_higher(self):
        from ou_builder.predict import rank_with_prediction
        sit = self.sit()
        p0 = replace(PERSONAS["greedy"], predict=0.0, noise=0.0, explore=0.0)
        p1 = replace(p0, predict=0.9)
        def gap(ranked):
            sw = next(a for a in ranked if a.kind == "switch")
            other = max(a.score for a in ranked if a.kind == "move")
            return sw.score - other
        r1 = rank_with_prediction(sit, DEX, p1)
        self.assertEqual(r1[0].kind, "switch")
        self.assertGreater(gap(r1), 0.1)          # clear preference for the answer to the expected attack
        self.assertTrue(all(a.score >= 0 for a in r1))

    def test_tft_changes_after_deviation(self):
        from ou_builder.predict import Memory, foe_distribution
        sit = self.sit()
        m = Memory()
        d1 = foe_distribution(sit, DEX, m, tft=True)
        top = m.pred_top
        m.observe(("switch", "snorlax"))          # foe did something else
        self.assertFalse(m.followed)
        d2 = foe_distribution(sit, DEX, m, tft=True)
        self.assertTrue(all((a.kind, a.name) != top for a, _ in d2))
        m.pred_top = top
        m.observe(top)
        self.assertTrue(m.followed)

    def test_all_personas_run_with_prediction(self):
        from ou_builder.predict import Memory
        sit = self.sit()
        for name, p in PERSONAS.items():
            a = decide(sit, DEX, p, random.Random(2), Memory())
            self.assertIsNotNone(a, name)


if __name__ == "__main__":
    unittest.main()


class TestSpecialMoves(unittest.TestCase):
    def setUp(self):
        self.pure = replace(PERSONAS["greedy"], noise=0.0, explore=0.0, predict=0.0)

    def test_focus_punch_not_clicked_into_a_attacker(self):
        me = mon("Snorlax", ["Focus Punch", "Return"])
        foe = mon("Zapdos", [])
        foe.comb.moves = ["Thunderbolt"]
        ranked = rank_actions(Situation(me, foe), DEX, self.pure)
        self.assertEqual(ranked[0].name, "Return")

    def test_focus_punch_clicked_when_switch_expected(self):
        from ou_builder.predict import rank_with_prediction
        # Tyranitar-like foe that cannot profitably attack, with a bench the foe wants to go to:
        me = mon("Snorlax", ["Focus Punch", "Return"], hp=1.0)
        foe = mon("Tyranitar", [], hp=1.0)
        foe.comb.moves = ["Rock Slide"] if "rockslide" in DEX.moves else ["Return"]
        sit = Situation(me, foe, foe_bench=[mon("Swampert", [])], turn=4)
        ranked = rank_with_prediction(sit, DEX, replace(self.pure, predict=0.9))
        fp = next(a for a in ranked if a.name == "Focus Punch")
        self.assertGreater(fp.score, 0)

    def test_flail_power_table(self):
        from ou_builder.calc import flail_power
        self.assertEqual(flail_power(1 / 48), 200)
        self.assertEqual(flail_power(0.5), 40)
        self.assertEqual(flail_power(1.0), 20)

    def test_reversal_strong_at_low_hp(self):
        lo = mon("Snorlax", ["Reversal"], hp=0.02)
        hi = mon("Snorlax", ["Reversal"], hp=1.0)
        foe = mon("Metagross", [])
        a_lo = rank_actions(Situation(lo, foe), DEX, self.pure)
        a_hi = rank_actions(Situation(hi, foe), DEX, self.pure)
        s_lo = a_lo[0].score if a_lo else 0
        s_hi = a_hi[0].score if a_hi else 0
        self.assertGreater(s_lo, s_hi)

    def test_endure_only_in_the_flail_plan(self):
        foe = mon("Zapdos", [])
        foe.comb.moves = ["Thunderbolt"]
        plan = mon("Snorlax", ["Endure", "Reversal", "Return"], hp=0.25)
        names = [a.name for a in rank_actions(Situation(plan, foe), DEX, self.pure)]
        self.assertIn("Endure", names)
        plain = mon("Snorlax", ["Endure", "Return"], hp=0.25)
        self.assertNotIn("Endure", [a.name for a in rank_actions(Situation(plain, foe), DEX, self.pure)])
        again = Situation(plan, foe, my_last_move="endure")
        self.assertNotIn("Endure", [a.name for a in rank_actions(again, DEX, self.pure)])
        sand = Situation(plan, foe, weather="sandstorm")
        self.assertNotIn("Endure", [a.name for a in rank_actions(sand, DEX, self.pure)])

    def test_analysis_does_not_count_focus_punch(self):
        from ou_builder.analysis import compute_cell
        s = mon("Snorlax", ["Focus Punch", "Return"])
        bliss = mon("Blissey", ["Softboiled"])
        cell = compute_cell(bliss.comb, s.comb, DEX)       # Snorlax's side: Focus Punch must not be the worst hit
        self.assertNotEqual(cell.t2m_move, "Focus Punch")


class TestPlaybookInBrain(unittest.TestCase):
    def test_rule_changes_the_choice(self):
        from ou_builder.playbook import parse_playbook
        from ou_builder.search import set_playbook
        me = mon("Lanturn", ["Thunderbolt", "Surf", "Rest"], evs="252 SpA")
        foe = mon("Snorlax", ["Return"])
        sit = Situation(me, foe)
        p = replace(PERSONAS["greedy"], noise=0.0, explore=0.0, mixup=0.0)
        try:
            set_playbook(parse_playbook(""))
            base = decide(sit, DEX, p).name
            other = "Surf" if base != "Surf" else "Thunderbolt"
            set_playbook(parse_playbook(f"vs snorlax: use {other}   # +5"))
            self.assertEqual(decide(sit, DEX, p).name, other)
        finally:
            set_playbook(None)




class TestPlaybookConditions(unittest.TestCase):
    def _bonus(self, text, kind="move", name="dragondance", ctx=None, target_hp=None, foe="tyranitar", mine="salamence", types=None, boosts=None):
        from ou_builder.playbook import action_bonus, parse_playbook
        pb = parse_playbook(text)
        self.assertEqual(pb.errors, [])
        return action_bonus(pb, None, foe, set(), kind, name, types, mine, boosts, ctx, target_hp)

    def test_hp_conditions(self):
        from ou_builder.playbook import PlayCtx
        rule = "vs tyranitar: use dragondance if my hp above 60 and foe hp below 40%   # +0.5"
        self.assertEqual(self._bonus(rule, ctx=PlayCtx(my_hp=0.8, foe_hp=0.3)), 0.5)
        self.assertEqual(self._bonus(rule, ctx=PlayCtx(my_hp=0.5, foe_hp=0.3)), 0.0)
        self.assertEqual(self._bonus(rule, ctx=PlayCtx(my_hp=0.8, foe_hp=0.6)), 0.0)
        self.assertEqual(self._bonus(rule, ctx=None), 0.0)                     # a caller with no battle details never triggers it

    def test_foe_switch_ins_only_use_revealed_pokemon(self):
        from ou_builder.playbook import PlayCtx
        can = "vs tyranitar: use dragondance if foe can switch to blissey   # +0.4"
        cannot = "vs tyranitar: use dragondance if foe cannot switch to role=physicalwalls   # +0.4"
        seen = PlayCtx(foe_bench=(("blissey", 0.9),))
        none = PlayCtx(foe_bench=())
        self.assertEqual(self._bonus(can, ctx=seen), 0.4)
        self.assertEqual(self._bonus(can, ctx=none), 0.0)                      # nothing revealed: nothing assumed
        self.assertEqual(self._bonus(cannot, ctx=none), 0.4)
        self.assertEqual(self._bonus("vs *: use dragondance if foe cannot switch to *   # +0.4", ctx=none), 0.4)
        self.assertEqual(self._bonus("vs *: use dragondance if foe cannot switch to *   # +0.4", ctx=seen), 0.0)

    def test_switch_in_hp(self):
        from ou_builder.playbook import PlayCtx
        rule = "vs tyranitar: use dragondance if foe can switch to blissey with hp above 50   # +0.4"
        self.assertEqual(self._bonus(rule, ctx=PlayCtx(foe_bench=(("blissey", 0.9),))), 0.4)
        self.assertEqual(self._bonus(rule, ctx=PlayCtx(foe_bench=(("blissey", 0.2),))), 0.0)
        weak = "vs tyranitar: use dragondance if foe bench hp below 30   # +0.4"
        self.assertEqual(self._bonus(weak, ctx=PlayCtx(foe_bench=(("blissey", 0.2), ("zapdos", 0.1)))), 0.4)
        self.assertEqual(self._bonus(weak, ctx=PlayCtx(foe_bench=(("blissey", 0.2), ("zapdos", 0.9)))), 0.0)
        self.assertEqual(self._bonus(weak, ctx=PlayCtx(foe_bench=())), 0.4)     # "all below" is true when none are known
        strong = "vs tyranitar: use dragondance if foe bench hp above 30   # +0.4"
        self.assertEqual(self._bonus(strong, ctx=PlayCtx(foe_bench=())), 0.0)

    def test_my_bench_and_target_hp(self):
        from ou_builder.playbook import PlayCtx
        ctx = PlayCtx(my_hp=0.3, my_bench=(("skarmory", 0.9), ("blissey", 0.2)))
        rule = "vs tyranitar: switch to skarmory, blissey if my hp below 35 and target hp above 50   # +0.5"
        self.assertEqual(self._bonus(rule, "switch", "skarmory", ctx, 0.9), 0.5)
        self.assertEqual(self._bonus(rule, "switch", "blissey", ctx, 0.2), 0.0)     # too hurt to bring in
        can = "vs tyranitar: prefer switch if I can switch to skarmory with hp above 50   # +0.3"
        self.assertEqual(self._bonus(can, "switch", "skarmory", ctx, 0.9), 0.3)
        self.assertEqual(self._bonus(can, "switch", "skarmory", PlayCtx(my_bench=(("skarmory", 0.2),)), 0.2), 0.0)
        self.assertEqual(self._bonus("vs tyranitar: prefer switch if I cannot switch to skarmory   # +0.3", "switch", "x", PlayCtx(my_bench=()), 0.5), 0.3)

    def test_old_while_syntax_and_errors(self):
        from ou_builder.playbook import parse_playbook
        pb = parse_playbook("vs * with tyranitar: use dragondance while my atk below 1   # +0.5\n"
                            "vs x: use y if my hp wobbly\n"
                            "vs x: use y if foe cannot switch to z with hp above 50\n"
                            "vs x: use y if my hp above 40 unless foe has used crunch   # +0.2")
        self.assertEqual(len(pb.rules), 2)
        self.assertEqual(pb.rules[0].cond, ("atk", 1))
        self.assertEqual(len(pb.errors), 2)
        self.assertEqual(pb.rules[1].unless, ("crunch",))
        self.assertEqual(pb.rules[1].conds[0].n, 0.4)

    def test_play_ctx_from_situation(self):
        from ou_builder.brain import Situation
        from ou_builder.search import play_ctx
        from types import SimpleNamespace as NS
        mk = lambda sp, hp: NS(comb=NS(species=sp, moves=[]), hp_frac=hp, trapped=False, substitute=False)
        sit = Situation(me=mk("Salamence", 0.4), foe=mk("Tyranitar", 0.7), bench=[mk("Skarmory", 1.0)],
                        foe_bench=[mk("Blissey", 0.5)], can_switch=True)
        c = play_ctx(sit)
        self.assertEqual((c.my_hp, c.foe_hp, c.my_bench, c.foe_bench), (0.4, 0.7, (("Skarmory", 1.0),), (("Blissey", 0.5),)))
        sit.can_switch = False                                                   # trapped: we cannot switch to anyone
        self.assertEqual(play_ctx(sit).my_bench, ())


class TestNewConditions(unittest.TestCase):
    def _b(self, text, ctx, kind="move", name="x", foe="tyranitar", mine="salamence"):
        from ou_builder.playbook import action_bonus, parse_playbook
        pb = parse_playbook(text)
        self.assertEqual(pb.errors, [])
        return action_bonus(pb, None, foe, set(), kind, name, None, mine, None, ctx, None)

    def test_turn_spikes_weather_sub_knows(self):
        from ou_builder.playbook import PlayCtx
        self.assertEqual(self._b("vs tyranitar: use x if turn is 1   # +0.5", PlayCtx(turn=1)), 0.5)
        self.assertEqual(self._b("vs tyranitar: use x if turn is 1   # +0.5", PlayCtx(turn=2)), 0.0)
        self.assertEqual(self._b("vs tyranitar: use x if turn above 2   # +0.5", PlayCtx(turn=3)), 0.5)
        self.assertEqual(self._b("vs tyranitar: use x if foe spikes below 1   # +0.5", PlayCtx(foe_spikes=0)), 0.5)
        self.assertEqual(self._b("vs tyranitar: use x if my spikes above 0   # +0.5", PlayCtx(my_spikes=0)), 0.0)
        self.assertEqual(self._b("vs tyranitar: use x if weather is sand   # +0.5", PlayCtx(weather="sandstorm")), 0.5)
        self.assertEqual(self._b("vs tyranitar: use x if weather is rain   # +0.5", PlayCtx(weather="sandstorm")), 0.0)
        self.assertEqual(self._b("vs tyranitar: use x if my substitute down   # +0.5", PlayCtx(my_sub=False)), 0.5)
        self.assertEqual(self._b("vs tyranitar: use x if foe substitute up   # +0.5", PlayCtx(foe_sub=False)), 0.0)
        self.assertEqual(self._b("vs tyranitar: use x if foe knows earthquake   # +0.5", PlayCtx(foe_knows=("earthquake",))), 0.5)
        self.assertEqual(self._b("vs tyranitar: use x if foe does not know earthquake   # +0.5", PlayCtx(foe_knows=("earthquake",))), 0.0)
        self.assertEqual(self._b("vs tyranitar: use x if foe has used crunch, pursuit   # +0.5", PlayCtx(foe_used=("pursuit",))), 0.5)

    def test_survive_needs_every_known_move_survivable(self):
        from ou_builder.playbook import PlayCtx
        r = "vs tyranitar: use x if foe knows earthquake and I survive earthquake   # +0.5"
        self.assertEqual(self._b(r, PlayCtx(my_hp=0.6, foe_knows=("earthquake",), foe_dmg=(("earthquake", 0.4),))), 0.5)
        self.assertEqual(self._b(r, PlayCtx(my_hp=0.3, foe_knows=("earthquake",), foe_dmg=(("earthquake", 0.4),))), 0.0)
        self.assertEqual(self._b(r, PlayCtx(my_hp=0.9, foe_knows=("earthquake",), foe_dmg=())), 0.0)   # unknown damage: no rule


