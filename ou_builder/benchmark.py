"""Fixed sparring partners: a fairer score than the raw win rate.

On the ladder, who a team happens to face is luck: one team meets Noland five times, another never does. The raw win rate mixes that
luck into the score. The sparring partner (Norman, the neutral bot) never changes style, so a team's or a
bot's results against them can be compared directly. The benchmark score is the AVERAGE of the win rate against each partner (each
partner counts equally, however often they happened to meet), over the partners it has played at least MIN_VS times.

Used in three places: the review (a table per team and per bot), the live evolution (a team or bot that is about to be retired for
losing but is at or above 50% on this score is kept: its losses came from who it faced), and runs\\benchmark.md."""
from __future__ import annotations

import re
from collections import defaultdict
from typing import Dict, Iterable, Optional

from .ids import to_id

SPARRING = ("norman",)     # the fixed opponents results are compared against. Edit here, or `evolve --sparring a,b,c`


def set_sparring(names) -> list:
    """Replace the sparring partners (names of bots in brain.PERSONAS; unknown ones are ignored; at least MIN_PARTNERS are needed)."""
    global SPARRING
    from .brain import PERSONAS
    keep = tuple(dict.fromkeys(n for n in names if n in PERSONAS))
    if len(keep) >= MIN_PARTNERS:
        SPARRING = keep
    return list(SPARRING)
MIN_VS = 3               # games against one partner before it counts in the average
MIN_PARTNERS = 1         # partners needed for a score
RESCUE_GAMES = 12        # sparring games (in total) before a score may save a team from being retired


def opp_label(g: dict) -> str:
    """The persona of the opponent in a logged game: the logged one, else worked out from its Showdown name (BotNoland, BotNoland2 ...)."""
    lab = g.get("opp_persona")
    if lab:
        return lab
    name = to_id(g.get("opponent") or "")
    if not name.startswith("bot"):
        return ""
    from .brain import PERSONAS, bot_name
    table = {to_id(bot_name(p)): p for p in PERSONAS}
    name = re.sub(r"[2-5]$", "", name) if name not in table else name
    return table.get(name, "")


def result_score(g: dict) -> Optional[float]:
    if g.get("mirror"):
        return None
    if g.get("result") == "draw" or (g.get("result") is None and g.get("won") is None):
        return 0.5
    return 1.0 if g.get("won") else 0.0


def new_table() -> Dict[str, Dict[str, list]]:
    return defaultdict(lambda: defaultdict(lambda: [0.0, 0]))


def add(table, g: dict, key: str = "team") -> None:
    """Count one logged game (a dict like the lines of games.jsonl) into `table`."""
    opp = opp_label(g)
    sc = result_score(g)
    if opp not in SPARRING or sc is None or not g.get(key) or g.get("persona") == opp:
        return
    c = table[g[key]][opp]
    c[0] += sc
    c[1] += 1


def tally(games: Iterable[dict], key: str = "team") -> Dict[str, Dict[str, list]]:
    """key ('team' or 'persona') -> partner -> [score sum, games]."""
    out = new_table()
    for g in games:
        add(out, g, key)
    return out


def rescue(table, name: str) -> Optional[tuple]:
    """(score, games) if `name` has enough sparring games and a benchmark score of at least 50%, else None."""
    per = table.get(name)
    if not per:
        return None
    sc = score(per)
    n = total_games(per)
    return (sc, n) if sc is not None and n >= RESCUE_GAMES and sc >= 0.5 else None


def score(per_partner: Dict[str, list]) -> Optional[float]:
    rates = [s / n for s, n in per_partner.values() if n >= MIN_VS]
    if len(rates) < MIN_PARTNERS:
        return None
    return sum(rates) / len(rates)


def total_games(per_partner: Dict[str, list]) -> int:
    return sum(n for _, n in per_partner.values())


def report(games: list, min_games: int = 6) -> str:
    games = list(games)
    return report_tables(tally(games, "persona"), tally(games, "team"), min_games)


def report_tables(by_persona, by_team, min_games: int = 6) -> str:
    out = ["# Benchmark: results against the fixed sparring partners", "",
           f"Partners: {', '.join(SPARRING)}. Score = the average of the win rate against each partner (each counts equally), "
           f"using partners with at least {MIN_VS} games. Ties count half.", ""]
    for t, title in ((by_persona, "Bots"), (by_team, "Teams")):
        rows = []
        for name, per in t.items():
            if total_games(per) < min_games:
                continue
            sc = score(per)
            cells = " | ".join(f"{100 * per[p][0] / per[p][1]:.0f}% ({per[p][1]})" if per[p][1] else "-" for p in SPARRING)
            rows.append((-1 if sc is None else sc, name, cells, total_games(per)))
        rows.sort(reverse=True)
        out += [f"## {title}", "", "| " + title[:-1] + " | " + " | ".join(SPARRING) + " | Benchmark score | Games |",
                "|---|" + "---|" * (len(SPARRING) + 2)]
        for sc, name, cells, n in rows[:60]:
            out.append(f"| {name} | {cells} | {'-' if sc < 0 else f'{100 * sc:.0f}%'} | {n} |")
        if not rows:
            out.append("| (no games against the sparring partners yet) |" + " |" * (len(SPARRING) + 2))
        out.append("")
    return "\n".join(out)
