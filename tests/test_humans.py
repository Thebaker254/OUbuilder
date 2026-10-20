import os, sys, tempfile, unittest
sys.path.insert(0, os.path.dirname(__file__))
from ou_builder import humans, foemodel, learnbook
from ou_builder.playbook_mine import mine_log

LOG = """|player|p1|BotGreedy|1
|player|p2|Alice|2
|switch|p1a: A|Skarmory, M|100/100
|switch|p2a: B|Snorlax, M|100/100
|turn|1
|move|p1a: A|Spikes|p2a: B
|move|p2a: B|Return|p1a: A
|turn|2
|move|p1a: A|Drill Peck|p2a: B
|move|p2a: B|Return|p1a: A
|win|Alice
"""


class Humans(unittest.TestCase):
    def tearDown(self):
        humans.set_weight(3.0)

    def test_who_is_human(self):
        self.assertTrue(humans.is_human("Alice"))
        self.assertFalse(humans.is_human("BotSpenser"))
        self.assertFalse(humans.is_human("botnoland"))
        self.assertFalse(humans.is_human(""))
        humans.set_weight(5)
        self.assertEqual(humans.factor("Alice"), 5)
        self.assertEqual(humans.factor("BotX"), 1.0)
        self.assertEqual(humans.set_weight(0.2), 1.0)          # never below 1

    def test_foe_model_weights_the_humans_decisions_only(self):
        humans.set_weight(4)
        m = foemodel.FoeModel()
        sink = foemodel._Sink(m, 1.0, boost_humans=True)
        mine_log(LOG, sink)
        tot_h = sum(sum(v.values()) for k, v in m.c_s.items() if k == "snorlax")
        tot_b = sum(sum(v.values()) for k, v in m.c_s.items() if k == "skarmory")
        self.assertEqual(tot_h, 4 * tot_b)                     # Alice (Snorlax) counts 4x, the bot (Skarmory) 1x
        m2 = foemodel.FoeModel()
        mine_log(LOG, foemodel._Sink(m2, 1.0, boost_humans=False))
        self.assertEqual(sum(sum(v.values()) for v in m2.c_s.values()), tot_b * 2)

    def test_learnbook_weight(self):
        lb = learnbook.LearnBook() if hasattr(learnbook, "LearnBook") else None
        if lb is None:
            self.skipTest("no LearnBook class")
        trace = [{"kind": "move", "name": "Return", "foe": "Snorlax", "me_hp": 1.0}]
        lb.record(trace, 1.0)
        lb.record(trace, 1.0, 3.0)
        cell = next(iter(lb.cells.values()))
        self.assertEqual(cell, [4.0, 4.0, 2])                 # weighted games, weighted wins, real games


if __name__ == "__main__":
    unittest.main()


class HumanReplaysMatterMore(unittest.TestCase):
    def setUp(self):
        self._w = humans.WEIGHT

    def tearDown(self):
        humans.set_weight(self._w)

    def test_default_is_large_and_can_go_higher(self):
        import importlib
        importlib.reload(humans)
        self.assertGreaterEqual(humans.WEIGHT, 50)
        self.assertEqual(humans.set_weight(500), 500)
        self.assertEqual(humans.set_weight(5000), 1000)

    def test_one_human_game_does_not_fake_certainty(self):
        from ou_builder import learnbook
        humans.set_weight(50)
        lb = learnbook.LearnBook()
        trace = [{"kind": "move", "name": "Return", "foe": "Snorlax", "me_hp": 1.0}]
        lb.record(trace, 1.0, 50.0)                      # a single human game, won
        lb.recompute()
        self.assertEqual(lb.bonus, {})                   # one real game is not evidence, however heavy it is

    def test_human_replay_detection(self):
        import tempfile
        d = tempfile.mkdtemp()
        def w(name, text):
            p = os.path.join(d, name)
            open(p, "w").write(text)
            return p
        self.assertTrue(humans.replay_has_human(w("a.html", "|player|p1|BotGreedy|1|\n|player|p2|thebakerbro|2|\n")))
        self.assertFalse(humans.replay_has_human(w("b.html", "|player|p1|BotGreedy|1|\n|player|p2|BotNoland|2|\n")))
        self.assertTrue(humans.replay_has_human(w("c.html", "nothing recognisable")))      # cannot tell: keep it

    def test_foe_model_tops_up_replays_already_read(self):
        import tempfile
        d = tempfile.mkdtemp()
        p = os.path.join(d, "g.log")
        open(p, "w").write(LOG)
        os.utime(p, (1, 1))
        m = foemodel.FoeModel(None)
        tot = lambda: sum(sum(v.values()) for v in m.c_h.values())
        self.assertEqual(m.scan(d, 0.5), 1)
        base = tot()
        self.assertGreater(base, 0)
        self.assertEqual(m.scan(d, 5.0), 0)                      # already read: nothing happens
        self.assertAlmostEqual(tot(), base)
        m.scan(d, 5.0, topup=4.5)                               # weight raised from 0.5 to 5: the difference is added once
        self.assertAlmostEqual(tot(), base * 10, places=6)
