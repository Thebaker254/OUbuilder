#!/usr/bin/env python3
"""Split a multi-team Showdown export into gauntlet/<archetype>/<name>.txt.

Showdown's Teambuilder -> Backup/Restore (and many Smogon paste dumps) separate
teams with header lines like:   === [gen3] OU/Stall Example ===
Usage: python scripts/import_teams.py pasted_teams.txt --archetype stall
"""
import argparse
import os
import re

ap = argparse.ArgumentParser()
ap.add_argument("input")
ap.add_argument("--archetype", required=True, help="folder name, e.g. offense, balance, stall, slop, weather")
ap.add_argument("--dest", default="gauntlet")
a = ap.parse_args()

text = open(a.input, encoding="utf-8").read()
parts = re.split(r"^===\s*(.*?)\s*===\s*$", text, flags=re.M)
os.makedirs(os.path.join(a.dest, a.archetype), exist_ok=True)
n = 0
if len(parts) == 1:               # no headers: treat the whole file as one team
    parts = ["", f"team{len(os.listdir(os.path.join(a.dest, a.archetype))) + 1}", text]
for header, body in zip(parts[1::2], parts[2::2]):
    if not body.strip():
        continue
    name = re.sub(r"[^A-Za-z0-9_-]+", "_", header.split("/")[-1]).strip("_") or f"team{n + 1}"
    with open(os.path.join(a.dest, a.archetype, f"{name}.txt"), "w", encoding="utf-8") as f:
        f.write(body.strip() + "\n")
    n += 1
print(f"Wrote {n} team(s) to {a.dest}/{a.archetype}/")
