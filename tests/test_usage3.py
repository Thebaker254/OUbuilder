import unittest

from ou_builder.usage3 import combine, label


class Usage3(unittest.TestCase):
    def test_combine(self):
        a = {"info": {"number of battles": 100}, "data": {"Tyranitar": {"Raw count": 10, "usage": 0.5, "Moves": {"rockslide": 8},
             "Checks and Counters": {"Swampert": {"n": 10, "p": 0.6, "d": 0.1}}}}}
        b = {"info": {"number of battles": 300}, "data": {"Tyranitar": {"Raw count": 30, "usage": 0.3, "Moves": {"rockslide": 20, "crunch": 5},
             "Checks and Counters": {"Swampert": {"n": 30, "p": 0.4, "d": 0.1}}}}}
        c = combine([a, b], ["2026-08", "2026-09"])
        t = c["data"]["Tyranitar"]
        self.assertEqual(t["Raw count"], 40)
        self.assertAlmostEqual(t["usage"], 0.35)
        self.assertEqual(t["Moves"], {"rockslide": 28, "crunch": 5})
        self.assertAlmostEqual(t["Checks and Counters"]["Swampert"]["p"], 0.45)
        self.assertEqual(c["info"]["number of battles"], 400)

    def test_label(self):
        self.assertEqual(label("x/gen3ou-1500_2026-07_to_2026-09.json"), "Jul-Sep 2026 (3 months)")
        self.assertEqual(label("x/2026-09_gen3ou-1500.json"), "Sep 2026")


if __name__ == "__main__":
    unittest.main()
