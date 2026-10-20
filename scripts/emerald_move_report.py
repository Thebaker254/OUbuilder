"""Write examples/noland_move_rules.txt: for EVERY move in the game, what the Emerald trainer AI (Basic / Strong / Expert) does with it.

It runs each move through the three real scripts in many different positions (HP, stat stages, status, types, speed, weather, spikes,
whether the move would KO, ...) and lists the score changes it saw per script. A move whose three columns are all "0" has no special
rule at all; "-10" means 'terrible in some position', '+4' means 'encouraged in some position'.

Usage:  python scripts/emerald_move_report.py [output path]
"""
import itertools
import os
import random
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
from ou_builder import emerald_ai as E            # noqa: E402
from ou_builder.brain import MonView, Situation   # noqa: E402
from ou_builder.calc import Combatant              # noqa: E402

TYPES = ["Normal", "Fire", "Water", "Electric", "Grass", "Ice", "Fighting", "Poison", "Ground", "Flying", "Psychic", "Bug", "Rock",
         "Ghost", "Dragon", "Dark", "Steel"]
STATS = {"hp": 300, "atk": 200, "def": 200, "spa": 200, "spd": 200, "spe": 200}


class FakeDex:
    def get_species(self, name):
        return {"abilities": ["Pressure"]}

    def get_move(self, name):
        raise KeyError(name)


def view(types, hp, status="", boosts=None, ability="Pressure", item="Leftovers", moves=()):
    c = Combatant("Fake", list(types), dict(STATS), 100, ability, item, list(moves))
    return MonView(c, hp_frac=hp, status=status, usable_moves=list(moves), boosts=dict(boosts or {}))


class Probe(E.Run):
    """Run whose damage answers are forced, so both 'can KO' and 'cannot', 'most powerful' and 'not' are visited."""
    ko = False
    strongest = True

    def can_faint(self, slot):
        gm = self.gm(self.considered)
        return gm.get("power", 0) >= 2 and self.ko

    def how_powerful(self, slot):
        gm = self.gm(self.considered)
        ign = {self.c[e] for e in E.IGNORED_POWER_EFFECTS if e in self.c}
        if gm.get("power", 0) > 1 and gm.get("effect") not in ign:
            return 2 if self.strongest else 1
        return 0


def main():
    out_path = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "..", "examples", "noland_move_rules.txt")
    d = E.data()
    if d is None:
        raise SystemExit("ou_builder/emerald_ai.json is missing: run scripts/build_emerald_ai.py first")
    inv_effect = {v: k for k, v in d["const"].items() if k.startswith("EFFECT_")}
    inv_type = {v: k[5:].title() for k, v in d["const"].items() if k.startswith("TYPE_") and not k.startswith("TYPE_MUL")}
    # one Showdown-style name per game move id
    names = {}
    for nm, gid in sorted(d["move_ids"].items()):
        names.setdefault(gid, nm)
    rng = random.Random(1)
    combos = []
    for (uhp, thp) in itertools.product((1.0, 0.65, 0.3), (1.0, 0.6, 0.2)):
        for (ut, tt) in (((("Normal",), ("Normal",))), (("Water",), ("Ground",)), (("Fire", "Flying"), ("Steel",)), (("Ghost",), ("Normal",)),
                         (("Electric",), ("Water", "Flying")), (("Poison",), ("Grass",))):
            for (ustat, tstat) in (("", ""), ("par", ""), ("", "slp"), ("", "psn")):
                for (ub, tb) in (({}, {}), ({"atk": 2, "spa": 2}, {"def": -3, "spd": -3}), ({"atk": -2}, {"atk": 3, "spe": 2}), ({}, {"def": -6, "evasion": 2})):
                    combos.append((uhp, thp, ut, tt, ustat, tstat, ub, tb))
    rng.shuffle(combos)
    combos = combos[:260]
    rows = []
    for gid, nm in sorted(names.items(), key=lambda kv: kv[1]):
        gm = d["moves"].get(gid, {})
        seen = {s: set() for s in E.SCRIPTS}
        for k, (uhp, thp, ut, tt, ustat, tstat, ub, tb) in enumerate(combos):
            me = view(ut, uhp, ustat, ub, moves=[nm])
            foe = view(tt, thp, tstat, tb)
            sit = Situation(me, foe, bench=[view(("Normal",), 1.0)], turn=1 + (k % 6), my_last_move="" if k % 2 else "protect",
                            foe_last_move="" if k % 3 else "earthquake", foe_used=("earthquake",) if k % 3 == 0 else (),
                            weather=("", "rain", "sun", "sandstorm", "hail")[k % 5], foe_spikes=k % 4, my_spikes=(k // 3) % 3,
                            foe_bench_alive=k % 6)
            for ko, strong in ((False, True), (True, True), (False, False)):
                r = Probe(sit, FakeDex(), random.Random(k), d)
                r.ko, r.strongest = ko, strong
                r.slots = [nm]
                r.faster = (k % 3 == 0) if k % 7 else None
                for s in E.SCRIPTS:
                    r.score[0] = 100
                    r.run_script(s, 0)
                    seen[s].add(r.score[0] - 100)
        rows.append((nm, inv_effect.get(gm.get("effect"), "?").replace("EFFECT_", ""), gm.get("power", 0),
                     inv_type.get(gm.get("type"), "?"), seen))

    def rng_txt(v):
        v = sorted(v)
        return "0" if v == [0] else ("%+d..%+d" % (v[0], v[-1]) if len(v) > 1 else "%+d" % v[0])
    lines = ["Pokemon Emerald trainer AI (Basic / Strong / Expert) - what it does with every move",
             "Source: pret/pokeemerald data/battle_ai_scripts.s. Noland (the Frontier Brain flag set) runs all three scripts on every move and",
             "plays the highest total (start 100). Columns: the lowest..highest score change each script gave that move over %d test positions" % len(combos),
             "(damage 'would KO' / 'would not' and 'strongest move' / 'not' were both forced). 0 = that script never changes the move.",
             "Hidden Power is Normal type with power 1 for the AI, as in the game.", "",
             f"{'move':<18} {'effect':<26} {'pow':>3} {'type':<9} {'Basic':>8} {'Strong':>8} {'Expert':>8}"]
    touched = 0
    for nm, eff, pw, ty, seen in rows:
        b, s, x = (rng_txt(seen[sc]) for sc in E.SCRIPTS)
        if (b, s, x) != ("0", "0", "0"):
            touched += 1
        lines.append(f"{nm:<18} {eff:<26} {pw:>3} {ty:<9} {b:>8} {s:>8} {x:>8}")
    lines.insert(6, f"{len(rows)} moves; {touched} of them get at least one rule from the three scripts in these positions.")
    with open(out_path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    print("wrote", os.path.abspath(out_path), len(rows), "moves,", touched, "with a rule")


if __name__ == "__main__":
    main()
