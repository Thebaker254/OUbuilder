"""Team mutation: small, explainable changes to a team you are focusing on, keeping the anchor's set untouched.

Each mutant differs from the parent by ONE change, so if a mutant wins more than its parent in the next arena run you
know what helped:
  swap : replace the member that adds the least coverage with the best-scoring candidate
  set  : give a member a different library set (other moves/item/nature) of the same species
  move : replace one move on a member with a commonly-used one
Scores come from the same threat matrix the builder uses (usage-weighted coverage of the top threats). They only
SHORTLIST changes; the arena games are what decide."""
from __future__ import annotations

import json
import os
import random
from collections import Counter
from dataclasses import dataclass
from typing import List, Optional

from .analysis import compute_cell_threat, coverage_score, member_from_set, threat_matrix
from .core_builder import pick_threats
from .dex import Dex
from .ids import to_id
from .lead import order_sets
from .role_suggest import set_for
from .roles import load_roles
from .teamfit import (ROLE_WEIGHT, WINCON_WEIGHT, infer_archetype, label, role_changes, role_counts, role_fit)
from .playbook import wincon_scores
from .sets import PokemonSet, format_team, parse_team


@dataclass
class Mutant:
    text: str
    op: str
    description: str
    delta: float          # change in the combined score (coverage + role fit + win condition) vs the parent; a calc estimate, not a result
    cov_delta: float = 0.0
    reasons: str = ""     # why this change makes sense for this kind of team, in words


def _set_key(s: PokemonSet) -> tuple:
    return (to_id(s.species), to_id(s.item), to_id(s.ability), s.nature, tuple(sorted(s.evs.items())),
            tuple(sorted(s.ivs.items())), tuple(s.moves), s.level)


def _cell_values(s: PokemonSet, threats, dex, cache: dict):
    """Matchup value of one set against every threat (cached: the same set shows up in many candidate teams)."""
    k = _set_key(s)
    if k not in cache:
        try:
            m = member_from_set(dex, s, "given")
            cache[k] = [compute_cell_threat(m.comb, t, dex).value for t in threats]
        except KeyError:
            cache[k] = None
    return cache[k]


def _cov(sets: List[PokemonSet], threats, dex, cache: Optional[dict] = None) -> float:
    """Usage-weighted best matchup per threat (same number as coverage_score(threat_matrix(...)), but cached per set)."""
    cache = cache if cache is not None else {}
    vals = [_cell_values(s, threats, dex, cache) for s in sets]
    if any(v is None for v in vals):
        return -1.0
    tot = sum(t.usage for t in threats) or 1.0
    return sum(t.usage * max(v[i] for v in vals) for i, t in enumerate(threats)) / tot


_ROLES = {}


def _roles():
    if "r" not in _ROLES:
        try:
            _ROLES["r"] = load_roles()
        except Exception:
            _ROLES["r"] = None
    return _ROLES["r"]


def _wincon(sets, dex, cache: dict):
    """(strength, species id) of the team's most likely win condition."""
    combs = []
    for st in sets:
        k = ("wc",) + _set_key(st)
        if k not in cache:
            try:
                cache[k] = member_from_set(dex, st, "given").comb
            except KeyError:
                cache[k] = None
        if cache[k] is not None:
            combs.append(cache[k])
    sc = wincon_scores(combs)
    return sc[0] if sc else (0.0, "")


def _score(sets, threats, dex, cache, roles, arch) -> float:
    """Combined score: threat coverage + how well the team's jobs fit its archetype + win-condition strength."""
    cov = _cov(sets, threats, dex, cache)
    fit = role_fit(role_counts(sets, roles), arch) if roles is not None else 0.0
    wc = _wincon(sets, dex, cache)[0]
    return cov + ROLE_WEIGHT * fit + WINCON_WEIGHT[arch] * wc


def _clone(s: PokemonSet) -> PokemonSet:
    return PokemonSet(s.species, s.nickname, s.item, s.ability, s.level, s.nature, s.gender, dict(s.evs), dict(s.ivs),
                      list(s.moves), [list(o) for o in s.move_options], list(s.item_options), list(s.nature_options))


def _key(sets) -> tuple:
    return tuple(sorted((to_id(s.species), to_id(s.item), tuple(sorted(to_id(m) for m in s.moves))) for s in sets))


def _reasons(old: Counter, new: Counter, arch: str, roles, dcov: float, wc_old: str, wc_new: str) -> str:
    gains, losses = role_changes(old, new, arch, roles)
    bits = []
    if gains:
        bits.append("fills " + ", ".join(gains))
    if losses:
        bits.append("gives up " + ", ".join(losses))
    if not gains and not losses:
        bits.append("same jobs covered")
    bits.append(f"threat coverage {dcov:+.3f}")
    if wc_old and wc_new and wc_old != wc_new:
        bits.append(f"win condition {wc_old} -> {wc_new}")
    bits.append(f"judged as {arch}")
    return "; ".join(bits)


def mutate_team(team_text: str, stats, dex: Dex, lib=None, n: int = 4, anchor: Optional[str] = None,
                rng: Optional[random.Random] = None, n_threats: int = 20, threats=None,
                cache: Optional[dict] = None, name: str = "", roles="auto") -> List[Mutant]:
    """name: the team's file name; 'spikes-offense-...' tells us it is an offense team, which changes which swaps make sense."""
    rng = rng or random.Random()
    sets = parse_team(team_text)
    if len(sets) < 2:
        return []
    a_idx = 0
    if anchor:
        a_idx = next((i for i, s in enumerate(sets) if to_id(s.species) == to_id(anchor)), 0)
    if threats is None:
        threats = pick_threats(dex, stats, n_threats, set(), lib)
    cache = cache if cache is not None else {}
    roles = _roles() if roles == "auto" else roles
    old_counts = role_counts(sets, roles)
    arch = infer_archetype(name, old_counts)
    base_cov = _cov(sets, threats, dex, cache)
    base = _score(sets, threats, dex, cache, roles, arch)
    base_wc = _wincon(sets, dex, cache)[1]
    seen = {_key(sets)}
    options: List[Mutant] = []

    def offer(new_sets, op, desc):
        k = _key(new_sets)
        if k in seen:
            return
        seen.add(k)
        if any(getattr(x, "has_options", False) for x in new_sets):
            try:                       # a library set with Smogon options: the options that suit this team
                from .setopts import resolve_team
                new_sets = resolve_team(new_sets, threats, dex)
            except Exception:
                pass
        if to_id(new_sets[0].species) != to_id(sets[0].species):
            try:                       # the lead was replaced: pick a new opener rather than inherit the slot
                new_sets = order_sets(new_sets, dex, threats)
            except (KeyError, ValueError):
                pass
        cov = _cov(new_sets, threats, dex, cache)
        tot = _score(new_sets, threats, dex, cache, roles, arch)
        why = _reasons(old_counts, role_counts(new_sets, roles), arch, roles, cov - base_cov, base_wc,
                       _wincon(new_sets, dex, cache)[1])
        options.append(Mutant(format_team([_clone(s) for s in new_sets]), op, f"{desc}; {why}", tot - base, cov - base_cov, why))

    others = [i for i in range(len(sets)) if i != a_idx]
    # marginal value of each non-anchor member
    marg = {i: base - _score([s for j, s in enumerate(sets) if j != i], threats, dex, cache, roles, arch) for i in others}
    weakest = sorted(others, key=lambda i: marg[i])

    # ---- swap: weakest members out, best candidates in
    on_team = {to_id(s.species) for s in sets}
    cand_names = [e.name for e in stats.ranked(40)]
    if lib:
        cand_names += [sl[0].species for sl in lib.by_species.values() if sl]
    cand = []
    for name in dict.fromkeys(cand_names):
        if to_id(name) in on_team or not dex.has_species(name):
            continue
        pset, src = set_for(name, stats, lib, dex)
        if pset is not None:
            cand.append((name, pset, src))
    for out_i in weakest[:2]:
        scored = []
        for name, pset, src in cand:
            new = list(sets)
            new[out_i] = pset
            scored.append((_score(new, threats, dex, cache, roles, arch), name, pset, src))
        scored.sort(key=lambda r: -r[0])
        for cov, name, pset, src in scored[:3]:
            new = list(sets)
            new[out_i] = pset
            offer(new, "swap", f"{sets[out_i].species} -> {name} ({src})")

    # ---- set: another library set of the same species
    if lib:
        for i in others:
            for alt in lib.sets_for(sets[i].species):
                if _key([alt]) == _key([sets[i]]):
                    continue
                new = list(sets)
                new[i] = alt
                offer(new, "set", f"{sets[i].species}: different set ({', '.join(alt.moves)} @ {alt.item})")

    # ---- move: replace one move with a commonly used one
    for i in others:
        e = stats.get(sets[i].species)
        if e is None:
            continue
        have = {to_id(m) for m in sets[i].moves}
        extras = [m for m, _ in e.moves(10) if to_id(m) not in have]
        for out_m in sets[i].moves:
            for in_m in extras[:4]:
                new = list(sets)
                c = _clone(sets[i])
                c.moves = [in_m if m == out_m else m for m in c.moves]
                new[i] = c
                offer(new, "move", f"{c.species}: {out_m} -> {in_m}")

    if not options:
        return []
    # choose n, mixing operators: best of each kind first, then the rest by score with a little randomness
    options.sort(key=lambda m: -m.delta)
    chosen, used_ops = [], {}
    for m in options:
        if used_ops.get(m.op, 0) == 0:
            chosen.append(m)
            used_ops[m.op] = 1
    rest = [m for m in options if m not in chosen]
    rng.shuffle(rest)
    rest.sort(key=lambda m: -m.delta + rng.random() * 0.02)
    chosen += rest
    return chosen[:n]


def write_mutants(parent_name: str, mutants: List[Mutant], teams_dir: str, runs_dir: str, validate=None, anchor: Optional[str] = None) -> List[str]:
    """Save mutants as <parent>-m<k>.txt and record lineage in runs/lineage.json."""
    os.makedirs(teams_dir, exist_ok=True)
    os.makedirs(runs_dir, exist_ok=True)
    lin_path = os.path.join(runs_dir, "lineage.json")
    try:
        lineage = json.load(open(lin_path, encoding="utf-8"))
    except (OSError, ValueError):
        lineage = {}
    paths, k = [], 1
    for m in mutants:
        if validate is not None:
            ok, msgs = validate(m.text)
            if ok is False:
                print(f"  mutant ({m.description}) failed validation: {msgs[:1]}; skipped")
                continue
        while os.path.exists(os.path.join(teams_dir, f"{parent_name}-m{k}.txt")):
            k += 1
        name = f"{parent_name}-m{k}"
        path = os.path.join(teams_dir, name + ".txt")
        open(path, "w", encoding="utf-8").write(m.text)
        if anchor:
            open(os.path.join(teams_dir, name + ".anchor"), "w", encoding="utf-8").write(anchor)
        lineage[name] = {"parent": parent_name, "op": m.op, "change": m.description, "calc_delta": round(m.delta, 4)}
        paths.append(path)
        print(f"  {name}: {m.description}   (calc estimate {m.delta:+.3f})")
    json.dump(lineage, open(lin_path, "w", encoding="utf-8"), indent=1)
    return paths


def best_team(games: list, min_games: int = 8, exclude=()) -> Optional[str]:
    """Team name with the best win rate (draws ignored) among those with at least min_games decided games."""
    tally = {}
    for g in games:
        if g.get("result") == "draw" or g.get("won") is None:
            continue
        if g.get("mirror"):
            continue
        t = tally.setdefault(g["team"], [0, 0])
        t[0] += 1 if g.get("won") else 0
        t[1] += 1
    ok = [(w / n, n, t) for t, (w, n) in tally.items() if n >= min_games and t not in exclude]
    return max(ok)[2] if ok else None
