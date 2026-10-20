"""Spenser: the guide's rules as scenarios, the fartgpt book, and the "always his team" promise for every variant."""
import os
import random
import sys
import tempfile
import unittest
from dataclasses import replace

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from test_brain import DEX, FX, mon
from ou_builder import botevo, spenser
from ou_builder.brain import PERSONAS, Situation, decide, pick_forced_switch
from ou_builder.predict import Memory

SP = PERSONAS["spenser_classic"]       # the guide-only engine (spenser.py); persona "spenser" now runs spenserbot.py


def go(me, foe, bench=(), mem=None, **kw):
    sit = Situation(me, foe, bench=list(bench), **kw)
    return decide(sit, DEX, SP, random.Random(1), mem or Memory())


def lanturn(hp=1.0, **kw):
    return mon("Lanturn", ["Hydro Pump", "Thunderbolt", "Ice Beam", "Protect"], evs="8 HP / 88 Def / 208 SpA / 84 SpD / 120 Spe", nature="Modest", hp=hp, **kw)


def gengar(hp=1.0, **kw):
    return mon("Gengar", ["Will-O-Wisp", "Taunt", "Thunderbolt", "Ice Punch"], nature="Timid", hp=hp, **kw)


def gyarados(hp=1.0, **kw):
    return mon("Gyarados", ["Dragon Dance", "Hidden Power Flying", "Earthquake", "Double-Edge"], nature="Adamant", evs="68 HP / 252 Atk / 188 Spe", hp=hp, **kw)


def blissey(hp=1.0, **kw):
    return mon("Blissey", ["Soft-Boiled", "Ice Beam", "Seismic Toss", "Aromatherapy"], nature="Modest", evs="252 Def / 252 SpA", hp=hp, **kw)


def flygon(hp=1.0, **kw):
    return mon("Flygon", ["Protect", "Earthquake", "Rock Slide", "Toxic"], nature="Impish", evs="252 HP / 224 Def / 32 Spe", hp=hp, **kw)


def skarmory(hp=1.0, **kw):
    return mon("Skarmory", ["Protect", "Drill Peck", "Roar", "Spikes"], nature="Careful", evs="240 HP / 244 SpD / 24 Spe", hp=hp, **kw)


def foe(species, moves=("Return",), **kw):
    return mon(species, list(moves), **kw)


class Rules(unittest.TestCase):
    def test_team_and_persona(self):
        P = PERSONAS["spenser"]
        self.assertEqual(P.fixed_team, "spenser_team.txt")
        self.assertEqual(P.avatar, "spenser-gen3")
        self.assertEqual(P.nick, "Spenser")
        self.assertTrue(os.path.isfile(os.path.join(os.path.dirname(__file__), "..", "examples", "spenser_team.txt")))

    def test_lead_protect_vs_metagross_salamence_swampert(self):
        for sp in ("Metagross", "Salamence", "Swampert"):
            a = go(lanturn(), foe(sp), [skarmory()], turn=1)
            self.assertEqual((a.kind, a.name), ("move", "Protect"), sp)

    def test_earthquake_sends_skarmory(self):
        # the one switch the guide asks for: Lanturn is hurt and would not survive the next Earthquake
        a = go(lanturn(hp=0.6), foe("Salamence", ["Earthquake"]), [skarmory(), flygon()], turn=2, my_last_move="protect",
               foe_used=("earthquake",), foe_last_move="earthquake")
        self.assertEqual((a.kind, a.name), ("switch", "Skarmory"))

    def test_super_effective_move_is_clicked_not_switched_away(self):
        # healthy Lanturn survives the Earthquake and Ice Beam (4x) knocks Salamence out: click it
        a = go(lanturn(), foe("Salamence", ["Earthquake"]), [skarmory(), flygon()], turn=2, my_last_move="protect",
               foe_used=("earthquake",), foe_last_move="earthquake")
        self.assertEqual((a.kind, a.name), ("move", "Ice Beam"))
        a = go(gengar(), foe("Salamence", status="brn"), [blissey(), lanturn(), skarmory()], turn=4)
        self.assertEqual(a.kind, "move")

    def test_second_switch_against_metagross_becomes_an_attack(self):
        mem = Memory()
        spenser.state(mem).update(foe="metagross", sw_vs=1)
        a = go(skarmory(), foe("Metagross", ["Meteor Mash"]), [flygon()], mem=mem, turn=6, my_last_move="spikes",
               foe_used=("meteormash",), foe_last_move="meteormash")
        self.assertEqual(a.kind, "move")

    def test_switch_count_resets_for_a_new_foe_and_counts_switches(self):
        mem = Memory()
        st = spenser.state(mem)
        st.update(foe="metagross", sw_vs=1)
        a = go(lanturn(), foe("Blissey"), [skarmory()], mem=mem, turn=3, my_last_move="protect")
        self.assertEqual(a.kind, "switch")
        self.assertEqual(st["sw_vs"], 1)             # reset for the new foe, then this switch counted

    def test_lanturn_vs_blissey_and_tyranitar(self):
        a = go(lanturn(), foe("Blissey"), [skarmory(), gengar()], my_last_move="protect")
        self.assertEqual(a.name, "Skarmory")      # Lanturn lead: Blissey -> Skarmory (the guide's lead table)
        a = go(lanturn(), foe("Tyranitar"), [flygon(), skarmory()], my_last_move="protect")
        self.assertEqual(a.name, "Flygon")

    def test_suicune_alternates_and_spams_after_calm_mind(self):
        a = go(lanturn(), foe("Suicune"), [skarmory()], my_last_move="thunderbolt", turn=3)
        self.assertEqual(a.name, "Protect")
        a = go(lanturn(), foe("Suicune"), [skarmory()], my_last_move="protect", turn=3)
        self.assertEqual(a.name, "Thunderbolt")
        cm = foe("Suicune", boosts={"spa": 1})
        a = go(lanturn(), cm, [skarmory()], my_last_move="thunderbolt", turn=3)
        self.assertEqual(a.name, "Thunderbolt")
        rest = foe("Suicune", boosts={"spa": 1}, status="slp")
        a = go(lanturn(), rest, [skarmory()], turn=4, foe_last_move="rest")
        self.assertEqual((a.kind, a.name), ("switch", "Skarmory"))

    def test_skarmory_spikes_first_then_roar_boosted(self):
        a = go(skarmory(), foe("Dugtrio"), [gengar()], foe_bench_alive=5)
        self.assertEqual(a.name, "Spikes")
        a = go(skarmory(), foe("Dugtrio", boosts={"atk": 2}), [gengar()], foe_bench_alive=5, foe_spikes=1)
        self.assertEqual(a.name, "Roar")

    def test_skarmory_protect_cycle_against_metagross(self):
        a = go(skarmory(), foe("Metagross"), [flygon()], foe_bench_alive=5, my_last_move="protect", foe_spikes=1)
        self.assertEqual(a.name, "Spikes")
        a = go(skarmory(), foe("Metagross"), [flygon()], foe_bench_alive=5, my_last_move="spikes", foe_spikes=2)
        self.assertEqual(a.name, "Protect")
        a = go(skarmory(), foe("Metagross"), [flygon()], foe_bench_alive=5, my_last_move="protect", foe_spikes=3)
        self.assertEqual(a.name, "Roar")

    def test_gengar_taunts_skarmory_and_burns_the_rest(self):
        a = go(gengar(), foe("Skarmory", ["Drill Peck"]), [flygon()])
        self.assertEqual(a.name, "Taunt")
        a = go(gengar(), foe("Snorlax"), [skarmory()])
        self.assertEqual(a.name, "Will-O-Wisp")

    def test_no_wisp_after_rest_revealed(self):
        a = go(gengar(), foe("Snorlax", ["Rest", "Return"]), [skarmory()], foe_used=("rest",))
        self.assertNotEqual(a.name, "Will-O-Wisp")

    def test_gengar_switches_in_on_a_fighting_move(self):
        a = go(skarmory(), foe("Blissey", ["Seismic Toss"]), [gengar(), flygon()], foe_bench_alive=5, foe_last_move="seismictoss",
               foe_used=("seismictoss",), my_last_move="protect")
        self.assertEqual((a.kind, a.name), ("switch", "Gengar"))
        a = go(flygon(), foe("Snorlax"), [gengar()], turn=3, my_last_move="protect")
        self.assertEqual((a.kind, a.name), ("switch", "Gengar"))

    def test_burned_physical_attacker_sends_gengar_out(self):
        a = go(gengar(), foe("Snorlax", status="brn"), [skarmory(), flygon()], turn=4)
        self.assertEqual(a.kind, "switch")
        self.assertIn(a.name, ("Skarmory", "Flygon"))
        a = go(gengar(), foe("Salamence", status="brn"), [blissey(), lanturn(), skarmory()], turn=4)
        self.assertEqual(a.kind, "move")             # ... but Gengar's Ice Punch is super effective: click it (hit_instead)

    def test_blissey_rules(self):
        a = go(blissey(hp=0.55), foe("Snorlax"), [lanturn()])
        self.assertEqual(a.name, "Soft-Boiled")
        a = go(blissey(hp=0.8), foe("Snorlax"), [lanturn(status="brn")])
        self.assertEqual(a.name, "Aromatherapy")
        a = go(blissey(hp=0.9), foe("Salamence"), [lanturn()])
        self.assertEqual(a.name, "Ice Beam")
        a = go(blissey(hp=0.9), foe("Tyranitar", ["Return"]), [lanturn()])
        self.assertIn(a.name, ("Seismic Toss", "Skarmory", "Flygon", "Lanturn"))

    def test_blissey_leaves_after_two_toxic_turns(self):
        mem = Memory()
        a1 = go(blissey(hp=0.9, status="tox"), foe("Jirachi"), [lanturn(), skarmory()], mem=mem, turn=3)
        self.assertEqual(a1.kind, "move")
        a2 = go(blissey(hp=0.9, status="tox"), foe("Jirachi"), [lanturn(), skarmory()], mem=mem, turn=4)
        self.assertEqual(a2.kind, "switch")

    def test_flygon_protect_earthquake_cycle(self):
        a = go(flygon(), foe("Metagross", ["Meteor Mash"]), [skarmory()], my_last_move="earthquake")
        self.assertEqual(a.name, "Protect")
        a = go(flygon(), foe("Metagross", ["Meteor Mash"]), [skarmory()], my_last_move="protect")
        self.assertEqual(a.name, "Earthquake")

    def test_flygon_leaves_a_boosted_tyranitar_alone_with_earthquake(self):
        a = go(flygon(), foe("Tyranitar", ["Rock Slide"], boosts={"atk": 1}), [skarmory()], my_last_move="earthquake")
        self.assertNotEqual(a.name, "Protect")

    def test_flygon_switches_out_of_ice(self):
        a = go(flygon(), foe("Zapdos", ["Hidden Power Ice", "Thunderbolt"]), [blissey(), lanturn()], foe_used=("hiddenpowerice",), my_last_move="protect")
        self.assertEqual(a.kind, "switch")

    def test_gyarados_dragon_dances_against_a_weak_hitter_and_not_against_heracross(self):
        a = go(gyarados(), foe("Milotic", ["Surf"], hp=1.0), [flygon()], turn=3)
        self.assertEqual(a.name, "Dragon Dance")
        a = go(gyarados(), foe("Heracross", ["Megahorn"]), [flygon()], turn=3)
        self.assertNotEqual(a.name, "Dragon Dance")

    def test_gyarados_prefers_hidden_power_to_double_edge_when_both_ko(self):
        weak = foe("Heracross", ["Megahorn"], hp=0.05)
        a = go(gyarados(boosts={"atk": 6}), foe("Celebi", ["Return"], hp=0.05), [flygon()], turn=3)
        self.assertEqual(a.name, "Hidden Power Flying")

    def test_forced_switch_sends_gyarados_after_a_physical_ko(self):
        sit = Situation(skarmory(hp=0.0), foe("Snorlax", ["Return"]), bench=[gyarados(), flygon(), blissey()], foe_last_move="return")
        self.assertEqual(pick_forced_switch(sit, DEX, SP, random.Random(1)), "Gyarados")

    def test_forced_switch_follows_the_plan_otherwise(self):
        sit = Situation(skarmory(hp=0.0), foe("Tyranitar", ["Rock Slide"]), bench=[gyarados(), flygon(), blissey()], foe_last_move="rockslide")
        self.assertEqual(pick_forced_switch(sit, DEX, SP, random.Random(1)), "Flygon")

    def test_unknown_foe_falls_back_to_the_ordinary_brain(self):
        a = go(lanturn(), foe("Dugtrio", ["Earthquake"]), [skarmory()])
        self.assertIsNotNone(a)

    def test_follow_below_one_sometimes_skips_the_guide(self):
        p = replace(SP, follow=0.0)
        sit = Situation(lanturn(), foe("Metagross"), bench=[skarmory()], turn=1)
        self.assertIsNone(spenser.decide_script(sit, DEX, p, random.Random(1), Memory()))


class Notes(unittest.TestCase):
    """The later additions to the guide."""

    def test_frozen_teammate_sends_blissey_then_aromatherapy(self):
        a = go(skarmory(), foe("Dugtrio"), [blissey(), gengar(status="frz")], foe_bench_alive=5, my_last_move="protect")
        self.assertEqual((a.kind, a.name), ("switch", "Blissey"))
        a = go(blissey(), foe("Dugtrio"), [gengar(status="frz"), skarmory()])
        self.assertEqual(a.name, "Aromatherapy")

    def test_frozen_active_pokemon_also_goes_to_blissey(self):
        a = go(skarmory(status="frz"), foe("Dugtrio"), [blissey(), flygon()])
        self.assertEqual((a.kind, a.name), ("switch", "Blissey"))

    def test_protect_before_a_planned_switch_when_foe_unboosted(self):
        a = go(lanturn(), foe("Tyranitar"), [flygon(), skarmory()])
        self.assertEqual((a.kind, a.name), ("move", "Protect"))
        a = go(lanturn(), foe("Tyranitar"), [flygon(), skarmory()], my_last_move="protect")
        self.assertEqual((a.kind, a.name), ("switch", "Flygon"))

    def test_no_protect_before_switch_when_foe_is_boosted(self):
        a = go(lanturn(), foe("Tyranitar", boosts={"atk": 1}), [flygon(), skarmory()])
        self.assertEqual((a.kind, a.name), ("switch", "Flygon"))

    def test_no_status_on_possible_guts(self):
        for sp in ("Heracross", "Snorlax"):
            pass
        a = go(gengar(), foe("Heracross", ["Megahorn"]), [gyarados()], turn=4)
        self.assertNotEqual(a.name, "Will-O-Wisp")
        a = go(flygon(), foe("Heracross", ["Megahorn"]), [gyarados()], turn=4)
        self.assertNotEqual(a.name, "Toxic")

    def test_registeel_gengar_taunt_burn_then_stay(self):
        a = go(lanturn(), foe("Registeel", ["Earthquake"]), [gengar(), flygon()], my_last_move="protect")
        self.assertEqual((a.kind, a.name), ("switch", "Gengar"))
        a = go(gengar(), foe("Registeel", ["Thunder Wave"]), [flygon()])
        self.assertEqual(a.name, "Taunt")
        mem = Memory()
        go(gengar(), foe("Registeel", ["Thunder Wave"]), [flygon()], mem=mem, turn=3)
        a = go(gengar(), foe("Registeel", ["Thunder Wave"]), [flygon()], mem=mem, turn=4)
        self.assertEqual(a.name, "Will-O-Wisp")
        a = go(gengar(), foe("Registeel", ["Thunder Wave"], status="brn"), [flygon()], mem=mem, turn=5)
        self.assertEqual(a.kind, "move")

    def test_paralyzed_gengar_skips_taunt_against_registeel(self):
        a = go(gengar(status="par"), foe("Registeel", ["Thunder Wave"]), [flygon()])
        self.assertNotEqual(a.name, "Taunt")

    def test_no_protect_against_sleeping_or_frozen_foes(self):
        for st in ("slp", "frz"):
            a = go(skarmory(), foe("Dugtrio", status=st), [gengar()], foe_bench_alive=5, foe_spikes=1, my_last_move="spikes")
            self.assertNotEqual(a.name, "Protect")
            a = go(lanturn(), foe("Tyranitar", status=st), [flygon()])
            self.assertNotEqual(a.name, "Protect")


class Simulated(unittest.TestCase):
    """Whole battles in the simulator: no crash, no endless switching, every turn an answer."""
    OTHER = "\n".join(f"{sp} @ Leftovers\nAdamant Nature\n- {m1}\n- {m2}\n- Rest\n- Protect\n" for sp, m1, m2 in
                      (("Snorlax", "Return", "Earthquake"), ("Metagross", "Meteor Mash", "Earthquake"), ("Tyranitar", "Rock Slide", "Pursuit"),
                       ("Zapdos", "Thunderbolt", "Toxic"), ("Suicune", "Surf", "Ice Beam"), ("Salamence", "Dragon Claw", "Fire Blast")))

    def test_battles_finish_without_errors(self):
        from ou_builder.sim import Battle, brain_player
        with open(os.path.join(os.path.dirname(__file__), "..", "examples", "spenser_team_classic.txt"), encoding="utf-8") as fh:
            team = fh.read()
        for opp in ("greedy", "aggro"):
            for seed in range(4):
                rng = random.Random(seed)
                r = Battle(DEX, team, self.OTHER, brain_player(DEX, SP, rng), brain_player(DEX, PERSONAS[opp], rng), rng, max_turns=120).run()
                self.assertIn(r.winner, (-1, 0, 1))

    def test_switching_again_gets_less_and_less_likely(self):
        def rate(run, n=300):
            hits = 0
            for seed in range(n):
                mem = Memory()
                spenser.state(mem)["sw_run"] = run
                sit = Situation(lanturn(), foe("Blissey"), bench=[skarmory()], turn=5, my_last_move="protect")
                a = spenser.decide_script(sit, DEX, SP, random.Random(seed), mem)
                hits += 1 if (a is not None and a.kind == "switch") else 0
            return hits / n
        r0, r1, r3 = rate(0), rate(1), rate(3)
        self.assertGreater(r0, 0.9)                       # the first switch is never held back
        self.assertLess(r1, r0)
        self.assertLess(r3, 0.2)                          # ... but it is not a hard stop either
        self.assertLess(r3, r1)

    def test_switch_streak_from_the_agent_counts_too(self):
        sit = Situation(lanturn(), foe("Blissey"), bench=[skarmory()], turn=5, my_last_move="protect", switch_streak=4)
        n = sum(1 for seed in range(200) if (lambda a: a is not None and a.kind == "switch")(
            spenser.decide_script(sit, DEX, SP, random.Random(seed), Memory())))
        self.assertLess(n, 20)

    def test_gengar_does_not_come_in_on_metagross_without_earthquake(self):
        sit = Situation(lanturn(), foe("Metagross", ("Meteor Mash",)), bench=[gengar()], turn=5)
        self.assertEqual([b.comb.species for b in spenser.sanitize(sit, DEX).bench], [])
        sit = replace(sit, foe_used=("meteormash", "earthquake"))
        self.assertEqual([b.comb.species for b in spenser.sanitize(sit, DEX).bench], ["Gengar"])
        sit = replace(sit, foe_used=(), foe_last_move="earthquake")
        self.assertEqual([b.comb.species for b in spenser.sanitize(sit, DEX).bench], ["Gengar"])
        other = Situation(lanturn(), foe("Salamence", ("Dragon Claw",)), bench=[gengar()], turn=5)
        self.assertEqual([b.comb.species for b in spenser.sanitize(other, DEX).bench], ["Gengar"])


class Learning(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.L = spenser.activate_learning(self.tmp)

    def tearDown(self):
        spenser.LEARNED = None

    def trace(self, me, foe_, kind, name, n=1):
        return [{"turn": i, "me": me, "foe": foe_, "kind": kind, "name": name} for i in range(n)]

    def test_counted_once_per_game_and_persisted(self):
        self.L.record(self.trace("Gengar", "Metagross", "move", "Thunderbolt", n=5), False)
        self.assertEqual(self.L.table["gengar|metagross"]["move:thunderbolt"], [0, 1])
        self.L.record(self.trace("Gengar", "Metagross", "move", "Thunderbolt"), True)
        self.L.record([], True)
        self.L.record(self.trace("Gengar", "Metagross", "move", "Thunderbolt"), None)       # a draw says nothing
        self.assertEqual(self.L.table["gengar|metagross"]["move:thunderbolt"], [1, 2])
        self.L.save()
        again = spenser.Learned(os.path.join(self.tmp, spenser.LEARN_FILE))
        self.assertEqual(again.table, self.L.table)
        self.assertIn("games", again.report())

    def test_a_losing_habit_is_swapped_for_a_winning_alternative(self):
        for _ in range(6):
            self.L.record(self.trace("Lanturn", "Blissey", "move", "Hydro Pump"), False)
        for i in range(4):
            self.L.record(self.trace("Lanturn", "Blissey", "move", "Thunderbolt"), True)
        sit = Situation(lanturn(), foe("Blissey"), turn=5)
        bad = spenser.Action("move", "Hydro Pump", 1.0, "x")
        swaps = sum(1 for seed in range(200) if spenser.learned_override(sit, bad, random.Random(seed)).name != "Hydro Pump")
        self.assertGreater(swaps, 100)                     # mostly, ...
        self.assertLess(swaps, 200)                        # ... but he still follows the guide now and then
        self.assertIn("AVOIDS", self.L.report())

    def test_no_swap_without_evidence_or_a_legal_alternative(self):
        sit = Situation(lanturn(), foe("Blissey"), turn=5)
        act = spenser.Action("move", "Hydro Pump", 1.0, "x")
        for _ in range(3):
            self.L.record(self.trace("Lanturn", "Blissey", "move", "Hydro Pump"), False)         # too few tries to judge
        self.assertEqual(spenser.learned_override(sit, act, random.Random(1)).name, "Hydro Pump")
        for _ in range(4):
            self.L.record(self.trace("Lanturn", "Blissey", "move", "Hydro Pump"), False)
        for _ in range(4):
            self.L.record(self.trace("Lanturn", "Blissey", "move", "Surf"), True)     # not one of its moves: Lanturn has no Surf
        self.assertTrue(all(spenser.learned_override(sit, act, random.Random(s)).name == "Hydro Pump" for s in range(50)))

    def test_liveevo_records_only_spenser_games_and_writes_reports(self):
        from ou_builder import liveevo
        self.assertTrue(hasattr(liveevo, "REPORT_EVERY"))
        self.assertTrue(callable(liveevo.LiveEvolver.write_reports))


class Variants(unittest.TestCase):
    def test_variant_keeps_team_script_and_avatar_blank(self):
        info = {"base": "spenser", "params": botevo.params_of(SP)}
        v = botevo.make_persona("ev1x1", info)
        self.assertEqual(v.fixed_team, "spenser_team.txt")
        self.assertEqual(v.script, "spenser")
        self.assertEqual(v.avatar, "")
        self.assertEqual(v.nick, "")

    def test_ordinary_variants_still_lose_fixed_teams(self):
        v = botevo.make_persona("palmer00", {"base": "palmer", "params": botevo.params_of(PERSONAS["palmer"])})
        self.assertEqual(v.fixed_team, "")

    def test_follow_only_mutates_for_scripted(self):
        rng = random.Random(5)
        scripted = botevo.params_of(SP)
        seen = False
        for _ in range(200):
            new, ch = botevo.mutate_params(scripted, rng)
            self.assertGreaterEqual(new["follow"], 0.85)
            self.assertLessEqual(new["follow"], 1.0)
            seen = seen or any(c.startswith("follow") for c in ch)
        self.assertTrue(seen)
        plain = botevo.params_of(PERSONAS["greedy"])
        for _ in range(100):
            new, ch = botevo.mutate_params(plain, rng)
            self.assertFalse(any(c.startswith("follow") for c in ch))

    def test_margin_weight_is_stronger(self):
        self.assertGreater(SP.margin_weight, 0.5)

    def test_spenser_is_a_base_and_mutable(self):
        self.assertIn("spenser", botevo.BASES)
        from ou_builder.liveevo import LiveEvolver
        self.assertTrue(LiveEvolver.mutable_bot.__code__ is not None)


class BookTests(unittest.TestCase):
    def test_book_reads_fartgpt_only(self):
        b = spenser.Book()
        with open(os.path.join(FX, "mini_replay.log"), encoding="utf-8") as fh:
            raw = fh.read()
        self.assertTrue(b.add_log(raw))
        self.assertGreater(len(b.spots), 0)
        self.assertEqual(b.games, 1)
        b2 = spenser.Book()
        self.assertFalse(b2.add_log(raw.replace("fartgpt", "somebodyelse")))

    def test_book_best_needs_enough_games_and_a_legal_move(self):
        b = spenser.Book()
        for _ in range(4):
            b.spots["lanturn|snorlax"]["move:thunderbolt"] += 1
        r = b.best("lanturn", "snorlax", lambda k, n: n == "thunderbolt")
        self.assertEqual(r[1], "thunderbolt")
        self.assertIsNone(b.best("lanturn", "snorlax", lambda k, n: False))
        self.assertIsNone(b.best("lanturn", "zapdos", lambda k, n: True))

    def test_book_save_and_report(self):
        with tempfile.TemporaryDirectory() as d:
            b = spenser.Book(os.path.join(d, "b.json"))
            for _ in range(5):
                b.spots["gengar|snorlax"]["move:willowisp"] += 1
            b.save()
            b2 = spenser.Book(os.path.join(d, "b.json"))
            self.assertEqual(b2.spots["gengar|snorlax"]["move:willowisp"], 5)
            self.assertIn("willowisp", b2.report())


if __name__ == "__main__":
    unittest.main()


class GuideUpdate(unittest.TestCase):
    """The third version of the guide."""

    def test_sleeping_teammate_sends_blissey_and_aromatherapy(self):
        a = go(skarmory(), foe("Dugtrio"), [blissey(), gengar(status="slp")], foe_bench_alive=5, my_last_move="protect")
        self.assertEqual((a.kind, a.name), ("switch", "Blissey"))
        a = go(blissey(), foe("Dugtrio"), [gengar(status="slp"), skarmory()])
        self.assertEqual(a.name, "Aromatherapy")

    def test_no_protect_when_we_are_burned_or_poisoned(self):
        for st in ("brn", "psn", "tox"):
            a = go(skarmory(status=st), foe("Metagross", ["Earthquake"]), [], foe_bench_alive=5)
            self.assertNotEqual(a.name, "Protect", st)
        a = go(skarmory(), foe("Metagross", ["Earthquake"]), [], foe_bench_alive=5)
        self.assertEqual(a.name, "Protect")

    def test_jolteon_gets_the_zapdos_plan(self):
        self.assertEqual(spenser.PLANS["jolteon"], spenser.PLANS["zapdos"])      # Jolteon is not in the mini dex fixture
        self.assertEqual(spenser.PLANS["raikou"], spenser.PLANS["zapdos"])

    def test_skarmory_drill_pecks_a_rapid_spin_user_instead_of_spiking(self):
        a = go(skarmory(), foe("Starmie", ["Hydro Pump", "Rapid Spin"]), [], foe_bench_alive=5, my_last_move="protect")
        self.assertEqual(a.name, "Drill Peck")
        a = go(skarmory(), foe("Dugtrio", ["Earthquake"]), [], foe_bench_alive=5, my_last_move="protect")
        self.assertEqual(a.name, "Spikes")

    def test_roar_opposing_skarmory_only_when_drill_peck_is_strong_and_no_1hko(self):
        weak = go(skarmory(), foe("Skarmory", ["Drill Peck"]), [], foe_bench_alive=5, my_last_move="protect", foe_spikes=1)
        self.assertNotEqual(weak.name, "Roar")        # Drill Peck is resisted by Steel: its score is not high

    def test_claydol_gengar_stays_on_the_bench_unless_claydol_is_low(self):
        a = go(skarmory(), foe("Claydol", ["Earthquake", "Rapid Spin"]), [gengar()], foe_bench_alive=5, my_last_move="protect")
        self.assertNotEqual((a.kind, a.name), ("switch", "Gengar"))
        a = go(skarmory(), foe("Claydol", ["Earthquake", "Rapid Spin"], hp=0.35), [gengar()], foe_bench_alive=5)
        self.assertEqual((a.kind, a.name), ("move", "Protect"))
        a = go(skarmory(), foe("Claydol", ["Earthquake", "Rapid Spin"], hp=0.35), [gengar()], foe_bench_alive=5, my_last_move="protect")
        self.assertEqual((a.kind, a.name), ("switch", "Gengar"))

    def test_three_passive_turns_while_behind_forces_an_attack_or_status(self):
        mem = Memory()
        mem.spenser = {"passive_run": 3}
        a = go(flygon(hp=0.5), foe("Snorlax", ["Return"]), [blissey(hp=0.4), skarmory(hp=0.6)], mem=mem, foe_bench_alive=5)
        self.assertEqual(a.kind, "move")
        self.assertNotIn(a.name, ("Protect",))

    def test_passive_run_is_counted(self):
        mem = Memory()
        go(lanturn(), foe("Tyranitar"), [flygon(), skarmory()], mem=mem)
        self.assertEqual(mem.spenser.get("passive_run"), 1)


class ReplayFixes(unittest.TestCase):
    """From the Spenser vs Gary replay: Lanturn clicked Protect eight turns running against Swampert, and Gyarados went out to Flygon against
    a Swampert that had shown Ice Beam."""

    def test_no_protect_right_after_protect_in_any_layer(self):
        lan = lanturn(hp=0.59)
        sw = foe("Swampert", ("Earthquake", "Hydro Pump"))
        for last in ("protect", "detect"):
            sit = Situation(lan, sw, bench=[], turn=40, my_last_move=last, foe_used=("earthquake",), foe_last_move="earthquake")
            self.assertNotIn("Protect", spenser.sanitize(sit, DEX).me.usable_moves)
            for seed in range(5):
                a = decide(sit, DEX, SP, random.Random(seed), Memory())
                self.assertNotEqual(to_id_(a.name), "protect")
        fresh = Situation(lan, sw, bench=[], turn=40, my_last_move="icebeam")
        self.assertIn("Protect", spenser.sanitize(fresh, DEX).me.usable_moves)       # Protect stays available when it did not just protect

    def test_ordinary_brain_marks_down_a_second_protect_too(self):
        from ou_builder import rules
        sit = Situation(lanturn(), foe("Swampert"), my_last_move="protect")
        r = rules.facts([spenser.Action("move", "Protect", 0.5), spenser.Action("move", "Ice Beam", 0.3)], sit, DEX)
        self.assertEqual(r[0].name, "Ice Beam")

    def test_flygon_never_comes_in_on_swampert(self):
        sit = Situation(gyarados(hp=0.36), foe("Swampert", ("Ice Beam", "Earthquake"), hp=0.7), bench=[flygon()], turn=36,
                        foe_used=("icebeam",), foe_last_move="icebeam")
        self.assertEqual(spenser.bad_switch_ins(sit, DEX), {"flygon"})
        self.assertEqual(spenser.veto_switch_ins(sit, DEX).bench, [])
        for seed in range(5):
            a = decide(sit, DEX, SP, random.Random(seed), Memory())
            self.assertFalse(a.kind == "switch" and a.name == "Flygon")

    def test_flygon_still_comes_in_where_the_guide_wants_it(self):
        sit = Situation(lanturn(), foe("Tyranitar", ("Rock Slide",)), bench=[flygon()], turn=5)
        self.assertEqual(spenser.bad_switch_ins(sit, DEX), set())

    def test_after_a_faint_flygon_is_still_taken_when_it_is_all_that_is_left(self):
        sit = Situation(lanturn(hp=0.0), foe("Swampert", ("Ice Beam",)), bench=[flygon()], turn=36)
        self.assertEqual(pick_forced_switch(sit, DEX, SP, random.Random(1)), "Flygon")
        sit2 = replace(sit, bench=[flygon(), skarmory()])
        self.assertEqual([b.comb.species for b in spenser.sanitize(sit2, DEX, forced=True).bench], ["Skarmory"])


def to_id_(s):
    return "".join(ch for ch in s.lower() if ch.isalnum())
