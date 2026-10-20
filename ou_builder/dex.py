"""Gen 3 type chart + move/species lookup (data comes from data/dex.json,
produced from the real Pokemon Showdown data by node/dump_dex.js)."""
from __future__ import annotations

import json

from .ids import to_id

TYPES = ["Normal", "Fire", "Water", "Electric", "Grass", "Ice", "Fighting", "Poison", "Ground",
         "Flying", "Psychic", "Bug", "Rock", "Ghost", "Dragon", "Dark", "Steel"]

# Gen 2-5 chart, listed by attacking type.
_RAW = {
    "Normal": dict(se=[], nve=["Rock", "Steel"], imm=["Ghost"]),
    "Fire": dict(se=["Grass", "Ice", "Bug", "Steel"], nve=["Fire", "Water", "Rock", "Dragon"], imm=[]),
    "Water": dict(se=["Fire", "Ground", "Rock"], nve=["Water", "Grass", "Dragon"], imm=[]),
    "Electric": dict(se=["Water", "Flying"], nve=["Electric", "Grass", "Dragon"], imm=["Ground"]),
    "Grass": dict(se=["Water", "Ground", "Rock"],
                  nve=["Fire", "Grass", "Poison", "Flying", "Bug", "Dragon", "Steel"], imm=[]),
    "Ice": dict(se=["Grass", "Ground", "Flying", "Dragon"], nve=["Fire", "Water", "Ice", "Steel"], imm=[]),
    "Fighting": dict(se=["Normal", "Ice", "Rock", "Dark", "Steel"],
                     nve=["Poison", "Flying", "Psychic", "Bug"], imm=["Ghost"]),
    "Poison": dict(se=["Grass"], nve=["Poison", "Ground", "Rock", "Ghost"], imm=["Steel"]),
    "Ground": dict(se=["Fire", "Electric", "Poison", "Rock", "Steel"], nve=["Grass", "Bug"], imm=["Flying"]),
    "Flying": dict(se=["Grass", "Fighting", "Bug"], nve=["Electric", "Rock", "Steel"], imm=[]),
    "Psychic": dict(se=["Fighting", "Poison"], nve=["Psychic", "Steel"], imm=["Dark"]),
    "Bug": dict(se=["Grass", "Psychic", "Dark"],
                nve=["Fire", "Fighting", "Poison", "Flying", "Ghost", "Steel"], imm=[]),
    "Rock": dict(se=["Fire", "Ice", "Flying", "Bug"], nve=["Fighting", "Ground", "Steel"], imm=[]),
    "Ghost": dict(se=["Psychic", "Ghost"], nve=["Dark", "Steel"], imm=["Normal"]),
    "Dragon": dict(se=["Dragon"], nve=["Steel"], imm=[]),
    "Dark": dict(se=["Psychic", "Ghost"], nve=["Fighting", "Dark", "Steel"], imm=[]),
    "Steel": dict(se=["Ice", "Rock"], nve=["Fire", "Water", "Electric", "Steel"], imm=[]),
}
CHART = {a: {d: 1.0 for d in TYPES} for a in TYPES}
for _a, _r in _RAW.items():
    for _d in _r["se"]:
        CHART[_a][_d] = 2.0
    for _d in _r["nve"]:
        CHART[_a][_d] = 0.5
    for _d in _r["imm"]:
        CHART[_a][_d] = 0.0

# In Gen 3, physical/special is decided by the move's TYPE, not the move.
PHYSICAL_TYPES = {"Normal", "Fighting", "Flying", "Ground", "Rock", "Bug", "Ghost", "Poison", "Steel"}

BP_OVERRIDES = {"return": 102, "frustration": 0, "magnitude": 71, "eruption": 150,
                "waterspout": 150, "facade": 70, "reversal": 0, "flail": 0, "lowkick": 0}


def effectiveness(atk_type: str, def_types) -> float:
    m = 1.0
    for t in def_types:
        m *= CHART[atk_type][t]
    return m


class Dex:
    def __init__(self, species: dict, moves: dict):
        self.species = species
        self.moves = {mid: self._norm_move(mid, m) for mid, m in moves.items()}
        # Showdown stores one generic "Hidden Power"; make one entry per type (70 BP, type-based split).
        base = moves.get("hiddenpower")
        if base:
            for t in TYPES:
                mid = "hiddenpower" + t.lower()
                if t != "Normal" and mid not in self.moves:
                    m = dict(base)
                    m["name"] = f"Hidden Power {t}"
                    self.moves[mid] = self._norm_move(mid, m)

    @classmethod
    def load(cls, path: str) -> "Dex":
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        return cls(d["species"], d["moves"])

    @staticmethod
    def _norm_move(mid: str, m: dict) -> dict:
        m = dict(m)
        m["id"] = mid
        bp = m.get("basePower", 0) or 0
        cat = m.get("category", "Status")
        if mid.startswith("hiddenpower") and len(mid) > 11:
            m["type"] = mid[11:].capitalize()
            bp = 70
            cat = "Physical"
        bp = BP_OVERRIDES.get(mid, bp)
        if cat != "Status":
            cat = "Physical" if m["type"] in PHYSICAL_TYPES else "Special"
        m["basePower"], m["category"] = bp, cat
        return m

    def has_species(self, name: str) -> bool:
        return to_id(name) in self.species

    def get_species(self, name: str) -> dict:
        try:
            return self.species[to_id(name)]
        except KeyError:
            raise KeyError(f"Species not in dex: {name!r}") from None

    def get_move(self, name: str) -> dict:
        try:
            return self.moves[to_id(name)]
        except KeyError:
            raise KeyError(f"Move not in dex: {name!r}") from None

    def is_damaging(self, name: str) -> bool:
        return self.get_move(name)["category"] != "Status"
