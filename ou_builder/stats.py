"""Smogon usage stats ("chaos" JSON) loader, cache, and accessors."""
from __future__ import annotations

import datetime
import json
import os
import re
import urllib.error
import urllib.request
from typing import Optional

from .ids import to_id

BASE_URL = "https://www.smogon.com/stats"


class StatsUnavailable(RuntimeError):
    pass


class Entry:
    """One species' usage entry, with normalised accessors."""

    def __init__(self, name: str, raw: dict):
        self.name, self.raw = name, raw

    @property
    def usage(self) -> float:
        return float(self.raw.get("usage", 0.0))

    def _weight(self) -> float:
        for key in ("Abilities", "Items", "Spreads"):
            tot = sum(self.raw.get(key, {}).values())
            if tot:
                return tot
        return 1.0

    def top(self, key: str, n: Optional[int] = None, min_frac: float = 0.0, normaliser: float = None):
        d = self.raw.get(key, {})
        tot = normaliser or (sum(d.values()) if key in ("Spreads", "Items", "Abilities") else self._weight())
        rows = [(k, v / tot) for k, v in d.items() if k and k.lower() != "nothing" and v / tot >= min_frac]
        rows.sort(key=lambda r: -r[1])
        return rows[:n] if n else rows

    def moves(self, n=None, min_frac=0.0):
        return self.top("Moves", n, min_frac)

    def items(self, n=None):
        return self.top("Items", n)

    def abilities(self, n=None):
        return self.top("Abilities", n)

    def spreads(self, n=None):
        return self.top("Spreads", n)

    def teammates(self, n: Optional[int] = None):
        rows = [(k, _num(v)) for k, v in self.raw.get("Teammates", {}).items()]
        rows.sort(key=lambda r: -r[1])
        return rows[:n] if n else rows

    def checks(self, n: Optional[int] = None):
        """[(name, score, p, d, count)] best first. score = p - 4d (a conservative
        lower bound, similar in spirit to Smogon's own ranking). Entries whose layout
        cannot be understood are skipped (the builder then relies on damage calcs)."""
        rows = []
        for name, v in self.raw.get("Checks and Counters", {}).items():
            parsed = _parse_check(v)
            if parsed is None:
                continue
            cnt, p, d = parsed
            if p > 1:
                p, d = p / 100.0, d / 100.0
            rows.append((name, p - 4 * d, p, d, cnt))
        rows.sort(key=lambda r: -r[1])
        return rows[:n] if n else rows


def _num(v) -> float:
    """First number found in a value that may be a number, list, or dict."""
    if isinstance(v, bool):
        return 0.0
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, dict):
        v = list(v.values())
    if isinstance(v, (list, tuple)):
        for x in v:
            if isinstance(x, (int, float)) and not isinstance(x, bool):
                return float(x)
    return 0.0


def _parse_check(v):
    """Return (count, p, d) from either [count, p, d] / [p, d] or a dict layout."""
    if isinstance(v, dict):
        low = {str(k).lower(): x for k, x in v.items() if isinstance(x, (int, float)) and not isinstance(x, bool)}

        def pick(*names):
            for nm in names:
                if nm in low:
                    return float(low[nm])
            return None
        cnt = pick("n", "count", "encounters", "total", "weight")
        p = pick("p", "kowp", "kos", "ko", "koed")
        d = pick("d", "sdev", "stdev", "sd", "std")
        if p is not None and d is not None:
            return (cnt or 0.0, p, d)
        v = list(low.values())
    if isinstance(v, (list, tuple)):
        nums = [float(x) for x in v if isinstance(x, (int, float)) and not isinstance(x, bool)]
        if len(nums) >= 3:
            return nums[0], nums[1], nums[2]
        if len(nums) == 2:
            return 0.0, nums[0], nums[1]
    return None


class UsageStats:
    def __init__(self, data: dict, meta: Optional[dict] = None):
        self.meta = meta or {}
        body = data.get("data", data)
        total = sum(v.get("Raw count", 0) for v in body.values()) or 1
        for v in body.values():
            if "usage" not in v:
                v["usage"] = v.get("Raw count", 0) / total * 6.0  # 6 slots per team
        self.entries = {name: Entry(name, raw) for name, raw in body.items()}
        self._ids = {to_id(n): n for n in self.entries}

    @classmethod
    def from_file(cls, path: str) -> "UsageStats":
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        info = data.get("info", {})
        m = re.search(r"(\d{4}-\d{2})", os.path.basename(path))
        meta = {"source": os.path.basename(path), "month": m.group(1) if m else "unknown month",
                "format": info.get("metagame", "?"), "cutoff": info.get("cutoff", "?"),
                "battles": info.get("number of battles")}
        return cls(data, meta)

    def get(self, name: str) -> Optional[Entry]:
        real = self._ids.get(to_id(name))
        return self.entries[real] if real else None

    def ranked(self, n: Optional[int] = None) -> list:
        rows = sorted(self.entries.values(), key=lambda e: -e.usage)
        return rows[:n] if n else rows

    def prevalence(self, move_id: str, top_n: int = 30) -> float:
        """Usage-weighted share of teams expected to carry a given move
        among the top_n species."""
        tot = 0.0
        for e in self.ranked(top_n):
            for mv, frac in e.moves():
                if to_id(mv) == move_id:
                    tot += e.usage * frac
        return tot


def candidate_months(today: Optional[datetime.date] = None, back: int = 4) -> list:
    today = today or datetime.date.today()
    y, m = today.year, today.month
    out = []
    for _ in range(back):
        out.append(f"{y:04d}-{m:02d}")
        m -= 1
        if m == 0:
            y, m = y - 1, 12
    return out


def _download(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "ou-builder/0.1 (research tool)"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read()


def fetch_usage(fmt: str = "gen3ou", cutoff: int = 1500, month: Optional[str] = None,
                cache_dir: str = "data/cache", back: int = 4, today=None) -> UsageStats:
    """Newest available month wins. Tries the requested cutoff across months first,
    then falls back to the 0 cutoff."""
    os.makedirs(cache_dir, exist_ok=True)
    months = [month] if month else candidate_months(today, back)
    errors = []
    for c in dict.fromkeys([cutoff, 0]):
        for mo in months:
            path = os.path.join(cache_dir, f"{mo}_{fmt}-{c}.json")
            data = None
            if os.path.exists(path):
                with open(path, encoding="utf-8") as f:
                    data = json.load(f)
            else:
                url = f"{BASE_URL}/{mo}/chaos/{fmt}-{c}.json"
                try:
                    raw = _download(url)
                    data = json.loads(raw)
                    with open(path, "wb") as f:
                        f.write(raw)
                except (urllib.error.URLError, ValueError, OSError) as e:
                    errors.append(f"{url}: {e}")
                    continue
            meta = {"month": mo, "cutoff": c, "format": fmt,
                    "battles": data.get("info", {}).get("number of battles")}
            return UsageStats(data, meta)
    raise StatsUnavailable("Could not fetch usage stats.\n  " + "\n  ".join(errors[-4:]) +
                           "\nDownload chaos/<format>-<cutoff>.json manually and pass --stats-file.")
