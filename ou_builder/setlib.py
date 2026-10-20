"""Library of real, coherent ladder sets (e.g. a pokepast.es dump of common spreads).

Used three ways:
  * every species' sets become the *variants* a threat can be (so a wall must handle
    Tyranitar's Dragon Dance AND special sets, not one averaged-together set);
  * teammates are real sets, chosen by how well they match ladder usage;
  * your anchor's alternative sets are compared against the current team.
"""
from __future__ import annotations

import os
from typing import Optional

from .ids import to_id
from .sets import PokemonSet, parse_set
from .stats_sets import parse_spread

DEFAULT_URL = "https://pokepast.es/4d92909cd1e51d78/raw"


class SetLibrary:
    def __init__(self):
        self.by_species: dict = {}
        self.skipped: list = []
        self.unknown_species: dict = {}
        self.unknown_moves: dict = {}

    @property
    def n_sets(self) -> int:
        return sum(len(v) for v in self.by_species.values())

    def sets_for(self, species: str) -> list:
        return self.by_species.get(to_id(species), [])

    def add(self, s: PokemonSet) -> None:
        self.by_species.setdefault(s.species_id, []).append(s)

    @classmethod
    def from_text(cls, text: str, dex=None) -> "SetLibrary":
        lib = cls()
        blocks, cur = [], []
        for raw in text.splitlines():
            if raw.strip().startswith("==="):
                continue
            if raw.strip():
                cur.append(raw)
            elif cur:
                blocks.append("\n".join(cur))
                cur = []
        if cur:
            blocks.append("\n".join(cur))
        for b in blocks:
            try:
                s = parse_set(b)
            except Exception:
                lib.skipped.append(b.splitlines()[0][:60])
                continue
            if not s.moves:
                lib.skipped.append(b.splitlines()[0][:60])
                continue
            if dex is not None:
                if not dex.has_species(s.species):
                    lib.unknown_species[s.species] = lib.unknown_species.get(s.species, 0) + 1
                    continue
                for m in s.moves:
                    if to_id(m) not in dex.moves:
                        lib.unknown_moves[m] = lib.unknown_moves.get(m, 0) + 1
            lib.add(s)
        return lib

    @classmethod
    def from_file(cls, path: str, dex=None) -> "SetLibrary":
        with open(path, encoding="utf-8") as f:
            return cls.from_text(f.read(), dex)

    def summary(self) -> str:
        return f"{self.n_sets} sets across {len(self.by_species)} species"


def usage_match(sets: list, entry) -> list:
    """How well each library set agrees with ladder usage (moves + item + nature); 0 for all when there is no usage entry."""
    if entry is None:
        return [0.0] * len(sets)
    mv = {to_id(m): f for m, f in entry.moves()}
    it = {to_id(i): f for i, f in entry.items()}
    sp = entry.spreads(1)
    top_nature = parse_spread(sp[0][0])[0] if sp else None
    return [sum(mv.get(to_id(m), 0.0) for m in s.moves) + it.get(to_id(s.item), 0.0) + (0.5 if s.nature == top_nature else 0.0)
            for s in sets]


def best_matching_set(sets: list, entry) -> PokemonSet:
    """The library set that best agrees with ladder usage (moves + item + nature)."""
    sc = usage_match(sets, entry)
    return sets[max(range(len(sets)), key=lambda i: sc[i])]


# ----------------------------------------------------------------------------- set variety
# The team builders used to take best_matching_set every time, so a species always came with the same set. pick_set still prefers sets
# that look like what people play (a set whose usage match is 1 point lower is e^(-1/0.75) = 0.26 times as likely), and on top of that a
# set that has been handed out often recently is less likely (weight / (1 + times picked), remembered in runs/set_picks.json), so the
# good sets take turns instead of one winning every time. VARIETY = False brings back the old fixed choice.
VARIETY = True
TEMPERATURE = 0.75
PICKS_PATH = os.path.join("runs", "set_picks.json")
_picks = None


def _set_key(s: PokemonSet) -> str:
    return to_id(s.species) + "|" + ",".join(sorted(to_id(m) for m in s.moves)) + "|" + to_id(s.item)


def _load_picks() -> dict:
    global _picks
    if _picks is None:
        try:
            import json
            with open(PICKS_PATH, encoding="utf-8") as f:
                _picks = json.load(f)
        except (OSError, ValueError):
            _picks = {}
    return _picks


def _save_picks():
    try:
        import json
        os.makedirs(os.path.dirname(PICKS_PATH) or ".", exist_ok=True)
        with open(PICKS_PATH, "w", encoding="utf-8") as f:
            json.dump(_picks, f)
    except OSError:
        pass


def remember_sets(sets) -> None:
    """Count these sets as handed out (call it for the sets that actually went into a team)."""
    picks = _load_picks()
    for s in sets:
        picks[_set_key(s)] = picks.get(_set_key(s), 0) + 1
    _save_picks()


def pick_set(sets: list, entry=None, rng=None, remember: bool = False) -> PokemonSet:
    """A library set for a team: usually one that matches usage well, but not the same one every time (see above)."""
    import math
    import random as _r
    if not sets:
        raise ValueError("no sets")
    if len(sets) == 1 or not VARIETY:
        return best_matching_set(sets, entry) if entry is not None else sets[0]
    rng = rng or _r
    sc = usage_match(sets, entry)
    top = max(sc)
    picks = _load_picks()
    w = [math.exp((x - top) / TEMPERATURE) / (1.0 + picks.get(_set_key(s), 0)) for s, x in zip(sets, sc)]
    s = rng.choices(sets, weights=w)[0]
    if remember:
        picks[_set_key(s)] = picks.get(_set_key(s), 0) + 1
        _save_picks()
    return s


def fetch_sets(urls: list, path: str) -> str:
    """Download one or more pokepast.es pastes (raw text) into a single library file."""
    from .stats import _download
    parts = []
    for u in urls:
        u = u.strip()
        if "pokepast.es" in u and not u.rstrip("/").endswith("/raw"):
            u = u.rstrip("/") + "/raw"
        parts.append(_download(u).decode("utf-8", errors="replace").replace("\r\n", "\n"))
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n\n".join(parts))
    return path
