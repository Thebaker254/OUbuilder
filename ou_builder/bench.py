"""bench-brain: pit two decision-makers against each other offline (no server needed).

Every pairing of two teams is played with each brain on each side, so team strength cancels out and the
win rate shows the brain difference. Draws (turn cap) count as half."""
from __future__ import annotations

import glob
import os
import random
import time
from dataclasses import replace
from typing import List, Optional

from .brain import PERSONAS
from .dex import Dex
from .sets import clean_team_text, parse_team
from .sim import Battle, brain_player, random_player


def load_teams(folder: str) -> List[tuple]:
    out = []
    for f in sorted(glob.glob(os.path.join(folder, "*.txt"))):
        text = clean_team_text(open(f, encoding="utf-8").read())[0]
        if len(parse_team(text)) >= 2:
            out.append((os.path.splitext(os.path.basename(f))[0], text))
    return out


def make_player(spec: str, dex: Dex, rng: random.Random):
    """spec: a persona name ('greedy', 'legacy', ...), optionally 'name:depth' or 'name:depth:predict' (e.g. greedy:3 or greedy:2:0), or 'random'."""
    if spec == "random":
        return random_player(rng)
    name, *opts = spec.split(":")        # e.g. greedy:3  or  greedy:2:0.0 (depth 2, predict weight 0)
    p = PERSONAS[name]
    if opts and opts[0]:
        p = replace(p, depth=int(opts[0]))
    if len(opts) > 1 and opts[1]:
        p = replace(p, predict=float(opts[1]))
    return brain_player(dex, p, rng)


def run_bench(dex: Dex, teams: List[tuple], a: str, b: str, games: int, seed: int = 1, max_turns: int = 300,
              progress=print) -> dict:
    rng = random.Random(seed)
    if len(teams) < 2:
        raise SystemExit("Need at least 2 team files to benchmark.")
    pairs = [(i, j) for i in range(len(teams)) for j in range(len(teams)) if i != j]
    rng.shuffle(pairs)
    score_a, n, wins_a, wins_b, draws = 0.0, 0, 0, 0, 0
    turns = []
    t0 = time.time()
    k = 0
    while n < games:
        i, j = pairs[k % len(pairs)]
        k += 1
        for a_side in (0, 1):                      # same teams, brains swapped, so team strength cancels
            if n >= games:
                break
            pa, pb = make_player(a, dex, rng), make_player(b, dex, rng)
            players = [pa, pb] if a_side == 0 else [pb, pa]
            res = Battle(dex, teams[i][1], teams[j][1], players[0], players[1], rng, max_turns).run()
            n += 1
            turns.append(res.turns)
            if res.winner == -1:
                draws += 1
                score_a += 0.5
            elif res.winner == a_side:
                wins_a += 1
                score_a += 1
            else:
                wins_b += 1
            if n % 10 == 0:
                progress(f"  {n}/{games} games | {a}: {wins_a}  {b}: {wins_b}  draws: {draws} | {time.time() - t0:.0f}s")
    return {"a": a, "b": b, "games": n, "a_wins": wins_a, "b_wins": wins_b, "draws": draws,
            "a_score": score_a / n, "avg_turns": sum(turns) / len(turns), "seconds": time.time() - t0}


def report(r: dict) -> str:
    n = r["games"]
    p = r["a_score"]
    se = (p * (1 - p) / n) ** 0.5
    return (f"{r['a']} vs {r['b']}: {r['a_wins']}-{r['b_wins']} ({r['draws']} draws) over {n} games, "
            f"{r['a']} score {p * 100:.0f}% (+/- {196 * se:.0f}% at 95%), avg {r['avg_turns']:.0f} turns, {r['seconds']:.0f}s.")


def random_teams(stats, dex: Dex, n: int, seed: int = 1, size: int = 6) -> List[tuple]:
    """Teams of random usage-ranked species with their standard sets (for testing without team files)."""
    from .sets import format_team
    from .stats_sets import standard_set
    rng = random.Random(seed)
    pool = [e for e in stats.ranked(60) if dex.has_species(e.name)]
    out = []
    for k in range(n):
        picks = rng.sample(pool, min(size, len(pool)))
        try:
            out.append((f"rnd{k + 1}", format_team([standard_set(e) for e in picks])))
        except Exception:
            continue
    return out
