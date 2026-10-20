import asyncio
import json
import os
import random
import sys
import tempfile
import time
import unittest
from types import SimpleNamespace as NS

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from ou_builder import botevo, lossanalysis  # noqa: E402
from ou_builder.bench import random_teams  # noqa: E402
from ou_builder.brain import PERSONAS  # noqa: E402
from ou_builder.dex import Dex  # noqa: E402
from ou_builder.liveevo import LiveEvolver, offline_cull  # noqa: E402
from ou_builder.sets import format_team, parse_team  # noqa: E402
from ou_builder.stats import UsageStats  # noqa: E402

FX = os.path.join(os.path.dirname(__file__), "fixtures")
DEX = Dex.load(os.path.join(FX, "mini_dex.json"))
ST = UsageStats.from_file(os.path.join(FX, "mini_chaos.json"))


def trace_stayed_in():
    """A lost game in which we kept clicking attacks while a KO was expected."""
    t = []
    for i in range(8):
        t.append({"turn": i + 1, "me": "Snorlax", "me_hp": 0.5, "foe": "Gengar", "foe_hp": 0.9, "kind": "move", "name": "Return",
                  "threat": 0.8, "boom": False, "has_boom": False, "recover": False, "boost": False, "fainted": "", "bench": 3})
    t.append({"turn": 9, "kind": "forced", "name": "Zapdos", "me": "Snorlax", "fainted": "Snorlax", "threat": 0, "bench": 2})
    return t


def trace_switchy():
    return [{"turn": i, "me": "A", "me_hp": 1, "foe": "B", "foe_hp": 1, "kind": "switch", "name": "C", "threat": 0.1,
             "boom": False, "has_boom": False, "recover": False, "boost": False, "fainted": "", "bench": 3} for i in range(10)]


class Env:
    def __init__(self, n_teams=8, **kw):
        self.d = tempfile.TemporaryDirectory()
        self.tdir, self.out = os.path.join(self.d.name, "teams"), os.path.join(self.d.name, "runs")
        os.makedirs(self.tdir)
        os.makedirs(self.out)
        for name, text in random_teams(ST, DEX, n_teams, seed=2):
            open(os.path.join(self.tdir, name + ".txt"), "w").write(text)
        self.pool = []
        for f in sorted(os.listdir(self.tdir)):
            text = open(os.path.join(self.tdir, f)).read()
            self.pool.append((f[:-4], format_team(parse_team(text))))
        args = dict(what="both", window=10, cull_losses=7, target=n_teams + 4, bot_pop=3, min_pool=3, validate=None,
                    rng=random.Random(5), progress=lambda *_: None, session=1)
        args.update(kw)
        self.live = LiveEvolver(DEX, ST, None, self.tdir, self.out, self.pool, **args)
        self.names = [n for n, _ in self.pool]

    def play(self, label, team, results, info=None):
        msgs = []
        for won in results:
            msgs += self.live.on_game(label, team, won, info if won is False else None)
        return msgs


class TestLossAnalysis(unittest.TestCase):
    def test_staying_in_is_diagnosed(self):
        d = lossanalysis.analyze(trace_stayed_in(), False)
        self.assertIn("stayed-in", d["tags"])
        self.assertGreater(d["nudges"]["switch_bias"], 0)
        self.assertEqual(d["died"], ["Snorlax"])

    def test_switching_too_much_is_diagnosed(self):
        d = lossanalysis.analyze(trace_switchy(), False)
        self.assertLess(d["nudges"]["switch_bias"], 0)

    def test_explosion_habits(self):
        base = {"turn": 1, "me": "A", "me_hp": 1, "foe": "B", "foe_hp": 1.0, "kind": "move", "name": "Explosion", "threat": 0.1,
                "boom": True, "has_boom": True, "recover": False, "boost": False, "fainted": "", "bench": 3}
        self.assertLess(lossanalysis.analyze([base] * 3, False)["nudges"]["boom_bias"], 0)
        unused = dict(base, boom=False, name="Return", threat=0.9)
        self.assertGreater(lossanalysis.analyze([unused] * 3, False)["nudges"]["boom_bias"], 0)

    def test_a_win_is_not_analysed_and_empty_trace_is_safe(self):
        self.assertEqual(lossanalysis.analyze(trace_stayed_in(), True)["nudges"], {})
        self.assertEqual(lossanalysis.analyze([], False)["nudges"], {})

    def test_team_notes_find_the_first_to_fall(self):
        infos = [{"died": ["Skarmory", "Gengar"], "used": ["Skarmory", "Gengar"]}, {"died": ["Skarmory"], "used": ["Skarmory", "Zapdos"]}]
        n = lossanalysis.team_notes(infos, ["Skarmory", "Gengar", "Zapdos", "Snorlax"])
        self.assertEqual(n["suspect"], "Skarmory")
        self.assertEqual(n["unused"], "Snorlax")


class TestLiveTeams(unittest.TestCase):
    def test_team_with_enough_losses_is_culled(self):
        e = Env()
        t = e.names[0]
        e.play("greedy", t, [False] * 7 + [True] * 3)
        self.assertNotIn(t, [n for n, _ in e.pool])
        self.assertTrue(os.path.exists(os.path.join(e.tdir + "_retired", t + ".txt")))

    def test_team_below_the_loss_line_survives(self):
        e = Env(target=8)
        t = e.names[0]
        e.play("greedy", t, [False] * 6 + [True] * 4)
        self.assertIn(t, [n for n, _ in e.pool])

    def test_cull_line_is_adjustable(self):
        e = Env(cull_losses=4)
        e.play("greedy", e.names[0], [False] * 4 + [True] * 6)
        self.assertNotIn(e.names[0], [n for n, _ in e.pool])

    def test_pool_never_drops_below_the_minimum(self):
        e = Env(n_teams=4, min_pool=4, target=4)
        e.play("greedy", e.names[0], [False] * 10)
        self.assertEqual(len(e.pool), 4)

    def test_unbeaten_team_is_cloned_then_mutated(self):
        e = Env(target=20)
        t = e.names[0]
        before = len(e.pool)
        msgs = e.play("greedy", t, [True] * 10)
        self.assertGreaterEqual(len(e.pool), before + 1)
        clone = [n for n, _ in e.pool if n not in e.names][0]
        self.assertEqual(dict(e.pool)[clone], dict(e.pool)[t])             # exact copy
        self.assertTrue(any("cloned" in m for m in msgs))
        self.assertEqual(os.path.exists(os.path.join(e.tdir, clone + ".txt")), True)

    def test_nothing_is_created_when_the_pool_is_full(self):
        e = Env(target=8)
        before = len(e.pool)
        e.play("greedy", e.names[0], [True] * 10)
        self.assertEqual(len(e.pool), before)

    def test_ordinary_window_makes_one_mutant(self):
        e = Env(target=20)
        before = len(e.pool)
        e.play("greedy", e.names[1], [True] * 6 + [False] * 4)
        self.assertEqual(len(e.pool), before + 1)

    def test_loss_analysis_steers_the_team_mutation(self):
        e = Env(target=20)
        info = {"trace": trace_stayed_in(), "team": []}
        e.play("greedy", e.names[2], [True] * 6, None)
        e.play("greedy", e.names[2], [False] * 4, info)
        self.assertGreater(len(e.pool), 8)

    def test_teams_untouched_when_only_bots_evolve(self):
        e = Env(what="bots", target=30)
        before = list(e.pool)
        e.play("greedy", e.names[0], [False] * 10)
        self.assertEqual(e.pool, before)


class TestLiveBots(unittest.TestCase):
    def info(self):
        return {"trace": trace_stayed_in(), "team": []}

    def test_every_loss_spawns_a_child_adjusted_for_the_diagnosis(self):
        e = Env(bot_pop=4)
        parent = botevo.params_of(PERSONAS["greedy"])["switch_bias"]
        msgs = e.play("greedy", e.names[0], [False], self.info())
        spawn, _ = e.live.drain_events()
        self.assertEqual(len(spawn), 1)
        child = e.live.bots["active"][spawn[0]]
        self.assertGreater(child["params"]["switch_bias"], parent)
        self.assertEqual(child["parent"], "greedy")
        self.assertTrue(any("[loss]" in m for m in msgs))
        self.assertIn(spawn[0], PERSONAS)                                  # registered, so the arena can start it

    def test_wins_do_not_spawn_children(self):
        e = Env(bot_pop=4)
        e.play("greedy", e.names[0], [True] * 5)
        self.assertEqual(e.live.drain_events()[0], [])

    def test_fixed_team_and_slow_bots_are_left_alone(self):
        e = Env(bot_pop=4)
        e.play("gary", e.names[0], [False] * 3, self.info())
        e.play("lookahead", e.names[0], [False] * 3, self.info())
        e.play("rare", e.names[0], [False] * 3, self.info())
        self.assertEqual(e.live.drain_events()[0], [])

    def test_population_cap_and_making_room(self):
        e = Env(bot_pop=2)
        e.play("greedy", e.names[0], [False], self.info())
        e.play("greedy", e.names[0], [False], self.info())
        self.assertEqual(len(e.live.bots["active"]), 2)
        e.play("greedy", e.names[0], [False], self.info())                 # full, and nobody is bad enough to replace
        self.assertEqual(len(e.live.bots["active"]), 2)
        worst = sorted(e.live.bots["active"])[0]
        e.live.life_b[worst] = [2.0, 12]                                   # a variant with a 17% record
        e.play("greedy", e.names[0], [False], self.info())
        self.assertNotIn(worst, e.live.bots["active"])
        self.assertIn(worst, e.live.bots["retired"])
        self.assertIn(worst, e.live.drain_events()[1])

    def test_variant_with_too_many_losses_is_retired_but_builtins_never(self):
        e = Env(bot_pop=5, per_loss=False)
        e.play("greedy", e.names[0], [True])
        e.play("greedy", e.names[0], [False])
        v = sorted(e.live.bots["active"])
        e.play("greedy", e.names[0], [False] * 8)                           # window of 10: 1 win, 9 losses
        self.assertIn("greedy", PERSONAS)
        self.assertEqual(e.live.counts["culled_bots"], 0)
        variant = botevo.make_persona  # silence linter
        name = e.live._bot_child("greedy", {}, "x", [])
        e.live.drain_events()
        e.play(name, e.names[0], [False] * 7 + [True] * 3)
        self.assertIn(name, e.live.bots["retired"])
        self.assertIn(name, e.live.drain_events()[1])

    def test_unbeaten_bot_is_cloned_and_mutated(self):
        e = Env(bot_pop=6)
        e.play("greedy", e.names[0], [True] * 10)
        spawn, _ = e.live.drain_events()
        self.assertEqual(len(spawn), 2)
        kinds = [e.live.bots["active"][n]["change"] for n in spawn]
        self.assertTrue(kinds[0].startswith("exact clone"))
        self.assertEqual(e.live.bots["active"][spawn[0]]["params"], botevo.params_of(PERSONAS["greedy"]))
        self.assertNotEqual(e.live.bots["active"][spawn[1]]["params"], e.live.bots["active"][spawn[0]]["params"])

    def test_cull_button_removes_only_losers_with_enough_games(self):
        e = Env(bot_pop=6)
        a = e.live._bot_child("greedy", {}, "x", [])
        b = e.live._bot_child("greedy", {}, "y", [])
        c = e.live._bot_child("greedy", {}, "z", [])
        e.live.life_b[a] = [3.0, 12]       # 25%
        e.live.life_b[b] = [8.0, 12]       # 67%
        e.live.life_b[c] = [0.0, 4]        # too few games to judge
        t_bad, t_ok, t_new = e.names[0], e.names[1], e.names[2]
        e.live.life_t[t_bad] = [2.0, 10]
        e.live.life_t[t_ok] = [6.0, 10]
        e.live.life_t[t_new] = [0.0, 3]    # too few games to rate: never cut
        res = e.live.cull_negative("both")
        self.assertEqual(res["bots"], [a])
        self.assertEqual(res["teams"], [t_bad, t_ok])       # half the pool (4 of 8) would be cut, but only 2 are rated
        self.assertIn(t_new, e.live.team_names())
        only = Env(bot_pop=6)
        only.live.life_t[only.names[0]] = [1.0, 10]
        self.assertEqual(only.live.cull_negative("bots")["teams"], [])

    def test_offline_cull_uses_the_game_log(self):
        e = Env(n_teams=6)
        with open(os.path.join(e.out, "games.jsonl"), "w") as f:
            for i in range(12):
                f.write(json.dumps({"team": e.names[0], "persona": "x", "won": i < 3}) + "\n")
                f.write(json.dumps({"team": e.names[1], "persona": "x", "won": i < 9}) + "\n")
        res = offline_cull(e.tdir, e.out, "teams", 10, 3)
        self.assertEqual(res["teams"], [e.names[0], e.names[1]])      # half the pool is 3, but only two teams have games
        self.assertFalse(os.path.exists(os.path.join(e.tdir, e.names[0] + ".txt")))


class TestScanTriggers(unittest.TestCase):
    def test_game_500_and_200_do_not_break_the_step(self):
        """Regression: the replay-scan triggers once unpacked (folder, weight) pairs and crashed on a 3-item entry, which skipped
        the rest of the step (and the game counter) for every game after it."""
        e = Env(n_teams=4)
        for total in (200, 400, 500, 1000):
            e.live.total = total
            msgs = e.play("greedy", e.names[0], [True])
            self.assertFalse([m for m in msgs if "skipped" in m], total)
            self.assertEqual(e.live.total, total + 1)


class TestHalfCullAndCopies(unittest.TestCase):
    def test_cull_cuts_half_the_pool_lowest_first(self):
        e = Env(n_teams=8, min_pool=3)
        for i, n in enumerate(e.names):
            e.live.life_t[n] = [float(i + 3), 10]           # 30% .. 100%: the best ones are above 50% too
        res = e.live.cull_negative("teams")
        self.assertEqual(res["teams"], e.names[:4])
        self.assertEqual(len(e.live.pool), 4)

    def test_cull_keeps_min_pool(self):
        e = Env(n_teams=8, min_pool=6)
        for i, n in enumerate(e.names):
            e.live.life_t[n] = [float(i), 10]
        self.assertEqual(len(e.live.cull_negative("teams")["teams"]), 2)

    def test_offline_cull_cuts_half(self):
        e = Env(n_teams=6)
        with open(os.path.join(e.out, "games.jsonl"), "w") as f:
            for k, n in enumerate(e.names):
                for i in range(10):
                    f.write(json.dumps({"team": n, "persona": "x", "won": i < k + 3}) + "\n")
        self.assertEqual(offline_cull(e.tdir, e.out, "teams", 10, 2)["teams"], e.names[:3])

    def test_a_line_holds_only_the_original_and_one_variant(self):
        e = Env(n_teams=4, target=20)
        t = e.names[0]
        self.assertEqual(e.live.line_size(t), 1)
        v = e.live._team_mutant(t, "", [])
        self.assertIsNotNone(v)
        self.assertEqual(e.live.line_size(t), 2)
        n = len(e.live.pool)
        for parent in (t, v):                                  # neither the original nor the variant may spawn another
            self.assertIsNone(e.live._team_mutant(parent, "", []))
            self.assertIsNone(e.live._team_lead_variant(parent, "", []))
            self.assertIsNone(e.live._team_clone(parent, []))
        self.assertEqual(len(e.live.pool), n)
        other = e.live._team_mutant(e.names[1], "", [])         # other lines are unaffected
        self.assertIsNotNone(other)

    def test_line_reopens_when_the_variant_is_retired(self):
        e = Env(n_teams=4, target=20)
        t = e.names[0]
        v = e.live._team_mutant(t, "", [])
        e.live._retire_team(v, "test", [])
        self.assertEqual(e.live.line_size(t), 1)
        self.assertIsNotNone(e.live._team_lead_variant(t, "", []) or e.live._team_mutant(t, "", []))


class TestLiveArena(unittest.TestCase):
    def test_whole_loop_with_fake_bots(self):
        """Fake players play fast games; losses spawn new bots, culled ones leave, 'stop after these games' ends it."""
        import ou_builder.arena as ar
        e = Env(n_teams=6, bot_pop=5, window=5, cull_losses=4, target=10)
        rng = random.Random(8)
        made = []

        class Fake:
            def __init__(self, label):
                self.username, self.label, self.games_done = "Bot" + label, label, 0
                self.team_name = "t"
                self.rejected = False
                self.reject_reason = ""
                self.last_game = None
                self.ctx = NS(persona=NS(rare_team=False, fixed_team="", no_quota=False), set_team=lambda t: None)
                self.retired = False

            async def ladder(self, n):
                await asyncio.sleep(0.01)
                won = rng.random() < 0.35
                self.last_game = {"record": {"won": won}, "trace": trace_stayed_in() if not won else [], "team": []}

            def update_team(self, t):
                pass

        def make_one(pname):
            a = Fake(pname)
            made.append(pname)
            return a

        agents = [Fake("greedy"), Fake("mixup")]
        stop = os.path.join(e.out, "STOP_GAMES")
        sh = ar.Shared([a.username for a in agents], [], 1.0, (stop,), 0.0, 0)
        ctl = ar.LiveCtl(e.live, e.pool, make_one, os.path.join(e.out, "bad.txt"), 1, os.path.join(e.out, "CULL"))
        old = ar.close_agents

        async def no_close(a):
            await asyncio.sleep(0)
        ar.close_agents = no_close

        async def go():
            async def stopper():
                await asyncio.sleep(2.5)
                open(stop, "w").write("x")
            await asyncio.gather(ar._live_loop(agents, e.pool, 1, os.path.join(e.out, "bad.txt"), ctl, sh), stopper())
        try:
            asyncio.run(asyncio.wait_for(go(), 30))
        finally:
            ar.close_agents = old
        self.assertTrue(made)                                            # losses created new bots that joined
        self.assertGreater(e.live.counts["loss_analyses"], 3)
        self.assertGreater(len(ctl.all_agents), 2)
        self.assertEqual(sh.stopped_by, "stop requested")
        total = sum(a.games_done for a in ctl.all_agents)
        self.assertGreater(total, 5)

    def test_cull_request_file_is_picked_up_and_retired_bots_stop(self):
        import ou_builder.arena as ar
        e = Env(n_teams=6, bot_pop=5, window=5)
        v = e.live._bot_child("greedy", {}, "x", [])
        e.live.drain_events()
        e.live.life_b[v] = [1.0, 20]

        class Fake:
            def __init__(self, label):
                self.username, self.label, self.games_done, self.team_name = "Bot" + label, label, 0, "t"
                self.rejected, self.reject_reason, self.last_game, self.retired = False, "", None, False
                self.ctx = NS(persona=NS(rare_team=False, fixed_team="", no_quota=False), set_team=lambda t: None)

            async def ladder(self, n):
                await asyncio.sleep(0.02)
                self.last_game = {"record": {"won": True}, "trace": [], "team": []}

            def update_team(self, t):
                pass
        agents = [Fake("greedy"), Fake(v)]
        cull = os.path.join(e.out, "CULL")
        stop = os.path.join(e.out, "STOP_GAMES")
        sh = ar.Shared([a.username for a in agents], [], 1.0, (stop,), time.time() + 6, 0)
        ctl = ar.LiveCtl(e.live, e.pool, lambda p: Fake(p), os.path.join(e.out, "bad.txt"), 1, cull)

        async def no_close(a):
            await asyncio.sleep(0)
        old = ar.close_agents
        ar.close_agents = no_close

        async def go():
            async def asker():
                await asyncio.sleep(0.5)
                open(cull, "w").write("bots")
                await asyncio.sleep(1.5)
                open(stop, "w").write("x")
            await asyncio.gather(ar._live_loop(agents, e.pool, 1, os.path.join(e.out, "bad.txt"), ctl, sh), asker())
        try:
            asyncio.run(asyncio.wait_for(go(), 30))
        finally:
            ar.close_agents = old
        self.assertIn(v, e.live.bots["retired"])
        self.assertTrue(agents[1].retired)
        self.assertFalse(os.path.exists(cull))                           # the request was consumed
        self.assertFalse(agents[0].retired)

    def test_time_limit_ends_the_session(self):
        import ou_builder.arena as ar
        sh = ar.Shared(["A"], [], 1.0, (), time.time() - 1, 0)
        self.assertTrue(sh.round_over)
        self.assertEqual(sh.stopped_by, "time limit")
        sh2 = ar.Shared(["A"], [], 1.0, (), 0.0, 3)
        sh2.games["A"] = 3
        self.assertTrue(sh2.round_over)
        self.assertEqual(sh2.stopped_by, "game limit")


class TestRunners(unittest.TestCase):
    def test_run_evolution_live_end_to_end_with_a_fake_arena(self):
        import ou_builder.evolve as ev
        e = Env(n_teams=8)
        summary = []
        real = ev.run_arena

        def fake_arena(dex, usage, teams_dir, mode, games, personas, fmt, out_dir, batch, seed, validate, focus, mutants, lib,
                       shuffle=False, finish_fraction=1.0, live_factory=None, stop_paths=(), deadline=0.0, max_games=0, cull_file=None):
            self.assertIsNotNone(live_factory)
            self.assertEqual(len(stop_paths), 2)
            pool = ev.load_pool(teams_dir)
            live = live_factory(pool)
            r = random.Random(1)
            with open(os.path.join(out_dir, "games.jsonl"), "a") as f:
                for i in range(120):
                    t = r.choice([n for n, _ in pool])
                    label = r.choice(personas)
                    won = r.random() < 0.4
                    info = {"trace": trace_stayed_in(), "team": []} if not won else None
                    f.write(json.dumps({"team": t, "persona": label, "won": won}) + "\n")
                    live.on_game(label, t, won, info)
            summary.append(live.summary())
        ev.run_arena = fake_arena
        try:
            lines = []
            ev.run_evolution_live(DEX, ST, None, e.tdir, e.out, ["greedy", "mixup"], target=14, hours=0, validate=False, seed=3,
                                  progress=lines.append, what="both", bot_pop=6, window=10, cull_losses=7, cover_n=0, dump_n=0)
        finally:
            ev.run_arena = real
        self.assertTrue(summary)
        self.assertTrue(os.path.exists(os.path.join(e.out, "evolve", "live-001.md")))
        bots = botevo.load_bots(e.out)
        self.assertTrue(bots["active"] or bots["retired"])
        self.assertTrue(any("Live evolution finished" in x for x in lines))

    def test_classic_round_stops_after_games_when_asked(self):
        import ou_builder.evolve as ev
        e = Env(n_teams=6)
        real = ev.run_arena

        def fake_arena(dex, usage, teams_dir, mode, games, personas, fmt, out_dir, batch, seed, validate, focus, mutants, lib,
                       shuffle=False, finish_fraction=1.0, stop_paths=(), **kw):
            with open(os.path.join(out_dir, "games.jsonl"), "a") as f:
                for i in range(6):
                    f.write(json.dumps({"team": e.names[i % 6], "persona": "greedy", "won": i % 2 == 0}) + "\n")
            open(stop_paths[0], "w").write("x")
        ev.run_arena = fake_arena
        try:
            lines = []
            ev.run_evolution(DEX, ST, None, e.tdir, e.out, ["greedy"], round_games=400, target=6, rounds=5, validate=False, seed=1,
                             progress=lines.append, what="teams")
        finally:
            ev.run_arena = real
        self.assertTrue(any("Stopped after the games" in x for x in lines))
        self.assertFalse(os.path.exists(os.path.join(e.out, "evolve", "STOP_GAMES")))


if __name__ == "__main__":
    unittest.main()


class TestShutdownGrace(unittest.TestCase):
    def test_time_limit_uses_short_grace_user_stop_long(self):
        import time as _t
        from ou_builder import arena as ar
        a = ar.Shared(["x"], deadline=_t.time() - 1)
        a.check_stop()
        self.assertEqual(a.grace, ar.ROUND_END_GRACE)
        import tempfile, os
        d = tempfile.mkdtemp()
        f = os.path.join(d, "STOP")
        open(f, "w").close()
        b = ar.Shared(["x"], stop_paths=[f])
        b.check_stop()
        self.assertEqual(b.grace, ar.USER_STOP_GRACE)


class TestFavourites(unittest.TestCase):
    TEAM_A = "Skarmory @ Leftovers\nAbility: Keen Eye\n- Spikes\n- Drill Peck\n\nSuicune @ Leftovers\nAbility: Pressure\n- Surf\n"
    TEAM_B = "Suicune @ Leftovers\nAbility: Pressure\n- Surf\n"

    def test_params_roundtrip_and_persona(self):
        import random
        from ou_builder import botevo
        from ou_builder.brain import PERSONAS, fav_bonus
        p = botevo.params_of(PERSONAS["greedy"])
        self.assertEqual(p["fav"], [])
        p["fav"] = ["Skarmory"]
        pers = botevo.make_persona("evx", {"base": "greedy", "params": p})
        self.assertEqual(pers.fav, ("Skarmory",))
        self.assertEqual(fav_bonus(pers, "skarmory"), 0)
        self.assertEqual(fav_bonus(PERSONAS["greedy"], "skarmory"), 0)
        q = {"fav": []}
        for i in range(200):
            botevo.mutate_fav(q, random.Random(i), ["Skarmory", "Suicune"], 1.0)
        self.assertLessEqual(len(q["fav"]), 2)

    def test_fav_team_and_lead(self):
        from ou_builder import arena as ar
        from ou_builder.brain import Persona
        from ou_builder.sets import parse_team, format_team
        pool = [("a", format_team(parse_team(self.TEAM_B))), ("b", format_team(parse_team(self.TEAM_A)))]
        pers = Persona("x", fav=("Skarmory",))
        name, text = ar.fav_team(pers, pool)
        self.assertEqual(name, "b")
        self.assertEqual(parse_team(text)[0].species, "Skarmory")
        name, _ = ar.fav_team(Persona("y", fav=("Heracross",)), pool)    # nobody has it: falls back
        self.assertIn(name, ("a", "b"))


class TestBotTraits(unittest.TestCase):
    def test_describe_shows_fav_and_diffs(self):
        from ou_builder import botevo
        p = botevo.params_of(botevo.PERSONAS["greedy"])
        p["switch_bias"] = 1.5
        p["fav"] = ["Skarmory"]
        t = botevo.describe("greedy", p)
        self.assertIn("switch_bias 1.5", t)
        self.assertIn("Skarmory", t)


class TestRandomPlays(unittest.TestCase):
    def test_loss_analysis_flags_random_plays(self):
        from ou_builder import lossanalysis
        tr = [{"kind": "move", "name": "Hidden Power", "alt": "Thunderbolt", "me": "Jolteon", "me_hp": .5, "foe_hp": .3, "threat": .1}
              for _ in range(3)] + [{"kind": "move", "name": "Thunderbolt", "me": "Jolteon", "me_hp": .5, "foe_hp": .3, "threat": .1}
                                    for _ in range(7)]
        r = lossanalysis.analyze(tr, False)
        self.assertIn("random-plays", r["tags"])
        self.assertLess(r["nudges"]["mixup"], 0)


class TestNoMirror(unittest.TestCase):
    def test_pick_avoids_teams_in_use_and_mirror_not_counted(self):
        import types
        from ou_builder import arena as ar
        from ou_builder.agents import AGENT_REGISTRY
        pool = [("a", "A"), ("b", "B"), ("c", "C")]
        AGENT_REGISTRY.clear()
        AGENT_REGISTRY["x"] = types.SimpleNamespace(team_name="a")
        AGENT_REGISTRY["y"] = types.SimpleNamespace(team_name="b")
        for _ in range(20):
            self.assertEqual(ar.least_played(pool, None, ar.teams_in_use())[0], "c")
        AGENT_REGISTRY.clear()
        from ou_builder.liveevo import LiveEvolver
        games = [{"team": "a", "persona": "p", "won": True, "mirror": True}, {"team": "a", "persona": "p", "won": False}]
        from ou_builder.evolve import team_scores
        self.assertEqual(team_scores(games)["a"], (0.0, 1))


class TestBuildDump(unittest.TestCase):
    def test_build_dump_dedupes_across_files_and_writes_samples(self):
        import os, tempfile
        from ou_builder.teamdump import build_dump, split_dump
        team = "\n\n".join(f"{s} @ Leftovers\nAbility: X\n- Tackle\n- Surf" for s in
                           ["Skarmory", "Blissey", "Zapdos", "Suicune", "Tyranitar", "Starmie"])
        with tempfile.TemporaryDirectory() as d:
            for a in ("a", "b"):
                open(os.path.join(d, a + ".txt"), "w").write(f"=== [gen3ou] Same Team ===\n\n{team}\n")
            r = build_dump([os.path.join(d, "a.txt"), os.path.join(d, "b.txt")], os.path.join(d, "S"), os.path.join(d, "out.txt"))
            self.assertEqual(r["kept"], 1)
            self.assertEqual(r["duplicates"], 1)
            self.assertTrue(os.path.exists(os.path.join(d, "S", "Same Team.txt")))
            self.assertEqual(len(split_dump(open(os.path.join(d, "out.txt")).read())), 1)


class TestDumpAuthors(unittest.TestCase):
    def test_every_author_equally_likely(self):
        import random
        from collections import Counter
        from ou_builder.teamdump import pick_from_dump
        def team(i):
            return "\n\n".join(f"{s}{i} @ Leftovers\n- Tackle" for s in "ABCDEF")
        teams = [(f"T{i} by @big", team(i)) for i in range(40)] + [(f"S{i} by @small", team(100 + i)) for i in range(2)]
        c = Counter()
        for seed in range(300):
            got = pick_from_dump(teams, 1, {}, set(), set(), lambda t: t, random.Random(seed))
            c["small" if " by @small" in got[0][0] else "big"] += 1
        self.assertGreater(c["small"], 110)           # ~150 of 300, not ~15
        got = pick_from_dump(teams, 5, {}, set(), set(), lambda t: t, random.Random(1))
        self.assertEqual(len(got), 5)


class TestSampleTeamsAuthor(unittest.TestCase):
    def test_samples_folder_is_its_own_author_and_skips_dump_duplicates(self):
        import os, random, tempfile
        from collections import Counter
        from ou_builder.teamdump import _sig, load_samples, pick_from_dump, split_dump, split_title
        def team(tag):
            return "\n\n".join(f"{s}{tag} @ Leftovers\nAbility: X\n- Tackle\n- Surf" for s in "ABCDEF")
        with tempfile.TemporaryDirectory() as d:
            for tag in ("1", "2"):
                open(os.path.join(d, f"mine{tag}.txt"), "w").write(team(tag))
            dump = "".join(f"=== [gen3ou] D{i} by @big ===\n\n{team('9' + str(i))}\n\n" for i in range(30))
            dump += f"=== [gen3ou] Copy by @big ===\n\n{team('1')}\n\n"            # same team as mine1
            t = split_dump(dump)
            s = load_samples(d, {_sig(x) for _, x in t})
            self.assertEqual([split_title(n)[0] for n, _ in s], ["mine2 by @Samples"])
            c = Counter()
            for seed in range(200):
                got = pick_from_dump(t + s, 1, {}, set(), set(), lambda x: x, random.Random(seed))
                c["s" if "Samples" in got[0][0] else "b"] += 1
            self.assertGreater(c["s"], 70)


class TestCloneBar(unittest.TestCase):
    def test_clone_max_losses_scales_with_window(self):
        from ou_builder.liveevo import clone_max_losses
        self.assertEqual(clone_max_losses(10), 0)
        self.assertEqual(clone_max_losses(3), 0)
        self.assertEqual(clone_max_losses(30), 6)


class TestLeadVariant(unittest.TestCase):
    def test_lead_variant_keeps_the_same_six_and_changes_slot_one(self):
        e = Env(n_teams=4)
        parent = e.names[0]
        before = parse_team(dict(e.live.pool)[parent])
        name = e.live._team_lead_variant(parent, "", [])
        self.assertTrue(name)
        after = parse_team(dict(e.live.pool)[name])
        self.assertEqual(sorted(s.species for s in after), sorted(s.species for s in before))
        self.assertNotEqual(after[0].species, before[0].species)
        # a lead is never tried twice for the same team
        seen = {after[0].species, before[0].species}
        for _ in range(10):
            n2 = e.live._team_lead_variant(parent, "", [])
            if not n2:
                break
            lead = parse_team(dict(e.live.pool)[n2])[0].species
            self.assertNotIn(lead, seen)
            seen.add(lead)
        self.assertLessEqual(len(seen), 6)
        self.assertIn(name, json.load(open(os.path.join(e.out, "lineage.json"))))
        self.assertEqual(json.load(open(os.path.join(e.out, "lineage.json")))[name]["op"], "lead")


class TestSeedFromReplays(unittest.TestCase):
    def test_pro_replays_seed_the_learned_playbook_once(self):
        from ou_builder.learnbook import LearnBook
        d = tempfile.mkdtemp()
        rep = os.path.join(d, "pro")
        os.makedirs(rep)
        for k in range(60):
            log = "\n".join(["|player|p1|A|1", "|player|p2|B|2", "|switch|p1a: X|Skarmory, M|100/100", "|switch|p2a: Y|Tyranitar, M|100/100",
                             "|turn|1", "|move|p1a: X|Spikes|p2a: Y", "|move|p2a: Y|Crunch|p1a: X", "|turn|2", "|win|" + ("A" if k % 3 else "B")])
            p = os.path.join(rep, f"g{k}.log")
            with open(p, "w") as fh:
                fh.write(log)
            os.utime(p, (1, 1))
        from ou_builder import humans
        humans.set_weight(10)
        b = LearnBook(os.path.join(d, "learned_playbook.json"))
        self.assertEqual(b.seed_from_replays(rep), 60)
        self.assertEqual(b.seed_from_replays(rep), 0)
        self.assertEqual(b.cells["tyranitar|high|hazard"][0], 600)       # each strong-player game counts as many times as a human game
        self.assertEqual(b.cells["tyranitar|high|hazard"][2], 60)        # ... but is still 60 real games
        humans.set_weight(20)                                            # raising the weight later adds the difference once
        b.seed_from_replays(rep)
        self.assertEqual(b.cells["tyranitar|high|hazard"][0], 1200)
        self.assertEqual(b.cells["tyranitar|high|hazard"][2], 60)
        b2 = LearnBook(os.path.join(d, "learned_playbook.json"))
        self.assertEqual(b2.seeded_games, 60)


class TestSparringRescue(unittest.TestCase):
    def _feed(self, e, team, good):
        from ou_builder.benchmark import SPARRING
        for p in SPARRING:
            for i in range(12):
                won = (i % 3 != 0) if good else (i % 3 == 0)
                rec = {"opp_persona": p, "mirror": False}
                e.live.on_game("greedy", team, won, {"record": rec})
        e.live.win_t.clear()

    def test_team_with_good_sparring_score_is_not_retired_for_a_bad_window(self):
        e = Env(n_teams=6, window=10, cull_losses=7, min_pool=3)
        t = e.names[0]
        self._feed(e, t, good=True)
        msgs = e.play("greedy", t, [False] * 7 + [True] * 3)
        self.assertIn(t, e.live.team_names())
        self.assertTrue(any("sparring partners" in m for m in msgs), msgs)

    def test_team_with_bad_sparring_score_is_retired(self):
        e = Env(n_teams=6, window=10, cull_losses=7, min_pool=3)
        t = e.names[1]
        self._feed(e, t, good=False)
        e.play("greedy", t, [False] * 7 + [True] * 3)
        self.assertNotIn(t, e.live.team_names())
