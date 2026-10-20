"""EV spreads for one Pokemon, for the "in battle" stat view of the Pokemon Info page.

Sources, each kept as its own group in the drop-down:
  smogon    the Spreads table of the newest Smogon gen3ou monthly stats (share of its sets); Smogon does not record IVs (31s assumed)
  sets      data/gen3ou_sets.txt (the set library), labelled with the set's name
  teams     teams/*.txt (your pool teams)
  samples   SampleTeams/*.txt (or data/SampleTeams)
Identical spreads (nature, EVs, IVs) within a source are merged and counted. The page turns a spread into level-100 stats itself.
"""
from __future__ import annotations

import glob
import json
import os
from typing import Dict, List

from .ids import to_id

STATS = ("hp", "atk", "def", "spa", "spd", "spe")
_CACHE: Dict[str, tuple] = {}


def _files(root: str) -> Dict[str, List[str]]:
    samples = []
    for d in (os.path.join(root, "data", "SampleTeams"), os.path.join(root, "SampleTeams")):
        samples += glob.glob(os.path.join(d, "*.txt"))
    return {"sets": [p for p in [os.path.join(root, "data", "gen3ou_sets.txt")] if os.path.isfile(p)],
            "teams": glob.glob(os.path.join(root, "teams", "*.txt")),
            "samples": samples}


def _index(root: str) -> Dict[str, Dict[str, dict]]:
    """source -> species id -> {spread key: {nature, evs, ivs, n, labels}}; re-read when a file changes."""
    from .sets import parse_team
    files = _files(root)
    key = tuple((s, tuple(sorted((f, os.path.getmtime(f)) for f in fs))) for s, fs in sorted(files.items()))
    c = _CACHE.get(root)
    if c and c[0] == key:
        return c[1]
    idx: Dict[str, Dict[str, dict]] = {}
    for src, fs in files.items():
        per = idx.setdefault(src, {})
        for f in fs:
            try:
                with open(f, encoding="utf-8", errors="replace") as fh:
                    sets = parse_team(fh.read())
            except Exception:
                continue
            for s in sets:
                sid = to_id(s.species)
                evs = {k: int(s.evs.get(k, 0)) for k in STATS}
                ivs = {k: int(s.ivs.get(k, 31)) for k in STATS}
                nat = s.nature or "Serious"
                k = nat + ":" + "/".join(str(evs[x]) for x in STATS) + ":" + "/".join(str(ivs[x]) for x in STATS)
                e = per.setdefault(sid, {}).setdefault(k, {"nature": nat, "evs": evs, "ivs": ivs, "n": 0, "labels": []})
                e["n"] += 1
                lab = s.nickname if src == "sets" and s.nickname else os.path.splitext(os.path.basename(f))[0]
                if lab and lab not in e["labels"] and len(e["labels"]) < 4:
                    e["labels"].append(lab)
    _CACHE[root] = (key, idx)
    return idx


def smogon_spreads(root: str, sid: str, top: int = 15) -> List[dict]:
    from .usage3 import stats_path
    files = [p for p in [stats_path(root)] if p]
    if not files:
        return []
    from .learnset import _json
    d = _json(files[-1]) or {}
    for name, e in (d.get("data") or {}).items():
        if to_id(name) != sid:
            continue
        sp = e.get("Spreads") or {}
        tot = sum(sp.values()) or 1
        out = []
        for k, v in sorted(sp.items(), key=lambda kv: -kv[1])[:top]:
            try:
                nat, ev = k.split(":")
                ev = [int(x) for x in ev.split("/")]
            except ValueError:
                continue
            out.append({"nature": nat, "evs": dict(zip(STATS, ev)), "ivs": {k2: 31 for k2 in STATS}, "share": round(v / tot, 4)})
        return out
    return []


def spreads(root: str, sid: str) -> dict:
    sid = to_id(sid)
    idx = _index(root)
    out = {"smogon": smogon_spreads(root, sid)}
    for src in ("sets", "teams", "samples"):
        rows = sorted((idx.get(src) or {}).get(sid, {}).values(), key=lambda e: -e["n"])
        out[src] = rows[:40]
    return out
