import asyncio
import os
import random
import sys
import unittest
from types import SimpleNamespace as NS

sys.path.insert(0, os.path.dirname(__file__))
from ou_builder import arena, avatars, botevo
from ou_builder.brain import PERSONAS
from test_liveevo import Env


class TestNick(unittest.TestCase):
    def test_first_word_only(self):
        self.assertEqual(avatars.ev_nick("blue-gen3two"), "EvBlue")
        self.assertEqual(avatars.ev_nick("acetrainer-gen2"), "EvAcetrainer")
        self.assertEqual(avatars.ev_nick("chuck"), "EvChuck")

    def test_fits_showdown_limit(self):
        self.assertLessEqual(len("Bot" + avatars.ev_nick("averyveryverylongtrainername-x")), 18)

    def test_pick_avoids_used(self):
        ids = ["blue-gen3two", "blue-gen1", "red", "chuck"]
        for seed in range(20):
            av, nk = avatars.pick_birth({"red"}, {"EvBlue"}, random.Random(seed), ids)
            self.assertIn(av, ("chuck",))           # red worn, EvBlue taken by both blue ids
            self.assertEqual(nk, "EvChuck")

    def test_numbered_when_exhausted(self):
        av, nk = avatars.pick_birth({"red"}, {"EvRed"}, random.Random(1), ["red"])
        self.assertEqual((av, nk), ("red", "EvRed2"))


class TestBirth(unittest.TestCase):
    def test_newborn_has_avatar_and_nick(self):
        e = Env()
        name = e.live._bot_child("greedy", {}, "t", [], clone=False)
        self.assertTrue(name)
        info = e.live.bots["active"][name]
        self.assertTrue(info["avatar"])
        self.assertEqual(name, "greedy00")
        self.assertEqual(info["nick"], "Greedy00")
        p = PERSONAS[name]
        self.assertEqual((p.avatar, p.nick), (info["avatar"], info["nick"]))
        from ou_builder.brain import bot_name
        self.assertEqual(bot_name(name), "Bot" + info["nick"])
        self.assertFalse(avatars.is_evolved(NS(ctx=NS(persona=p))))     # it needs no 50-game wait

    def test_unique_nicks(self):
        e = Env(bot_pop=8)
        nicks = []
        for _ in range(5):
            n = e.live._bot_child("greedy", {}, "t", [], clone=False)
            if n:
                nicks.append(e.live.bots["active"][n]["nick"])
        self.assertEqual(len(nicks), len(set(nicks)))


def ag(name, persona, retired=False, in_game=False):
    return NS(username=name, retired=retired, ctx=NS(persona=NS(name=persona)),
              battles={1: NS(finished=not in_game)} if in_game else {})


class TestPresetGate(unittest.TestCase):
    def test_is_preset(self):
        self.assertTrue(arena.is_preset(ag("BotGary", "gary")))
        self.assertFalse(arena.is_preset(ag("BotEvBlue", "ev3x1")))

    def test_no_gate_without_evolution_or_ev_bots(self):
        a = ag("BotGary", "gary")
        self.assertFalse(asyncio.run(arena._preset_turn(a, NS(ctl=None, preset_lock=None), None)))
        sh = NS(ctl=NS(all_agents=[a, ag("BotNoland", "noland")]), preset_lock=None, round_over=False)
        self.assertFalse(asyncio.run(arena._preset_turn(a, sh, None)))

    def test_ev_bots_never_wait(self):
        ev = ag("BotEvBlue", "ev3x1")
        sh = NS(ctl=NS(all_agents=[ev]), preset_lock=None, round_over=False)
        self.assertFalse(asyncio.run(arena._preset_turn(ev, sh, None)))

    def test_one_preset_searches_at_a_time(self):
        async def go():
            g, n, ev = ag("BotGary", "gary"), ag("BotNoland", "noland"), ag("BotEvBlue", "ev3x1")
            sh = NS(ctl=NS(all_agents=[g, n, ev]), preset_lock=None, round_over=False)
            self.assertTrue(await arena._preset_turn(g, sh, None, poll=0.05))
            t = asyncio.ensure_future(arena._preset_turn(n, sh, None, poll=0.05))
            await asyncio.sleep(0.2)
            self.assertFalse(t.done())               # Noland waits while Gary searches
            sh.preset_lock.release()
            self.assertTrue(await asyncio.wait_for(t, 2))
        asyncio.run(go())


if __name__ == "__main__":
    unittest.main()


class TestStickyTeam(unittest.TestCase):
    """Sticky teams are an option now ("Child bots keep one team" / evolve --sticky-teams); these tests run with it on."""

    def setUp(self):
        from ou_builder import botevo
        self._old = botevo.STICKY
        botevo.STICKY = True

    def tearDown(self):
        from ou_builder import botevo
        botevo.STICKY = self._old

    def test_newborn_picks_one_team(self):
        e = Env(bot_pop=6)
        n = e.live._bot_child("greedy", {}, "t", [], clone=False)
        info = e.live.bots["active"][n]
        self.assertTrue(info["sticky"])
        self.assertIn(info["team"], e.names)
        p = PERSONAS[n]
        self.assertTrue(p.sticky)
        self.assertEqual(p.team_pick, info["team"])

    def test_older_bots_not_sticky(self):
        e = Env()
        for info in e.live.bots["active"].values():
            self.assertFalse(info.get("sticky", False))
            self.assertFalse(botevo.make_persona("ev1x1", dict(info)).sticky)

    def test_teams_spread_among_newborns(self):
        e = Env(bot_pop=6)
        picks = [e.live.bots["active"][e.live._bot_child("greedy", {}, "t", [], clone=False)]["team"] for _ in range(3)]
        self.assertEqual(len(set(picks)), len(picks))

    def _agent(self, e, n):
        class A:
            username = label = n
            retired = False
            def update_team(s, t): s.t = t
        a = A()
        a.ctx = NS(persona=PERSONAS[n], set_team=lambda t: None)
        a.team_name = ""
        return a

    def test_rotation_keeps_the_team(self):
        e = Env(bot_pop=6)
        n = e.live._bot_child("greedy", {}, "t", [], clone=False)
        a = self._agent(e, n)
        want = e.live.bots["active"][n]["team"]
        for step in range(5):
            arena._rotate(a, e.pool, step, 0)
            self.assertEqual(a.team_name, want)
            arena._rotate_least(a, e.pool)
            self.assertEqual(a.team_name, want)

    def test_culled_team_is_replaced_and_kept(self):
        e = Env(bot_pop=6)
        n = e.live._bot_child("greedy", {}, "t", [], clone=False)
        a = self._agent(e, n)
        a.ctl = NS(live=e.live)
        gone = e.live.bots["active"][n]["team"]
        e.pool[:] = [p for p in e.pool if p[0] != gone]
        arena._rotate(a, e.pool, 0, 0)
        new = a.team_name
        self.assertNotEqual(new, gone)
        self.assertEqual(e.live.bots["active"][n]["team"], new)
        arena._rotate(a, e.pool, 3, 0)
        self.assertEqual(a.team_name, new)
