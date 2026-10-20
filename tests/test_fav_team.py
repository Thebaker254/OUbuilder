"""A favourite Pokemon that only one pool team carries must not pin a bot to that team."""
import collections
import random
import unittest

from ou_builder import arena
from ou_builder.brain import PERSONAS
from dataclasses import replace

MON = "{} @ Leftovers\n- Tackle\n"


def team(*sp):
    return "\n".join(MON.format(s) for s in sp)


class FavTeam(unittest.TestCase):
    def test_rare_favourite_does_not_pin_the_bot(self):
        pool = [("starmie team", team("Starmie", "Skarmory"))] + [(f"t{i}", team("Tyranitar", "Blissey")) for i in range(8)]
        p = replace(PERSONAS["norman"], fav=("Starmie",))
        arena.TEAM_PLAYED.clear()
        rng = random.Random(1)
        c = collections.Counter()
        for _ in range(400):
            n, _t = arena.fav_team(p, pool, rng)
            arena.TEAM_PLAYED[n] += 1
            c[n] += 1
        self.assertLess(c["starmie team"], 200)            # about a quarter of the games, not all of them
        self.assertGreater(c["starmie team"], 40)

    def test_common_favourite_still_decides(self):
        pool = [(f"s{i}", team("Starmie", "Skarmory")) for i in range(5)] + [(f"t{i}", team("Tyranitar")) for i in range(5)]
        p = replace(PERSONAS["norman"], fav=("Starmie",))
        arena.TEAM_PLAYED.clear()
        for _ in range(50):
            n, _t = arena.fav_team(p, pool, random.Random(2))
            self.assertTrue(n.startswith("s"))
            arena.TEAM_PLAYED[n] += 1


if __name__ == "__main__":
    unittest.main()
