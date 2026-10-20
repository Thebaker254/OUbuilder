"""monstats.py: one battle log read right, and the three sources kept apart."""
import json
import os
import tempfile
import unittest

from ou_builder import monstats as ms

LOG = """|player|p1|Alice|1|
|player|p2|Bob|2|
|switch|p1a: Ttar|Tyranitar, F|100/100
|switch|p2a: Skarm|Skarmory, M|100/100
|turn|1
|move|p1a: Ttar|Rock Slide|p2a: Skarm
|-damage|p2a: Skarm|80/100
|move|p2a: Skarm|Spikes|p1a: Ttar
|-heal|p2a: Skarm|86/100|[from] item: Leftovers
|turn|2
|switch|p2a: Mert|Swampert, M|100/100
|move|p1a: Ttar|Rock Slide|p2a: Mert
|turn|3
|move|p2a: Mert|Surf|p1a: Ttar
|-damage|p1a: Ttar|0 fnt
|faint|p1a: Ttar
|switch|p1a: Sleepy|Snorlax, F|100/100
|-ability|p1a: Sleepy|Immunity
|turn|4
|move|p1a: Sleepy|Rest|p1a: Sleepy
|move|p1a: Sleepy|Body Slam|p2a: Mert|[from]move: Sleep Talk
|win|Bob
"""


class MonStats(unittest.TestCase):
    def test_read_log(self):
        g = ms.read_log(LOG)
        self.assertEqual(g["winner"], "p2")
        self.assertEqual(g["mons"]["p1"]["tyranitar"]["moves"], {"Rock Slide"})
        self.assertEqual(g["mons"]["p2"]["skarmory"]["items"], {"Leftovers"})
        self.assertEqual(g["mons"]["p1"]["snorlax"]["abilities"], {"Immunity"})
        self.assertNotIn("Body Slam", g["mons"]["p1"]["snorlax"]["moves"])            # called by Sleep Talk: not its set
        self.assertIn(("p2", "skarmory", "tyranitar", "switch"), g["encounters"])
        self.assertIn(("p1", "tyranitar", "swampert", "faint"), g["encounters"])

    def test_sources_apart(self):
        root = tempfile.mkdtemp()
        os.makedirs(os.path.join(root, "replays_pro"))
        for i in range(4):
            json.dump({"formatid": "gen3ou", "log": LOG}, open(os.path.join(root, "replays_pro", f"r{i}.json"), "w"))
        os.makedirs(os.path.join(root, "teams"))
        open(os.path.join(root, "teams", "a.txt"), "w").write("Tyranitar @ Leftovers\nAbility: Sand Stream\n- Rock Slide\n- Earthquake\n\nSkarmory @ Leftovers\n- Spikes\n")
        open(os.path.join(root, "teams", "b.txt"), "w").write("Swampert @ Leftovers\n- Surf\n")
        os.makedirs(os.path.join(root, "runs"))
        with open(os.path.join(root, "runs", "games.jsonl"), "w") as fh:
            for k in range(5):
                fh.write(json.dumps({"tag": f"t{k}", "agent": "A", "team": "a", "opp_team": "b", "won": k < 4}) + "\n")
                fh.write(json.dumps({"tag": f"t{k}", "agent": "B", "team": "b", "opp_team": "a", "won": k >= 4}) + "\n")
        d = ms.build_all(root)
        t = d["mons"]["tyranitar"]
        self.assertIsNone(t["smogon"])                                     # no stats file here
        self.assertEqual(t["tour"]["games"], 4)
        self.assertEqual(t["tour"]["winrate"], 0.0)                        # Alice lost every replay
        self.assertEqual(t["ai"]["games"], 5)
        self.assertAlmostEqual(t["ai"]["winrate"], 0.8)                    # the bots' record, not the replays'
        self.assertEqual(t["ai"]["teammates"][0][0], "skarmory")
        self.assertEqual(t["ai"]["vs"][0][0], "swampert")
        self.assertTrue(t["ai"]["sets"][0]["text"].startswith("Tyranitar @ Leftovers"))
        cc = {r[0]: r for r in t["tour"]["counters"]}
        self.assertGreater(cc["swampert"][1], 0.5)                         # it fainted to Swampert every time


if __name__ == "__main__":
    unittest.main()
