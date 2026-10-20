"""Registers the bots made by the `coach` command (examples/coach/<name>.json) as personas. Imported at the end of brain.py;
it does not import brain itself (the Persona class is passed in), so there is no import cycle."""
from __future__ import annotations

import glob
import json
import os

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COACH_DIRS = (os.path.join("data", "coach"), os.path.join(HERE, "data", "coach"), os.path.join("examples", "coach"),
              os.path.join(HERE, "examples", "coach"))


def plan_files():
    seen, out = set(), []
    for d in COACH_DIRS:
        for f in sorted(glob.glob(os.path.join(d, "*.json"))):
            key = os.path.basename(f)
            if key not in seen:
                seen.add(key)
                out.append(f)
    return out


def load_plan_file(path: str):
    try:
        with open(path, encoding="utf-8") as fh:
            plan = json.load(fh)
        return plan if plan.get("version") and plan.get("name") else None
    except (OSError, ValueError):
        return None


def register_all(personas: dict, Persona) -> list:
    names = []
    for f in plan_files():
        plan = load_plan_file(f)
        if not plan:
            continue
        key = plan["persona"]
        if key in personas:
            continue
        personas[key] = Persona(key, noise=0.0, explore=0.0, mixup=0.0, predict=0.3, fixed_team="coach/" + plan["team_file"],
                                script="coach:" + plan["name"], nick=plan.get("nick") or plan["name"], avatar=plan.get("avatar", ""),
                                margin_weight=0.8)
        names.append(key)
    return names
