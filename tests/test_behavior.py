import unittest

from ou_builder.behavior import Beh, read_behavior

LOG = """|player|p1|A|1
|player|p2|B|1
|start
|switch|p1a: Tyranitar|Tyranitar, F|100/100
|switch|p2a: Zapdos|Zapdos|100/100
|turn|1
|switch|p1a: Swampert|Swampert, F|100/100
|move|p2a: Zapdos|Thunderbolt|p1a: Swampert
|-immune|p1a: Swampert
|turn|2
|switch|p2a: Blissey|Blissey, F|100/100
|move|p1a: Swampert|Earthquake|p2a: Blissey
|turn|3
|move|p1a: Swampert|Earthquake|p2a: Blissey
|-damage|p2a: Blissey|0 fnt
|faint|p2a: Blissey
|switch|p2a: Zapdos|Zapdos|100/100
|turn|4
|move|p2a: Zapdos|Hidden Power|p1a: Swampert
|-damage|p1a: Swampert|0 fnt
|faint|p1a: Swampert
|switch|p1a: Tyranitar|Tyranitar, F|100/100
|turn|5
|move|p1a: Tyranitar|Rock Slide|p2a: Zapdos
|win|A
"""


class Behavior(unittest.TestCase):
    def test_stints(self):
        g = read_behavior(LOG)
        self.assertEqual(g["leads"], {"p1": "tyranitar", "p2": "zapdos"})
        self.assertEqual(g["winner"], "p1")
        sw = g["sides"]["p1"]["swampert"]["stints"][0]
        self.assertEqual((sw["how"], sw["on"], sw["took"]), ("switch", "zapdos", "Thunderbolt"))
        self.assertEqual(sw["acts"], ["move:Earthquake", "move:Earthquake"])
        self.assertEqual(sw["kos"], 1)
        self.assertEqual(sw["out"], "fainted")
        ttar = g["sides"]["p1"]["tyranitar"]["stints"]
        self.assertEqual(ttar[0]["acts"], ["switch:swampert"])
        self.assertEqual((ttar[0]["out"], ttar[0]["out_to"], ttar[0]["out_vs"]), ("switched", "swampert", "zapdos"))
        self.assertEqual(ttar[1]["how"], "ko")
        self.assertEqual(g["sides"]["p2"]["blissey"]["stints"][0]["took"], "Earthquake")

    def test_entry(self):
        b = Beh()
        b.add(read_behavior(LOG))
        e = b.entry("tyranitar")
        self.assertEqual(e["lead"], 1.0)
        self.assertEqual(e["lead_first"][0][0], "switch out")
        self.assertEqual(e["vs_lead"][0][0], "zapdos")
        self.assertEqual(b.entry("swampert")["on"][0][0], "zapdos")


if __name__ == "__main__":
    unittest.main()
