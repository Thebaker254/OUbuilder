"""Gen 3 damage calculator (singles). Pure Python so the analysis loop has no
subprocess overhead. Covers the mechanics that matter for threat-matrix work;
see README "Known simplifications"."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from .dex import Dex, effectiveness
from .ids import to_id
from .sets import STATS, PokemonSet

NATURES = {
    "Hardy": None, "Docile": None, "Serious": None, "Bashful": None, "Quirky": None,
    "Lonely": ("atk", "def"), "Brave": ("atk", "spe"), "Adamant": ("atk", "spa"), "Naughty": ("atk", "spd"),
    "Bold": ("def", "atk"), "Relaxed": ("def", "spe"), "Impish": ("def", "spa"), "Lax": ("def", "spd"),
    "Timid": ("spe", "atk"), "Hasty": ("spe", "def"), "Jolly": ("spe", "spa"), "Naive": ("spe", "spd"),
    "Modest": ("spa", "atk"), "Mild": ("spa", "def"), "Quiet": ("spa", "spe"), "Rash": ("spa", "spd"),
    "Calm": ("spd", "atk"), "Gentle": ("spd", "def"), "Sassy": ("spd", "spe"), "Careful": ("spd", "spa"),
}

FIXED = {"seismictoss": "level", "nightshade": "level", "dragonrage": 40, "sonicboom": 20}
SELFKO = {"explosion", "selfdestruct"}
# Moves that depend on prediction or on the user's own HP. They are never counted as an "answer" to a Pokemon in the
# team analysis: Focus Punch moves last and fails if the user is hit; Reversal/Flail need very low HP (Endure + Salac).
CONDITIONAL = {"focuspunch", "reversal", "flail"}
TYPE_ITEMS = {"charcoal": "Fire", "mysticwater": "Water", "magnet": "Electric", "miracleseed": "Grass",
              "nevermeltice": "Ice", "blackbelt": "Fighting", "poisonbarb": "Poison", "softsand": "Ground",
              "sharpbeak": "Flying", "twistedspoon": "Psychic", "silverpowder": "Bug", "hardstone": "Rock",
              "spelltag": "Ghost", "dragonfang": "Dragon", "blackglasses": "Dark", "metalcoat": "Steel",
              "silkscarf": "Normal"}
ABSORB = {"levitate": "Ground", "voltabsorb": "Electric", "waterabsorb": "Water", "flashfire": "Fire"}


def compute_stats(base: dict, ivs: dict, evs: dict, level: int, nature: str) -> dict:
    out = {}
    nat = NATURES.get(nature)
    for s in STATS:
        core = (2 * base[s] + ivs.get(s, 31) + evs.get(s, 0) // 4) * level // 100
        if s == "hp":
            out[s] = 1 if base[s] == 1 else core + level + 10
        else:
            v = core + 5
            if nat:
                if s == nat[0]:
                    v = v * 110 // 100
                elif s == nat[1]:
                    v = v * 90 // 100
            out[s] = v
    return out


@dataclass
class Combatant:
    species: str
    types: list
    stats: dict
    level: int = 100
    ability: str = ""
    item: str = ""
    moves: list = field(default_factory=list)
    boosts: dict = field(default_factory=dict)
    status: str = ""
    meta: dict = field(default_factory=dict)

    @property
    def hp(self) -> int:
        return self.stats["hp"]


def combatant_from_set(dex: Dex, s: PokemonSet) -> Combatant:
    sp = dex.get_species(s.species)
    stats = compute_stats(sp["baseStats"], s.ivs, s.evs, s.level, s.nature)
    ability = s.ability or (sp["abilities"][0] if sp.get("abilities") else "")
    return Combatant(sp["name"], list(sp["types"]), stats, s.level, ability, s.item, list(s.moves))


@dataclass
class Field:
    weather: str = ""        # "rain" | "sun" | ""
    reflect: bool = False     # screens on the defender's side
    light_screen: bool = False


@dataclass
class DamageResult:
    move: str
    min: int
    max: int
    min_pct: float
    max_pct: float
    eff: float = 1.0
    note: str = ""


def flail_power(hp_frac: float) -> int:
    """Gen 3 Flail/Reversal base power from the user's remaining HP (p = 48 * current / max)."""
    p = int(48 * max(0.0, hp_frac))
    p = max(p, 1)
    return 200 if p <= 1 else 150 if p <= 4 else 100 if p <= 9 else 80 if p <= 16 else 40 if p <= 32 else 20


def _boost(stat: int, n: int) -> int:
    return stat * (2 + n) // 2 if n >= 0 else stat * 2 // (2 - n)


def damage(att: Combatant, dfn: Combatant, move_name: str, dex: Dex,
           fld: Optional[Field] = None) -> DamageResult:
    fld = fld or Field()
    mv = dex.get_move(move_name)
    name, mtype, bp, cat, mid = mv["name"], mv["type"], mv["basePower"], mv["category"], mv["id"]

    def res(lo, hi, eff=1.0, note=""):
        return DamageResult(name, lo, hi, 100.0 * lo / dfn.hp, 100.0 * hi / dfn.hp, eff, note)

    if cat == "Status":
        return res(0, 0, note="status")
    eff = effectiveness(mtype, dfn.types)
    if eff == 0:
        return res(0, 0, 0.0, "immune")
    dab, aab = to_id(dfn.ability), to_id(att.ability)
    if ABSORB.get(dab) == mtype:
        return res(0, 0, 0.0, f"absorbed ({dfn.ability})")
    if dab == "wonderguard" and eff <= 1:
        return res(0, 0, 0.0, "wonder guard")
    if mid in FIXED:
        v = FIXED[mid]
        dmg = att.level if v == "level" else v
        return res(dmg, dmg)
    if mid in ("reversal", "flail") and bp <= 0:
        bp = flail_power(att.meta.get("hp_frac", 1.0))
    if bp <= 0:
        return res(0, 0, note="variable power not modelled")

    physical = cat == "Physical"
    ak, dk = ("atk", "def") if physical else ("spa", "spd")
    a = _boost(att.stats[ak], att.boosts.get(ak, 0))
    d = _boost(dfn.stats[dk], dfn.boosts.get(dk, 0))
    aitem, ditem = to_id(att.item), to_id(dfn.item)
    asp, dsp = to_id(att.species), to_id(dfn.species)

    if physical:
        if aab in ("hugepower", "purepower"):
            a *= 2
        if aab == "hustle":
            a = a * 3 // 2
        if aab == "guts" and att.status:
            a = a * 3 // 2
        if aitem == "choiceband":
            a = a * 3 // 2
        if aitem == "thickclub" and asp in ("marowak", "cubone"):
            a *= 2
        if dab == "marvelscale" and dfn.status:
            d = d * 3 // 2
        if ditem == "metalpowder" and dsp == "ditto":
            d *= 2
    else:
        if aitem == "lightball" and asp == "pikachu":
            a *= 2
        if aitem == "souldew" and asp in ("latios", "latias"):
            a = a * 3 // 2
        if aitem == "deepseatooth" and asp == "clamperl":
            a *= 2
        if ditem == "souldew" and dsp in ("latios", "latias"):
            d = d * 3 // 2
        if ditem == "deepseascale" and dsp == "clamperl":
            d *= 2
    if dab == "thickfat" and mtype in ("Fire", "Ice"):
        a //= 2
    if mid in SELFKO:
        d = max(1, d // 2)
    if TYPE_ITEMS.get(aitem) == mtype:
        bp = bp * 110 // 100
    d = max(1, d)

    base = (2 * att.level // 5 + 2) * bp * a // d // 50
    if att.status == "brn" and physical and aab != "guts":
        base //= 2
    if (fld.reflect and physical) or (fld.light_screen and not physical):
        base //= 2
    if fld.weather == "rain":
        base = base * 3 // 2 if mtype == "Water" else base // 2 if mtype == "Fire" else base
    elif fld.weather == "sun":
        base = base * 3 // 2 if mtype == "Fire" else base // 2 if mtype == "Water" else base
    base += 2
    if mtype in att.types:
        base = base * 3 // 2
    for t in dfn.types:
        mult = effectiveness(mtype, [t])
        if mult == 2:
            base *= 2
        elif mult == 0.5:
            base //= 2
    hi = max(1, base)
    lo = max(1, base * 85 // 100)
    return res(lo, hi, eff)


def all_damage(att: Combatant, dfn: Combatant, dex: Dex, moves=None, fld=None) -> list:
    out = []
    for m in (moves if moves is not None else att.moves):
        try:
            out.append(damage(att, dfn, m, dex, fld))
        except KeyError:
            continue
    return out


def best_damage(att: Combatant, dfn: Combatant, dex: Dex, moves=None, fld=None) -> DamageResult:
    results = all_damage(att, dfn, dex, moves, fld)
    if not results:
        return DamageResult("-", 0, 0, 0.0, 0.0)
    return max(results, key=lambda r: (r.max_pct, r.min_pct))


def speed_cmp(a: Combatant, b: Combatant) -> int:
    """1 if a is faster, -1 if slower, 0 on a speed tie."""
    sa, sb = a.stats["spe"], b.stats["spe"]
    return (sa > sb) - (sa < sb)


def type_multiplier(types, ability: str, atk_type: str) -> float:
    if ABSORB.get(to_id(ability)) == atk_type:
        return 0.0
    return effectiveness(atk_type, types)
