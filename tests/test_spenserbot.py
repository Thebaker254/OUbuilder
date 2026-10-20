"""Spenser v2 (spenserbot.py: Lanturn's team on the Claude engine)."""
import os
import random
import unittest
from dataclasses import replace

from ou_builder import brain, spenserbot
from ou_builder.brain import MonView, Situation, decide
from ou_builder.calc import combatant_from_set
from ou_builder.dex import Dex
from ou_builder.predict import Memory
from ou_builder.sets import parse_set, parse_team

HERE = os.path.dirname(__file__)
FULL_DEX = os.path.join(HERE, "..", "data", "dex.json")
TEAM = os.path.join(HERE, "..", "examples", "spenser_team.txt")
CLASSIC = os.path.join(HERE, "..", "examples", "spenser_team_classic.txt")    # the guide team: every Pokemon the scenarios need
SP = brain.PERSONAS["spenser"]


class Persona(unittest.TestCase):
    def test_spenser_keeps_lanturn(self):
        with open(TEAM) as fh:
            species = [s.species for s in parse_team(fh.read())]
        self.assertIn("Lanturn", species)
        self.assertEqual(len(species), 6)

    def test_team_has_a_rock_resist(self):
        """The live game vs skarmorius: a Dragon Dance Tyranitar swept all six with Rock Slide / Earthquake. Flygon (Rock resist, Ground
        immune) is back in the team, in Tyranitar's slot."""
        from ou_builder.dex import Dex, effectiveness
        dex = Dex.load(FULL_DEX) if os.path.exists(FULL_DEX) else None
        with open(TEAM) as fh:
            species = [s.species for s in parse_team(fh.read())]
        self.assertIn("Flygon", species)
        if dex is not None:
            self.assertTrue(any(effectiveness("Rock", dex.get_species(sp)["types"]) < 1 for sp in species))

    def test_routes_to_the_claude_engine(self):
        self.assertEqual(SP.script, "spenser")
        self.assertIn("lanturn", spenserbot.HANDLERS)
        self.assertEqual(brain.PERSONAS["spenser_classic"].script, "spenser_classic")


@unittest.skipUnless(os.path.exists(FULL_DEX), "needs data/dex.json")
class Scenarios(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dex = Dex.load(FULL_DEX)
        cls.sets = {}
        for path in (CLASSIC, TEAM, os.path.join(HERE, "..", "examples", "claude_team.txt")):
            with open(path) as fh:
                for s in parse_team(fh.read()):
                    cls.sets.setdefault(s.species.lower(), s)

    def ours(self, sp, hp=1.0, status=""):
        s = self.sets[sp]
        mv = [m.lower().replace(" ", "").replace("-", "").replace("[", "").replace("]", "") for m in s.moves]
        return MonView(combatant_from_set(self.dex, s), hp_frac=hp, status=status, usable_moves=mv)

    def foe(self, txt, hp=1.0, status=""):
        return MonView(combatant_from_set(self.dex, parse_set(txt)), hp_frac=hp, status=status, usable_moves=[])

    def decide(self, sit, mem=None):
        return decide(sit, self.dex, SP, random.Random(1), mem or Memory())

    BLISSEY = "Blissey @ Leftovers\nAbility: Natural Cure\nEVs: 4 HP / 252 Def / 252 SpA\nBold Nature\n- Seismic Toss\n- Ice Beam\n- Aromatherapy\n- Soft-Boiled\n"
    SWAMPERT = "Swampert @ Leftovers\nAbility: Torrent\nEVs: 252 HP / 252 Atk\nAdamant Nature\n- Earthquake\n- Rock Slide\n- Hydro Pump\n- Protect\n"

    def bench(self, *skip, **hp):
        return [self.ours(s, hp.get(s, 1.0)) for s in ("gengar", "gyarados", "blissey", "flygon", "skarmory", "lanturn") if s not in skip]

    def test_no_blissey_loop(self):
        """Live: Gengar Wisp/Taunt <-> Skarmory Protect against Blissey, over and over, while it Ice Beamed Gengar and Soft-Boiled each time the
        Taunt ran out. After the Taunt Gengar hands Blissey to someone who actually hurts it."""
        mem = Memory()
        g = self.ours("gengar", 0.8)
        sit = Situation(g, self.foe(self.BLISSEY, status="brn"), bench=self.bench("gengar"), foe_bench_alive=5, turn=3,
                        foe_used=("icebeam",), foe_last_move="icebeam")
        a = self.decide(sit, mem)
        self.assertEqual(a.name, "taunt")
        b = self.decide(replace(sit, turn=4, my_last_move="taunt"), mem)
        self.assertEqual(b.kind, "switch", b)
        self.assertNotEqual(b.name, "Skarmory")

    def test_lanturn_leaves_an_earthquake(self):
        lan = self.ours("lanturn")
        sit = Situation(lan, self.foe(self.SWAMPERT), bench=self.bench("lanturn"), foe_bench_alive=5, turn=3,
                        foe_used=("earthquake",), foe_last_move="earthquake")
        a = self.decide(sit)
        if a.name == "protect":                                # the guide's "Protect first before a planned switch"
            a = self.decide(replace(sit, turn=4, my_last_move="protect"))
        self.assertEqual(a.kind, "switch", a)

    TYRANITAR_DD = "Tyranitar @ Leftovers\nAbility: Sand Stream\nEVs: 252 Atk / 4 Def / 252 Spe\nJolly Nature\n- Dragon Dance\n- Rock Slide\n- Earthquake\n- Hidden Power Bug\n"
    SNORLAX = "Snorlax @ Leftovers\nAbility: Immunity\nEVs: 252 HP / 252 Atk / 4 SpD\nAdamant Nature\n- Curse\n- Double-Edge\n- Earthquake\n- Rest\n"

    def team_bench(self, skip):
        with open(TEAM) as fh:
            sets = {s.species.lower(): s for s in parse_team(fh.read())}
        out = []
        for sp, st in sets.items():
            if sp == skip:
                continue
            mv = [m.lower().replace(" ", "").replace("-", "").replace("[", "").replace("]", "") for m in st.moves]
            out.append(MonView(combatant_from_set(self.dex, st), hp_frac=1.0, status="", usable_moves=mv))
        return out

    def test_no_scouting_protect_into_a_setup_lead(self):
        """Live: Lanturn Protected turn 1 'before switching' and the Tyranitar lead got a free Dragon Dance (it then swept). Against a
        likely booster the switch goes straight in, to Flygon."""
        lan = self.ours("lanturn")
        sit = Situation(lan, self.foe(self.TYRANITAR_DD), bench=self.team_bench("lanturn"), foe_bench_alive=5, turn=1)
        a = self.decide(sit)
        self.assertNotEqual(a.name, "protect", a)

    def test_no_toxic_into_a_shown_immunity(self):
        """Live: Skarmory Toxiced an Immunity Snorlax twice."""
        sk = self.ours("skarmory", 0.7)
        sit = Situation(sk, self.foe(self.SNORLAX, hp=0.7), bench=self.bench("skarmory"), foe_bench_alive=5, turn=7, foe_used=("doubleedge",),
                        foe_spikes=3)
        for seed in range(5):
            a = decide(sit, self.dex, SP, random.Random(seed), Memory())
            self.assertNotEqual(a.name.lower(), "toxic", a)

    def test_gyarados_dances_on_a_weak_hitter(self):
        gy = self.ours("gyarados")
        sit = Situation(gy, self.foe(self.BLISSEY), bench=self.bench("gyarados"), foe_bench_alive=5, turn=5, foe_used=("seismictoss",))
        a = self.decide(sit)
        self.assertEqual(a.name, "dragondance", a)


if __name__ == "__main__":
    unittest.main()
