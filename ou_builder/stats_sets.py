"""Turn usage-stat entries into concrete sets / combatants."""
from __future__ import annotations

from typing import Optional

from .calc import Combatant, combatant_from_set
from .dex import Dex
from .ids import to_id
from .sets import STATS, PokemonSet, hp_ivs_for


def parse_spread(key: str):
    nature, _, evs = key.partition(":")
    vals = [int(x) for x in evs.split("/")] if evs else [0] * 6
    vals = (vals + [0] * 6)[:6]
    return nature or "Serious", dict(zip(STATS, vals))


def standard_set(entry, n_moves: int = 4) -> PokemonSet:
    """The most common spread / item / ability / moves for a species. This is an
    'archetype' set for analysis, not a tuned competitive set."""
    nature, evs = "Serious", {s: 0 for s in STATS}
    spreads = entry.spreads(1)
    if spreads:
        nature, evs = parse_spread(spreads[0][0])
    items = entry.items(1)
    abil = entry.abilities(1)
    moves, seen_hp = [], False
    for mv, _ in entry.moves():
        if to_id(mv).startswith("hiddenpower"):
            if seen_hp:
                continue
            seen_hp = True
        moves.append(mv)
        if len(moves) >= n_moves:
            break
    s = PokemonSet(species=entry.name, item=items[0][0] if items else "",
                   ability=abil[0][0] if abil else "", nature=nature, evs=evs, moves=moves)
    for mv in moves:
        mid = to_id(mv)
        if mid.startswith("hiddenpower") and len(mid) > 11:
            s.ivs = hp_ivs_for(mid[11:])
    return s


def threat_combatant(dex: Dex, entry, min_frac: float = 0.08, max_moves: int = 8) -> Optional[Combatant]:
    """Combatant for a species as an *attacker*: top spread/item/ability, with every
    commonly-run damaging move on the move list (sets vary, so we take the union)."""
    if not dex.has_species(entry.name):
        return None
    base = standard_set(entry)
    try:
        c = combatant_from_set(dex, base)
    except KeyError:
        return None
    attacks, allm = [], []
    for mv, frac in entry.moves():
        if frac < min_frac and len(attacks) >= 3:
            break
        try:
            damaging = dex.is_damaging(mv)
        except KeyError:
            continue
        allm.append(mv)
        if damaging and len(attacks) < max_moves:
            attacks.append(mv)
    c.moves = attacks
    c.meta = {"usage": entry.usage, "all_moves": allm}
    return c
