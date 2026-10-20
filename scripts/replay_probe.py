"""Re-run a bot's decisions over a saved Showdown replay.

For every turn of `--me` in the replay, the position at the start of that turn is rebuilt as a fake poke-env battle and handed to
agents.choose() (the same code the arena runs). The bot's choice is printed next to what was actually played, with the rule ("why")
that picked it. Use it to see WHY a bot did something in a replay, and to check that a code change fixes it.

    python scripts/replay_probe.py --replay "runs/replays/claude/BotClaude - battle-gen3ou-89232.html" --persona claude
    python scripts/replay_probe.py --replay ... --persona claude --turns 90-110 --diff     (only turns where the choice changed)

Known gaps: the foe's sets come from usage stats + what it revealed (as live), PP of our moves is counted from the log (Pressure is
counted), and Taunt / trapping are approximated. Random rules (switch decay, rules share) use a fixed seed.
"""
from __future__ import annotations

import argparse
import html
import os
import random
import re
import sys
from types import SimpleNamespace as NS

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from ou_builder import agents, brain                     # noqa: E402
from ou_builder.dex import Dex                           # noqa: E402
from ou_builder.ids import to_id                         # noqa: E402
from ou_builder.sets import parse_team                   # noqa: E402
from ou_builder.stats import UsageStats                  # noqa: E402

GROUNDED_TRAP = "dugtrio"


# base PP (the dex dump has no PP field); every move gets PP Ups (x 8/5). Unknown moves: 15.
BASE_PP = {"seismictoss": 20, "softboiled": 10, "aromatherapy": 5, "healbell": 5, "thunderwave": 20, "willowisp": 15, "taunt": 20,
           "thunderbolt": 15, "icepunch": 15, "firepunch": 15, "thunderpunch": 15, "spikes": 20, "roar": 20, "whirlwind": 20, "protect": 10,
           "toxic": 10, "drillpeck": 20, "rockslide": 10, "earthquake": 10, "pursuit": 20, "surf": 15, "icebeam": 10, "rest": 10,
           "sleeptalk": 10, "psychic": 10, "rapidspin": 40, "explosion": 5, "recover": 10, "shadowball": 15, "crunch": 15, "focuspunch": 20,
           "dragondance": 20, "calmmind": 20, "substitute": 10, "hydropump": 5, "fireblast": 5, "flamethrower": 15, "megahorn": 10,
           "brickbreak": 15, "return": 20, "doubleedge": 15, "bodyslam": 15, "curse": 10, "selfdestruct": 5, "leechseed": 10,
           "gigadrain": 5, "meteormash": 10, "agility": 30, "sludgebomb": 10, "dig": 10, "aerialace": 20, "haze": 30, "mirrorcoat": 20,
           "counter": 20, "encore": 5, "wish": 10, "batonpass": 40, "swordsdance": 30, "thief": 10, "knockoff": 20, "trick": 10}


def max_pp(mv: str) -> int:
    base = 15 if mv.startswith("hiddenpower") else BASE_PP.get(mv, 15)
    return int(base * 8 / 5)


class _W(str):
    @property
    def name(self):
        return str(self)



def read_log(path: str) -> list:
    src = open(path, encoding="utf-8").read()
    m = re.search(r'class="battle-log-data">(.*?)</script>', src, re.S)
    return html.unescape(m.group(1) if m else src).replace("\\/", "/").splitlines()        # downloaded replays escape "/" as "\\/"


class Mon:
    def __init__(self, species, max_hp=100):
        self.species = species
        self.max_hp = max_hp
        self.hp = max_hp
        self.status = None
        self.boosts = {}
        self.moves = {}            # id -> NS(id, current_pp)
        self.fainted = False
        self.item = "unknown_item"
        self.effects = {}
        self.last_move = None
        self.taunt = 0
        self.ability = None

    @property
    def current_hp_fraction(self):
        return 0.0 if self.fainted else max(0.0, self.hp / self.max_hp)


def parse_hp(s: str):
    s = s.split(" ")
    cur = s[0]
    st = s[1] if len(s) > 1 else None
    if cur == "0" or cur.endswith("fnt"):
        return 0, None, st
    a, b = cur.split("/")
    return int(a), int(b), st


class Rebuild:
    def __init__(self, log, me_name, dex, ctx):
        self.log, self.dex, self.ctx = log, dex, ctx
        self.me = next(l.split("|")[2] for l in log if l.startswith("|player|") and l.split("|")[3] == me_name)
        self.op = "p1" if self.me == "p2" else "p2"
        self.team = {}            # species id -> Mon (ours)
        for sid, c in ctx.mine.items():
            m = Mon(c.species, int(c.stats["hp"]))
            for mv in ctx.set_moves[sid]:
                info = dex.get_move(mv)
                m.moves[mv] = NS(id=mv, current_pp=max_pp(mv))
            self.team[sid] = m
        self.foe = {}
        self.active = {self.me: None, self.op: None}
        self.spikes = {self.me: 0, self.op: 0}
        self.weather = None
        self.turn = 0

    def _own(self, m, cur, mx):
        """Our own HP: exact in the bot's own log, a percentage in a replay saved by the opponent / a spectator."""
        if mx == 100 and m.max_hp != 100:
            return round(cur * m.max_hp / 100)
        return cur

    def side(self, who: str) -> str:
        return who[:2]

    def mon(self, who: str):
        sp = who.split(": ", 1)[1].strip()
        side = self.side(who)
        if side == self.me:
            return self.team.get(to_id(sp)) or self.active[side]
        return self.foe.get(to_id(sp)) or self.active[side]

    def apply(self, line: str):
        p = line.split("|")
        if len(p) < 2:
            return
        k = p[1]
        if "[from] ability: " in line:                   # a revealed ability: "[of] pXa: Name" says whose, else the line's own Pokemon
            ab = line.split("[from] ability: ", 1)[1].split("|")[0]
            who = line.split("[of] ", 1)[1].split("|")[0] if "[of] " in line else (p[2] if len(p) > 2 else "")
            if ": " in who and self.side(who) == self.op:
                fm = self.mon(who)
                if fm is not None:
                    fm.ability = ab
        if k in ("switch", "drag"):
            side = self.side(p[2])
            sp = p[3].split(",")[0]
            if side == self.me:
                m = self.team[to_id(sp)]
            else:
                m = self.foe.setdefault(to_id(sp), Mon(sp))
            old = self.active[side]
            if old is not None:
                old.boosts, old.effects, old.taunt = {}, {}, 0
                old.effects = {}
            cur, mx, st = parse_hp(p[4])
            if mx and side != self.me:
                m.max_hp = mx
            m.hp = self._own(m, cur, mx) if side == self.me else cur
            m.status = NS(name=st.upper()) if st else None
            self.active[side] = m
        elif k in ("-damage", "-heal", "-sethp"):
            m = self.mon(p[2])
            cur, mx, st = parse_hp(p[3])
            m.hp = self._own(m, cur, mx) if self.side(p[2]) == self.me else cur
            if cur == 0:
                m.fainted = True
        elif k == "faint":
            self.mon(p[2]).fainted = True
            self.mon(p[2]).hp = 0
        elif k == "-status":
            self.mon(p[2]).status = NS(name=p[3].upper())
        elif k == "-curestatus":
            self.mon(p[2]).status = None
        elif k == "-cureteam":
            side = self.side(p[2])
            for m in (self.team.values() if side == self.me else self.foe.values()):
                m.status = None
        elif k in ("-boost", "-unboost"):
            m = self.mon(p[2])
            d = int(p[4]) * (1 if k == "-boost" else -1)
            m.boosts[p[3]] = max(-6, min(6, m.boosts.get(p[3], 0) + d))
        elif k == "-clearallboost":
            for m in self.active.values():
                if m:
                    m.boosts = {}
        elif k == "-sidestart" and "Spikes" in line:
            side = p[2][:2]
            self.spikes[side] = min(3, self.spikes[side] + 1)
        elif k == "-sideend" and "Spikes" in line:
            self.spikes[p[2][:2]] = 0
        elif k == "-weather":
            self.weather = None if p[2] == "none" else p[2]
        elif k == "-start" and "Substitute" in line:
            self.mon(p[2]).effects["substitute"] = 1
        elif k == "-end" and "Substitute" in line:
            self.mon(p[2]).effects.pop("substitute", None)
        elif k == "-start" and "Taunt" in line:
            self.mon(p[2]).taunt = 1
        elif k == "-end" and "Taunt" in line:
            self.mon(p[2]).taunt = 0
        elif k == "-item":
            self.mon(p[2]).item = to_id(p[3])
        elif k == "-enditem":
            self.mon(p[2]).item = ""
        elif k == "move":
            side = self.side(p[2])
            m = self.mon(p[2])
            mv = agents.norm_move_id(p[3])
            if "[from]" in line:          # called by Sleep Talk etc.: no PP used
                return
            if side == self.me:
                key = mv
                if mv.startswith("hiddenpower"):
                    key = next((x for x in m.moves if x.startswith("hiddenpower")), mv)
                if key in m.moves:
                    foe = self.active[self.op]
                    cost = 2 if foe is not None and "pressure" in self.foe_ability(foe) else 1
                    m.moves[key].current_pp = max(0, m.moves[key].current_pp - cost)
                m.last_move = NS(id=key)
            else:
                if mv.startswith("hiddenpower"):
                    mv = "hiddenpower"
                if mv not in m.moves:
                    info = None
                    try:
                        info = self.dex.get_move(mv)
                    except KeyError:
                        pass
                    m.moves[mv] = NS(id=mv, current_pp=max_pp(mv))
                if m.moves[mv].current_pp is not None:
                    m.moves[mv].current_pp = max(0, m.moves[mv].current_pp - 1)
                m.last_move = NS(id=mv)

    def foe_ability(self, foe) -> str:
        try:
            return " ".join(to_id(a) for a in self.dex.get_species(foe.species).get("abilities") or [])
        except Exception:
            return ""

    def battle(self, force=False):
        act = None if force else self.active[self.me]
        foe = self.active[self.op]
        moves = []
        if act is not None:
            for mv in act.moves.values():
                if mv.current_pp <= 0:
                    continue
                if act.taunt:
                    try:
                        if self.dex.get_move(mv.id)["category"] == "Status":
                            continue
                    except KeyError:
                        pass
                moves.append(mv)
            if not moves:
                moves = [NS(id="struggle", current_pp=1)]
        sw = [m for m in self.team.values() if not m.fainted and m is not self.active[self.me]]
        trapped = False
        if act is not None and foe is not None and to_id(foe.species) == GROUNDED_TRAP:
            c = self.ctx.mine[to_id(act.species)]
            if "Flying" not in c.types and to_id(c.ability) != "levitate":
                trapped = True
        w = {}
        if self.weather:
            w = {_W(self.weather.upper()): 1}
        return NS(active_pokemon=act, opponent_active_pokemon=foe, available_moves=moves, available_switches=sw,
                  opponent_team=dict(self.foe), team=dict(self.team), side_conditions={"spikes": self.spikes[self.me]} if self.spikes[self.me] else {},
                  opponent_side_conditions={"spikes": self.spikes[self.op]} if self.spikes[self.op] else {},
                  weather=w, turn=self.turn, battle_tag="probe", force_switch=force, trapped=trapped)


def describe(kind, obj):
    if obj is None:
        return "-"
    if kind == "switch":
        return "switch " + obj.species
    return obj.id


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--replay", required=True)
    ap.add_argument("--persona", default="claude")
    ap.add_argument("--me", default="")
    ap.add_argument("--team", default="")
    ap.add_argument("--dex", default="data/dex.json")
    ap.add_argument("--stats", default="data/cache/2026-09_gen3ou-1500.json")
    ap.add_argument("--turns", default="")
    ap.add_argument("--diff", action="store_true", help="only print turns where the bot now picks something else than what was played")
    ap.add_argument("--seed", type=int, default=1)
    a = ap.parse_args(argv)
    run(a)


def run(a):
    dex = Dex.load(a.dex)
    usage = UsageStats.from_file(a.stats) if a.stats and os.path.exists(a.stats) else None
    p = brain.PERSONAS[a.persona]
    team = a.team or os.path.join("examples", p.fixed_team or "")
    ctx = agents.Context(dex, open(team).read(), usage, p, random.Random(a.seed))
    log = read_log(a.replay)
    me_name = a.me or brain.bot_name(a.persona)
    rb = Rebuild(log, me_name, dex, ctx)
    lo, hi = 0, 10 ** 9
    if a.turns:
        x = a.turns.split("-")
        lo, hi = int(x[0]), int(x[-1])
    out = []
    i = 0
    pending = None             # (turn, chosen, why)
    stats = {"same": 0, "diff": 0}

    def actual_in(block):
        for l in block:
            q = l.split("|")
            if len(q) > 2 and q[1] == "switch" and q[2].startswith(rb.me):
                return "switch " + q[3].split(",")[0]
            if len(q) > 3 and q[1] == "move" and q[2].startswith(rb.me) and "[from]" not in l:
                return agents.norm_move_id(q[3])
            if len(q) > 2 and q[1] == "cant" and q[2].startswith(rb.me):
                return "(cant: " + q[3] + ")"
        return "?"

    while i < len(log):
        line = log[i]
        q = line.split("|")
        if len(q) > 2 and q[1] == "turn":
            rb.turn = int(q[2])
            # gather the block of this turn
            j = i + 1
            while j < len(log) and not log[j].startswith("|turn|"):
                j += 1
            block = log[i + 1:j]
            # decision at the start of the turn
            if rb.active[rb.me] is not None and not rb.active[rb.me].fainted and lo <= rb.turn <= hi:
                b = rb.battle()
                res = agents.choose(ctx, b)
                act = (getattr(ctx, "_last_act", None))
                tr = ctx.trace.get("probe", [])
                why = ""
                try:
                    why = LAST["why"]
                except Exception:
                    pass
                chosen = describe(*(res or ("move", None)))
                actual = actual_in(block)
                same = chosen == actual or (chosen.startswith("switch") and actual.startswith("switch") and to_id(chosen) == to_id(actual))
                stats["same" if same else "diff"] += 1
                me = rb.active[rb.me]
                foe = rb.active[rb.op]
                RECORDS.append(dict(turn=rb.turn, me=me.species, hp=me.current_hp_fraction, st=me.status.name.lower() if me.status else "",
                                    foe=foe.species, fhp=foe.current_hp_fraction, fst=foe.status.name.lower() if foe.status else "",
                                    bot=chosen, played=actual, why=why, forced=False))
                if not a.diff or not same:
                    out.append(f"T{rb.turn:>3} {me.species} {me.current_hp_fraction:.0%}{' ' + me.status.name.lower() if me.status else ''} vs "
                               f"{foe.species} {foe.current_hp_fraction:.0%}{' ' + foe.status.name.lower() if foe.status else ''} | "
                               f"bot: {chosen:<22} played: {actual:<22} {'' if same else '<<'} {why}")
            # sync the agent's switch streak with what was actually played
            act_str = actual_in(block)
            tag = "probe"
            if act_str.startswith("switch"):
                ctx.streak[tag] = ctx.streak.get(tag, 0) + 1 if rb.turn - ctx.last_switch.get(tag, -99) <= 1 else 1
                ctx.last_switch[tag] = rb.turn
            # replay the turn
            for l in block:
                q2 = l.split("|")
                if len(q2) > 2 and q2[1] in ("switch",) and q2[2].startswith(rb.me) and rb.active[rb.me] is not None and rb.active[rb.me].fainted:
                    # forced replacement after a faint
                    if lo <= rb.turn <= hi:
                        b = rb.battle(force=True)
                        res = agents.choose(ctx, b)
                        chosen = describe(*(res or ("move", None)))
                        actual = "switch " + q2[3].split(",")[0]
                        same = to_id(chosen) == to_id(actual)
                        RECORDS.append(dict(turn=rb.turn, me="", hp=0, st="", foe=rb.active[rb.op].species if rb.active[rb.op] else "", fhp=0, fst="",
                                            bot=chosen, played=actual, why="", forced=True))
                        stats["same" if same else "diff"] += 1
                        if not a.diff or not same:
                            out.append(f"T{rb.turn:>3}  (forced, vs {rb.active[rb.op].species if rb.active[rb.op] else '?'}) | bot: {chosen:<22} played: {actual:<22} {'' if same else '<<'}")
                rb.apply(l)
            i = j
            continue
        rb.apply(line)
        i += 1
    print("\n".join(out))
    print(f"-- same {stats['same']}  different {stats['diff']}")
    return stats


LAST = {}
RECORDS = []
_orig_decide = agents.decide


def _spy(*args, **kw):
    act = _orig_decide(*args, **kw)
    LAST["why"] = getattr(act, "why", "") if act is not None else ""
    return act


agents.decide = _spy

if __name__ == "__main__":
    main()
