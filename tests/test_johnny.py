import os, sys, random, unittest
sys.path.insert(0, os.path.dirname(__file__))
from test_brain import DEX, mon
from ou_builder import arena
from ou_builder.brain import PERSONAS, Situation, bot_name, decide
from ou_builder.predict import Memory

P = PERSONAS["officerjohnny_classic"]          # the rule-table version (johnny.py); v2 runs on the Claude engine (test_johnnybot.py)


def act(me, foe, bench=(), turn=1, mem=None, **kw):
    sit = Situation(me, foe, bench=list(bench), turn=turn, **kw)
    return decide(sit, DEX, P, random.Random(1), mem or Memory())


class Johnny(unittest.TestCase):
    def test_persona(self):
        self.assertEqual(bot_name("officerjohnny"), "BotOfficerJohnny")
        self.assertLessEqual(len(bot_name("officerjohnny")), 18)
        self.assertEqual(PERSONAS["officerjohnny"].script, "officerjohnny")
        self.assertEqual(P.avatar, "officer-gen2")
        self.assertEqual(P.script, "johnny")
        self.assertEqual(P.team_cycle, "officerjohnny")

    def test_teams_cycle(self):
        teams = arena.cycle_teams(P)
        self.assertGreaterEqual(len(teams), 1)                 # one team now (the ABR one); more files in the folder would be cycled
        for _, text in teams:
            for sp in ("Arcanine", "Breloom", "Registeel", "Tyranitar", "Forretress"):
                self.assertIn(sp, text)

        class Ctx:
            persona = P
            def set_team(self, t): pass

        class Ag:
            username = "BotOfficerJohnny"; ctx = Ctx(); team_name = ""
            def update_team(self, t): pass
        ag = Ag()
        names = []
        for _ in range(len(teams) + 1):
            arena._rotate(ag, [("x", "X")], 0, 0)
            names.append(ag.team_name)
        self.assertEqual(len(set(names)), len(teams))
        self.assertEqual(names[0], names[-1])

    def test_arcanine_thieves_turn_one(self):
        me = mon("Arcanine", ["Thief", "Extreme Speed", "Flamethrower", "Hidden Power Ice"])
        a = act(me, mon("Skarmory", ["Drill Peck"]))
        self.assertEqual(a.name, "Thief")

    def test_extreme_speed_vs_dugtrio(self):
        me = mon("Arcanine", ["Thief", "Extreme Speed", "Flamethrower", "Hidden Power Ice"])
        a = act(me, mon("Dugtrio", ["Earthquake"], hp=0.2), turn=4, mem=Memory())
        self.assertEqual(a.name, "Extreme Speed")

    def test_breloom_sub_spore_punch(self):
        mv = ["Substitute", "Spore", "Focus Punch", "Mach Punch"]
        foe = mon("Blissey", ["Seismic Toss"])
        self.assertEqual(act(mon("Breloom", mv), foe, turn=3).name, "Substitute")
        self.assertEqual(act(mon("Breloom", mv, substitute=True), foe, turn=4).name, "Spore")
        self.assertEqual(act(mon("Breloom", mv, substitute=True), mon("Blissey", ["Seismic Toss"], status="slp"), turn=5).name, "Focus Punch")

    def test_forretress_spikes_then_spin(self):
        mv = ["Spikes", "Rapid Spin", "Explosion", "Hidden Power Fire"]
        foe = mon("Snorlax", ["Return"])
        a = act(mon("Forretress", mv), foe, foe_bench_alive=5)
        self.assertEqual(a.name, "Spikes")
        a = act(mon("Forretress", mv), foe, foe_bench_alive=5, my_spikes=1, foe_spikes=3)
        self.assertEqual(a.name, "Rapid Spin")

    def test_registeel_twave_then_toss(self):
        mv = ["Seismic Toss", "Thunder Wave", "Explosion", "Hidden Power Grass"]
        self.assertEqual(act(mon("Registeel", mv), mon("Salamence", ["Dragon Claw"], hp=0.9)).name, "Thunder Wave")
        self.assertEqual(act(mon("Registeel", mv), mon("Salamence", ["Dragon Claw"], status="par")).name in ("Seismic Toss", "Explosion"), True)

    def test_forced_switch_follows_plan(self):
        from ou_builder.brain import pick_forced_switch
        dead = mon("Arcanine", ["Thief"], hp=0.0)
        bench = [mon("Registeel", ["Seismic Toss"]), mon("Breloom", ["Spore"])]
        r = pick_forced_switch(Situation(dead, mon("Swampert", ["Earthquake"]), bench=bench), DEX, P, random.Random(1))
        self.assertEqual(r, "Registeel")

    def test_never_crashes_on_odd_positions(self):
        for sp in ("Arcanine", "Breloom", "Registeel", "Tyranitar", "Flygon", "Forretress", "Charizard", "Dugtrio"):
            me = mon(sp, ["Protect", "Toxic"])
            self.assertIsNotNone(act(me, mon("Gengar", ["Thunderbolt"]), turn=7))

    def test_does_not_leave_on_a_guessed_move(self):
        # the foe's Earthquake is only a guess (nothing revealed): Arcanine must stay and attack, not bounce out every turn
        me = mon("Arcanine", ["Thief", "Extreme Speed", "Flamethrower", "Hidden Power Ice"])
        bench = [mon("Breloom", ["Spore"]), mon("Registeel", ["Seismic Toss"])]
        a = act(me, mon("Swampert", ["Earthquake", "Surf"]), bench=bench, turn=4)
        self.assertEqual(a.kind, "move")

    def test_leaves_on_a_revealed_water_move(self):
        me = mon("Arcanine", ["Thief", "Extreme Speed", "Flamethrower", "Hidden Power Ice"])
        bench = [mon("Breloom", ["Spore"]), mon("Registeel", ["Seismic Toss"])]
        a = act(me, mon("Suicune", ["Surf"]), bench=bench, turn=4, foe_used=("surf",))
        self.assertEqual((a.kind, a.name), ("switch", "Registeel"))

    def test_no_second_voluntary_switch_right_after_one(self):
        me = mon("Arcanine", ["Thief", "Extreme Speed", "Flamethrower", "Hidden Power Ice"])
        bench = [mon("Breloom", ["Spore"]), mon("Registeel", ["Seismic Toss"])]
        mem = Memory()
        a = act(me, mon("Suicune", ["Surf"]), bench=bench, turn=4, foe_used=("surf",), mem=mem)
        self.assertEqual(a.kind, "switch")
        b = act(me, mon("Suicune", ["Surf"]), bench=bench, turn=5, foe_used=("surf",), mem=mem)
        self.assertEqual(b.kind, "move")

    def test_no_spore_into_sleep_clause(self):
        mv = ["Substitute", "Spore", "Focus Punch", "Mach Punch"]
        me = mon("Breloom", mv, substitute=True)
        foe = mon("Swampert", ["Surf"])
        sleeper = mon("Milotic", ["Surf"], status="slp")
        a = act(me, foe, turn=9, foe_bench=[sleeper], foe_bench_alive=2)
        self.assertNotEqual(a.name, "Spore")

    def test_loop_cap_keeps_the_script_in_charge(self):
        # third voluntary switch in a row must not fall through to the ordinary brain (which clicks Focus Punch without a Substitute)
        mv = ["Substitute", "Spore", "Focus Punch", "Mach Punch"]
        mem = Memory()
        from ou_builder import johnny
        johnny.state(mem)["sw_run"] = 9          # so many switches in a row that another is (almost) out of the question
        me = mon("Breloom", mv)
        foe = mon("Suicune", ["Surf", "Ice Beam"])
        a = act(me, foe, bench=[mon("Tyranitar", ["Pursuit"])], turn=6, mem=mem, foe_used=("icebeam",))
        self.assertEqual(a.kind, "move")
        self.assertNotEqual(a.name, "Focus Punch")

    def test_fallback_never_clicks_focus_punch_without_substitute(self):
        from ou_builder import johnny
        me = mon("Breloom", ["Substitute", "Spore", "Focus Punch", "Mach Punch"])
        sit = Situation(me, mon("Suicune", ["Surf"]))
        self.assertNotIn("Focus Punch", johnny.sanitize(sit, DEX).me.usable_moves)

    def test_breloom_is_not_sent_into_ice_beam_users(self):
        me = mon("Arcanine", ["Thief", "Extreme Speed", "Flamethrower", "Hidden Power Ice"])
        bench = [mon("Breloom", ["Spore"]), mon("Registeel", ["Seismic Toss"])]
        a = act(me, mon("Suicune", ["Surf"]), bench=bench, turn=4, foe_used=("surf",))
        self.assertNotEqual(a.name, "Breloom")

    def test_in_agent_lists(self):
        from ou_builder import cli
        page = open(os.path.join(os.path.dirname(cli.__file__), "web", "index.html"), encoding="utf-8").read()
        self.assertIn('"officerjohnny"', page)
        self.assertIn("officerjohnny", open(cli.__file__, encoding="utf-8").read())


if __name__ == "__main__":
    unittest.main()


class TheTeamFile(unittest.TestCase):
    def test_officerjohnny_plays_exactly_the_abr_team(self):
        from ou_builder import arena
        from ou_builder.sets import parse_team
        teams = arena.cycle_teams(PERSONAS["officerjohnny"])
        self.assertEqual(len(teams), 1)
        sets = parse_team(teams[0][1])
        self.assertEqual([s.species for s in sets], ["Arcanine", "Breloom", "Registeel", "Tyranitar", "Flygon", "Forretress"])
