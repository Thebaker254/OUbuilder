"""Team fit: which jobs (compendium roles) a team covers, judged against the kind of team it is.

Threat coverage alone says "this swap beats more of the metagame". It cannot say why a Pokemon is on a team. Every
member fills a job (wallbreaker, special wall, Spikes, spin, phazer, setup sweeper ...) and every team has strengths and
weaknesses. A good member fills a gap, and a strength can make up for a weakness instead of fixing it: hyper offense
is fine with weak defence because it plans to out-trade the things that would normally stop it.

So each archetype has its own weights on the jobs. Offense cares about breakers, setup sweepers and Spikes and barely
cares about walls; stall is the opposite. Jobs that depend on a move (Spikes, Rapid Spin, Roar, Taunt, status, setup,
Explosion, Endeavor ...) are read from the set's moves, the rest come from the compendium table."""
from __future__ import annotations

import re
from collections import Counter
from typing import Dict, List, Optional, Tuple

from .ids import to_id

# role id -> moves that give a set that job (these jobs are read from the moves, not from the species list)
MOVE_ROLES: Dict[str, Tuple[str, ...]] = {
    "spikers": ("spikes",),
    "spinners": ("rapidspin",),
    "phazers": ("roar", "whirlwind"),
    "tauntusers": ("taunt",),
    "status.toxic": ("toxic",),
    "status.willowisp": ("willowisp",),
    "thunderwaveparalysis": ("thunderwave", "stunspore", "glare"),
    "sleep": ("spore", "sleeppowder", "lovelykiss", "hypnosis", "sing", "grasswhistle"),
    "wish": ("wish",),
    "healbellaromatherapy": ("healbell", "aromatherapy"),
    "explosionselfdestruct": ("explosion", "selfdestruct"),
    "endeavor": ("endeavor",),
    "leechseed": ("leechseed",),
    "weather": ("sandstorm", "raindance", "sunnyday", "hail"),
    "commonrestusers": ("rest",),
    "swordsdance": ("swordsdance",),
    "dragondance": ("dragondance",),
    "calmmind": ("calmmind",),
    "agility": ("agility",),
    "curse": ("curse",),
}

_SETUP = ("swordsdance", "dragondance", "calmmind", "agility", "curse", "berrysweeper")
_ATTACK = ("physicalattackers", "specialattackers", "mixedattackers", "choiceband")
_WALLS = ("physicalwalls", "specialwalls", "mixedwalls", "bulkywater")


def _w(**kw) -> Dict[str, float]:
    return {k.replace("__", "."): v for k, v in kw.items()}


# Attackers and setup sweepers are pooled (a team needs "some breakers" and "some setup", not one of each kind).
POOLS = {"pool.attackers": (_ATTACK, 3), "pool.setup": (_SETUP, 2)}     # (role ids that count, how many are enough)
POOL_LABELS = {"pool.attackers": "Attackers / wallbreakers", "pool.setup": "Setup sweeper"}

# how much each job matters for each kind of team (0 = does not matter, 1 = essential)
WEIGHTS: Dict[str, Dict[str, float]] = {
    "offense": _w(pool__attackers=1.2, pool__setup=1.0, choiceband=.0,
                  spikers=.8, spinners=.5, spinblockers=.3, explosionselfdestruct=.6, tauntusers=.4, endeavor=.3,
                  thunderwaveparalysis=.3, sleep=.3,
                  physicalwalls=.25, specialwalls=.25, mixedwalls=.2, rockresists=.35, bulkywater=.2,
                  commonrestusers=.15, phazers=.15, statusabsorbers__toxic=.2, thunderwave=.2,
                  statusabsorbers__willowisp=.2, wish=.1, healbellaromatherapy=.15),
    "balance": _w(pool__attackers=.9, pool__setup=.5,
                  spikers=.6, spinners=.5, spinblockers=.4, explosionselfdestruct=.3, tauntusers=.3, endeavor=.2,
                  thunderwaveparalysis=.4, sleep=.3, status__toxic=.4, status__willowisp=.2,
                  physicalwalls=.6, specialwalls=.6, mixedwalls=.5, rockresists=.6, bulkywater=.4,
                  commonrestusers=.4, phazers=.4, statusabsorbers__toxic=.5, thunderwave=.5,
                  statusabsorbers__willowisp=.4, wish=.3, healbellaromatherapy=.35),
    "stall": _w(pool__attackers=.3, pool__setup=.3, curse=.2,
                spikers=.8, spinners=.6, spinblockers=.5, explosionselfdestruct=.2, tauntusers=.2,
                thunderwaveparalysis=.4, sleep=.2, status__toxic=.7, status__willowisp=.3, leechseed=.4,
                physicalwalls=1.0, specialwalls=1.0, mixedwalls=.8, rockresists=.5, bulkywater=.6,
                commonrestusers=.8, phazers=.8, statusabsorbers__toxic=.8, thunderwave=.8,
                statusabsorbers__willowisp=.7, wish=.7, healbellaromatherapy=.7),
}

# how strongly a team's "win condition" (a fast strong attacker / setup sweeper) counts in the combined score
WINCON_WEIGHT = {"offense": 0.06, "balance": 0.04, "stall": 0.01}
ROLE_WEIGHT = 0.12            # scale of the role-fit term against the coverage term in the combined score
_SAT = {0: 0.0, 1: 1.0, 2: 1.3}        # a second member in a job helps a little; the third hardly at all


def infer_archetype(name: str, counts: Counter) -> str:
    """'offense' | 'balance' | 'stall'. The team's file name usually says it (spikes-offense-..., spikes-stall-...);
    otherwise decide from how many attackers/setup sweepers vs walls/phazers/recovery it has."""
    n = to_id(name)
    for key, arch in (("hyperoffense", "offense"), ("offense", "offense"), ("stall", "stall"), ("balance", "balance")):
        if key in n:
            return arch
    off = min(counts.get("pool.attackers", 0), 4) + 2 * min(counts.get("pool.setup", 0), 2)
    de = sum(min(counts.get(r, 0), 2) for r in _WALLS + ("phazers", "commonrestusers", "wish"))
    if off >= de * 1.6:
        return "offense"
    if de >= off * 1.2:
        return "stall"
    return "balance"


def set_roles(pset, roles) -> set:
    """Job ids one set fills."""
    out = set()
    moves = {to_id(m) for m in pset.moves}
    if roles is not None:
        out |= {r for r in roles.role_ids(pset.species) if r not in MOVE_ROLES}
    for rid, mv in MOVE_ROLES.items():
        if moves & set(mv):
            out.add(rid)
    return out


def role_counts(sets, roles) -> Counter:
    c = Counter()
    for s in sets:
        ids = set_roles(s, roles)
        c.update(ids)
        for pool, (members, _) in POOLS.items():
            if ids & set(members):
                c[pool] += 1
    return c


def role_fit(counts: Counter, arch: str) -> float:
    tot = 0.0
    for r, wt in WEIGHTS[arch].items():
        n = counts.get(r, 0)
        if r in POOLS:
            cap = POOLS[r][1]
            tot += wt * min(n, cap) / cap * 1.3
        else:
            tot += wt * _SAT.get(min(n, 2), 1.3)
    return tot / 4.0


def label(rid: str, roles) -> str:
    if rid in POOL_LABELS:
        return POOL_LABELS[rid]
    lab = roles.role_index()[1].get(rid, rid) if roles is not None else rid
    return lab.split(" / ")[-1]


def role_changes(old: Counter, new: Counter, arch: str, roles, min_weight: float = 0.3) -> Tuple[List[str], List[str]]:
    """(jobs gained, jobs lost) that matter for this kind of team."""
    w = WEIGHTS[arch]
    gains = [label(r, roles) for r, wt in sorted(w.items(), key=lambda kv: -kv[1])
             if wt >= min_weight and old.get(r, 0) == 0 and new.get(r, 0) > 0]
    losses = [label(r, roles) for r, wt in sorted(w.items(), key=lambda kv: -kv[1])
              if wt >= min_weight and old.get(r, 0) > 0 and new.get(r, 0) == 0]
    return gains, losses


def team_profile(sets, roles, name: str = "") -> dict:
    """What a team is and what it lacks, for reports: archetype, jobs covered, important jobs missing."""
    counts = role_counts(sets, roles)
    arch = infer_archetype(name, counts)
    w = WEIGHTS[arch]
    missing = [label(r, roles) for r, wt in sorted(w.items(), key=lambda kv: -kv[1]) if wt >= 0.6 and counts.get(r, 0) == 0]
    return {"archetype": arch, "counts": counts, "missing": missing, "fit": role_fit(counts, arch)}
