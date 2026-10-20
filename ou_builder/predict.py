"""Opponent prediction: "what would my opponent think is their best play, and what is my best answer?"

One-ply guess. We score the foe's options with the same heuristic we use for ourselves (mirrored
situation), turn that into a probability distribution, then score each of OUR options by its
expected payoff against that distribution (damage traded with speed order, hitting a switch-in,
switching into an attack, status wasted on a switch...). Personas blend that expected payoff
into their normal score with `Persona.predict`.

Limits (be aware): the foe is modelled with the moves we think its set has (damaging only unless
revealed), its bench is only the Pokemon we have already seen, and it looks one turn ahead - it does
not do real game-tree search."""
from __future__ import annotations

import math
from dataclasses import dataclass, replace
from typing import Dict, List, Optional, Tuple

from .brain import (Action, MonView, Persona, Situation, _dmg, _faster, _field, rank_actions)
from .dex import Dex
from .ids import to_id

NEUTRAL = Persona("neutral", noise=0.0, explore=0.0, mixup=0.0)


@dataclass
class Memory:
    """Per-battle memory for the tit-for-tat style: did the foe do what we predicted last turn?"""
    pred_top: Optional[Tuple[str, str]] = None     # foe action we expected last turn
    followed: Optional[bool] = None                # None = no information yet
    history: List[bool] = None

    def __post_init__(self):
        if self.history is None:
            self.history = []

    def observe(self, key: Optional[Tuple[str, str]]):
        """key = ('move', id) or ('switch', species) the foe actually did; None if unknown."""
        if key is None or self.pred_top is None:
            return
        self.followed = _same(key, self.pred_top)
        self.history.append(self.followed)
        del self.history[:-10]


def _same(a, b) -> bool:
    return a[0] == b[0] and to_id(a[1]) == to_id(b[1])


def mirror(sit: Situation) -> Situation:
    """The same position seen from the foe's side."""
    foe = replace(sit.foe, usable_moves=list(sit.foe.comb.moves or []), trapped=False)
    return Situation(me=foe, foe=sit.me, bench=list(sit.foe_bench), foe_bench_alive=len(sit.bench),
                     my_spikes=sit.foe_spikes, foe_spikes=sit.my_spikes,
                     can_switch=bool(sit.foe_bench), weather=sit.weather, turn=sit.turn)


def foe_distribution(sit: Situation, dex: Dex, mem: Optional[Memory] = None, tft: bool = False,
                     temp: float = 0.15) -> List[Tuple[Action, float]]:
    ranked = rank_actions(mirror(sit), dex, NEUTRAL)
    if not ranked:
        return []
    top = ranked[0]
    if mem is not None:
        mem.pred_top = top.key()
    pool = ranked
    if tft and mem is not None and mem.followed is False and len(ranked) > 1:
        pool = ranked[1:]                       # they stopped playing the obvious line: assume they keep varying
    m = max(a.score for a in pool)
    w = [math.exp((a.score - m) / temp) for a in pool]
    z = sum(w)
    dist = [(a, x / z) for a, x in zip(pool, w)]
    if not (tft and mem is not None and mem.followed is False):          # (a foe that stopped following the obvious line is left as is)
        from .foemodel import adjust
        dist = adjust(dist, sit.foe.comb.species, float(sit.foe.hp_frac))        # nudge toward what such foes really do (0 effect unless learned)
    return dist


def _cap(frac: float, view: MonView) -> float:
    return min(frac, view.hp_frac)


def _payoff(sit: Situation, dex: Dex, ours: Action, theirs: Action, base: float) -> float:
    me, foe = sit.me, sit.foe
    fld = _field(sit)
    faster = _faster(me, foe)
    bench = {b.comb.species: b for b in sit.bench}
    fbench = {b.comb.species: b for b in sit.foe_bench}

    def foe_hit(target: MonView) -> Tuple[float, float]:
        if theirs.kind != "move":
            return 0.0, 0.0
        return _dmg(dex, foe, target, theirs.name, fld)

    if ours.kind == "move":
        omid = to_id(ours.name)
        if omid in ("protect", "detect"):
            return base if theirs.kind == "move" else 0.6 * base       # blocks whatever they click; nothing to block if they switch
        if omid in ("counter", "mirrorcoat"):
            if theirs.kind != "move":
                return 0.0                                              # they switched or did something else: it fails
            from .movelogic import counter_returns
            f_avg, f_mx = foe_hit(me)
            tm = to_id(theirs.name)
            cat = ""
            try:
                cat = dex.get_move(theirs.name)["category"]
            except KeyError:
                pass
            hp_move = tm.startswith("hiddenpower")
            ok = (cat == "Physical" or hp_move) if omid == "counter" else (cat == "Special" and not hp_move)
            if not ok or f_mx >= me.hp_frac:
                return -_cap(f_avg, me)
            return min(foe.hp_frac, 2.0 * f_avg * me.comb.stats["hp"] / max(1.0, foe.comb.stats["hp"])) - _cap(f_avg, me)
        try:
            is_att = dex.get_move(ours.name)["category"] != "Status"
        except KeyError:
            is_att = False
        if theirs.kind == "switch":
            tgt = fbench.get(theirs.name)
            if is_att and tgt is not None:
                avg, _ = _dmg(dex, me, tgt, ours.name, fld)
                return _cap(avg, tgt)
            return 0.6 * base                  # status / setup against a switch-in: partly wasted
        f_avg, f_mx = foe_hit(me)
        f_avg = _cap(f_avg, me)
        if not is_att:
            return base - f_avg
        o_avg, o_mx = _dmg(dex, me, foe, ours.name, fld)
        o_avg = _cap(o_avg, foe)
        if to_id(ours.name) == "focuspunch":
            faster = False                       # priority -3: always last
            if f_avg > 0:
                o_avg = 0.0                      # we get hit, so Focus Punch does nothing
        if faster is True and o_mx >= foe.hp_frac:
            f_avg = 0.0                          # we KO first
        if faster is False and f_mx >= me.hp_frac:
            o_avg = 0.0                          # they KO first
        if omid in ("explosion", "selfdestruct"):
            f_avg = 0.0 if (faster is True or f_mx < me.hp_frac) else f_avg
            return o_avg - 0.6 * me.hp_frac                             # the Pokemon is gone either way
        return o_avg - f_avg
    # we switch
    tgt = bench.get(ours.name)
    if tgt is None:
        return base
    if theirs.kind == "move":
        avg, _ = foe_hit(tgt)
        give = max([a for a, _, _ in _dmg_all(dex, tgt, foe, fld)] or [0.0])
        return -_cap(avg, tgt) + 0.15 * give
    return 0.0


def _dmg_all(dex, att, dfn, fld):
    from .brain import _dmg_list
    return _dmg_list(dex, att, dfn, fld)


def rank_with_prediction(sit: Situation, dex: Dex, p: Persona, mem: Optional[Memory] = None) -> List[Action]:
    base = rank_actions(sit, dex, p)
    if p.predict <= 0 or not base:
        return base
    dist = foe_distribution(sit, dex, mem, tft=p.tit_for_tat)
    if not dist:
        return base
    evs = [sum(prob * _payoff(sit, dex, a, f, a.score) for f, prob in dist) for a in base]
    lo = min(evs)                              # shift so scores stay >= 0 like the base scores (thresholds elsewhere assume that)
    out = []
    for a, ev in zip(base, evs):
        score = (1 - p.predict) * a.score + p.predict * (ev - lo)
        out.append(replace(a, score=score, why=a.why + " [predicted]"))
    out.sort(key=lambda x: -x.score)
    return out
