"""The replay watcher (webui /watch): newest replay, one game saved twice, the page's control bar."""
import os
import tempfile
import time
import unittest
from unittest import mock

from ou_builder import webui

LOG = "<script type=\"text/plain\" class=\"battle-log-data\">|turn|1\n|move|p1a: X|Tackle\n|turn|2\n|win|A</script>\n</body>"


class Watch(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        webui._latest_cache.update(t=0.0, v=None)

    def put(self, sub, name, age):
        d = os.path.join(self.root, "runs", "replays", sub)
        os.makedirs(d, exist_ok=True)
        p = os.path.join(d, name + ".html")
        open(p, "w").write("<title>x</title>" + LOG)
        t = time.time() - age
        os.utime(p, (t, t))

    def test_newest_and_skips(self):
        with mock.patch.object(webui, "ROOT", self.root):
            self.assertIsNone(webui.latest_replay())
            self.put("norman", "BotNorman - battle-gen3ou-100", 50)
            self.put("gary", "BotGary - battle-gen3ou-101", 10)
            self.put("HumanReplays", "Someone - battle-gen3ou-999", 1)       # not a bot game
            webui._latest_cache.update(t=0.0, v=None)
            r = webui.latest_replay()
            self.assertEqual(r["tag"], "battle-gen3ou-101")
            self.assertEqual(webui.latest_replay("battle-gen3ou-101")["tag"], "battle-gen3ou-100")
            page = webui.watch_page("TOK", "auto").decode()
            self.assertIn('TAG="battle-gen3ou-101"', page)
            self.assertIn("TURNS=2", page)
            self.assertIn('id="obAuto"', page)
            self.assertLess(page.index('id="obWatch"'), page.index("</body>"))

    def test_buttons_on_the_page(self):
        page = open(os.path.join(os.path.dirname(webui.__file__), "web", "index.html"), encoding="utf-8").read()
        self.assertIn("/watch?mode=once", page)
        self.assertIn("/watch?mode=auto", page)


if __name__ == "__main__":
    unittest.main()
