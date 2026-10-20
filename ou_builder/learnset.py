"""Every move a Pokemon can learn in ADV, in the order the Pokemon page shows them.

Three groups, top to bottom:
  1. the moves it is known to use: Smogon's newest monthly gen3ou stats (data/cache), most used first;
  2. "Moves": the rest that Showdown's teambuilder files as usable, A to Z;
  3. "Usually useless moves": what Showdown's teambuilder files under that heading, A to Z.
Groups 2 and 3 follow the teambuilder's own rules (MoveSearch.moveIsNotUseless in the Showdown client) as they apply in gen 3:
a status move is usable when it is on Showdown's list of good status moves, an attack under 75 power when it is on its list of good
weak moves, a charge-up or recharge attack never, any other attack unless it is on its list of bad strong moves; plus its handful of
special cases (Counter needs 65+ base HP, Selfdestruct only without Explosion, Hidden Power Fire only without Flamethrower or Fire Punch,
and so on). Abilities count when the species can have them, since the page shows no chosen set.

PP and descriptions come from data/movetext.json (made from the Showdown data files, gen 3 versions where they differ).
"""
from __future__ import annotations

import glob
import json
import os
from typing import Dict, List, Optional

from .ids import to_id

HP_TYPES = ["Bug", "Dark", "Dragon", "Electric", "Fighting", "Fire", "Flying", "Ghost", "Grass", "Ground", "Ice", "Poison",
            "Psychic", "Rock", "Steel", "Water"]
SPECIAL_TYPES = {"Fire", "Water", "Grass", "Electric", "Ice", "Psychic", "Dragon", "Dark"}

GOOD_STATUS = set("""acidarmor agility aromatherapy batonpass bellydrum bulkup calmmind curse destinybond detect disable dragondance
encore glare haze healbell lightscreen leechseed lovelykiss magiccoat memento milkdrink moonlight morningsun painsplit perishsong
protect recover reflect rest roar slackoff sleeppowder sleeptalk softboiled spikes spore substitute swordsdance synthesis tailglow
taunt thunderwave toxic transform trick whirlwind willowisp wish yawn""".split())
GOOD_WEAK = set("""bonemerang endeavor facade frustration iciclespear knockoff lowkick machpunch nightshade pursuit quickattack rapidspin
return rockblast seismictoss superfang weatherball""".split())
BAD_STRONG = set("""crushclaw dragonrush dreameater eggbomb futuresight hyperbeam hyperfang megakick mudshot spitup submission takedown
thrash triattack""".split())
NEVER = {"struggle", "chatter"}           # what Sketch cannot copy


def _abilities(sp) -> set:
    return {to_id(a) for a in (sp.get("abilities") or [])}


def usable(mid: str, sp: dict, moves: set, mv: Optional[dict], extra: dict) -> bool:
    """Showdown's moveIsNotUseless for gen 3."""
    ab = _abilities(sp)
    bs = sp.get("baseStats") or {}
    types = sp.get("types") or []
    special = {
        "fakeout": True,
        "solarbeam": bool(ab & {"drought", "chlorophyll"}),
        "dynamicpunch": False, "grasswhistle": False, "sing": False, "zapcannon": False,
        "aerialace": False,
        "ancientpower": "serenegrace" in ab or "powergem" not in moves,
        "counter": bs.get("hp", 0) >= 65,
        "headbutt": "serenegrace" in ab and "Normal" in types,
        "hiddenpowerelectric": "thunderpunch" not in moves and "thunderbolt" not in moves,
        "hiddenpowerfighting": "brickbreak" not in moves,
        "hiddenpowerfire": "firepunch" not in moves and "flamethrower" not in moves,
        "hiddenpowergrass": "gigadrain" not in moves,
        "hiddenpowerice": "icebeam" not in moves and "icepunch" not in moves,
        "hiddenpowerflying": "drillpeck" not in moves,
        "hiddenpowerbug": "megahorn" not in moves,
        "hiddenpowerpsychic": False,
        "hypnosis": "sleeppowder" not in moves,
        "icywind": False,
        "irondefense": "acidarmor" not in moves,
        "irontail": False,
        "jumpkick": "highjumpkick" not in moves,
        "leechlife": False,
        "petaldance": "owntempo" in ab,
        "poisonfang": "Poison" in types,
        "refresh": "aromatherapy" not in moves and "healbell" not in moves,
        "rocktomb": False,
        "selfdestruct": "explosion" not in moves,
        "shadowpunch": False,
        "steelwing": True,
        "stunspore": "thunderwave" not in moves,
        "teleport": False,
    }
    if mid in special:
        return special[mid]
    if mid.startswith("hiddenpower"):
        return True
    if not mv:
        return True
    if mv.get("category") == "Status":
        return mid in GOOD_STATUS
    if (mv.get("basePower") or 0) < 75:
        return mid in GOOD_WEAK
    if extra.get("charge"):
        return False
    if extra.get("recharge"):
        return False
    return mid not in BAD_STRONG


_CACHE: Dict[str, tuple] = {}


def _json(path: str):
    try:
        m = os.path.getmtime(path)
    except OSError:
        return None
    c = _CACHE.get(path)
    if c is None or c[0] != m:
        with open(path, encoding="utf-8") as fh:
            c = (m, json.load(fh))
        _CACHE[path] = c
    return c[1]


def smogon_moves(root: str, sid: str):
    """({move id: share of its sets}, file name) from the newest Smogon gen3ou chaos file."""
    from .usage3 import label, stats_path
    path = stats_path(root)
    if not path:
        return {}, ""
    d = _json(path) or {}
    for name, e in (d.get("data") or {}).items():
        if to_id(name) == sid:
            tot = sum((e.get("Abilities") or {}).values()) or float(e.get("Raw count") or 1)
            return {to_id(k): v / tot for k, v in (e.get("Moves") or {}).items() if to_id(k) and v > 0}, label(path)
    return {}, label(path)


def rows(root: str, sid: str, tour: Optional[dict] = None, ai: Optional[dict] = None) -> dict:
    """The Pokemon page's move list: {"file", "rows": [{id, name, type, cat, bp, acc, pp, desc, use, tour, ai, group}]}.
    group: "used" | "moves" | "useless". tour / ai: {move id: share} from the other two sources, shown beside Smogon's."""
    dex = _json(os.path.join(root, "data", "dex.json")) or {}
    text = _json(os.path.join(root, "data", "movetext.json")) or {}
    sp = (dex.get("species") or {}).get(sid)
    if not sp:
        return {"file": "", "rows": []}
    allm = dex.get("moves") or {}
    learn = set(sp.get("learnset") or [])
    if "sketch" in learn:
        learn |= {m for m in allm if m not in NEVER}
    if "hiddenpower" in learn:
        learn.discard("hiddenpower")
        learn |= {"hiddenpower" + t.lower() for t in HP_TYPES}
    use, fname = smogon_moves(root, sid)
    tour = tour or {}
    ai = ai or {}
    out = []
    for mid in learn:
        hp = mid.startswith("hiddenpower")
        mv = allm.get("hiddenpower" if hp else mid)
        if mv is None:
            continue
        ex = text.get("hiddenpower" if hp else mid) or {}
        if hp:
            t = next(x for x in HP_TYPES if x.lower() == mid[11:])
            name, typ, cat, bp = f"Hidden Power {t}", t, ("Special" if t in SPECIAL_TYPES else "Physical"), 70
        else:
            name, typ, cat, bp = mv["name"], mv["type"], mv["category"], mv.get("basePower") or 0
        acc = mv.get("accuracy")
        u = use.get(mid, 0.0)
        out.append({"id": mid, "name": name, "type": typ, "cat": cat, "bp": bp, "acc": acc if acc is not True else None,
                    "pp": ex.get("pp"), "desc": ex.get("desc", ""), "use": round(u, 4),
                    "tour": tour.get(mid), "ai": ai.get(mid),
                    "group": "used" if u >= 0.001 else ("moves" if usable(mid, sp, learn, mv, ex) else "useless")})
    order = {"used": 0, "moves": 1, "useless": 2}
    out.sort(key=lambda r: (order[r["group"]], -r["use"] if r["group"] == "used" else 0, r["id"]))
    return {"file": fname, "rows": out}
