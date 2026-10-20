"""Child bots: one team for life only when the Overnight page's "Child bots keep one team" box is ticked (evolve --sticky-teams)."""
import unittest

from ou_builder import botevo, webui
from ou_builder.brain import PERSONAS


class StickyTeams(unittest.TestCase):
    def info(self):
        return {"base": "greedy", "params": botevo.params_of(PERSONAS["greedy"]), "sticky": True, "team": "some team"}

    def test_off_by_default_plays_any_team(self):
        old = botevo.STICKY
        try:
            botevo.STICKY = False
            p = botevo.make_persona("greedy07", self.info())
            self.assertFalse(p.sticky)
            botevo.STICKY = True
            p = botevo.make_persona("greedy07", self.info())
            self.assertTrue(p.sticky)
            self.assertEqual(p.team_pick, "some team")
        finally:
            botevo.STICKY = old
        self.assertFalse(botevo.STICKY)

    def test_page_passes_the_box(self):
        base = {"agents": ["greedy"]}
        args, _ = webui.build_argv("evolve", base)
        self.assertNotIn("--sticky-teams", args)
        args, _ = webui.build_argv("evolve", dict(base, sticky_teams=True))
        self.assertIn("--sticky-teams", args)


if __name__ == "__main__":
    unittest.main()


class InheritTeamRule(unittest.TestCase):
    def test_norman_children_keep_the_even_team_rule_only_when_ticked(self):
        info = {"base": "norman", "params": botevo.params_of(PERSONAS["norman"]), "sticky": True, "team": "t"}
        old = botevo.INHERIT_TEAM_RULE, botevo.STICKY
        try:
            botevo.STICKY = True
            botevo.INHERIT_TEAM_RULE = False
            p = botevo.make_persona("norman03", info)
            self.assertFalse(p.even_team)
            self.assertTrue(p.sticky)
            botevo.INHERIT_TEAM_RULE = True
            p = botevo.make_persona("norman03", info)
            self.assertTrue(p.even_team)
            self.assertFalse(p.sticky)                          # the team rule decides, not a team picked at birth
            g = botevo.make_persona("greedy03", {"base": "greedy", "params": botevo.params_of(PERSONAS["greedy"])})
            self.assertFalse(g.even_team or g.best_team)
        finally:
            botevo.INHERIT_TEAM_RULE, botevo.STICKY = old

    def test_page_passes_the_box(self):
        args, _ = webui.build_argv("evolve", {"agents": ["greedy"], "inherit_team_rule": True})
        self.assertIn("--inherit-team-rule", args)
