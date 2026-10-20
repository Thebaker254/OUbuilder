"""Smogon-style usage statistics for the games on YOUR local server (or any replays you drop into
runs/replays/<folder>/). Writes a usage table, a moveset report and a chaos-style JSON that the rest of the
tools can load with --stats-file.

What it can and cannot know: replays only show what happened in battle. A Pokemon that never came out is invisible,
unused moves/items stay unknown, EV spreads are not recoverable, and a few dozen games make every percentage noisy."""
from __future__ import annotations

import datetime
import glob
import json
import os
from collections import Counter, defaultdict

from .replay import parse_replay


class Stats:
    def __init__(self):
        self.battles = 0
        self.teams = 0
        self.raw = Counter()
        self.wins = Counter()
        self.moves = defaultdict(Counter)
        self.items = defaultdict(Counter)
        self.abilities = defaultdict(Counter)
        self.mates = defaultdict(Counter)
        self.leads = Counter()
        self.sources = 0

    def add_side(self, mons: dict, won: bool, lead: str = ""):
        names = list(mons)
        if not names:
            return
        self.teams += 1
        if lead:
            self.leads[lead] += 1
        for sp, m in mons.items():
            self.raw[sp] += 1
            self.wins[sp] += 1 if won else 0
            for mv in m.get("moves", {}):
                self.moves[sp][mv] += 1
            for it in m.get("items", [])[:1]:
                self.items[sp][it] += 1
            for ab in m.get("abilities", [])[:1]:
                if ab:
                    self.abilities[sp][ab] += 1
            for other in names:
                if other != sp:
                    self.mates[sp][other] += 1

    def usage(self, sp: str) -> float:
        return self.raw[sp] / self.teams if self.teams else 0.0


def collect(replays_dir: str = "runs/replays") -> Stats:
    st = Stats()
    seen = set()
    for f in sorted(glob.glob(os.path.join(replays_dir, "**", "*.html"), recursive=True)):
        tag = os.path.basename(f).split(" - ", 1)[-1]
        if tag in seen:                              # both bots save the same battle; count it once
            continue
        try:
            r = parse_replay(open(f, encoding="utf-8").read(), "")
        except Exception:
            continue
        if not r.get("us") or not r.get("them") or not (r["our_mons"] or r["their_mons"]):
            continue
        seen.add(tag)
        st.battles += 1
        w = (r.get("winner") or "").lower()
        leads = r.get("leads", {})
        st.add_side(r["our_mons"], bool(w) and r["us"].lower() == w, leads.get(r["us"], ""))
        st.add_side(r["their_mons"], bool(w) and r["them"].lower() == w, leads.get(r["them"], ""))
    st.sources = len(seen)
    return st


def usage_text(st: Stats, fmt: str = "gen3ou-local") -> str:
    out = [f" Total battles: {st.battles}", f" Teams counted: {st.teams}",
           " (Usage % = share of teams that brought the Pokemon out. Win % = share of those teams that won.)", "",
           " + ---- + ------------------ + --------- + ------ + ------- +",
           " | Rank | Pokemon            | Usage %   | Raw    | Win %   |",
           " + ---- + ------------------ + --------- + ------ + ------- +"]
    for i, (sp, n) in enumerate(st.raw.most_common(), 1):
        out.append(f" | {i:<4} | {sp:<18} | {100 * st.usage(sp):>8.5f}% | {n:<6} | {100 * st.wins[sp] / n:>6.2f}% |")
    out.append(" + ---- + ------------------ + --------- + ------ + ------- +")
    return "\n".join(out) + "\n"


def _block(title: str, rows, width: int = 40) -> list:
    lines = [f" | {title:<{width}} |"]
    for name, pct in rows:
        text = name if pct is None else f"{name} {pct:.3f}%"
        lines.append(f" | {text:<{width}} |")
    lines.append(f" +{'-' * (width + 2)}+")
    return lines


def moveset_text(st: Stats, min_count: int = 1, width: int = 40) -> str:
    bar = f" +{'-' * (width + 2)}+"
    out = []
    for sp, n in st.raw.most_common():
        if n < min_count:
            continue
        pct = lambda c: 100.0 * c / n
        out += [bar, f" | {sp:<{width}} |", bar, f" | {'Raw count: ' + str(n):<{width}} |",
                f" | {'Win rate: ' + format(100 * st.wins[sp] / n, '.2f') + '%':<{width}} |", bar]
        out += _block("Abilities", [(k, pct(v)) for k, v in st.abilities[sp].most_common(5)]
                      or [("(never revealed)", None)], width)
        out += _block("Items", [(k, pct(v)) for k, v in st.items[sp].most_common(5)]
                      or [("(never revealed)", None)], width)
        out += _block("Moves", [(k, pct(v)) for k, v in st.moves[sp].most_common(12)]
                      or [("(none seen)", None)], width)
        out += _block("Teammates", [(k, pct(v)) for k, v in st.mates[sp].most_common(8)], width)
        out += _block("Spreads", [("Not recoverable from replays", None)], width)
        out.append("")
    return "\n".join(out) + "\n"


def chaos_json(st: Stats) -> dict:
    data = {}
    for sp, n in st.raw.items():
        data[sp] = {"Raw count": n, "usage": st.usage(sp),
                    "Abilities": dict(st.abilities[sp]), "Items": dict(st.items[sp]), "Spreads": {},
                    "Moves": dict(st.moves[sp]), "Teammates": dict(st.mates[sp]), "Checks and Counters": {}}
    return {"info": {"metagame": "gen3ou-local", "cutoff": 0, "number of battles": st.battles}, "data": data}


def write_all(st: Stats, out_dir: str = "runs/stats", min_count: int = 1) -> list:
    os.makedirs(out_dir, exist_ok=True)
    stamp = datetime.date.today().strftime("%Y-%m-%d")
    paths = []
    for name, text in ((f"gen3ou-local-{stamp}.txt", usage_text(st)),
                       (f"gen3ou-local-{stamp}-moveset.txt", moveset_text(st, min_count)),
                       (f"gen3ou-local-{stamp}-chaos.json", json.dumps(chaos_json(st), indent=1))):
        p = os.path.join(out_dir, name)
        open(p, "w", encoding="utf-8").write(text)
        paths.append(p)
    return paths
