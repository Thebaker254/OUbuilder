"""Winning big: reward wins that keep more Pokemon alive (6-0 beats 1-0), and count a narrow loss as less bad than a blowout.

Game score (0..1), blended with plain win/loss by WEIGHT. Every step counts: each extra Pokemon left alive adds the same amount, so
a 3-0 is worth more than a 2-0 and a 5-0 more than a 4-0 (a bot does not need to reach 6-0 to be rewarded for getting closer):
    Pokemon left after a WIN  : 1     2     3     4     5     6        (WIN_TABLE, edit to reshape)
    game score                : 0.60  0.68  0.76  0.84  0.92  1.00
    blended with WEIGHT 0.5   : 0.80  0.84  0.88  0.92  0.96  1.00
    foe Pokemon left after a LOSS (LOSS_TABLE): 1 = 0.40, 2 = 0.32, 3 = 0.24, 4 = 0.16, 5 = 0.08, 6 = 0.00
    draw : 0.5
    blended = (1 - WEIGHT) * (1 or 0 or 0.5) + WEIGHT * game score
With WEIGHT 0.5 every win still scores 0.8 or more and every loss 0.2 or less, so a win is always better than a loss; only the
size of the win or loss moves the number. WEIGHT 0 = plain win/loss (the old behaviour).

Where it is used (see liveevo): the learned playbook learns from this score, so it favours plays seen in big wins. Retiring a bot or
team stays on plain losses (that bar is calibrated against luck), and a bot that keeps winning only narrowly is mutated.
"""
from __future__ import annotations

from typing import Optional

WEIGHT = 0.5
WIN_TABLE = (0.60, 0.68, 0.76, 0.84, 0.92, 1.00)        # index 0 = we finished with 1 Pokemon alive ... index 5 = all 6
LOSS_TABLE = (0.40, 0.32, 0.24, 0.16, 0.08, 0.00)       # index 0 = the foe finished with 1 alive ... index 5 = all 6
NARROW_ALIVE = 2.0          # a bot whose wins leave on average this few Pokemon or fewer counts as winning narrowly
NARROW_MIN_WINS = 8         # wins in a window before that judgement is made


def _clamp(n, lo, hi):
    return max(lo, min(hi, n))


def game_score(won: Optional[bool], mine_alive: Optional[int], foe_alive: Optional[int], weight: Optional[float] = None) -> float:
    w = WEIGHT if weight is None else weight
    plain = 0.5 if won is None else (1.0 if won else 0.0)
    if won is None or w <= 0:
        return plain
    if won:
        if mine_alive is None:
            return plain
        g = WIN_TABLE[_clamp(int(mine_alive), 1, 6) - 1]
    else:
        if foe_alive is None:
            return plain
        g = LOSS_TABLE[_clamp(int(foe_alive), 1, 6) - 1]
    return (1.0 - w) * plain + w * g


def alive_of(info: Optional[dict]):
    """(our Pokemon alive, foe's Pokemon alive) from a finished-game info dict, or (None, None)."""
    if not info:
        return None, None
    m, f = info.get("mine_alive"), info.get("foe_alive")
    return (m if isinstance(m, int) else None), (f if isinstance(f, int) else None)
