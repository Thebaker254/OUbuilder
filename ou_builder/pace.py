"""Pace report: why does one bot play far fewer games than another?

For every bot: how many games, how long its games are (turns), and how long it takes between one finished game and the next (which is
the game itself PLUS any time spent waiting in the queue for an opponent, waiting for its turn to search, or having a team rejected).
  - similar turns but a much longer gap  -> the bot waits (queue / turn to search / rejected teams), its games are not longer;
  - more turns per game and a proportionally longer gap -> its games really are longer.
Built from runs\\games.jsonl by `python -m ou_builder pace [--hours 6]`, and live into runs\\pace.txt every 25 games of an evolution run.
"""
from __future__ import annotations

import re
import statistics
import time
from collections import defaultdict
from typing import Dict, List

from .brain import is_evolved_name

_EV = re.compile(r"^ev\d+x\d+$")
MAX_GAP = 1800.0            # a longer gap between two games is a pause (run stopped), not pace


def epoch(rec: dict) -> float:
    t = rec.get("t")
    if t:
        return float(t)
    try:
        return time.mktime(time.strptime(rec.get("time", ""), "%Y-%m-%d %H:%M:%S"))
    except (ValueError, TypeError):
        return 0.0


def report(records: List[dict], hours: float = 0.0, top: int = 40, born=()) -> str:
    recs = [(epoch(r), r) for r in records if r.get("persona") and r.get("turns") is not None]
    recs = [(t, r) for t, r in recs if t > 0]
    if hours and recs:
        cut = max(t for t, _ in recs) - hours * 3600
        recs = [(t, r) for t, r in recs if t >= cut]
    if not recs:
        return "No games with a time stamp yet.\n"
    recs.sort(key=lambda x: x[0])
    span_h = max((recs[-1][0] - recs[0][0]) / 3600.0, 1e-6)
    by: Dict[str, list] = defaultdict(list)
    for t, r in recs:
        by[r["persona"]].append((t, r))
    total = len(recs)
    out = [f"Pace of every bot over {span_h:.1f} hours ({total} games). 'gap' = seconds from one finished game to the next one of the same bot.",
           "",
           f"  {'bot':<14}{'games':>6}{'share':>7}{'per hr':>8}{'turns':>7}{'gap med':>9}{'gap p90':>9}{'win%':>6}{'vs ev':>7}"]
    rows = []
    for name, lst in by.items():
        times = [t for t, _ in lst]
        gaps = [b - a for a, b in zip(times, times[1:]) if 0 < b - a <= MAX_GAP]
        turns = statistics.mean(r["turns"] for _, r in lst)
        wins = sum(1 for _, r in lst if r.get("won") is True)
        decided = sum(1 for _, r in lst if r.get("won") in (True, False))
        vs_ev = sum(1 for _, r in lst if (_EV.match(r.get("opp_persona", "") or "") or (r.get("opp_persona") in born) or is_evolved_name(r.get("opp_persona", ""))))
        med = statistics.median(gaps) if gaps else 0.0
        p90 = sorted(gaps)[int(0.9 * (len(gaps) - 1))] if gaps else 0.0
        rows.append((len(lst), name, f"  {name:<14}{len(lst):>6}{100 * len(lst) / total:>6.1f}%{len(lst) / span_h:>8.1f}{turns:>7.1f}"
                                     f"{med:>9.0f}{p90:>9.0f}{(100 * wins / decided if decided else 0):>5.0f}%{100 * vs_ev / len(lst):>6.0f}%"))
    for _, _, line in sorted(rows, reverse=True)[:top]:
        out.append(line)
    out += ["", "Read it: a bot with a long 'gap med' but normal 'turns' is WAITING (for an opponent, for its turn to search the ladder, or after a rejected team),",
            "not playing longer games. 'vs ev' is the share of its games against evolved bots."]
    return "\n".join(out) + "\n"
