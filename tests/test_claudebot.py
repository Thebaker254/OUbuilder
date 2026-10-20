import os
import random
import unittest
from dataclasses import replace

from ou_builder import brain, claudebot
from ou_builder.brain import MonView, Situation, decide, pick_forced_switch
from ou_builder.calc import combatant_from_set
from ou_builder.dex import Dex
from ou_builder.predict import Memory
from ou_builder.sets import parse_set, parse_team

HERE = os.path.dirname(__file__)
FULL_DEX = os.path.join(HERE, "..", "data", "dex.json")
TEAM = os.path.join(HERE, "..", "examples", "claude_team.txt")
CL = brain.PERSONAS["claude"]


class ClaudePersona(unittest.TestCase):
    def test_persona(self):
        p = brain.PERSONAS["claude"]
        self.assertEqual(p.nick, "Claude")
        self.assertEqual(p.script, "claude")
        self.assertEqual(p.fixed_team, "claude_team.txt")

    def test_handlers_cover_team(self):
        for m in ("gengar", "skarmory", "blissey", "tyranitar", "swampert", "zapdos"):
            self.assertIn(m, claudebot.HANDLERS)

    def test_team_file(self):
        with open(TEAM) as fh:
            txt = fh.read()
        self.assertEqual(txt.count("@ Leftovers"), 6)

    def test_skarmory_can_attack(self):
        """The replays' three ties: a Skarmory with no attacking move left alone against a resting Claydol."""
        with open(TEAM) as fh:
            sk = [s for s in parse_team(fh.read()) if s.species == "Skarmory"][0]
        self.assertIn("Drill Peck", sk.moves)
        self.assertIn("Toxic", sk.moves)            # Toxic and Protect are what beats the stall team (offline sim)
        self.assertIn("Protect", sk.moves)

    def test_zapdos_hits_swampert(self):
        """Round 2: one special Swampert walked through the team (Water/Ground: Thunderbolt does nothing, HP Ice ~22%). HP Grass does 80-95%."""
        with open(TEAM) as fh:
            z = [s for s in parse_team(fh.read()) if s.species == "Zapdos"][0]
        self.assertIn("Hidden Power Grass", z.moves)


@unittest.skipUnless(os.path.exists(FULL_DEX), "needs data/dex.json")
class Scenarios(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dex = Dex.load(FULL_DEX)
        with open(TEAM) as fh:
            cls.sets = {s.species.lower(): s for s in parse_team(fh.read())}

    def ours(self, sp, hp=1.0, status="", moves=None):
        s = self.sets[sp]
        c = combatant_from_set(self.dex, s)
        mv = moves if moves is not None else [m.lower().replace(" ", "").replace("-", "") for m in s.moves]
        return MonView(c, hp_frac=hp, status=status, usable_moves=mv)

    def foe(self, txt, hp=1.0, status=""):
        s = parse_set(txt)
        c = combatant_from_set(self.dex, s)
        return MonView(c, hp_frac=hp, status=status, usable_moves=[])

    CLAYDOL = "Claydol @ Leftovers\nAbility: Levitate\nEVs: 252 HP / 116 Def / 44 SpA / 96 SpD\nSassy Nature\n- Earthquake\n- Psychic\n- Rapid Spin\n- Rest\n"
    BLISSEY = "Blissey @ Leftovers\nAbility: Natural Cure\nEVs: 4 HP / 252 Def / 252 SpA\nBold Nature\n- Seismic Toss\n- Ice Beam\n- Aromatherapy\n- Soft-Boiled\n"

    def decide(self, sit, mem=None):
        return decide(sit, self.dex, CL, random.Random(1), mem or Memory())

    def test_no_roar_without_a_bench(self):
        """235 Roars failed in the replays: the foe had nothing left to drag in."""
        sk = self.ours("skarmory", moves=["spikes", "roar", "protect", "toxic", "drillpeck"])
        sit = Situation(sk, self.foe(self.CLAYDOL, status="tox"), bench=[], foe_bench_alive=0, foe_spikes=3, foe_used=("earthquake", "psychic"))
        a = self.decide(sit)
        self.assertNotEqual(a.name, "roar")
        self.assertIn(a.name, ("protect", "drillpeck"))       # Protect while the poison ticks, then peck
        b = self.decide(replace(sit, my_last_move="protect", turn=2))
        self.assertEqual((b.kind, b.name), ("move", "drillpeck"))

    def test_never_random_when_nothing_scores(self):
        sk = self.ours("skarmory", moves=["spikes", "toxic"])
        sit = Situation(sk, self.foe(self.CLAYDOL, status="tox"), bench=[], foe_bench_alive=0, foe_spikes=3)
        self.assertIsNotNone(self.decide(sit))

    def test_rest_sleep_is_a_free_turn(self):
        """A foe that just used Rest cannot move for two turns: hit it instead of switching around (the replays' Skarmory <-> Tyranitar loop)."""
        mem = Memory()
        cl = self.foe(self.CLAYDOL, status="slp")
        ttar = self.ours("tyranitar", hp=0.25)
        bench = [self.ours("skarmory"), self.ours("swampert"), self.ours("zapdos")]
        sit = Situation(ttar, cl, bench=bench, foe_bench_alive=0, turn=40, foe_last_move="rest", foe_used=("earthquake", "rest"))
        a = self.decide(sit, mem)
        self.assertEqual(a.kind, "move", a)
        self.assertNotIn(a.name, ("pursuit",))
        # next turn it is still asleep: still a free hit
        sit2 = replace(sit, turn=41, foe_last_move="")
        self.assertEqual(self.decide(sit2, mem).kind, "move")

    def test_no_status_into_a_sleeper(self):
        sk = self.ours("skarmory")
        cl = self.foe(self.CLAYDOL, status="slp")
        sit = Situation(sk, cl, bench=[self.ours("tyranitar")], foe_bench_alive=0, foe_spikes=3, turn=30, foe_last_move="rest")
        a = self.decide(sit)
        self.assertFalse(a.kind == "move" and a.name in ("toxic", "roar", "spikes"), a)

    def test_no_switch_into_death_by_spikes(self):
        """An 11% Swampert was switched into one layer of our own Spikes and fainted on the way in."""
        sk = self.ours("skarmory")
        swamp = self.ours("swampert", hp=0.11)
        sit = Situation(sk, self.foe(self.CLAYDOL), bench=[swamp], my_spikes=1, foe_bench_alive=1)
        s2 = claudebot.sanitize(sit, self.dex)
        self.assertEqual(s2.bench, [])
        self.assertFalse(s2.can_switch)
        t = claudebot.C(sit, self.dex, {})
        self.assertEqual(t.answers(), [])

    def test_forced_switch_counts_spikes(self):
        sit = Situation(self.ours("zapdos", hp=0.0), self.foe(self.CLAYDOL),
                        bench=[self.ours("swampert", hp=0.12), self.ours("skarmory", hp=0.9)], my_spikes=2, foe_bench_alive=1)
        self.assertEqual(pick_forced_switch(sit, self.dex, CL, random.Random(1)), "Skarmory")

    def test_gengar_hands_blissey_over_after_taunt(self):
        """The loss: Gengar Taunted Blissey, then stayed to Wisp a special attacker and trade 10% Thunderbolts for 22% Ice Beams."""
        mem = Memory()
        g = self.ours("gengar", hp=0.8)
        bl = self.foe(self.BLISSEY)
        bench = [self.ours("tyranitar"), self.ours("skarmory"), self.ours("swampert"), self.ours("zapdos"), self.ours("blissey")]
        sit = Situation(g, bl, bench=bench, foe_bench_alive=5, turn=1)
        first = self.decide(sit, mem)
        self.assertEqual(first.name, "taunt")
        sit2 = replace(sit, turn=2, my_last_move="taunt", foe_used=("icebeam",), foe_last_move="icebeam")
        a = self.decide(sit2, mem)
        self.assertNotEqual(a.name, "willowisp")
        self.assertEqual(a.kind, "switch", a)

    def test_pursuit_not_into_a_foe_that_is_winning(self):
        """Tyranitar Pursuited a Claydol that was Earthquaking it (it had no reason to flee): use the real attack."""
        tt = self.ours("tyranitar", hp=0.7)
        cl = self.foe(self.CLAYDOL, hp=0.86)
        sit = Situation(tt, cl, bench=[self.ours("skarmory")], foe_bench_alive=2, foe_used=("earthquake",), foe_last_move="earthquake")
        a = self.decide(sit)
        self.assertNotEqual(a.name, "pursuit")

    SWAMPERT_SP = "Swampert @ Leftovers\nAbility: Torrent\nEVs: 240 HP / 44 Def / 180 SpA / 44 Spe\nQuiet Nature\n- Hydro Pump\n- Ice Beam\n- Earthquake\n- Focus Punch\n"
    TTAR_FP = "Tyranitar @ Leftovers\nAbility: Sand Stream\nEVs: 248 HP / 248 Atk / 12 Spe\nAdamant Nature\n- Rock Slide\n- Earthquake\n- Focus Punch\n- Hidden Power Bug\n"

    def test_calibration_learns_a_harder_hitter(self):
        """A special Swampert hit Skarmory for 41% while the usage set said ~15%: the next estimate uses what really happened."""
        st = {}
        sk = self.ours("skarmory")
        sw = self.foe(self.SWAMPERT_SP)
        weak = replace(sw, comb=replace(sw.comb, stats=dict(sw.comb.stats, spa=sw.comb.stats["spa"] * 0.5)))   # what the bot believes
        s1 = Situation(sk, weak, bench=[self.ours("zapdos")], turn=5)
        claudebot.observe_hits(s1, self.dex, st)
        before = claudebot.foe_threat(s1, self.dex, st, sk)[0]
        s2 = Situation(replace(sk, hp_frac=0.55), weak, bench=[self.ours("zapdos")], turn=6, foe_last_move="hydropump", foe_used=("hydropump",),
                       my_last_move="spikes")
        claudebot.observe_hits(s2, self.dex, st)
        self.assertGreater(st["mult"][("swampert", "Special")], 1.2)
        after = claudebot.foe_threat(claudebot.calibrate(s2, st), self.dex, st, sk)[0]
        self.assertGreater(after, before * 1.2)

    def test_wisp_judged_by_shown_moves(self):
        sw = self.foe(self.SWAMPERT_SP)
        sit = Situation(self.ours("gengar"), sw, foe_used=("hydropump", "icebeam"))
        self.assertFalse(claudebot.foe_is_physical(sit, self.dex))
        self.assertTrue(claudebot.foe_is_physical(replace(sit, foe_used=("earthquake",)), self.dex))

    def test_cure_never_sends_blissey_into_focus_punch(self):
        """An 85% Blissey was sent in to cure a resting Swampert, into a Tyranitar that had shown Focus Punch."""
        mem = Memory()
        mem.rest_info = ("swampert", 27)
        swamp = self.ours("swampert", hp=0.24, status="slp")
        tt = self.foe(self.TTAR_FP)
        sit = Situation(swamp, tt, bench=[self.ours("blissey", hp=0.85), self.ours("skarmory"), self.ours("gengar", hp=0.78)], turn=29,
                        foe_used=("focuspunch",), foe_last_move="focuspunch", foe_bench_alive=4)
        a = self.decide(sit, mem)
        self.assertFalse(a.kind == "switch" and a.name == "Blissey", a)

    def test_wall_breaker_vs_soft_boiling_blissey(self):
        """23 turns of Blissey vs Blissey Seismic Toss while Tyranitar sat on the bench."""
        bl = self.ours("blissey", hp=0.85)
        foe = self.foe(self.BLISSEY, status="par")
        sit = Situation(bl, foe, bench=[self.ours("tyranitar"), self.ours("skarmory"), self.ours("zapdos")], turn=8, foe_bench_alive=5,
                        foe_used=("seismictoss", "softboiled"), my_last_move="seismictoss")
        a = self.decide(sit)
        self.assertEqual((a.kind, a.name), ("switch", "Tyranitar"), a)

    def test_sleep_factor(self):
        cl = self.foe(self.CLAYDOL, status="slp")
        sit = Situation(self.ours("skarmory"), cl, turn=10)
        st = {}
        claudebot.note_foe_rest(replace(sit, foe_last_move="rest"), st)
        self.assertEqual(claudebot.foe_sleep_factor(sit, st), 0.0)            # asleep on turns 10 and 11 after a Rest on turn 9
        self.assertEqual(claudebot.foe_sleep_factor(replace(sit, turn=11), st), 0.0)
        self.assertEqual(claudebot.foe_sleep_factor(replace(sit, turn=12), st), 0.5)  # may wake now
        self.assertEqual(claudebot.foe_sleep_factor(replace(sit, foe_used=("sleeptalk",)), st), 1.0)


if __name__ == "__main__":
    unittest.main()
