import os
import random
import tempfile
import unittest

from ou_builder import learnbook as lb
from ou_builder.playbook import PlayCtx, Playbook, action_bonus


def tr(foe, hp, kind, name):
    return [{"kind": kind, "name": name, "foe": foe, "me_hp": hp}]


class TestLearnBook(unittest.TestCase):
    def tearDown(self):
        lb.ACTIVE = None

    def _feed(self, book, n, p_switch_win, p_attack_win, seed=1):
        rng = random.Random(seed)
        for _ in range(n):
            book.record(tr("Tyranitar", 0.2, "switch", "Skarmory"), 1.0 if rng.random() < p_switch_win else 0.0)
            book.record(tr("Tyranitar", 0.2, "move", "Earthquake"), 1.0 if rng.random() < p_attack_win else 0.0)

    def test_real_edge_becomes_a_capped_bonus(self):
        b = lb.LearnBook()
        self._feed(b, 200, 0.75, 0.35)
        b.recompute()
        self.assertGreater(b.bonus_for("tyranitar", 0.2, "switch", "Skarmory"), 0.1)
        self.assertLessEqual(b.bonus_for("tyranitar", 0.2, "switch", "Skarmory"), lb.MAX_BONUS)
        self.assertLess(b.bonus_for("tyranitar", 0.2, "move", "Earthquake"), 0)
        self.assertEqual(b.bonus_for("tyranitar", 0.9, "switch", "Skarmory"), 0.0)     # other health bucket: nothing learned

    def test_no_edge_no_bonus(self):
        b = lb.LearnBook()
        self._feed(b, 300, 0.4, 0.4, seed=5)
        b.recompute()
        self.assertEqual(b.bonus, {})

    def test_too_few_games_no_bonus(self):
        b = lb.LearnBook()
        self._feed(b, 10, 1.0, 0.0)
        b.recompute()
        self.assertEqual(b.bonus, {})

    def test_save_load_and_report(self):
        d = tempfile.mkdtemp()
        path = os.path.join(d, "learned_playbook.json")
        b = lb.LearnBook(path)
        self._feed(b, 200, 0.75, 0.35)
        b.recompute()
        b.save()
        b2 = lb.LearnBook(path)
        self.assertEqual(b2.games, b.games)
        self.assertGreater(b2.bonus_for("tyranitar", 0.2, "switch", "x"), 0)
        txt = open(os.path.join(d, "learned_playbook.txt")).read()
        self.assertIn("vs tyranitar: prefer switch", txt)

    def test_action_bonus_uses_it_only_when_active(self):
        b = lb.LearnBook()
        self._feed(b, 200, 0.75, 0.35)
        b.recompute()
        ctx = PlayCtx(my_hp=0.2)
        args = (Playbook(), None, "Tyranitar", set(), "switch", "Skarmory")
        self.assertEqual(action_bonus(*args, ctx=ctx), 0.0)
        lb.ACTIVE = b
        self.assertGreater(action_bonus(*args, ctx=ctx), 0.1)
        self.assertEqual(action_bonus(*args, ctx=None), 0.0)


if __name__ == "__main__":
    unittest.main()
