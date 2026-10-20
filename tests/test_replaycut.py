import json
import os
import tempfile
import unittest

from ou_builder import replaycut


class ReplayCut(unittest.TestCase):
    def test_prune_and_too_old(self):
        root = tempfile.mkdtemp()
        os.makedirs(os.path.join(root, "replays_pro"))
        os.makedirs(os.path.join(root, "data"))
        with open(os.path.join(root, replaycut.CUTOFF_FILE), "w") as fh:
            fh.write("# comment\n2025-10-01\n")
        for name, t in (("old", 1758000000), ("new", 1760000000), ("nodate", None)):
            with open(os.path.join(root, "replays_pro", name + ".json"), "w") as fh:
                json.dump({"uploadtime": t, "log": "|"}, fh)
        self.assertTrue(replaycut.too_old(1758000000, root))
        self.assertFalse(replaycut.too_old(1760000000, root))
        r = replaycut.prune(root, progress=lambda s: None)
        self.assertEqual((r["moved"], r["kept"], r["unknown"]), (1, 1, 1))
        self.assertEqual(sorted(os.listdir(os.path.join(root, "replays_pro"))), ["new.json", "nodate.json"])
        self.assertEqual(os.listdir(r["to"]), ["old.json"])


if __name__ == "__main__":
    unittest.main()
