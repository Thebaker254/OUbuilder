"""Pick the best of a library set's options for the team it is going into.

Smogon dex sets list options ("- Shadow Ball / Substitute", "@ Leftovers / Salac Berry", "Adamant / Jolly Nature"). The set library keeps
them all (sets.PokemonSet.move_options / item_options / nature_options); a set always starts as its first option (Smogon lists the
recommended one first). Once the builder knows the whole team, every set with options is settled slot by slot:

  value(option) = threat coverage of the whole team with that option (damage calcs against the meta threats, like the builder's own score)
                + JOB_NEED   if the option does a job nobody else on the team does (Spikes, Rapid Spin, phazing, a cleric move, Wish,
                             status, Explosion, Taunt, screens, Baton Pass, recovery)
                - JOB_EXTRA  if two or more teammates already do that job (a third Spikes user)
                - ORDER_COST per place down Smogon's list (a tie goes to the recommended option)

Items and natures are compared the same way but need a clear gain (ITEM_MARGIN) to beat the first option, because the coverage score sees
damage (Choice Band) but not Leftovers or a pinch berry.
"""
from __future__ import annotations

from dataclasses import replace
from typing import Callable, List, Optional

from .ids import to_id
from .sets import PokemonSet, fix_hidden_power_ivs

JOB_NEED = 0.02
JOB_WEIGHT = {"spikes": 1.5, "spin": 1.5, "phaze": 1.0, "cleric": 1.0, "wish": 1.0, "toxic": 0.75, "para": 0.75, "burn": 0.75,
              "sleep": 1.0, "boom": 0.75, "taunt": 0.75, "screens": 0.75, "pass": 0.75, "seed": 0.75}   # how much a missing job is worth
JOB_EXTRA = 0.01
ORDER_COST = 0.002
ITEM_MARGIN = 0.01

JOBS = {
    "spikes": {"spikes"}, "spin": {"rapidspin"}, "phaze": {"roar", "whirlwind", "haze", "perishsong"},
    "cleric": {"aromatherapy", "healbell"}, "wish": {"wish"}, "toxic": {"toxic"},
    "para": {"thunderwave", "stunspore", "glare", "bodyslam"}, "burn": {"willowisp"},
    "sleep": {"spore", "sleeppowder", "hypnosis", "lovelykiss", "sing", "grasswhistle", "yawn"},
    "boom": {"explosion", "selfdestruct"}, "taunt": {"taunt"}, "screens": {"reflect", "lightscreen"}, "pass": {"batonpass"},
    "seed": {"leechseed"},
}
RECOVERY = {"recover", "softboiled", "milkdrink", "slackoff", "moonlight", "morningsun", "synthesis", "rest", "wish"}


def _jobs(moves) -> set:
    ids = {to_id(m) for m in moves}
    return {j for j, ms in JOBS.items() if ids & ms}


def job_value(option: str, own_other_moves, teammates: List[PokemonSet]) -> float:
    """Team need for the job an option does: + if nobody does it yet, - if two or more already do."""
    oid = to_id(option)
    v = 0.0
    for job, ms in JOBS.items():
        if oid not in ms:
            continue
        if job in _jobs(own_other_moves):
            v -= JOB_EXTRA                        # the set already does this job with another move
            continue
        n = sum(job in _jobs(t.moves) for t in teammates)
        if n == 0:
            v += JOB_NEED * JOB_WEIGHT.get(job, 1.0)
        elif n >= 2:
            v -= JOB_EXTRA
    if oid in RECOVERY and not ({to_id(m) for m in own_other_moves} & RECOVERY):
        v += JOB_NEED / 2                         # a way to heal is worth something even if teammates have their own
    return v


def coverage_fn(threats, dex) -> Callable[[List[PokemonSet]], float]:
    """sets -> the builder's threat coverage score of that team (members are cached by their set text)."""
    from .analysis import coverage_score, member_from_set, threat_matrix
    cache = {}

    def member(s):
        k = s.to_text()
        if k not in cache:
            cache[k] = member_from_set(dex, s, "option")
        return cache[k]

    def cov(sets):
        try:
            return coverage_score(threat_matrix([member(s) for s in sets], threats, dex))
        except KeyError:
            return -1.0
    return cov


def resolve(team: List[PokemonSet], i: int, cov: Callable[[List[PokemonSet]], float]) -> PokemonSet:
    """team[i] with its options settled for this team (a new set; the others are not changed). A set without options is returned as is."""
    s = team[i]
    if not getattr(s, "has_options", False):
        return s
    cur = replace(s, moves=list(s.moves), evs=dict(s.evs), ivs=dict(s.ivs))
    mates = [t for j, t in enumerate(team) if j != i]

    def with_set(x):
        t = list(team)
        t[i] = x
        return cov(t)

    for k, opts in enumerate(s.move_options):
        if len(opts) < 2:
            continue
        others = [m for j, m in enumerate(cur.moves) if j != k]
        best, best_v = None, None
        for rank, opt in enumerate(opts):
            if to_id(opt) in {to_id(m) for m in others}:
                continue
            trial = replace(cur, moves=others[:k] + [opt] + others[k:], ivs=dict(cur.ivs))
            fix_hidden_power_ivs(trial)
            v = with_set(trial) + job_value(opt, others, mates) - ORDER_COST * rank
            if best_v is None or v > best_v + 1e-9:
                best, best_v = trial, v
        if best is not None:
            cur = best
    for field_name, opts in (("item", s.item_options), ("nature", s.nature_options)):
        if len(opts) < 2:
            continue
        base_v = with_set(cur)
        best, best_v = cur, base_v
        for opt in opts[1:]:
            trial = replace(cur, **{field_name: opt})
            v = with_set(trial)
            if v > best_v + ITEM_MARGIN:
                best, best_v = trial, v
        cur = best
    fix_hidden_power_ivs(cur)
    return cur


def resolve_team(team: List[PokemonSet], threats, dex, skip=()) -> List[PokemonSet]:
    """Settle every set's options for this team (in team order; later sets see the earlier choices). `skip`: indexes left alone."""
    cov = coverage_fn(threats, dex)
    out = list(team)
    for i in range(len(out)):
        if i in skip:
            continue
        out[i] = resolve(out, i, cov)
    return out
