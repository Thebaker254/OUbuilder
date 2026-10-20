"""Games against people count for more in what the bots learn.

A "human" is any opponent whose Showdown name does not start with "Bot" (every bot here is called Bot<something>). The weight is
how many bot-vs-bot games one human game is worth in the learned layers: the learned playbook (learnbook.py) and the foe model
(foemodel.py, which also weights the human's own decisions inside a replay, and the strong-player replays in replays_pro). It does NOT change win/loss records, so a bot is not
culled or cloned faster because of one human game. 1.0 switches the effect off. Set with `evolve --human-weight`.
"""
from __future__ import annotations

WEIGHT = 50.0                # a person's game is worth this many bot games (people are far better than the bots, so their play is far more informative)


def set_weight(w: float) -> float:
    global WEIGHT
    WEIGHT = max(1.0, min(1000.0, float(w)))
    return WEIGHT


def is_human(name: str) -> bool:
    n = (name or "").strip().lower()
    return bool(n) and not n.startswith("bot")


def factor(name: str) -> float:
    return WEIGHT if is_human(name) else 1.0


import re

_PLAYER = re.compile(r"\|player\|p[12]\|([^|\n]*)\|")


def replay_has_human(path: str) -> bool:
    """True when a saved replay file has a player whose name does not start with "Bot" (a game you or anyone else played). Reads the start of the
    file, the whole file only if no player line is there."""
    try:
        with open(path, encoding="utf-8", errors="ignore") as fh:
            head = fh.read(65536)
            names = _PLAYER.findall(head)
            if not names:
                names = _PLAYER.findall(head + fh.read())
    except OSError:
        return True                                  # cannot tell: treat as precious
    return any(is_human(n) for n in names) if names else True
