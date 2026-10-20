"""What strong PEOPLE choose to do, by Pokemon and health: the model behind "pro_bias" (see mixgov.pro_nudge).

It is the foe model's machinery (foemodel.py: per species and health band, the shares of switch / attack / boost / recover / status / hazard /
phaze / protect, smoothed toward the overall mix) fed only with decisions made by people (names that do not start with "Bot"):
  - every replay in replays_pro (about 7,000 tournament games), and
  - the human side of any game you played against the bots (runs/replays/<bot>/...; bot-versus-bot games are skipped).
Saved to <out_dir>/pro_mix.json (+ pro_mix.txt). It is built in the background at the start of a live run, again every `replay_every` games, and by the
"Find patterns" button / `python -m ou_builder pro-mix`.
"""
from __future__ import annotations

import os
from typing import List, Optional

from .foemodel import FoeModel

FILE = "pro_mix.json"
MIN_N = 30.0                 # decisions behind a Pokemon's numbers before they are trusted at all


class ProMix(FoeModel):
    def scan_folders(self, folders: List[str], progress=None) -> int:
        used = 0
        for f in folders:
            if os.path.isdir(f):
                used += self.scan(f, 1.0, progress=progress, humans_only=True)
        return used


ACTIVE: Optional[ProMix] = None


def activate(out_dir: str) -> ProMix:
    global ACTIVE
    ACTIVE = ProMix(os.path.join(out_dir, FILE))
    return ACTIVE


def current(out_dir: str = "runs") -> Optional[ProMix]:
    """The model of this run; outside a live run, the saved one if it exists (read once)."""
    global ACTIVE
    if ACTIVE is None:
        p = os.path.join(out_dir, FILE)
        if os.path.isfile(p):
            ACTIVE = ProMix(p)
    return ACTIVE


def deactivate():
    global ACTIVE
    ACTIVE = None
