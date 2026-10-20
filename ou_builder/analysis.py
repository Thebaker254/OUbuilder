"""Threat matrix, type-chart report, and gap audit."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from .calc import CONDITIONAL, SELFKO, Combatant, best_damage, combatant_from_set, speed_cmp, type_multiplier
from .dex import TYPES, Dex
from .ids import to_id
from .sets import PokemonSet

WALL_MAX = 35.0        # % of HP the best move may do for the mon to count as a wall
CHECK_MIN = 50.0       # % the wall must deal back to count as a full check
REVENGE_KO = 100.0     # % needed (faster) to count as a revenge-killer

UTILITY = {"toxic", "thunderwave", "roar", "whirlwind", "willowisp", "glare", "hypnosis",
           "sleeppowder", "lovelykiss", "spore", "sing", "leechseed"}
ROLE_VALUE = {"check": 1.0, "wall+status": 0.85, "wall": 0.6, "revenge": 0.5, "": 0.0}


@dataclass
class Member:
    pset: PokemonSet
    comb: Combatant
    source: str = "usage-stats"

    @property
    def name(self) -> str:
        return self.comb.species


@dataclass
class ThreatInfo:
    name: str
    usage: float
    comb: Combatant
    variants: list = field(default_factory=list)   # [(label, Combatant)] from the set library


@dataclass
class Cell:
    t2m_move: str
    t2m_min: float
    t2m_max: float
    m2t_move: str
    m2t_min: float
    m2t_max: float
    faster: int
    role: str
    boom: float = 0.0   # max % from the threat's Explosion/Self-Destruct (a trade, scored separately)
    worst: str = ""     # label of the threat set that hurts the most (when a set library is loaded)
    score: Optional[float] = None   # mean value across the threat's sets

    @property
    def value(self) -> float:
        return self.score if self.score is not None else ROLE_VALUE[self.role]


def member_from_set(dex: Dex, pset: PokemonSet, source: str = "given") -> Member:
    return Member(pset, combatant_from_set(dex, pset), source)


def compute_cell(member: Combatant, threat: Combatant, dex: Dex) -> Cell:
    # Self-KO moves are trades, not repeatable damage: keep them out of wall/check logic.
    no_ko = lambda c: [m for m in c.moves if to_id(m) not in SELFKO and to_id(m) not in CONDITIONAL]
    t2m = best_damage(threat, member, dex, no_ko(threat))
    m2t = best_damage(member, threat, dex, no_ko(member))
    boom_moves = [m for m in threat.moves if to_id(m) in SELFKO]
    boom = best_damage(threat, member, dex, boom_moves).max_pct if boom_moves else 0.0
    fast = speed_cmp(member, threat)
    wall = t2m.max_pct <= WALL_MAX
    util = any(to_id(m) in UTILITY for m in member.moves)
    if wall and m2t.max_pct >= CHECK_MIN:
        role = "check"
    elif wall and util:
        role = "wall+status"
    elif wall:
        role = "wall"
    elif fast == 1 and m2t.max_pct >= REVENGE_KO:
        role = "revenge"
    else:
        role = ""
    return Cell(t2m.move, t2m.min_pct, t2m.max_pct, m2t.move, m2t.min_pct, m2t.max_pct, fast, role, boom)


def compute_cell_threat(member: Combatant, t: ThreatInfo, dex: Dex) -> Cell:
    """Matchup vs a threat. With a set library the threat is every common set of that
    species: damage numbers come from the worst set, the role from the average over sets."""
    if not t.variants:
        return compute_cell(member, t.comb, dex)
    cells = [(label, compute_cell(member, c, dex)) for label, c in t.variants]
    wl, w = max(cells, key=lambda x: (x[1].t2m_max, -x[1].m2t_max))
    mean = sum(c.value for _, c in cells) / len(cells)
    role = min(ROLE_VALUE, key=lambda r: abs(ROLE_VALUE[r] - mean))
    boom = max(c.boom for _, c in cells)
    return Cell(w.t2m_move, w.t2m_min, w.t2m_max, w.m2t_move, w.m2t_min, w.m2t_max, w.faster, role,
                boom, wl, mean)


def threat_matrix(members: list, threats: list, dex: Dex) -> list:
    rows = []
    for t in threats:
        cells = {m.name: compute_cell_threat(m.comb, t, dex) for m in members}
        best_name, best_cell = max(cells.items(), key=lambda kv: (kv[1].value, -kv[1].t2m_max))
        v = best_cell.value
        status = ("answered" if v >= 0.75 else "soft" if v >= 0.55 else
                  "revenge-only" if v >= 0.4 else "UNANSWERED")
        worst = max(cells.items(), key=lambda kv: kv[1].t2m_max)
        rows.append({"threat": t.name, "usage": t.usage, "cells": cells,
                     "best": (best_name, best_cell.role), "status": status,
                     "worst_hit": (worst[0], worst[1].t2m_max, worst[1].t2m_move),
                     "worst_label": worst[1].worst})
    return rows


def coverage_score(rows: list) -> float:
    tot = sum(r["usage"] for r in rows) or 1.0
    return sum(r["usage"] * max(c.value for c in r["cells"].values()) for r in rows) / tot


def type_table(members: list) -> dict:
    """{attack_type: [(member_name, multiplier), ...]}"""
    return {at: [(m.name, type_multiplier(m.comb.types, m.comb.ability, at)) for m in members]
            for at in TYPES}


@dataclass
class Finding:
    level: str  # "warn" | "info"
    text: str


def audit(members: list, rows: list, threats: list, stats, dex: Dex, roles=None) -> list:
    F = []
    moves = {m.name: {to_id(x) for x in m.pset.moves} for m in members}
    has = lambda mv: [n for n, ms in moves.items() if mv in ms]

    # Hazards / spin
    spikers, spinners = has("spikes"), has("rapidspin")
    spike_prev = stats.prevalence("spikes") if stats else 0.0
    if spikers:
        F.append(Finding("info", f"Spikes: {', '.join(spikers)}."))
    else:
        F.append(Finding("warn", "No Spikes setter. Spikes are a primary way ADV games are won; "
                                 "consider whether the team has another chip-damage plan."))
    if spike_prev >= 0.12 and not spinners:
        F.append(Finding("warn", f"Spikes are common (~{spike_prev * 100:.0f}% of teams carry a setter in the "
                                 "top 30) and the team has no Rapid Spin user."))
    elif spinners:
        ghosts = [t.name for t in threats if "Ghost" in t.comb.types]
        F.append(Finding("info", f"Rapid Spin: {', '.join(spinners)}."
                         + (f" Spin-blockers on the ladder: {', '.join(ghosts)}." if ghosts else "")))

    # Checklist (mirrors the ADV Team Tool's Checklist tab)
    rock_res = [m.name for m in members if type_multiplier(m.comb.types, m.comb.ability, "Rock") <= 0.5]
    grounded = [m.name for m in members
                if "Flying" not in m.comb.types and to_id(m.comb.ability) != "levitate"]
    F.append(Finding("info", f"Checklist: Rock resists: {len(rock_res)} ({', '.join(rock_res) or 'none'}). "
                             f"Spikes/Dugtrio-vulnerable: {len(grounded)} of {len(members)}. "
                             f"Rapid Spin: {'yes' if spinners else 'no'}."))
    if not rock_res:
        F.append(Finding("warn", "Checklist: nothing on the team resists Rock."))
    if len(grounded) >= 4 and not spinners:
        F.append(Finding("warn", f"Checklist: {len(grounded)} members take Spikes and can be trapped by "
                                 "Dugtrio, and there is no spinner."))
    for r in rows:
        if to_id(r["threat"]) in ("gengar", "zapdos", "suicune") and r["status"] in ("soft", "revenge-only"):
            F.append(Finding("warn", f"Checklist: only a {r['status']} answer to {r['threat']}."))

    # Trappers (Gen 3: Arena Trap hits grounded mons incl. Ghosts; Magnet Pull hits Steel)
    by_id = {to_id(t.name): t for t in threats}
    for tname, test, desc in (("dugtrio", lambda m: "Flying" not in m.comb.types and to_id(m.comb.ability) != "levitate",
                               "Arena Trap"),
                              ("magneton", lambda m: "Steel" in m.comb.types, "Magnet Pull")):
        t = by_id.get(tname)
        if not t:
            continue
        trapped = [m.name for m in members if test(m)]
        answers = [m.name for m in members
                   if (c := compute_cell(m.comb, t.comb, dex)).role in ("check", "revenge")
                   or c.m2t_min >= 100]
        if trapped and not answers:
            F.append(Finding("warn", f"{t.name} ({desc}) traps {', '.join(trapped)} and nothing on the team "
                                     "reliably answers it."))
        elif trapped:
            F.append(Finding("info", f"{t.name} traps {', '.join(trapped)}; answers: {', '.join(answers)}."))

    # Weather / status / phazing
    wx = [m.name for m in members if to_id(m.comb.ability) in ("sandstream", "drizzle", "drought")]
    if wx:
        F.append(Finding("info", f"Weather setter(s): {', '.join(wx)}."))
    wx_threats = [t.name for t in threats if to_id(t.comb.ability) in ("sandstream", "drizzle", "drought")]
    if wx_threats:
        F.append(Finding("info", f"Ladder weather setters: {', '.join(wx_threats)}."))
    if not has("toxic") and not has("thunderwave") and not has("willowisp"):
        F.append(Finding("info", "No Toxic / Thunder Wave / Will-O-Wisp on the team."))
    if not (has("roar") or has("whirlwind")):
        F.append(Finding("info", "No phazing (Roar/Whirlwind). Setup sweepers like Curse or Dragon Dance "
                                 "must be answered by raw damage."))

    # Unanswered / worst threats
    for r in rows:
        if r["status"] == "UNANSWERED":
            who, pct, mv = r["worst_hit"]
            lab = f", set: {r['worst_label']}" if r.get("worst_label") else ""
            F.append(Finding("warn", f"Unanswered: {r['threat']} ({r['usage'] * 100:.0f}% usage). "
                                     f"Hits {who} for up to {pct:.0f}% with {mv}{lab}."))
        elif r["status"] == "revenge-only":
            F.append(Finding("info", f"{r['threat']} only has a revenge-kill answer ({r['best'][0]})."))

    # Prediction / low-HP moves are not answers; say what they are for
    for m in members:
        carried = [x for x in m.pset.moves if to_id(x) in CONDITIONAL]
        if not carried:
            continue
        if any(to_id(x) == "focuspunch" for x in carried):
            punish = []
            for t in threats:
                try:
                    r = best_damage(m.comb, t.comb, dex, ["Focus Punch"])
                except KeyError:
                    continue
                if r.max_pct >= 50:
                    punish.append(f"{t.name} {r.max_pct:.0f}%")
            F.append(Finding("info", f"{m.name} carries Focus Punch: a prediction move (moves last, does nothing if "
                                     f"{m.name} is hit), so it is NOT counted as an answer to anything. Use it on the "
                                     f"turn the foe is expected to switch or to set up, e.g. against the switch-in. "
                                     f"Big hits on likely switch-ins: {', '.join(punish[:6]) or 'none of the top threats'}."))
        if any(to_id(x) in ("reversal", "flail") for x in carried):
            ids = {to_id(x) for x in m.pset.moves}
            miss = [n for n, ok in (("Endure", "endure" in ids), ("Salac Berry", to_id(m.pset.item) == "salacberry")) if not ok]
            sand_cancel = any(ids2 & {"raindance", "sunnyday", "hail"} for ids2 in moves.values())
            msg = (f"{m.name} carries Reversal/Flail: it only works at very low HP (Endure + Salac Berry), is not counted "
                   f"as an answer, and wants the opposing Tyranitar/sand gone first (Dugtrio helps) and a way to "
                   f"change the weather away from Sandstorm.")
            if miss:
                F.append(Finding("warn", msg + f" Missing: {', '.join(miss)}."))
            elif not sand_cancel:
                F.append(Finding("warn", msg + " No Rain Dance / Sunny Day / Hail on the team."))
            else:
                F.append(Finding("info", msg))

    # Roles from the teambuilding compendium (only when the table is loaded)
    if roles is not None:
        from .roles import missing_roles
        for key, level, msg in missing_roles([m.name for m in members], roles):
            F.append(Finding(level, f"Role gap: {msg}. Candidates are listed under '{key}' in the compendium "
                                    f"(run: role-gaps --team <file> --role \"{key.split(' / ')[-1]}\" to rank them)."))

    # Explosion trades
    for r in rows:
        ko = [n for n, c in r["cells"].items() if c.boom >= 100]
        if ko:
            F.append(Finding("info", f"{r['threat']} can trade with Explosion/Self-Destruct into: {', '.join(ko)}."))

    # Weakness stacking
    tt = type_table(members)
    for at, vals in tt.items():
        weak = [n for n, m in vals if m >= 2]
        res = [n for n, m in vals if m <= 0.5]
        if len(weak) >= 3 or (len(weak) >= 2 and not res):
            F.append(Finding("warn", f"{at}: weak ({', '.join(weak)}), resisted/immune: "
                                     f"{', '.join(res) or 'none'}."))

    # Pressure on defensive threats
    def bulk(t):
        s = t.comb.stats
        return min(s["hp"] * s["def"], s["hp"] * s["spd"])
    defensive = sorted(threats, key=bulk, reverse=True)[:6]
    for t in defensive:
        best = max(((m.name, compute_cell(m.comb, t.comb, dex).m2t_max) for m in members), key=lambda x: x[1])
        if best[1] < 40:
            F.append(Finding("warn", f"Little pressure on bulky {t.name}: best attack is "
                                     f"{best[0]} for {best[1]:.0f}%."))

    # Super-effective coverage of top threats
    from .dex import effectiveness
    uncovered = []
    for t in threats:
        hit = False
        for m in members:
            for mv in m.pset.moves:
                try:
                    mvd = dex.get_move(mv)
                except KeyError:
                    continue
                if mvd["category"] != "Status" and mvd["basePower"] > 0 and effectiveness(mvd["type"], t.comb.types) >= 2:
                    hit = True
        if not hit:
            uncovered.append(t.name)
    if uncovered:
        F.append(Finding("info", "No super-effective move against: " + ", ".join(uncovered) + "."))
    return F
