"""ADV OU Viability Rankings (VR): what qualifying tournament players expect to face, round by round.

data/vr/ADV Viability Rankings - R<n>.csv, one file per voting round (R14 = this year, R13 = last year, ...). Each row is a Pokemon,
each voter column the rank that voter gave it (blank = that voter did not rank it at all: players only rank what they consider
relevant at a high level, so a blank is information too). Columns after the voters ("diff rank", "diff avg", ...) are ignored.

For every round and Pokemon this module keeps:
  avg        the average rank among the voters who ranked it
  votes      how many voters ranked it, and share = votes / all voters in that round
  relevance  share x (1 - (avg - 1) / 60), clipped to 0..1: ranked by everyone near the top -> 1.0 (Tyranitar); ranked 39th by one
             voter out of 48 -> about 0.01 (an outlier, not a consensus). This is what the rest of the program uses.
  rank       position by relevance in that round (1 = most relevant)
current_relevance() blends the latest rounds (R14 x 1.0, R13 x 0.5, R12 x 0.25) so one odd round does not swing things.

Used by: the Viability lab (candidates the players already call "relevant but not top", their VR rank next to the lab's verdict) and
the VR report (python -m ou_builder vr, or the Results tab).
"""
from __future__ import annotations

import csv
import glob
import os
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from .ids import to_id

VR_DIR = os.path.join("data", "vr")
RECENT_WEIGHTS = (1.0, 0.5, 0.25)          # newest round first
STOP_COLS = {"diff rank", "diff avg", ""}


@dataclass
class Entry:
    name: str
    avg: float
    votes: int
    share: float
    relevance: float
    rank: int = 0
    ranks: List[int] = field(default_factory=list)
    by_voter: Dict[str, int] = field(default_factory=dict)
    outlier: float = 0.0          # share of its votes far from the median vote (|rank - median| > max(5, half the median))


@dataclass
class Round:
    n: int
    voters: List[str]
    entries: Dict[str, Entry]                    # species id -> entry

    def ranked(self) -> List[Entry]:
        return sorted(self.entries.values(), key=lambda e: e.rank)


def relevance(avg: float, share: float) -> float:
    return max(0.0, min(1.0, share * (1.0 - (avg - 1.0) / 60.0)))


def parse_round(path: str, n: int) -> Optional[Round]:
    with open(path, encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.reader(fh))
    if not rows:
        return None
    head = [h.strip() for h in rows[0]]
    try:
        start = head.index("Average") + 1
    except ValueError:
        return None
    end = start
    while end < len(head) and head[end].lower() not in STOP_COLS:
        end += 1
    voters = head[start:end]
    total = max(1, len(voters))
    entries: Dict[str, Entry] = {}
    for r in rows[1:]:
        if not r or not r[0].strip():
            continue
        name = r[0].strip()
        ranks, byv = [], {}
        for v, x in zip(voters, r[start:end]):
            x = x.strip()
            if re.fullmatch(r"\d+(\.\d+)?", x):
                ranks.append(int(float(x)))
                byv[v] = int(float(x))
        if not ranks:
            continue
        avg = sum(ranks) / len(ranks)
        share = len(ranks) / total
        srt = sorted(ranks)
        med = srt[len(srt) // 2] if len(srt) % 2 else (srt[len(srt) // 2 - 1] + srt[len(srt) // 2]) / 2
        far = sum(1 for x in ranks if abs(x - med) > max(5.0, med / 2)) / len(ranks)
        entries[to_id(name)] = Entry(name, round(avg, 2), len(ranks), round(share, 3), round(relevance(avg, share), 4), 0, ranks,
                                     byv, round(far, 3))
    for k, e in enumerate(sorted(entries.values(), key=lambda e: (-e.relevance, e.avg)), start=1):
        e.rank = k
    return Round(n, voters, entries)


def load(root: str = ".") -> List[Round]:
    """Every round found, oldest first."""
    out = []
    for f in glob.glob(os.path.join(root, VR_DIR, "*.csv")):
        m = re.search(r"R(\d+)\.csv$", os.path.basename(f))
        if not m:
            continue
        r = parse_round(f, int(m.group(1)))
        if r is not None:
            out.append(r)
    out.sort(key=lambda r: r.n)
    return out


def current_relevance(rounds: List[Round]) -> Dict[str, float]:
    """species id -> blended relevance of the latest rounds (0..1)."""
    if not rounds:
        return {}
    recent = rounds[::-1][:len(RECENT_WEIGHTS)]
    tot = sum(RECENT_WEIGHTS[:len(recent)])
    out: Dict[str, float] = {}
    for w, r in zip(RECENT_WEIGHTS, recent):
        for sid, e in r.entries.items():
            out[sid] = out.get(sid, 0.0) + w * e.relevance / tot
    return out


def current_rank(rounds: List[Round]) -> Dict[str, int]:
    rel = current_relevance(rounds)
    return {sid: k for k, sid in enumerate(sorted(rel, key=lambda s: -rel[s]), start=1)}


_CACHE: Dict[str, tuple] = {}


def cached(root: str = ".") -> List[Round]:
    """load(), re-read only when a file in data/vr changes."""
    files = sorted(glob.glob(os.path.join(root, VR_DIR, "*.csv")))
    key = tuple((f, os.path.getmtime(f)) for f in files)
    c = _CACHE.get(root)
    if c is None or c[0] != key:
        c = (key, load(root))
        _CACHE[root] = c
    return c[1]


def name_of(rounds: List[Round], sid: str) -> str:
    for r in rounds[::-1]:
        if sid in r.entries:
            return r.entries[sid].name
    return sid


def explorer_data(rounds: List[Round]) -> dict:
    """Everything the VR tab shows, as plain JSON: rounds (number, voters) and per Pokemon the numbers of every round it appears in."""
    cur = current_relevance(rounds)
    crank = current_rank(rounds)
    mons = {}
    for r in rounds:
        for sid, e in r.entries.items():
            m = mons.setdefault(sid, {"id": sid, "name": e.name, "rounds": {}})
            m["name"] = e.name
            m["rounds"][str(r.n)] = {"rank": e.rank, "avg": e.avg, "votes": e.votes, "share": e.share, "rel": e.relevance,
                                     "outlier": e.outlier, "by": e.by_voter}
    for sid, m in mons.items():
        m["cur_rel"] = round(cur.get(sid, 0.0), 4)
        m["cur_rank"] = crank.get(sid)
    return {"rounds": [{"n": r.n, "voters": r.voters} for r in rounds], "mons": sorted(mons.values(), key=lambda m: m["cur_rank"] or 999)}


def report(rounds: List[Round], top: int = 50) -> str:
    """Markdown: the current consensus, the trend over the rounds, risers and fallers, and the fringe the players still call relevant."""
    if not rounds:
        return "No VR files found in data/vr/."
    last = rounds[-1]
    rel = current_relevance(rounds)
    cur = current_rank(rounds)
    cols = rounds[-6:]
    L = [f"# ADV OU Viability Rankings: {len(rounds)} rounds (R{rounds[0].n}-R{last.n}), R{last.n}: {len(last.voters)} voters", "",
         "Relevance = share of voters who ranked it x how high they ranked it (1.0 = everyone ranked it first). Blank = not ranked "
         "that round. Current = R{0} x1, R{1} x0.5, R{2} x0.25.".format(last.n, last.n - 1, last.n - 2), "",
         "| Now | Pokemon | Relevance | R{} avg | voted by | ".format(last.n) + " | ".join(f"R{r.n}" for r in cols) + " |",
         "|---|---|---|---|---|" + "---|" * len(cols)]
    for sid in sorted(rel, key=lambda s: -rel[s])[:top]:
        e = last.entries.get(sid)
        hist = " | ".join(str(r.entries[sid].rank) if sid in r.entries else "" for r in cols)
        L.append(f"| {cur[sid]} | {name_of(rounds, sid)} | {rel[sid]:.2f} | {e.avg if e else ''} | "
                 f"{f'{e.votes}/{len(last.voters)}' if e else '0'} | {hist} |")
    if len(rounds) >= 3:
        prev = current_relevance(rounds[:-1])
        moves = sorted(((rel.get(s, 0) - prev.get(s, 0), s) for s in set(rel) | set(prev)), reverse=True)
        L += ["", "## Rising (vs. the rounds before R{})".format(last.n), ""]
        L += [f"- {name_of(rounds, s)}: {prev.get(s, 0):.2f} -> {rel.get(s, 0):.2f}" for d, s in moves[:10] if d > 0.01]
        L += ["", "## Falling", ""]
        L += [f"- {name_of(rounds, s)}: {prev.get(s, 0):.2f} -> {rel.get(s, 0):.2f}" for d, s in moves[::-1][:10] if d < -0.01]
    fringe = [e for e in last.ranked() if 0.25 <= e.share and e.rank > 20]
    L += ["", f"## The fringe in R{last.n}: ranked by at least a quarter of the voters, but outside the top 20", ""]
    L += [f"- {e.name}: {e.votes}/{len(last.voters)} voters, average rank {e.avg}" for e in fringe]
    return "\n".join(L) + "\n"
