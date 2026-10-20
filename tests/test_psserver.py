import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from ou_builder import psserver as ps  # noqa: E402

FORMATS = '''import {x} from "y";
export const Formats: FormatList = [
	{ section: "Gen 9" },
	{ name: "[Gen 9] OU", mod: "gen9", ruleset: ['Standard', 'Rule {braces} in string'] },
	// a comment with a ] in it
	{ section: "Old", column: 2 },
	{ name: "[Gen 3] OU", mod: 'gen3', ruleset: ['Standard'], banlist: ['Smeargle + Baton Pass'], threads: [`<a href="z">t</a>`] },
	{ name: "[Gen 3] UU", mod: 'gen3' },
];
export const after = 1;
'''
LADDER = "Elo\tUsername\tW\tL\tT\tLast update\r\n1100\tAlice\t4\t1\t0\tx\r\n1050.5\tBotGreedy\t3\t2\t0\tx\r\n990\tBotEv1x2\t0\t5\t1\tx\r\n"


class TestPs(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        os.makedirs(os.path.join(self.d.name, "config", "ladders"))
        self.fp = os.path.join(self.d.name, "config", "formats.ts")
        open(self.fp, "w").write(FORMATS)
        self.lp = os.path.join(self.d.name, "config", "ladders", "gen3ou.tsv")
        open(self.lp, "w", newline="").write(LADDER)

    def test_only_gen3_ou_is_left(self):
        out = ps.trim_formats_text(FORMATS)
        self.assertEqual(out.count("name:"), 2)               # Gen 3 OU, and Custom Game (hidden from search; the roguelike plays on it)
        self.assertIn("[Gen 3] OU", out)
        self.assertIn("[Gen 3] Custom Game", out)
        self.assertNotIn("Gen 9", out)
        self.assertNotIn("Gen 3] UU", out)
        self.assertIn("export const after = 1;", out)
        self.assertIn("Smeargle + Baton Pass", out)

    def test_custom_game_is_added_once(self):
        out = ps.add_custom_game_text(FORMATS)
        self.assertIn("[Gen 3] Custom Game", out)
        self.assertEqual(ps.add_custom_game_text(out), out)
        self.assertIn("export const after = 1;", out)
        self.assertTrue(ps.add_custom_game(self.d.name))
        self.assertFalse(ps.add_custom_game(self.d.name))

    def test_trim_backs_up_and_restore_puts_it_back(self):
        ps.trim_formats(self.d.name)
        self.assertEqual(open(self.fp + ".original-backup").read(), FORMATS)
        ps.trim_formats(self.d.name)                                   # second run must not overwrite the backup with the trimmed file
        self.assertEqual(open(self.fp + ".original-backup").read(), FORMATS)
        self.assertTrue(ps.restore_formats(self.d.name))
        self.assertEqual(open(self.fp).read(), FORMATS)

    def test_refuses_when_gen3ou_is_missing_or_file_is_something_else(self):
        with self.assertRaises(ValueError):
            ps.trim_formats_text(FORMATS.replace("[Gen 3] OU", "[Gen 3] Other"))
        with self.assertRaises(ValueError):
            ps.trim_formats_text("nothing here")

    def test_read_ladder(self):
        rows = ps.read_ladder(self.d.name)
        self.assertEqual([r["name"] for r in rows], ["Alice", "BotGreedy", "BotEv1x2"])
        self.assertEqual(rows[1]["elo"], 1050 if round(1050.5) == 1050 else 1051)
        self.assertEqual([r["bot"] for r in rows], [False, True, True])
        self.assertEqual(ps.read_ladder(os.path.join(self.d.name, "nope")), [])

    def test_reset_only_the_bots(self):
        self.assertEqual(ps.reset_ladder(self.d.name, "gen3ou", "bots"), 2)
        raw = open(self.lp, newline="").read()
        self.assertIn("Alice", raw)
        self.assertNotIn("BotGreedy", raw)
        self.assertTrue(raw.startswith("Elo\tUsername"))                # header kept
        self.assertIn("\r\n", raw)                                      # line endings kept

    def test_reset_everyone(self):
        self.assertEqual(ps.reset_ladder(self.d.name, "gen3ou", "all"), 3)
        self.assertEqual(ps.read_ladder(self.d.name), [])


class TestPsEndpoints(unittest.TestCase):
    def test_app_methods(self):
        from ou_builder.webui import App
        d = tempfile.TemporaryDirectory()
        os.makedirs(os.path.join(d.name, "config", "ladders"))
        open(os.path.join(d.name, "config", "formats.ts"), "w").write(FORMATS)
        open(os.path.join(d.name, "config", "ladders", "gen3ou.tsv"), "w", newline="").write(LADDER)
        app = App.__new__(App)
        app.settings = {"ps_dir": d.name}
        app.showdown_up = lambda: False
        self.assertEqual(len(app.ladder_get()["rows"]), 3)
        self.assertTrue(app.formats_op("trim")["ok"])
        self.assertEqual(app.ladder_reset("bots")["removed"], 2)
        app.settings = {"ps_dir": os.path.join(d.name, "missing")}
        with self.assertRaises(ValueError):
            app.ladder_get()


class TestStrayServerReset(unittest.TestCase):
    def test_unmanaged_server_needs_confirmation_then_is_stopped_and_restarted(self):
        from types import SimpleNamespace
        from unittest import mock
        from ou_builder import webui
        from ou_builder.webui import App
        d = tempfile.TemporaryDirectory()
        os.makedirs(os.path.join(d.name, "config", "ladders"))
        open(os.path.join(d.name, "config", "ladders", "gen3ou.tsv"), "w", newline="").write(LADDER)
        app = App.__new__(App)
        app.settings = {"ps_dir": d.name}
        app.server = SimpleNamespace(running=False)
        state = {"up": True, "killed": None, "started": 0}
        app.showdown_up = lambda: state["up"]
        app.server_op = lambda op: state.__setitem__("started", state["started"] + 1)

        def fake_kill(pid):
            state["killed"] = pid
            state["up"] = False
        with mock.patch.object(webui, "listener_pid", lambda port: 4242), mock.patch.object(webui, "kill_pid", fake_kill):
            r = app.ladder_reset("bots")
            self.assertTrue(r["needs_confirm"])
            self.assertEqual(r["pid"], 4242)
            self.assertIsNone(state["killed"])                          # nothing is killed until the user confirms
            r = app.ladder_reset("bots", force=True)
        self.assertEqual(state["killed"], 4242)
        self.assertEqual(r["removed"], 2)
        self.assertTrue(r["restarted"])
        self.assertEqual(state["started"], 1)

    def test_listener_pid_parses_windows_netstat(self):
        from unittest import mock
        from ou_builder import webui
        out = ("  Proto  Local Address          Foreign Address        State           PID\n"
               "  TCP    0.0.0.0:8000           0.0.0.0:0              LISTENING       9876\n"
               "  TCP    0.0.0.0:80000          0.0.0.0:0              LISTENING       1\n")
        with mock.patch.object(webui.os, "name", "nt"), mock.patch.object(webui.subprocess, "run",
                                                                         return_value=type("R", (), {"stdout": out})()):
            self.assertEqual(webui.listener_pid(8000), 9876)


if __name__ == "__main__":
    unittest.main()
