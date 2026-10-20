"""Lead selection: which of the six goes in slot 1.

The anchor is NOT automatically the lead. A lead is judged by how it performs against the most
common threats it will actually face on turn 1 (usage-weighted matchup value), plus a few
well-known lead jobs: setting Spikes, Taunt, trapping, and moving first. Mons whose main job is
to come in later (Rest/Wish users, Explosion users, bulky sweepers) are nudged down.

This is a heuristic. Arena results decide whether it helps.
"""
from __future__ import annotations

from .calc import to_id


LEAD_MOVE_BONUS = {"spikes": 0.10, "taunt": 0.04, "rapidspin": 0.02, "toxic": 0.01}
TRAPPERS = {"magnezone", "dugtrio", "wobbuffet", "wynaut", "diglett", "magneton"}   # Gen 3: Magnet Pull / Arena Trap / Shadow Tag
LATE_MOVES = {"rest": -0.04, "wish": -0.03, "endure": -0.03, "bellydrum": -0.03,
              "swordsdance": -0.02, "calmmind": -0.03, "bulkup": -0.03}
LATE_ABILITIES = {"truant": -0.20}


def lead_scores(team: list, rows: list) -> list:
    """Return [(score, name, why)] sorted best-first. `rows` is analysis.threat_matrix output."""
    tot = sum(r["usage"] for r in rows) or 1.0
    spe = sorted((m.comb.stats.get("spe", 0) for m in team))
    out = []
    for m in team:
        base = sum(r["usage"] * r["cells"][m.name].value for r in rows if m.name in r["cells"]) / tot
        moves = {to_id(x) for x in m.pset.moves}
        bonus, why = 0.0, []
        for mv, b in LEAD_MOVE_BONUS.items():
            if mv in moves:
                bonus += b
                why.append(f"+{mv}")
        for mv, b in LATE_MOVES.items():
            if mv in moves:
                bonus += b
                why.append(f"{mv}")
        if to_id(m.comb.ability) in {"arenatrap", "magnetpull", "shadowtag"} or to_id(m.name) in TRAPPERS:
            bonus += 0.04
            why.append("+trapper")
        bonus += LATE_ABILITIES.get(to_id(m.comb.ability), 0.0)
        if "explosion" in moves or "selfdestruct" in moves:
            bonus -= 0.02
            why.append("boom")
        rank = spe.index(m.comb.stats.get("spe", 0)) / max(1, len(spe) - 1)   # 0 slowest .. 1 fastest
        bonus += 0.05 * rank
        out.append((base + bonus, m.name, ", ".join(why)))
    out.sort(key=lambda x: -x[0])
    return out


def choose_lead(team: list, rows: list, mode: str = "auto", anchor: str = "") -> tuple:
    """Return (ordered_team, note). mode: "auto" | "anchor" | a Pokemon name."""
    scores = lead_scores(team, rows)
    by_name = {to_id(m.name): m for m in team}
    mode = (mode or "auto").strip()
    if to_id(mode) == "anchor" and anchor:
        pick, how = anchor, "anchor forced as lead"
    elif to_id(mode) in by_name:
        pick, how = by_name[to_id(mode)].name, "lead chosen by you"
    else:
        pick, how = scores[0][1], "lead chosen automatically"
    ordered = [m for m in team if m.name == pick] + [m for m in team if m.name != pick]
    # Back line: strongest first after the lead (rough switch-in priority), anchor wherever it lands.
    rest = ordered[1:]
    sc = {n: s for s, n, _ in scores}
    rest.sort(key=lambda m: -sc.get(m.name, 0))
    ordered = [ordered[0]] + rest
    table = "; ".join(f"{n} {s:.2f}" + (f" ({w})" if w else "") for s, n, w in scores)
    return ordered, f"Lead: {pick} ({how}). Lead scores: {table}."


def order_sets(psets: list, dex, threats: list) -> list:
    """Reorder bare PokemonSets (no Member objects) by lead score. Used when a team is rebuilt from text."""
    from .analysis import member_from_set, threat_matrix
    mem = [member_from_set(dex, p, "team") for p in psets]
    rows = threat_matrix(mem, threats, dex)
    ordered, _ = choose_lead(mem, rows, "auto")
    return [m.pset for m in ordered]
