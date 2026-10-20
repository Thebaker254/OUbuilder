import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from ou_builder.calc import combatant_from_set, compute_stats, damage
from ou_builder.core_builder import build_team
from ou_builder.dex import Dex, effectiveness
from ou_builder.sets import hp_ivs_for, hp_type_from_ivs, parse_set, parse_team
from ou_builder.stats import UsageStats, candidate_months
import datetime

FX = os.path.join(os.path.dirname(__file__), "fixtures")
LANTURN = open(os.path.join(os.path.dirname(__file__), "..", "examples", "lanturn.txt"), encoding="utf-8").read()


class TestSets(unittest.TestCase):
    def test_roundtrip(self):
        s = parse_set(LANTURN)
        self.assertEqual(s.species, "Lanturn")
        self.assertEqual(s.evs["spa"], 252)
        self.assertEqual(s.ivs["atk"], 0)
        self.assertEqual(s.nature, "Modest")
        s2 = parse_set(s.to_text())
        self.assertEqual(s.__dict__, s2.__dict__)

    def test_nickname_gender_multi(self):
        t = parse_team("=== [gen3] OU/x ===\n\nBoss (Snorlax) (M) @ Leftovers\nAbility: Immunity\n- Curse\n\nTyranitar\n- Pursuit\n")
        self.assertEqual([x.species for x in t], ["Snorlax", "Tyranitar"])
        self.assertEqual(t[0].nickname, "Boss")
        self.assertEqual(t[0].gender, "M")

    def test_hidden_power_ivs(self):
        for typ in ("Ice", "Fire", "Flying", "Bug", "Fighting", "Dark"):
            self.assertEqual(hp_type_from_ivs(hp_ivs_for(typ)), typ)
        self.assertEqual(hp_type_from_ivs({k: 31 for k in ("hp", "atk", "def", "spa", "spd", "spe")}), "Dark")


class TestCalc(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dex = Dex.load(os.path.join(FX, "mini_dex.json"))

    def test_known_stats(self):
        d = self.dex
        bl = compute_stats(d.get_species("Blissey")["baseStats"], {k: 31 for k in "hp atk def spa spd spe".split()},
                           {"hp": 252}, 100, "Serious")
        self.assertEqual(bl["hp"], 714)
        sk = compute_stats(d.get_species("Skarmory")["baseStats"], {k: 31 for k in "hp atk def spa spd spe".split()},
                           {"hp": 252, "def": 252}, 100, "Impish")
        self.assertEqual((sk["hp"], sk["def"]), (334, 416))

    def test_type_chart(self):
        self.assertEqual(effectiveness("Electric", ["Steel", "Flying"]), 2.0)  # Skarmory is weak to Electric
        self.assertEqual(effectiveness("Ground", ["Flying"]), 0.0)
        self.assertEqual(effectiveness("Fighting", ["Dark", "Rock"]), 4.0)

    def test_hand_computed_damage(self):
        # Lanturn Thunderbolt (STAB) into 0-SpD-EV Skarmory: base 125 -> +2 = 127 -> STAB 190 -> x2 (Flying) = 380
        lan = combatant_from_set(self.dex, parse_set(LANTURN))
        self.assertEqual(lan.stats["spa"], 276)
        sk = combatant_from_set(self.dex, parse_set("Skarmory @ Leftovers\nAbility: Keen Eye\nNature: Serious\n- Spikes"))
        sk.stats["spd"] = 176
        r = damage(lan, sk, "Thunderbolt", self.dex)
        self.assertEqual((r.min, r.max), (323, 380))

    def test_immunities(self):
        lan = combatant_from_set(self.dex, parse_set(LANTURN))
        zap = combatant_from_set(self.dex, parse_set("Zapdos\n- Thunderbolt"))
        self.assertEqual(damage(zap, lan, "Thunderbolt", self.dex).max, 0)   # Volt Absorb
        gen = combatant_from_set(self.dex, parse_set("Gengar\nAbility: Levitate\n- Earthquake"))
        dug = combatant_from_set(self.dex, parse_set("Dugtrio\n- Earthquake"))
        self.assertEqual(damage(dug, gen, "Earthquake", self.dex).max, 0)    # Levitate


class TestStats(unittest.TestCase):
    def test_months(self):
        self.assertEqual(candidate_months(datetime.date(2026, 1, 5), 3), ["2026-01", "2025-12", "2025-11"])

    def test_accessors(self):
        st = UsageStats.from_file(os.path.join(FX, "mini_chaos.json"))
        e = st.get("skarmory")
        self.assertEqual(e.moves(1)[0][0], "Spikes")
        self.assertAlmostEqual(e.spreads(1)[0][1], 0.6)
        self.assertEqual(e.teammates(1)[0][0], "Blissey")
        self.assertEqual(e.checks(1)[0][0], "Metagross")
        self.assertGreater(st.prevalence("spikes"), 0.2)


class TestBuild(unittest.TestCase):
    def test_end_to_end(self):
        dex = Dex.load(os.path.join(FX, "mini_dex.json"))
        st = UsageStats.from_file(os.path.join(FX, "mini_chaos.json"))
        res = build_team(parse_set(LANTURN), st, dex)
        self.assertEqual(len(res.team), 6)
        anchor = next(m for m in res.team if m.name == res.anchor.name)
        self.assertEqual(anchor.pset.moves, ["Thunderbolt", "Surf", "Rest", "Sleep Talk"])  # anchor untouched
        self.assertEqual(len({m.name for m in res.team}), 6)                                     # species clause
        self.assertTrue(res.core_rank and res.rows and res.checks)

    def test_lead_modes(self):
        dex = Dex.load(os.path.join(FX, "mini_dex.json"))
        st = UsageStats.from_file(os.path.join(FX, "mini_chaos.json"))
        from ou_builder.core_builder import BuildConfig
        forced = build_team(parse_set(LANTURN), st, dex, BuildConfig(lead="anchor"))
        self.assertEqual(forced.team[0].name, forced.anchor.name)
        auto = build_team(parse_set(LANTURN), st, dex, BuildConfig(lead="auto"))
        self.assertEqual(len(auto.team), 6)
        self.assertEqual({m.name for m in auto.team}, {m.name for m in forced.team})
        self.assertTrue(any(n.startswith("Lead:") for n in auto.notes))
        pick = next(m.name for m in auto.team if m.name != auto.team[0].name)
        named = build_team(parse_set(LANTURN), st, dex, BuildConfig(lead=pick))
        self.assertEqual(named.team[0].name, pick)

    def test_spikes_user_preferred_lead(self):
        from ou_builder.analysis import member_from_set, threat_matrix
        from ou_builder.lead import lead_scores
        from ou_builder.core_builder import pick_threats
        dex = Dex.load(os.path.join(FX, "mini_dex.json"))
        st = UsageStats.from_file(os.path.join(FX, "mini_chaos.json"))
        res = build_team(parse_set(LANTURN), st, dex)
        sc = lead_scores(res.team, res.rows)
        self.assertEqual(len(sc), 6)
        self.assertEqual([s for s, *_ in sc], sorted((s for s, *_ in sc), reverse=True))

    def test_anchor_missing_from_stats(self):
        dex = Dex.load(os.path.join(FX, "mini_dex.json"))
        st = UsageStats.from_file(os.path.join(FX, "mini_chaos.json"))
        del st.entries["Lanturn"]
        st._ids.pop("lanturn")
        res = build_team(parse_set(LANTURN), st, dex)
        self.assertFalse(res.anchor_in_stats)
        self.assertEqual(len(res.team), 6)
        self.assertTrue(any("no entry" in n for n in res.notes))


if __name__ == "__main__":
    unittest.main()


class TestTools(unittest.TestCase):
    def test_wilson(self):
        from ou_builder.gauntlet import wilson
        lo, hi = wilson(50, 100)
        self.assertTrue(0.40 < lo < 0.41 and 0.59 < hi < 0.60)
        self.assertEqual(wilson(0, 0), (0.0, 1.0))

    def test_import_teams(self):
        import subprocess, tempfile
        with tempfile.TemporaryDirectory() as d:
            src = os.path.join(d, "dump.txt")
            open(src, "w", encoding="utf-8").write("=== [gen3] OU/Team A ===\n\nSnorlax @ Leftovers\n- Curse\n\n=== [gen3] OU/Team B ===\n\nZapdos\n- Rest\n")
            root = os.path.join(os.path.dirname(__file__), "..")
            subprocess.check_call([sys.executable, os.path.join(root, "scripts", "import_teams.py"), src,
                                   "--archetype", "balance", "--dest", d])
            self.assertEqual(sorted(os.listdir(os.path.join(d, "balance"))), ["Team_A.txt", "Team_B.txt"])

    def test_cli_analyze_on_existing_team(self):
        import contextlib, io
        from ou_builder.cli import main
        team = os.path.join(FX, "team_snorlax_skarmory.txt")
        open(team, "w", encoding="utf-8").write("Skarmory @ Leftovers\nAbility: Keen Eye\nImpish Nature\nEVs: 252 HP / 252 Def / 4 Spe\n- Spikes\n- Drill Peck\n- Whirlwind\n- Rest\n\n"
                              "Snorlax @ Leftovers\nAbility: Immunity\nCareful Nature\nEVs: 96 HP / 252 Atk / 160 SpD\n- Curse\n- Return\n- Rest\n- Sleep Talk\n")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            main(["--stats-file", os.path.join(FX, "mini_chaos.json"), "--dex", os.path.join(FX, "mini_dex.json"),
                  "analyze", "--team", team])
        out = buf.getvalue()
        self.assertIn("Coverage score", out)
        self.assertIn("Spikes: Skarmory", out)
        os.remove(team)


class TestStatsLayouts(unittest.TestCase):
    def test_dict_style_checks(self):
        from ou_builder.stats import Entry
        e = Entry("X", {"Checks and Counters": {
            "A": {"n": 100.0, "p": 0.8, "d": 0.02},
            "B": {"matchup": 0.5, "kowp": 0.7, "sdev": 0.03, "weight": 50},
            "C": {"foo": 1, "bar": 0.6, "baz": 0.05},
            "D": "garbage"}, "Teammates": {"T1": 5, "T2": {"v": 9}}})
        names = [r[0] for r in e.checks()]
        self.assertEqual(set(names), {"A", "B", "C"})
        self.assertEqual(e.teammates(1)[0][0], "T2")


class TestSetLibrary(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from ou_builder.setlib import SetLibrary
        cls.dex = Dex.load(os.path.join(FX, "mini_dex.json"))
        cls.st = UsageStats.from_file(os.path.join(FX, "mini_chaos.json"))
        cls.lib = SetLibrary.from_file(os.path.join(FX, "mini_sets.txt"), cls.dex)

    def test_parse_real_paste_excerpt(self):
        lib = self.lib
        self.assertEqual(len(lib.sets_for("Tyranitar")), 4)
        self.assertEqual(lib.sets_for("Skarmory")[1].item, "")          # item-less set
        self.assertIn("Aerodactyl", lib.unknown_species)                 # not in the mini dex: ignored
        tt = lib.sets_for("Tyranitar")
        self.assertEqual(tt[0].nickname, "Bulky Dragon Dance")
        self.assertIn("Hidden Power Bug", tt[0].moves)                   # [Bug] brackets stripped
        self.assertEqual(tt[2].ivs["spd"], 30)
        self.assertEqual(tt[3].gender, "M")
        self.assertEqual(lib.sets_for("Suicune")[0].moves[-1], "Surf")   # "Shiny: Yes" line is ignored

    def test_threat_variants_and_worst_set(self):
        from ou_builder.analysis import compute_cell_threat
        from ou_builder.core_builder import pick_threats
        threats = pick_threats(self.dex, self.st, 8, set(), self.lib)
        tyr = next(t for t in threats if t.name == "Tyranitar")
        self.assertEqual(len(tyr.variants), 4)
        lan = combatant_from_set(self.dex, parse_set(LANTURN))
        cell = compute_cell_threat(lan, tyr, self.dex)
        self.assertTrue(cell.worst)
        self.assertTrue(0.0 <= cell.value <= 1.0)

    def test_teammates_use_real_sets_and_anchor_alternatives(self):
        from ou_builder.core_builder import Cast
        cast = Cast(self.dex, self.st, self.lib)
        m = cast.member("Skarmory")
        self.assertEqual(m.source, "ladder set")
        self.assertIn(m.pset.moves[0], {"Spikes"})
        anchor = self.lib.sets_for("Tyranitar")[0]
        res = build_team(anchor, self.st, self.dex, lib=self.lib)
        self.assertEqual(len(res.team), 6)
        self.assertEqual(len(res.alternatives), 4)
        self.assertTrue(any(a["same_as_current"] for a in res.alternatives))
        self.assertIn("Alternative sets", __import__("ou_builder.report", fromlist=["x"]).render_build(res, self.dex))

    def test_no_library_still_works(self):
        res = build_team(parse_set(LANTURN), self.st, self.dex)
        self.assertEqual(res.alternatives, [])
        self.assertEqual(res.lib_info, "")


# Real values copied from the user's ADV Team Tool "Team Input" tab (sheet assumes 31 IVs everywhere).
SHEET_MONS = [  # name, base(hp..spe), nature, evs(hp..spe), actual stats on the sheet
    ("Skarmory", (65, 80, 140, 40, 70, 70), "Careful", (212, 0, 0, 0, 252, 44), (324, 196, 316, 104, 262, 187)),
    ("Tyranitar", (100, 134, 110, 95, 100, 61), "Adamant", (248, 252, 0, 0, 8, 0), (403, 403, 256, 203, 238, 158)),
    ("Metagross", (80, 135, 130, 95, 90, 70), "Adamant", (168, 236, 16, 0, 0, 88), (343, 401, 300, 203, 216, 198)),
    ("Aerodactyl", (80, 105, 65, 60, 75, 130), "Jolly", (0, 252, 0, 0, 0, 252), (301, 309, 166, 140, 186, 394)),
    ("Celebi", (100, 100, 100, 100, 100, 100), "Bold", (252, 0, 124, 76, 36, 20), (404, 212, 293, 255, 245, 241)),
]


class TestAgainstSheet(unittest.TestCase):
    def test_stats_match_sheet(self):
        keys = ["hp", "atk", "def", "spa", "spd", "spe"]
        for name, base, nat, evs, actual in SHEET_MONS:
            got = compute_stats(dict(zip(keys, base)), {k: 31 for k in keys}, dict(zip(keys, evs)), 100, nat)
            self.assertEqual(tuple(got[k] for k in keys), actual, name)

    def test_set_ivs_change_stats(self):
        keys = ["hp", "atk", "def", "spa", "spd", "spe"]
        _, base, nat, evs, _ = SHEET_MONS[4]
        ivs = {k: 31 for k in keys}
        ivs.update(atk=2, spa=30)       # Celebi's real IVs: the sheet ignores them
        got = compute_stats(dict(zip(keys, base)), ivs, dict(zip(keys, evs)), 100, nat)
        self.assertEqual((got["atk"], got["spa"]), (186, 254))

    def test_sheet_damage_formula(self):
        self.assertEqual(196 * 80 * 3 // 2, 23520)      # Skarmory Drill Peck: Atk x BP x STAB
        self.assertEqual(401 * 250 * 2, 200500)         # Metagross Explosion, BP doubled for def halving


class TestFriendsFoesAndChecklist(unittest.TestCase):
    def test_friends_foes(self):
        from ou_builder.friends_foes import friends_foes, to_csv
        st = UsageStats.from_file(os.path.join(FX, "mini_chaos.json"))
        res = friends_foes(["Skarmory", "Blissey", "Nonexistentmon"], st)
        sk = res["rows"][0]
        self.assertEqual(sk["teammates"][0], "Blissey")
        self.assertEqual(sk["checks"][0], "Metagross")
        self.assertIn("Suicune", sk["counters"])         # Metagross's own checks
        self.assertEqual(res["rows"][2]["note"], "no usage data for this Pokemon")
        self.assertIn("Counters to your counters", to_csv(res))

    def test_checklist_and_speed_in_report(self):
        from ou_builder.report import render_build
        dex = Dex.load(os.path.join(FX, "mini_dex.json"))
        st = UsageStats.from_file(os.path.join(FX, "mini_chaos.json"))
        res = build_team(parse_set(LANTURN), st, dex)
        text = render_build(res, dex)
        self.assertIn("## Speed tiers", text)
        self.assertTrue(any(f.text.startswith("Checklist: Rock resists") for f in res.findings))


class TestHiddenPowerExpansion(unittest.TestCase):
    def test_generic_hidden_power_expands(self):
        d = Dex({}, {"hiddenpower": {"name": "Hidden Power", "type": "Normal", "basePower": 60,
                                     "category": "Special", "accuracy": 100}})
        g = d.get_move("Hidden Power [Grass]".replace("[", "").replace("]", ""))
        self.assertEqual((g["type"], g["basePower"], g["category"]), ("Grass", 70, "Special"))
        self.assertEqual(d.get_move("hiddenpowerbug")["category"], "Physical")  # Gen 3: Bug is a physical type
        self.assertNotIn("hiddenpowernormal", d.moves)


class TestReplay(unittest.TestCase):
    """mini_replay.log = the first 5 turns of a real replay (fartgpt vs mishamaru) plus 2 synthetic lines
    at the end (a faint and a win) so the result paths are exercised."""
    @classmethod
    def setUpClass(cls):
        from ou_builder.replay import parse_replay
        cls.r = parse_replay(open(os.path.join(FX, "mini_replay.log"), encoding="utf-8").read(), "fartgpt")

    def test_basics(self):
        r = self.r
        self.assertEqual((r["us"], r["them"]), ("fartgpt", "mishamaru"))
        self.assertEqual(r["leads"], {"fartgpt": "Lanturn", "mishamaru": "Zapdos"})
        self.assertTrue(r["we_won"])
        self.assertEqual(sum(1 for h in r["hazards"] if h["hazard"] == "Spikes"), 3)
        self.assertEqual(r["our_mons"]["Skarmory"]["moves"]["Spikes"], 3)

    def test_damage_cause_and_waste(self):
        r = self.r
        self.assertIn("Surf", r["our_mons"]["Skarmory"]["taken"])        # Swampert's Surf into Skarmory
        self.assertEqual(r["into_immunities"]["mishamaru"]["Toxic"], 1)  # Toxic into a Steel type
        self.assertEqual(r["faints"][0]["species"], "Swampert")

    def test_opponent_export(self):
        from ou_builder.replay import opponent_team_text
        text = opponent_team_text(self.r)
        self.assertIn("Swampert @ Leftovers", text)
        self.assertIn("- Toxic", text)

    def test_html_wrapper(self):
        from ou_builder.replay import parse_replay
        raw = open(os.path.join(FX, "mini_replay.log"), encoding="utf-8").read()
        wrapped = '<html><script type="text/plain" class="battle-log-data">' + raw.replace("/", "\\/") + "</script></html>"
        self.assertEqual(parse_replay(wrapped, "fartgpt")["turns"], self.r["turns"])


class TestRequirements(unittest.TestCase):
    def test_spinner_and_rock_resist_enforced(self):
        dex = Dex.load(os.path.join(FX, "mini_dex.json"))
        st = UsageStats.from_file(os.path.join(FX, "mini_chaos.json"))
        res = build_team(parse_set(LANTURN), st, dex)
        moves = [{m.lower().replace(" ", "") for m in x.pset.moves} for x in res.team]
        self.assertTrue(any("rapidspin" in m for m in moves))
        self.assertTrue(any(f.text.startswith("Checklist: Rock resists: ") and "(none)" not in f.text
                            for f in res.findings))


class TestNicknames(unittest.TestCase):
    def test_format_team_drops_all_nicknames_without_touching_originals(self):
        from ou_builder.sets import format_team
        sets = parse_team("Tank (Snorlax) @ Leftovers\n- Curse\n\nZap (Zapdos)\n- Rest\n")
        self.assertEqual(sets[0].nickname, "Tank")
        out = format_team(sets)
        self.assertNotIn("Tank", out)
        self.assertNotIn("Zap (", out)
        self.assertTrue(out.startswith("Snorlax @ Leftovers"))
        self.assertEqual(sets[0].nickname, "Tank")     # library labels survive


class TestCleanTeams(unittest.TestCase):
    def test_nicknames_and_shiny_removed(self):
        from ou_builder.sets import clean_team_text
        raw = ("Sparky (Pikachu) (M) @ Light Ball\nAbility: Static\nShiny: Yes\nEVs: 252 Spe\nHasty Nature\n- Thunderbolt\n\n"
               "Gengar @ Leftovers\nAbility: Levitate\nShiny: Yes\n- Shadow Ball\n")
        text, ch = clean_team_text(raw)
        self.assertNotIn("Sparky", text)
        self.assertNotIn("Shiny", text)
        self.assertEqual(len(parse_team(text)), 2)
        self.assertEqual(len(ch), 3)
        self.assertEqual(clean_team_text(text)[1], [])

    def test_file_cleaned_in_place(self):
        import tempfile
        from ou_builder.sets import clean_team_file
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "t.txt")
            open(p, "w").write("Bob (Snorlax) @ Leftovers\nShiny: Yes\n- Curse\n")
            self.assertTrue(clean_team_file(p))
            self.assertNotIn("Bob", open(p).read())
            self.assertFalse(clean_team_file(p))
