"""Rank compendium candidates for a role by how much they improve the team's threat coverage."""
from __future__ import annotations

from typing import List, Optional

from .analysis import coverage_score, member_from_set, threat_matrix
from .ids import to_id
from .roles import Roles, candidates_for
from .stats_sets import standard_set


def set_for(name: str, stats, lib, dex):
    """Best available set for a candidate: ladder-set library first, then usage stats; None if we have neither."""
    e = stats.get(name) if stats else None
    if lib:
        sets = lib.sets_for(name)
        if sets:
            from .setlib import pick_set
            return pick_set(sets, e), "ladder set"
    if e is not None:
        try:
            return standard_set(e), "usage stats"
        except Exception:
            return None, ""
    return None, ""


def suggest_for_role(key: str, roles: Roles, members: list, threats: list, dex, stats, lib, n: int = 8):
    """Returns (ranked, no_data). ranked = [dict(name, tier, note, gain, source, coverage)] best first, where gain is the
    change in usage-weighted threat coverage when the candidate is ADDED to the team (so it is comparable between
    candidates, not a verdict on the role). no_data = candidates we have no set for."""
    base = coverage_score(threat_matrix(members, threats, dex))
    ranked, no_data = [], []
    for e in candidates_for(key, roles, dex, exclude=[m.name for m in members]):
        pset, src = set_for(e.species, stats, lib, dex)
        if pset is None:
            no_data.append(f"{e.species} ({e.tier})")
            continue
        try:
            cand = member_from_set(dex, pset, src)
        except KeyError:
            no_data.append(f"{e.species} ({e.tier})")
            continue
        cov = coverage_score(threat_matrix(members + [cand], threats, dex))
        ranked.append({"name": e.species, "tier": e.tier, "note": e.note, "gain": cov - base, "coverage": cov,
                       "source": src, "moves": ", ".join(pset.moves)})
    ranked.sort(key=lambda r: -r["gain"])
    return ranked[:n], no_data
