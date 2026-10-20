"""What strong players actually do, counted from replays_pro.

For every replay it records, for the moves that matter for tempo (hazards, setup, status, sleep, Baton Pass, phazing...):
how often they are used, how early in a Pokemon's stay on the field (turn 1 of the stay = the first turn it is out), how many
foe Pokemon were still to come, and how boosted the user already was. It also records which Pokemon each side LEADS with and
whether that side won.

Counting rules:
  - a forfeit is a result like any other (the loser gave up a lost position): it counts
  - "lost due to inactivity" says nothing about play: the whole game is dropped
  - moves called by another move (Sleep Talk, Metronome...) are not a choice, so they are not counted

It feeds two things: pro_usage.txt (a readable table, so the move rules in movelogic.py can be checked against real play) and
the lead-order mutation in liveevo (leads that win more often in strong play are tried more often).
"""
from __future__ import annotations

import glob
import json
import os
import threading
import time
from collections import defaultdict
from typing import Dict, List, Optional, Tuple

from .ids import to_id

TRACKED = {
    "hazard": ("spikes", "rapidspin"),
    "setup": ("swordsdance", "dragondance", "calmmind", "bulkup", "curse", "agility", "amnesia", "bellydrum"),
    "sleep": ("spore", "sleeppowder", "hypnosis", "lovelykiss", "sing", "yawn", "grasswhistle"),
    "status": ("toxic", "thunderwave", "willowisp", "stunspore", "glare", "leechseed"),
    "pass/phaze": ("batonpass", "roar", "whirlwind", "haze", "taunt", "encore"),
    "stall": ("protect", "detect", "substitute", "rest", "wish"),
    "other": ("focuspunch", "explosion", "selfdestruct", "pursuit", "counter", "mirrorcoat"),
}
ALL_TRACKED = {m for v in TRACKED.values() for m in v}
MOVE_FIELDS = 6          # n, sum(stay turn), n on the first turn of a stay, sum(foe mons still to come), sum(user boosts), n boosted
LEAD_PRIOR = 12.0        # pseudo-games at 50% when smoothing a lead's win rate


def _species(detail: str) -> str:
    return to_id(detail.split(",")[0])


class ProUse:
    def __init__(self, path: Optional[str] = None):
        self.path = path
        self.lock = threading.RLock()
        self.moves: Dict[str, List[float]] = defaultdict(lambda: [0.0] * MOVE_FIELDS)
        self.leads: Dict[str, List[int]] = defaultdict(lambda: [0, 0])      # species -> [games led, games won]
        self.mix: Dict[str, float] = defaultdict(float)      # what they chose each turn: attack / switch / hazard / boost ...
        self.games = 0
        self.dropped = 0
        self.seen: set = set()
        self.scanning = False
        if path and os.path.isfile(path):
            try:
                with open(path, encoding="utf-8") as fh:
                    d = json.load(fh)
                for k, v in d.get("moves", {}).items():
                    self.moves[k] = list(v)
                for k, v in d.get("leads", {}).items():
                    self.leads[k] = list(v)
                for k, v in d.get("mix", {}).items():
                    self.mix[k] = v
                self.games, self.dropped = d.get("games", 0), d.get("dropped", 0)
                self.seen = set(d.get("seen", []))
            except (OSError, ValueError):
                pass

    # ------------------------------------------------------------------ reading a game
    def add_log(self, log: str) -> bool:
        """Count one game. Returns False when the game was dropped (inactivity, or nothing usable)."""
        names, active, stay = {}, {}, {"p1": 0, "p2": 0}
        fainted = {"p1": 0, "p2": 0}
        boosts = {"p1": {}, "p2": {}}
        lead = {}
        winner, started, last_move = None, False, {"p1": "", "p2": ""}
        uses: List[Tuple[str, List[float]]] = []
        mix: Dict[str, float] = defaultdict(float)
        forced = {"p1": False, "p2": False}            # a Pokemon fainted this turn: its replacement is not a choice
        for raw in log.splitlines():
            if not raw.startswith("|"):
                continue
            p = raw.split("|")
            if len(p) < 2:
                continue
            tag = p[1]
            if tag == "player" and len(p) > 3 and p[3]:
                names[p[2]] = p[3]
            elif tag in ("switch", "drag") and len(p) > 3:
                side = p[2][:2]
                if side not in ("p1", "p2"):
                    continue
                if started and tag == "switch" and not forced[side]:
                    mix["switch"] += 1
                forced[side] = False
                if side not in lead:
                    lead[side] = _species(p[3])
                active[side] = _species(p[3])
                stay[side] = 0
                if last_move[side] != "batonpass":
                    boosts[side] = {}
                last_move[side] = ""
            elif tag == "turn" and len(p) > 2:
                started = True
                forced = {"p1": False, "p2": False}
                stay["p1"] += 1
                stay["p2"] += 1
            elif tag == "faint" and len(p) > 2:
                side = p[2][:2]
                if side in fainted:
                    forced[side] = True
                    fainted[side] += 1
                    boosts[side] = {}
            elif tag in ("-boost", "-unboost") and len(p) > 4:
                side = p[2][:2]
                if side in boosts:
                    try:
                        d = int(p[4]) * (1 if tag == "-boost" else -1)
                    except ValueError:
                        continue
                    boosts[side][p[3]] = max(-6, min(6, boosts[side].get(p[3], 0) + d))
            elif tag == "-setboost" and len(p) > 4:
                side = p[2][:2]
                if side in boosts:
                    try:
                        boosts[side][p[3]] = int(p[4])
                    except ValueError:
                        pass
            elif tag in ("-clearboost", "-clearnegativeboost") and len(p) > 2:
                side = p[2][:2]
                if side in boosts:
                    boosts[side] = {} if tag == "-clearboost" else {k: v for k, v in boosts[side].items() if v > 0}
            elif tag == "-clearallboost":
                boosts = {"p1": {}, "p2": {}}
            elif tag == "move" and len(p) > 3 and started and "[from]" not in raw:
                side = p[2][:2]
                if side not in ("p1", "p2"):
                    continue
                mid = to_id(p[3])
                last_move[side] = mid
                from .playbook_mine import classify_move
                mix[classify_move(mid)] += 1
                if mid in ALL_TRACKED:
                    foe = "p2" if side == "p1" else "p1"
                    up = sum(max(0, v) for k, v in boosts[side].items() if k in ("atk", "def", "spa", "spd", "spe"))
                    uses.append((mid, [1.0, float(stay[side]), 1.0 if stay[side] <= 1 else 0.0,
                                       float(max(0, 6 - fainted[foe] - 1)), float(up), 1.0 if up > 0 else 0.0]))
            elif tag == "win" and len(p) > 2:
                winner = p[2].strip()
            elif "lost due to inactivity" in raw:
                with self.lock:
                    self.dropped += 1
                return False
        if not started or len(lead) < 2:
            return False
        win_side = next((s for s, n in names.items() if winner and n == winner), None)
        with self.lock:
            self.games += 1
            for k, v in mix.items():
                self.mix[k] += v
            for mid, vals in uses:
                row = self.moves[mid]
                for i, v in enumerate(vals):
                    row[i] += v
            for side, sp in lead.items():
                self.leads[sp][0] += 1
                if win_side == side:
                    self.leads[sp][1] += 1
        return True

    def scan(self, folder: str, progress=None, quiet_secs: float = 5.0) -> int:
        from .playbook_mine import _read
        files = []
        for ext in ("*.html", "*.log", "*.txt", "*.json"):
            files += glob.glob(os.path.join(folder, "**", ext), recursive=True)
        used, now = 0, time.time()
        for i, f in enumerate(sorted(set(files)), 1):
            try:
                st = os.stat(f)
                key = f"{os.path.relpath(f, folder)}:{st.st_size}"
                if key in self.seen or now - st.st_mtime < quiet_secs:
                    continue
                if self.add_log(_read(f)):
                    used += 1
                with self.lock:
                    self.seen.add(key)
            except Exception:
                continue
            if progress and i % 500 == 0:
                progress(f"  pro usage: read {i}/{len(files)} replay files")
        return used

    def scan_async(self, folders: List[str], done=None):
        if self.scanning:
            return
        self.scanning = True

        def run():
            try:
                for folder in folders:
                    if os.path.isdir(folder):
                        self.scan(folder)
                self.save()
            finally:
                self.scanning = False
                if done:
                    done()
        threading.Thread(target=run, daemon=True).start()

    # ------------------------------------------------------------------ asking it
    def lead_weight(self, species: str) -> float:
        """0.5..1.5: how much more (or less) often to try this Pokemon in the lead slot, from strong players' results with it there.
        1.0 when nothing is known."""
        with self.lock:
            g, w = self.leads.get(to_id(species), [0, 0])
        if g <= 0:
            return 1.0
        rate = (w + LEAD_PRIOR * 0.5) / (g + LEAD_PRIOR)
        return max(0.5, min(1.5, 1.0 + (rate - 0.5) * 4.0))

    def mix_shares(self, min_games: int = 30) -> Dict[str, float]:
        """Share of each kind of choice (attack, switch, boost...) among strong players' turns; {} until enough games are read."""
        with self.lock:
            tot = sum(self.mix.values())
            if self.games < min_games or tot <= 0:
                return {}
            return {k: v / tot for k, v in self.mix.items()}

    def first_turn_share(self, mid: str) -> Optional[float]:
        with self.lock:
            r = self.moves.get(mid)
        return None if not r or r[0] < 20 else r[2] / r[0]

    def save(self):
        if not self.path:
            return
        try:
            os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
            tmp = self.path + ".tmp"
            with self.lock:
                d = {"games": self.games, "dropped": self.dropped, "seen": sorted(self.seen),
                     "mix": dict(self.mix), "moves": {k: v for k, v in self.moves.items()}, "leads": {k: v for k, v in self.leads.items()}}
                with open(tmp, "w", encoding="utf-8") as fh:
                    json.dump(d, fh)
            os.replace(tmp, self.path)
        except OSError:
            pass

    def report(self, min_lead_games: int = 15) -> str:
        with self.lock:
            moves = {k: list(v) for k, v in self.moves.items()}
            leads = {k: list(v) for k, v in self.leads.items()}
            games, dropped = self.games, self.dropped
        tot = sum(self.mix.values()) or 1.0
        out = [f"What strong players do (from {games} replays; {dropped} dropped for inactivity; forfeits counted).",
               "",
               "Their choices each turn: " + ", ".join(f"{k} {100 * v / tot:.0f}%" for k, v in sorted(self.mix.items(), key=lambda kv: -kv[1])),
               "",
               "Per move: uses | share used on the first turn a Pokemon is out | avg turn of its stay | avg foe Pokemon still to come |",
               "share already boosted. Compare with the rules in movelogic.py (Spikes early, sleep early, setup when safe).", ""]
        for group, mids in TRACKED.items():
            rows = []
            for m in mids:
                r = moves.get(m)
                if not r or r[0] < 5:
                    continue
                n = r[0]
                rows.append(f"  {m:<12} {int(n):>6} | first turn {100 * r[2] / n:4.0f}% | stay turn {r[1] / n:4.1f} | "
                            f"foes to come {r[3] / n:3.1f} | boosted {100 * r[5] / n:3.0f}%")
            if rows:
                out.append(f"[{group}]")
                out.extend(rows)
                out.append("")
        led = sorted(((sp, g, w) for sp, (g, w) in leads.items() if g >= min_lead_games), key=lambda t: -t[1])
        if led:
            out.append(f"Leads (at least {min_lead_games} games): games | win rate | weight used for lead-order tries")
            for sp, g, w in led[:40]:
                out.append(f"  {sp:<14} {g:>5} | {100 * w / g:4.1f}% | x{self.lead_weight(sp):.2f}")
        return "\n".join(out)


ACTIVE: Optional[ProUse] = None


def activate(out_dir: str) -> ProUse:
    """The miner for this run; mixgov reads the strong-player mix from it."""
    global ACTIVE
    ACTIVE = ProUse(os.path.join(out_dir, "pro_usage.json"))
    return ACTIVE
