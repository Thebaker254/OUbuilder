import os
import json
import random
import sys
import unittest
from types import SimpleNamespace as NS

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from ou_builder.agents import Context, build_situation, choose, norm_move_id
from ou_builder.brain import PERSONAS
from ou_builder.dex import Dex

FX = os.path.join(os.path.dirname(__file__), "fixtures")
DEX = Dex.load(os.path.join(FX, "mini_dex.json"))
TEAM = """Lanturn @ Leftovers
Ability: Volt Absorb
EVs: 40 HP / 252 SpA / 216 SpD
Modest Nature
IVs: 0 Atk
- Thunderbolt
- Surf
- Rest
- Sleep Talk

Skarmory @ Leftovers
Ability: Keen Eye
EVs: 252 HP / 252 Def
Impish Nature
- Spikes
- Drill Peck
- Whirlwind
"""


def poke(species, hp=1.0, status=None, moves=None):
    return NS(species=species.lower(), current_hp_fraction=hp, status=status, boosts={}, effects={},
              moves={m: NS() for m in (moves or [])}, fainted=False)


def battle(**kw):
    b = NS(active_pokemon=poke("lanturn"), opponent_active_pokemon=poke("snorlax", moves=["return"]),
           available_moves=[NS(id=i) for i in ("thunderbolt", "surf", "rest", "sleeptalk")],
           available_switches=[poke("skarmory")], opponent_team={}, side_conditions={}, opponent_side_conditions={},
           weather={}, trapped=False, force_switch=False, turn=3)
    b.__dict__.update(kw)
    return b


class TestAdapter(unittest.TestCase):
    def ctx(self):
        return Context(DEX, TEAM, None, PERSONAS["greedy"], random.Random(1))

    def test_hidden_power_id(self):
        self.assertEqual(norm_move_id("hiddenpowerice60"), "hiddenpowerice")
        self.assertEqual(norm_move_id("Thunder Bolt"), "thunderbolt")

    def test_builds_and_chooses_move(self):
        r = choose(self.ctx(), battle())
        self.assertIn(r[0], ("move", "switch"))          # the search may well prefer bringing in Skarmory vs Snorlax
        if r[0] == "move":
            self.assertIn(r[1].id, ("thunderbolt", "surf", "rest"))
        r = choose(self.ctx(), battle(available_switches=[]))
        self.assertEqual(r[0], "move")

    def test_forced_switch(self):
        b = battle(force_switch=True, active_pokemon=None, available_moves=[])
        r = choose(self.ctx(), b)
        self.assertEqual(r[0], "switch")
        self.assertEqual(r[1].species, "skarmory")

    def test_struggle_passthrough(self):
        b = battle(available_moves=[NS(id="struggle")])
        self.assertEqual(choose(self.ctx(), b)[1].id, "struggle")

    def test_unknown_foe_returns_none(self):
        b = battle(opponent_active_pokemon=poke("notarealmon"))
        self.assertIsNone(choose(self.ctx(), b))

    def test_spikes_and_trap_read(self):
        import enum
        sp = enum.Enum("SC", "SPIKES").SPIKES
        b = battle(side_conditions={sp: 2}, trapped=True)
        sit = build_situation(self.ctx(), b)
        self.assertEqual(sit.my_spikes, 2)
        self.assertFalse(sit.can_switch)

    def test_asleep_uses_sleep_talk(self):
        b = battle(active_pokemon=poke("lanturn", status=NS(name="SLP")), available_switches=[])
        self.assertEqual(choose(self.ctx(), b)[1].id, "sleeptalk")


if __name__ == "__main__":
    unittest.main()


class TestArenaOffline(unittest.TestCase):
    def test_make_teams_and_pool(self):
        import tempfile
        from ou_builder.arena import load_pool, make_teams
        from ou_builder.stats import UsageStats
        st = UsageStats.from_file(os.path.join(FX, "mini_chaos.json"))
        with tempfile.TemporaryDirectory() as d:
            paths = make_teams(st, DEX, None, 2, d)
            self.assertGreaterEqual(len(paths), 1)
            pool = load_pool(d)
            self.assertEqual(len(pool), len(paths))

    def test_review_batch(self):
        import json
        import tempfile
        from ou_builder.arena import review_batch
        raw = open(os.path.join(FX, "mini_replay.log"), encoding="utf-8").read()
        html = '<html><script type="text/plain" class="battle-log-data">' + raw.replace("/", "\\/") + "</script></html>"
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "replays", "greedy"))
            open(os.path.join(d, "replays", "greedy", "fartgpt - battle-gen3ou-1.html"), "w", encoding="utf-8").write(html)
            with open(os.path.join(d, "games.jsonl"), "w", encoding="utf-8") as f:
                f.write(json.dumps({"team": "lanturn", "persona": "greedy", "won": True, "opponent": "BotStall", "errors": 0}) + "\n")
                f.write(json.dumps({"team": "lanturn", "persona": "greedy", "won": False, "opponent": "Human", "errors": 1}) + "\n")
            text = review_batch(d)
        self.assertIn("| lanturn | 1 | 1 | 50% |", text)
        self.assertIn("non-bot players (you): 0-1", text)


class TestAntiStall(unittest.TestCase):
    def test_double_switch_allowed_loop_penalised(self):
        from ou_builder.brain import rank_actions
        c = Context(DEX, TEAM, None, PERSONAS["greedy"], random.Random(1))
        b = battle(battle_tag="b1", turn=10,
                   active_pokemon=poke("lanturn", hp=0.5), opponent_active_pokemon=poke("zapdos", moves=["drillpeck"]))
        sit = build_situation(c, b)
        self.assertEqual(sit.switch_streak, 0)
        base = [a.score for a in rank_actions(sit, DEX, PERSONAS["greedy"]) if a.kind == "switch"]
        sit.switch_streak = 1                    # bait switch last turn: answer switch is not penalised
        one = [a.score for a in rank_actions(sit, DEX, PERSONAS["greedy"]) if a.kind == "switch"]
        sit.switch_streak = 4                    # a long loop is
        four = [a.score for a in rank_actions(sit, DEX, PERSONAS["greedy"]) if a.kind == "switch"]
        self.assertEqual(base, one)
        if base:
            self.assertLess(four[0], base[0])
        b.turn = 200
        sit = build_situation(c, b)
        self.assertTrue(all(a.kind == "move" for a in rank_actions(sit, DEX, PERSONAS["greedy"])))

    def test_hidden_power_iv_fix(self):
        from ou_builder.sets import format_team, hp_type_from_ivs, parse_team
        t = parse_team("Gengar @ Leftovers\nAbility: Levitate\nIVs: 30 Atk\n- Hidden Power Bug\n- Shadow Ball\n")
        format_team(t)
        self.assertEqual(hp_type_from_ivs(t[0].ivs), "Bug")


class TestObserve(unittest.TestCase):
    def test_observe_foe(self):
        from ou_builder.agents import observe_foe
        c = Context(DEX, TEAM, None, PERSONAS["tft"], random.Random(1))
        mv = lambda pp: NS(current_pp=pp)
        b = battle(battle_tag="t", opponent_active_pokemon=NS(species="snorlax", moves={"return": mv(16)}))
        self.assertIsNone(observe_foe(c, b))                     # first look: nothing to compare
        b.opponent_active_pokemon = NS(species="snorlax", moves={"return": mv(15)})
        self.assertEqual(observe_foe(c, b), ("move", "return"))
        b.opponent_active_pokemon = NS(species="zapdos", moves={})
        self.assertEqual(observe_foe(c, b), ("switch", "zapdos"))
        self.assertIsNone(observe_foe(c, b))                     # no change: unknown

    def test_tft_battle_loop(self):
        c = Context(DEX, TEAM, None, PERSONAS["tft"], random.Random(1))
        b = battle(battle_tag="t2")
        for _ in range(3):
            self.assertIsNotNone(choose(c, b))


class TestCounterMeta(unittest.TestCase):
    def _pool(self, d):
        for i in range(3):
            open(os.path.join(d, f"t{i}.txt"), "w", encoding="utf-8").write(
                "Blissey @ Leftovers\nAbility: Natural Cure\n- Softboiled\n- Thunder Wave\n\nSnorlax @ Leftovers\n- Return\n")

    def test_collect_and_blend(self):
        import tempfile
        from ou_builder.meta import auto_alpha, blend_stats, collect_meta
        from ou_builder.stats import UsageStats
        st = UsageStats.from_file(os.path.join(FX, "mini_chaos.json"))
        with tempfile.TemporaryDirectory() as d:
            self._pool(d)
            m = collect_meta(d, os.path.join(d, "nope"))
        self.assertEqual(m.n_teams, 3)
        self.assertEqual(m.top(1)[0][1], 1.0)
        self.assertEqual(auto_alpha(m), round(3 / 11, 2))
        b = blend_stats(st, m, DEX, alpha=0.5)
        old = st.get("Blissey").usage
        self.assertAlmostEqual(b.get("Blissey").usage, 0.5 * old + 0.5 * 1.0, places=6)
        self.assertEqual(st.get("Blissey").usage, old)              # original untouched

    def test_counter_team_runs(self):
        import tempfile
        from ou_builder.meta import collect_meta, counter_team
        from ou_builder.stats import UsageStats
        st = UsageStats.from_file(os.path.join(FX, "mini_chaos.json"))
        with tempfile.TemporaryDirectory() as d:
            self._pool(d)
            m = collect_meta(d, os.path.join(d, "nope"))
        res, ranking = counter_team(st, m, DEX, None, 2, progress=lambda *_: None)
        self.assertEqual(len(res.team), 6)
        self.assertTrue(ranking)


class TestLocalStats(unittest.TestCase):
    def test_usage_and_files(self):
        import tempfile
        from ou_builder.local_stats import chaos_json, collect, moveset_text, usage_text, write_all
        from ou_builder.stats import UsageStats
        raw = open(os.path.join(FX, "mini_replay.log"), encoding="utf-8").read()
        html = '<html><script type="text/plain" class="battle-log-data">' + raw.replace("/", "\\/") + "</script></html>"
        with tempfile.TemporaryDirectory() as d:
            for bot in ("greedy", "stall"):          # same battle saved by two bots: must count once
                os.makedirs(os.path.join(d, bot))
                open(os.path.join(d, bot, f"x - battle-gen3ou-1.html"), "w", encoding="utf-8").write(html)
            st = collect(d)
            self.assertEqual(st.battles, 1)
            self.assertEqual(st.teams, 2)
            self.assertIn("Lanturn", st.raw)
            u = usage_text(st)
            self.assertIn("Total battles: 1", u)
            self.assertIn("Lanturn", u)
            m = moveset_text(st)
            self.assertIn("Raw count: 1", m)
            self.assertIn("Spikes", m)
            paths = write_all(st, os.path.join(d, "out"))
            self.assertEqual(len(paths), 3)
            loaded = UsageStats.from_file(paths[2])       # the JSON loads like Smogon's
            self.assertIsNotNone(loaded.get("Lanturn"))


class TestStalemate(unittest.TestCase):
    def test_offers_tie_after_quiet_stall_only(self):
        from ou_builder.agents import stalemate
        c = Context(DEX, TEAM, None, PERSONAS["greedy"], random.Random(1))
        b = battle(battle_tag="s1", turn=10, team={}, opponent_team={})
        self.assertFalse(stalemate(c, b))
        b.turn = 100
        self.assertFalse(stalemate(c, b))            # quiet but before turn 120
        b.turn = 130
        self.assertFalse(stalemate(c, b))            # 130 % 4 == 2: not an offer turn
        b.turn = 132
        self.assertTrue(stalemate(c, b))
        b.turn = 133
        self.assertTrue(stalemate(c, b))             # two consecutive turns
        b.turn = 135
        self.assertFalse(stalemate(c, b))
        b.team = {"x": NS(fainted=True)}             # a faint resets the clock
        b.turn = 300
        self.assertFalse(stalemate(c, b))

    def test_no_tie_while_any_pokemon_has_pp(self):
        from ou_builder.agents import stalemate, any_pp_left
        c = Context(DEX, TEAM, None, PERSONAS["greedy"], random.Random(1))
        mv = lambda pp: NS(id="rest", current_pp=pp)
        spent = NS(fainted=False, moves={"a": mv(0)})
        fresh = NS(fainted=False, moves={"b": mv(5)})
        dead = NS(fainted=True, moves={"c": mv(8)})
        b = battle(battle_tag="pp1", turn=10, team={"s": spent, "f": fresh, "d": dead}, opponent_team={})
        self.assertTrue(any_pp_left(b))
        stalemate(c, b)
        b.turn = 132
        self.assertFalse(stalemate(c, b))            # quiet stall, offer turn, but a Pokemon still has PP
        b.team = {"s": spent, "d": dead}                # (the faint was already counted, so the clock keeps running)
        self.assertFalse(any_pp_left(b))             # a fainted Pokemon's PP does not count
        self.assertTrue(stalemate(c, b))

    def test_two_bots_offer_on_the_same_turns(self):
        """The 200-turn Struggle game: bots that started their clocks at different moments never offered together."""
        from ou_builder.agents import stalemate
        a = Context(DEX, TEAM, None, PERSONAS["greedy"], random.Random(1))
        z = Context(DEX, TEAM, None, PERSONAS["greedy"], random.Random(2))
        ba = battle(battle_tag="s2", turn=1, team={}, opponent_team={})
        bz = battle(battle_tag="s2", turn=1, team={}, opponent_team={})
        both = 0
        for turn in range(1, 400):
            ba.turn = bz.turn = turn
            oa, oz = stalemate(a, ba), stalemate(z, bz)
            self.assertEqual(oa, oz)
            both += oa and oz
        self.assertGreater(both, 10)

    def test_struggle_lock_offers_from_turn_100(self):
        from ou_builder.agents import stalemate
        c = Context(DEX, TEAM, None, PERSONAS["greedy"], random.Random(1))
        b = battle(battle_tag="s3", turn=90, team={}, opponent_team={}, available_moves=[NS(id="struggle")])
        got = []
        for turn in range(90, 110):
            b.turn = turn
            got.append((turn, stalemate(c, b)))
        offers = [t for t, o in got if o]
        self.assertTrue(offers and offers[0] == 100, offers)

    def test_draws_not_counted_as_losses(self):
        import json
        import tempfile
        from ou_builder.arena import review_batch
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "games.jsonl"), "w", encoding="utf-8") as f:
                for res, won in (("win", True), ("draw", None), ("draw", None)):
                    f.write(json.dumps({"team": "t", "persona": "greedy", "won": won, "result": res, "opponent": "BotX", "errors": 0}) + "\n")
            text = review_batch(d)
        self.assertIn("| t | 1 | 0 | 100% |", text)
        self.assertIn("draws/ties: 2", text)


class TestValidateCache(unittest.TestCase):
    def test_cache_hits_skip_validator(self):
        import tempfile
        import ou_builder.validate as v
        calls = []
        orig = v.validate_team
        v.validate_team = lambda t, ps=None, fmt="gen3ou": (calls.append(1), (True, []))[1]
        try:
            with tempfile.TemporaryDirectory() as d:
                path = os.path.join(d, "c.json")
                self.assertEqual(v.validate_cached("Zapdos\n- Rest\n", "gen3ou", path), (True, []))
                self.assertEqual(v.validate_cached("Zapdos\n- Rest\n", "gen3ou", path), (True, []))
                self.assertEqual(len(calls), 1)
        finally:
            v.validate_team = orig


class TestPoolNormalised(unittest.TestCase):
    def test_pool_gets_explicit_gen3_hidden_power_ivs(self):
        import tempfile
        from ou_builder.arena import load_pool
        from ou_builder.sets import hp_type_from_ivs, parse_team
        with tempfile.TemporaryDirectory() as d:
            open(os.path.join(d, "a.txt"), "w", encoding="utf-8").write(
                "Zapdos @ Leftovers\nAbility: Pressure\n- Thunderbolt\n- Hidden Power Grass\n")
            (name, text), = load_pool(d)
        z = parse_team(text)[0]
        self.assertEqual(hp_type_from_ivs(z.ivs), "Grass")
        self.assertNotEqual(set(z.ivs.values()), {31})        # not all-31, so poke-env will not overwrite them

    def test_worker_survives_rejected_team(self):
        import asyncio
        import tempfile
        from ou_builder.arena import _worker

        class FakeAgent:
            username = "BotFake"
            team_name = "bad"
            reject_reason = ""
            def __init__(self):
                self.rejected, self.calls, self.teams = False, 0, []
            async def ladder(self, n):
                self.calls += 1
                if self.team_name == "bad":
                    self.rejected = True
                    self.reject_reason = "rejected"
                    await asyncio.sleep(30)               # would hang forever without the watchdog
            def update_team(self, t):
                self.teams.append(t)
            ctx = NS(set_team=lambda t: None)

        pool = [("bad", "x"), ("good", "y")]
        ag = FakeAgent()
        with tempfile.TemporaryDirectory() as d:
            asyncio.run(asyncio.wait_for(_worker(ag, 0, pool, 2, 1, os.path.join(d, "bad.txt")), 20))
            self.assertIn("bad", open(os.path.join(d, "bad.txt"), encoding="utf-8").read())
        self.assertEqual([p[0] for p in pool], ["good"])
        self.assertEqual(ag.team_name, "good")


class TestRoles(unittest.TestCase):
    COMP = os.path.join(os.path.dirname(__file__), "..", "examples", "ADV_OU_TEAMBUILDING_COMPENDIUM.txt")

    def test_parse_real_compendium(self):
        from ou_builder.roles import load_roles, role_summary
        r = load_roles(self.COMP)
        self.assertGreaterEqual(len(r.keys()), 40)
        key = r.find_key("rock resists")
        self.assertIn("Registeel", [e.species for e in r.members(key)])
        wisp = r.find_key("Status Absorbers / Will-O-Wisp")
        notes = {e.species: e.note for e in r.members(wisp)}
        self.assertEqual(notes["Blissey"], "natural cure")
        self.assertIn("Non-OU", r.table[key])
        self.assertIn("Rock Resists", role_summary("Jirachi", r))
        sp = r.members("Spikes / Spikers")
        self.assertEqual({e.species for e in sp if e.tier == "OU"}, {"Skarmory", "Forretress", "Cloyster"})

    def test_missing_roles_and_suggestions(self):
        from ou_builder.analysis import member_from_set
        from ou_builder.core_builder import pick_threats
        from ou_builder.role_suggest import suggest_for_role
        from ou_builder.roles import load_roles, missing_roles
        from ou_builder.sets import parse_team
        from ou_builder.stats import UsageStats
        r = load_roles(self.COMP)
        st = UsageStats.from_file(os.path.join(FX, "mini_chaos.json"))
        team = parse_team("Zapdos @ Leftovers\n- Thunderbolt\n\nGengar @ Leftovers\n- Shadow Ball\n")
        miss = missing_roles([s.species for s in team], r)
        keys = [k for k, _, _ in miss]
        self.assertTrue(any("Physical walls" in k for k in keys))
        members = [member_from_set(DEX, s, "given") for s in team]
        threats = pick_threats(DEX, st, 6, set(), None)
        key = r.find_key("Special walls")
        ranked, nodata = suggest_for_role(key, r, members, threats, DEX, st, None, 5)
        self.assertTrue(ranked or nodata)
        self.assertTrue(all(x["name"] not in ("Zapdos", "Gengar") for x in ranked))

    def test_build_report_has_roles(self):
        from ou_builder.core_builder import BuildConfig, build_team
        from ou_builder.report import render_build
        from ou_builder.roles import load_roles
        from ou_builder.sets import parse_set
        from ou_builder.stats import UsageStats
        st = UsageStats.from_file(os.path.join(FX, "mini_chaos.json"))
        res = build_team(parse_set(open(os.path.join(os.path.dirname(__file__), "..", "examples", "lanturn.txt"),
                                        encoding="utf-8").read()), st, DEX, BuildConfig(roles=load_roles(self.COMP)))
        text = render_build(res, DEX)
        self.assertIn("## Roles (from the teambuilding compendium)", text)


class TestRoundEnd(unittest.TestCase):
    def test_shared_round_ends_when_enough_quota_bots_finish(self):
        from ou_builder.arena import Shared
        sh = Shared(["A", "B", "C", "D", "L"], ["A", "B", "C", "D"], 0.5)      # L is a no-quota bot
        sh.done("A")
        self.assertFalse(sh.round_over)
        sh.done("L")                                                           # a slow bot finishing does not count
        self.assertFalse(sh.round_over)
        sh.done("B")
        self.assertTrue(sh.round_over)
        sh2 = Shared(["A", "B"], None, 1.0)
        sh2.done("A")
        self.assertFalse(sh2.round_over)
        sh2.done("B")
        self.assertTrue(sh2.round_over)

    def test_slow_bot_falls_behind_and_stops_when_round_ends(self):
        import asyncio
        import tempfile
        import ou_builder.arena as ar

        class Fake:
            team_name = "t"
            rejected = False
            reject_reason = ""
            def __init__(self, name, delay):
                self.username, self.delay, self.games_done = name, delay, 0
                self.ctx = NS(persona=NS(rare_team=False, fixed_team="", no_quota=False), set_team=lambda t: None)
            async def ladder(self, n):
                await asyncio.sleep(self.delay)
            def update_team(self, t):
                pass

        fast = [Fake("F1", 0.01), Fake("F2", 0.01), Fake("F3", 0.01), Fake("F4", 0.01)]
        slow = Fake("L", 60.0)
        old = ar.ROUND_END_GRACE
        ar.ROUND_END_GRACE = 0.2
        try:
            agents = fast + [slow]
            sh = ar.Shared([a.username for a in agents], [a.username for a in fast], 0.5)
            pool = [("t", "x")]
            async def go():
                with tempfile.TemporaryDirectory() as d:
                    bad = os.path.join(d, "bad.txt")
                    await asyncio.gather(*(ar._worker(a, i, pool, 6, 2, bad, sh, quota=a is not slow) for i, a in enumerate(agents)))
            asyncio.run(asyncio.wait_for(go(), 20))
        finally:
            ar.ROUND_END_GRACE = old
        self.assertTrue(all(a.games_done == 6 for a in fast))     # nobody waited for the slow bot
        self.assertEqual(slow.games_done, 0)                      # it never finished a game and was stopped, not waited for


class TestMutate(unittest.TestCase):
    def test_mutants_change_one_thing_and_keep_anchor(self):
        import json
        import tempfile
        from ou_builder.mutate import best_team, mutate_team, write_mutants
        from ou_builder.sets import parse_team
        from ou_builder.stats import UsageStats
        st = UsageStats.from_file(os.path.join(FX, "mini_chaos.json"))
        team = open(os.path.join(os.path.dirname(__file__), "..", "examples", "lanturn.txt"), encoding="utf-8").read()
        team += ("\n\nSkarmory @ Leftovers\nAbility: Keen Eye\n- Spikes\n- Drill Peck\n- Whirlwind\n- Rest\n"
                 "\n\nSnorlax @ Leftovers\nAbility: Immunity\n- Return\n- Curse\n- Rest\n- Earthquake\n")
        muts = mutate_team(team, st, DEX, None, 4, rng=random.Random(1))
        self.assertTrue(muts)
        parent = parse_team(team)
        for m in muts:
            child = parse_team(m.text)
            self.assertEqual(len(child), len(parent))
            self.assertEqual(child[0].species, "Lanturn")                    # anchor untouched
            self.assertEqual(child[0].moves, parent[0].moves)
            diff = sum(1 for a, b in zip(parent, child) if (a.species, sorted(a.moves)) != (b.species, sorted(b.moves)))
            self.assertEqual(diff, 1, m.description)                         # exactly one member changed
        with tempfile.TemporaryDirectory() as d:
            paths = write_mutants("parent", muts, os.path.join(d, "teams"), os.path.join(d, "runs"))
            self.assertEqual(len(paths), len(muts))
            lin = json.load(open(os.path.join(d, "runs", "lineage.json"), encoding="utf-8"))
            self.assertEqual(lin["parent-m1"]["parent"], "parent")

    def test_best_team_ignores_draws_and_small_samples(self):
        from ou_builder.mutate import best_team
        g = [{"team": "a", "won": True, "result": "win"}] * 9 + [{"team": "a", "won": None, "result": "draw"}] * 50 \
            + [{"team": "b", "won": True, "result": "win"}] * 3
        self.assertEqual(best_team(g, 8), "a")
        self.assertIsNone(best_team(g, 20))


class TestCoverLibrary(unittest.TestCase):
    def test_builds_two_different_teams_for_uncovered_species(self):
        import tempfile
        from ou_builder.arena import cover_library
        from ou_builder.setlib import SetLibrary
        from ou_builder.sets import parse_team
        from ou_builder.stats import UsageStats
        st = UsageStats.from_file(os.path.join(FX, "mini_chaos.json"))
        lib = SetLibrary.from_file(os.path.join(FX, "mini_sets.txt"), DEX)
        with tempfile.TemporaryDirectory() as d:
            open(os.path.join(d, "t.txt"), "w", encoding="utf-8").write("Snorlax @ Leftovers\n- Return\n")
            out = cover_library(st, DEX, lib, d, 2, progress=lambda *_: None)
            covered = {os.path.basename(p).split("-")[1] for p in out}
            self.assertTrue(covered)
            for sp in covered:
                mine = [p for p in out if f"cover-{sp}-" in p]
                self.assertLessEqual(len(mine), 2)
                for p in mine:
                    self.assertIn(sp, [x.species.lower() for x in parse_team(open(p, encoding="utf-8").read())])
                    self.assertTrue(os.path.exists(p[:-4] + ".anchor"))   # anchor remembered; it need not be the lead
            self.assertNotIn("snorlax", covered)


class TestMutateFocus(unittest.TestCase):
    def test_mutate_focus_and_lineage_report(self):
        import json
        import tempfile
        from ou_builder.arena import mutate_focus, review_batch
        from ou_builder.stats import UsageStats
        st = UsageStats.from_file(os.path.join(FX, "mini_chaos.json"))
        team = open(os.path.join(os.path.dirname(__file__), "..", "examples", "lanturn.txt"), encoding="utf-8").read()
        team += ("\n\nSkarmory @ Leftovers\n- Spikes\n- Drill Peck\n- Whirlwind\n- Rest\n\nSnorlax @ Leftovers\n"
                 "- Return\n- Curse\n- Rest\n- Earthquake\n")
        with tempfile.TemporaryDirectory() as d:
            tdir, rdir = os.path.join(d, "teams"), os.path.join(d, "runs")
            os.makedirs(tdir)
            os.makedirs(rdir)
            open(os.path.join(tdir, "base.txt"), "w", encoding="utf-8").write(team)
            with open(os.path.join(rdir, "games.jsonl"), "w", encoding="utf-8") as f:
                for i in range(10):
                    f.write(json.dumps({"team": "base", "persona": "greedy", "won": i < 7, "result": "win" if i < 7 else "loss",
                                        "opponent": "BotX", "errors": 0}) + "\n")
            paths = mutate_focus("auto", tdir, rdir, st, DEX, None, 3, validate=False)
            self.assertTrue(paths)
            child = os.path.splitext(os.path.basename(paths[0]))[0]
            with open(os.path.join(rdir, "games.jsonl"), "a", encoding="utf-8") as f:
                for i in range(4):
                    f.write(json.dumps({"team": child, "persona": "greedy", "won": i < 3, "result": "win" if i < 3 else "loss",
                                        "opponent": "BotX", "errors": 0}) + "\n")
            text = review_batch(rdir)
        self.assertIn("## Mutations vs their parent team", text)
        self.assertIn(child, text)


class TestPlaybook(unittest.TestCase):
    def test_parse_and_bonus(self):
        from ou_builder.playbook import parse_playbook, action_bonus
        pb = parse_playbook("vs tyranitar: switch to resist Rock unless foe has used crunch   # +0.3\n"
                            "vs zapdos with skarmory: switch to blissey   # +0.2\n"
                            "vs gengar: avoid explosion\nvs x: nonsense\n")
        self.assertEqual(len(pb.rules), 3)
        self.assertEqual(len(pb.errors), 1)
        # Metagross (Steel/Psychic) resists Rock; Zapdos (Flying) is weak to it
        self.assertAlmostEqual(action_bonus(pb, DEX, "Tyranitar", set(), "switch", "Metagross", ["Steel", "Psychic"]), 0.3)
        self.assertEqual(action_bonus(pb, DEX, "Tyranitar", set(), "switch", "Zapdos", ["Electric", "Flying"]), 0.0)
        self.assertEqual(action_bonus(pb, DEX, "Tyranitar", {"crunch"}, "switch", "Metagross", ["Steel", "Psychic"]), 0.0)
        self.assertAlmostEqual(action_bonus(pb, DEX, "Zapdos", set(), "switch", "Blissey", ["Normal"], my_species="Skarmory"), 0.2)
        self.assertEqual(action_bonus(pb, DEX, "Zapdos", set(), "switch", "Blissey", ["Normal"], my_species="Snorlax"), 0.0)
        self.assertLess(action_bonus(pb, DEX, "Gengar", set(), "move", "explosion"), 0)

    def test_wincon_prefers_setup_sweeper(self):
        from ou_builder.calc import combatant_from_set
        from ou_builder.playbook import pick_wincons
        from ou_builder.sets import parse_set
        mk = lambda t: combatant_from_set(DEX, parse_set(t))
        team = [mk("Skarmory @ Leftovers\n- Spikes\n- Drill Peck\n"),
                mk("Salamence @ Leftovers\nEVs: 252 Atk / 252 Spe\nJolly Nature\n- Dragon Dance\n- Dragon Claw\n- Earthquake\n"),
                mk("Blissey @ Leftovers\n- Softboiled\n- Thunder Wave\n")]
        self.assertEqual(pick_wincons(team)[0], "salamence")


class TestPlaybookMine(unittest.TestCase):
    LOG = ("|player|p1|A|x|1\n|player|p2|B|x|1\n|start\n"
           "|switch|p1a: Tyranitar|Tyranitar, M|100/100\n|switch|p2a: Skarmory|Skarmory, F|100/100\n|turn|1\n"
           "|move|p1a: Tyranitar|Dragon Dance|p1a: Tyranitar\n|move|p2a: Skarmory|Spikes|p1a: Tyranitar\n|turn|2\n"
           "|switch|p2a: Metagross|Metagross|100/100\n|move|p1a: Tyranitar|Rock Slide|p2a: Metagross\n"
           "|-damage|p2a: Metagross|60/100\n|move|p1a: Tyranitar|Crunch|p2a: Metagross|[from]Sleep Talk\n"
           "|faint|p2a: Metagross\n|switch|p2a: Skarmory|Skarmory|100/100\n|turn|3\n|win|A\n")

    def test_categories_forced_and_winner(self):
        from ou_builder.playbook_mine import Tally, mine_log
        t = Tally()
        mine_log(self.LOG, t)
        self.assertEqual(t.games, 1)
        self.assertEqual(t.overall["boost"], 1)           # Dragon Dance
        self.assertEqual(t.overall["switch"], 1)          # voluntary switch to Metagross
        self.assertEqual(t.overall["hazard"], 1)          # Spikes
        self.assertEqual(t.overall["attack"], 1)          # Rock Slide (the [from]Sleep Talk move is ignored)
        self.assertEqual(t.forced, 1)                     # Skarmory coming in after Metagross fainted is not a decision
        self.assertEqual(t.winner_overall["boost"] + t.winner_overall["attack"], 2)   # A (Tyranitar) won

    def test_reports_render(self):
        from ou_builder.playbook_mine import Tally, mine_log, report, draft_rules
        t = Tally()
        mine_log(self.LOG, t)
        self.assertIn("tyranitar", report(t, 1, 1))
        self.assertIn("vs", draft_rules(t, 1, 1))


class TestRoleRules(unittest.TestCase):
    def test_role_tokens_and_prefer(self):
        from ou_builder.playbook import action_bonus, parse_playbook
        from ou_builder.roles import load_roles
        roles = load_roles()
        self.assertIsNotNone(roles)
        pb = parse_playbook("vs role=spikers: switch to role=phazers   # +0.4\n"
                            "vs role=spikers with skarmory: prefer attack   # +0.1\nvs x: prefer dance\n")
        pb.roles = roles
        self.assertEqual(len(pb.rules), 2)
        self.assertEqual(len(pb.errors), 1)
        # Forretress is a Spiker; Skarmory is a Phazer
        self.assertAlmostEqual(action_bonus(pb, DEX, "Forretress", set(), "switch", "Skarmory", ["Steel", "Flying"]), 0.4)
        self.assertEqual(action_bonus(pb, DEX, "Forretress", set(), "switch", "Snorlax", ["Normal"]), 0.0)
        self.assertAlmostEqual(action_bonus(pb, DEX, "Forretress", set(), "move", "drillpeck", my_species="Skarmory"), 0.1)
        self.assertEqual(action_bonus(pb, DEX, "Forretress", set(), "move", "drillpeck", my_species="Blissey"), 0.0)

    def test_mine_role_tallies(self):
        from ou_builder.playbook_mine import Tally, mine_log, report
        from ou_builder.roles import load_roles
        t = Tally(load_roles())
        mine_log(TestPlaybookMine.LOG, t)
        self.assertTrue(t.role_pair)
        self.assertIn("By role", report(t, 1, 1))


class TestFetchReplays(unittest.TestCase):
    def test_ids_and_download(self):
        import json, tempfile
        from ou_builder.fetch_replays import fetch_all, replay_ids
        text = ("https://replay.pokemonshowdown.com/smogtours-gen3ou-977582\n"
                "https://replay.pokemonshowdown.com/smogtours-gen3ou-978464?p2\n"
                "https://replay.pokemonshowdown.com/smogtours-gen3ou-978682 \n"
                "https://replay.pokemonshowdown.com/gen3ou-2696504925-xc9mjmb4o4w9xjtdc99231pm3hgl7xvpw\n"
                "https://replay.pokemonshowdown.com/smogtours-gen3ou-977582\n")
        ids = replay_ids(text)
        self.assertEqual(ids, ["smogtours-gen3ou-977582", "smogtours-gen3ou-978464", "smogtours-gen3ou-978682",
                               "gen3ou-2696504925-xc9mjmb4o4w9xjtdc99231pm3hgl7xvpw"])

        def fake(rid):
            if rid.endswith("978682"):
                raise ValueError("boom")
            return json.dumps({"id": rid, "log": "|player|p1|A|x|1\n" + "|turn|1\n" * 5})
        with tempfile.TemporaryDirectory() as d:
            got, skipped, failed = fetch_all(ids, d, 0, progress=lambda *_: None, download=fake, sleep=lambda *_: None)
            self.assertEqual((got, skipped, failed), (3, 0, ["smogtours-gen3ou-978682"]))
            got, skipped, failed = fetch_all(ids, d, 0, progress=lambda *_: None, download=fake, sleep=lambda *_: None)
            self.assertEqual((got, skipped), (0, 3))
            from ou_builder.playbook_mine import _read
            self.assertIn("|turn|1", _read(os.path.join(d, "smogtours-gen3ou-977582.json")))


class TestEvolve(unittest.TestCase):
    def test_scores_rank_cull(self):
        from ou_builder.evolve import rank_teams, split_survivors, team_scores
        games = ([{"team": "a", "won": True}] * 8 + [{"team": "a", "won": False}] * 2 +
                 [{"team": "b", "won": False}] * 9 + [{"team": "b", "won": True}] +
                 [{"team": "c", "won": True}] + [{"team": "d", "result": "draw", "won": None}] * 4 +
                 [{"team": "old", "won": True}] * 50)
        sc = team_scores(games, since=0)
        rk = rank_teams(["a", "b", "c", "d", "e"], sc, random.Random(0))
        order = [n for n, _, _ in rk]
        self.assertEqual(order[0], "a")                      # 8-2 beats a lone 1-0 fluke
        self.assertEqual(order[-1], "b")                     # 1-9 is last; unplayed 'e' sits mid-table
        self.assertLess(order.index("c"), order.index("b"))
        surv, lost = split_survivors(rk, 0.5)
        self.assertEqual(len(surv) + len(lost), 5)
        self.assertEqual(len(surv), 2)                       # round(5 * 0.5) = 2
        self.assertEqual(team_scores(games, since=len(games) - 50).get("a"), None)   # only the slice counts

    def test_retire_and_refill_to_target(self):
        import tempfile
        from ou_builder.evolve import refill, retire
        from ou_builder.stats import UsageStats
        from ou_builder.sets import format_team
        from ou_builder.stats_sets import standard_set
        from ou_builder.bench import random_teams
        st = UsageStats.from_file(os.path.join(FX, "mini_chaos.json"))
        with tempfile.TemporaryDirectory() as d:
            tdir = os.path.join(d, "teams")
            os.makedirs(tdir)
            for name, text in random_teams(st, DEX, 6, seed=2):
                open(os.path.join(tdir, name + ".txt"), "w").write(text)
            names = sorted(f[:-4] for f in os.listdir(tdir) if f.endswith(".txt"))
            self.assertEqual(len(names), 6)
            retire(tdir, tdir + "_retired", names[:3])
            self.assertEqual(len([f for f in os.listdir(tdir) if f.endswith(".txt")]), 3)
            self.assertEqual(len(os.listdir(tdir + "_retired")), 3)
            made = refill(tdir, 6, st, DEX, None, random.Random(3), 2, d, None, 0, progress=lambda *_: None)
            self.assertEqual(len(made), 3)
            self.assertTrue(all("-g2-" in m for m in made))
            self.assertEqual(len([f for f in os.listdir(tdir) if f.endswith(".txt")]), 6)
            made2 = refill(tdir, 6, st, DEX, None, random.Random(3), 3, d, None, 0)
            self.assertEqual(made2, [])                      # already at target
            lin = json.load(open(os.path.join(d, "lineage.json")))
            self.assertEqual(len(lin), 3)

    def test_refill_clamps_counter_teams_to_target(self):
        import tempfile
        from ou_builder.evolve import refill
        from ou_builder.stats import UsageStats
        from ou_builder.bench import random_teams
        st = UsageStats.from_file(os.path.join(FX, "mini_chaos.json"))
        with tempfile.TemporaryDirectory() as d:
            tdir = os.path.join(d, "teams")
            os.makedirs(tdir)
            for name, text in random_teams(st, DEX, 4, seed=5):
                open(os.path.join(tdir, name + ".txt"), "w").write(text)
            made = refill(tdir, 6, st, DEX, None, random.Random(1), 2, d, None, 10, progress=lambda *_: None)
            total = len([f for f in os.listdir(tdir) if f.endswith(".txt")])
            self.assertLessEqual(total, 6)
            self.assertLessEqual(len(made), 2)

    def test_refill_adds_cover_teams_for_missing_pokemon(self):
        import tempfile
        from ou_builder.arena import species_in_pool
        from ou_builder.evolve import refill
        from ou_builder.stats import UsageStats
        from ou_builder.bench import random_teams
        st = UsageStats.from_file(os.path.join(FX, "mini_chaos.json"))
        with tempfile.TemporaryDirectory() as d:
            tdir = os.path.join(d, "teams")
            os.makedirs(tdir)
            for name, text in random_teams(st, DEX, 2, seed=5):
                open(os.path.join(tdir, name + ".txt"), "w").write(text)
            before = set(species_in_pool(tdir))
            made = refill(tdir, 8, st, DEX, None, random.Random(2), 4, d, None, 0, progress=lambda *_: None, cover_n=3)
            covers = [m for m in made if m.startswith("cover-g4-")]
            self.assertTrue(covers)
            self.assertLessEqual(len(covers), 3)
            for c in covers:
                anchor = open(os.path.join(tdir, c + ".anchor")).read().strip()
                self.assertNotIn(anchor.lower().replace(" ", ""), before)      # built around a Pokemon the pool did not have
            self.assertLessEqual(len([f for f in os.listdir(tdir) if f.endswith(".txt")]), 8)

    def test_cached_coverage_matches_direct(self):
        from ou_builder.mutate import _cov, pick_threats
        from ou_builder.sets import parse_team
        from ou_builder.stats import UsageStats
        from ou_builder.bench import random_teams
        from ou_builder.analysis import coverage_score, threat_matrix
        from ou_builder.analysis import member_from_set
        st = UsageStats.from_file(os.path.join(FX, "mini_chaos.json"))
        sets = parse_team(random_teams(st, DEX, 1, seed=9)[0][1])
        threats = pick_threats(DEX, st, 10, set(), None)
        direct = coverage_score(threat_matrix([member_from_set(DEX, s, "given") for s in sets], threats, DEX))
        cache = {}
        self.assertAlmostEqual(_cov(sets, threats, DEX, cache), direct)
        self.assertAlmostEqual(_cov(sets, threats, DEX, cache), direct)   # second call hits the cache


class TestRareAgent(unittest.TestCase):
    def test_least_played_picks_fewest(self):
        from ou_builder import arena
        arena.TEAM_PLAYED.clear()
        pool = [("a", "A"), ("b", "B"), ("c", "C")]
        arena.TEAM_PLAYED.update({"a": 5, "b": 0, "c": 2})
        self.assertEqual(arena.least_played(pool)[0], "b")
        arena.TEAM_PLAYED["b"] = 9
        self.assertEqual(arena.least_played(pool)[0], "c")
        arena.TEAM_PLAYED.clear()

    def test_new_personas_exist(self):
        self.assertTrue(PERSONAS["rare"].rare_team)
        self.assertFalse(PERSONAS["setup"].rare_team)
        self.assertGreater(PERSONAS["setup"].status_bias, 1.0)


class TestEvolveLoop(unittest.TestCase):
    def test_full_loop_with_fake_arena(self):
        import tempfile
        import ou_builder.evolve as ev
        from ou_builder.bench import random_teams
        from ou_builder.stats import UsageStats
        st = UsageStats.from_file(os.path.join(FX, "mini_chaos.json"))
        rng = random.Random(5)
        with tempfile.TemporaryDirectory() as d:
            tdir, out = os.path.join(d, "teams"), os.path.join(d, "runs")
            os.makedirs(tdir)
            for name, text in random_teams(st, DEX, 10, seed=1):
                open(os.path.join(tdir, name + ".txt"), "w").write(text)

            def fake_arena(dex, usage, teams_dir, mode, games, personas, fmt, out_dir, batch, seed, validate, focus, mutants, lib, shuffle=False,
                           finish_fraction=1.0, **kw):
                os.makedirs(out_dir, exist_ok=True)
                names = sorted(f[:-4] for f in os.listdir(teams_dir) if f.endswith(".txt"))
                with open(os.path.join(out_dir, "games.jsonl"), "a") as f:
                    for _ in range(games * len(personas)):
                        t = rng.choice(names)
                        f.write(json.dumps({"team": t, "persona": rng.choice(personas), "won": rng.random() < (0.8 if t.startswith("rnd1") else 0.4)}) + "\n")
            real = ev.run_arena
            ev.run_arena = fake_arena
            try:
                lines = []
                ev.run_evolution(DEX, st, None, tdir, out, ["greedy", "mixup"], round_games=40, target=10, keep=0.5,
                                 rounds=2, validate=False, seed=1, progress=lines.append, min_team_games=1)
            finally:
                ev.run_arena = real
            left = [f for f in os.listdir(tdir) if f.endswith(".txt")]
            self.assertEqual(len(left), 10)                                  # refilled to the target after every round
            self.assertTrue(os.path.isdir(tdir + "_retired"))
            self.assertTrue(os.path.exists(os.path.join(out, "evolve", "round-002.md")))
            self.assertTrue(any("rnd1" in n for n in left))                  # the strong team survived both culls
            self.assertTrue(any("-g2-" in n or "-g1-" in n for n in left))   # mutants are in the pool
            # a round with no games must not cull
            before = sorted(left)
            ev.run_arena = lambda *a, **k: None
            real_sleep = ev.time.sleep
            try:
                ev.time.sleep = lambda *_: None
                ev.run_evolution(DEX, st, None, tdir, out, ["greedy"], round_games=40, target=10, rounds=1,
                                 validate=False, seed=2, progress=lambda *_: None)
            finally:
                ev.run_arena = real
                ev.time.sleep = real_sleep                    # ev.time IS the time module: leaving this patched breaks every later sleep
            self.assertEqual(sorted(f for f in os.listdir(tdir) if f.endswith(".txt")), before)

    def _fake(self, rng):
        def fake_arena(dex, usage, teams_dir, mode, games, personas, fmt, out_dir, batch, seed, validate, focus, mutants, lib,
                       shuffle=False, finish_fraction=1.0, **kw):
            names = sorted(f[:-4] for f in os.listdir(teams_dir) if f.endswith(".txt"))
            with open(os.path.join(out_dir, "games.jsonl"), "a") as f:
                for _ in range(games * len(personas)):
                    f.write(json.dumps({"team": rng.choice(names), "persona": rng.choice(personas), "won": rng.random() < 0.5}) + "\n")
        return fake_arena

    def test_young_teams_are_never_retired_and_full_pool_makes_no_new_teams(self):
        import tempfile
        import ou_builder.evolve as ev
        from ou_builder.bench import random_teams
        from ou_builder.stats import UsageStats
        st = UsageStats.from_file(os.path.join(FX, "mini_chaos.json"))
        with tempfile.TemporaryDirectory() as d:
            tdir, out = os.path.join(d, "teams"), os.path.join(d, "runs")
            os.makedirs(tdir)
            for name, text in random_teams(st, DEX, 10, seed=1):
                open(os.path.join(tdir, name + ".txt"), "w").write(text)
            before = sorted(os.listdir(tdir))
            real = ev.run_arena
            ev.run_arena = self._fake(random.Random(3))
            try:
                lines = []
                ev.run_evolution(DEX, st, None, tdir, out, ["greedy", "mixup"], round_games=40, target=10, rounds=2,
                                 validate=False, seed=1, progress=lines.append, what="teams", min_team_games=100)
            finally:
                ev.run_arena = real
            self.assertEqual(sorted(os.listdir(tdir)), before)                 # nobody had 100 games: nothing retired, nothing created
            self.assertFalse(os.path.isdir(tdir + "_retired") and os.listdir(tdir + "_retired"))
            self.assertTrue(any("not creating" in x for x in lines))

    def test_bot_evolution_mode_keeps_teams_frozen_and_evolves_variants(self):
        import tempfile
        import ou_builder.evolve as ev
        from ou_builder import botevo
        from ou_builder.bench import random_teams
        from ou_builder.stats import UsageStats
        st = UsageStats.from_file(os.path.join(FX, "mini_chaos.json"))
        with tempfile.TemporaryDirectory() as d:
            tdir, out = os.path.join(d, "teams"), os.path.join(d, "runs")
            os.makedirs(tdir)
            for name, text in random_teams(st, DEX, 6, seed=1):
                open(os.path.join(tdir, name + ".txt"), "w").write(text)
            before = sorted(os.listdir(tdir))
            real = ev.run_arena
            ev.run_arena = self._fake(random.Random(4))
            try:
                ev.run_evolution(DEX, st, None, tdir, out, ["greedy"], round_games=300, target=6, rounds=3,
                                 validate=False, seed=1, progress=lambda *_: None, what="bots", bot_pop=4, min_bot_games=30)
            finally:
                ev.run_arena = real
            self.assertEqual(sorted(os.listdir(tdir)), before)                 # team pool untouched
            bots = botevo.load_bots(out)
            self.assertEqual(len(bots["active"]), 4)
            self.assertTrue(bots["retired"])                                   # weak variants were replaced
            self.assertIn("## Bot evolution", open(os.path.join(out, "evolve", "round-003.md")).read())


class TestTeamFit(unittest.TestCase):
    def test_archetype_from_name_and_weights(self):
        from collections import Counter
        from ou_builder.teamfit import infer_archetype, role_fit
        self.assertEqual(infer_archetype("spikes-offense-Foo", Counter()), "offense")
        self.assertEqual(infer_archetype("spikes-stall-Foo", Counter()), "stall")
        walls = Counter({"physicalwalls": 1, "specialwalls": 1, "phazers": 1})
        self.assertGreater(role_fit(walls, "stall"), role_fit(walls, "offense"))        # walls matter more to stall
        breakers = Counter({"pool.attackers": 3, "pool.setup": 2})
        self.assertGreater(role_fit(breakers, "offense"), role_fit(breakers, "stall"))

    def test_roles_from_moves(self):
        from ou_builder.sets import parse_team
        from ou_builder.teamfit import set_roles
        s = parse_team("Skarmory @ Leftovers\n- Spikes\n- Roar\n- Drill Peck\n- Rest\n")[0]
        ids = set_roles(s, None)
        self.assertTrue({"spikers", "phazers", "commonrestusers"} <= ids)

    def test_mutants_explain_themselves(self):
        from ou_builder.bench import random_teams
        from ou_builder.mutate import mutate_team
        from ou_builder.stats import UsageStats
        st = UsageStats.from_file(os.path.join(FX, "mini_chaos.json"))
        txt = random_teams(st, DEX, 1, seed=4)[0][1]
        ms = mutate_team(txt, st, DEX, None, 4, rng=random.Random(1), name="spikes-offense-x")
        self.assertTrue(ms)
        for m in ms:
            self.assertIn("judged as offense", m.description)
            self.assertIn("threat coverage", m.description)

    def test_same_team_judged_differently_by_archetype(self):
        from ou_builder.bench import random_teams
        from ou_builder.mutate import mutate_team
        from ou_builder.stats import UsageStats
        st = UsageStats.from_file(os.path.join(FX, "mini_chaos.json"))
        txt = random_teams(st, DEX, 2, seed=4)[1][1]
        a = mutate_team(txt, st, DEX, None, 6, rng=random.Random(1), name="x-offense")
        b = mutate_team(txt, st, DEX, None, 6, rng=random.Random(1), name="x-stall")
        self.assertNotEqual([round(m.delta, 4) for m in a], [round(m.delta, 4) for m in b])


class TestBotNames(unittest.TestCase):
    def test_check_logged_in_flags_taken_names(self):
        import asyncio
        import threading
        from ou_builder.arena import NameTaken, check_logged_in

        class Flag:
            def __init__(self, v):
                self.v = v

            def is_set(self):
                return self.v

        class Cl:
            def __init__(self, v):
                self.logged_in = Flag(v)

        class Ag:
            def __init__(self, n, v):
                self.username, self.ps_client = n, Cl(v)

        asyncio.run(check_logged_in([Ag("BotA", True), Ag("BotB", True)], 1.0))         # all fine: returns
        with self.assertRaises(NameTaken):
            asyncio.run(check_logged_in([Ag("BotA", True), Ag("BotB", False)], 1.0))


class TestReplayLinkCleanup(unittest.TestCase):
    def test_messy_chat_paste(self):
        from ou_builder.fetch_replays import replay_ids
        text = """mason [NOSE],  — 5/25/2024 10:15 AM
ojr  0-2
G1: https://replay.pokemonshowdown.com/smogtours-gen3ou-770185
G2: https://replay.pokemonshowdown.com/smogtours-gen3ou-770190?p2
G3: https://replay.pokemonshowdown.com/smogtours-gen3ou-7701925
G4: https://replay.pokemonshowdown.com/smogtours-gen3ou-83777ii
G5: https://replay.pokemonshowdown.com/smogtours-gen3ou-770185
x https://replay.pokemonshowdown.com/gen3ou-2148702678-g90lqumtjoen0mcddsf0epvxi30tnwtpwno
y https://replay.pokemonshowdown.com/gen3ou-2161582168 https://replay.pokemonshowdown.com/gen3ou-2161599519
z https://replay.pokemonshowdown.com/smogtours-gen3ou–809369"""
        self.assertEqual(replay_ids(text), [
            "smogtours-gen3ou-770185", "smogtours-gen3ou-770190",
            "gen3ou-2148702678-g90lqumtjoen0mcddsf0epvxi30tnwtpw",
            "gen3ou-2161582168", "gen3ou-2161599519"])


class TestTeamDump(unittest.TestCase):
    DUMP = """=== [gen3ou] Team A  
Ability: No Ability  

Tyranitar @ Choice Band  
Ability: Sand Stream  
- Earthquake  
- Rock Slide  

Skarmory @ Leftovers  
- Spikes  
- Drill Peck  

Gengar @ Leftovers  
- Hidden Power [Grass]  
- Ice Punch  

Blissey @ Leftovers  
- Seismic Toss  
- Soft-Boiled  

Swampert @ Leftovers  
- Earthquake  
- Surf  

Metagross @ Leftovers  
- Meteor Mash  
- Explosion  

=== [gen9ou] Wrong format  

Garchomp @ Leftovers  
- Earthquake  

=== [gen3ou] Too short  

Tyranitar @ Choice Band  
- Earthquake  
"""

    def test_split_drops_junk_and_other_formats(self):
        from ou_builder.teamdump import split_dump
        ts = split_dump(self.DUMP)
        self.assertEqual(len(ts), 1)
        self.assertEqual(ts[0][0], "Team A")
        self.assertNotIn("No Ability", ts[0][1].splitlines()[0])
        self.assertTrue(ts[0][1].startswith("Tyranitar"))

    def test_real_dump_has_many_teams(self):
        from ou_builder.teamdump import find_dump, split_dump
        path = find_dump(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        self.assertIsNotNone(path)
        self.assertGreater(len(split_dump(open(path, encoding="utf-8", errors="replace").read())), 100)

    def test_refill_adds_dump_teams_once(self):
        import tempfile
        from ou_builder.evolve import refill
        from ou_builder.stats import UsageStats
        from ou_builder.bench import random_teams
        st = UsageStats.from_file(os.path.join(FX, "mini_chaos.json"))
        with tempfile.TemporaryDirectory() as d:
            tdir = os.path.join(d, "teams")
            os.makedirs(tdir)
            for name, text in random_teams(st, DEX, 2, seed=5):
                open(os.path.join(tdir, name + ".txt"), "w").write(text)
            dump = os.path.join(d, "dump.txt")
            open(dump, "w").write(self.DUMP)
            made = refill(tdir, 8, st, DEX, None, random.Random(2), 3, d, None, 0, progress=lambda *_: None,
                          dump_n=5, dump_path=dump)
            self.assertEqual([m for m in made if m.startswith("dump-g3-")], ["dump-g3-teama"])
            made2 = refill(tdir, 12, st, DEX, None, random.Random(2), 4, d, None, 0, progress=lambda *_: None,
                           dump_n=5, dump_path=dump)
            self.assertFalse([m for m in made2 if m.startswith("dump-")])          # already used, not offered again


class TestBotEvo(unittest.TestCase):
    def test_mutation_stays_in_range_and_registers_persona(self):
        from ou_builder import botevo
        rng = random.Random(1)
        p = botevo.params_of(PERSONAS["aggro"])
        for _ in range(200):
            p, _ch = botevo.mutate_params(p, rng, 3.0)
            for k, (lo, hi, _sd) in botevo.EVOLVABLE.items():
                self.assertTrue(lo <= p[k] <= hi, (k, p[k]))
        bots = {"active": {"ev1x1": {"base": "aggro", "params": p, "parent": "aggro", "born": 1, "change": ""}}, "retired": {}}
        self.assertEqual(botevo.register(bots), ["ev1x1"])
        self.assertAlmostEqual(PERSONAS["ev1x1"].attack_bias, p["attack_bias"])
        self.assertFalse(PERSONAS["ev1x1"].rare_team)
        del PERSONAS["ev1x1"]

    def test_only_bots_with_enough_games_are_retired(self):
        from ou_builder import botevo
        rng = random.Random(2)
        bots = {"active": {}, "retired": {}}
        botevo.seed(bots, 4, 1, rng)
        names = sorted(bots["active"])
        games = []
        for n, wins, total in zip(names, (40, 10, 3, 2), (50, 50, 5, 5)):       # the last two are too young to judge
            games += [{"persona": n, "won": i < wins} for i in range(total)]
        res = botevo.evolve_bots(bots, games, 4, 2, rng, min_games=30, keep=0.5)
        self.assertEqual(res["retired"], [names[1]])
        self.assertEqual(len(bots["active"]), 4)
        self.assertIn(names[2], bots["active"])
        self.assertEqual(len(res["born"]), 1)

    def test_lookahead_has_no_quota(self):
        self.assertTrue(PERSONAS["lookahead"].no_quota)
        self.assertFalse(PERSONAS["greedy"].no_quota)


class TestMineConditions(unittest.TestCase):
    LOG = "\n".join([
        "|player|p1|Ann|1", "|player|p2|Bob|2",
        "|switch|p1a: Salamence|Salamence, M|100/100", "|switch|p2a: Tyranitar|Tyranitar, M|100/100", "|turn|1",
        "|move|p1a: Salamence|Dragon Dance|p1a: Salamence", "|move|p2a: Tyranitar|Crunch|p1a: Salamence",
        "|-damage|p1a: Salamence|40/100", "|turn|2",
        "|switch|p2a: Blissey|Blissey, F|100/100", "|move|p1a: Salamence|Earthquake|p2a: Blissey",
        "|-damage|p2a: Blissey|60/100", "|turn|3",
        "|switch|p1a: Skarmory|Skarmory, M|100/100", "|move|p2a: Blissey|Seismic Toss|p1a: Skarmory",
        "|-damage|p1a: Skarmory|80/100", "|turn|4",
        "|move|p1a: Skarmory|Spikes|p2a: Blissey", "|move|p2a: Blissey|Soft-Boiled|p2a: Blissey", "|win|Ann"])

    def test_bench_and_hp_are_tracked_from_what_was_revealed(self):
        from ou_builder.playbook_mine import Tally, mine_log
        t = Tally()
        mine_log(self.LOG, t)
        self.assertGreater(t.by_bench_state["none"].total(), 0)                # turn 1: nothing revealed on the bench yet
        self.assertGreater(t.by_bench_state["healthy"].total(), 0)             # turn 3+: Tyranitar (100%) is revealed and benched
        # turn 3, Ann's decision: Salamence at 40% against Blissey at 60%, and she switches
        self.assertGreater(t.by_foe_hp["mid"]["switch"], 0)

    def test_drafted_condition_rules_are_readable_by_the_playbook(self):
        import random as rnd
        from ou_builder.playbook import parse_playbook
        from ou_builder.playbook_mine import Tally, cond_rules, draft_rules
        t = Tally()
        rng = rnd.Random(3)
        for _ in range(200):
            hp = rng.choice([20, 90])
            cat = ("switch" if rng.random() < 0.8 else "attack") if hp < 35 else "attack"
            t.add("salamence", "tyranitar", cat, "x", hp, True, False, False, rng.choice([30, 90]), [("skarmory", 100)],
                  [("blissey", 100)] if rng.random() < 0.5 else [])
        rules = cond_rules(t, 15)
        self.assertTrue(any("if my hp below 35" in r for r in rules))
        pb = parse_playbook("\n".join(rules))
        self.assertEqual(pb.errors, [])
        self.assertEqual(len(pb.rules), len(rules))
        self.assertIn("HP and bench rules", draft_rules(t, 1, 1))
