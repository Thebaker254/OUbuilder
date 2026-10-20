"""Moves that would fail or do nothing (doomed.py) and the re-Taunt rule, from the 18 Oct 2026 replays."""
import os
import random
import unittest
from dataclasses import replace

from ou_builder.agents import wish_pending
from ou_builder.brain import PERSONAS, MonView, Situation, decide
from ou_builder.calc import combatant_from_set
from ou_builder.dex import Dex
from ou_builder.doomed import doomed_moves
from ou_builder.globalrules import facts
from ou_builder.brain import Action
from ou_builder.predict import Memory
from ou_builder.sets import parse_set

DEX = Dex.load(os.path.join(os.path.dirname(__file__), "..", "data", "dex.json"))
P = PERSONAS["norman"]


def mon(species, moves, item="Leftovers", ability="", hp=1.0, status="", boosts=None, nature="Hardy"):
    txt = f"{species} @ {item}\nNature: {nature}\n" + (f"Ability: {ability}\n" if ability else "") + "".join(f"- {m}\n" for m in moves)
    c = combatant_from_set(DEX, parse_set(txt))
    return MonView(c, hp_frac=hp, status=status, usable_moves=list(moves), boosts=dict(boosts or {}))


class Doomed(unittest.TestCase):
    def test_blissey_vs_volt_absorb_jolteon(self):
        """Calm Mind at +6, Soft-Boiled at 99%, Thunderbolt into a shown Volt Absorb: all doomed, so it switches to the Ground type."""
        me = mon("Blissey", ["Thunderbolt", "Calm Mind", "Soft-Boiled"], hp=0.99, boosts={"spa": 6, "spd": 6})
        foe = mon("Jolteon", ["Thunderbolt", "Hidden Power"], ability="Volt Absorb")
        flygon = mon("Flygon", ["Earthquake", "Rock Slide"], item="Choice Band")
        sit = Situation(me, foe, bench=[flygon], turn=60)
        self.assertEqual(set(doomed_moves(sit, DEX)), {"thunderbolt", "calmmind", "softboiled"})
        a = decide(sit, DEX, P, random.Random(1), Memory())
        self.assertEqual((a.kind, a.name), ("switch", "Flygon"))

    def test_guessed_ability_does_not_count(self):
        me = mon("Blissey", ["Thunderbolt", "Ice Beam"])
        foe = mon("Jolteon", ["Thunderbolt"])
        foe = replace(foe, comb=replace(foe.comb, ability="Volt Absorb", meta={"ability_guess": True}))
        self.assertNotIn("thunderbolt", doomed_moves(Situation(me, foe), DEX))
        self.assertIn("thunderbolt", doomed_moves(Situation(me, mon("Swampert", ["Surf"])), DEX))   # a type immunity always counts

    def test_wish_taunt_seed_sub_pass(self):
        me = mon("Jirachi", ["Wish", "Taunt", "Body Slam", "Substitute"], hp=0.2)
        foe = mon("Snorlax", ["Earthquake"])
        sit = Situation(me, foe, my_wish_pending=True, foe_taunted=True)
        self.assertEqual(set(doomed_moves(sit, DEX)), {"wish", "taunt", "substitute"})
        a = decide(sit, DEX, P, random.Random(1), Memory())
        self.assertEqual(a.name, "Body Slam")
        cel = mon("Celebi", ["Leech Seed", "Baton Pass", "Giga Drain"])
        sit = Situation(cel, mon("Blissey", ["Seismic Toss"]), bench=[], foe_seeded=True, can_switch=False)
        self.assertEqual(set(doomed_moves(sit, DEX)), {"leechseed", "batonpass"})

    def test_cleric_and_status(self):
        me = mon("Blissey", ["Aromatherapy", "Toxic", "Seismic Toss"])
        sit = Situation(me, mon("Skarmory", ["Drill Peck"]), bench=[mon("Snorlax", ["Return"])])
        self.assertEqual(set(doomed_moves(sit, DEX)), {"aromatherapy", "toxic"})         # nobody statused; Steel cannot be poisoned
        sit = replace(sit, bench=[mon("Snorlax", ["Return"], status="par")], foe=mon("Zapdos", ["Thunderbolt"]))
        self.assertEqual(doomed_moves(sit, DEX), {})

    def test_nothing_left_and_no_switch_keeps_a_move(self):
        me = mon("Blissey", ["Soft-Boiled"], hp=1.0)
        sit = Situation(me, mon("Jolteon", ["Thunderbolt"]), bench=[], can_switch=False)
        a = decide(sit, DEX, P, random.Random(1), Memory())
        self.assertIsNotNone(a)

    def test_switch_off(self):
        me = mon("Blissey", ["Soft-Boiled", "Seismic Toss"], hp=1.0)
        sit = Situation(me, mon("Snorlax", ["Return"]))
        off = replace(P, off=("doomed",))
        self.assertIn("softboiled", doomed_moves(sit, DEX))
        self.assertIsNotNone(decide(sit, DEX, off, random.Random(1), Memory()))


class WishLog(unittest.TestCase):
    def test_pending_only_the_turn_after(self):
        base = ["|turn|9", "|move|p1a: Jirachi|Wish|p1a: Jirachi", "|upkeep", "|turn|10"]
        self.assertTrue(wish_pending(base, "p1"))
        self.assertFalse(wish_pending(base, "p2"))
        self.assertFalse(wish_pending(base + ["|-heal|p1a: Jirachi|80/100|[from] move: Wish", "|turn|11"], "p1"))
        self.assertFalse(wish_pending(["|turn|9", "|move|p1a: Jirachi|Wish|p1a: Jirachi|[still]", "|-fail|p1a: Jirachi", "|turn|10"], "p1"))


class Retaunt(unittest.TestCase):
    def test_status_moves_lose_to_a_faster_taunter(self):
        me = mon("Snorlax", ["Curse", "Return", "Rest"])
        foe = mon("Skarmory", ["Taunt", "Hidden Power"], nature="Jolly")
        ranked = [Action("move", "Curse", 0.5), Action("move", "Return", 0.4)]
        out = facts(ranked, Situation(me, foe, foe_used=("taunt", "hiddenpower")), DEX, P, Memory())
        self.assertEqual(out[0].name, "Return")
        out = facts(ranked, Situation(me, foe, foe_used=("hiddenpower",)), DEX, P, Memory())
        self.assertEqual(out[0].name, "Curse")


if __name__ == "__main__":
    unittest.main()


class ProtectCycle(unittest.TestCase):
    def test_alternating_protect_is_expected(self):
        from ou_builder.globalrules import protect_cycle
        me = mon("Snorlax", ["Curse", "Return", "Rest"])
        foe = mon("Swampert", ["Protect", "Earthquake"])
        mem = Memory()
        seq = ["earthquake", "protect", "earthquake", "protect", "earthquake"]
        got = []
        for t, m in enumerate(seq, start=10):
            got.append(protect_cycle(Situation(me, foe, turn=t, foe_last_move=m), mem))
        self.assertEqual(got, [False, False, False, False, True])
        ranked = [Action("move", "Return", 0.5), Action("move", "Curse", 0.35)]
        out = facts(ranked, Situation(me, foe, turn=15, foe_last_move="protect"), DEX, P, mem)
        self.assertEqual(out[0].name, "Return")                   # it just Protected: it attacks now
        mem2 = Memory()
        for t, m in enumerate(seq, start=10):
            out = facts(ranked, Situation(me, foe, turn=t, foe_last_move=m), DEX, P, mem2)
        self.assertEqual(out[0].name, "Curse")
