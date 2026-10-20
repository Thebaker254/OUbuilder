import json
import os
import sys
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

from ou_builder import webui


class TestBuildArgv(unittest.TestCase):
    def test_simple(self):
        argv, label = webui.build_argv("fetch_stats", {})
        self.assertEqual(argv, ["fetch-stats"])
        self.assertTrue(label)

    def test_unknown_action(self):
        with self.assertRaises(ValueError):
            webui.build_argv("rm -rf /", {})

    def test_numbers_are_clamped(self):
        argv, _ = webui.build_argv("make_teams", {"n": 99999})
        self.assertEqual(argv[argv.index("--n") + 1], "60")
        argv, _ = webui.build_argv("make_teams", {"n": "abc"})
        self.assertEqual(argv[argv.index("--n") + 1], "6")

    def test_agents_whitelist(self):
        self.assertEqual(webui._agents({"agents": ["greedy", "evil; rm", "stall"]}), "greedy,stall")

    def test_team_name_rejected(self):
        for bad in ("../x", "a b; c", "", "nope-not-a-team"):
            with self.assertRaises(ValueError):
                webui._team_path(bad)

    def test_all_args_are_strings(self):
        for act in ("fetch_stats", "fetch_sets", "make_teams", "roles", "local_stats"):
            argv, _ = webui.build_argv(act, {})
            self.assertTrue(all(isinstance(x, str) for x in argv))


class TestRunner(unittest.TestCase):
    def test_captures_output_and_exit(self):
        r = webui.Runner("job")
        r.start([sys.executable, "-c", "print('hello'); print('world')"], os.getcwd(), dict(os.environ), "t")
        r.done.wait(10)
        lines, _ = r.tail(0)
        self.assertIn("hello", "\n".join(lines), (lines, r.exit_code))
        self.assertEqual(r.exit_code, 0)

    def test_stop(self):
        r = webui.Runner("job")
        r.start([sys.executable, "-c", "import time; print('x', flush=True); time.sleep(60)"],
                os.getcwd(), dict(os.environ), "sleepy")
        time.sleep(0.5)
        self.assertTrue(r.running)
        r.stop()
        r.done.wait(10)
        self.assertFalse(r.running)


class TestServer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = webui.App(0)
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), webui.make_handler(cls.app))
        cls.port = cls.httpd.server_address[1]
        cls.app.port = cls.port
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()

    def get(self, path, token=True, host=None):
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}")
        if token:
            req.add_header("X-Token", self.app.token)
        if host:
            req.add_header("Host", host)
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, r.read().decode()
        except urllib.error.HTTPError as e:
            return e.code, ""

    def test_page_has_token(self):
        code, body = self.get("/", token=False)
        self.assertEqual(code, 200)
        self.assertIn(self.app.token, body)
        self.assertNotIn("__TOKEN__", body)

    def test_api_needs_token(self):
        self.assertEqual(self.get("/api/state", token=False)[0], 403)
        self.assertEqual(self.get("/api/state")[0], 200)

    def test_bad_host(self):
        self.assertEqual(self.get("/api/state", host="evil.com")[0], 403)

    def test_file_restriction(self):
        for bad in ("/etc/passwd", "../../etc/passwd", "ou_builder/webui.py"):
            with self.assertRaises(ValueError):
                self.app.read_file(bad)
        self.assertIn("run", self.app.read_file("HOW_TO_RUN.txt").lower())

    def test_state_shape(self):
        code, body = self.get("/api/state")
        s = json.loads(body)
        for k in ("server", "job", "settings", "agents", "checks"):
            self.assertIn(k, s)

    def test_unknown_action_via_api(self):
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}/api/run",
                                     data=b'{"action":"nope","params":{}}', method="POST")
        req.add_header("X-Token", self.app.token)
        req.add_header("Content-Type", "application/json")
        with self.assertRaises(urllib.error.HTTPError) as cm:
            urllib.request.urlopen(req)
        self.assertEqual(cm.exception.code, 400)
        self.assertIn("error", json.loads(cm.exception.read().decode()))


if __name__ == "__main__":
    unittest.main()


class TestRogueButtons(unittest.TestCase):
    """The roguelike is started and set up from the page (no terminal)."""

    def app(self):
        import tempfile
        d = tempfile.mkdtemp()
        os.makedirs(os.path.join(d, "config"))
        with open(os.path.join(d, "config", "formats.ts"), "w") as f:
            f.write('export const Formats: FormatList = [\n\t{ name: "[Gen 3] OU", mod: "gen3" },\n];\n')
        a = webui.App(0)
        a.settings = {"ps_dir": d}
        return a, d

    def test_status_and_setup_button(self):
        a, d = self.app()
        st = a.rogue_op("status")
        self.assertFalse(st["format"])
        self.assertEqual(set(st) >= {"showdown", "format", "pp", "dex", "up", "managed", "url"}, True)
        self.assertIn("added", a.rogue_op("setup")["note"].lower())
        self.assertTrue(a.rogue_op("status")["format"])
        self.assertIn("nothing to do", a.rogue_op("setup")["note"].lower())     # second press changes nothing

    def test_setup_without_a_showdown_folder_says_so(self):
        a = webui.App(0)
        a.settings = {"ps_dir": ""}
        with self.assertRaises(ValueError):
            a.rogue_op("setup")

    def test_unknown_op(self):
        with self.assertRaises(ValueError):
            webui.App(0).rogue_op("rm")

    def test_the_page_has_the_roguelike_tab_and_buttons(self):
        page = open(os.path.join(os.path.dirname(webui.__file__), "web", "index.html"), encoding="utf-8").read()
        for needle in ('["rogue","Roguelike"]', "rogueOp('setup')", "rogueStart()", 'value="rogue"'):
            self.assertIn(needle, page)


class GuestBotAndDefaults(unittest.TestCase):
    def test_author_bots_are_gone_from_the_list_and_guest_needs_teams(self):
        names = webui.agent_names()
        for gone in ("abr", "mayo", "zinc", "samples", "spreek", "guest"):
            self.assertNotIn(gone, names)
        self.assertEqual(webui._agents({"agents": ["greedy", "abr", "guest"]}), "greedy")
        self.assertEqual(webui._agents({"agents": ["greedy"], "guest_teams": ["../../etc/passwd", "nope-not-a-team"]}), "greedy")

    def test_guest_teams_are_copied_and_the_bot_added(self):
        import shutil
        teams = os.path.join(webui.ROOT, "teams")
        gdir = os.path.join(webui.ROOT, "data", "guest")
        made_teams = not os.path.isdir(teams)
        os.makedirs(teams, exist_ok=True)
        path = os.path.join(teams, "zz_guest_test.txt")
        had_guest = os.path.isdir(gdir)
        try:
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("Snorlax @ Leftovers\n- Return\n")
            self.assertEqual(webui._agents({"agents": ["greedy"], "guest_teams": ["zz_guest_test"]}), "greedy,guest")
            files = os.listdir(gdir)
            self.assertEqual(files, ["01_zz_guest_test.txt"])
        finally:
            os.remove(path)
            if made_teams:
                shutil.rmtree(teams, ignore_errors=True)
            if not had_guest:
                shutil.rmtree(gdir, ignore_errors=True)

    def test_page_defaults_match_the_overnight_settings(self):
        with open(os.path.join(os.path.dirname(webui.__file__), "web", "index.html"), encoding="utf-8") as fh:
            page = fh.read()
        for want in ('id="evTarget" value="60"', 'id="evCover" value="0"', 'id="evDump" value="0"', 'id="evCounter" value="0"',
                     'id="evMinTeam" value="60"', 'id="evMinBot" value="60"', 'id="evNoLoss" checked', 'id="evGuest"'):
            self.assertIn(want, page)
        self.assertNotIn('"mdragon","spreek"]', page.split("DEFAULT_AGENTS=")[1].split("\n")[0])
