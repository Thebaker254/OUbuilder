"""Smogon's gen3ou usage stats for the last three published months, added together, for the Pokemon Info tab.

ensure(root) downloads any of the newest months that are missing (data/cache/<YYYY-MM>_gen3ou-1500.json, the same files stats.py
uses) and writes data/cache/combined/gen3ou-1500_<first>_to_<last>.json: one chaos-style file where every count (moves, items,
abilities, spreads, teammates, raw counts) is the sum over the months, usage is the battle-weighted average, and checks and counters
are combined by their encounter counts. stats_path(root) is the file the Pokemon Info tab reads: the combined one when it exists,
otherwise the newest single month.
"""
from __future__ import annotations

import glob
import json
import os
from typing import List, Optional

MONTHS = 3
FMT = "gen3ou"
CUTOFF = 1500
COMBINED_DIR = os.path.join("data", "cache", "combined")


def _monthly(root: str) -> List[str]:
    return sorted(p for p in glob.glob(os.path.join(root, "data", "cache", f"????-??_{FMT}-{CUTOFF}.json")))


def stats_path(root: str = ".") -> Optional[str]:
    comb = sorted(glob.glob(os.path.join(root, COMBINED_DIR, f"{FMT}-{CUTOFF}_*.json")))
    if comb:
        return comb[-1]
    files = sorted(glob.glob(os.path.join(root, "data", "cache", f"*{FMT}*.json")))
    return files[-1] if files else None


def label(path: Optional[str]) -> str:
    """'Jul-Sep 2026 (3 months)' for a combined file, the month for a single one."""
    import re
    import calendar
    if not path:
        return ""
    b = os.path.basename(path)
    m = re.search(r"(\d{4})-(\d{2})_to_(\d{4})-(\d{2})", b)
    if m:
        a, z = (int(m.group(1)), int(m.group(2))), (int(m.group(3)), int(m.group(4)))
        n = (z[0] - a[0]) * 12 + z[1] - a[1] + 1
        first = calendar.month_abbr[a[1]] + (f" {a[0]}" if a[0] != z[0] else "")
        return f"{first}-{calendar.month_abbr[z[1]]} {z[0]} ({n} months)"
    m = re.search(r"(\d{4})-(\d{2})", b)
    return f"{calendar.month_abbr[int(m.group(2))]} {m.group(1)}" if m else b


def combine(datas: List[dict], months: List[str]) -> dict:
    out = {}
    battles = [float((d.get("info") or {}).get("number of battles") or 0) for d in datas]
    total_b = sum(battles) or 1.0
    for d, nb in zip(datas, battles):
        for name, e in (d.get("data") or {}).items():
            o = out.setdefault(name, {"Raw count": 0, "usage": 0.0, "Abilities": {}, "Items": {}, "Spreads": {}, "Moves": {},
                                      "Teammates": {}, "Happiness": {}, "Checks and Counters": {}, "_cc": {}})
            o["Raw count"] += e.get("Raw count") or 0
            o["usage"] += float(e.get("usage") or 0) * nb / total_b
            for key in ("Abilities", "Items", "Spreads", "Moves", "Teammates", "Happiness"):
                tgt = o[key]
                for k, v in (e.get(key) or {}).items():
                    tgt[k] = tgt.get(k, 0) + v
            for k, v in (e.get("Checks and Counters") or {}).items():
                try:
                    n, p, sd = (float(v["n"]), float(v["p"]), float(v["d"])) if isinstance(v, dict) else (float(v[0]), float(v[1]), float(v[2]))
                except (KeyError, TypeError, ValueError, IndexError):
                    continue
                acc = o["_cc"].setdefault(k, [0.0, 0.0, 0.0])
                acc[0] += n
                acc[1] += n * p
                acc[2] += n * sd * sd
            for k in ("Viability Ceiling",):
                if k in e:
                    o[k] = e[k]
    for o in out.values():
        cc = {}
        for k, (n, np_, nd2) in o.pop("_cc").items():
            if n > 0:
                cc[k] = {"n": n, "p": np_ / n, "d": (nd2 / n) ** 0.5}
        o["Checks and Counters"] = cc
    info = dict((datas[-1].get("info") or {}))
    info["number of battles"] = int(total_b)
    info["months"] = months
    return {"info": info, "data": out}


def ensure(root: str = ".", months: int = MONTHS, download: bool = True, progress=None) -> Optional[str]:
    """Make sure the combined file for the newest `months` published months exists; returns stats_path(root)."""
    from .stats import _download, candidate_months, BASE_URL
    cache = os.path.join(root, "data", "cache")
    os.makedirs(cache, exist_ok=True)
    have = []
    for mo in candidate_months(back=months + 3):
        path = os.path.join(cache, f"{mo}_{FMT}-{CUTOFF}.json")
        if not os.path.isfile(path) and download:
            try:
                raw = _download(f"{BASE_URL}/{mo}/chaos/{FMT}-{CUTOFF}.json")
                json.loads(raw)
                with open(path, "wb") as fh:
                    fh.write(raw)
                if progress:
                    progress(f"downloaded Smogon {mo}")
            except Exception:
                continue
        if os.path.isfile(path):
            have.append(mo)
        if len(have) >= months:
            break
    have.sort()
    if len(have) < 2:
        return stats_path(root)
    name = f"{FMT}-{CUTOFF}_{have[0]}_to_{have[-1]}.json"
    out = os.path.join(root, COMBINED_DIR, name)
    if not os.path.isfile(out):
        datas = []
        for mo in have:
            with open(os.path.join(cache, f"{mo}_{FMT}-{CUTOFF}.json"), encoding="utf-8") as fh:
                datas.append(json.load(fh))
        os.makedirs(os.path.dirname(out), exist_ok=True)
        for old in glob.glob(os.path.join(root, COMBINED_DIR, f"{FMT}-{CUTOFF}_*.json")):
            os.remove(old)
        with open(out + ".tmp", "w", encoding="utf-8") as fh:
            json.dump(combine(datas, have), fh)
        os.replace(out + ".tmp", out)
    return stats_path(root)
