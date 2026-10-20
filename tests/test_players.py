import json
import os
import tempfile
import unittest

from ou_builder import monstats
from ou_builder.behavior import read_behavior
from tests.test_behavior import LOG


class Players(unittest.TestCase):
    def test_one_players_side(self):
        root = tempfile.mkdtemp()
        os.makedirs(os.path.join(root, "runs"))
        g = monstats.read_log(LOG)
        with open(os.path.join(root, monstats.TOUR_GAMES), "w", encoding="utf-8") as fh:
            fh.write(json.dumps(monstats._compact(g, read_behavior(LOG))) + "\n")
        self.assertEqual(monstats.players(root), [["A", 1], ["B", 1]])
        a = monstats.player_entries(root, "a")
        self.assertEqual(a["games"], 1)
        self.assertIn("swampert", a["mons"])
        self.assertNotIn("blissey", a["mons"])                 # B's Pokemon do not count for A
        self.assertEqual(a["mons"]["swampert"]["tour"]["winrate"], 1.0)
        b = monstats.player_entries(root, "B", ["zapdos"])
        self.assertEqual(b["mons"]["zapdos"]["tour"]["winrate"], 0.0)
        self.assertEqual(set(monstats.all_players(root, 1)), {"a", "b"})


if __name__ == "__main__":
    unittest.main()
