import os, sys, unittest
sys.path.insert(0, os.path.dirname(__file__))
from test_brain import DEX
from test_coach import ST, TEAM
from ou_builder.complete import complete_team
from ou_builder.sets import parse_team
from ou_builder.ids import to_id


class Complete(unittest.TestCase):
    def test_fills_to_six_and_keeps_given_sets_and_order(self):
        given = parse_team(TEAM)[:2]
        res = complete_team(given, ST, DEX)
        self.assertEqual(len(res.sets), 6)
        self.assertEqual([to_id(s.species) for s in res.sets[:2]], [to_id(s.species) for s in given])
        self.assertEqual(res.sets[0].moves, given[0].moves)          # given sets untouched
        self.assertEqual(len(res.added), 4)
        names = [to_id(s.species) for s in res.sets]
        self.assertEqual(len(set(names)), 6)                         # species clause

    def test_full_team_untouched(self):
        sets = parse_team(TEAM)
        res = complete_team(sets, ST, DEX, size=3)
        self.assertEqual(res.added, [])
        self.assertEqual(len(res.sets), 3)

    def test_single_pokemon(self):
        res = complete_team(parse_team(TEAM)[:1], ST, DEX)
        self.assertEqual(len(res.sets), 6)
        self.assertEqual(to_id(res.sets[0].species), "skarmory")


if __name__ == "__main__":
    unittest.main()
