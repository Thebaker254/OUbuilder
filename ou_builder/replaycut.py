"""The oldest replay date the project uses. data/replay_cutoff.txt holds a date (YYYY-MM-DD, midnight UTC); replays uploaded before it
are left out everywhere: the Pokemon Info stats (monstats, replaylab), new downloads (fetch_replays), and prune() moves the old files
out of replays_pro so the bots' readers do not see them either. No file = no cutoff."""
from __future__ import annotations

import calendar
import glob
import json
import os
import shutil
import time
from typing import Optional

CUTOFF_FILE = os.path.join("data", "replay_cutoff.txt")


def cutoff_date(root: str = ".") -> Optional[str]:
    p = os.path.join(root, CUTOFF_FILE)
    try:
        with open(p, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line and not line.startswith("#"):
                    time.strptime(line, "%Y-%m-%d")
                    return line
    except (OSError, ValueError):
        pass
    return None


def cutoff_ts(root: str = ".") -> int:
    d = cutoff_date(root)
    return calendar.timegm(time.strptime(d, "%Y-%m-%d")) if d else 0


def too_old(uploadtime, root: str = ".", ts: Optional[int] = None) -> bool:
    ts = cutoff_ts(root) if ts is None else ts
    try:
        return bool(ts) and bool(uploadtime) and int(uploadtime) < ts
    except (TypeError, ValueError):
        return False


def prune(root: str = ".", progress=print) -> dict:
    """Move every replays_pro/*.json uploaded before the cutoff to replays_pro_before_<date>/ (nothing is deleted)."""
    d = cutoff_date(root)
    if not d:
        return {"moved": 0, "kept": 0, "unknown": 0, "to": ""}
    ts = cutoff_ts(root)
    dest = os.path.join(root, f"replays_pro_before_{d}")
    moved = kept = unknown = 0
    for f in sorted(glob.glob(os.path.join(root, "replays_pro", "*.json"))):
        try:
            with open(f, encoding="utf-8") as fh:
                up = json.load(fh).get("uploadtime")
        except Exception:
            up = None
        if not up:
            unknown += 1
            continue
        if int(up) < ts:
            os.makedirs(dest, exist_ok=True)
            shutil.move(f, os.path.join(dest, os.path.basename(f)))
            moved += 1
        else:
            kept += 1
    progress(f"Moved {moved} replays uploaded before {d} to {dest}; kept {kept}; {unknown} without a date were left in place.")
    return {"moved": moved, "kept": kept, "unknown": unknown, "to": dest}
