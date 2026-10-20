import os
import random
import tempfile
import unittest

import numpy as np

from ou_builder import valuemodel as vm


def log(winner_is_p1=True, extra=""):
    return "\n".join([
        "|player|p1|A|1", "|player|p2|B|2",
        "|switch|p1a: X|Tyranitar, M|100/100", "|switch|p2a: Y|Skarmory, M|100/100", "|turn|1",
        "|move|p1a: X|Earthquake|p2a: Y", "|-damage|p2a: Y|60/100", "|-sidestart|p2: B|Spikes", "|-boost|p1a: X|atk|2",
        "|-status|p2a: Y|par", "|turn|2",
        "|-damage|p2a: Y|0 fnt", "|faint|p2a: Y", "|switch|p2a: Z|Blissey, F|100/100", "|turn|3", extra,
        "|win|" + ("A" if winner_is_p1 else "B")])


class TestRows(unittest.TestCase):
    def test_rows_and_winner(self):
        rows, won = vm.rows_from_log(log(True))
        self.assertEqual(won, 1)
        self.assertEqual(len(rows), 2)                        # start of turn 2 and turn 3
        i = {n: k for k, n in enumerate(vm.FEATURES)}
        r2, r3 = rows
        self.assertAlmostEqual(r2[i["hp_total"]], 0.4)        # p1 1.0 vs p2 0.6, each plus 5 unseen at full HP
        self.assertEqual(r2[i["boosts_offence"]], 2)
        self.assertEqual(r2[i["active_paralysed"]], -1)       # the foe's active is paralysed
        self.assertEqual(r2[i["statused"]], -1)
        self.assertGreater(r3[i["alive"]], 0)                 # the foe lost a Pokemon
        rows, won = vm.rows_from_log(log(False))
        self.assertEqual(won, 0)

    def test_no_winner_no_rows(self):
        rows, won = vm.rows_from_log("|player|p1|A|1\n|turn|2")
        self.assertEqual((rows, won), ([], None))


class TestFit(unittest.TestCase):
    def _data(self, n, informative=True, seed=0):
        rng = np.random.RandomState(seed)
        X = np.zeros((n, vm.NF))
        X[:, 0] = rng.randint(-3, 4, n)
        X[:, 1] = X[:, 0] * 0.6 + rng.uniform(-1, 1, n)
        X[:, 3] = rng.randint(-2, 3, n)
        X[:, 4] = rng.randint(-1, 2, n)
        X[:, 5] = rng.randint(-4, 5, n)
        z = 0.5 * X[:, 0] + 1.2 * X[:, 1] - 0.4 * X[:, 3] - 0.9 * X[:, 4] + (0.35 * X[:, 5] if informative else 0)
        y = (rng.uniform(size=n) < 1 / (1 + np.exp(-z))).astype(float)
        g = np.arange(n) // 20
        return X, y, g

    def test_recovers_sensible_weights_and_turns_on(self):
        X, y, g = self._data(8000)
        res = vm.fit(X, y, g)
        self.assertTrue(res["on"], res)
        self.assertGreater(res["w"][1], 0.5)
        self.assertLess(res["w"][3], 0)
        self.assertGreater(res["unit"], 0)

    def test_stays_off_when_not_better_than_material(self):
        rng = np.random.RandomState(3)
        X = np.zeros((6000, vm.NF))
        X[:, 0] = rng.randint(-3, 4, 6000)
        X[:, 1] = X[:, 0] * 0.5
        z = 1.0 * X[:, 0]
        y = (rng.uniform(size=6000) < 1 / (1 + np.exp(-z))).astype(float)
        res = vm.fit(X + 0.0, y, np.arange(6000) // 20)
        self.assertFalse(res["on"])

    def test_too_little_data(self):
        X, y, g = self._data(300)
        self.assertFalse(vm.fit(X, y, g)["on"])


class TestModelFiles(unittest.TestCase):
    def tearDown(self):
        vm.ACTIVE = None

    def test_scan_saves_reads_once_and_reloads(self):
        d = tempfile.mkdtemp()
        rep = os.path.join(d, "replays")
        os.makedirs(rep)
        for k in range(5):
            p = os.path.join(rep, f"g{k}.log")
            with open(p, "w") as fh:
                fh.write(log(k % 2 == 0))
            os.utime(p, (1, 1))
        m = vm.ValueModel(d)
        self.assertEqual(m.scan([rep]), 5)
        self.assertEqual(m.scan([rep]), 0)
        self.assertFalse(m.on)                                 # far too few rows: stays off, says why
        self.assertIn("collecting data", m.report())
        m2 = vm.ValueModel(d)
        self.assertEqual(len(m2.seen), 5)

    def test_state_vec_matches_replay_features(self):
        from types import SimpleNamespace as NS
        mk = lambda hp, st="", b=None: NS(hp=hp, status=st, boosts=b or {})
        me = NS(mons=[mk(1.0, "", {"atk": 2}), mk(0.5)], act=0, spikes=0, unseen=0)
        foe = NS(mons=[mk(0.4, "par")], act=0, spikes=1, unseen=4)
        v = vm.state_vec(NS(me=me, foe=foe))
        i = {n: k for k, n in enumerate(vm.FEATURES)}
        self.assertEqual(v[i["alive"]], 2 - 5)
        self.assertAlmostEqual(v[i["hp_total"]], 1.5 - 4.4)
        self.assertEqual(v[i["active_paralysed"]], -1)
        self.assertEqual(v[i["boosts_offence"]], 2)

    def test_leaf_is_none_without_model(self):
        self.assertIsNone(vm.learned_leaf(object()))


if __name__ == "__main__":
    unittest.main()
