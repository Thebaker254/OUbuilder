import unittest

from ou_builder import learnset


class Learnset(unittest.TestCase):
    def test_groups_and_order(self):
        r = learnset.rows(".", "tyranitar")["rows"]
        ids = [x["id"] for x in r]
        groups = [x["group"] for x in r]
        self.assertEqual(groups, sorted(groups, key=["used", "moves", "useless"].index))
        used = [x for x in r if x["group"] == "used"]
        if used:
            self.assertEqual([x["use"] for x in used], sorted((x["use"] for x in used), reverse=True))
        self.assertIn("hiddenpowerbug", ids)
        self.assertNotIn("hiddenpower", ids)
        by = {x["id"]: x for x in r}
        self.assertEqual(by["hyperbeam"]["group"], "useless")           # recharge
        self.assertEqual(by["hiddenpowerfire"]["cat"], "Special")
        self.assertTrue(by["earthquake"]["pp"])

    def test_rules(self):
        sp = {"baseStats": {"hp": 50}, "types": ["Normal"], "abilities": []}
        self.assertFalse(learnset.usable("counter", sp, set(), {"category": "Physical", "basePower": 0}, {}))
        self.assertFalse(learnset.usable("selfdestruct", sp, {"explosion"}, {"category": "Physical", "basePower": 200}, {}))
        self.assertTrue(learnset.usable("selfdestruct", sp, set(), {"category": "Physical", "basePower": 200}, {}))
        self.assertTrue(learnset.usable("spore", sp, set(), {"category": "Status", "basePower": 0}, {}))
        self.assertFalse(learnset.usable("growl", sp, set(), {"category": "Status", "basePower": 0}, {}))

    def test_smeargle_sketches_everything(self):
        r = learnset.rows(".", "smeargle")["rows"]
        self.assertGreater(len(r), 300)
        self.assertNotIn("struggle", [x["id"] for x in r])


if __name__ == "__main__":
    unittest.main()
