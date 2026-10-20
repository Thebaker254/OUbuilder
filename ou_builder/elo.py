"""Player ratings: the ADV OU Elo Project's rankings (data/elo/full_rankings.csv, about a year old) plus our own Elo carried forward
through the replays.

full_rankings.csv columns: #, Name (with the title letter S / A / B / C on both sides of it), Rating, Peak, Last Game, Games.
Titles (Elo Project): S = Master Trainer (1300+), A = Elite (1250+), B = Advanced (1200+), C = Ace (1150+); kept 20 games in a row
or 40 in total.

replay_elo() starts every player at their Elo Project rating (or START for a newcomer) and updates it game by game through the replays
in upload order, so players who improved since the sheet was made move up.
"""
from __future__ import annotations

import csv
import os
from typing import Dict, List, Optional

from .ids import to_id

ELO_DIR = os.path.join("data", "elo")
START = 1000.0
TITLES = {"S": "Master", "A": "Elite", "B": "Advanced", "C": "Ace"}


def load_project(root: str = ".") -> Dict[str, dict]:
    """player key -> {name, rating, peak, last, games, title} from the Elo Project sheet."""
    p = os.path.join(root, ELO_DIR, "full_rankings.csv")
    out: Dict[str, dict] = {}
    if not os.path.isfile(p):
        return out
    with open(p, encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.reader(fh))
    for r in rows[1:]:
        if len(r) < 10:
            continue
        name = (r[3] or "").strip()
        try:
            rating = float(r[6])
        except ValueError:
            continue
        if not name:
            continue
        title = (r[2] or "").strip().upper()
        try:
            peak = float(r[7])
        except ValueError:
            peak = rating
        try:
            games = int(r[9])
        except ValueError:
            games = 0
        key = to_id(name)
        if key and key not in out:
            out[key] = {"name": name, "rating": rating, "peak": peak, "last": r[8].strip(), "games": games,
                        "title": title if title in TITLES else ""}
    return out


def expected(a: float, b: float) -> float:
    return 1.0 / (1.0 + 10 ** ((b - a) / 400.0))


def replay_elo(games: List[dict], project: Dict[str, dict]) -> Dict[str, dict]:
    """games: [{"t": time, "p1": key, "p2": key, "winner": "p1"|"p2"}] -> player key -> {rating, start, games, wins}."""
    rate: Dict[str, dict] = {}

    def get(k):
        if k not in rate:
            base = project.get(k, {}).get("rating", START)
            rate[k] = {"rating": base, "start": base, "games": 0, "wins": 0, "known": k in project}
        return rate[k]
    for g in sorted(games, key=lambda g: g.get("t") or 0):
        a, b = get(g["p1"]), get(g["p2"])
        ea = expected(a["rating"], b["rating"])
        sa = 1.0 if g["winner"] == "p1" else 0.0

        def k(x):
            return 20.0 if (x["known"] or x["games"] >= 30) else 40.0      # newcomers move faster at first
        ka, kb = k(a), k(b)
        a["rating"] += ka * (sa - ea)
        b["rating"] += kb * ((1 - sa) - (1 - ea))
        a["games"] += 1
        b["games"] += 1
        a["wins"] += sa
        b["wins"] += 1 - sa
    for v in rate.values():
        v["rating"] = round(v["rating"], 1)
    return rate
