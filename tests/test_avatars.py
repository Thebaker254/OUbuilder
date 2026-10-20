import asyncio
import os
import random
import tempfile
import threading
import unittest

from ou_builder import avatars as av


class FakeClient:
    """Answers /avatar like a server: accepts only ids in `ok`, by setting agent.avatar_seen."""

    def __init__(self, agent_ref, ok):
        self.loop = asyncio.new_event_loop()
        threading.Thread(target=self.loop.run_forever, daemon=True).start()
        self.agent_ref, self.ok, self.sent = agent_ref, ok, []

    async def send_message(self, msg, room=""):
        self.sent.append(msg)
        a = msg.split(" ", 1)[1]
        if a in self.ok:
            self.agent_ref[0].avatar_seen = a


class FakeAgent:
    def __init__(self, name, ok):
        self.username, self.avatar_seen = name, None
        self.ps_client = FakeClient([self], ok)


class TestAvatars(unittest.TestCase):
    def test_parse_updateuser(self):
        msg = "|updateuser| BotAggro|1|Erika-Gen2|{}\n|other"
        self.assertEqual(av.parse_updateuser(msg, "BotAggro"), "erika-gen2")
        self.assertIsNone(av.parse_updateuser(msg, "BotOther"))

    def test_ids_from_server_source(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "server", "chat-plugins"))
            open(os.path.join(d, "server", "chat-plugins", "avatars.ts"), "w").write(
                "const OFFICIAL_AVATARS = new Set([\n 'aaron', 'erika-gen2',\n 'lance',\n]);\n"
                "const OFFICIAL_AVATARS_KYLE = new Set(['kyle-a']);\n")
            self.assertEqual(av.avatar_ids(d), ["aaron", "erika-gen2", "kyle-a", "lance"])

    def test_builtin_fallback_when_nothing_found(self):
        self.assertIn("erika-gen2", av.avatar_ids("/nonexistent"))

    def test_pick_is_confirmed_saved_and_reused(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "avatars.json")
            ids = ["a", "b", "c", "d"]
            ag = FakeAgent("BotX", {"a", "b", "c", "d"})
            got = asyncio.run(av.apply_avatar(ag, av.AvatarBook(path), ids, random.Random(1), say=lambda *_: None))
            self.assertIn(got, ids)
            # next login (a new process): same avatar, even with a different random seed
            ag2 = FakeAgent("BotX", {"a", "b", "c", "d"})
            got2 = asyncio.run(av.apply_avatar(ag2, av.AvatarBook(path), ids, random.Random(99), say=lambda *_: None))
            self.assertEqual(got, got2)
            self.assertEqual(ag2.ps_client.sent, [f"/avatar {got}"])

    def test_refused_avatar_is_skipped_and_never_saved(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "avatars.json")
            ag = FakeAgent("BotY", {"good"})
            got = asyncio.run(av.apply_avatar(ag, av.AvatarBook(path), ["bad1", "bad2", "good"], random.Random(3), tries=3, wait=0.5,
                                              say=lambda *_: None))
            self.assertEqual(got, "good")
            self.assertEqual(av.AvatarBook(path).get("BotY"), "good")
            ag2 = FakeAgent("BotZ", set())
            self.assertIsNone(asyncio.run(av.apply_avatar(ag2, av.AvatarBook(path), ["bad1"], wait=0.5, say=lambda *_: None)))
            self.assertIsNone(av.AvatarBook(path).get("BotZ"))

    def test_bots_get_different_avatars(self):
        with tempfile.TemporaryDirectory() as d:
            book = av.AvatarBook(os.path.join(d, "a.json"))
            ids = [f"id{i}" for i in range(10)]
            got = [asyncio.run(av.apply_avatar(FakeAgent(f"Bot{i}", set(ids)), book, ids, random.Random(i), say=lambda *_: None))
                   for i in range(6)]
            self.assertEqual(len(set(got)), 6)


class TestAvatarPm(unittest.TestCase):
    def test_server_pm_confirms_avatar(self):
        msg = ('|pm| BotGreedy|~|/raw <img src="https://play.pokemonshowdown.com/sprites/trainers/chuck.png" alt="chuck" '
               'width="80" height="80" class="pixelated" />')
        self.assertEqual(av.parse_avatar_pm(msg), "chuck")
        self.assertIsNone(av.parse_avatar_pm("|pm| BotGreedy|~|/raw (Artist: <a href=\"x\">Brumirage</a>)"))
        self.assertIsNone(av.parse_avatar_pm("|updateuser| Bot|1|chuck|{}"))

    def test_setup_runs_bots_at_the_same_time(self):
        import time
        with tempfile.TemporaryDirectory() as d:
            book = av.AvatarBook(os.path.join(d, "a.json"))
            ags = [FakeAgent(f"B{i}", set()) for i in range(5)]          # none confirm: each waits the full time
            t0 = time.time()
            asyncio.run(av.setup(ags, book=book, ps_dir="/nonexistent", say=lambda *_: None))
            self.assertLess(time.time() - t0, 2 * 3 * 2 + 3)             # not 5 bots one after another
