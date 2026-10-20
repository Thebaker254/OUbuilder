"""Exact endgame solver: one Pokemon left on each side.

The ordinary brain and the look-ahead (search.py) work with averages: a 90%-accurate Rock Slide is "90% of its damage", and critical hits
do not exist. In a last-Pokemon standoff that is not good enough. QueenRainy vs Kaboom, turn 22 (smogtours-gen3ou-978758): Salamence at
94% against a -1 Aerodactyl at 65% that is faster and Double-Edges for ~43%. Rock Slide now, Dragon Dance first, Dragon Dance then Hidden
Power Flying -- on averages they look alike. Counted out exactly they are 98.4%, 98.4% and 94.1% (Hidden Power Flying loses to one more
Double-Edge crit than Rock Slide does, because Dragon Dance gives Aerodactyl another turn).

This module plays the position out as a tree of every outcome that matters:
  - each attack: miss / hit with one of four damage rolls / critical hit (1/16, 1/8 for high-crit moves; Gen 3 crits ignore the
    attacker's drops and the defender's boosts) with two rolls;
  - flinch (30% Rock Slide...) when the faster Pokemon flinches the slower, secondary paralysis / burn / poison, full paralysis (25%);
  - speed order with boosts and paralysis, priority moves, speed ties (50/50);
  - recoil, drain, Explosion, boosts (Dragon Dance, Swords Dance, Calm Mind, Curse...), recovery, Rest (two turns asleep), Toxic /
    Thunder Wave / Will-O-Wisp, sandstorm, Leftovers, burn and poison damage.
Each turn is a simultaneous-move game (both sides choose without seeing the other's choice), solved at every node; the value is the exact
chance to win. Positions that come up again are looked up, not recomputed. It searches deeper and deeper until a time budget runs out
(TIME_BUDGET) and then uses the deepest complete answer. Past the search horizon a position is valued by how many turns each side needs to
knock the other out.

Used only when both sides have exactly one Pokemon left, and only when every move our Pokemon has is one the solver understands (otherwise
the ordinary brain decides). Off for a bot with "endgame" in persona.off.
"""
from __future__ import annotations

import math
import time
from dataclasses import replace
from typing import Dict, List, Optional, Tuple

from .calc import Field, _boost, damage
from .ids import to_id

TIME_BUDGET = 0.6           # seconds per decision
MAX_DEPTH = 8
MIN_DEPTH = 3              # a shallower answer (time ran out) is not trusted over the ordinary brain
CRIT = 1.0 / 16
HIGH_CRIT = {"crosschop", "slash", "razorleaf", "leafblade", "karatechop", "crabhammer", "aeroblast", "skyattack", "poisontail",
             "airslash"}
FLINCH = {"rockslide": 0.3, "headbutt": 0.3, "bite": 0.3, "stomp": 0.3, "astonish": 0.3, "needlearm": 0.3, "twister": 0.2,
          "extrasensory": 0.1, "hyperfang": 0.1, "rollingkick": 0.3, "skyattack": 0.3, "boneclub": 0.1, "lowkick": 0.0}
RECOIL = {"doubleedge": 1 / 3, "takedown": 1 / 4, "submission": 1 / 4, "volttackle": 1 / 3, "struggle": 1 / 4}
DRAIN = {"gigadrain": 0.5, "megadrain": 0.5, "absorb": 0.5, "leechlife": 0.5}
SEC_STATUS = {"bodyslam": ("par", 0.3), "thunderbolt": ("par", 0.1), "thunder": ("par", 0.3), "thunderpunch": ("par", 0.1),
              "thundershock": ("par", 0.1), "lick": ("par", 0.3), "dragonbreath": ("par", 0.3), "spark": ("par", 0.3),
              "fireblast": ("brn", 0.1), "flamethrower": ("brn", 0.1), "firepunch": ("brn", 0.1), "ember": ("brn", 0.1),
              "heatwave": ("brn", 0.1), "sacredfire": ("brn", 0.5), "sludgebomb": ("psn", 0.3), "sludge": ("psn", 0.3),
              "poisonjab": ("psn", 0.3), "crosspoison": ("psn", 0.1), "poisonfang": ("tox", 0.3)}
SELF_DROP = {"overheat": {"spa": -2}, "psychoboost": {"spa": -2}, "superpower": {"atk": -1, "def": -1}}
HEAL_HALF = {"recover", "softboiled", "milkdrink", "slackoff", "moonlight", "morningsun", "synthesis"}
STATUS_MOVES = {"toxic": "tox", "thunderwave": "par", "stunspore": "par", "glare": "par", "willowisp": "brn",
                "poisonpowder": "psn", "poisongas": "psn"}
BOOM = {"explosion", "selfdestruct"}
STATS = ("atk", "def", "spa", "spd", "spe")
STATUS_IMMUNE_TYPES = {"tox": ("Poison", "Steel"), "psn": ("Poison", "Steel"), "brn": ("Fire",), "par": ()}
STATUS_IMMUNE_ABIL = {"tox": "immunity", "psn": "immunity", "brn": "waterveil", "par": "limber"}
SAND_SAFE = ("Rock", "Ground", "Steel")


class _Timeout(Exception):
    pass


def _mid(m) -> str:
    return to_id(m or "")


class Side:
    """What does not change during the search: the Pokemon, its moves and the damage numbers."""

    def __init__(self, view, moves, dex):
        self.comb = view.comb
        self.max = max(1, int(view.comb.stats["hp"]))
        self.types = tuple(view.comb.types or ())
        self.item = to_id(view.comb.item or "")
        self.ability = to_id(view.comb.ability or "")
        self.moves = list(moves)
        self.dex = dex


def supported(dex, mid: str) -> bool:
    """Can the solver play this move correctly?"""
    if mid in HEAL_HALF or mid in STATUS_MOVES or mid == "rest" or mid in BOOM or mid == "curse":
        return True
    try:
        m = dex.get_move(mid)
    except KeyError:
        return False
    if m.get("category") == "Status":
        b = m.get("boosts")
        return bool(b) and m.get("target") == "self"
    if mid in ("counter", "mirrorcoat", "bide", "focuspunch", "solarbeam", "hyperbeam", "skyattack", "razorwind", "skullbash",
               "dig", "fly", "dive", "bounce", "rollout", "iceball", "outrage", "thrash", "petaldance", "uproar", "fakeout",
               "futuresight", "doomdesire", "rapidspin", "spikes", "knockoff", "thief", "covet", "trick", "dreameater",
               "endeavor", "flail", "reversal", "return", "frustration", "magnitude", "present", "psywave", "beatup",
               "triplekick", "spitup", "eruption", "waterspout", "lowkick", "facade", "smellingsalt", "revenge", "pursuit",
               "weatherball", "naturepower", "secretpower", "hiddenpower", "metronome", "mirrormove", "sleeptalk", "snore"):
        return mid in ("return", "frustration", "facade") and (m.get("basePower") or 0) > 0
    return (m.get("basePower") or 0) > 0 or mid in ("seismictoss", "nightshade", "dragonrage", "sonicboom", "superfang")


class Solver:
    def __init__(self, sit, dex, deadline: float):
        self.dex, self.deadline = dex, deadline
        fld = {"rain": "rain", "sun": "sun"}.get(sit.weather, "")
        self.field = Field(weather=fld)
        self.sand = sit.weather == "sandstorm"
        me_moves = [m for m in (sit.me.usable_moves or []) if supported(dex, _mid(m))]
        foe_moves = [m for m in (sit.foe.comb.moves or []) if supported(dex, _mid(m))][:6]
        last = _mid(getattr(sit, "foe_last_move", "") or "")
        if to_id(sit.foe.comb.item or "") == "choiceband" and last and supported(dex, last):
            foe_moves = [last]                                   # Choice Band: locked into the move it used last turn
        self.sides = (Side(sit.me, me_moves, dex), Side(sit.foe, foe_moves, dex))
        self.info: Dict = {}
        for m in me_moves + foe_moves:
            mid = _mid(m)
            try:
                mv = dex.get_move(mid)
            except KeyError:
                mv = {}
            a = mv.get("accuracy")
            self.info[mid] = {"prio": int(mv.get("priority") or 0), "acc": 1.0 if a is True or a is None else float(a) / 100.0,
                              "cat": mv.get("category", ""), "boosts": dict(mv.get("boosts") or {}), "known": bool(mv)}
        self.turns: Dict = {}
        self.cache: Dict = {}
        self.dmg_cache: Dict = {}
        self.nodes = 0

    # ------------------------------------------------------------------ state
    def start(self, sit):
        def one(v, side):
            st = v.status if v.status in ("par", "brn", "psn", "tox") else ""
            b = tuple(int((v.boosts or {}).get(k, 0)) for k in STATS)
            return (max(1, int(round(v.hp_frac * side.max))), b, st, 1 if st == "tox" else 0, 0)
        return (one(sit.me, self.sides[0]), one(sit.foe, self.sides[1]))

    # ------------------------------------------------------------------ numbers
    def _comb(self, i, mon, crit_role=""):
        s = self.sides[i]
        b = dict(zip(STATS, mon[1]))
        if crit_role == "att":
            b = {k: max(0, v) for k, v in b.items()}
        elif crit_role == "def":
            b = {k: min(0, v) for k, v in b.items()}
        return replace(s.comb, boosts=b, status=mon[2] if mon[2] != "slp" else "slp", meta=dict(s.comb.meta or {}))

    def rolls(self, i, mid, att, dfn) -> Tuple[List[int], List[int]]:
        """(four normal damage rolls, two critical-hit rolls) in HP points against the defender."""
        key = (i, mid, att[1], dfn[1], att[2] == "brn")
        r = self.dmg_cache.get(key)
        if r is not None:
            return r
        try:
            a = damage(self._comb(i, att), self._comb(1 - i, dfn), mid, self.dex, self.field)
            lo, hi = a.min, a.max
            c = damage(self._comb(i, att, "att"), self._comb(1 - i, dfn, "def"), mid, self.dex, self.field)
            clo, chi = c.min * 2, c.max * 2
            if mid in ("seismictoss", "nightshade", "dragonrage", "sonicboom"):
                clo, chi = lo, hi                                  # fixed damage: a crit changes nothing
        except Exception:
            lo = hi = clo = chi = 0
        if mid == "superfang":
            h = max(1, dfn[0] // 2)
            r = ([h] * 4, [h] * 2)
        else:
            r = ([int(round(lo + (hi - lo) * q)) for q in (0.125, 0.375, 0.625, 0.875)],
                 [int(round(clo + (chi - clo) * q)) for q in (0.25, 0.75)])
        self.dmg_cache[key] = r
        return r

    def speed(self, i, mon) -> float:
        s = _boost(self.sides[i].comb.stats["spe"], mon[1][4])
        return s / 4.0 if mon[2] == "par" else float(s)

    def prio(self, mid) -> int:
        return self.info[mid]["prio"] if mid in self.info else 0

    def acc(self, mid) -> float:
        return self.info[mid]["acc"] if mid in self.info else 1.0

    def status_ok(self, i, mon, sid) -> bool:
        s = self.sides[i]
        if mon[2]:
            return False
        if any(t in s.types for t in STATUS_IMMUNE_TYPES.get(sid, ())):
            return False
        return s.ability != STATUS_IMMUNE_ABIL.get(sid, "?")

    # ------------------------------------------------------------------ one turn
    def turn(self, state, a0: Optional[str], a1: Optional[str]) -> Dict:
        """{next state or terminal value: probability}."""
        out: Dict = {}
        acts = (a0, a1)
        p0 = self.prio(a0) if a0 else 0
        p1 = self.prio(a1) if a1 else 0
        if p0 != p1:
            orders = [((0, 1) if p0 > p1 else (1, 0), 1.0)]
        else:
            s0, s1 = self.speed(0, state[0]), self.speed(1, state[1])
            orders = [((0, 1), 1.0)] if s0 > s1 else [((1, 0), 1.0)] if s1 > s0 else [((0, 1), 0.5), ((1, 0), 0.5)]
        for order, po in orders:
            for st, p in self._act(list(state), order[0], acts[order[0]], first=True).items():
                if isinstance(st, float):
                    out[st] = out.get(st, 0.0) + po * p
                    continue
                st, flinched = st
                second = order[1]
                if flinched:                                       # the slower Pokemon flinched: it does nothing this turn
                    self._end(out, st, po * p)
                    continue
                for s2, p2 in self._act(list(st), second, acts[second], first=False).items():
                    if isinstance(s2, float):
                        out[s2] = out.get(s2, 0.0) + po * p * p2
                    else:
                        self._end(out, s2[0], po * p * p2)
        return out

    def _act(self, st: list, i: int, mid: Optional[str], first: bool) -> Dict:
        """The mover i uses mid. {(state, flinched_other) or terminal: prob}."""
        out: Dict = {}

        def add(k, p):
            if p > 0:
                out[k] = out.get(k, 0.0) + p
        me = st[i]
        # can it move? (asleep from Rest: counter of turns left; paralysis: 25%)
        if me[2] == "slp":
            if me[4] > 0:
                me2 = (me[0], me[1], "slp", me[3], me[4] - 1)
                add((self._put(st, i, me2), False), 1.0)
                return out
            me = (me[0], me[1], "", 0, 0)
            st = list(self._put(st, i, me))
        if mid is None:
            add((tuple(st), False), 1.0)
            return out
        pfull = 0.25 if me[2] == "par" else 0.0
        if pfull:
            add((tuple(st), False), pfull)
        for k, p in self._use(st, i, mid, first).items():
            add(k, p * (1 - pfull))
        return out

    @staticmethod
    def _put(st, i, mon):
        s = list(st)
        s[i] = mon
        return tuple(s)

    def _use(self, st: list, i: int, mid: str, first: bool) -> Dict:
        out: Dict = {}
        me, foe = st[i], st[1 - i]
        S = self.sides[i]

        def add(k, p):
            if p > 0:
                out[k] = out.get(k, 0.0) + p
        if mid in HEAL_HALF:
            hp = min(S.max, me[0] + S.max // 2)
            add((self._put(st, i, (hp,) + me[1:]), False), 1.0)
            return out
        if mid == "rest":
            if me[0] >= S.max:
                add((tuple(st), False), 1.0)
            else:
                add((self._put(st, i, (S.max, me[1], "slp", 0, 2)), False), 1.0)
            return out
        if mid in STATUS_MOVES:
            sid = STATUS_MOVES[mid]
            a = self.acc(mid)
            if mid == "thunderwave" and "Ground" in self.sides[1 - i].types:
                a = 0.0
            if self.status_ok(1 - i, foe, sid) and a > 0:
                add((self._put(st, 1 - i, (foe[0], foe[1], sid, 1 if sid == "tox" else 0, 0)), False), a)
                add((tuple(st), False), 1 - a)
            else:
                add((tuple(st), False), 1.0)
            return out
        mv = self.info.get(mid)
        if not mv or not mv["known"]:
            add((tuple(st), False), 1.0)
            return out
        if mv["cat"] == "Status" or mid == "curse":
            b = dict(mv["boosts"])
            if mid == "curse":
                b = {"atk": 1, "def": 1, "spe": -1}
            nb = tuple(max(-6, min(6, v + b.get(k, 0))) for k, v in zip(STATS, me[1]))
            add((self._put(st, i, (me[0], nb) + me[2:]), False), 1.0)
            return out
        # an attack
        acc = self.acc(mid)
        norm, crit = self.rolls(i, mid, me, foe)
        if max(norm + crit) <= 0 and mid not in BOOM:
            add((tuple(st), False), 1.0)
            return out
        add((tuple(st), False), 1 - acc)
        pc = 1.0 / 8 if mid in HIGH_CRIT else CRIT
        fl = FLINCH.get(mid, 0.0) if first else 0.0
        sec = SEC_STATUS.get(mid)
        outcomes = [(d, acc * (1 - pc) / 4) for d in norm] + [(d, acc * pc / 2) for d in crit]
        for d, p in outcomes:
            d = min(d, foe[0])
            fhp = foe[0] - d
            mhp = me[0]
            if mid in RECOIL:
                mhp -= max(1, int(d * RECOIL[mid])) if d else 0
            if mid in DRAIN:
                mhp = min(S.max, mhp + max(1, d // 2))
            if mid in BOOM:
                mhp = 0
            if fhp <= 0 or mhp <= 0:
                add(self._terminal(i, mhp, fhp), p)
                continue
            nb = me[1]
            if mid in SELF_DROP:
                drop = SELF_DROP[mid]
                nb = tuple(max(-6, min(6, v + drop.get(k, 0))) for k, v in zip(STATS, me[1]))
            new_me = (mhp, nb) + me[2:]
            new_foe = (fhp,) + foe[1:]
            branches = [(new_foe, 1.0)]
            if sec and self.status_ok(1 - i, foe, sec[0]):
                sf = (fhp, foe[1], sec[0], 1 if sec[0] == "tox" else 0, 0)
                branches = [(new_foe, 1 - sec[1]), (sf, sec[1])]
            for nf, pb in branches:
                s2 = self._put(self._put(st, i, new_me), 1 - i, nf)
                if fl:
                    add((s2, True), p * pb * fl)
                    add((s2, False), p * pb * (1 - fl))
                else:
                    add((s2, False), p * pb)
        return out

    @staticmethod
    def _terminal(i, mhp, fhp) -> float:
        """Win chance for side 0 when someone fainted during mover i's attack (mhp/fhp: the mover's / its target's HP after it)."""
        mover_alive, target_alive = mhp > 0, fhp > 0
        if mover_alive == target_alive:
            return 0.5                                              # both down (Explosion, recoil on the last hit): a tie
        won_by_mover = mover_alive
        return 1.0 if (won_by_mover == (i == 0)) else 0.0

    def _end(self, out: Dict, st, p: float):
        """End of turn: sandstorm, Leftovers, burn / poison. Adds the result (a state or a terminal value) to out."""
        mons = list(st)
        for i in (0, 1):
            hp, b, s, tox, slp = mons[i]
            S = self.sides[i]
            if self.sand and not any(t in S.types for t in SAND_SAFE):
                hp -= max(1, S.max // 16)
            if hp > 0 and S.item == "leftovers":
                hp = min(S.max, hp + max(1, S.max // 16))
            if hp > 0 and s in ("brn", "psn"):
                hp -= max(1, S.max // 8)
            elif hp > 0 and s == "tox":
                hp -= max(1, S.max * tox // 16)
                tox = min(15, tox + 1)
            mons[i] = (hp, b, s, tox, slp)
        a0, a1 = mons[0][0] > 0, mons[1][0] > 0
        if not a0 or not a1:
            v = 0.5 if a0 == a1 else (1.0 if a0 else 0.0)
            out[v] = out.get(v, 0.0) + p
            return
        k = (mons[0], mons[1])
        out[k] = out.get(k, 0.0) + p

    # ------------------------------------------------------------------ search
    def leaf(self, state) -> float:
        """Past the horizon: compare how many turns each side needs (best average hit, accuracy included)."""
        t = []
        for i in (0, 1):
            me, foe = state[i], state[1 - i]
            best = 0.0
            for m in self.sides[i].moves:
                mid = _mid(m)
                if self.info.get(mid, {}).get("cat", "Status") == "Status":
                    continue
                norm, _ = self.rolls(i, mid, me, foe)
                best = max(best, sum(norm) / 4.0 * self.acc(mid))
            t.append(math.ceil(foe[0] / best) if best > 0 else 99)
        lead = t[1] - t[0]
        if lead == 0:
            lead = 0.5 if self.speed(0, state[0]) > self.speed(1, state[1]) else -0.5
        return 0.5 + 0.5 * math.tanh(lead / 1.5)

    def value(self, state, depth: int) -> float:
        if time.time() > self.deadline:
            raise _Timeout()
        k = (state, depth)
        v = self.cache.get(k)
        if v is not None:
            return v
        if depth <= 0:
            v = self.leaf(state)
        else:
            v = self.matrix(state, depth)[0]
        self.cache[k] = v
        return v

    def options(self, i, state):
        ms = [_mid(m) for m in self.sides[i].moves]
        return ms or [None]

    def turn_cached(self, state, a, b):
        k = (state, a, b)
        r = self.turns.get(k)
        if r is None:
            r = self.turns[k] = self.turn(state, a, b)
        return r

    def matrix(self, state, depth: int):
        from .search import solve
        self.nodes += 1
        A, B = self.options(0, state), self.options(1, state)
        M = []
        for a in A:
            row = []
            for b in B:
                tot = 0.0
                for nxt, p in self.turn_cached(state, a, b).items():
                    tot += p * (nxt if isinstance(nxt, float) else self.value(nxt, depth - 1))
                row.append(tot)
            M.append(row)
        val, ps, qs = solve(M, iters=300)
        return val, M, A, B, ps, qs


def applies(sit) -> bool:
    return (not sit.bench and sit.foe_bench_alive == 0 and sit.me.hp_frac > 0 and sit.foe.hp_frac > 0
            and sit.me.status not in ("slp", "frz") and sit.foe.status not in ("slp", "frz"))


def solve_endgame(sit, dex, budget: float = TIME_BUDGET) -> Optional[dict]:
    """{'move', 'win', 'depth', 'values': {move: win chance against the foe's best reply mix}} or None (not an endgame / not solvable)."""
    if not applies(sit):
        return None
    ours = [m for m in (sit.me.usable_moves or [])]
    if not ours or not all(supported(dex, _mid(m)) for m in ours):
        return None
    t0 = time.time()
    sv = Solver(sit, dex, t0 + budget)
    root = sv.start(sit)
    best = None
    for depth in range(1, MAX_DEPTH + 1):
        try:
            val, M, A, B, ps, qs = sv.matrix(root, depth)
        except _Timeout:
            break
        vals = {}
        for a, row in zip(A, M):
            vals[a] = sum(q * x for q, x in zip(qs, row))
        pick = max(range(len(A)), key=lambda k: (ps[k], vals[A[k]]))
        best = {"move": A[pick], "win": val, "depth": depth, "values": vals, "foe_mix": dict(zip(B, qs)), "nodes": sv.nodes,
                "secs": round(time.time() - t0, 3)}
        if all(x in (0.0, 1.0) for row in M for x in row):
            best["solved"] = True
            break                                                  # every line already ends the game: deeper changes nothing
    if best is None or (best["depth"] < MIN_DEPTH and not best.get("solved")):
        return None
    name = next((m for m in ours if _mid(m) == best["move"]), best["move"])
    best["name"] = name
    return best
