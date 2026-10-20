"""Learned foe model: what do opponents actually DO, per Pokemon and per health level?

predict.py guesses the foe's next play by scoring its options with our own heuristic. That guess ignores habits: some Pokemon
nearly always attack, others switch out a lot, some boost the moment it is safe. This module counts those habits from saved replays
(both players' turns, via playbook_mine.mine_log) and nudges the guess toward them.

What is counted: for the Pokemon that acted (species, its health band) which kind of play it made: switch / attack / boost /
recover / status / hazard / phaze / protect. Estimates are smoothed from general to specific so thin data cannot mislead:

    P(kind | health band)  ->  P(kind | species)  ->  P(kind | species, health band)

each level starts from the one above it and only moves away as real counts come in. Then the heuristic guess keeps its shape inside
each kind of play (which attack, which switch-in) but the TOTAL weight of each kind is moved toward the learned habit by
lam = n / (n + 60), never more than MAX_LAM, so our own damage reasoning always keeps a say.

Replays from your pro/human folder (replays_pro) count at HALF weight next to the bots' own games, so the bots' own habits
dominate but human play still informs it. Counts are saved to <out_dir>/foe_model.json and every replay file is read once only.
"""
from __future__ import annotations

import glob
import json
import os
import threading
import time
from collections import defaultdict
from typing import Dict, List, Optional, Tuple

from . import humans
from .ids import to_id

CATS = ("switch", "attack", "boost", "recover", "status", "hazard", "phaze", "protect")
K_LEVEL = 15.0           # smoothing strength between levels
K_MIX = 60.0             # lam = n / (n + K_MIX)
MAX_LAM = 0.7
PRO_WEIGHT = 0.5         # the old value; the live weight for strong-player replays is humans.WEIGHT (see pro_weight())


def pro_weight() -> float:
    return humans.WEIGHT


def hp_band(frac: float) -> str:
    return "high" if frac > 0.7 else "mid" if frac >= 0.35 else "low"


class _Sink:
    """Looks like a playbook_mine.Tally to mine_log, but only feeds the model."""
    def __init__(self, model: "FoeModel", weight: float, boost_humans: bool = False, humans_only: bool = False):
        self.model, self.weight, self.boost, self.humans_only = model, weight, boost_humans, humans_only
        self.actor = ""
        self.games = 0
        self.forced = 0
        self.decisions = 0

    def add(self, mine, foe, cat, detail, hp, won, first_turn_in, lead, foe_hp=None, my_bench=None, foe_bench=None):
        if self.humans_only and not humans.is_human(self.actor):
            return
        self.decisions += 1
        w = self.weight * (humans.factor(self.actor) if self.boost else 1.0)
        self.model.add(mine, cat, hp / 100.0, w)


class FoeModel:
    def __init__(self, path: Optional[str] = None):
        self.path = path
        self.lock = threading.RLock()
        self.c_sh: Dict[str, Dict[str, float]] = defaultdict(lambda: defaultdict(float))     # "species|band" -> kind -> weight
        self.c_s: Dict[str, Dict[str, float]] = defaultdict(lambda: defaultdict(float))
        self.c_h: Dict[str, Dict[str, float]] = defaultdict(lambda: defaultdict(float))
        self.seen: set = set()
        self.decisions = 0
        self.pro_applied = PRO_WEIGHT          # the weight the strong-player replays already read were counted at
        self.scanning = False
        if path and os.path.isfile(path):
            try:
                d = json.load(open(path, encoding="utf-8"))
                for name, tbl in (("c_sh", self.c_sh), ("c_s", self.c_s), ("c_h", self.c_h)):
                    for k, v in d.get(name, {}).items():
                        tbl[k].update(v)
                self.seen = set(d.get("seen", []))
                self.decisions = int(d.get("decisions", 0))
                self.pro_applied = float(d.get("pro_applied", PRO_WEIGHT))
            except (OSError, ValueError):
                pass

    # ------------------------------------------------------------------ learning
    def add(self, species: str, cat: str, hp_frac: float, weight: float = 1.0):
        sp, band = to_id(species), hp_band(hp_frac)
        with self.lock:
            self.c_sh[f"{sp}|{band}"][cat] += weight
            self.c_s[sp][cat] += weight
            self.c_h[band][cat] += weight
            self.decisions += 1

    def scan(self, folder: str, weight: float = 1.0, progress=None, quiet_secs: float = 5.0, boost_humans: bool = False, topup: float = 0.0, humans_only: bool = False) -> int:
        """Read every replay in `folder` that has not been read before. Returns the number of new replays used.
        topup > 0: replays already read are read once more and counted at weight `topup` (used when the weight of a folder was raised)."""
        from .playbook_mine import _read, mine_log
        files = []
        for ext in ("*.html", "*.log", "*.txt", "*.json"):
            files += glob.glob(os.path.join(folder, "**", ext), recursive=True)
        used, now = 0, time.time()
        for i, f in enumerate(sorted(set(files)), 1):
            try:
                st = os.stat(f)
                key = f"{os.path.relpath(f, folder)}:{st.st_size}"
                if now - st.st_mtime < quiet_secs:
                    continue
                again = key in self.seen
                if again and topup <= 0:
                    continue
                if humans_only and not humans.replay_has_human(f):          # a game between bots: nothing to learn about people
                    with self.lock:
                        self.seen.add(key)
                    continue
                sink = _Sink(self, topup if again else weight, boost_humans, humans_only)
                mine_log(_read(f), sink)
                used += 1 if (sink.decisions and not again) else 0
                with self.lock:
                    self.seen.add(key)
            except Exception:
                continue
            if progress and i % 500 == 0:
                progress(f"  foe model: read {i}/{len(files)} replay files")
        return used

    def scan_async(self, folders: List[Tuple[str, float]], done=None):
        """Scan in a background thread so a big replay archive never delays the games."""
        if self.scanning:
            return
        self.scanning = True

        def run():
            try:
                for item in folders:                       # (folder, weight) or (folder, weight, weight_humans_higher)
                    folder, w = item[0], item[1]
                    if os.path.isdir(folder):
                        self.scan(folder, w, boost_humans=len(item) > 2 and bool(item[2]))
                self.save()
            finally:
                self.scanning = False
                if done:
                    done()
        threading.Thread(target=run, daemon=True).start()

    # ------------------------------------------------------------------ asking it
    def _level(self, counts, prior: Dict[str, float], k: float = K_LEVEL) -> Tuple[Dict[str, float], float]:
        n = sum(counts.values()) if counts else 0.0
        return {c: ((counts.get(c, 0.0) if counts else 0.0) + k * prior[c]) / (n + k) for c in CATS}, n

    def probs(self, species: str, hp_frac: float) -> Tuple[Dict[str, float], float]:
        """(P(kind), number of decisions behind the species-level estimate). ({}, 0) when nothing is known."""
        sp, band = to_id(species), hp_band(hp_frac)
        with self.lock:
            tot = sum(sum(v.values()) for v in self.c_h.values())
            if tot <= 0:
                return {}, 0.0
            flat = {c: 1.0 / len(CATS) for c in CATS}
            base, _ = self._level(self.c_h.get(band), self._level(
                {c: sum(v.get(c, 0.0) for v in self.c_h.values()) for c in CATS}, flat)[0])
            p_sp, n_sp = self._level(self.c_s.get(sp), base)
            p_sh, _ = self._level(self.c_sh.get(f"{sp}|{band}"), p_sp)
            return p_sh, n_sp

    def reweight(self, dist, species: str, hp_frac: float):
        """dist: [(Action, prob)] from predict.foe_distribution. Returns a new list with the kinds' total weights nudged toward habit."""
        from .playbook_mine import classify_move
        p, n = self.probs(species, hp_frac)
        if not p or not dist:
            return dist
        lam = min(MAX_LAM, n / (n + K_MIX))
        if lam <= 0.01:
            return dist
        cats = [("switch" if a.kind == "switch" else classify_move(to_id(a.name))) for a, _ in dist]
        mass: Dict[str, float] = defaultdict(float)
        for c, (_, pr) in zip(cats, dist):
            mass[c] += pr
        z = sum(p.get(c, 0.0) for c in mass) or 1.0
        factor = {c: ((1 - lam) * m + lam * p.get(c, 0.0) / z) / m for c, m in mass.items() if m > 0}
        out = [(a, pr * factor.get(c, 1.0)) for c, (a, pr) in zip(cats, dist)]
        s = sum(pr for _, pr in out) or 1.0
        return [(a, pr / s) for a, pr in out]

    # ------------------------------------------------------------------ saving
    def save(self):
        if not self.path:
            return
        try:
            os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
            tmp = self.path + ".tmp"
            with self.lock:
                d = {"decisions": self.decisions, "seen": sorted(self.seen), "pro_applied": self.pro_applied,
                     "c_sh": {k: dict(v) for k, v in self.c_sh.items()},
                     "c_s": {k: dict(v) for k, v in self.c_s.items()},
                     "c_h": {k: dict(v) for k, v in self.c_h.items()}}
                with open(tmp, "w", encoding="utf-8") as fh:
                    json.dump(d, fh)
            os.replace(tmp, self.path)
        except OSError:
            pass

    def report(self, top: int = 40, min_n: float = 30.0) -> str:
        rows = []
        with self.lock:
            for sp, c in self.c_s.items():
                n = sum(c.values())
                if n >= min_n:
                    rows.append((n, sp, c))
        rows.sort(reverse=True)
        out = [f"# What opponents do, learned from {self.decisions:.0f} decisions ({len(self.seen)} replay files)", ""]
        for n, sp, c in rows[:top]:
            mix = "  ".join(f"{k} {100 * c[k] / n:.0f}%" for k in CATS if c.get(k, 0) / n >= 0.02)
            out.append(f"{sp:<14} n={n:<6.0f} {mix}")
        return "\n".join(out) + "\n"


ACTIVE: Optional[FoeModel] = None


def activate(path: Optional[str]) -> FoeModel:
    global ACTIVE
    ACTIVE = FoeModel(path)
    return ACTIVE


def deactivate():
    global ACTIVE
    if ACTIVE is not None:
        ACTIVE.save()
    ACTIVE = None


def adjust(dist, species: str, hp_frac: float):
    m = ACTIVE
    if m is None:
        return dist
    try:
        return m.reweight(dist, species, hp_frac)
    except Exception:
        return dist
