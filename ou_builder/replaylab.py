"""Replay lab: what the pro replays (replays_pro/*.json) say turn by turn, about the players and about the Pokemon.

One pass over every replay (read_game) collects:

  LUCK, per player, dealt and received, each with what was EXPECTED from the move data (data/movefx.json, Showdown's gen 3 numbers):
    crits (1/16 per damaging hit, 1/8 for high-crit moves), misses (1 - accuracy per move that could miss), secondary status
    (burn / freeze / paralysis / poison chances on a hit, when the target could get it), flinches (on a hit when the target had not
    moved yet), secondary stat drops on the target and stat raises on the user (Meteor Mash, Ancient Power...), full paralysis
    (1/4 per turn a paralysed Pokemon tried to act), confusion self-hits (1/2), plus turns spent frozen and asleep (sleep from the foe,
    not Rest), and procs of contact abilities (Static, Flame Body, Effect Spore...). luck = events that helped minus events that hurt,
    each counted as observed - expected, per game.

  TURNS (runs/pro_turns.jsonl, one line per game): the state at the start of every turn (both active Pokemon, HP %, status, Spikes,
    weather, Pokemon left), what each side did (a move or a switch) and who moved first. This is the material for the level 1-4 bots.

  DECISION LEVELS: every free choice (a move or a switch made at the start of a turn) is compared with the level-k answers of a small
    model (see levels()): level 0 = stay in and use the strongest attack; level k = the best reply to the opponent playing level k-1.
    The choice gets the lowest level it matches (1-4, or 0 for none of them), and its regret: how much better the best option would
    have been against what the opponent really did.

  MATCHUP ACTIONS (runs/pro_actions.json): with my active A facing the foe's active B, what did the pros do (each move, each switch),
    counted and weighted by the player's rating: the opponent model for the level bots.

  RATINGS: player Elo (elo.py) and two ratings per Pokemon:
    plain Elo: the way team games rate players (matchmaking rating): each game is a match between two teams whose strength is the
              average Elo of the Pokemon each team showed; every Pokemon on a team is treated the same. Nothing else.
    team Elo: the same, but the expected result also uses the two players' rating difference, so a great player's Pokemon do not get
              the credit for the player.
    Both (and duel Elo) are fitted to all the games at once (fit_ratings, the batch form of Elo): the order of the games does not matter
    and the ratings cannot drift.
    duel Elo: every time two Pokemon face each other and one leaves (faints, switches or is dragged out), the one that stayed wins.
  plus who uses each Pokemon (the average rating of its players and of its teammates) and its win rate above what the players'
  ratings predicted.

build(root) does it all and writes runs/replaylab.json (players, Pokemon ratings), runs/pro_turns.jsonl and runs/pro_actions.json.
"""
from __future__ import annotations

import glob
import html as _html
import json
import math
import os
import re
import time
from collections import Counter, defaultdict
from functools import lru_cache
from typing import Dict, List, Optional

from .dex import BP_OVERRIDES, PHYSICAL_TYPES, effectiveness
from .ids import to_id

OUT = os.path.join("runs", "replaylab.json")
TURNS = os.path.join("runs", "pro_turns.jsonl")
ACTIONS = os.path.join("runs", "pro_actions.json")
VERSION = 3
MON_START = 1500.0
CONTACT_PROCS = {"Static": "par", "Flame Body": "brn", "Poison Point": "psn", "Effect Spore": "?", "Cute Charm": "attract"}
NO_STATUS = {"brn": {"Fire"}, "frz": {"Ice"}, "psn": {"Poison", "Steel"}, "tox": {"Poison", "Steel"}, "par": set()}
LUCK_KEYS = ("crit", "miss", "sec", "flinch", "drop", "raise", "fullpara", "confhit")
GOOD_FOR_ACTOR = {"crit": 1, "miss": -1, "sec": 1, "flinch": 1, "drop": 1, "raise": 1, "fullpara": -1, "confhit": -1}


# ----------------------------------------------------------------------------- data
class Res:
    def __init__(self, root: str):
        with open(os.path.join(root, "data", "dex.json"), encoding="utf-8") as fh:
            d = json.load(fh)
        self.species = d["species"]
        self.moves = d["moves"]
        try:
            with open(os.path.join(root, "data", "movefx.json"), encoding="utf-8") as fh:
                self.fx = json.load(fh)
        except OSError:
            self.fx = {}
        self.top = {}                                   # species -> its 4 most used moves (Smogon), to fill unrevealed slots
        from .usage3 import stats_path
        files = [p for p in [stats_path(root)] if p]
        if files:
            with open(files[-1], encoding="utf-8") as fh:
                st = json.load(fh).get("data") or {}
            for name, e in st.items():
                mv = sorted(((to_id(k), v) for k, v in (e.get("Moves") or {}).items() if to_id(k)), key=lambda kv: -kv[1])
                self.top[to_id(name)] = [k for k, _ in mv[:6]]

    def types(self, sp):
        return (self.species.get(sp) or {}).get("types") or ["Normal"]

    def base(self, sp):
        return (self.species.get(sp) or {}).get("baseStats") or {"hp": 80, "atk": 80, "def": 80, "spa": 80, "spd": 80, "spe": 80}

    def ability_absorb(self, sp):
        ab = [to_id(a) for a in (self.species.get(sp) or {}).get("abilities") or []]
        return {"levitate": "Ground", "voltabsorb": "Electric", "waterabsorb": "Water", "flashfire": "Fire"}.get(ab[0]) if len(ab) == 1 else None


def move_type(res: Res, mid: str) -> str:
    if mid.startswith("hiddenpower") and len(mid) > 11:
        return mid[11:].capitalize()
    return (res.moves.get(mid) or {}).get("type", "Normal")


def move_bp(res: Res, mid: str) -> int:
    if mid.startswith("hiddenpower"):
        return 70
    if mid in BP_OVERRIDES:
        return BP_OVERRIDES[mid] or 60
    mv = res.moves.get(mid) or {}
    if mv.get("category") == "Status":
        return 0
    bp = mv.get("basePower") or 0
    if bp == 0 and mid in ("seismictoss", "nightshade"):
        return 75
    if mid in ("explosion", "selfdestruct"):
        return bp // 2                                  # the user faints: worth less than it looks
    return bp


_RES_FOR_CACHE: List[Res] = []


@lru_cache(maxsize=400000)
def _dmg_key(att: str, mid: str, dfn: str) -> float:
    res = _RES_FOR_CACHE[0]
    bp = move_bp(res, mid)
    if bp <= 0:
        return 0.0
    t = move_type(res, mid)
    if res.ability_absorb(dfn) == t:
        return 0.0
    eff = effectiveness(t, res.types(dfn))
    if eff == 0:
        return 0.0
    if mid in ("seismictoss", "nightshade"):
        return 100.0 / (2 * res.base(dfn)["hp"] + 141 + 63)
    a, d = res.base(att), res.base(dfn)
    phys = t in PHYSICAL_TYPES
    A = 2 * (a["atk"] if phys else a["spa"]) + 36
    D = 2 * (d["def"] if phys else d["spd"]) + 36
    stab = 1.5 if t in res.types(att) else 1.0
    raw = ((42 * bp * A / D) / 50 + 2) * stab * eff * 0.925
    return min(1.5, raw / (2 * d["hp"] + 141 + 63))


def _dmg(res: Res, att: str, mid: str, dfn: str) -> float:
    """Rough share of the defender's HP the move takes (both at level 100, average bulk): enough to rank options, not a calculator."""
    if not _RES_FOR_CACHE or _RES_FOR_CACHE[0] is not res:
        _RES_FOR_CACHE[:] = [res]
        _dmg_key.cache_clear()
    return _dmg_key(att, mid, dfn)


# ----------------------------------------------------------------------------- the level-k model
def _moves_of(res: Res, sp: str, known) -> List[str]:
    out = [m for m in known][:4]
    for m in res.top.get(sp, []):
        if len(out) >= 4:
            break
        if m not in out:
            out.append(m)
    return out or ["return"]


STATUS_INFLICT = {"toxic": ("tox", 0.25), "thunderwave": ("par", 0.22), "stunspore": ("par", 0.2), "glare": ("par", 0.22),
                  "willowisp": ("brn", 0.2), "spore": ("slp", 0.4), "sleeppowder": ("slp", 0.3), "hypnosis": ("slp", 0.24),
                  "lovelykiss": ("slp", 0.3), "sing": ("slp", 0.2), "grasswhistle": ("slp", 0.2), "yawn": ("slp", 0.15)}
HEALS = {"recover", "softboiled", "milkdrink", "slackoff", "moonlight", "synthesis", "morningsun"}
SETUP = {"dragondance": 0.28, "swordsdance": 0.25, "calmmind": 0.25, "bulkup": 0.25, "curse": 0.22, "agility": 0.18, "bellydrum": 0.3,
         "tailglow": 0.3, "acidarmor": 0.12, "irondefense": 0.12, "amnesia": 0.15, "cosmicpower": 0.12, "growth": 0.1}
FLAT = {"protect": 0.05, "detect": 0.05, "substitute": 0.15, "wish": 0.15, "taunt": 0.1, "batonpass": 0.06, "haze": 0.05,
        "encore": 0.1, "trick": 0.1, "painsplit": 0.12, "leechseed": 0.15, "reflect": 0.12, "lightscreen": 0.12, "destinybond": 0.1,
        "perishsong": 0.08, "meanlook": 0.06, "healbell": 0.08, "aromatherapy": 0.08, "refresh": 0.04, "sleeptalk": 0.02}
NO_INFLICT = {"tox": {"Poison", "Steel"}, "par": {"Ground"}, "brn": {"Fire"}, "slp": set()}


def _flip(ctx):
    return {"my_hp": ctx["foe_hp"], "foe_hp": ctx["my_hp"], "my_st": ctx["foe_st"], "foe_st": ctx["my_st"],
            "my_spikes": ctx["foe_spikes"], "foe_spikes": ctx["my_spikes"], "my_left": ctx["foe_left"], "foe_left": ctx["my_left"]}


def _status_value(res, mid, me, foe_now, foe_switched, ctx):
    """What a status move is worth this turn, in the same units as damage (share of a Pokemon's HP)."""
    if mid in STATUS_INFLICT:
        st, v = STATUS_INFLICT[mid]
        foe_st = "" if foe_switched else ctx["foe_st"]
        if foe_st or (NO_INFLICT[st] & set(res.types(foe_now))) or (mid == "thunderwave" and res.ability_absorb(foe_now) == "Electric"):
            return 0.0
        return v
    if mid == "spikes":
        return 0.12 * max(0, ctx["foe_left"] - 1) if ctx["foe_spikes"] < 3 else 0.0
    if mid == "rapidspin":
        return 0.1 * ctx["my_spikes"] * max(0, ctx["my_left"] - 1) / 3
    if mid in ("roar", "whirlwind"):
        return 0.04 + 0.06 * ctx["foe_spikes"] if ctx["foe_left"] > 1 else 0.0
    if mid in HEALS:
        return 0.9 * max(0.0, 1 - ctx["my_hp"] / 100.0)
    if mid == "rest":
        return max(0.0, 1 - ctx["my_hp"] / 100.0 - 0.3)
    if mid in SETUP:
        return SETUP[mid] * (ctx["my_hp"] / 100.0)
    return FLAT.get(mid, 0.03)


def _payoff(res, me, my_act, foe, foe_act, my_moves, foe_moves, ctx):
    """My gain for one pair of choices. Actions: ("move", id) or ("switch", species). Damage I deal minus damage I take (shares of HP),
    the worth of status moves (_status_value), and for a switch the position afterwards (what the newcomer threatens and faces)."""
    me_now = my_act[1] if my_act[0] == "switch" else me
    foe_now = foe_act[1] if foe_act[0] == "switch" else foe
    gain = 0.0
    if my_act[0] == "move":
        mid = my_act[1]
        if move_bp(res, mid) > 0:
            d = _dmg(res, me, mid, foe_now)
            if foe_act[0] == "move" and foe_now == foe:
                d = min(d, ctx["foe_hp"] / 100.0 + 0.15)         # a KO is worth a little more than the HP it takes
            gain += d
        else:
            gain += _status_value(res, mid, me, foe_now, foe_act[0] == "switch", ctx)
    if foe_act[0] == "move":
        if move_bp(res, foe_act[1]) > 0:
            gain -= _dmg(res, foe, foe_act[1], me_now)
        else:
            gain -= _status_value(res, foe_act[1], foe, me_now, my_act[0] == "switch", _flip(ctx))
    if my_act[0] == "switch":
        gain -= 0.05                                             # a switch gives up the turn
        gain += 0.35 * max((_dmg(res, me_now, m, foe_now) for m in my_moves.get(me_now, [])), default=0)
        gain -= 0.35 * max((_dmg(res, foe_now, m, me_now) for m in foe_moves.get(foe_now, [])), default=0)
    return gain


def _options(active: str, bench: List[str], moves: Dict[str, List[str]]):
    return [("move", m) for m in moves.get(active, [])] + [("switch", b) for b in bench if b != active]


def _best_reply(res, me, my_bench, foe, foe_act, my_moves, foe_moves, ctx):
    best, bv = None, -9.0
    for a in _options(me, my_bench, my_moves):
        v = _payoff(res, me, a, foe, foe_act, my_moves, foe_moves, ctx)
        if v > bv + 1e-9:
            best, bv = a, v
    return best


def levels(res, a_act, a_bench, b_act, b_bench, a_moves, b_moves, ctx, depth=4):
    """[L0..Ldepth] for side A and side B (ctx from A's side). L0 = stay in, strongest attack on the current foe; Lk = best reply to
    the other side's L(k-1). The same functions are meant for the level 1-4 bots."""
    def l0(me, foe, moves):
        ms = [m for m in moves.get(me, []) if move_bp(res, m) > 0]
        return ("move", max(ms, key=lambda m: _dmg(res, me, m, foe))) if ms else (("move", moves[me][0]) if moves.get(me) else ("switch", me))
    A, B = [l0(a_act, b_act, a_moves)], [l0(b_act, a_act, b_moves)]
    fctx = _flip(ctx)
    for _ in range(depth):
        A.append(_best_reply(res, a_act, a_bench, b_act, B[-1], a_moves, b_moves, ctx))
        B.append(_best_reply(res, b_act, b_bench, a_act, A[-2], b_moves, a_moves, fctx))
    return A, B


# ----------------------------------------------------------------------------- one replay
def _side(tok: str) -> str:
    return tok[:2] if tok[:2] in ("p1", "p2") else ""


def _other(s):
    return "p2" if s == "p1" else "p1"


def _hp(tok: str) -> Optional[float]:
    m = re.match(r"(\d+)/(\d+)", tok or "")
    if m:
        return 100.0 * int(m.group(1)) / max(1, int(m.group(2)))
    if tok and tok.startswith("0"):
        return 0.0
    return None


def read_game(text: str, res: Res) -> Optional[dict]:
    m = re.search(r'<script[^>]*class="battle-log-data"[^>]*>(.*?)</script>', text, re.S)
    if m:
        text = _html.unescape(m.group(1))
    lines = [l for l in text.replace("\\/", "/").split("\n") if l.startswith("|")]
    names, nick = {}, {"p1": {}, "p2": {}}
    active = {"p1": "", "p2": ""}
    hp = {"p1": {}, "p2": {}}
    status = {"p1": {}, "p2": {}}
    seen = {"p1": [], "p2": []}                          # species in the order they appeared
    fainted = {"p1": set(), "p2": set()}
    revealed = {"p1": defaultdict(list), "p2": defaultdict(list)}
    spikes = {"p1": 0, "p2": 0}
    weather = ""
    winner = None
    turn = 0
    L = {s: {k: [0.0, 0.0] for k in LUCK_KEYS} for s in ("p1", "p2")}   # [observed, expected], counted for the ACTOR
    frz_runs = {"p1": [], "p2": []}
    slp_runs = {"p1": [], "p2": []}
    run_frz = {"p1": None, "p2": None}
    run_slp = {"p1": None, "p2": None}
    procs = {"p1": 0, "p2": 0}
    turns: List[dict] = []
    cur = None
    acted = {"p1": False, "p2": False}
    on_field = {"p1": Counter(), "p2": Counter()}
    encounters = []
    bad = False

    def who(tok):
        s = _side(tok)
        if not s:
            return "", ""
        n = tok.split(":", 1)[1].strip() if ":" in tok else ""
        return s, nick[s].get(n, "")

    def close_turn():
        nonlocal cur
        if cur is not None:
            turns.append(cur)
        cur = None

    def open_turn():
        nonlocal cur
        cur = {"t": turn, "act": {s: active[s] for s in ("p1", "p2")},
               "hp": {s: round(hp[s].get(active[s], 100.0)) for s in ("p1", "p2")},
               "st": {s: status[s].get(active[s], "") for s in ("p1", "p2")},
               "left": {s: len([x for x in seen[s] if x not in fainted[s]]) for s in ("p1", "p2")},
               "bench": {s: [x for x in seen[s] if x not in fainted[s]] for s in ("p1", "p2")},
               "spikes": dict(spikes), "w": weather, "do": {}, "first": None}

    i = 0
    n = len(lines)
    while i < n:
        f = lines[i].split("|")
        t = f[1] if len(f) > 1 else ""
        if t == "player" and len(f) > 3 and f[2] in ("p1", "p2") and f[3]:
            names[f[2]] = f[3]
        elif t == "turn":
            close_turn()
            try:
                turn = int(f[2])
            except (ValueError, IndexError):
                pass
            acted = {"p1": False, "p2": False}
            for s in ("p1", "p2"):
                if active[s]:
                    on_field[s][active[s]] += 1
            open_turn()
        elif t in ("switch", "drag") and len(f) > 3:
            s = _side(f[2])
            if s:
                sp = to_id(f[3].split(",")[0])
                nm = f[2].split(":", 1)[1].strip() if ":" in f[2] else sp
                nick[s][nm] = sp
                prev = active[s]
                o = _other(s)
                if prev and prev != sp and active[o] and prev not in fainted[s]:
                    encounters.append((prev, active[o], s))      # prev left, the foe's active stayed
                if sp not in seen[s]:
                    seen[s].append(sp)
                h = _hp(f[4] if len(f) > 4 else "")
                if h is not None:
                    hp[s][sp] = h
                st = (f[4].split(" ")[1] if len(f) > 4 and " " in f[4] else "")
                status[s][sp] = st if st in ("par", "brn", "psn", "tox", "slp", "frz") else ""
                active[s] = sp
                if cur is not None and t == "switch" and not acted[s] and s not in cur["do"] and prev and prev not in fainted[s]:
                    cur["do"][s] = ["switch", sp]
                    if cur["first"] is None:
                        cur["first"] = s
                    acted[s] = True
        elif t == "faint" and len(f) > 2:
            s, sp = who(f[2])
            if s and sp:
                fainted[s].add(sp)
                o = _other(s)
                if active[o]:
                    encounters.append((sp, active[o], s))
                for runs, rr in ((frz_runs, run_frz), (slp_runs, run_slp)):
                    if rr[s] is not None and rr[s][0] == sp:
                        runs[s].append(rr[s][1])
                        rr[s] = None
        elif t in ("-damage", "-heal") and len(f) > 3:
            s, sp = who(f[2])
            h = _hp(f[3])
            if s and sp and h is not None:
                hp[s][sp] = h
        elif t == "-status" and len(f) > 3:
            s, sp = who(f[2])
            if s and sp:
                status[s][sp] = f[3]
                tail = " ".join(f[4:])
                if f[3] == "frz":
                    run_frz[s] = [sp, 0]
                if f[3] == "slp" and "Rest" not in tail:
                    run_slp[s] = [sp, 0]
                for ab in CONTACT_PROCS:
                    if f"ability: {ab}" in tail:
                        procs[_other(s)] += 1
        elif t == "-curestatus" and len(f) > 3:
            s, sp = who(f[2])
            if s and sp:
                status[s][sp] = ""
                for runs, rr, stt in ((frz_runs, run_frz, "frz"), (slp_runs, run_slp, "slp")):
                    if f[3] == stt and rr[s] is not None and rr[s][0] == sp:
                        runs[s].append(rr[s][1])
                        rr[s] = None
        elif t == "-sidestart" and len(f) > 3 and "Spikes" in f[3]:
            s = _side(f[2])
            if s:
                spikes[s] = min(3, spikes[s] + 1)
        elif t == "-sideend" and len(f) > 3 and "Spikes" in f[3]:
            s = _side(f[2])
            if s:
                spikes[s] = 0
        elif t == "-weather" and len(f) > 2:
            weather = "" if f[2] == "none" else f[2]
        elif t == "cant" and len(f) > 3:
            s, sp = who(f[2])
            if s and sp:
                why = f[3]
                if why == "par":
                    L[s]["fullpara"][0] += 1
                    L[s]["fullpara"][1] += 0.25
                elif why == "frz" and run_frz[s] is not None:
                    run_frz[s][1] += 1
                elif why == "slp" and run_slp[s] is not None:
                    run_slp[s][1] += 1
                elif why == "flinch":
                    o = _other(s)
                    L[o]["flinch"][0] += 1
                if cur is not None and not acted[s]:
                    acted[s] = True
        elif t == "-activate" and len(f) > 3 and f[3] == "confusion":
            s, sp = who(f[2])
            if s:
                L[s]["confhit"][1] += 0.5
                if i + 1 < n and "[from] confusion" in lines[i + 1]:
                    L[s]["confhit"][0] += 1
        elif t == "move" and len(f) > 3:
            s, sp = who(f[2])
            tail = f[4:]
            if s and sp and not any(x.startswith("[from]") for x in tail):
                mid = to_id(f[3])
                if mid not in revealed[s][sp]:
                    revealed[s][sp].append(mid)
                if status[s].get(sp) == "par":
                    L[s]["fullpara"][1] += 0.25
                if status[s].get(sp) == "slp" and run_slp[s] is not None and mid in ("sleeptalk", "snore"):
                    run_slp[s][1] += 1
                o = _other(s)
                if cur is not None and not acted[s]:
                    cur["do"][s] = ["move", mid]
                    if cur["first"] is None:
                        cur["first"] = s
                    acted[s] = True
                # the move's block: the lines up to the next action
                j = i + 1
                block = []
                while j < n:
                    g = lines[j].split("|")
                    if len(g) > 1 and g[1] in ("move", "switch", "drag", "cant", "turn", "upkeep", "faint", "") and not (g[1] == "faint"):
                        break
                    block.append(g)
                    j += 1
                tgt_s = _side(f[4]) if len(f) > 4 else ""
                fx = res.fx.get(mid) or {}
                foe_sp = active[o]
                protected = any(len(g) > 2 and g[1] == "-activate" and _side(g[2]) == o and ("Protect" in "|".join(g)) for g in block)
                immune = any(len(g) > 2 and g[1] == "-immune" and _side(g[2]) == o for g in block)
                failed = any(len(g) > 1 and g[1] == "-fail" for g in block) or "[still]" in tail and fx.get("bp", 0) == 0
                missed = any(len(g) > 2 and g[1] == "-miss" and _side(g[2]) == s for g in block)
                aims_foe = tgt_s == o and not protected and not immune and not failed
                acc = fx.get("acc", 100)
                if aims_foe and acc is not True and isinstance(acc, (int, float)) and acc < 100:
                    L[s]["miss"][1] += (100 - acc) / 100.0
                    if missed:
                        L[s]["miss"][0] += 1
                hit = aims_foe and not missed and any(len(g) > 3 and g[1] == "-damage" and _side(g[2]) == o and not any(x.startswith("[from]") for x in g[4:]) for g in block)
                if hit:
                    L[s]["crit"][1] += 0.125 if fx.get("crit", 1) >= 2 else 0.0625
                    if any(len(g) > 2 and g[1] == "-crit" and _side(g[2]) == o for g in block):
                        L[s]["crit"][0] += 1
                    fainted_now = any(len(g) > 2 and g[1] == "faint" and _side(g[2]) == o for g in block)
                    for sec in fx.get("sec") or []:
                        ch = (sec.get("chance") or 0) / 100.0
                        if sec.get("status") and not fainted_now:
                            stt = sec["status"]
                            can = not status[o].get(foe_sp) and not (NO_STATUS.get(stt, set()) & set(res.types(foe_sp)))
                            if stt == "frz" and weather == "SunnyDay":
                                can = False
                            if can:
                                L[s]["sec"][1] += ch
                                if any(len(g) > 3 and g[1] == "-status" and _side(g[2]) == o and g[3] == stt for g in block):
                                    L[s]["sec"][0] += 1
                        elif sec.get("volatile") == "flinch" and not acted[o] and not fainted_now:
                            L[s]["flinch"][1] += ch
                        elif sec.get("boosts") and not fainted_now:
                            L[s]["drop"][1] += ch
                            if any(len(g) > 2 and g[1] == "-unboost" and _side(g[2]) == o for g in block):
                                L[s]["drop"][0] += 1
                        elif sec.get("self"):
                            L[s]["raise"][1] += ch
                            if any(len(g) > 2 and g[1] == "-boost" and _side(g[2]) == s for g in block):
                                L[s]["raise"][0] += 1
        elif t == "win" and len(f) > 2:
            winner = next((s for s, nm in names.items() if nm == f[2]), None)
        elif t in ("-message", "message") and len(f) > 2 and ("lost due to inactivity" in f[2] or "forfeited" in f[2]):
            bad = bad or "inactivity" in f[2]
        i += 1
    close_turn()
    for s in ("p1", "p2"):
        for runs, rr in ((frz_runs, run_frz), (slp_runs, run_slp)):
            if rr[s] is not None:
                runs[s].append(rr[s][1])
    if len(names) < 2 or winner is None or bad or not seen["p1"] or not seen["p2"]:
        return None
    return {"names": names, "winner": winner, "luck": L, "frz": frz_runs, "slp": slp_runs, "procs": procs, "turns": turns,
            "seen": seen, "revealed": {s: dict(v) for s, v in revealed.items()}, "on_field": on_field, "encounters": encounters}


# ----------------------------------------------------------------------------- decisions
def classify(g: dict, res: Res) -> List[dict]:
    """Every free choice in the game against the level-k answers: [{t, side, act, levels: [L1..L4], match, regret}]."""
    out = []
    moves = {s: {sp: _moves_of(res, sp, g["revealed"][s].get(sp, [])) for sp in g["seen"][s]} for s in ("p1", "p2")}
    for tr in g["turns"]:
        a, b = tr["act"]["p1"], tr["act"]["p2"]
        if not a or not b or len(tr["do"]) < 1:
            continue
        ctx = {"my_hp": tr["hp"]["p1"], "foe_hp": tr["hp"]["p2"], "my_st": tr["st"]["p1"], "foe_st": tr["st"]["p2"],
               "my_spikes": tr["spikes"]["p1"], "foe_spikes": tr["spikes"]["p2"], "my_left": tr["left"]["p1"], "foe_left": tr["left"]["p2"]}
        A, B = levels(res, a, tr["bench"]["p1"], b, tr["bench"]["p2"], moves["p1"], moves["p2"], ctx)
        for s, mine, theirs, me, foe in (("p1", A, B, a, b), ("p2", B, A, b, a)):
            sctx = ctx if s == "p1" else _flip(ctx)
            act = tr["do"].get(s)
            if not act:
                continue
            act = tuple(act)
            lv = [tuple(x) if x else None for x in mine[1:]]
            same = (lambda x: x is not None and (x == act or (x[0] == "switch" and act[0] == "switch")))   # a switch matches any switch
            match = next((k + 1 for k, x in enumerate(lv) if same(x)), 0)
            regret = None
            foe_act = tr["do"].get(_other(s))
            if foe_act:
                fa = tuple(foe_act)
                my_bench = tr["bench"][s]
                o = _other(s)
                best = max(_payoff(res, me, x, foe, fa, moves[s], moves[o], sctx) for x in _options(me, my_bench, moves[s])) if moves[s].get(me) else 0
                mine_v = _payoff(res, me, act, foe, fa, moves[s], moves[o], sctx)
                regret = round(max(0.0, best - mine_v), 3)
            out.append({"t": tr["t"], "side": s, "act": list(act), "levels": [list(x) if x else None for x in lv], "match": match,
                        "regret": regret})
    return out


# ----------------------------------------------------------------------------- everything
def _files(root):
    return sorted(glob.glob(os.path.join(root, "replays_pro", "*.json")))


def signature(root: str) -> list:
    from .replaycut import cutoff_date
    sig = [["v", VERSION], ["pro", len(_files(root))], ["cutoff", cutoff_date(root) or ""]]
    p = os.path.join(root, "data", "elo", "full_rankings.csv")
    sig.append(["elo", int(os.path.getmtime(p)) if os.path.isfile(p) else 0])
    return sig


def build(root: str = ".", progress=None) -> dict:
    from . import elo as _elo
    t0 = time.time()
    res = Res(root)
    project = _elo.load_project(root)
    from .replaycut import cutoff_ts, too_old
    cut = cutoff_ts(root)
    games, recs = [], []
    os.makedirs(os.path.join(root, "runs"), exist_ok=True)
    tmp_turns = os.path.join(root, TURNS + ".tmp")
    files = _files(root)
    with open(tmp_turns, "w", encoding="utf-8") as tf:
        for k, f in enumerate(files):
            try:
                with open(f, encoding="utf-8") as fh:
                    d = json.load(fh)
            except Exception:
                continue
            if to_id(d.get("formatid") or d.get("format") or "") != "gen3ou":
                continue
            if too_old(d.get("uploadtime"), ts=cut):
                continue
            g = read_game(d.get("log") or "", res)
            if g is None:
                continue
            g["id"] = d.get("id") or os.path.basename(f)[:-5]
            g["time"] = d.get("uploadtime") or 0
            dec = classify(g, res)
            tf.write(json.dumps({"id": g["id"], "time": g["time"], "names": g["names"], "winner": g["winner"], "turns": g["turns"],
                                 "decisions": dec}, separators=(",", ":")) + "\n")
            # keep only the small summaries in memory (thousands of games)
            g["dsum"] = {s: [[0, 0, 0, 0, 0], 0.0, 0] for s in ("p1", "p2")}
            for dcs in dec:
                ds = g["dsum"][dcs["side"]]
                ds[0][dcs["match"]] += 1
                if dcs["regret"] is not None:
                    ds[1] += dcs["regret"]
                    ds[2] += 1
            g["acts"] = [(s, tr["act"][s], tr["act"][_other(s)], tr["do"][s][0] + ":" + tr["do"][s][1])
                         for tr in g["turns"] for s in ("p1", "p2") if tr["do"].get(s) and tr["act"][s] and tr["act"][_other(s)]]
            del g["turns"], g["revealed"]
            games.append(g)
            if progress and k % 250 == 0:
                progress(f"replays {k}/{len(files)}")
    os.replace(tmp_turns, os.path.join(root, TURNS))

    # player ratings carried through the replays
    keyed = [{"t": g["time"], "p1": to_id(g["names"]["p1"]), "p2": to_id(g["names"]["p2"]), "winner": g["winner"]} for g in games]
    prate = _elo.replay_elo(keyed, project)

    # players: luck and decisions
    P: Dict[str, dict] = {}

    def pl(name):
        k = to_id(name)
        if k not in P:
            P[k] = {"name": name, "games": 0, "wins": 0, "luck": {kk: [0.0, 0.0, 0.0, 0.0] for kk in LUCK_KEYS},
                    "frz": [], "slp_recv": [], "procs": 0, "levels": [0, 0, 0, 0, 0], "regret": [0.0, 0], "luck_sum": 0.0}
        return P[k]
    for g in games:
        for s in ("p1", "p2"):
            o = _other(s)
            p = pl(g["names"][s])
            p["games"] += 1
            p["wins"] += g["winner"] == s
            score = 0.0
            for kk in LUCK_KEYS:
                mo, me = g["luck"][s][kk]                   # what my moves did (or for full para / confusion: what happened to me)
                fo, fe = g["luck"][o][kk]
                lk = p["luck"][kk]
                lk[0] += mo
                lk[1] += me
                lk[2] += fo
                lk[3] += fe
                sign = GOOD_FOR_ACTOR[kk]
                score += sign * (mo - me) - sign * (fo - fe)
            p["luck_sum"] += score
            p["frz"] += g["frz"][s]
            p["slp_recv"] += g["slp"][s]
            p["procs"] += g["procs"][s]
        for s, (lv, rs, rn) in g["dsum"].items():
            p = pl(g["names"][s])
            for k2 in range(5):
                p["levels"][k2] += lv[k2]
            p["regret"][0] += rs
            p["regret"][1] += rn
    players = {}
    for k, p in P.items():
        gm = max(1, p["games"])
        pr = prate.get(k, {})
        proj = project.get(k)
        dec = sum(p["levels"])
        players[k] = {
            "name": p["name"], "games": p["games"], "wins": p["wins"], "winrate": round(p["wins"] / gm, 3),
            "elo": pr.get("rating"), "elo_project": proj["rating"] if proj else None, "peak": proj["peak"] if proj else None,
            "title": proj["title"] if proj else "", "project_games": proj["games"] if proj else 0,
            "luck": round(p["luck_sum"] / gm, 3),
            "detail": {kk: [round(x, 2) for x in v] for kk, v in p["luck"].items()},
            "frz_turns": round(sum(p["frz"]) / len(p["frz"]), 2) if p["frz"] else None, "freezes": len(p["frz"]),
            "slp_turns": round(sum(p["slp_recv"]) / len(p["slp_recv"]), 2) if p["slp_recv"] else None, "sleeps": len(p["slp_recv"]),
            "procs": p["procs"],
            "levels": [round(x / dec, 3) for x in p["levels"]] if dec else None, "decisions": dec,
            "regret": round(p["regret"][0] / p["regret"][1], 3) if p["regret"][1] else None,
        }

    # matchup actions: what the pros did with A facing B (rating-weighted)
    acts: Dict[str, Counter] = defaultdict(Counter)
    for g in games:
        for s, me, foe, a in g["acts"]:
            w = 1.0 + max(0.0, ((prate.get(to_id(g["names"][s]), {}).get("rating") or 1000) - 1000) / 200.0)
            acts[f"{me}>{foe}"][a] += w
    actions = {k: {a: round(v, 2) for a, v in c.most_common(12)} for k, c in acts.items() if sum(c.values()) >= 3}
    with open(os.path.join(root, ACTIONS), "w", encoding="utf-8") as fh:
        json.dump(actions, fh, separators=(",", ":"))

    mons = mon_ratings(games, prate)
    return {"sig": signature(root), "built": time.strftime("%Y-%m-%d %H:%M"), "secs": round(time.time() - t0, 1), "games": len(games),
            "players": players, "mons": mons, "matchups": len(actions)}


def fit_ratings(rows, prior_sd: float = 200.0, iters: int = 12) -> Dict[str, float]:
    """Elo ratings that best explain every result at once (a Bradley-Terry fit, the batch form of Elo; the order of the games does not
    matter and nothing drifts). rows: [([(pokemon, weight), ...], result 0/1, extra Elo for the first side)]; the first side's strength
    is the weighted sum of its Pokemon's ratings (weights +1/n for one team, -1/n for the other). Every rating is pulled gently toward
    MON_START (a prior worth a few games), so a Pokemon seen a handful of times stays near 1500. Newton's method, numpy if present."""
    names = sorted({m for x, _, _ in rows for m, _ in x})
    if not names:
        return {}
    idx = {m: i for i, m in enumerate(names)}
    c = math.log(10) / 400.0
    lam = 1.0 / (prior_sd * prior_sd)
    try:
        import numpy as np
    except ImportError:
        np = None
    if np is not None:
        n = len(names)
        r = np.zeros(n)                                           # offsets from MON_START
        ri = np.repeat(np.arange(len(rows)), [len(x) for x, _, _ in rows])
        ci = np.array([idx[m] for x, _, _ in rows for m, _ in x])
        wv = np.array([w for x, _, _ in rows for _, w in x])
        y = np.array([res for _, res, _ in rows])
        gap = np.array([g for _, _, g in rows])
        pr_, pi_, pj_, pw_ = [], [], [], []
        for k, (x, _, _) in enumerate(rows):
            for m1, w1 in x:
                for m2, w2 in x:
                    pr_.append(k)
                    pi_.append(idx[m1])
                    pj_.append(idx[m2])
                    pw_.append(w1 * w2)
        prow, pi, pj, pw = np.array(pr_), np.array(pi_), np.array(pj_), np.array(pw_)
        for _ in range(iters):
            z = np.zeros(len(rows))
            np.add.at(z, ri, wv * r[ci])
            p = 1.0 / (1.0 + np.exp(-c * (z + gap)))
            grad = np.zeros(n)
            np.add.at(grad, ci, c * wv * (y - p)[ri])
            grad -= lam * r
            q = c * c * p * (1 - p)
            H = np.zeros((n, n))
            np.add.at(H, (pi, pj), q[prow] * pw)                  # X^T diag(q) X over every pair of Pokemon in a row
            H += lam * np.eye(n)
            step = np.linalg.solve(H, grad)
            r += step
            if np.abs(step).max() < 0.01:
                break
        return {m: MON_START + float(r[idx[m]]) for m in names}
    # without numpy: plain gradient ascent
    r = [0.0] * len(names)
    for _ in range(300):
        grad = [-lam * v for v in r]
        for x, res, gp in rows:
            z = sum(w * r[idx[m]] for m, w in x) + gp
            p = 1.0 / (1.0 + math.exp(-c * z))
            for m, w in x:
                grad[idx[m]] += c * w * (res - p)
        r = [v + 4000.0 * g for v, g in zip(r, grad)]
    return {m: MON_START + r[idx[m]] for m in names}


def mon_ratings(games: List[dict], prate: Dict[str, dict]) -> Dict[str, dict]:
    """Team Elo and duel Elo for every Pokemon (see the module notes), plus who uses it."""
    order = sorted(games, key=lambda g: g["time"])
    pr_of = lambda g, s: prate.get(to_id(g["names"][s]), {}).get("rating") or 1000.0
    # team games: each row = one game, +1/n for p1's Pokemon, -1/n for p2's; result 1 if p1 won
    team_rows = [([(m, 1.0 / len(g["seen"]["p1"])) for m in g["seen"]["p1"]] + [(m, -1.0 / len(g["seen"]["p2"])) for m in g["seen"]["p2"]],
                  1.0 if g["winner"] == "p1" else 0.0, pr_of(g, "p1") - pr_of(g, "p2"))
                 for g in order if g["seen"]["p1"] and g["seen"]["p2"]]
    plain = fit_ratings([(x, y, 0.0) for x, y, _ in team_rows])
    elo = fit_ratings(team_rows)
    # duels: the Pokemon that stayed beat the one that left; half the players' gap counts
    duel_rows = []
    for g in order:
        for left, stayed, s in g["encounters"]:
            o = _other(s)
            duel_rows.append(([(stayed, 1.0), (left, -1.0)], 1.0, (pr_of(g, o) - pr_of(g, s)) / 2))
    duel = fit_ratings(duel_rows, prior_sd=150.0)
    info = defaultdict(lambda: {"games": 0, "wins": 0, "exp": 0.0, "user": 0.0, "mates": 0.0})
    for g in games:
        pr = {s: prate.get(to_id(g["names"][s]), {}).get("rating") or 1000.0 for s in ("p1", "p2")}
        for s in ("p1", "p2"):
            o = _other(s)
            team = g["seen"][s]
            e = 1.0 / (1.0 + 10 ** ((pr[o] - pr[s]) / 400.0))
            for m in team:
                x = info[m]
                x["games"] += 1
                x["wins"] += g["winner"] == s
                x["exp"] += e
                x["user"] += pr[s]
                others = [elo[t] for t in team if t != m]
                x["mates"] += sum(others) / len(others) if others else MON_START
    out = {}
    for m, x in info.items():
        gm = x["games"]
        out[m] = {"elo": round(elo[m], 1), "plain": round(plain[m], 1), "duel": round(duel[m], 1), "games": gm, "winrate": round(x["wins"] / gm, 3),
                  "above": round((x["wins"] - x["exp"]) / gm, 3), "user": round(x["user"] / gm, 1), "mates": round(x["mates"] / gm, 1)}
    ranked = sorted((m for m in out if out[m]["games"] >= 20), key=lambda m: -out[m]["elo"])
    for k, m in enumerate(ranked, start=1):
        out[m]["rank"] = k
    return out


# ----------------------------------------------------------------------------- cached, rebuilt in the background
class Store:
    def __init__(self, root: str):
        import threading
        self.root, self.data, self.building, self.status = root, None, False, ""
        self.lock = threading.Lock()
        p = os.path.join(root, OUT)
        if os.path.isfile(p):
            try:
                with open(p, encoding="utf-8") as fh:
                    self.data = json.load(fh)
            except Exception:
                self.data = None

    def _build(self):
        try:
            d = build(self.root, lambda s: setattr(self, "status", s))
            tmp = os.path.join(self.root, OUT + ".tmp")
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(d, fh)
            os.replace(tmp, os.path.join(self.root, OUT))
            self.data, self.status = d, ""
        except Exception as e:
            self.status = f"failed: {type(e).__name__}: {e}"
        finally:
            self.building = False

    def get(self) -> dict:
        import threading
        with self.lock:
            if not self.building:
                try:
                    stale = self.data is None or self.data.get("sig") != signature(self.root)
                except Exception:
                    stale = self.data is None
                if stale:
                    self.building, self.status = True, "starting"
                    threading.Thread(target=self._build, daemon=True).start()
        d = self.data or {}
        return {"ready": self.data is not None, "building": self.building, "status": self.status, "built": d.get("built"),
                "games": d.get("games"), "players": d.get("players") or {}, "mons": d.get("mons") or {}}
