"""Starting an overnight run makes its settings the form's new defaults."""
import os
import tempfile
import unittest

from ou_builder import webui


class EvolveDefaults(unittest.TestCase):
    def test_round_trip_without_guest_teams(self):
        old = webui.EVOLVE_DEFAULTS_PATH
        webui.EVOLVE_DEFAULTS_PATH = os.path.join(tempfile.mkdtemp(), "evolve_defaults.json")
        try:
            self.assertEqual(webui.load_evolve_defaults(), {})
            webui.save_evolve_defaults({"hours": 6, "window": 40, "agents": ["greedy", "gary"], "guest_teams": ["x.txt"], "no_validate": True})
            d = webui.load_evolve_defaults()
            self.assertEqual(d["hours"], 6)
            self.assertEqual(d["window"], 40)
            self.assertEqual(d["agents"], ["greedy", "gary"])
            self.assertTrue(d["no_validate"])
            self.assertNotIn("guest_teams", d)
            self.assertIn("greedy", d["known_agents"])
        finally:
            webui.EVOLVE_DEFAULTS_PATH = old

    def test_page_reads_them(self):
        page = open(os.path.join(os.path.dirname(webui.__file__), "web", "index.html"), encoding="utf-8").read()
        self.assertIn("applyEvolveDefaults(s.evolve_defaults)", page)


if __name__ == "__main__":
    unittest.main()
