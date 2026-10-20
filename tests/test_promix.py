import os, sys, random, tempfile, unittest
sys.path.insert(0, os.path.dirname(__file__))
from dataclasses import replace
from test_brain import DEX, mon
from ou_builder import botevo, mixgov, promix
from ou_builder.brain import PERSONAS, Action, Situation, score_switches
from ou_builder.predict import Memory

LOG_H = "\n".join(["|player|p1|BotGreedy|1", "|player|p2|Alice|2", "|switch|p1a: A|Skarmory, M|100/100", "|switch|p2a: B|Snorlax, M|100/100",
                   "|turn|1", "|move|p1a: A|Spikes|p2a: B", "|move|p2a: B|Return|p1a: A", "|turn|2", "|move|p1a: A|Drill Peck|p2a: B",
                   "|move|p2a: B|Return|p1a: A", "|win|Alice"])
LOG_B = LOG_H.replace("Alice", "BotNoland")


class ProMixModel(unittest.TestCase):
    def test_only_the_people_in_a_game_are_counted(self):
        d = tempfile.mkdtemp()
        for name, log in (("human.log", LOG_H), ("bots.log", LOG_B)):
            p = os.path.join(d, name)
            open(p, "w").write(log)
            os.utime(p, (1, 1))
        m = promix.ProMix(None)
        m.scan(d, 1.0, humans_only=True)
        self.assertEqual(m.decisions, 2)                       # Alice's two turns only
        p, n = m.probs("snorlax", 1.0)
        self.assertEqual(max(p, key=p.get), "attack")             # (smoothed toward the overall mix, so not 100% from two turns)
        self.assertEqual(m.probs("snorlax", 1.0)[1], 2.0)
        self.assertEqual(m.probs("skarmory", 1.0)[1], 0.0)        # the bot is not learned from


class Setup:
    def __init__(self, probs):
        self.probs_ = probs

    def probs(self, species, hp):
        return self.probs_, 500.0


def ranked(*pairs):
    return [Action(k, n, s) for k, n, s in pairs]


class ProNudge(unittest.TestCase):
    def setUp(self):
        self.old = promix.ACTIVE
        promix.ACTIVE = Setup({"attack": 0.4, "switch": 0.4, "boost": 0.1, "status": 0.1})
        self.persona = replace(PERSONAS["greedy"], pro_bias=1.0)
        self.me = mon("Snorlax", ["Return", "Curse"])
        self.foe = mon("Swampert", ["Surf"], hp=1.0)

    def tearDown(self):
        promix.ACTIVE = self.old

    def sit(self):
        return Situation(self.me, self.foe, bench=[mon("Skarmory", ["Drill Peck"])], turn=5)

    def test_a_sensible_switch_is_lifted_over_an_attack_the_bot_overuses(self):
        mem = Memory()
        for _ in range(10):
            mixgov._counts(mem)["attack"] += 1
        r = ranked(("move", "Return", 0.50), ("switch", "Skarmory", 0.40))
        out = mixgov.pro_nudge(r, self.sit(), DEX, mem, self.persona)
        self.assertEqual(out[0].name, "Skarmory")
        self.assertIn("[pro", out[0].why)

    def test_a_pointless_switch_is_never_lifted(self):
        mem = Memory()
        for _ in range(10):
            mixgov._counts(mem)["attack"] += 1
        r = ranked(("move", "Return", 0.50), ("switch", "Skarmory", -0.20))     # its own score says there is no reason to go
        out = mixgov.pro_nudge(r, self.sit(), DEX, mem, self.persona)
        self.assertEqual(out[0].name, "Return")
        self.assertEqual([a.score for a in out if a.name == "Skarmory"], [-0.20])

    def test_a_play_far_below_the_best_attack_is_not_lifted(self):
        mem = Memory()
        for _ in range(10):
            mixgov._counts(mem)["attack"] += 1
        r = ranked(("move", "Return", 1.50), ("move", "Curse", 0.30))
        out = mixgov.pro_nudge(r, self.sit(), DEX, mem, self.persona)
        self.assertEqual(out[0].name, "Return")

    def test_off_with_zero_bias_with_a_knockout_or_without_data(self):
        mem = Memory()
        r = ranked(("move", "Return", 0.50), ("switch", "Skarmory", 0.40))
        zero = replace(self.persona, pro_bias=0.0)
        self.assertEqual(mixgov.pro_nudge(r, self.sit(), DEX, mem, zero), r)
        ko = Situation(self.me, mon("Swampert", ["Surf"], hp=0.05), bench=[mon("Skarmory", ["Drill Peck"])], turn=5)
        self.assertEqual(mixgov.pro_nudge(r, ko, DEX, mem, self.persona), r)
        promix.ACTIVE = None
        self.assertEqual(mixgov.pro_nudge(r, self.sit(), DEX, mem, self.persona), r)

    def test_stronger_bias_pulls_harder(self):
        mem = Memory()
        for _ in range(10):
            mixgov._counts(mem)["attack"] += 1
        r = ranked(("move", "Return", 0.50), ("switch", "Skarmory", 0.40))
        lo = mixgov.pro_nudge(r, self.sit(), DEX, mem, replace(self.persona, pro_bias=0.3))
        hi = mixgov.pro_nudge(r, self.sit(), DEX, mem, replace(self.persona, pro_bias=1.2))
        gap = lambda o: next(a.score for a in o if a.name == "Skarmory") - next(a.score for a in o if a.name == "Return")
        self.assertGreater(gap(hi), gap(lo))


class SwitchReasons(unittest.TestCase):
    def test_pro_bias_widens_the_switches_considered_but_only_better_matchups(self):
        me = mon("Snorlax", ["Return", "Earthquake"])
        foe = mon("Skarmory", ["Drill Peck"])
        bench = [mon("Lanturn", ["Thunderbolt", "Ice Beam"])]
        sit = Situation(me, foe, bench=bench, turn=5)
        self.assertEqual(len(score_switches(sit, DEX, PERSONAS["greedy"], 0.5)), 0)
        got = score_switches(sit, DEX, PERSONAS["serral"], 0.5)
        self.assertEqual([a.name for a in got], ["Lanturn"])
        low = Situation(me, foe, bench=[mon("Lanturn", ["Thunderbolt", "Ice Beam"], hp=0.3)], turn=5)
        self.assertEqual(score_switches(low, DEX, PERSONAS["serral"], 0.5), [])      # a nearly dead Pokemon is not a reason


class Serral(unittest.TestCase):
    def test_persona(self):
        p = PERSONAS["serral"]
        self.assertEqual((p.avatar, p.nick, p.best_team), ("gentleman-gen2", "Serral", True))
        self.assertGreater(p.pro_bias, 0)

    def test_pro_bias_evolves_and_old_bots_without_it_still_mutate(self):
        self.assertIn("pro_bias", botevo.EVOLVABLE)
        params = botevo.params_of(PERSONAS["serral"])
        self.assertEqual(params["pro_bias"], 1.0)
        v = botevo.make_persona("ev9x1", {"base": "serral", "params": params})
        self.assertEqual(v.pro_bias, 1.0)
        old = {k: x for k, x in params.items() if k != "pro_bias"}
        seen = set()
        for seed in range(60):
            new, _ = botevo.mutate_params(dict(old), random.Random(seed))
            seen.add("pro_bias" in new)
        self.assertIn(True, seen)
        self.assertNotIn("pro_bias", botevo.mutable_keys({"scripted": True}))
        self.assertNotIn("pro_bias", botevo.mutable_keys({"cartridge": True}))
        self.assertIn("serral", botevo.BASES)


if __name__ == "__main__":
    unittest.main()
