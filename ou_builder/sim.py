"""Offline Gen 3 battle simulator for benchmarking decision-makers (no Showdown, no poke-env needed).

Unlike the search's expected-value forward model, this one is stochastic: accuracy rolls, damage rolls,
crits, paralysis, random sleep length, random Roar targets. It is a proxy, not the real game (no
Substitute, Taunt, Encore, screens, Baton Pass, confusion, Perish Song, abilities beyond what calc.py
models), so use it to compare brains with each other, not to predict ladder Elo.

Both players see the other side's full sets (a mild simplification, equal for both)."""
from __future__ import annotations

import random
from dataclasses import dataclass, replace
from typing import Callable, List, Optional

from .brain import MonView, Situation
from .calc import Combatant, Field, combatant_from_set, damage
from .dex import Dex
from .ids import to_id
from .search import BOOSTS, PRIORITY, RECOIL, STATUS_IMMUNE, TRAPPERS, WEATHER_MOVES
from .brain import PARA_MOVES, RECOVERY, SELFKO, SLEEP_MOVES, TOXIC_MOVES
from .sets import parse_team

PHYS = {"Normal", "Fighting", "Flying", "Ground", "Rock", "Bug", "Ghost", "Poison", "Steel"}


class Mon:
    def __init__(self, comb: Combatant, moves):
        self.comb = comb
        self.max = comb.stats["hp"]
        self.hp = self.max
        self.moves = [to_id(m) for m in moves]
        self.status = ""
        self.slp = 0
        self.tox = 0
        self.boosts = {}
        self.seed = False
        self.seen = False
        self.used = set()
        self.truant = to_id(comb.ability or "") == "truant"
        self.truant_turn = False          # Truant (Pokemon Showdown gen 3): loafs this turn when True; flips at every end of turn

    @property
    def frac(self):
        return self.hp / self.max

    @property
    def alive(self):
        return self.hp > 0


class Team:
    def __init__(self, text: str, dex: Dex):
        self.mons = []
        for s in parse_team(text):
            self.mons.append(Mon(combatant_from_set(dex, s), s.moves))
        from .playbook import pick_wincons
        self.wincon = pick_wincons([m.comb for m in self.mons])
        self.act = 0
        self.spikes = 0
        self.wish = 0
        self.protect_streak = 0
        self.protected = False
        self.endured = False
        self.hit = None
        self.last_move = ""

    @property
    def a(self) -> Mon:
        return self.mons[self.act]

    def alive_idx(self):
        return [i for i, m in enumerate(self.mons) if m.alive]


@dataclass
class Result:
    winner: int          # 0 / 1 / -1 draw
    turns: int


class Battle:
    def __init__(self, dex: Dex, t0: str, t1: str, p0, p1, rng: random.Random, max_turns: int = 300):
        self.dex, self.rng = dex, rng
        self.t = [Team(t0, dex), Team(t1, dex)]
        self.players = [p0, p1]
        self.weather, self.wturns = "", 0
        self.turn = 0
        self.max_turns = max_turns
        for t in self.t:
            t.a.seen = True
        self._mi = {}
        self.sw = [False, False]

    # -------------------------------------------------------------- views
    def _mv(self, m: Mon, mine: bool, moves=None) -> MonView:
        c = replace(m.comb, boosts=dict(m.boosts), status=m.status)
        return MonView(c, hp_frac=m.frac, status=m.status, usable_moves=list(moves if moves is not None else m.moves),
                       boosts=dict(m.boosts))

    def _trapped(self, i) -> bool:
        me, foe = self.t[i].a, self.t[1 - i].a
        t = TRAPPERS.get(to_id(foe.comb.ability))
        if not t or "Ghost" in me.comb.types:
            return False
        if t == "all":
            return True
        if t == "Steel":
            return "Steel" in me.comb.types
        return "Flying" not in me.comb.types and to_id(me.comb.ability) != "levitate"

    def situation(self, i: int, forced: bool = False) -> Situation:
        me, foe = self.t[i], self.t[1 - i]
        bench = [self._mv(m, True) for k, m in enumerate(me.mons) if m.alive and k != me.act]
        fb = [self._mv(m, False) for k, m in enumerate(foe.mons) if m.alive and k != foe.act and m.seen]
        trapped = self._trapped(i) and not forced
        mv = self._mv(me.a, True, self._usable(i))
        mv.trapped = trapped
        for b in fb:
            b.usable_moves = []
        fv = self._mv(foe.a, False)
        fv.usable_moves = []
        if forced:
            mv = bench[0] if bench else mv
        return Situation(me=mv, foe=fv, bench=bench, foe_bench_alive=sum(1 for k, m in enumerate(foe.mons) if m.alive and k != foe.act),
                         foe_bench=fb, my_spikes=me.spikes, foe_spikes=foe.spikes,
                         can_switch=bool(bench) and not trapped, weather=self.weather, turn=self.turn + 1,
                         my_last_move=me.last_move, foe_used=tuple(foe.a.used), wincon=me.wincon,
                         foe_last_move=foe.last_move,
                         me_loafing=bool(me.a.truant and me.a.truant_turn), foe_loafing=bool(foe.a.truant and foe.a.truant_turn),
                         my_wish_pending=me.wish == 1, foe_seeded=bool(foe.a.seed))

    def _usable(self, i):
        a = self.t[i].a
        if a.status == "slp":
            return [m for m in a.moves if m == "sleeptalk"]
        return [m for m in a.moves if m != "sleeptalk"]

    # -------------------------------------------------------------- mechanics
    def info(self, mid):
        r = self._mi.get(mid)
        if r is None:
            try:
                m = self.dex.get_move(mid)
            except KeyError:
                m = None
            if m is None:
                r = {"cat": "Status", "acc": 1.0, "prio": 0, "type": "Normal", "unknown": True}
            else:
                a = m.get("accuracy", 100)
                acc = 1.0 if a is True or a is None else float(a) / 100.0
                r = {"cat": m["category"], "acc": acc, "type": m["type"], "prio": PRIORITY.get(mid, m.get("priority", 0) or 0)}
            self._mi[mid] = r
        return r

    def speed(self, m: Mon):
        s = m.comb.stats["spe"]
        b = m.boosts.get("spe", 0)
        s = s * (2 + b) / 2 if b >= 0 else s * 2 / (2 - b)
        return s / 4 if m.status == "par" else s

    def grounded(self, m):
        return "Flying" not in m.comb.types and to_id(m.comb.ability) != "levitate"

    def enter(self, i):
        t = self.t[i]
        t.a.seen = True
        t.a.truant_turn = self.turn != 0             # a lead acts on turn 1; anything switched in later starts on a loafing count
        if t.spikes and self.grounded(t.a):
            t.a.hp = max(0, t.a.hp - int(t.a.max * (0.125, 1 / 6, 0.25)[min(t.spikes, 3) - 1]))

    def switch(self, i, idx):
        t = self.t[i]
        old = t.a
        old.boosts, old.seed = {}, False
        old.tox = 1 if old.status == "tox" else 0
        t.act = idx
        t.protect_streak = 0
        self.enter(i)

    def roll_damage(self, i, mid, power=1.0):
        t, o = self.t[i], self.t[1 - i]
        a, d = t.a, o.a
        ac = replace(a.comb, boosts=dict(a.boosts), status="brn" if a.status == "brn" else "",
                     meta=dict(a.comb.meta, hp_frac=a.frac))
        dc = replace(d.comb, boosts=dict(d.boosts), status="")
        try:
            r = damage(ac, dc, mid, self.dex, Field(weather=self.weather))
        except KeyError:
            return 0
        if r.max <= 0:
            return 0
        scale = d.max / d.comb.stats["hp"]
        lo, hi = r.min, r.max
        if mid in ("seismictoss", "nightshade", "dragonrage", "sonicboom"):
            dmg = lo
        else:
            dmg = self.rng.randint(int(lo), int(hi)) if hi > lo else int(lo)
            if self.rng.random() < 1 / 16:
                dmg = int(dmg * 2)
        return max(1, int(dmg * power * scale))

    def attack(self, i, mid, power=1.0):
        t, o = self.t[i], self.t[1 - i]
        a, d = t.a, o.a
        if not a.alive or not d.alive:
            return
        inf = self.info(mid)
        if o.protected:
            return
        if self.rng.random() > inf["acc"]:
            return
        dmg = self.roll_damage(i, mid, power)
        if dmg <= 0:
            return
        dmg = min(dmg, d.hp)
        if o.endured and dmg >= d.hp:
            dmg = d.hp - 1
        d.hp -= dmg
        o.hit = (inf["type"], dmg)
        if mid in RECOIL and a.alive:
            a.hp = max(0, a.hp - int(dmg * RECOIL[mid]))

    def status_ok(self, d: Mon, sid):
        return not d.status and not any(sid in STATUS_IMMUNE.get(tp, ()) for tp in d.comb.types)

    def use(self, i, mid):
        t, o = self.t[i], self.t[1 - i]
        a, d = t.a, o.a
        if a.truant and a.truant_turn:
            return                                   # loafing around
        if a.status == "slp":
            a.slp -= 1
            if a.slp <= 0:
                a.status = ""
            elif mid != "sleeptalk":
                return
        if a.status == "par" and self.rng.random() < 0.25:
            return
        if a.status == "frz":
            return
        inf = self.info(mid)
        a.used.add(mid)
        t.last_move = mid
        if mid not in ("protect", "detect"):
            t.protect_streak = 0
        if mid == "sleeptalk":
            if a.status != "slp":
                return
            opts = [m for m in a.moves if m != "sleeptalk" and self.info(m)["cat"] != "Status" and m != "focuspunch"]
            if opts:
                self.attack(i, self.rng.choice(opts))
            return
        if mid in SELFKO:
            if not o.protected:
                self.attack(i, mid)
            a.hp = 0
            return
        if mid == "pursuit" and self.sw[1 - i]:
            return                                   # already hit the switching target
        if inf["cat"] != "Status":
            if mid == "focuspunch" and t.hit is not None:
                return
            if mid == "dreameater" and d.status != "slp":
                return
            self.attack(i, mid)
            if mid == "rapidspin" and a.alive:
                t.spikes = 0
                a.seed = False
            return
        if inf.get("unknown"):
            return
        if mid in ("protect", "detect"):
            if self.rng.random() < 0.5 ** t.protect_streak:
                t.protected = True
            t.protect_streak += 1
            return
        if mid == "endure":
            t.endured = True
            return
        if mid in ("counter", "mirrorcoat"):
            if t.hit and (t.hit[0] in PHYS) == (mid == "counter"):
                d.hp = max(0, d.hp - min(d.hp, int(2 * t.hit[1] * d.max / a.max)))
            return
        if o.protected and mid not in RECOVERY and mid not in BOOSTS and mid not in ("rest", "spikes", "wish"):
            return
        if mid in SLEEP_MOVES:
            if self.rng.random() <= inf["acc"] and self.status_ok(d, "slp") and not any(
                    m.status == "slp" for m in o.mons if m.alive):
                d.status, d.slp = "slp", self.rng.randint(1, 4)
        elif mid in PARA_MOVES:
            if self.rng.random() <= inf["acc"] and self.status_ok(d, "par") and not (mid == "thunderwave" and "Ground" in d.comb.types):
                d.status = "par"
        elif mid in TOXIC_MOVES:
            if self.rng.random() <= inf["acc"] and self.status_ok(d, "tox"):
                d.status, d.tox = "tox", 1
        elif mid == "willowisp":
            if self.rng.random() <= inf["acc"] and self.status_ok(d, "brn"):
                d.status = "brn"
        elif mid in RECOVERY:
            a.hp = min(a.max, a.hp + a.max // 2)
        elif mid == "rest":
            if a.hp < a.max or a.status:
                a.hp, a.status, a.slp, a.tox = a.max, "slp", 2, 0
        elif mid == "wish":
            if not t.wish:                           # a second Wish while one is pending fails
                t.wish = 2
        elif mid in BOOSTS:
            for k, v in BOOSTS[mid].items():
                a.boosts[k] = max(-6, min(6, a.boosts.get(k, 0) + v))
        elif mid == "spikes":
            if o.spikes < 3:
                o.spikes += 1
        elif mid in WEATHER_MOVES:
            self.weather, self.wturns = WEATHER_MOVES[mid], 5
        elif mid == "leechseed":
            if "Grass" not in d.comb.types and self.rng.random() <= inf["acc"]:
                d.seed = True
        elif mid in ("roar", "whirlwind"):
            c = o.alive_idx()
            c = [k for k in c if k != o.act]
            if c:
                self.switch(1 - i, self.rng.choice(c))

    def end_turn(self):
        for i in (0, 1):
            if self.t[i].a.truant and self.t[i].a.alive:
                self.t[i].a.truant_turn = not self.t[i].a.truant_turn
        for i in (0, 1):
            t, o = self.t[i], self.t[1 - i]
            a = t.a
            if not a.alive:
                continue
            if self.weather == "sandstorm" and not any(x in ("Rock", "Ground", "Steel") for x in a.comb.types) \
                    and to_id(a.comb.ability) != "sandveil":
                a.hp = max(0, a.hp - max(1, a.max // 16))
            if self.weather == "hail" and "Ice" not in a.comb.types:
                a.hp = max(0, a.hp - max(1, a.max // 16))
            if a.alive and to_id(a.comb.item) == "leftovers":
                a.hp = min(a.max, a.hp + max(1, a.max // 16))
            if a.status in ("psn", "brn"):
                a.hp = max(0, a.hp - max(1, a.max // 8))
            elif a.status == "tox":
                a.hp = max(0, a.hp - max(1, a.max * min(a.tox, 15) // 16))
                a.tox += 1
            if a.seed and o.a.alive and a.alive:
                x = min(a.hp, max(1, a.max // 8))
                a.hp -= x
                o.a.hp = min(o.a.max, o.a.hp + x)
            if t.wish:
                t.wish -= 1
                if t.wish == 0 and a.alive:
                    a.hp = min(a.max, a.hp + a.max // 2)
        if self.weather:
            self.wturns -= 1
            if self.wturns <= 0:
                self.weather = ""

    # -------------------------------------------------------------- turn
    def play_turn(self):
        self.turn += 1
        acts = []
        for i in (0, 1):
            t = self.t[i]
            t.protected = t.endured = False
            t.hit = None
            sit = self.situation(i)
            try:
                act = self.players[i](sit)
            except Exception:
                act = None
            acts.append(self._legal(i, act))
        self.sw = [acts[0][0] == "s", acts[1][0] == "s"]
        for i in (0, 1):                       # pursuit hits a switching target before it leaves
            if acts[i][0] == "m" and acts[i][1] == "pursuit" and self.sw[1 - i]:
                self.attack(i, "pursuit", 2.0)
        for i in (0, 1):
            if acts[i][0] == "s" and self.t[i].a.alive:
                self.switch(i, acts[i][1])
        movers = [i for i in (0, 1) if acts[i][0] == "m"]
        movers.sort(key=lambda i: (-self.info(acts[i][1])["prio"], -self.speed(self.t[i].a), self.rng.random()))
        for i in movers:
            if self.t[i].a.alive:
                self.use(i, acts[i][1])
        self.end_turn()
        for i in (0, 1):
            if not self.t[i].a.alive and self.t[i].alive_idx():
                self.forced(i)

    def _legal(self, i, act):
        t = self.t[i]
        legal = self._usable(i)
        if act is not None and act.kind == "move" and to_id(act.name) in legal:
            return ("m", to_id(act.name))
        if act is not None and act.kind == "switch" and not self._trapped(i):
            for k, m in enumerate(t.mons):
                if m.alive and k != t.act and to_id(m.comb.species) == to_id(act.name):
                    return ("s", k)
        if legal:
            return ("m", self.rng.choice(legal))
        return ("m", "_none")

    def forced(self, i):
        t = self.t[i]
        sit = self.situation(i, forced=True)
        name = None
        try:
            name = self.players[i](sit, forced=True)
        except TypeError:
            name = None
        except Exception:
            name = None
        pick = None
        for k, m in enumerate(t.mons):
            if m.alive and name and to_id(m.comb.species) == to_id(name):
                pick = k
        if pick is None:
            pick = self.rng.choice(t.alive_idx())
        t.act = pick
        t.protect_streak = 0
        self.enter(i)

    def run(self) -> Result:
        while self.turn < self.max_turns:
            if not any(m.alive for m in self.t[0].mons) or not any(m.alive for m in self.t[1].mons):
                break
            self.play_turn()
            for i in (0, 1):
                if not self.t[i].a.alive and self.t[i].alive_idx():
                    self.forced(i)
        a0 = any(m.alive for m in self.t[0].mons)
        a1 = any(m.alive for m in self.t[1].mons)
        if a0 and not a1:
            return Result(0, self.turn)
        if a1 and not a0:
            return Result(1, self.turn)
        return Result(-1, self.turn)



def brain_player(dex: Dex, persona, rng: random.Random, usage=None) -> Callable:
    """Wrap decide()/pick_forced_switch() as a sim player. Calling with forced=True returns a species name."""
    from .brain import decide, pick_forced_switch
    from .predict import Memory
    mem = Memory()

    def play(sit: Situation, forced: bool = False):
        if forced:
            return pick_forced_switch(sit, dex, persona, rng, mem)
        return decide(sit, dex, persona, rng, mem)
    return play


def random_player(rng: random.Random) -> Callable:
    from .brain import Action

    def play(sit: Situation, forced: bool = False):
        if forced:
            return rng.choice(sit.bench).comb.species if sit.bench else None
        opts = [Action("move", m) for m in sit.me.usable_moves]
        if sit.can_switch:
            opts += [Action("switch", b.comb.species) for b in sit.bench]
        return rng.choice(opts) if opts else None
    return play
