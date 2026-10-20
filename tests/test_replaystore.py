import os, sys, tempfile, time, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from ou_builder import replaystore as rs


class Fake:
    """A model that has read a given set of replay keys."""
    def __init__(self, root, read_abs=True):
        self.root, self.seen, self.read_abs = root, set(), read_abs
        self.saved = 0

    def read_all(self, kind):
        for mt, size, path, folder in rs.list_replays(self.root):
            k = rs._keys(self.root, path, size)
            self.seen.add(k[kind])

    def save(self):
        self.saved += 1


def make(root, folder, n, start=1000.0, size=60, tag=""):
    d = os.path.join(root, folder)
    os.makedirs(d, exist_ok=True)
    for i in range(n):
        p = os.path.join(d, f"{folder}{tag}-{i:03d}.html")
        with open(p, "w") as fh:
            fh.write(("|player|p1|BotGreedy|1|\n|player|p2|BotNoland|2|\n" + "x" * size)[:size])
        os.utime(p, (start + i, start + i))


class Prune(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.root = os.path.join(self.tmp, "replays")
        make(self.root, "ev1x1", 10, 1000)
        make(self.root, "spenser", 10, 2000)
        make(self.root, "manual", 5, 10)
        self.foe, self.val = Fake(self.root), Fake(self.root)
        self.foe.read_all("foe")
        self.val.read_all("abs")
        self.models = {"foe": self.foe, "value": self.val, "spen": None}

    def left(self, folder):
        d = os.path.join(self.root, folder)
        return len(os.listdir(d)) if os.path.isdir(d) else 0

    def test_keeps_the_newest_and_deletes_the_rest(self):
        n, freed, unread = rs.prune(self.root, 5, self.models, set(), print, quiet_secs=0)
        self.assertEqual((n, freed, unread), (15, 15 * 60, 0))          # 20 bot replays, 5 kept; manual is never counted
        self.assertEqual(self.left("spenser"), 5)                       # the newest five are all Spenser's
        self.assertEqual(self.left("ev1x1"), 0)                         # an emptied folder is removed
        self.assertEqual(self.left("manual"), 5)

    def test_named_bots_keep_their_newest_even_past_the_limit(self):
        n, _, _ = rs.prune(self.root, 3, self.models, {"ev1x1"}, print, quiet_secs=0)
        self.assertEqual(self.left("ev1x1"), 10)                        # protected folder: 10 < PROTECT_EACH
        self.assertEqual(self.left("spenser"), 3)

    def test_only_replays_every_model_has_read_are_deleted(self):
        make(self.root, "spenser", 3, 5000, tag="new")                             # three new replays nobody has read
        n, _, unread = rs.prune(self.root, 1, self.models, set(), print, quiet_secs=0)
        self.assertEqual(unread, 2)                                     # 1 newest is kept by the limit, the other 2 are unread -> left alone
        self.assertEqual(self.left("spenser"), 3)                       # ... and the 10 old read ones are gone
        self.assertEqual(self.left("ev1x1"), 0)

    def test_forgets_deleted_files_in_the_models(self):
        before = len(self.foe.seen)
        n, _, _ = rs.prune(self.root, 5, self.models, set(), print, quiet_secs=0)
        self.assertEqual(len(self.foe.seen), before - n)
        self.assertEqual(len(self.val.seen), before - n)

    def test_keep_zero_deletes_nothing_and_new_files_are_left_alone(self):
        self.assertEqual(rs.prune(self.root, 0, self.models, set(), print), (0, 0, 0))
        self.assertEqual(rs.prune(self.root, 1, self.models, set(), print, quiet_secs=10 ** 12)[0], 0)

    def test_dry_run_deletes_nothing(self):
        n, _, _ = rs.prune(self.root, 5, self.models, set(), print, quiet_secs=0, dry_run=True)
        self.assertEqual(n, 15)
        self.assertEqual(self.left("ev1x1"), 10)


class Cycle(unittest.TestCase):
    def test_cycle_digests_then_prunes_and_saves(self):
        tmp = tempfile.mkdtemp()
        root = os.path.join(tmp, "replays")
        make(root, "greedy", 8, 1000)
        order = []

        class M(Fake):
            def scan(self, folder, *a, **k):
                order.append("scan")
                self.read_all("foe")
                return 8

        class V(Fake):
            def scan(self, folders, *a, **k):
                order.append("scan")
                self.read_all("abs")
                return 8
        foe, val = M(root), V(root)
        msg = rs.cycle(tmp, {"foe": foe, "value": val, "spen": None}, [(root, 1.0, True)], 3, print, set())
        self.assertEqual(order, ["scan", "scan"])
        self.assertEqual(len(os.listdir(os.path.join(root, "greedy"))), 3)   # read by every model, so all but the newest 3 are deleted
        self.assertIn("kept", msg)
        self.assertGreaterEqual(foe.saved, 1)


if __name__ == "__main__":
    unittest.main()


class HumanGames(unittest.TestCase):
    def test_games_against_people_are_never_deleted(self):
        tmp = tempfile.mkdtemp()
        root = os.path.join(tmp, "replays")
        make(root, "greedy", 6, 1000)
        p = os.path.join(root, "greedy", "greedy-000.html")                 # the oldest: a game a person played
        with open(p, "w") as fh:
            fh.write("|player|p1|BotGreedy|1|\n|player|p2|thebakerbro|2|\n" + "x" * 20)
        os.utime(p, (500, 500))
        foe = Fake(root)
        foe.read_all("foe")
        n, _, _ = rs.prune(root, 1, {"foe": foe}, set(), print, quiet_secs=0)
        self.assertTrue(os.path.exists(p))
        self.assertEqual(n, 4)                                              # 6 files: 1 newest kept, the human game kept, 4 deleted
        self.assertEqual(rs.prune.last_human, 1)
