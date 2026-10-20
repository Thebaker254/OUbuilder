"""Team validation through the real Pokemon Showdown validator (UNTESTED in the
authoring sandbox: needs a local pokemon-showdown checkout)."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
from typing import Optional

CACHE = os.path.join("data", "validated.json")


def validate_team(team_text: str, ps_dir: Optional[str] = None, fmt: str = "gen3ou"):
    ps_dir = ps_dir or os.environ.get("PS_DIR")
    if not ps_dir or not os.path.exists(os.path.join(ps_dir, "pokemon-showdown")):
        return None, ["PS_DIR is not set (path to your pokemon-showdown checkout); skipped validation."]
    try:
        proc = subprocess.run(["node", os.path.join(ps_dir, "pokemon-showdown"), "validate-team", fmt],
                              input=team_text, capture_output=True, text=True, encoding="utf-8", timeout=90)
    except subprocess.TimeoutExpired:
        return None, ["Validator took longer than 90 seconds; skipped."]
    msgs = [l for l in (proc.stdout + proc.stderr).splitlines() if l.strip()]
    return proc.returncode == 0, msgs


def _key(team_text: str, fmt: str) -> str:
    return hashlib.sha1((fmt + "\n" + team_text.strip()).encode("utf-8")).hexdigest()


def validate_cached(team_text: str, fmt: str = "gen3ou", cache_path: str = CACHE, ps_dir: Optional[str] = None):
    """Like validate_team, but a team that already passed (or failed) is not sent to Showdown again.
    Only definite results (True/False) are cached; 'skipped' is not."""
    try:
        cache = json.load(open(cache_path, encoding="utf-8"))
    except (OSError, ValueError):
        cache = {}
    k = _key(team_text, fmt)
    if k in cache:
        return cache[k]["ok"], cache[k].get("msgs", [])
    ok, msgs = validate_team(team_text, ps_dir, fmt)
    if ok is not None:
        cache[k] = {"ok": ok, "msgs": msgs[:5]}
        try:
            os.makedirs(os.path.dirname(cache_path) or ".", exist_ok=True)
            json.dump(cache, open(cache_path, "w", encoding="utf-8"))
        except OSError:
            pass
    return ok, msgs
