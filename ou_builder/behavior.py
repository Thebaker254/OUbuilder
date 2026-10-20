"""What each Pokemon does in battle, read from the battle logs: how it comes in, on what, what it does next, when it leaves, and how
it does as the lead.

read_behavior(log) walks one game turn by turn and returns, per side and Pokemon:
  stints   every time it came onto the field: how (lead / switch = chose to switch in / ko = replacing a fainted teammate / pass = Baton
           Pass / drag = Roar or Whirlwind), the foe it came in on, what that foe did that turn (the move it took, or "switched"), its
           first two own actions (a move, "switch" to a teammate, or "fainted" / "game over" before it acted), how many turns it stayed,
           how many foes it knocked out, and how it left (fainted / switched to X / dragged / game end) and who it was facing then.
  led      whether it was the lead, and the opposing lead.
Beh accumulates these over many games (one per source: tournaments, AI) and entry() turns them into the lists the page shows.
"""
from __future__ import annotations

import html as _html
import re
from collections import Counter, defaultdict
from typing import Dict, List, Optional

from .ids import to_id

TOP = 12


def _side(tok: str) -> str:
    return tok[:2] if tok[:2] in ("p1", "p2") else ""


def read_behavior(text: str) -> Optional[dict]:
    """{winner, sides: {p1: {species: {"games": 1, "led": bool, "stints": [...], "moves": set}}}, leads: {p1: sp, p2: sp}} or None."""
    m = re.search(r'<script[^>]*class="battle-log-data"[^>]*>(.*?)</script>', text, re.S)
    if m:
        text = _html.unescape(m.group(1))
    text = text.replace("\\/", "/")
    names, nick = {}, {"p1": {}, "p2": {}}
    active = {"p1": "", "p2": ""}
    cur = {"p1": None, "p2": None}             # the open stint of each side's active Pokemon
    mons = {"p1": {}, "p2": {}}
    leads = {"p1": "", "p2": ""}
    turn = 0
    last_att = {"p1": None, "p2": None}        # (attacker stint, turn) of the last move that targeted this side
    pending_pass = {"p1": False, "p2": False}
    winner = None
    bad = False

    def other(s):
        return "p2" if s == "p1" else "p1"

    def who(tok):
        s = _side(tok)
        if not s:
            return "", ""
        n = tok.split(":", 1)[1].strip() if ":" in tok else ""
        return s, nick[s].get(n, "")

    def act(s, what):
        st = cur[s]
        if st is None:
            return
        if len(st["acts"]) < 2:
            st["acts"].append(what)

    def close(s, how, to=""):
        st = cur[s]
        if st is None:
            return
        st["out"] = how
        st["out_to"] = to
        st["out_vs"] = active[other(s)]
        st["turns"] = max(0, turn - st["t0"]) + (1 if how != "fainted" or turn > st["t0"] else 0)
        cur[s] = None

    for line in text.split("\n"):
        if not line.startswith("|"):
            continue
        f = line.split("|")
        if len(f) < 2:
            continue
        t = f[1]
        if t == "player" and len(f) > 3 and f[2] in ("p1", "p2") and f[3]:
            names[f[2]] = f[3]
        elif t == "turn" and len(f) > 2:
            try:
                turn = int(f[2])
            except ValueError:
                pass
        elif t in ("switch", "drag", "replace") and len(f) > 3:
            s = _side(f[2])
            if not s or t == "replace":
                continue
            sp = to_id(f[3].split(",")[0])
            n = f[2].split(":", 1)[1].strip() if ":" in f[2] else sp
            nick[s][n] = sp
            o = other(s)
            fromtags = " ".join(f[4:])
            if turn == 0:
                how = "lead"
                leads[s] = sp
            elif t == "drag":
                how = "drag"
            elif "Baton Pass" in fromtags or pending_pass[s]:
                how = "pass"
            elif not active[s]:
                how = "ko"
            else:
                how = "switch"
            pending_pass[s] = False
            if cur[s] is not None:
                prev = cur[s]
                if how == "switch":
                    act(s, "switch:" + sp)
                    close(s, "switched", sp)
                elif how == "pass":
                    close(s, "passed", sp)
                elif how == "drag":
                    close(s, "dragged", sp)
                else:
                    close(s, "switched", sp)
            d = mons[s].setdefault(sp, {"led": False, "stints": [], "moves": set()})
            if how == "lead":
                d["led"] = True
            st = {"how": how, "on": active[o], "took": "", "acts": [], "t0": turn, "kos": 0, "out": "", "out_to": "", "out_vs": "",
                  "turns": 0}
            d["stints"].append(st)
            cur[s] = st
            active[s] = sp
        elif t == "move" and len(f) > 3:
            if any(x.startswith("[from]") for x in f[4:]):
                continue
            s, sp = who(f[2])
            if not sp:
                continue
            mv = f[3]
            mons[s][sp]["moves"].add(mv)
            o = other(s)
            # the foe's action on the turn this Pokemon switched in
            st_o = cur[o]
            if st_o is not None and st_o["how"] in ("switch", "pass") and st_o["t0"] == turn and not st_o["took"] and not st_o["acts"]:
                st_o["took"] = mv
            act(s, "move:" + mv)
            if mv == "Baton Pass":
                pending_pass[s] = True
            tgt = f[4] if len(f) > 4 else ""
            if _side(tgt) == o:
                last_att[o] = (cur[s], turn)
        elif t == "cant" and len(f) > 2:
            pass                                            # it chose something but could not act: wait for a real action
        elif t == "faint" and len(f) > 2:
            s, sp = who(f[2])
            if not s:
                continue
            la = last_att.get(s)
            if la and la[0] is not None and la[1] == turn and cur[other(s)] is la[0]:
                la[0]["kos"] += 1
            if cur[s] is not None and not cur[s]["acts"]:
                cur[s]["acts"].append("fainted")
            close(s, "fainted")
            active[s] = ""
            last_att[s] = None
        elif t == "win" and len(f) > 2:
            winner = next((s for s, n in names.items() if n == f[2]), None)
        elif t in ("-message", "message") and len(f) > 2 and "lost due to inactivity" in f[2]:
            bad = True
    for s in ("p1", "p2"):
        if cur[s] is not None:
            if not cur[s]["acts"]:
                cur[s]["acts"].append("game over")
            close(s, "end")
    # a switch made while the foe was also switching: the foe's "took" stays empty -> it switched too
    for s in ("p1", "p2"):
        for d in mons[s].values():
            for st in d["stints"]:
                if st["how"] in ("switch", "pass") and not st["took"]:
                    st["took"] = "(switched)"
    if not names or bad or not any(mons[s] for s in mons) or not leads["p1"] or not leads["p2"]:
        return None
    return {"winner": winner, "sides": mons, "leads": leads}


def _pretty(a: str) -> str:
    if a.startswith("move:"):
        return a[5:]
    if a.startswith("switch:"):
        return "switch out"
    return a


class Beh:
    def __init__(self):
        self.games = Counter()
        self.wins = Counter()
        self.lead = Counter()
        self.lead_wins = Counter()
        self.vs_lead = defaultdict(lambda: defaultdict(lambda: [0, 0]))       # sp -> opposing lead -> [games, wins]
        self.how = defaultdict(Counter)                                          # sp -> how it came in -> n
        self.on = defaultdict(Counter)                                           # sp -> foe it switched in on -> n
        self.on_then = defaultdict(lambda: defaultdict(Counter))                 # sp -> foe -> first action
        self.took = defaultdict(Counter)                                         # sp -> foe move it switched into
        self.first = defaultdict(lambda: defaultdict(Counter))                   # sp -> how -> first action
        self.combo = defaultdict(lambda: defaultdict(Counter))                   # sp -> how -> "A, then B"
        self.out_to = defaultdict(Counter)
        self.out_vs = defaultdict(Counter)
        self.out_how = defaultdict(Counter)
        # lead vs not: [games, wins, kos, fainted, turns, stints], and moves used per game
        self.split = defaultdict(lambda: {"lead": [0, 0, 0, 0, 0, 0], "not": [0, 0, 0, 0, 0, 0]})
        self.split_moves = defaultdict(lambda: {"lead": Counter(), "not": Counter()})

    def add(self, g: dict, sides=("p1", "p2")):
        for s in sides:
            o = "p2" if s == "p1" else "p1"
            won = g["winner"] == s
            for sp, d in g["sides"][s].items():
                self.games[sp] += 1
                self.wins[sp] += won
                k = "lead" if d["led"] else "not"
                if d["led"]:
                    self.lead[sp] += 1
                    self.lead_wins[sp] += won
                    v = self.vs_lead[sp][g["leads"][o]]
                    v[0] += 1
                    v[1] += won
                sp_split = self.split[sp][k]
                sp_split[0] += 1
                sp_split[1] += won
                for mv in d["moves"]:
                    self.split_moves[sp][k][mv] += 1
                for st in d["stints"]:
                    sp_split[2] += st["kos"]
                    sp_split[3] += st["out"] == "fainted"
                    sp_split[4] += st["turns"]
                    sp_split[5] += 1
                    h = st["how"]
                    self.how[sp][h] += 1
                    a = st["acts"]
                    f1 = _pretty(a[0]) if a else "game over"
                    self.first[sp][h][f1] += 1
                    if len(a) >= 2:
                        self.combo[sp][h][f"{f1}, then {_pretty(a[1])}"] += 1
                    if h in ("switch", "pass") and st["on"]:
                        self.on[sp][st["on"]] += 1
                        self.on_then[sp][st["on"]][f1] += 1
                        if st["took"]:
                            self.took[sp][st["took"]] += 1
                    self.out_how[sp][st["out"]] += 1
                    if st["out"] in ("switched", "passed") and st["out_to"]:
                        self.out_to[sp][st["out_to"]] += 1
                        if st["out_vs"]:
                            self.out_vs[sp][st["out_vs"]] += 1

    def entry(self, sp: str) -> Optional[dict]:
        g = self.games.get(sp, 0)
        if not g:
            return None

        def share(c: Counter, n=TOP, tot=None):
            tot = tot or sum(c.values()) or 1
            return [[k, round(v / tot, 3), v] for k, v in c.most_common(n)]
        stints = sum(self.how[sp].values()) or 1
        on_rows = []
        for foe, n in self.on[sp].most_common(TOP):
            then = self.on_then[sp][foe]
            on_rows.append([foe, round(n / max(1, sum(self.on[sp].values())), 3), n, share(then, 3)])
        split = {}
        for k in ("lead", "not"):
            gm, w, ko, fa, tu, stn = self.split[sp][k]
            if gm:
                split[k] = {"games": gm, "winrate": round(w / gm, 3), "kos": round(ko / gm, 2), "fainted": round(fa / gm, 3),
                            "turns": round(tu / gm, 1), "stints": round(stn / gm, 2),
                            "moves": [[mv, round(c / gm, 3)] for mv, c in self.split_moves[sp][k].most_common(8)]}
        return {
            "games": g, "winrate": round(self.wins[sp] / g, 3),
            "lead": round(self.lead[sp] / g, 3), "lead_games": self.lead[sp],
            "vs_lead": [[k, round(n / max(1, self.lead[sp]), 3), n, round(w / n, 3)]
                        for k, (n, w) in sorted(self.vs_lead[sp].items(), key=lambda kv: -kv[1][0])[:TOP]],
            "lead_first": share(self.first[sp]["lead"], 8),
            "lead_combo": share(self.combo[sp]["lead"], 6),
            "how": share(self.how[sp], 6, stints),
            "on": on_rows,
            "took": share(self.took[sp], 10),
            "switch_first": share(self.first[sp]["switch"], 8),
            "switch_combo": share(self.combo[sp]["switch"], 6),
            "ko_first": share(self.first[sp]["ko"], 8),
            "out_how": share(self.out_how[sp], 6, stints),
            "out_to": share(self.out_to[sp], 8),
            "out_vs": share(self.out_vs[sp], 8),
            "split": split,
        }
