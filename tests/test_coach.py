import os, random, sys, tempfile, unittest
sys.path.insert(0, os.path.dirname(__file__))
from test_brain import DEX, mon
from ou_builder import coach, coachbot, coachreg
from ou_builder.brain import PERSONAS, Situation, decide, pick_forced_switch
from ou_builder.predict import Memory
from ou_builder.stats import UsageStats

FX = os.path.join(os.path.dirname(__file__), "fixtures")
ST = UsageStats.from_file(os.path.join(FX, "mini_chaos.json"))
SETS = open(os.path.join(FX, "mini_sets.txt")).read()
TEAM = """Skarmory @ Leftovers
Ability: Keen Eye
EVs: 252 HP / 252 Def / 4 SpD
Impish Nature
- Spikes
- Drill Peck
- Roar
- Protect

Blissey @ Leftovers
Ability: Natural Cure
EVs: 252 HP / 252 Def
Bold Nature
- Soft-Boiled
- Seismic Toss
- Aromatherapy
- Ice Beam

Gengar @ Leftovers
Ability: Levitate
EVs: 252 SpA / 252 Spe
Timid Nature
- Will-O-Wisp
- Taunt
- Thunderbolt
- Ice Punch
"""


class Coach(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.plan = coach.write_bot(TEAM, DEX, ST, "Testy", self.d.name, n_foes=10)

    def tearDown(self):
        self.d.cleanup()

    def test_files_and_roles(self):
        for f in ("testy_team.txt", "testy.json", "testy_guide.txt"):
            self.assertTrue(os.path.isfile(os.path.join(self.d.name, f)), f)
        m = self.plan["mons"]
        self.assertIn("spiker", m["skarmory"]["roles"])
        self.assertIn("phazer", m["skarmory"]["roles"])
        self.assertIn("cleric", m["blissey"]["roles"])
        self.assertIn("taunter", m["gengar"]["roles"])
        self.assertIn("status", m["gengar"]["roles"])
        self.assertEqual(self.plan["lead"], "skarmory")
        self.assertTrue(self.plan["answers"])
        for a in self.plan["answers"].values():
            self.assertTrue(set(a["switch"]) <= set(m))
        g = open(os.path.join(self.d.name, "testy_guide.txt")).read()
        self.assertIn("Switch to", g)
        self.assertIn("Aromatherapy", g)

    def test_plan_reloads_and_registers(self):
        p = coachreg.load_plan_file(os.path.join(self.d.name, "testy.json"))
        self.assertEqual(p["name"], "Testy")
        personas = {}
        from ou_builder.brain import Persona
        old = coachreg.COACH_DIRS
        coachreg.COACH_DIRS = (self.d.name,)
        try:
            names = coachreg.register_all(personas, Persona)
        finally:
            coachreg.COACH_DIRS = old
        self.assertEqual(names, ["testy"])
        pp = personas["testy"]
        self.assertEqual(pp.script, "coach:Testy")
        self.assertEqual(pp.fixed_team, "coach/testy_team.txt")
        self.assertEqual(pp.nick, "Testy")

    def play(self, me, foe, bench=(), mem=None, **kw):
        coachbot._PLANS["Testy"] = self.plan
        persona = PERSONAS["greedy"].__class__(**{**PERSONAS["greedy"].__dict__, "name": "testy", "script": "coach:Testy",
                                                   "noise": 0.0, "explore": 0.0, "mixup": 0.0})
        return decide(Situation(me, foe, bench=list(bench), **kw), DEX, persona, random.Random(1), mem or Memory())

    def sk(self, **kw):
        return mon("Skarmory", ["Spikes", "Drill Peck", "Roar", "Protect"], nature="Impish", **kw)

    def test_sets_spikes_then_other_jobs(self):
        a = self.play(self.sk(), mon("Dugtrio", ["Earthquake"]), foe_bench_alive=5)
        self.assertEqual(a.name, "Spikes")

    def test_no_spikes_against_rapid_spinner(self):
        a = self.play(self.sk(), mon("Starmie", ["Surf", "Rapid Spin"]), foe_bench_alive=5)
        self.assertNotEqual(a.name, "Spikes")

    def test_roars_boosts(self):
        a = self.play(self.sk(), mon("Snorlax", ["Return"], boosts={"atk": 2}), foe_bench_alive=5, foe_spikes=1)
        self.assertEqual(a.name, "Roar")

    def test_frozen_teammate_brings_the_cleric(self):
        bliss = mon("Blissey", ["Soft-Boiled", "Seismic Toss", "Aromatherapy", "Ice Beam"])
        gen = mon("Gengar", ["Will-O-Wisp", "Thunderbolt"], status="frz")
        a = self.play(self.sk(), mon("Dugtrio", ["Earthquake"]), [bliss, gen], foe_bench_alive=5)
        self.assertEqual((a.kind, a.name), ("switch", "Blissey"))
        a = self.play(bliss, mon("Dugtrio", ["Earthquake"]), [gen, self.sk()], foe_bench_alive=5)
        self.assertEqual(a.name, "Aromatherapy")

    def test_gengar_burns_a_physical_foe(self):
        gen = mon("Gengar", ["Will-O-Wisp", "Taunt", "Thunderbolt", "Ice Punch"], nature="Timid")
        a = self.play(gen, mon("Snorlax", ["Return"]), foe_bench_alive=5)
        self.assertIn(a.name, ("Will-O-Wisp", "Taunt"))

    def test_forced_switch_uses_the_plan(self):
        coachbot._PLANS["Testy"] = self.plan
        persona = PERSONAS["greedy"].__class__(**{**PERSONAS["greedy"].__dict__, "name": "testy", "script": "coach:Testy"})
        sit = Situation(self.sk(), mon("Dugtrio", ["Earthquake"]), bench=[mon("Blissey", ["Soft-Boiled"]), mon("Gengar", ["Thunderbolt"])])
        r = pick_forced_switch(sit, DEX, persona)
        self.assertIn(r, ("Blissey", "Gengar"))

    def test_missing_plan_falls_back_to_the_brain(self):
        coachbot._PLANS.pop("Nope", None)
        persona = PERSONAS["greedy"].__class__(**{**PERSONAS["greedy"].__dict__, "name": "nope", "script": "coach:Nope"})
        a = decide(Situation(self.sk(), mon("Dugtrio", ["Earthquake"])), DEX, persona, random.Random(1), Memory())
        self.assertIsNotNone(a)


if __name__ == "__main__":
    unittest.main()
