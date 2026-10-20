"""Learned playbook: a light statistical layer that lets the evolve runs tune what the bots do against each Pokemon.

After every game the arena hands over the bot's decision trace and the result. For each decision we know which Pokemon the foe had
out (`foe`), how healthy ours was (`hp bucket`) and what kind of action we took (switch / attack / boost / recover / status /
hazard / phaze / protect). Each game counts once per (foe, hp bucket, action kind). Then:

    edge = win rate when this kind of action was taken  -  win rate of the OTHER actions in the same spot

The comparison is always against other choices in the same spot (same foe, same health bucket), so "we only switch when we are in
trouble" does not make switching look bad by itself. A kind of action gets a bonus (or penalty) added to its score only when the
edge is both big enough and statistically convincing (about two standard errors, at least MIN_N games on each side). Bonuses are
capped at MAX_BONUS (hand-written playbook rules are 0.25-0.30), so this nudges close calls and never overrules a clear KO.

Everything is plain counting, saved in <out_dir>/learned_playbook.json (so it keeps growing across restarts) and written out as
readable playbook lines in <out_dir>/learned_playbook.txt, which you can read and copy into examples/playbook.txt if you agree.
It is a heuristic with noisy data: it will find real patterns slowly and a few fake ones; the thresholds are there to keep fakes rare.
"""
from __future__ import annotations

import glob
import json
import math
import os
import threading
import time
from typing import Dict, Optional

from .ids import to_id

MIN_N = 40               # games needed with the action, and games needed with the other actions, in the same spot
Z_NEEDED = 2.0           # edge must be this many standard errors away from zero
MAX_BONUS = 0.20
SCALE = 1.5              # bonus = edge * SCALE, then capped
REFRESH_EVERY = 25       # recompute bonuses / save every this many games
BUCKETS = (("high", 0.6), ("mid", 0.3), ("low", 0.0))


def hp_bucket(hp: float) -> str:
    for name, lo in BUCKETS:
        if hp > lo:
            return name
    return "low"


def action_kind(kind: str, name: str) -> str:
    if kind == "switch":
        return "switch"
    from .playbook_mine import classify_move
    return classify_move(to_id(name))


class LearnBook:
    def __init__(self, path: Optional[str] = None, update: bool = True):
        self.path, self.update = path, update
        self.lock = threading.RLock()
        self.cells: Dict[str, list] = {}          # "foe|bucket|kind" -> [games, score]
        self.games = 0
        self._since = 0
        self.bonus: Dict[tuple, float] = {}
        self.evidence: Dict[tuple, tuple] = {}    # key -> (edge, n_kind, n_other)
        self.seeded: set = set()                  # replay files already counted (see seed_from_replays)
        self.seeded_games = 0
        self.pro_weight = 1.0                     # the weight the seeded strong-player games were counted at (old files: 1)
        self.seeding = False
        if path and os.path.isfile(path):
            try:
                d = json.load(open(path, encoding="utf-8"))
                self.cells, self.games = d.get("cells", {}), int(d.get("games", 0))
                self.seeded, self.seeded_games = set(d.get("seeded", [])), int(d.get("seeded_games", 0))
                self.pro_weight = float(d.get("pro_weight", 1.0))
            except (OSError, ValueError):
                pass
        self.recompute()

    # ------------------------------------------------------------------ learning
    def record(self, trace, score: float, weight: float = 1.0):
        """One finished game. score: 1 win, 0.5 draw, 0 loss. Each (foe, bucket, kind) counts once per game."""
        seen = set()
        for t in trace or []:
            if t.get("kind") not in ("move", "switch"):
                continue
            key = (to_id(t.get("foe", "")), hp_bucket(float(t.get("me_hp", 1.0))), action_kind(t["kind"], t.get("name", "")))
            if key[0]:
                seen.add(key)
        with self.lock:
            for foe, b, k in seen:
                c = self.cells.setdefault(f"{foe}|{b}|{k}", [0, 0.0, 0])
                while len(c) < 3:
                    c.append(c[0])                           # older files: the third number (real games, not weighted) starts as the count
                c[0] += weight
                c[1] += float(score) * weight
                c[2] += 1
            self.games += 1
            self._since += 1
            if self._since >= REFRESH_EVERY:
                self._since = 0
                self.recompute()
                self.save()

    def recompute(self):
        spots: Dict[tuple, Dict[str, list]] = {}
        for k, v in self.cells.items():
            foe, b, kind = k.split("|")
            spots.setdefault((foe, b), {})[kind] = [v[0], v[1], v[2] if len(v) > 2 else v[0]]
        bonus, ev = {}, {}
        for (foe, b), kinds in spots.items():
            tot_n = sum(v[0] for v in kinds.values())
            tot_s = sum(v[1] for v in kinds.values())
            tot_r = sum(v[2] for v in kinds.values())
            for kind, (n, s, raw) in kinds.items():
                on, os_, oraw = tot_n - n, tot_s - s, tot_r - raw
                # Heavy games (against people) pull the average, but how SURE we are depends on how many real games there were.
                if raw < MIN_N or oraw < MIN_N or n <= 0 or on <= 0:
                    continue
                edge = s / n - os_ / on
                se = math.sqrt(0.25 / raw + 0.25 / oraw)
                if abs(edge) / se < Z_NEEDED:
                    continue
                bonus[(foe, b, kind)] = max(-MAX_BONUS, min(MAX_BONUS, edge * SCALE))
                ev[(foe, b, kind)] = (edge, raw, oraw)
        with self.lock:
            self.bonus, self.evidence = bonus, ev

    # ------------------------------------------------------------------ starting table from strong players' replays
    def seed_from_replays(self, folder: str, quiet_secs: float = 5.0) -> int:
        """Count the choices made in downloaded replays (both players) with who won, once per game. Use this for games from OTHER
        players only (replays_pro): the bots' own games are already counted live, and would be counted twice. Returns games used."""
        from .playbook_mine import _read, mine_log

        class Sink:
            games = forced = decisions = 0

            def __init__(self):
                self.cells, self.seen_game, self.cur = {}, set(), -1

            def add(self_, mine, foe, cat, detail, hp, won, first_turn_in, lead, foe_hp=None, my_bench=None, foe_bench=None):
                if self_.cur != self_.games:                   # a new game: each (foe, health, kind) counts once per game
                    self_.cur, self_.seen_game = self_.games, set()
                key = (to_id(foe), hp_bucket(hp / 100.0), cat, bool(won))
                if key in self_.seen_game:
                    return
                self_.seen_game.add(key)
                c = self_.cells.setdefault(f"{key[0]}|{key[1]}|{key[2]}", [0, 0.0])
                c[0] += 1
                c[1] += 1.0 if won else 0.0

        from . import humans
        w = humans.WEIGHT                                  # strong players' games are worth as much as any game against a person
        delta = w - self.pro_weight if w - self.pro_weight > 0.001 else 0.0    # the weight was raised: add the difference to games already counted
        files = []
        for ext in ("*.html", "*.log", "*.txt", "*.json"):
            files += glob.glob(os.path.join(folder, "**", ext), recursive=True)
        used, now = 0, time.time()
        for f in sorted(set(files)):
            try:
                st = os.stat(f)
                key = f"{os.path.relpath(f, folder)}:{st.st_size}"
                again = key in self.seeded
                if now - st.st_mtime < quiet_secs or (again and not delta):
                    continue
                sink = Sink()
                mine_log(_read(f), sink)
                with self.lock:
                    for k, (n, sc) in sink.cells.items():
                        c = self.cells.setdefault(k, [0, 0.0, 0])
                        while len(c) < 3:
                            c.append(c[0])
                        f_ = delta if again else w
                        c[0] += n * f_
                        c[1] += sc * f_
                        if not again:
                            c[2] += n
                    self.seeded.add(key)
                    if sink.cells and not again:
                        self.seeded_games += 1
                        used += 1
            except Exception:
                continue
        self.pro_weight = w
        if used or delta:
            self.recompute()
            self.save()
        return used

    def seed_async(self, folder: str):
        if self.seeding:
            return
        self.seeding = True

        def run():
            try:
                self.seed_from_replays(folder)
            finally:
                self.seeding = False
        threading.Thread(target=run, daemon=True).start()

    # ------------------------------------------------------------------ using it
    def bonus_for(self, foe_species: str, my_hp: float, kind: str, name: str) -> float:
        if not self.bonus:
            return 0.0
        return self.bonus.get((to_id(foe_species), hp_bucket(my_hp), action_kind(kind, name)), 0.0)

    # ------------------------------------------------------------------ saving / reading
    def save(self):
        if not self.path or not self.update:
            return
        try:
            os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
            tmp = self.path + ".tmp"
            with self.lock:
                with open(tmp, "w", encoding="utf-8") as fh:
                    json.dump({"games": self.games, "cells": self.cells, "seeded": sorted(self.seeded),
                               "seeded_games": self.seeded_games, "pro_weight": self.pro_weight}, fh)
            os.replace(tmp, self.path)
            with open(os.path.splitext(self.path)[0] + ".txt", "w", encoding="utf-8") as fh:
                fh.write(self.report())
        except OSError:
            pass

    def report(self) -> str:
        """The findings as playbook-style lines (read-only: nothing here is copied into your playbook automatically)."""
        rows = sorted(self.evidence.items(), key=lambda kv: -abs(kv[1][0]))
        out = [f"# Learned from {self.games} games played here + {self.seeded_games} strong-player replays. Each line: what did better (+) or worse (-) than the OTHER choices in that spot.",
               "# Bonuses are already applied live to the bots while evolve runs. To make one permanent, copy it into examples/playbook.txt.",
               "# 'hp' is OUR active Pokemon's health: high above 60%, mid 30-60%, low under 30%.", ""]
        for (foe, b, kind), (edge, n, on) in rows[:200]:
            bonus = self.bonus[(foe, b, kind)]
            verb = {"switch": "prefer switch", "attack": "prefer attack", "boost": "prefer boost", "recover": "prefer recover",
                    "status": "prefer status", "hazard": "prefer hazard", "phaze": "prefer phaze", "protect": "prefer protect"}.get(kind)
            hp = {"high": "my hp above 60", "mid": "my hp below 60", "low": "my hp below 30"}[b]
            line = f"vs {foe}: {verb} if {hp}" if bonus > 0 else f"# vs {foe}: AVOID {kind} when {hp}"
            if bonus > 0:
                line += f"   # +{bonus:.2f}"
            out.append(f"{line}   # edge {edge * 100:+.1f} pts over {n} games vs {on} for the other choices")
        return "\n".join(out) + "\n"


ACTIVE: Optional[LearnBook] = None


def activate(path: Optional[str], update: bool = True) -> LearnBook:
    global ACTIVE
    ACTIVE = LearnBook(path, update)
    return ACTIVE


def deactivate():
    global ACTIVE
    if ACTIVE is not None:
        ACTIVE.save()
    ACTIVE = None


def learned_bonus(foe_species: str, ctx, kind: str, name: str) -> float:
    lb = ACTIVE
    if lb is None or ctx is None:
        return 0.0
    try:
        return lb.bonus_for(foe_species, float(ctx.my_hp), kind, name)
    except Exception:
        return 0.0
