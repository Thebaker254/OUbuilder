"""Finish a partial team: you give 1-5 Pokemon with their sets, the builder adds the rest.

It reuses the team builder's scoring (coverage of the most-used Pokemon, answers to the first Pokemon's usual checks, how often the
species are used together, shared weaknesses, and the hard requirements such as a Rapid Spin user or a Rock resist), but your
Pokemon are locked: they are never swapped out and their sets are kept exactly. The first Pokemon is the "anchor" the checks and
weaknesses are measured for, and stays in slot 1 (your lead). Added Pokemon get the most common set for the species (or the closest
library set).
"""
from __future__ import annotations

import itertools
from dataclasses import dataclass, field
from typing import List

from .analysis import member_from_set
from .core_builder import BuildConfig, Cast, Scorer, find_anchor_checks, pick_threats, repair_team
from .ids import to_id
from .sets import PokemonSet


@dataclass
class Completion:
    sets: List[PokemonSet]
    added: List[str] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)
    unmet: List[str] = field(default_factory=list)


def complete_team(given: List[PokemonSet], stats, dex, cfg: BuildConfig = None, lib=None, size: int = 6) -> Completion:
    cfg = cfg or BuildConfig()
    if not given:
        raise ValueError("give at least one Pokemon")
    seen, uniq = set(), []
    for s in given:
        if to_id(s.species) not in seen:
            seen.add(to_id(s.species))
            uniq.append(s)
    given = uniq[:size]
    if len(given) >= size:
        return Completion(list(given), [], ["The team is already full; nothing to add."])
    cast = Cast(dex, stats, lib)
    mem = [member_from_set(dex, s, "given") for s in given]
    members = {m.name: m for m in mem}
    locked = [m.name for m in mem]
    anchor = mem[0]
    given_ids = {to_id(m.name) for m in mem}
    entry = stats.get(anchor.name)
    notes = []
    if entry is None:
        notes.append(f"{anchor.name} has no entry in these usage stats; teammates are chosen from overall usage.")

    pool: List[str] = []

    def add(name):
        e = stats.get(name)
        if not e or to_id(e.name) in given_ids or to_id(e.name) in cfg.avoid or any(to_id(e.name) == to_id(p) for p in pool):
            return
        if cast.member(e.name) is not None:
            pool.append(e.name)

    for m in mem:                                       # whoever is used with ANY of your Pokemon
        e = stats.get(m.name)
        if e:
            for name, _ in e.teammates(cfg.n_teammates):
                add(name)
    for e in stats.ranked():
        if len(pool) >= max(cfg.pool_size, 24):
            break
        add(e.name)
    for n in pool:
        members[n] = cast.member(n)
    threats = pick_threats(dex, stats, cfg.n_threats, {to_id(anchor.name)}, lib)
    checks = find_anchor_checks(anchor, entry, threats, cast, dex, cfg.n_checks)
    scorer = Scorer(anchor.name, members, threats, checks, stats, dex, cfg)
    spin_needed = stats.prevalence("spikes") >= cfg.spin_needed_prevalence
    scorer.spin_needed = spin_needed
    scorer.rock_needed = stats.prevalence("rockslide") >= cfg.spin_needed_prevalence

    chosen = list(locked)
    gains = {}
    while len(chosen) < size:
        cands = [c for c in pool if c not in chosen]
        if not cands:
            break
        before = scorer.score(chosen, spin_needed)[0]
        best = max(cands, key=lambda c: scorer.score(chosen + [c], spin_needed)[0])
        gains[best] = scorer.score(chosen + [best], spin_needed)[0] - before
        chosen.append(best)
    chosen, swaps = repair_team(chosen, pool, scorer, anchor.name, spin_needed, locked=set(locked))
    notes += swaps
    left = scorer.unmet(chosen)
    if left:
        notes.append("Could not satisfy with the candidate pool: " + ", ".join(left) + ".")
    by_name = {s.species: s for s in given}
    out_sets = [by_name.get(n) or members[n].pset for n in chosen]
    try:                                    # Smogon sets with options: pick the ones that suit this team (your own sets are left alone)
        from .setopts import resolve_team
        out_sets = resolve_team(out_sets, threats, dex, skip={i for i, n in enumerate(chosen) if n in by_name})
    except Exception:
        pass
    added = [n for n in chosen if n not in locked]
    if len(chosen) < size:
        notes.append(f"Only {len(chosen)} Pokemon could be fitted (candidate pool ran out).")
    return Completion(out_sets, added, notes, left)
