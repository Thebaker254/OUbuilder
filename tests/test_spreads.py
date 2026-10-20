import unittest

from ou_builder.spreads import spreads


class Spreads(unittest.TestCase):
    def test_sources(self):
        r = spreads(".", "tyranitar")
        self.assertEqual(set(r), {"smogon", "sets", "teams", "samples"})
        self.assertTrue(r["sets"])
        s = r["sets"][0]
        self.assertEqual(set(s["evs"]), {"hp", "atk", "def", "spa", "spd", "spe"})
        self.assertTrue(s["labels"])


if __name__ == "__main__":
    unittest.main()
