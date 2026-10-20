"""Local gauntlet: play a team against fixed archetype teams on a LOCAL Showdown
server (`node pokemon-showdown start --no-security`). Both sides use poke-env's
built-in heuristic player, so results measure team quality under a *fixed,
mediocre* pilot. Treat them as relative signals (did a tweak help?), not as ladder
predictions.

UNTESTED in the authoring sandbox (no network / no server). poke-env's API shifts
between releases; the imports below try the common spellings."""
from __future__ import annotations

import asyncio
import glob
import json
import math
import os
import time

def _poke_env():
    """Import poke-env lazily so the rest of the package works without it."""
    try:
        from poke_env import AccountConfiguration, LocalhostServerConfiguration
    except ImportError:  # older poke-env spellings
        from poke_env.player_configuration import PlayerConfiguration as AccountConfiguration
        from poke_env.server_configuration import LocalhostServerConfiguration
    try:
        from poke_env.player import SimpleHeuristicsPlayer as Pilot
    except ImportError:
        from poke_env.player import MaxBasePowerPlayer as Pilot
    return AccountConfiguration, LocalhostServerConfiguration, Pilot


def wilson(wins: int, n: int, z: float = 1.96):
    if n == 0:
        return 0.0, 1.0
    p = wins / n
    d = 1 + z * z / n
    c = p + z * z / (2 * n)
    m = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return (c - m) / d, (c + m) / d


def load_gauntlet(path: str) -> list:
    """gauntlet/<archetype>/<name>.txt -> [(archetype, name, team_text)]"""
    out = []
    for f in sorted(glob.glob(os.path.join(path, "*", "*.txt"))):
        arche = os.path.basename(os.path.dirname(f))
        out.append((arche, os.path.splitext(os.path.basename(f))[0], open(f, encoding="utf-8").read()))
    return out


async def _match(team_a: str, team_b: str, n: int, tag: str) -> int:
    AccountConfiguration, LocalhostServerConfiguration, Pilot = _poke_env()
    stamp = str(int(time.time()))[-5:]
    a = Pilot(battle_format="gen3ou", team=team_a, max_concurrent_battles=8,
              account_configuration=AccountConfiguration(f"A{tag}{stamp}"[:18], None),
              server_configuration=LocalhostServerConfiguration)
    b = Pilot(battle_format="gen3ou", team=team_b, max_concurrent_battles=8,
              account_configuration=AccountConfiguration(f"B{tag}{stamp}"[:18], None),
              server_configuration=LocalhostServerConfiguration)
    await a.battle_against(b, n_battles=n)
    return a.n_won_battles


def run_gauntlet(team_text: str, gauntlet_dir: str, games: int, out_path: str = None) -> list:
    results = []
    for i, (arche, name, opp) in enumerate(load_gauntlet(gauntlet_dir)):
        wins = asyncio.run(_match(team_text, opp, games, str(i)))
        lo, hi = wilson(wins, games)
        results.append({"archetype": arche, "opponent": name, "games": games, "wins": wins,
                        "winrate": wins / games, "ci95": [lo, hi]})
        print(f"{arche:>10} / {name:<24} {wins}/{games}  ({100 * wins / games:.0f}%, 95% CI {100 * lo:.0f}-{100 * hi:.0f}%)")
    if out_path:
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(results, f, indent=1)
    return results
