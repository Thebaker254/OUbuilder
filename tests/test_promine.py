import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from ou_builder.promine import ProUse


def game(extra="", winner="Ann", names=("Ann", "Bob"), turns=3):
    lines = [f"|player|p1|{names[0]}|1|1500", f"|player|p2|{names[1]}|2|1500",
             "|switch|p1a: Skarmory|Skarmory, L100, M|100/100", "|switch|p2a: Snorlax|Snorlax, L100, M|100/100", "|turn|1",
             "|move|p1a: Skarmory|Spikes|p2a: Snorlax", "|-sidestart|p2: Bob|Spikes",
             "|move|p2a: Snorlax|Curse|p2a: Snorlax", "|-boost|p2a: Snorlax|atk|1", "|turn|2",
             "|move|p1a: Skarmory|Drill Peck|p2a: Snorlax", "|move|p2a: Snorlax|Curse|p2a: Snorlax", "|-boost|p2a: Snorlax|atk|1",
             "|turn|3", "|move|p2a: Snorlax|Sleep Talk|p2a: Snorlax", "|move|p2a: Snorlax|Curse|p2a: Snorlax|[from]Sleep Talk"]
    return "\n".join(lines) + "\n" + extra + f"\n|win|{winner}\n|player|p1|\n"


class TestProUse(unittest.TestCase):
    def test_counts_moves_with_timing(self):
        u = ProUse()
        self.assertTrue(u.add_log(game()))
        sp = u.moves["spikes"]
        self.assertEqual(sp[0], 1)            # one use
        self.assertEqual(sp[2], 1)            # on the first turn of the stay
        self.assertEqual(sp[3], 5)            # five foe Pokemon still to come
        cu = u.moves["curse"]
        self.assertEqual(cu[0], 2)            # the Sleep Talk call is not a choice
        self.assertEqual(cu[5], 1)            # the second Curse came with the user already boosted

    def test_lead_wins_use_the_winner_even_with_a_trailing_empty_player_line(self):
        u = ProUse()
        u.add_log(game(winner="Ann"))
        u.add_log(game(winner="Bob"))
        self.assertEqual(u.leads["skarmory"], [2, 1])
        self.assertEqual(u.leads["snorlax"], [2, 1])

    def test_forfeit_counts_inactivity_is_dropped(self):
        u = ProUse()
        self.assertTrue(u.add_log(game(extra="|-message|Bob forfeited.")))
        self.assertEqual(u.games, 1)
        self.assertFalse(u.add_log(game(extra="|-message|Bob lost due to inactivity.")))
        self.assertEqual((u.games, u.dropped), (1, 1))
        self.assertEqual(u.leads["skarmory"][0], 1)

    def test_lead_weight_bounds_and_unknown(self):
        u = ProUse()
        self.assertEqual(u.lead_weight("Gengar"), 1.0)
        u.leads["a"] = [200, 160]
        u.leads["b"] = [200, 40]
        u.leads["c"] = [2, 2]
        self.assertEqual(u.lead_weight("a"), 1.5)
        self.assertEqual(u.lead_weight("b"), 0.5)
        self.assertLess(u.lead_weight("c"), 1.35)         # two games prove little

    def test_scan_reads_each_file_once_and_saves(self):
        with tempfile.TemporaryDirectory() as d:
            rp = os.path.join(d, "r")
            os.makedirs(rp)
            with open(os.path.join(rp, "g1.json"), "w", encoding="utf-8") as fh:
                json.dump({"log": game()}, fh)
            os.utime(os.path.join(rp, "g1.json"), (1, 1))
            u = ProUse(os.path.join(d, "pro.json"))
            self.assertEqual(u.scan(rp), 1)
            self.assertEqual(u.scan(rp), 0)
            u.save()
            u2 = ProUse(os.path.join(d, "pro.json"))
            self.assertEqual(u2.games, 1)
            self.assertEqual(u2.scan(rp), 0)
            self.assertIn("from 1 replays", u2.report())


if __name__ == "__main__":
    unittest.main()
