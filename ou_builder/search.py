"""Lookahead search for the practice agents.

The old brain scored every action with one-ply heuristics. This module plays the position out:
for every pair (my action, the foe's action) it simulates the turn with an expected-value forward
model (speed order, priority, damage, status, hazards, sand, recovery, Rest, Endure, Explosion,
trapping...), repeats that for the next turn(s), scores the resulting positions by whole-team
material, and solves the simultaneous-move matrix at every node (a small zero-sum game solved by
fictitious play), so a play is only good if it is good against what the foe could do back.

Nothing here imports poke-env. Honest limits: expected values, not full probability trees (no
crit/roll branching); the foe's set is whatever the caller supplies; Substitute, Baton Pass, Taunt,
Encore, screens, Perish Song and Destiny Bond are not modelled (such moves are simply not offered).
"""
from __future__ import annotations

import math
import random
from dataclasses import replace
from typing import List, Optional, Tuple

from .brain import (BOOST_MOVES, PARA_MOVES, RECOVERY, SELFKO, SLEEP_MOVES, TOXIC_MOVES, Action, MonView, Persona,
                    Situation, _accuracy, endeavor_damage)
from .calc import Combatant, Field, damage
from .dex import Dex
from .ids import to_id
from .playbook import PlayCtx, Playbook, action_bonus, load_playbook
from .valuemodel import BLEND, learned_leaf

PRIORITY = {"quickattack": 1, "extremespeed": 1, "machpunch": 1, "fakeout": 1, "protect": 3, "detect": 3,
            "endure": 3, "vitalthrow": -1, "focuspunch": -3, "counter": -5, "mirrorcoat": -5, "roar": -6,
            "whirlwind": -6}
BOOSTS = {"swordsdance": {"atk": 2}, "calmmind": {"spa": 1, "spd": 1}, "bulkup": {"atk": 1, "def": 1},
          "dragondance": {"atk": 1, "spe": 1}, "curse": {"atk": 1, "def": 1, "spe": -1}, "agility": {"spe": 2},
          "amnesia": {"spd": 2}, "meditate": {"atk": 1}, "irondefense": {"def": 2}}
HEAL_HALF = RECOVERY | {"rest_"}          # rest is handled separately
RECOIL = {"doubleedge": 1 / 3, "takedown": 0.25, "submission": 0.25}
WEATHER_MOVES = {"sandstorm": "sandstorm", "raindance": "rain", "sunnyday": "sun", "hail": "hail"}
STATUS_HANDLED = (SLEEP_MOVES | PARA_MOVES | TOXIC_MOVES | RECOVERY | set(BOOSTS) | set(WEATHER_MOVES)
                  | {"willowisp", "rest", "spikes", "protect", "detect", "endure", "roar", "whirlwind", "leechseed",
                     "wish", "sleeptalk", "counter", "mirrorcoat"})
STATUS_IMMUNE = {"Steel": {"tox", "psn"}, "Poison": {"tox", "psn"}, "Fire": {"brn"}, "Electric": {"par"}, "Ice": {"frz"}}
TRAPPERS = {"arenatrap": "grounded", "magnetpull": "Steel", "shadowtag": "all"}
ALIVE = 0.12          # value of a living Pokemon at ~0% HP (its HP adds the rest up to 1.0)
WINCON_MULT = 1.4     # our win condition counts this much more than an ordinary Pokemon
TEMPO_W = 0.06        # weight of the head-to-head race term at leaves
HP_POW = 1.0          # <1 makes damage near KO count for more than damage on a healthy Pokemon
STATUS_COST = {"slp": 0.30, "par": 0.16, "brn": 0.18, "psn": 0.10, "tox": 0.18, "frz": 0.5}


class SMon:
    __slots__ = ("comb", "hp", "status", "slp", "tox", "boosts", "moves", "seed")

    def __init__(self, comb, hp, status="", moves=(), boosts=None, slp=0, tox=0, seed=False):
        self.comb, self.hp, self.status, self.moves = comb, hp, status, tuple(moves)
        self.boosts = dict(boosts or {})
        self.slp, self.tox, self.seed = slp, tox, seed

    def copy(self):
        return SMon(self.comb, self.hp, self.status, self.moves, self.boosts, self.slp, self.tox, self.seed)

    @property
    def alive(self):
        return self.hp > 0.0


class Side:
    __slots__ = ("mons", "act", "spikes", "unseen", "wish", "pstreak", "protect", "endure", "hit_by", "switched")

    def __init__(self, mons, act=0, spikes=0, unseen=0):
        self.mons, self.act, self.spikes, self.unseen = mons, act, spikes, unseen
        self.wish = 0
        self.pstreak = 0
        self.protect = self.endure = self.switched = False
        self.hit_by = None

    def clone(self):
        s = Side([m.copy() for m in self.mons], self.act, self.spikes, self.unseen)
        s.wish, s.pstreak = self.wish, self.pstreak
        return s

    @property
    def a(self) -> SMon:
        return self.mons[self.act]

    def alive_bench(self):
        return [i for i, m in enumerate(self.mons) if m.alive and i != self.act]

    def lost(self):
        return not any(m.alive for m in self.mons) and self.unseen <= 0


class State:
    __slots__ = ("me", "foe", "weather")

    def __init__(self, me, foe, weather=""):
        self.me, self.foe, self.weather = me, foe, weather

    def clone(self):
        return State(self.me.clone(), self.foe.clone(), self.weather)


def _smon(v: MonView, moves) -> SMon:
    c = v.comb
    slp = 2 if v.status == "slp" else 0
    return SMon(c, max(0.0, v.hp_frac), v.status, [to_id(m) for m in moves], v.boosts or c.boosts, slp,
                1 if v.status == "tox" else 0)


def state_from_situation(sit: Situation, forced: bool = False) -> State:
    me = [] if forced else [_smon(sit.me, sit.me.usable_moves or sit.me.comb.moves)]
    for b in sit.bench:
        me.append(_smon(b, b.usable_moves or b.comb.moves))
    foe = [_smon(sit.foe, sit.foe.comb.moves or [])]
    for b in sit.foe_bench:
        foe.append(_smon(b, b.comb.moves or []))
    unseen = max(0, sit.foe_bench_alive - len(sit.foe_bench))
    return State(Side(me, 0, sit.my_spikes), Side(foe, 0, sit.foe_spikes, unseen), sit.weather)


class Engine:
    def __init__(self, dex: Dex, persona: Optional[Persona] = None):
        self.wincon = ()
        self.dex = dex
        self.p = persona
        self.dcache = {}
        self.mcache = {}
        self.ab = min(1.3, max(0.8, persona.attack_bias)) if persona else 1.0

    # ------------------------------------------------------------------ data
    def info(self, mid: str) -> Optional[dict]:
        r = self.mcache.get(mid, 0)
        if r != 0:
            return r
        try:
            m = self.dex.get_move(mid)
        except KeyError:
            self.mcache[mid] = None
            return None
        acc = _accuracy(self.dex, mid)
        r = {"cat": m["category"], "type": m["type"], "acc": acc,
             "prio": PRIORITY.get(mid, m.get("priority", 0) or 0)}
        self.mcache[mid] = r
        return r

    def dmg(self, a: SMon, d: SMon, mid: str, weather: str) -> Tuple[float, float]:
        """(average, max) damage as a fraction of the DEFENDER's max HP; accuracy not applied."""
        if mid == "endeavor":
            e = endeavor_damage(a.hp, a.comb.stats["hp"], d.hp, d.comb.stats["hp"], d.comb.types)
            return e, e
        key = (id(a.comb), id(d.comb), mid, a.boosts.get("atk", 0), a.boosts.get("spa", 0), d.boosts.get("def", 0),
               d.boosts.get("spd", 0), a.status == "brn", int(48 * a.hp) if mid in ("reversal", "flail") else 0,
               weather)
        r = self.dcache.get(key)
        if r is None:
            ac = replace(a.comb, boosts=dict(a.boosts), status="brn" if a.status == "brn" else "",
                         meta=dict(a.comb.meta, hp_frac=a.hp))
            dc = replace(d.comb, boosts=dict(d.boosts), status="")
            try:
                x = damage(ac, dc, mid, self.dex, Field(weather=weather))
                r = ((x.min_pct + x.max_pct) / 200.0, x.max_pct / 100.0)
            except KeyError:
                r = (0.0, 0.0)
            self.dcache[key] = r
        return r

    @staticmethod
    def speed(m: SMon) -> float:
        s = m.comb.stats["spe"]
        b = m.boosts.get("spe", 0)
        s = s * (2 + b) / 2 if b >= 0 else s * 2 / (2 - b)
        return s / 4 if m.status == "par" else s

    @staticmethod
    def _grounded(m: SMon) -> bool:
        return "Flying" not in m.comb.types and to_id(m.comb.ability) != "levitate"

    def trapped(self, mine: SMon, other: SMon) -> bool:
        t = TRAPPERS.get(to_id(other.comb.ability))
        if t is None or "Ghost" in mine.comb.types:
            return False
        if t == "all":
            return True
        if t == "Steel":
            return "Steel" in mine.comb.types
        return self._grounded(mine)

    # ------------------------------------------------------------------ actions
    def quick(self, b: SMon, other: SMon, weather: str) -> float:
        """Rough matchup value for ordering/pruning switch candidates (higher = better to bring in)."""
        give = max([self.dmg(b, other, m, weather)[0] for m in b.moves if (self.info(m) or {}).get("cat") not in (None, "Status")] or [0.0])
        take = max([self.dmg(other, b, m, weather)[0] for m in other.moves if (self.info(m) or {}).get("cat") not in (None, "Status")] or [0.0])
        return give - take + 0.15 * b.hp

    def actions(self, st: State, mine: bool, max_sw: int, usable=None, can_switch=True):
        s, o = (st.me, st.foe) if mine else (st.foe, st.me)
        a, e = s.a, o.a
        acts = []
        if a.status == "slp" and a.slp > 0:
            acts.append(("m", "sleeptalk" if "sleeptalk" in a.moves else "_sleep"))
        else:
            for mid in (usable if usable is not None else a.moves):
                mid = to_id(mid)
                inf = self.info(mid)
                if inf is None or mid == "sleeptalk":
                    continue
                if inf["cat"] == "Status" and mid not in STATUS_HANDLED:
                    continue
                if mid == "dreameater" and e.status != "slp":
                    continue
                acts.append(("m", mid))
        if can_switch and not self.trapped(a, e):
            cands = sorted(s.alive_bench(), key=lambda i: -self.quick(s.mons[i], e, st.weather))
            acts += [("s", i) for i in cands[:max_sw]]
        if not acts:
            acts.append(("m", "_sleep"))
        return acts

    # ------------------------------------------------------------------ turn simulation
    def step(self, st: State, am, fm) -> State:
        s = st.clone()
        sides = (s.me, s.foe)
        acts = (am, fm)
        for sd in sides:
            sd.protect = sd.endure = sd.switched = False
            sd.hit_by = None
        # pursuit catches a switching target
        for i in (0, 1):
            j = 1 - i
            if acts[i][0] == "m" and acts[i][1] == "pursuit" and acts[j][0] == "s" and sides[i].a.alive:
                self._attack(s, i, "pursuit", 2.0, 1.0)
        for i in (0, 1):
            if acts[i][0] == "s":
                self._switch_in(s, i, acts[i][1])
        movers = [i for i in (0, 1) if acts[i][0] == "m"]

        def key(i):
            mid = acts[i][1]
            inf = self.info(mid) or {"prio": 0}
            return (-inf["prio"], -self.speed(sides[i].a), i == 0)   # ties: the foe is assumed to move first
        movers.sort(key=key)
        for i in movers:
            if sides[i].a.alive:
                if acts[i][1] == "pursuit" and sides[1 - i].switched and acts[1 - i][0] == "s":
                    continue                    # already hit the switching target above
                self._use(s, i, acts[i][1])
        self._end_turn(s)
        return s

    def _switch_in(self, s: State, i: int, idx: int):
        sd = (s.me, s.foe)[i]
        old = sd.a
        old.boosts = {}
        old.tox = 1 if old.status == "tox" else 0
        old.seed = False
        sd.act = idx
        sd.switched = True
        self._on_enter(s, sd)

    def _on_enter(self, s: State, sd: Side):
        m = sd.a
        if sd.spikes and self._grounded(m):
            m.hp = max(0.0, m.hp - (0.125, 1 / 6, 0.25)[min(sd.spikes, 3) - 1])

    def _use(self, s: State, i: int, mid: str):
        sd, od = (s.me, s.foe)[i], (s.foe, s.me)[i]
        a, d = sd.a, od.a
        if a.status == "slp":
            a.slp -= 1
            if a.slp <= 0:
                a.status, a.slp = "", 0
            elif mid != "sleeptalk":
                return
        if mid == "_sleep":
            return
        mult = 0.75 if a.status == "par" else 1.0
        if a.status == "frz":
            return
        inf = self.info(mid)
        if inf is None:
            return
        if mid != "protect" and mid != "detect":
            sd.pstreak = 0
        if mid == "sleeptalk":
            if a.status != "slp":
                return
            best, bm = 0.0, None
            for m in a.moves:
                x = self.info(m)
                if x and x["cat"] != "Status" and m not in ("sleeptalk", "focuspunch"):
                    v = self.dmg(a, d, m, s.weather)[0] * x["acc"]
                    if v > best:
                        best, bm = v, m
            if bm:
                self._attack(s, i, bm, 0.5, mult)       # random move among the others: about half the best
            return
        if mid in SELFKO:
            if od.protect:
                a.hp = 0.0
                return
            self._attack(s, i, mid, 1.0, 1.0)
            a.hp = 0.0
            return
        if inf["cat"] != "Status":
            if mid == "focuspunch" and sd.hit_by is not None:
                return
            if mid == "dreameater" and d.status != "slp":
                return
            self._attack(s, i, mid, 1.0, mult)
            if mid == "rapidspin" and a.alive:
                sd.spikes = 0
                a.seed = False
            return
        self._status(s, i, mid, sd, od, a, d, inf)

    def _attack(self, s: State, i: int, mid: str, power: float, mult: float):
        sd, od = (s.me, s.foe)[i], (s.foe, s.me)[i]
        a, d = sd.a, od.a
        if not a.alive or not d.alive:
            return
        inf = self.info(mid)
        if od.protect:
            return
        avg, mx = self.dmg(a, d, mid, s.weather)
        if avg <= 0:
            return
        dealt = avg * power * inf["acc"] * mult
        before = d.hp
        d.hp = before - dealt
        if d.hp <= 0.015:
            d.hp = 0.0
            if od.endure and before > 0.0:
                d.hp = 0.005
        od.hit_by = (mid, inf["type"], dealt)
        if mid in RECOIL and a.alive:
            a.hp = max(0.0, a.hp - dealt * d.comb.stats["hp"] / a.comb.stats["hp"] * RECOIL[mid])

    def _status_ok(self, d: SMon, sid: str) -> bool:
        if d.status:
            return False
        from .brain import ABILITY_BLOCKS_STATUS
        if sid in ABILITY_BLOCKS_STATUS.get("" if (getattr(d.comb, "meta", None) or {}).get("ability_guess") else to_id(d.comb.ability or ""), ()):
            return False
        return not any(sid in STATUS_IMMUNE.get(t, ()) for t in d.comb.types)

    def _status(self, s, i, mid, sd, od, a, d, inf):
        if mid in ("protect", "detect"):
            if sd.pstreak == 0:
                sd.protect = True
            sd.pstreak += 1
            return
        sd.pstreak = 0
        if mid == "endure":
            sd.endure = True
            return
        if mid == "counter" or mid == "mirrorcoat":
            if sd.hit_by is not None:
                phys = sd.hit_by[1] in ("Normal", "Fighting", "Flying", "Ground", "Rock", "Bug", "Ghost", "Poison", "Steel")
                if phys == (mid == "counter"):
                    d.hp = max(0.0, d.hp - 2 * sd.hit_by[2] * a.comb.stats["hp"] / d.comb.stats["hp"])
            return
        if od.protect and mid not in RECOVERY and mid not in BOOSTS and mid not in ("rest", "spikes", "wish") \
                and mid not in WEATHER_MOVES:
            return
        acc = inf["acc"]
        if mid in SLEEP_MOVES:
            if self._status_ok(d, "slp") and not any(m.status == "slp" for m in od.mons if m.alive):   # sleep clause
                d.status, d.slp = "slp", 2
                if acc < 0.7:
                    d.status = ""        # unreliable sleep (Hypnosis, Sing...) is not assumed to land
        elif mid in PARA_MOVES:
            if self._status_ok(d, "par") and not (mid == "thunderwave" and "Ground" in d.comb.types):
                d.status = "par"
        elif mid in TOXIC_MOVES:
            if self._status_ok(d, "tox"):
                d.status, d.tox = "tox", 1
        elif mid == "willowisp":
            if self._status_ok(d, "brn"):
                d.status = "brn"
        elif mid in RECOVERY:
            a.hp = min(1.0, a.hp + 0.5)
        elif mid == "rest":
            if a.hp < 1.0 or a.status:
                a.hp, a.status, a.slp, a.tox = 1.0, "slp", 2, 0
        elif mid == "wish":
            sd.wish = 2
        elif mid in BOOSTS:
            for k, v in BOOSTS[mid].items():
                a.boosts[k] = max(-6, min(6, a.boosts.get(k, 0) + v))
        elif mid == "spikes":
            if od.spikes < 3:
                od.spikes += 1
        elif mid in WEATHER_MOVES:
            s.weather = WEATHER_MOVES[mid]
        elif mid == "leechseed":
            if "Grass" not in d.comb.types:
                d.seed = True
        elif mid in ("roar", "whirlwind"):
            cand = od.alive_bench()
            if cand:
                # average over the possible drag-ins: pick the one a random roll would most often give; use the median
                idx = cand[len(cand) // 2]
                self._switch_in(s, 1 - i, idx)

    def _end_turn(self, s: State):
        for sd, od in ((s.me, s.foe), (s.foe, s.me)):
            a = sd.a
            if not a.alive:
                continue
            w = s.weather
            if w == "sandstorm" and not any(t in ("Rock", "Ground", "Steel") for t in a.comb.types) \
                    and to_id(a.comb.ability) not in ("sandveil",):
                a.hp = max(0.0, a.hp - 1 / 16)
            if w == "hail" and "Ice" not in a.comb.types:
                a.hp = max(0.0, a.hp - 1 / 16)
            if to_id(a.comb.item) == "leftovers" and a.hp > 0:
                a.hp = min(1.0, a.hp + 1 / 16)
            if a.status in ("psn", "brn"):
                a.hp = max(0.0, a.hp - 0.125)
            elif a.status == "tox":
                a.hp = max(0.0, a.hp - min(15, a.tox) / 16)
                a.tox += 1
            if a.seed and od.a.alive:
                x = min(a.hp, 0.125)
                a.hp -= x
                od.a.hp = min(1.0, od.a.hp + x)
            if sd.wish > 0:
                sd.wish -= 1
                if sd.wish == 0:
                    a.hp = min(1.0, a.hp + 0.5)
        for sd, od in ((s.me, s.foe), (s.foe, s.me)):
            if not sd.a.alive:
                self._replace(s, sd, od)

    def _replace(self, s: State, sd: Side, od: Side):
        cands = sd.alive_bench()
        if not cands:
            return
        e = od.a
        best = max(cands, key=lambda i: self.quick(sd.mons[i], e, s.weather) + 0.1 * (self.speed(sd.mons[i]) > self.speed(e)))
        sd.act = best
        sd.switched = True
        self._on_enter(s, sd)

    # ------------------------------------------------------------------ evaluation
    def evaluate(self, st: State) -> float:
        if st.me.lost():
            return -50.0
        if st.foe.lost():
            return 50.0
        base = self._side_value(st, st.me) - self.ab * self._side_value(st, st.foe)
        lv = learned_leaf(st)                      # fitted from real games (valuemodel.py); None until a good fit exists
        if lv is not None:
            base = (1.0 - BLEND) * base + BLEND * lv
        return base + self._tempo(st)

    def _side_value(self, st: State, sd: Side) -> float:
        v = 0.0
        other = st.foe if sd is st.me else st.me
        n_alive = 0
        for k, m in enumerate(sd.mons):
            if not m.alive:
                continue
            n_alive += 1
            x = ALIVE + (1.0 - ALIVE) * (m.hp ** HP_POW)
            if sd is st.me and to_id(m.comb.species) in self.wincon:
                x *= WINCON_MULT        # protect the Pokemon the team is built to win with
            x -= STATUS_COST.get(m.status, 0.0) * (0.5 + 0.5 * m.hp) if m.status != "slp" or m.slp > 0 else 0
            if k == sd.act:
                for st_ in ("atk", "spa", "spe", "def", "spd"):
                    b = m.boosts.get(st_, 0)
                    x += 0.05 * max(-3, min(3, b)) if st_ in ("atk", "spa", "spe") else 0.03 * max(-3, min(3, b))
                if m.seed:
                    x -= 0.06
            v += x
        v += 0.85 * sd.unseen
        # hazards waiting on this side
        bench = max(0, n_alive - 1) + sd.unseen
        v -= 0.05 * sd.spikes * bench
        return v

    def _tempo(self, st: State) -> float:
        """Small bonus for who wins the current head-to-head race (so depth-limited leaves are not blind)."""
        a, e = st.me.a, st.foe.a
        if not a.alive or not e.alive:
            return 0.0
        mine = max([self.dmg(a, e, m, st.weather)[0] * (self.info(m) or {"acc": 1})["acc"] for m in a.moves
                    if (self.info(m) or {}).get("cat") not in (None, "Status")] or [0.0])
        theirs = max([self.dmg(e, a, m, st.weather)[0] * (self.info(m) or {"acc": 1})["acc"] for m in e.moves
                      if (self.info(m) or {}).get("cat") not in (None, "Status")] or [0.0])
        t_me = e.hp / mine if mine > 0.01 else 9.0       # turns for me to KO them
        t_foe = a.hp / theirs if theirs > 0.01 else 9.0
        fast = self.speed(a) > self.speed(e)
        diff = (t_foe - t_me) + (0.4 if fast else -0.4)
        return TEMPO_W * max(-3.0, min(3.0, diff))

    # ------------------------------------------------------------------ search
    def value(self, st: State, depth: int, width: int = 2) -> float:
        if st.me.lost() or st.foe.lost() or depth <= 0:
            return self.evaluate(st)
        A = self.actions(st, True, width)
        B = self.actions(st, False, width)
        M = [[self.value(self.step(st, a, b), depth - 1, width) for b in B] for a in A]
        return solve(M)[0]

    def root(self, st: State, depth: int, usable, can_switch: bool, width: int = 3):
        A = self.actions(st, True, width, usable, can_switch)
        B = self.actions(st, False, width)
        M = [[self.value(self.step(st, a, b), depth - 1, 2) for b in B] for a in A]
        return A, B, M


def solve(M: List[List[float]], iters: int = 120) -> Tuple[float, List[float], List[float]]:
    """Zero-sum matrix game (row player maximises) by fictitious play. Exact for pure saddle points,
    a close approximation otherwise."""
    n, m = len(M), len(M[0])
    if n == 1:
        j = min(range(m), key=lambda j: M[0][j])
        return M[0][j], [1.0], [1.0 if k == j else 0.0 for k in range(m)]
    if m == 1:
        i = max(range(n), key=lambda i: M[i][0])
        return M[i][0], [1.0 if k == i else 0.0 for k in range(n)], [1.0]
    maximin = max(min(r) for r in M)
    minimax = min(max(M[i][j] for i in range(n)) for j in range(m))
    if maximin >= minimax - 1e-9:                      # saddle point: pure strategies
        i = max(range(n), key=lambda i: min(M[i]))
        j = min(range(m), key=lambda j: max(M[k][j] for k in range(n)))
        return maximin, [1.0 if k == i else 0.0 for k in range(n)], [1.0 if k == j else 0.0 for k in range(m)]
    rc = [0.0] * n          # row payoffs vs the column player's empirical mix
    cc = [0.0] * m
    rn = [0] * n
    cn = [0] * m
    i, j = 0, 0
    for t in range(iters):
        rn[i] += 1
        cn[j] += 1
        for k in range(m):
            cc[k] += M[i][k]
        for k in range(n):
            rc[k] += M[k][j]
        i = max(range(n), key=lambda k: rc[k])
        j = min(range(m), key=lambda k: cc[k])
    tot = float(sum(rn))
    p = [x / tot for x in rn]
    q = [x / tot for x in cn]
    val = sum(p[a] * q[b] * M[a][b] for a in range(n) for b in range(m))
    return val, p, q


# ----------------------------------------------------------------------------- decision layer

_ENGINES = {}
_PB = []


def get_playbook() -> Playbook:
    if not _PB:
        _PB.append(load_playbook())
    return _PB[0]


def set_playbook(pb: Optional[Playbook]):
    _PB.clear()
    if pb is not None:
        _PB.append(pb)
SPECIAL_WHY = ("endure into low-HP Reversal/Flail", "remove sand for Reversal/Flail")


def _engine(dex: Dex, persona: Persona) -> Engine:
    k = (id(dex), persona.name, persona.attack_bias)
    e = _ENGINES.get(k)
    if e is None or len(e.dcache) > 300000:
        e = _ENGINES[k] = Engine(dex, persona)
    return e


def _name(st: State, act) -> Tuple[str, str]:
    return ("move", act[1]) if act[0] == "m" else ("switch", st.me.mons[act[1]].comb.species)


ADAPT = 1.0     # extra turns of lookahead per fainted Pokemon on our side (0 = fixed depth)
MAX_DEPTH = 4


def adaptive_depth(st: State, base: int) -> int:
    """Fewer Pokemon left means fewer branches, so look further ahead: base depth plus one turn per
    Pokemon we have lost (capped)."""
    lost = max(0, 6 - sum(1 for m in st.me.mons if m.alive))
    lost_foe = max(0, 6 - sum(1 for m in st.foe.mons if m.alive) - st.foe.unseen)
    return max(1, min(MAX_DEPTH, base + int(ADAPT * max(lost, lost_foe // 2))))


NODE_BUDGET = 800      # rough cap on positions examined below the root, so deeper search stays fast
MAX_DEPTH = 3


def adaptive_depth(st: State, base: int, team_size: int = 6) -> int:
    """Look further ahead as the game thins out: +1 turn for every 2 Pokemon our side has lost (counting the
    bigger of the two sides' losses), limited by how many options each side still has."""
    lost = max(team_size - sum(m.alive for m in st.me.mons), team_size - (sum(m.alive for m in st.foe.mons) + st.foe.unseen))
    d = base + max(0, lost) // 2
    opts = lambda sd: len(sd.a.moves) + min(2, len(sd.alive_bench()))
    branch = max(2, opts(st.me) * opts(st.foe))
    while d > base and branch ** (d - 1) > NODE_BUDGET:
        d -= 1
    return max(1, min(d, MAX_DEPTH))


def search_decide(sit: Situation, dex: Dex, persona: Persona, rng=None, mem=None) -> Optional[Action]:
    rng = rng or random
    st = state_from_situation(sit)
    eng = _engine(dex, persona)
    eng.wincon = tuple(sit.wincon)
    depth = adaptive_depth(st, persona.depth)
    A, B, M = eng.root(st, depth, sit.me.usable_moves or None, sit.can_switch and not sit.me.trapped)
    if not A or not B:
        return None
    _, _, q = solve(M)
    mix = list(q)
    if persona.predict > 0:
        from .predict import foe_distribution
        dist = foe_distribution(sit, dex, mem, tft=persona.tit_for_tat)
        prior = [0.0] * len(B)
        for act, pr in dist:
            for j, b in enumerate(B):
                if b[0] == "m" and act.kind == "move" and to_id(act.name) == b[1]:
                    prior[j] += pr
                elif b[0] == "s" and act.kind == "switch" and to_id(act.name) == to_id(st.foe.mons[b[1]].comb.species):
                    prior[j] += pr
        z = sum(prior)
        if z > 0:
            w = persona.predict
            mix = [w * pj / z + (1 - w) * qj for pj, qj in zip(prior, q)]
    ev = [sum(mix[j] * M[i][j] for j in range(len(B))) for i in range(len(A))]
    # keep legacy special-case plays (Endure into Reversal, clearing sand) alive: the search cannot see those plans
    try:
        from .brain import rank_actions
        legacy = {a.name: a for a in rank_actions(sit, dex, persona)}
    except Exception:
        legacy = {}
    pb = persona_playbook(persona.playbook) if persona.playbook else get_playbook()
    foe_sp = st.foe.a.comb.species
    used = set(sit.foe_used)
    ctx = play_ctx(sit, dex if pb.needs_damage() else None)
    boosts = dict(sit.me.boosts or {})
    hps = {to_id(b.comb.species): float(b.hp_frac) for b in sit.bench}
    for i, a in enumerate(A):
        if a[0] == "m":
            ev[i] += action_bonus(pb, dex, foe_sp, used, "move", a[1], my_species=st.me.a.comb.species,
                                  my_boosts=boosts, ctx=ctx)
        else:
            tm = st.me.mons[a[1]]
            ev[i] += action_bonus(pb, dex, foe_sp, used, "switch", tm.comb.species, tm.comb.types,
                                  my_species=st.me.a.comb.species, my_boosts=boosts, ctx=ctx,
                                  target_hp=hps.get(to_id(tm.comb.species)))
        la = legacy.get(a[1]) if a[0] == "m" else None
        if la is not None and la.why in SPECIAL_WHY and la.score >= 0.6:
            ev[i] += 0.15
        if a[0] == "s":
            if sit.switch_streak >= 2:
                ev[i] -= 0.04 * (sit.switch_streak - 1)
            if sit.turn > 150:
                ev[i] -= 0.15
        if a[1] == "_sleep":
            ev[i] -= 0.0
    order = sorted(range(len(A)), key=lambda i: -ev[i])
    if persona.noise > 0:
        noisy = [(ev[i] + rng.gauss(0, persona.noise), i) for i in range(len(A))]
        order = [i for _, i in sorted(noisy, reverse=True)]
    pick = order[0]
    if len(order) >= 2 and persona.mixup > 0 and rng.random() < persona.mixup:
        if ev[order[0]] - ev[order[1]] < 0.12:
            pick = order[1]
    elif len(order) >= 2 and persona.explore > 0 and rng.random() < persona.explore:
        top = [i for i in order[:3] if ev[order[0]] - ev[i] < 0.15]
        if len(top) >= 2:
            pick = rng.choices(top, weights=[math.exp((ev[i] - ev[order[0]]) / 0.08) for i in top])[0]
    kind, name = _name(st, A[pick])
    if name == "_sleep":
        return None
    if kind == "move":
        name = next((m for m in sit.me.usable_moves if to_id(m) == name), name)
    return Action(kind, name, ev[pick], "search" + ("" if pick == order[0] else " [mixup/explore]"),
                  "" if pick == order[0] else _name(st, A[order[0]])[1])


def search_forced_switch(sit: Situation, dex: Dex, persona: Persona, rng=None) -> Optional[str]:
    rng = rng or random
    if not sit.bench:
        return None
    st = state_from_situation(sit, forced=True)
    eng = _engine(dex, persona)
    best, best_v = None, -1e9
    for k in range(len(st.me.mons)):
        t = st.clone()
        t.me.act = k
        eng._on_enter(t, t.me)
        v = eng.value(t, 2, 2) if t.me.a.alive else -9.0
        v += rng.gauss(0, persona.noise) if persona.noise > 0 else 0.0
        v += forced_switch_bonus(sit, dex, persona, t.me.mons[k].comb.species)
        from .brain import fav_bonus
        v += fav_bonus(persona, t.me.mons[k].comb.species)
        if v > best_v:
            best, best_v = t.me.mons[k].comb.species, v
    return best


def forced_switch_bonus(sit: Situation, dex: Dex, persona: Optional[Persona], name: str) -> float:
    """Playbook 'switch to' bonus for a replacement after a faint ("vs suicune with skarmory: switch to registeel")."""
    try:
        pb = persona_playbook(persona.playbook) if persona is not None and persona.playbook else get_playbook()
        if not pb.rules:
            return 0.0
        b = next((x for x in sit.bench if to_id(x.comb.species) == to_id(name)), None)
        if b is None:
            return 0.0
        ctx = play_ctx(sit, dex if pb.needs_damage() else None)
        return float(action_bonus(pb, dex, sit.foe.comb.species, set(sit.foe_used), "switch", b.comb.species, b.comb.types,
                                  my_species=sit.me.comb.species, my_boosts=dict(sit.me.boosts or {}), ctx=ctx,
                                  target_hp=float(b.hp_frac)) or 0.0)
    except Exception:
        return 0.0


_PERSONA_PB: dict = {}


def persona_playbook(name: str) -> Playbook:
    """Shared playbook plus a persona's own rule file (examples/<name> or data/<name>), cached."""
    if name not in _PERSONA_PB:
        base = get_playbook()
        extra = load_playbook(name, roles=base.roles, only_path=True)
        _PERSONA_PB[name] = Playbook(rules=list(base.rules) + list(extra.rules), errors=list(extra.errors), roles=base.roles)
    return _PERSONA_PB[name]


def play_ctx(sit: Situation, dex: Optional[Dex] = None) -> PlayCtx:
    """HP of both active Pokemon, our switchable bench, and the foe Pokemon seen so far that are alive and on the bench.
    Only revealed foe Pokemon are in sit.foe_bench, so rules never rely on guesses about unrevealed ones."""
    from .brain import _dmg, _field
    from .agents import norm_move_id
    known = []
    for m in list(sit.foe.comb.moves or []) + list(sit.foe_used or ()):
        mid = norm_move_id(m)
        if mid and mid not in known:
            known.append(mid)
    dmg = []
    if dex is not None:
        for mid in known:
            try:
                dmg.append((mid, float(_dmg(dex, sit.foe, sit.me, mid, _field(sit))[1])))
            except Exception:
                pass                                              # a move the calculator cannot judge is simply left out
    return PlayCtx(my_hp=float(sit.me.hp_frac), foe_hp=float(sit.foe.hp_frac),
                   my_bench=tuple((b.comb.species, float(b.hp_frac)) for b in sit.bench) if sit.can_switch and not sit.me.trapped else (),
                   foe_bench=tuple((b.comb.species, float(b.hp_frac)) for b in sit.foe_bench),
                   turn=int(sit.turn), my_spikes=int(sit.my_spikes), foe_spikes=int(sit.foe_spikes), weather=sit.weather or "",
                   my_sub=bool(sit.me.substitute), foe_sub=bool(sit.foe.substitute),
                   foe_knows=tuple(known), foe_used=tuple(norm_move_id(m) for m in (sit.foe_used or ())), foe_dmg=tuple(dmg))


def apply_playbook(ranked: List[Action], sit: Situation, dex: Dex, persona: Optional[Persona] = None) -> List[Action]:
    """Add playbook bonuses to a list of scored actions (used by the one-ply brain). Returns a re-sorted list."""
    pb = persona_playbook(persona.playbook) if persona is not None and persona.playbook else get_playbook()
    boosts = dict(sit.me.boosts or {})
    if not pb.rules or not ranked:
        return ranked
    types = {to_id(b.comb.species): b.comb.types for b in sit.bench}
    hps = {to_id(b.comb.species): float(b.hp_frac) for b in sit.bench}
    used = set(sit.foe_used)
    ctx = play_ctx(sit, dex if pb.needs_damage() else None)
    # A rule may ask for a switch the scorer never considered (it only looks at switching when we are threatened).
    # Offer each such bench Pokemon as a zero-score switch, so a rule's bonus alone decides whether it is played.
    if sit.can_switch and not sit.me.trapped:
        have = {to_id(a.name) for a in ranked if a.kind == "switch"}
        extra = []
        for bm in sit.bench:
            if to_id(bm.comb.species) in have or float(bm.hp_frac) <= 0.0:
                continue
            gain = action_bonus(pb, dex, sit.foe.comb.species, used, "switch", bm.comb.species, bm.comb.types,
                                my_species=sit.me.comb.species, my_boosts=boosts, ctx=ctx, target_hp=float(bm.hp_frac))
            if gain and gain > 0:
                extra.append(Action("switch", bm.comb.species, 0.0, "playbook"))
        ranked = list(ranked) + extra
    out = []
    for a in ranked:
        if a.kind == "move":
            b = action_bonus(pb, dex, sit.foe.comb.species, used, "move", a.name, my_species=sit.me.comb.species,
                             my_boosts=boosts, ctx=ctx)
        else:
            b = action_bonus(pb, dex, sit.foe.comb.species, used, "switch", a.name, types.get(to_id(a.name)),
                             my_species=sit.me.comb.species, my_boosts=boosts, ctx=ctx, target_hp=hps.get(to_id(a.name)))
        out.append(replace_action(a, b) if b else a)
    out.sort(key=lambda x: -x.score)
    return out


def replace_action(a: Action, bonus: float) -> Action:
    return Action(a.kind, a.name, a.score + bonus, (a.why + " [playbook]").strip())
