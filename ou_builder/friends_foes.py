"""Friends & Foes: for each team member, its common teammates, its checks & counters,
and the "counters to your counters" (what checks the things that check you).
Reads the structured chaos JSON, so there is no text-section scanning to go wrong."""
from __future__ import annotations

import csv
import io
from collections import Counter

from .ids import to_id


def friends_foes(names: list, stats, n: int = 10, n_team_checks: int = 22) -> dict:
    rows, team_checks = [], Counter()
    for name in names:
        e = stats.get(name)
        if e is None:
            rows.append({"member": name, "teammates": [], "checks": [], "counters": [],
                         "note": "no usage data for this Pokemon"})
            continue
        mates = [k for k, _ in e.teammates(n)]
        checks = [c[0] for c in e.checks(n)]
        for c in e.checks(n_team_checks):
            team_checks[c[0]] += 1
        agg = {}
        for c in checks:
            ce = stats.get(c)
            if ce is None:
                continue
            for i, row in enumerate(ce.checks(10)):
                if to_id(row[0]) == to_id(name):
                    continue
                agg[row[0]] = agg.get(row[0], 0) + (10 - i)
        counters = [k for k, _ in sorted(agg.items(), key=lambda kv: (-kv[1], kv[0]))[:n]]
        rows.append({"member": e.name, "teammates": mates, "checks": checks, "counters": counters,
                     "note": "" if checks else "no checks data found"})
    ranked = sorted(team_checks.items(), key=lambda kv: (-kv[1], kv[0]))
    return {"rows": rows, "team_checks": ranked}


def to_csv(result: dict) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Team", "Teammates", "Checks&Counters", "Counters to your counters", "Note"])
    for r in result["rows"]:
        w.writerow([r["member"], ", ".join(r["teammates"]), ", ".join(r["checks"]),
                    ", ".join(r["counters"]), r["note"]])
    w.writerow([])
    w.writerow(["Check (across team)", "Members it checks"])
    for name, cnt in result["team_checks"]:
        w.writerow([name, cnt])
    return buf.getvalue()
