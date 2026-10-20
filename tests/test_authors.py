import asyncio
import os
import random
import sys
import tempfile
import unittest
from dataclasses import replace
from types import SimpleNamespace

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from ou_builder import arena as ar
from ou_builder.agents import _same_team
from ou_builder.avatars import AvatarBook, apply_avatar
from ou_builder.brain import PERSONAS, bot_name
from ou_builder.teamdump import (build_dump, credited, owners_of, pick_from_dump, roster_for, source_of, split_dump,
                                 split_title)

ROOT = os.path.join(os.path.dirname(__file__), "..")
AUTHORS = {"abr": "blue", "made0fmoss": "pryce-gen2", "mayo": "idol", "mcmeghan": "bruno-gen3", "mielke": "koga-gen3",
           "miscauthors": "bill-gen3", "zinc": "bea", "johnald": "bugcatcher-gen3rs", "mdragon": "pokemaniac-gen3rs",
           "spreek": "hiker-gen3", "samples": "acetrainer-gen3rs,acetrainerf-gen3rs"}
KNOWN = {PERSONAS[n].author.lower() for n in AUTHORS}


def team(tag=""):
    return "\n\n".join(f"{s}{tag} @ Leftovers\nAbility: X\n- Tackle\n- Surf" for s in
                       ["Skarmory", "Blissey", "Zapdos", "Suicune", "Tyranitar", "Starmie"])


class TestPersonas(unittest.TestCase):
    def test_eleven_author_bots_with_their_avatars(self):
        for n, av in AUTHORS.items():
            p = PERSONAS[n]
            self.assertEqual(p.avatar, av, n)
            self.assertTrue(p.author, n)
            self.assertFalse(p.fixed_team or p.rare_team or p.fav, n)

    def test_abr_has_the_stall_weights(self):
        a, s = PERSONAS["abr"], PERSONAS["stall"]
        for f in ("mixup", "attack_bias", "status_bias", "switch_bias", "boom_bias", "recover_below", "noise", "explore", "predict"):
            self.assertEqual(getattr(a, f), getattr(s, f), f)

    def test_padelicoth_is_gone(self):
        self.assertNotIn("padelicoth", PERSONAS)
        self.assertFalse(os.path.exists(os.path.join(ROOT, "examples", "padelicoth_team.txt")))

    def test_names(self):
        self.assertEqual(bot_name("abr"), "BotABR")
        self.assertEqual(bot_name("mcmeghan"), "BotMcMeghan")
        self.assertEqual(bot_name("greedy"), "BotGreedy")
        self.assertEqual(bot_name("noland"), "BotNoland")


class TestOwnership(unittest.TestCase):
    def test_credit_in_title(self):
        self.assertEqual(credited("Monoblissey skarmmag by ABR", KNOWN), {"abr"})
        self.assertEqual(credited("Forretress Gengar Dug – by M Dragon", KNOWN), {"mdragon"})
        self.assertEqual(credited("4 bands by Mdragon", KNOWN), {"mdragon"})
        self.assertEqual(credited("[2025] SPL XVI W7 vs @McMeghan (L) by @mielke", KNOWN), {"mielke"})
        self.assertEqual(credited("Starmie TSS by UD edited by vapicuno", KNOWN), set())
        self.assertEqual(credited("El clásico (concept by Hclat)", KNOWN), set())

    def test_sources_and_tags(self):
        n = "Vir5in by @ABR {src: miscAuthors, Samples}"
        self.assertEqual(split_title(n), ("Vir5in by @ABR", ["miscAuthors", "Samples"]))
        self.assertEqual(owners_of(n, KNOWN), {"abr", "miscauthors", "samples"})
        self.assertEqual(source_of(n), "miscauthors")
        self.assertEqual(source_of("Old title by @M Dragon"), "mdragon")        # a dump made before the tags existed

    def test_real_dump_gives_every_author_teams(self):
        t = split_dump(open(os.path.join(ROOT, "examples", "teamdump.txt"), encoding="utf-8").read())
        sizes = {n: len(roster_for(PERSONAS[n].author, t, KNOWN)) for n in AUTHORS}
        for n, k in sizes.items():
            self.assertGreaterEqual(k, 2, n)
        abr = [x for x, _ in roster_for("ABR", t, KNOWN)]
        self.assertTrue(any("Monoblissey" in x for x in abr), abr)               # ABR's team that sits in the Samples dump
        md = [x for x, _ in roster_for("MDragon", t, KNOWN)]
        self.assertTrue(any("4 bands" in x for x in md) and any("Forretress Gengar Dug" in x for x in md), md)
        self.assertTrue(any("Sample" not in x for x in abr))
        # a team of one author never shows up in another's list unless credited
        ms = {x for x, _ in roster_for("mielke", t, KNOWN)}
        self.assertFalse(ms & {x for x, _ in roster_for("zinc", t, KNOWN)})

    def test_draw_counts_misc_authors_as_one_author(self):
        dump = "".join(f"=== [gen3ou] M{i} by @person{i} {{src: miscAuthors}} ===\n\n{team(str(i))}\n\n" for i in range(5))
        dump += f"=== [gen3ou] Big by @big {{src: big}} ===\n\n{team('x')}\n\n"
        t = split_dump(dump)
        c = 0
        for seed in range(200):
            got = pick_from_dump(t, 1, {}, set(), set(), lambda x: x, random.Random(seed))
            c += got[0][0].startswith("M")
        self.assertTrue(70 < c < 130, c)                                       # about half, not 5 of 6


class TestBuild(unittest.TestCase):
    def test_merge_tags_prefix_and_samples_format(self):
        with tempfile.TemporaryDirectory() as d:
            open(os.path.join(d, "aaaa1111-ABR.txt"), "w").write(f"=== [gen3ou] ABR/Same by @ABR ===\n\n{team()}\n\n=== [gen3ou] Only ABR ===\n\n{team('q')}\n")
            open(os.path.join(d, "Samples.txt"), "w").write(
                f"=== [gen9] Sample Teams/Same ===\n\n{team()}\n\n=== [gen9] Sample Teams/Only Sample ===\n\n{team('z')}\n")
            r = build_dump([os.path.join(d, "aaaa1111-ABR.txt"), os.path.join(d, "Samples.txt")], None, os.path.join(d, "o.txt"))
            self.assertEqual((r["kept"], r["duplicates"]), (3, 1))
            t = split_dump(open(os.path.join(d, "o.txt")).read())
            names = {split_title(n)[0]: split_title(n)[1] for n, _ in t}
            self.assertEqual(names["Same by @ABR"], ["ABR", "Samples"])
            self.assertEqual(names["Only ABR"], ["ABR"])
            self.assertEqual(names["Only Sample"], ["Samples"])               # folder prefix removed, gen9 tag ignored


class TestArenaRosters(unittest.TestCase):
    def setUp(self):
        ar.ROSTERS.clear()
        ar.TEAM_PLAYED.clear()
        self.t = split_dump(open(os.path.join(ROOT, "examples", "teamdump.txt"), encoding="utf-8").read())
        for n in AUTHORS:
            from ou_builder.teamdump import roster_for as rf
            ar.ROSTERS[PERSONAS[n].author.lower()] = rf(PERSONAS[n].author, self.t, KNOWN)

    def test_bot_only_gets_its_own_teams_and_rotates(self):
        p = PERSONAS["mielke"]
        own = {n for n, _ in ar.roster(p)}
        seen = set()
        for _ in range(len(own)):
            name, text = ar.roster_team(p, random.Random(0))
            self.assertIn(name, own)
            seen.add(name)
            ar.TEAM_PLAYED[name] += 1
        self.assertEqual(seen, own)                                           # least-played first: every team before any repeat

    def test_rotation_after_a_game_uses_the_roster(self):
        p = PERSONAS["zinc"]
        calls = []
        ag = SimpleNamespace(ctx=SimpleNamespace(persona=p, set_team=lambda tx: calls.append(tx)), team_name="",
                             update_team=lambda tx: None)
        ar._rotate_least(ag, [("pool-team", team())])
        self.assertIn(ag.team_name, {n for n, _ in ar.roster(p)})
        ar._rotate(ag, [("pool-team", team())], 1, 0)
        self.assertIn(ag.team_name, {n for n, _ in ar.roster(p)})

    def test_avoids_a_team_another_bot_is_playing(self):
        p = PERSONAS["abr"]
        names = [n for n, _ in ar.roster(p)]
        avoid = set(names[:-1])
        self.assertEqual(ar.roster_team(p, random.Random(1), avoid)[0], names[-1])


class TestAvatarChoice(unittest.TestCase):
    def _run(self, persona, remembered=None):
        sent = []

        async def go():
            loop = asyncio.get_running_loop()
            agent = SimpleNamespace(username="BotSamples", avatar_seen=None, ctx=SimpleNamespace(persona=persona))

            async def send_message(m):
                sent.append(m)
                agent.avatar_seen = m.split()[-1]
            agent.ps_client = SimpleNamespace(loop=loop, send_message=send_message)
            book = AvatarBook(os.path.join(tempfile.mkdtemp(), "av.json"))
            if remembered:
                book.set("BotSamples", remembered)
            got = await apply_avatar(agent, book, ["x"], random.Random(3), wait=1.0, say=lambda *a: None)
            return got, book
        return asyncio.run(go()), sent

    def test_picks_one_of_the_two_and_keeps_it(self):
        (got, book), sent = self._run(PERSONAS["samples"])
        self.assertIn(got, ("acetrainer-gen3rs", "acetrainerf-gen3rs"))
        self.assertEqual(book.get("BotSamples"), got)
        (got2, _), sent2 = self._run(PERSONAS["samples"], remembered="acetrainerf-gen3rs")
        self.assertEqual(got2, "acetrainerf-gen3rs")                         # the remembered one stays
        (got3, _), _ = self._run(PERSONAS["samples"], remembered="erika-gen2")
        self.assertIn(got3, ("acetrainer-gen3rs", "acetrainerf-gen3rs"))     # an old random one is replaced


class TestMirrorByTeam(unittest.TestCase):
    def test_same_team_under_two_names(self):
        a = SimpleNamespace(ctx=SimpleNamespace(set_moves={"skarmory": ["spikes", "roar"], "blissey": ["softboiled"]}))
        b = SimpleNamespace(ctx=SimpleNamespace(set_moves={"blissey": ["softboiled"], "skarmory": ["roar", "spikes"]}))
        c = SimpleNamespace(ctx=SimpleNamespace(set_moves={"blissey": ["softboiled", "toxic"]}))
        self.assertTrue(_same_team(a, b))
        self.assertFalse(_same_team(a, c))
        self.assertFalse(_same_team(a, None))


if __name__ == "__main__":
    unittest.main()


class TestAvatarRules(unittest.TestCase):
    def _agent(self, name, persona, loop, sent):
        agent = SimpleNamespace(username=name, avatar_seen=None, ctx=SimpleNamespace(persona=persona))

        async def send_message(m):
            sent.append(m)
            agent.avatar_seen = m.split()[-1]
        agent.ps_client = SimpleNamespace(loop=loop, send_message=send_message)
        return agent

    def test_samples_alternates(self):
        from ou_builder.avatars import swap_avatar

        async def go():
            sent = []
            ag = self._agent("BotSamples", PERSONAS["samples"], asyncio.get_running_loop(), sent)
            book = AvatarBook(os.path.join(tempfile.mkdtemp(), "av.json"))
            book.set("BotSamples", "acetrainer-gen3rs")
            ag.avatar_seen = "acetrainer-gen3rs"
            a = await swap_avatar(ag, book, wait=1.0)
            b = await swap_avatar(ag, book, wait=1.0)
            return a, b, book.get("BotSamples")
        a, b, saved = asyncio.run(go())
        self.assertEqual((a, b), ("acetrainerf-gen3rs", "acetrainer-gen3rs"))
        self.assertEqual(saved, "acetrainer-gen3rs")

    def test_evolved_bot_earns_avatar_at_50_games(self):
        from ou_builder.brain import Persona

        async def go():
            sent = []
            path = os.path.join(tempfile.mkdtemp(), "av.json")
            ag = self._agent("Botev3x1", Persona("ev3x1"), asyncio.get_running_loop(), sent)
            book = AvatarBook(path)
            r0 = await apply_avatar(ag, book, ["erika-gen2"], random.Random(1), wait=1.0, say=lambda *a: None, games=49)
            r1 = await apply_avatar(ag, book, ["erika-gen2"], random.Random(1), wait=1.0, say=lambda *a: None, games=50)
            again = await apply_avatar(ag, AvatarBook(path), ["erika-gen2"], random.Random(9), wait=1.0, say=lambda *a: None, games=0)
            return r0, r1, again, sent
        r0, r1, again, sent = asyncio.run(go())
        self.assertIsNone(r0)
        self.assertEqual(r1, "erika-gen2")
        self.assertEqual(again, "erika-gen2")          # kept after a restart, whatever its game count says
