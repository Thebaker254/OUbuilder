"""Keeps a bot's mix of choices from drifting far from strong players' (about half attacks, a quarter switches, the rest hazards,
setup, status, Protect, recovery).

The move scores are built to find the best single play, and an attack is always on offer, so left alone the bots slide toward
attacking nearly every turn. This is a gentle correction, not a rule:
  - it only acts once a bot has made a few choices this game and is attacking clearly more often than the target;
  - it only lifts plays that already score close to the best attack (never a bad play, never an attack that knocks out);
  - the lift is small (at most MAX_LIFT), so a clear best play is still played.
Targets come from the replays read by promine when there are enough of them, else from the DEFAULT below (measured on a sample
of Gen 3 OU tournament replays). Counts are per battle and kept on the battle's Memory object.
"""
from __future__ import annotations

import threading
from collections import Counter, defaultdict
from dataclasses import replace
from typing import Dict, List

DEFAULT = {"attack": 0.50, "switch": 0.22}
MIN_TURNS = 6          # choices made this game before it acts
SLACK = 0.10           # allowed attack share above the target
MAX_LIFT = 0.12
NEAR = 0.30            # only plays this close to the best attack are lifted
ENABLED = True

_LOCK = threading.Lock()
STATS: Dict[str, Counter] = defaultdict(Counter)          # persona name -> kind -> count (all battles this run)


def kind_of(a) -> str:
    from .playbook_mine import classify_move
    from .ids import to_id
    return "switch" if a.kind == "switch" else classify_move(to_id(a.name))


def targets() -> Dict[str, float]:
    try:
        from . import promine
        got = promine.ACTIVE.mix_shares() if promine.ACTIVE is not None else {}
    except Exception:
        got = {}
    return got or dict(DEFAULT)


def _counts(mem) -> Counter:
    c = getattr(mem, "mixc", None)
    if c is None:
        c = Counter()
        try:
            mem.mixc = c
        except Exception:
            pass
    return c


def nudge(ranked: List, mem) -> List:
    """ranked: Actions best first. Returns the list with small lifts applied (re-sorted)."""
    if not ENABLED or mem is None or len(ranked) < 2:
        return ranked
    c = _counts(mem)
    total = sum(c.values())
    if total < MIN_TURNS:
        return ranked
    tgt = targets().get("attack", DEFAULT["attack"])
    excess = c["attack"] / total - (tgt + SLACK)
    if excess <= 0:
        return ranked
    attacks = [a for a in ranked if kind_of(a) == "attack"]
    if not attacks:
        return ranked
    best_attack = max(a.score for a in attacks)
    lift = min(MAX_LIFT, excess * 0.6)
    out = []
    for a in ranked:
        if kind_of(a) != "attack" and a.score > 0 and a.score >= best_attack - NEAR:
            a = replace(a, score=a.score + lift, why=(a.why + " [mix]") if a.why else "[mix]")
        out.append(a)
    out.sort(key=lambda a: -a.score)
    return out


def record(mem, persona_name: str, act) -> None:
    if act is None:
        return
    k = kind_of(act)
    if mem is not None:
        _counts(mem)[k] += 1
    with _LOCK:
        STATS[persona_name][k] += 1


def report() -> str:
    tgt = targets()
    with _LOCK:
        stats = {n: dict(c) for n, c in STATS.items()}
    out = ["What each bot chose each turn this run (strong players: " +
           ", ".join(f"{k} {100 * v:.0f}%" for k, v in sorted(tgt.items(), key=lambda kv: -kv[1])[:4]) + ")", ""]
    for name, c in sorted(stats.items(), key=lambda kv: -sum(kv[1].values())):
        tot = sum(c.values())
        if tot < 30:
            continue
        out.append(f"  {name:<14} {tot:>6} turns: " + ", ".join(f"{k} {100 * v / tot:.0f}%" for k, v in sorted(c.items(), key=lambda kv: -kv[1])))
    return "\n".join(out)


# ---------------------------------------------------------------------------- pro_bias: follow what strong people do in THIS spot

PRO_GAIN = 1.0         # score change per unit of difference between the pros' share and the bot's own share of that kind of play
PRO_MAX = 0.45         # largest change to any one play (times pro_bias)
PRO_NEAR = 0.30        # a non-attack is only lifted when it already scores within this of the best attack (plus 0.2 x pro_bias)
PRO_PRIOR = 3.0        # turns' worth of "the pros' mix" the bot's own game history starts with


def _can_ko(sit, dex) -> bool:
    from .brain import _dmg_list, _field
    try:
        return any(mx >= sit.foe.hp_frac for _, mx, _ in _dmg_list(dex, sit.me, sit.foe, _field(sit)))
    except Exception:
        return False


def pro_nudge(ranked: List, sit, dex, mem, persona) -> List:
    """Pull the bot's choices toward what strong people did with this Pokemon at this health (promix.py), scaled by persona.pro_bias.

    It only changes the ORDER of plays the bot already found worth playing, so it never invents a reason:
      - kinds the pros pick more than this bot has so far this game get a lift, kinds it overuses (usually attacks) get a cut;
      - a play is only lifted when its own score is positive and not far below the best attack, so a switch still has to be a switch the
        bot's own scoring found useful (a better matchup), never a switch for its own sake, and a bad play is never lifted;
      - nothing changes when an attack knocks the foe out, or when the pros' numbers for this Pokemon rest on too few decisions."""
    b = float(getattr(persona, "pro_bias", 0.0) or 0.0)
    if b <= 0 or mem is None or len(ranked) < 2:
        return ranked
    from . import promix
    m = promix.current()
    if m is None:
        return ranked
    p, n = m.probs(sit.me.comb.species, sit.me.hp_frac)
    if not p or n < promix.MIN_N:
        return ranked
    if _can_ko(sit, dex):
        return ranked
    c = _counts(mem)
    total = sum(c.values())
    share = {k: (c.get(k, 0) + PRO_PRIOR * p.get(k, 0.0)) / (total + PRO_PRIOR) for k in p}
    attacks = [a for a in ranked if kind_of(a) == "attack"]
    best_attack = max([a.score for a in attacks] or [0.0])
    cap = PRO_MAX * b
    out = []
    for a in ranked:
        k = kind_of(a)
        if k not in p:
            out.append(a)
            continue
        adj = max(-cap, min(cap, b * PRO_GAIN * (p[k] - share.get(k, 0.0))))
        if adj > 0 and k != "attack" and not (a.score > 0.0 and a.score >= best_attack - (PRO_NEAR + 0.2 * b)):
            adj = 0.0                                              # only plays that already make sense are lifted
        if abs(adj) >= 0.005:
            a = replace(a, score=a.score + adj, why=((a.why + " ") if a.why else "") + f"[pro {adj:+.2f}]")
        out.append(a)
    out.sort(key=lambda a: -a.score)
    return out
