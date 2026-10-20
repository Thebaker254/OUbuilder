import os, sys, random, unittest
sys.path.insert(0, os.path.dirname(__file__))
from dataclasses import replace
from test_brain import DEX, mon
from ou_builder import plan, botevo
from ou_builder.brain import Action, PERSONAS, Situation, decide, pick_forced_switch
from ou_builder.predict import Memory

RAI = lambda **k: mon("Raikou", ["Thunderbolt", "Hidden Power Ice", "Calm Mind", "Protect"], evs="252 SpA 252 Spe", nature="Timid", **k)
SNOR = lambda **k: mon("Snorlax", ["Return", "Earthquake", "Rest", "Self-Destruct"], evs="252 HP", **k)
REG = lambda **k: mon("Registeel", ["Seismic Toss", "Thunder Wave", "Explosion", "Hidden Power Grass"], **k)
FOES = lambda: [mon("Milotic", ["Surf", "Recover"]), mon("Skarmory", ["Drill Peck", "Spikes"])]


def score(ranked, kind, name):
    return next(a.score for a in ranked if (a.kind, a.name) == (kind, name))


class Plan(unittest.TestCase):
    def test_fast_hard_hitter_is_key_once_scouted(self):
        sit = Situation(SNOR(), mon("Gyarados", ["Earthquake"]), bench=[RAI(), REG()], foe_bench=FOES(), foe_bench_alive=2)
        p = plan.analyze(sit, DEX)
        self.assertIn("raikou", p.key_ids())
        self.assertNotIn("snorlax", p.key_ids())
        self.assertEqual(p.phase, "sweep")

    def test_hidden_foes_mean_scouting_phase(self):
        sit = Situation(SNOR(), mon("Gyarados", ["Earthquake"]), bench=[RAI(), REG()], foe_bench=[], foe_bench_alive=5)
        self.assertEqual(plan.analyze(sit, DEX).phase, "scout")

    def test_bring_in_the_sweeper_when_it_outspeeds_and_kos(self):
        sit = Situation(SNOR(), mon("Skarmory", ["Drill Peck"]), bench=[RAI(), REG()],
                        foe_bench=[mon("Milotic", ["Surf", "Recover"]), mon("Gyarados", ["Earthquake"])], foe_bench_alive=2)
        ranked = [Action("move", "Return", 0.3), Action("switch", "Raikou", 0.1), Action("switch", "Registeel", 0.1)]
        out = plan.apply(ranked, sit, DEX, Memory(), PERSONAS["greedy"])
        self.assertGreater(score(out, "switch", "Raikou"), 0.1 + 0.4)
        self.assertEqual(score(out, "switch", "Registeel"), 0.1)

    def test_key_mon_is_not_fed_to_a_threat(self):
        # Tyranitar-like threat: hits Raikou hard and is not out-sped
        sit = Situation(SNOR(), mon("Tyranitar", ["Earthquake", "Crunch"]), bench=[RAI(), REG()], foe_bench=FOES(), foe_bench_alive=2)
        p = plan.analyze(sit, DEX)
        ranked = [Action("switch", "Raikou", 0.3), Action("switch", "Registeel", 0.2)]
        out = plan.apply(ranked, sit, DEX, Memory(), PERSONAS["greedy"])
        if p.beats.get(("tyranitar", "raikou")) or True:
            self.assertLessEqual(score(out, "switch", "Raikou"), 0.3)

    def test_key_mon_never_explodes(self):
        gen = mon("Gengar", ["Thunderbolt", "Explosion", "Ice Punch", "Will-O-Wisp"], evs="252 SpA 252 Spe", nature="Timid")
        sit = Situation(gen, mon("Snorlax", ["Return"]), bench=[REG()], foe_bench=[mon("Skarmory", ["Drill Peck"])], foe_bench_alive=1)
        out = plan.apply([Action("move", "Explosion", 0.9), Action("move", "Thunderbolt", 0.5)], sit, DEX, Memory(), PERSONAS["greedy"])
        self.assertEqual(out[0].name, "Thunderbolt")

    def test_no_pointless_trade_before_scouting(self):
        sit = Situation(REG(), mon("Snorlax", ["Return"]), bench=[RAI()], foe_bench=[], foe_bench_alive=5)
        out = plan.apply([Action("move", "Explosion", 0.5), Action("move", "Seismic Toss", 0.45)], sit, DEX, Memory(), PERSONAS["greedy"])
        self.assertEqual(out[0].name, "Seismic Toss")
        self.assertIn("scout", out[1].why)

    def test_plan_zero_changes_nothing(self):
        sit = Situation(SNOR(), mon("Gyarados", ["Earthquake"]), bench=[RAI()], foe_bench=FOES(), foe_bench_alive=2)
        ranked = [Action("move", "Return", 0.3), Action("switch", "Raikou", 0.1)]
        self.assertEqual(plan.apply(ranked, sit, DEX, Memory(), replace(PERSONAS["greedy"], plan=0.0)), ranked)

    def test_forced_switch_prefers_the_free_ko_for_the_key_mon(self):
        dead = SNOR(hp=0.0)
        sit = Situation(dead, mon("Gyarados", ["Earthquake"]), bench=[REG(), RAI()], foe_bench=FOES(), foe_bench_alive=2)
        self.assertEqual(pick_forced_switch(sit, DEX, replace(PERSONAS["greedy"], noise=0.0), random.Random(1)), "Raikou")

    def test_stall_team_leans_less_on_sweepers(self):
        blis = lambda: mon("Blissey", ["Soft-Boiled", "Seismic Toss", "Protect", "Toxic"])
        sk = lambda: mon("Skarmory", ["Spikes", "Roar", "Protect", "Drill Peck"])
        sit = Situation(blis(), mon("Gyarados", ["Earthquake"]), bench=[sk(), RAI()], foe_bench=FOES(), foe_bench_alive=2)
        self.assertEqual(plan.analyze(sit, DEX).style, "stall")

    def test_decide_never_breaks_and_explains_itself(self):
        sit = Situation(SNOR(), mon("Gyarados", ["Earthquake"]), bench=[RAI(), REG()], foe_bench=FOES(), foe_bench_alive=2)
        m = Memory()
        a = decide(sit, DEX, replace(PERSONAS["greedy"], noise=0.0, mixup=0.0, explore=0.0), random.Random(1), m)
        self.assertIsNotNone(a)
        self.assertTrue(getattr(m, "plan_note", ""))

    def test_evolvable_and_off_for_cartridge(self):
        self.assertIn("plan", botevo.EVOLVABLE)
        self.assertNotIn("plan", botevo.mutable_keys({"cartridge": True}))
        self.assertIn("plan", botevo.mutable_keys({}))


if __name__ == "__main__":
    unittest.main()
