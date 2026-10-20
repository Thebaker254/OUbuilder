"""Facts that hold for every bot: Sleep Clause, Focus Punch needs a Substitute, Rest's sleep is exactly two turns, switching again gets less likely."""
import os, random, sys, unittest
sys.path.insert(0, os.path.dirname(__file__))
from dataclasses import replace
from test_brain import DEX, mon
from ou_builder import brain, rules
from ou_builder.brain import PERSONAS, Action, Situation, decide, score_switches
from ou_builder.predict import Memory


def acts(*pairs):
    return [Action(k, n, s) for k, n, s in pairs]


class Facts(unittest.TestCase):
    def test_no_sleep_move_while_a_foe_sleeps(self):
        me = mon("Breloom", ["Spore", "Mach Punch"])
        r = acts(("move", "Spore", 1.0), ("move", "Mach Punch", 0.4))
        sleeper = mon("Milotic", ["Surf"], status="slp")
        sit = Situation(me, mon("Swampert", ["Surf"]), foe_bench=[sleeper], foe_bench_alive=2)
        self.assertEqual(rules.facts(r, sit, DEX)[0].name, "Mach Punch")
        awake = Situation(me, mon("Swampert", ["Surf"]))
        self.assertEqual(rules.facts(r, awake, DEX)[0].name, "Spore")

    def test_focus_punch_needs_a_substitute(self):
        r = acts(("move", "Focus Punch", 1.0), ("move", "Mach Punch", 0.6))
        foe = mon("Suicune", ["Surf"])
        bare = Situation(mon("Breloom", ["Focus Punch", "Mach Punch"]), foe)
        self.assertEqual(rules.facts(r, bare, DEX)[0].name, "Mach Punch")
        sub = Situation(mon("Breloom", ["Focus Punch", "Mach Punch"], substitute=True), foe)
        self.assertEqual(rules.facts(r, sub, DEX)[0].name, "Focus Punch")
        asleep = Situation(mon("Breloom", ["Focus Punch", "Mach Punch"]), mon("Suicune", ["Surf"], status="slp"))
        self.assertEqual(rules.facts(r, asleep, DEX)[0].name, "Focus Punch")


class RestWake(unittest.TestCase):
    MOVES = ["Rest", "Sleep Talk", "Return", "Earthquake"]

    def sit(self, turn):
        return Situation(mon("Snorlax", self.MOVES, status="slp", hp=0.6), mon("Swampert", ["Surf"]), turn=turn, my_last_move="")

    def test_sleep_talk_only_on_the_two_sleeping_turns(self):
        mem = Memory()
        used = Situation(mon("Snorlax", self.MOVES, hp=1.0), mon("Swampert", ["Surf"]), turn=5, my_last_move="rest")
        brain.track_rest(replace(used, me=replace(used.me, status="slp")), mem)    # Rest was used on turn 4
        self.assertEqual(mem.rest_info[1], 4)
        # turns 5 and 6: asleep, Sleep Talk is fine
        for t in (5, 6):
            s = brain.rest_wake(self.sit(t), mem)
            self.assertEqual(s.me.status, "slp")
        # turn 7: it wakes up and moves; showing it as awake keeps Sleep Talk out of the choice
        s = brain.rest_wake(self.sit(7), mem)
        self.assertEqual(s.me.status, "")
        a = decide(self.sit(7), DEX, PERSONAS["greedy"], random.Random(1), mem)
        self.assertNotEqual(a.name, "Sleep Talk")

    def test_a_sleep_from_the_foe_is_left_alone(self):
        mem = Memory()                                              # no Rest recorded
        s = brain.rest_wake(self.sit(9), mem)
        self.assertEqual(s.me.status, "slp")

    def test_another_pokemon_does_not_inherit_it(self):
        mem = Memory()
        mem.rest_info = ("skarmory", 1)
        self.assertEqual(brain.rest_wake(self.sit(9), mem).me.status, "slp")


class SwitchStreak(unittest.TestCase):
    def test_each_switch_in_a_row_costs_more_and_it_resets(self):
        me = mon("Lanturn", ["Thunderbolt"], hp=0.2)           # in danger, so switching is on the table
        bench = [mon("Skarmory", ["Drill Peck"])]
        p = PERSONAS["greedy"]
        scores = []
        for streak in (0, 1, 2, 3):
            sit = Situation(me, mon("Swampert", ["Surf", "Earthquake"]), bench=bench, turn=5, switch_streak=streak)
            sw = score_switches(sit, DEX, p, 0.2)
            scores.append(sw[0].score if sw else None)
        self.assertTrue(all(s is not None for s in scores))
        drops = [scores[i] - scores[i + 1] for i in range(3)]
        self.assertTrue(all(d > 0 for d in drops))
        self.assertGreater(drops[2], drops[0])                       # a bigger step every time
        self.assertGreater(scores[3], -9)                            # ... but never a hard ban


if __name__ == "__main__":
    unittest.main()
