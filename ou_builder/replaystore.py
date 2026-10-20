"""Replay housekeeping: learn from new replays in batches, then delete the ones that have been learned from.

Every bot game saves a replay (runs/replays/<bot>/*.html). Hundreds of thousands pile up, fill the disk, and every model that reads them
(foe model, position-value model, Spenser's book) had to list and check all of them again and again.

One cycle (every `replay_every` games, at the start of a run, and with the `trim-replays` command):
  1. digest : each model reads the replays it has not read yet (each remembers which ones it has read);
  2. prune  : keep the newest `keep` replays (so you can still watch recent games), plus the newest few of each named bot (Spenser ...);
              delete the rest, but ONLY files every model has already read. Their "already read" entries are dropped too, which keeps the
              models' files small.
Never deleted: any game with a human player (a name not starting with Bot), whatever its age.
Never touched: runs/replays/manual (replays you put there by hand) and everything outside runs/replays (replays_pro ...).
"""
from __future__ import annotations

import os
import threading
import time
from typing import Callable, Dict, List, Optional, Tuple

from . import humans

KEEP_DEFAULT = 3000
PROTECT_EACH = 200                      # newest replays kept for every named bot (spenser, noland ...), whatever the global limit
SKIP_DIRS = {"manual"}
_LOCK = threading.Lock()


def list_replays(root: str) -> List[Tuple[float, int, str, str]]:
    """[(mtime, size, path, folder name)] for runs/replays/<folder>/*.html, newest first. Hand-placed folders are skipped."""
    out = []
    if not os.path.isdir(root):
        return out
    for d in os.scandir(root):
        if not d.is_dir() or d.name in SKIP_DIRS:
            continue
        try:
            for f in os.scandir(d.path):
                if f.is_file() and f.name.endswith(".html"):
                    st = f.stat()
                    out.append((st.st_mtime, st.st_size, f.path, d.name))
        except OSError:
            continue
    out.sort(reverse=True)
    return out


def _keys(root: str, path: str, size: int) -> Dict[str, str]:
    return {"foe": f"{os.path.relpath(path, root)}:{size}", "abs": f"{os.path.abspath(path)}:{size}"}


def prune(root: str, keep: int, models: dict, protected: Optional[set] = None, log: Callable = print,
          quiet_secs: float = 60.0, dry_run: bool = False) -> Tuple[int, int, int]:
    """Delete replays beyond the newest `keep` that every model in `models` ({"foe": m, "value": m, "spen": m}, any may be None) has read.
    Returns (deleted, bytes freed, kept because a model had not read them yet). keep <= 0 = delete nothing."""
    if keep <= 0:
        return 0, 0, 0
    files = list_replays(root)
    protected = protected or set()
    keep_set, per = set(), {}
    for i, (mt, size, path, folder) in enumerate(files):
        if i < keep:
            keep_set.add(path)
        if folder in protected:
            per[folder] = per.get(folder, 0) + 1
            if per[folder] <= PROTECT_EACH:
                keep_set.add(path)
    now = time.time()
    deleted = freed = unread = human = 0
    gone = []
    for mt, size, path, folder in files:
        if path in keep_set or now - mt < quiet_secs:
            continue
        k = _keys(root, path, size)
        ok = ((models.get("foe") is None or k["foe"] in models["foe"].seen) and
              (models.get("value") is None or k["abs"] in models["value"].seen) and
              (models.get("spen") is None or k["abs"] in models["spen"].seen))
        if not ok:
            unread += 1
            continue
        if humans.replay_has_human(path):                       # a game against a person is never deleted
            human += 1
            continue
        if not dry_run:
            try:
                os.remove(path)
            except OSError:
                continue
            gone.append(k)
        deleted += 1
        freed += size
    if gone:                                                    # forget deleted files, so the models' own files stay small
        for name, key in (("foe", "foe"), ("value", "abs"), ("spen", "abs")):
            m = models.get(name)
            if m is not None:
                lock = getattr(m, "lock", None)
                if lock is not None:
                    with lock:
                        m.seen.difference_update(g[key] for g in gone)
                else:
                    m.seen.difference_update(g[key] for g in gone)
        for d in os.scandir(root):                              # tidy up empty folders
            if d.is_dir() and d.name not in SKIP_DIRS:
                try:
                    os.rmdir(d.path)
                except OSError:
                    pass
    prune.last_human = human
    return deleted, freed, unread


def digest(out_dir: str, models: dict, foe_dirs, log: Callable = print) -> int:
    """Every model reads what it has not read yet. foe_dirs = [(folder, weight[, boost_humans]), ...]. Returns new replays the foe model used."""
    used = 0
    foe, value, spen = models.get("foe"), models.get("value"), models.get("spen")
    if foe is not None:
        for item in foe_dirs:
            if not os.path.isdir(item[0]):
                continue
            boost = len(item) > 2 and bool(item[2])
            top = 0.0
            if not boost and item[1] - foe.pro_applied > 0.001:          # the weight of strong-player replays was raised: add the difference once
                top = item[1] - foe.pro_applied
            used += foe.scan(item[0], item[1], boost_humans=boost, topup=top)
            if not boost:
                foe.pro_applied = item[1]
        foe.save()
    mix = models.get("mix")
    if mix is not None:                                         # what strong people do (pro_bias): replays_pro + the human side of your games
        mix.scan_folders([d[0] for d in foe_dirs])
        mix.save()
        try:
            with open(os.path.join(out_dir, "pro_mix.txt"), "w", encoding="utf-8") as fh:
                fh.write("# What strong people do, per Pokemon (replays_pro + your own games against the bots). pro_bias pulls bots toward this.\n\n" + mix.report())
        except OSError:
            pass
    if value is not None:
        value.scan([d[0] for d in foe_dirs])
    if spen is not None:
        from . import spenser
        spen.scan(spenser.replay_dirs(out_dir))
        spen.save()
    return used


def cycle(out_dir: str, models: dict, foe_dirs, keep: int = KEEP_DEFAULT, log: Callable = print, protected: Optional[set] = None) -> str:
    """digest, prune, save. Only one cycle runs at a time (a second call returns at once)."""
    if not _LOCK.acquire(blocking=False):
        return "a replay cycle is already running"
    try:
        root = os.path.join(out_dir, "replays")
        used = digest(out_dir, models, foe_dirs, log)
        deleted, freed, unread = prune(root, keep, models, protected, log)
        if deleted:
            for name in ("foe", "spen"):
                m = models.get(name)
                if m is not None:
                    try:
                        m.save()
                    except Exception:
                        pass
            v = models.get("value")
            if v is not None:
                try:
                    v.save()
                except Exception:
                    pass
        left = len(list_replays(root))
        msg = (f"replays: learned from {used} new, deleted {deleted} old ({freed / 1e6:.0f} MB freed), {left} kept"
               + (f", {unread} left because not every model has read them yet" if unread else "")
               + (f", {prune.last_human} games against people kept for good" if getattr(prune, "last_human", 0) else ""))
        log("  " + msg)
        return msg
    finally:
        _LOCK.release()


def cycle_async(out_dir: str, models: dict, foe_dirs, keep: int, log: Callable = print, protected: Optional[set] = None):
    def run():
        try:
            cycle(out_dir, models, foe_dirs, keep, log, protected)
        except Exception as ex:
            log(f"  replay cycle skipped ({type(ex).__name__}: {ex})")
    threading.Thread(target=run, daemon=True).start()
