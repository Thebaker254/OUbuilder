"""Viability lab (lab.py): team sources, usage, candidates, slot swaps, job order and scoring."""
import json
import os
import random
import tempfile
import time
import unittest

from ou_builder import lab
from ou_builder.dex import Dex
from ou_builder.sets import parse_team

HERE = os.path.dirname(__file__)
ROOT = os.path.join(HERE, "..")
FULL_DEX = os.path.join(ROOT, "data", "dex.json")


def mon(species, moves, item="Leftovers"):
    return f"{species} @ {item}\nAbility: Pressure\nEVs: 252 HP\nBold Nature\n" + "".join(f"- {m}\n" for m in moves)


SPIKES_TEAM = "\n".join([mon("Skarmory", ["Spikes", "Roar", "Toxic", "Protect"]), mon("Blissey", ["Soft-Boiled", "Seismic Toss", "Toxic", "Ice Beam"]),
                         mon("Tyranitar", ["Rock Slide", "Earthquake", "Dragon Dance", "Hidden Power Bug"]),
                         mon("Swampert", ["Earthquake", "Surf", "Ice Beam", "Protect"]), mon("Zapdos", ["Thunderbolt", "Hidden Power Grass", "Rest", "Sleep Talk"]),
                         mon("Claydol", ["Rapid Spin", "Earthquake", "Psychic", "Explosion"])])


def dump(*teams):
    return "\n\n".join(f"=== [gen3ou] {name} ===\n\n{text}" for name, text in teams)


@unittest.skipUnless(os.path.exists(FULL_DEX), "needs data/dex.json")
class Lab(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dex = Dex.load(FULL_DEX)

    def root_with(self, teams):
        d = tempfile.mkdtemp()
        os.makedirs(os.path.join(d, "TeamDumps"))
        open(os.path.join(d, "TeamDumps", "x.txt"), "w").write(dump(*teams))
        return d

    def test_load_teams_years_and_dedup(self):
        d = self.root_with([("[2025] A by @x", SPIKES_TEAM), ("[2025] A copy by @y", SPIKES_TEAM), ("Old team", SPIKES_TEAM.replace("Zapdos", "Raikou"))])
        teams = lab.load_teams(d)
        self.assertEqual(len(teams), 2)                      # the copy is the same team
        self.assertEqual(sorted(t.year for t in teams), [0, 2025])
        self.assertEqual(len(lab.modern(teams, 2022)), 1)

    def test_usage_from_replays(self):
        d = tempfile.mkdtemp()
        os.makedirs(os.path.join(d, "replays_pro"))
        log = "|switch|p1a: Skarm|Skarmory, F|100/100\n|switch|p2a: Tyranitar|Tyranitar, M|100/100\n|switch|p1a: Blissey|Blissey, F|100/100\n"
        for i in range(3):
            json.dump({"formatid": "gen3ou", "uploadtime": time.time(), "log": log}, open(os.path.join(d, "replays_pro", f"r{i}.json"), "w"))
        json.dump({"formatid": "gen3ou", "uploadtime": 10, "log": log.replace("Tyranitar", "Snorlax")}, open(os.path.join(d, "replays_pro", "old.json"), "w"))
        use, sides = lab.mine_usage(d, 2022, cache=False)
        self.assertEqual(sides, 6)
        self.assertAlmostEqual(use["skarmory"], 0.5)
        self.assertNotIn("snorlax", use)                     # uploaded before 2022

    def test_slot_swap_keeps_the_job(self):
        """A spiker replaces the spiker; a spinner is not taken away for a Pokemon that cannot spin."""
        host = parse_team(SPIKES_TEAM)
        forre = parse_team(mon("Forretress", ["Spikes", "Rapid Spin", "Hidden Power Bug", "Explosion"]))[0]
        best = lab.slot_scores(host, forre, self.dex)[0][1]
        self.assertIn(host[best].species, ("Skarmory", "Claydol"))
        hera = parse_team(mon("Heracross", ["Megahorn", "Brick Break", "Rock Slide", "Swords Dance"], "Choice Band"))[0]
        best = lab.slot_scores(host, hera, self.dex)[0][1]
        self.assertNotIn(host[best].species, ("Skarmory", "Claydol"))
        out = parse_team(lab.swap(SPIKES_TEAM, lab.format_team([hera]), best))
        self.assertEqual(out[best].species, "Heracross")
        self.assertEqual(len(out), 6)

    def test_diverse_picks(self):
        a = lab.TeamRec("a", SPIKES_TEAM, 2025)
        b = lab.TeamRec("b", SPIKES_TEAM.replace("Zapdos", "Raikou"), 2025)
        c = lab.TeamRec("c", "\n".join(mon(s, ["Tackle"]) for s in ("Gengar", "Starmie", "Metagross", "Salamence", "Jirachi", "Celebi")), 2025)
        got = lab.pick_diverse([a, b, c], 2, {"skarmory": 0.5})
        self.assertEqual({t.name for t in got}, {"a", "c"})   # b is nearly a copy of a

    def plan(self, games=2):
        teams = [(f"[2025] T{i}", SPIKES_TEAM.replace("Zapdos", z)) for i, z in enumerate(("Zapdos", "Raikou", "Jolteon", "Moltres", "Gengar", "Starmie"))]
        d = self.root_with(teams)
        os.makedirs(os.path.join(d, "data"))
        open(os.path.join(d, "data", "lab_sets.txt"), "w").write(mon("Forretress", ["Spikes", "Rapid Spin", "Hidden Power Bug", "Explosion"]))
        p = lab.make_plan(self.dex, "t", d, 2022, n_hosts=2, n_gauntlet=3, games=games, candidates=("Forretress",), auto=0)
        return p

    def test_plan_and_job_order(self):
        p = self.plan()
        self.assertEqual(len(p.hosts), 2)
        self.assertEqual(len(p.gauntlet), 3)
        self.assertTrue(p.variants)
        self.assertFalse({h["name"] for h in p.hosts} & {g["name"] for g in p.gauntlet})
        jobs = lab.jobs_left(p, [])
        self.assertEqual(len(jobs), p.total_games())
        # first pass: every variant pair once and every host pair twice, before any second pass
        first = jobs[:len(jobs) // 2]
        hosts = {h["id"] for h in p.hosts}
        for v in p.variants:
            self.assertEqual(sum(1 for t, g in first if t == v["id"]), len(p.gauntlet))
        self.assertEqual(sum(1 for t, g in first if t in hosts), 2 * len(hosts) * len(p.gauntlet))
        done = [{"persona": "labpilot", "team": t, "opp_team": g, "result": "win"} for t, g in jobs[:5]]
        self.assertEqual(len(lab.jobs_left(p, done)), len(jobs) - 5)

    def test_score_and_report(self):
        p = self.plan(games=4)
        done = []
        for t, g in lab.jobs_left(p, []):
            win = "+" in t                                                  # swapped teams always win, originals always lose
            done.append({"persona": "labpilot", "team": t, "opp_team": g, "result": "win" if win else "loss"})
        rows = lab.score(p, done)
        r = rows[0]
        self.assertGreater(r["delta"], 0.5)
        self.assertEqual(lab.verdict(r), "BETTER than what it replaced")
        text = lab.report(p, done)
        self.assertIn("Forretress", text)
        self.assertIn("Caveats", text)

    def test_sim_smoke(self):
        p = self.plan(games=1)
        d = tempfile.mkdtemp()
        n = lab.run_sim(p, d, self.dex, max_games=4, progress=None)
        self.assertEqual(n, 4)
        self.assertEqual(len(lab.load_results(d)), 4)


class FakeLive(unittest.TestCase):
    """run_live with poke-env replaced by fakes: every queued game is played once and logged with the right team names."""

    @unittest.skipUnless(os.path.exists(FULL_DEX), "needs data/dex.json")
    def test_run_live_plays_every_job(self):
        import sys
        import types
        from ou_builder import agents
        fake_pe = types.ModuleType("poke_env")
        fake_pe.AccountConfiguration = lambda name, pw: name
        sys.modules["poke_env"] = fake_pe
        log_holder = {}

        class FakeAgent:
            def __init__(self, ctx, log_path=None, label="", account_configuration=None, team=None, **kw):
                self.ctx, self.log_path, self.label, self.username = ctx, log_path, label, account_configuration
                self.team_name = ""
                log_holder[self.username] = self

            def update_team(self, t):
                self.team = t

            async def battle_against(self, other, n_battles=1):
                if self.log_path:
                    with open(self.log_path, "a") as fh:
                        fh.write(json.dumps({"persona": self.label, "team": self.team_name, "opp_team": other.team_name,
                                             "result": random.choice(["win", "loss"])}) + "\n")

        old = agents.player_class
        agents.player_class = lambda: FakeAgent
        try:
            dex = Dex.load(FULL_DEX)
            t = Lab()
            Lab.dex = dex
            p = Lab.plan(t, games=1)
            d = tempfile.mkdtemp()
            n = lab.run_live(p, d, dex, workers=3, progress=None)
            self.assertEqual(n, p.total_games())
            res = lab.load_results(d)
            self.assertEqual(len(res), p.total_games())
            self.assertEqual(lab.jobs_left(p, res), [])
            self.assertEqual(lab.run_live(p, d, dex, progress=None), 0)          # nothing left: resumes as done
        finally:
            agents.player_class = old
            del sys.modules["poke_env"]


if __name__ == "__main__":
    unittest.main()
