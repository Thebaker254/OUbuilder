"""Smogon-style set options in the library, and the builder choosing between them for the team."""
import os
import unittest

from ou_builder import setopts
from ou_builder.sets import format_team, parse_set, parse_team

ROOT = os.path.join(os.path.dirname(__file__), "..")
FULL_DEX = os.path.join(ROOT, "data", "dex.json")
ABSOL = """Calm Mind (Absol) @ Leftovers / Salac Berry
Ability: Pressure
EVs: 252 HP / 32 Atk / 224 Spe
Adamant / Jolly Nature
- Swords Dance
- Shadow Ball / Substitute
- Hidden Power [Fighting] / Taunt
- Baton Pass"""


class Parse(unittest.TestCase):
    def test_options_round_trip(self):
        s = parse_set(ABSOL)
        self.assertEqual(s.moves, ["Swords Dance", "Shadow Ball", "Hidden Power Fighting", "Baton Pass"])
        self.assertEqual((s.item, s.nature), ("Leftovers", "Adamant"))
        self.assertTrue(s.has_options)
        self.assertEqual(parse_set(s.to_options_text()).move_options, s.move_options)
        team_text = format_team([s])                       # a team only ever gets one option per slot
        self.assertFalse([l for l in team_text.splitlines() if (l.startswith("- ") or " @ " in l or "Nature" in l) and " / " in l])
        self.assertFalse(parse_set("Absol @ Leftovers\n- Swords Dance\n- Shadow Ball").has_options)


@unittest.skipUnless(os.path.exists(FULL_DEX), "needs data/dex.json")
class Resolve(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from ou_builder.dex import Dex
        cls.dex = Dex.load(FULL_DEX)

    def test_job_nobody_does_wins(self):
        """'Toxic / Rapid Spin' on a team without a spinner -> Rapid Spin; with a spinner already -> the first option stays."""
        team = parse_team("\n\n".join([
            "Starmie @ Leftovers\n- Surf\n- Thunderbolt\n- Recover\n- Ice Beam",
            "Forretress @ Leftovers\nAbility: Sturdy\n- Spikes\n- Hidden Power [Bug]\n- Toxic / Rapid Spin\n- Explosion",
            "Tyranitar @ Leftovers\n- Rock Slide\n- Earthquake\n- Dragon Dance\n- Hidden Power [Bug]"]))
        cov = lambda sets: 0.5                              # coverage equal: only the team's needs decide
        got = setopts.resolve(team, 1, cov)
        self.assertIn("Rapid Spin", got.moves)
        team[0] = parse_set("Starmie @ Leftovers\n- Surf\n- Thunderbolt\n- Recover\n- Rapid Spin")
        got = setopts.resolve(team, 1, cov)
        self.assertIn("Toxic", got.moves)

    def test_coverage_decides_attacks(self):
        team = parse_team("Kingdra @ Leftovers\nAbility: Swift Swim\nEVs: 252 SpA / 252 Spe\nModest Nature\n- Rain Dance\n- Surf / Hydro Pump\n- Ice Beam\n- Substitute")
        cov = setopts.coverage_fn([], self.dex)
        calls = []
        got = setopts.resolve(team, 0, lambda sets: (calls.append(sets[0].moves[1]), 1.0 if sets[0].moves[1] == "Hydro Pump" else 0.5)[1])
        self.assertEqual(got.moves[1], "Hydro Pump")
        self.assertEqual(set(calls), {"Surf", "Hydro Pump"})

    def test_hidden_power_ivs_follow_the_choice(self):
        team = parse_team("Zapdos @ Leftovers\n- Thunderbolt\n- Hidden Power [Grass] / Hidden Power [Ice]\n- Rest\n- Sleep Talk")
        got = setopts.resolve(team, 0, lambda sets: 1.0 if "Hidden Power Ice" in sets[0].moves else 0.5)
        self.assertIn("Hidden Power Ice", got.moves)
        from ou_builder.sets import hp_type_from_ivs
        self.assertEqual(hp_type_from_ivs(got.ivs), "Ice")


if __name__ == "__main__":
    unittest.main()
