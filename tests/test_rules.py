import os, random, sys, unittest
sys.path.insert(0, os.path.dirname(__file__))
from test_brain import DEX, mon
from ou_builder import rules, botevo
from ou_builder.brain import PERSONAS, Situation, decide, Action
from ou_builder.predict import Memory


def acts(*pairs):
    return [Action(k, n, s) for k, n, s in pairs]


class UniversalRules(unittest.TestCase):
    def top(self, ranked, sit, mem=None):
        return rules.apply(ranked, sit, DEX, mem)[0]

    def test_no_protect_when_burned_or_vs_sleeping_foe(self):
        me = mon("Skarmory", ["Protect", "Drill Peck"], status="brn")
        r = acts(("move", "Protect", 1.0), ("move", "Drill Peck", 0.5))
        self.assertEqual(self.top(r, Situation(me, mon("Snorlax", ["Return"]))).name, "Drill Peck")
        me = mon("Skarmory", ["Protect", "Drill Peck"])
        self.assertEqual(self.top(r, Situation(me, mon("Snorlax", ["Return"], status="slp"))).name, "Drill Peck")
        self.assertEqual(self.top(r, Situation(me, mon("Snorlax", ["Return"]))).name, "Protect")

    def test_no_status_on_statused_or_guts(self):
        me = mon("Gengar", ["Will-O-Wisp", "Thunderbolt"])
        r = acts(("move", "Will-O-Wisp", 1.0), ("move", "Thunderbolt", 0.5))
        self.assertEqual(self.top(r, Situation(me, mon("Snorlax", ["Return"], status="par"))).name, "Thunderbolt")

    def test_cure_status_move_first_when_teammate_frozen(self):
        me = mon("Blissey", ["Soft-Boiled", "Aromatherapy", "Seismic Toss"])
        sit = Situation(me, mon("Snorlax", ["Return"]), bench=[mon("Gengar", ["Thunderbolt"], status="frz")])
        r = acts(("move", "Seismic Toss", 1.0), ("move", "Aromatherapy", 0.2))
        self.assertEqual(self.top(r, sit).name, "Aromatherapy")

    def test_switch_to_cleric_when_teammate_asleep(self):
        me = mon("Skarmory", ["Spikes", "Drill Peck"])
        sit = Situation(me, mon("Snorlax", ["Return"]), bench=[mon("Blissey", ["Aromatherapy", "Soft-Boiled"]),
                                                              mon("Gengar", ["Thunderbolt"], status="slp")])
        r = acts(("move", "Drill Peck", 1.0), ("switch", "Blissey", 0.3))
        self.assertEqual(self.top(r, sit).name, "Blissey")

    def test_no_spikes_vs_rapid_spinner(self):
        me = mon("Skarmory", ["Spikes", "Drill Peck"])
        r = acts(("move", "Spikes", 1.0), ("move", "Drill Peck", 0.4))
        self.assertEqual(self.top(r, Situation(me, mon("Claydol", ["Earthquake"]))).name, "Drill Peck")

    def test_three_passive_turns_while_behind(self):
        me = mon("Skarmory", ["Protect", "Drill Peck"], hp=0.4)
        sit = Situation(me, mon("Snorlax", ["Return"]), bench=[mon("Blissey", ["Soft-Boiled"], hp=0.5)], foe_bench_alive=5)
        r = acts(("move", "Protect", 1.0), ("switch", "Blissey", 0.9), ("move", "Drill Peck", 0.3))
        mem = Memory()
        self.assertEqual(self.top(r, sit, mem).name, "Protect")
        mem.rules_passive = 3
        self.assertEqual(self.top(r, sit, mem).name, "Drill Peck")

    def test_passive_run_counting_and_persona_flag(self):
        mem = Memory()
        for a in (Action("move", "Protect"), Action("switch", "Blissey"), Action("move", "Surf")):
            rules.note_action(mem, a)
        self.assertEqual(mem.rules_passive, 0)
        rules.note_action(mem, Action("move", "Protect"))
        self.assertEqual(mem.rules_passive, 1)

    def test_evolvable_and_off_for_scripted(self):
        self.assertIn("rules", botevo.EVOLVABLE)
        self.assertIn("rules", botevo.mutable_keys(botevo.params_of(PERSONAS["greedy"])))
        self.assertNotIn("rules", botevo.mutable_keys(botevo.params_of(PERSONAS["spenser"])))
        self.assertNotIn("rules", botevo.mutable_keys(botevo.params_of(PERSONAS["noland"])))

    def test_decide_still_works_with_rules(self):
        me = mon("Skarmory", ["Protect", "Drill Peck"], status="brn")
        a = decide(Situation(me, mon("Snorlax", ["Return"])), DEX, PERSONAS["greedy"], random.Random(1), Memory())
        self.assertIsNotNone(a)


if __name__ == "__main__":
    unittest.main()
