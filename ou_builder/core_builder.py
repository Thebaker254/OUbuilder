"""Core + team builder.

Pipeline (mirrors the manual process):
  1. find the anchor's top checks (usage stats, padded with damage-calc results)
  2. candidate pool = anchor's top teammates + top-usage species
  3. check-the-check: which candidates answer each of the anchor's checks
  4. enumerate 2-3 mon cores and score them against the top-N ladder threats
  5. greedily fill the remaining slots, with gap-audit role bonuses
"""
from __future__ import annotations

import os

import itertools
from dataclasses import dataclass, field
from typing import Optional

from .analysis import (Finding, Member, ThreatInfo, audit, compute_cell, compute_cell_threat,
                       coverage_score, member_from_set, threat_matrix)
from .calc import combatant_from_set
from .setlib import SetLibrary, best_matching_set, pick_set, remember_sets
from .calc import Combatant, type_multiplier
from .dex import TYPES, Dex
from .ids import to_id
from .sets import PokemonSet
from .stats import UsageStats
from .lead import choose_lead
from .stats_sets import standard_set, threat_combatant

WEIGHTS = dict(coverage=0.50, checks=0.25, synergy=0.12, defense=0.13)


@dataclass
class BuildConfig:
    n_threats: int = 20
    n_checks: int = 5
    n_teammates: int = 12
    pool_size: int = 18
    team_size: int = 6
    spin_needed_prevalence: float = 0.12
    max_selfko: int = 2
    roles: object = None          # roles.Roles loaded from the compendium (optional)
    avoid: set = field(default_factory=set)   # species ids the pool must not use (forces more varied teams)
    lead: str = "auto"            # "auto" (best opener by matchup score), "anchor", or a Pokemon name


@dataclass
class CheckInfo:
    name: str
    source: str
    detail: str
    comb: Combatant


@dataclass
class BuildResult:
    anchor: Member
    anchor_in_stats: bool
    threats: list
    checks: list
    links: dict
    pair_rank: list
    core_rank: list
    team: list
    rows: list
    findings: list
    notes: list
    meta: dict
    coverage: float = 0.0
    lib_info: str = ""
    alternatives: list = field(default_factory=list)


class Cast:
    """Caches Members / threat Combatants derived from usage stats."""

    def __init__(self, dex: Dex, stats: UsageStats, lib: Optional[SetLibrary] = None):
        self.dex, self.stats, self.lib = dex, stats, lib
        self._m, self._t = {}, {}

    def member(self, name: str) -> Optional[Member]:
        k = to_id(name)
        if k not in self._m:
            e, m = self.stats.get(name), None
            if e and self.dex.has_species(e.name):
                try:
                    lib_sets = self.lib.sets_for(e.name) if self.lib else []
                    if lib_sets:
                        m = member_from_set(self.dex, pick_set(lib_sets, e, remember=False), "ladder set")
                    else:
                        m = member_from_set(self.dex, standard_set(e), "usage-stats")
                except KeyError:
                    m = None
            self._m[k] = m
        return self._m[k]

    def threat(self, name: str) -> Optional[Combatant]:
        k = to_id(name)
        if k not in self._t:
            e = self.stats.get(name)
            self._t[k] = threat_combatant(self.dex, e) if e else None
        return self._t[k]


class Scorer:
    def __init__(self, anchor: str, members: dict, threats: list, checks: list, stats: UsageStats,
                 dex: Dex, cfg: BuildConfig):
        self.anchor, self.members, self.threats, self.checks = anchor, members, threats, checks
        self.stats, self.cfg = stats, cfg
        tot = sum(t.usage for t in threats) or 1.0
        self.tw = {t.name: t.usage / tot for t in threats}
        self.cell = {(m, t.name): compute_cell_threat(mem.comb, t, dex)
                     for m, mem in members.items() for t in threats}
        self.ccell = {(m, k.name): compute_cell(mem.comb, k.comb, dex)
                      for m, mem in members.items() for k in checks}
        self._mate = {}
        names = list(members)
        for a, b in itertools.combinations(names, 2):
            self._mate[frozenset((a, b))] = self._mate_norm(a, b)
        self.by_name = {to_id(t.name): t for t in threats}
        self.spin_needed = False
        self.rock_needed = False
        self.anchor_weak = [t for t in TYPES if
                            type_multiplier(members[anchor].comb.types, members[anchor].comb.ability, t) >= 2]

    def _mate_norm(self, x: str, y: str) -> float:
        best = 0.0
        for a, b in ((x, y), (y, x)):
            e = self.stats.get(a)
            tm = e.teammates() if e else []
            if not tm or tm[0][1] <= 0:
                continue
            for n, v in tm:
                if to_id(n) == to_id(b):
                    best = max(best, max(v, 0) / tm[0][1])
                    break
        return best

    def coverage(self, names) -> float:
        return sum(self.tw[t.name] * max(self.cell[(m, t.name)].value for m in names) for t in self.threats)

    def check_cover(self, names) -> float:
        others = [m for m in names if m != self.anchor]
        if not self.checks or not others:
            return 0.0
        return sum(max(self.ccell[(m, k.name)].value for m in others) for k in self.checks) / len(self.checks)

    def synergy(self, names) -> float:
        pairs = list(itertools.combinations(names, 2))
        return sum(self._mate[frozenset(p)] for p in pairs) / len(pairs) if pairs else 0.0

    def defense(self, names):
        """(fraction of anchor weaknesses covered by a partner, stacking penalty)"""
        others = [m for m in names if m != self.anchor]
        covered = 0
        for t in self.anchor_weak:
            if any(type_multiplier(self.members[o].comb.types, self.members[o].comb.ability, t) <= 0.5
                   for o in others):
                covered += 1
        frac = covered / len(self.anchor_weak) if self.anchor_weak else 1.0
        pen = 0.0
        for t in TYPES:
            weak = sum(1 for m in names
                       if type_multiplier(self.members[m].comb.types, self.members[m].comb.ability, t) >= 2)
            pen += max(0, weak - 1) * 0.03 + (0.08 if weak >= 3 else 0.0)
        return frac, pen

    def role_bonus(self, names, spin_needed: bool) -> float:
        mv = [{to_id(x) for x in self.members[n].pset.moves} for n in names]
        b = 0.0
        if spin_needed and any("rapidspin" in m for m in mv):
            b += 0.06
        if any("spikes" in m for m in mv):
            b += 0.03
        selfko = sum(1 for m in mv if m & {"explosion", "selfdestruct"})
        b -= 0.05 * max(0, selfko - self.cfg.max_selfko)
        return b

    def unmet(self, names) -> list:
        """Hard team requirements that the weighted score is too forgiving about."""
        mem = [self.members[n] for n in names]
        mv = [{to_id(x) for x in m.pset.moves} for m in mem]
        out = []
        grounded = sum(1 for m in mem if "Flying" not in m.comb.types and to_id(m.comb.ability) != "levitate")
        if self.spin_needed and grounded >= 3 and not any("rapidspin" in x for x in mv):
            out.append("a Rapid Spin user")
        if self.rock_needed and not any(type_multiplier(m.comb.types, m.comb.ability, "Rock") <= 0.5 for m in mem):
            out.append("a Rock resist")
        for tname, trapped_test in (("dugtrio", lambda m: "Flying" not in m.comb.types and to_id(m.comb.ability) != "levitate"),
                                    ("magneton", lambda m: "Steel" in m.comb.types)):
            t = self.by_name.get(tname)
            if t is None or t.usage < 0.08:
                continue
            if not any(trapped_test(m) for m in mem):
                continue
            answered = any(self.cell[(n, t.name)].role in ("check", "revenge") or self.cell[(n, t.name)].m2t_min >= 100
                           for n in names)
            if not answered:
                out.append(f"an answer to {t.name}")
        return out

    def score(self, names, spin_needed=False):
        cov, chk, syn = self.coverage(names), self.check_cover(names), self.synergy(names)
        dfrac, pen = self.defense(names)
        bonus = self.role_bonus(names, spin_needed)
        total = (WEIGHTS["coverage"] * cov + WEIGHTS["checks"] * chk + WEIGHTS["synergy"] * syn
                 + WEIGHTS["defense"] * dfrac - pen + bonus)
        return total, dict(coverage=cov, checks=chk, synergy=syn, defense=dfrac, stacking_penalty=pen,
                           role_bonus=bonus)


VR_WEIGHT = 0.5          # share of the threat ranking that comes from the players' Viability Rankings (data/vr); the rest is ladder usage


def threat_order(stats: UsageStats, vr_rel: Optional[dict] = None, vr_weight: float = VR_WEIGHT, pool: int = 80) -> list:
    """[(entry, weight)] best first. weight = (1 - vr_weight) x usage / top usage + vr_weight x VR relevance (0..1 each), so a
    Pokemon tournament players expect (Dugtrio, Claydol, Registeel) counts even where the ladder under-uses it. Without VR data: usage."""
    ranked = list(stats.ranked())
    if not ranked:
        return []
    top = max(e.usage for e in ranked) or 1.0
    if not vr_rel or vr_weight <= 0:
        return [(e, e.usage) for e in ranked]
    by_id = {to_id(e.name): e for e in ranked}
    cand = {to_id(e.name) for e in ranked[:pool]} | {sid for sid, r in vr_rel.items() if r > 0.05 and sid in by_id}
    scored = [(by_id[sid], (1 - vr_weight) * by_id[sid].usage / top + vr_weight * vr_rel.get(sid, 0.0)) for sid in cand]
    scored.sort(key=lambda x: -x[1])
    return [(e, w * top) for e, w in scored]                  # back on the usage scale, so threat weights read the same as before


def _vr_relevance() -> dict:
    try:
        from . import vr
        return vr.current_relevance(vr.cached(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
    except Exception:
        return {}


def pick_threats(dex: Dex, stats: UsageStats, n: int, exclude_ids: set,
                 lib: Optional[SetLibrary] = None, vr_weight: Optional[float] = None) -> list:
    """The n threats a team is built against: ladder usage blended with the players' Viability Rankings (VR_WEIGHT)."""
    out = []
    w = VR_WEIGHT if vr_weight is None else vr_weight
    for e, weight in threat_order(stats, _vr_relevance() if w > 0 else None, w):
        if to_id(e.name) in exclude_ids:
            continue
        c = threat_combatant(dex, e)
        if c is None:
            continue
        variants = []
        for s in (lib.sets_for(e.name) if lib else []):
            try:
                variants.append((s.nickname or s.species, combatant_from_set(dex, s)))
            except KeyError:
                continue
        out.append(ThreatInfo(e.name, weight, c, variants))
        if len(out) >= n:
            break
    return out


def find_anchor_checks(anchor: Member, entry, threats: list, cast: Cast, dex: Dex, n: int) -> list:
    out, seen = [], {to_id(anchor.name)}
    if entry:
        for name, score, p, d, cnt in entry.checks(25):
            if to_id(name) in seen:
                continue
            c = cast.threat(name)
            if c is None:
                continue
            seen.add(to_id(name))
            out.append(CheckInfo(c.species, "usage stats",
                                 f"KOs/forces out {p * 100:.0f}% of the time (lower bound {score * 100:.0f}%)", c))
            if len(out) >= n:
                return out
    scored = []
    for t in threats:
        if to_id(t.name) in seen:
            continue
        cell = compute_cell_threat(anchor.comb, t, dex)
        if cell.m2t_max <= 45 and cell.t2m_max >= 40:
            scored.append((cell.t2m_max - cell.m2t_max, t, cell))
    for _, t, cell in sorted(scored, key=lambda x: -x[0]):
        out.append(CheckInfo(t.name, "damage calc",
                             f"hits {anchor.name} for up to {cell.t2m_max:.0f}% ({cell.t2m_move}); "
                             f"takes at most {cell.m2t_max:.0f}% back", t.comb))
        if len(out) >= n:
            break
    return out


def build_team(anchor_set: PokemonSet, stats: UsageStats, dex: Dex, cfg: Optional[BuildConfig] = None,
               lib: Optional[SetLibrary] = None) -> BuildResult:
    cfg = cfg or BuildConfig()
    notes = []
    anchor = member_from_set(dex, anchor_set, "anchor")
    warn = anchor_set.hidden_power_warning()
    if warn:
        notes.append(warn)
    entry = stats.get(anchor.name)
    if entry is None:
        notes.append(f"{anchor.name} has no entry in these usage stats. Falling back to damage-calc-based "
                     "checks and a usage-ranked candidate pool (no teammate/check statistics).")
    cast = Cast(dex, stats, lib)
    threats = pick_threats(dex, stats, cfg.n_threats, {to_id(anchor.name)}, lib)
    checks = find_anchor_checks(anchor, entry, threats, cast, dex, cfg.n_checks)

    pool = []

    def add(name):
        e = stats.get(name)
        if not e or to_id(e.name) == to_id(anchor.name) or any(to_id(e.name) == to_id(p) for p in pool):
            return
        if to_id(e.name) in cfg.avoid:
            return
        if cast.member(e.name) is not None:
            pool.append(e.name)

    if entry:
        for name, _ in entry.teammates(cfg.n_teammates):
            add(name)
    for e in stats.ranked():
        if len(pool) >= cfg.pool_size:
            break
        add(e.name)

    members = {anchor.name: anchor}
    members.update({n: cast.member(n) for n in pool})
    scorer = Scorer(anchor.name, members, threats, checks, stats, dex, cfg)
    spin_needed = stats.prevalence("spikes") >= cfg.spin_needed_prevalence
    scorer.spin_needed = spin_needed
    scorer.rock_needed = stats.prevalence("rockslide") >= cfg.spin_needed_prevalence

    links = {}
    for k in checks:
        ke = stats.get(k.name)
        stat_scores = {to_id(n): s for n, s, *_ in (ke.checks() if ke else [])}
        rows = []
        for c in pool:
            if to_id(c) == to_id(k.name):
                continue
            cell = scorer.ccell[(c, k.name)]
            ss = stat_scores.get(to_id(c))
            if cell.role in ("check", "wall+status", "wall") or (ss is not None and ss > 0.3):
                rows.append({"candidate": c, "stat_score": ss, "calc_role": cell.role or "-",
                             "takes": cell.t2m_max, "deals": cell.m2t_max})
        rows.sort(key=lambda r: -(scorer.ccell[(r["candidate"], k.name)].value + (r["stat_score"] or 0)))
        links[k.name] = rows

    pair_rank = sorted(((scorer.score([anchor.name, c], spin_needed), [anchor.name, c]) for c in pool),
                       key=lambda x: -x[0][0])
    core_rank = sorted(((scorer.score([anchor.name, a, b], spin_needed), [anchor.name, a, b])
                        for a, b in itertools.combinations(pool, 2)), key=lambda x: -x[0][0])
    chosen = list(core_rank[0][1]) if core_rank else [anchor.name] + pool[:2]
    while len(chosen) < cfg.team_size:
        cands = [c for c in pool if c not in chosen]
        if not cands:
            break
        best = max(cands, key=lambda c: scorer.score(chosen + [c], spin_needed)[0])
        chosen.append(best)

    chosen, swaps = repair_team(chosen, pool, scorer, anchor.name, spin_needed)
    notes += swaps
    left = scorer.unmet(chosen)
    if left:
        notes.append("Could not satisfy with the candidate pool: " + ", ".join(left) + ".")
    team = [anchor] + [members[n] for n in chosen if n != anchor.name]
    team = settle_options(team, threats, dex)
    rows = threat_matrix(team, threats, dex)
    findings = audit(team, rows, threats, stats, dex, cfg.roles)
    alternatives = anchor_alternatives(anchor, team, threats, lib, dex, coverage_score(rows)) if lib else []
    team, lead_note = choose_lead(team, rows, cfg.lead, anchor.name)   # the anchor is not automatically the lead
    notes.append(lead_note)
    if lib:
        try:                                     # set variety: the sets that went into this team are less likely next time
            remember_sets([m.pset for m in team if m.name != anchor.name and getattr(m, "pset", None) is not None])
        except Exception:
            pass
    return BuildResult(anchor, entry is not None, threats, checks, links,
                       [(s, n) for s, n in pair_rank[:5]], [(s, n) for s, n in core_rank[:5]],
                       team, rows, findings, notes, dict(stats.meta or {}, roles=cfg.roles), coverage_score(rows),
                       lib.summary() if lib else "", alternatives)


def settle_options(team: list, threats: list, dex: Dex) -> list:
    """Sets from the library can list options (Smogon's "Shadow Ball / Substitute"): pick the best ones for THIS team (setopts.py)."""
    if not any(getattr(m.pset, "has_options", False) for m in team):
        return team
    from .analysis import member_from_set
    from .setopts import resolve_team
    try:
        sets = resolve_team([m.pset for m in team], threats, dex)
    except Exception:
        return team
    return [m if s is m.pset else member_from_set(dex, s, m.source) for m, s in zip(team, sets)]


def anchor_alternatives(anchor: Member, team: list, threats: list, lib: SetLibrary, dex: Dex,
                        base_cov: float) -> list:
    """Swap each library set of the anchor's species into the anchor's slot and re-score the team.
    Candidates for the 'change the set only if confident' step of the loop."""
    out = []
    for s in lib.sets_for(anchor.name):
        same = (sorted(map(to_id, s.moves)) == sorted(map(to_id, anchor.pset.moves))
                and s.evs == anchor.pset.evs and s.nature == anchor.pset.nature)
        try:
            alt = member_from_set(dex, s, "alternative")
        except KeyError:
            continue
        rows = threat_matrix([alt if m.name == anchor.name else m for m in team], threats, dex)
        cov = coverage_score(rows)
        out.append({"label": s.nickname or s.species, "set": s, "coverage": cov, "delta": cov - base_cov,
                    "unanswered": [r["threat"] for r in rows if r["status"] == "UNANSWERED"],
                    "same_as_current": same})
    out.sort(key=lambda r: -r["coverage"])
    return out


def repair_team(chosen: list, pool: list, scorer: Scorer, anchor: str, spin_needed: bool, max_swaps: int = 3, locked=()):
    """If the greedy team lacks a hard requirement (spinner when Spikes are common, a Rock resist,
    an answer to a trapper), swap in the best-scoring candidate that fixes the most, never the anchor."""
    notes = []
    for _ in range(max_swaps):
        before = scorer.unmet(chosen)
        if not before:
            break
        best = None
        for i, old in enumerate(chosen):
            if old == anchor or old in locked:
                continue
            for c in pool:
                if c in chosen:
                    continue
                trial = chosen[:i] + [c] + chosen[i + 1:]
                after = scorer.unmet(trial)
                if len(after) >= len(before):
                    continue
                key = (len(after), -scorer.score(trial, spin_needed)[0])
                if best is None or key < best[0]:
                    best = (key, i, old, c, trial, after)
        if best is None:
            break
        _, i, old, c, trial, after = best
        fixed = sorted(set(before) - set(after))
        notes.append(f"Requirement fix: swapped {old} for {c} to add {', '.join(fixed)}.")
        chosen = trial
    return chosen, notes
