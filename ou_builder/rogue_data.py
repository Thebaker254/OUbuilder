"""Roguelike data: the Pokemon sheet (rogue_pokemon.csv), the item list, and the PP rules for moves.

Everything a person might want to tweak is a plain constant at the top of rogue_game.py or here (move odds, prices)."""
from __future__ import annotations

import csv
import math
import os
from typing import Dict, List, Optional

from .ids import to_id

HERE = os.path.dirname(os.path.abspath(__file__))
AREAS = ["Grass", "Forest", "Mountain", "Cave", "Lake", "Ocean", "Town", "Desert"]

# the sheet's short names -> the names Showdown knows
SHOWDOWN_NAMES = {"Deoxys-S": "Deoxys-Speed", "Deoxys-D": "Deoxys-Defense", "Deoxys-A": "Deoxys-Attack"}


# --------------------------------------------------------------------------- Pokemon sheet

def load_pokemon(path: Optional[str] = None) -> List[dict]:
    """[{name, showdown, cost, special, areas}] from the sheet. Skipped: BAN, rows without a cost, 'Unknown', M-Blaziken (not Gen 3).
    The 'Starter' column is ignored. 'Special' marks boss Pokemon."""
    path = path or os.path.join(HERE, "rogue_pokemon.csv")
    out = []
    with open(path, encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            name, cost = (r.get("Pokemon") or "").strip(), (r.get("Cost") or "").strip()
            if not name or name == "Unknown" or name.startswith("M-") or not cost.isdigit():
                continue
            areas = [a for a in AREAS if (r.get(a) or "").strip() == "1"]
            special = (r.get("Special") or "").strip() == "1"
            if not areas and not special:
                continue                                   # lives nowhere (Abra): never appears
            out.append({"name": name, "showdown": SHOWDOWN_NAMES.get(name, name), "cost": int(cost),
                        "special": special, "areas": areas})
    return out


# --------------------------------------------------------------------------- moves

def move_weight(pp: int) -> float:
    """How likely a move is to turn up (a relative weight): 5 PP -> 1, 40 PP -> 70, smooth in between."""
    pp = max(5, min(40, int(pp)))
    return 70.0 ** ((pp - 5) / 35.0)


def move_price(pp: int) -> int:
    """Shop price of a move: 40 PP -> $2 ... 5 PP -> $10."""
    pp = max(5, min(40, int(pp)))
    return int(round(10 - (pp - 5) * 8 / 35.0))


NOT_MOVES = {"struggle", "sketch", "mirrormove", "metronome", "mimic"}    # leave out: copy/random moves behave oddly in a single-move roguelike


def load_moves(dex) -> Dict[str, dict]:
    """{id: {id, name, type, category, bp, pp}} for every move the shop may offer. PP comes from the dex (re-run node/dump_dex.js
    to get it) or, failing that, from poke-env's Gen 3 data."""
    fallback = None
    out = {}
    for mid, m in dex.moves.items():
        if mid.startswith("hiddenpower") or mid in NOT_MOVES:
            continue
        pp = m.get("pp")
        if pp is None:
            if fallback is None:
                fallback = _poke_env_pp()
            pp = fallback.get(mid)
        if pp is None:
            raise SystemExit("The move list has no PP. Re-run:  node node/dump_dex.js data/dex.json  (it now includes PP), "
                             "or install poke-env.")
        out[mid] = {"id": mid, "name": m.get("name", mid), "type": m["type"], "category": m["category"],
                    "bp": int(m.get("basePower", 0) or 0), "pp": int(pp)}
    return out


def _poke_env_pp() -> Dict[str, int]:
    try:
        from poke_env.data import GenData
        return {k: int(v["pp"]) for k, v in GenData.from_gen(3).moves.items() if "pp" in v}
    except Exception:
        return {}


# --------------------------------------------------------------------------- items

# Battle items that exist by Gen 5 and do something in a Gen 3 battle. Left out on purpose: Choice items, mail, and items that only
# help one species (Light Ball, Thick Club, Soul Dew ...).
_ITEMS = """
leftovers|Restores 1/16 of max HP each turn.
blacksludge|Poison types heal 1/16 each turn; others lose 1/8.
shellbell|Heals 1/8 of the damage dealt.
sitrusberry|Heals 30 HP at half HP (once).
oranberry|Heals 10 HP when low (once).
lumberry|Cures any status (once).
persimberry|Cures confusion (once).
cheriberry|Cures paralysis (once).
chestoberry|Cures sleep (once).
pechaberry|Cures poison (once).
rawstberry|Cures a burn (once).
aspearberry|Cures freezing (once).
mintberry|Cures sleep (once).
iceberry|Cures a burn (once).
burntberry|Cures freezing (once).
przcureberry|Cures paralysis (once).
psncureberry|Cures poison (once).
bitterberry|Cures confusion (once).
miracleberry|Cures any status or confusion (once).
mysteryberry|Restores 5 PP of a move that ran out (once).
leppaberry|Restores 10 PP of a move that ran out (once).
figyberry|Heals 1/8 of max HP when low (once).
wikiberry|Heals 1/8 of max HP when low (once).
magoberry|Heals 1/8 of max HP when low (once).
aguavberry|Heals 1/8 of max HP when low (once).
iapapaberry|Heals 1/8 of max HP when low (once).
liechiberry|Raises Attack when low on HP (once).
ganlonberry|Raises Defense when low on HP (once).
salacberry|Raises Speed when low on HP (once).
petayaberry|Raises Sp. Atk when low on HP (once).
apicotberry|Raises Sp. Def when low on HP (once).
starfberry|Sharply raises a random stat when low on HP (once).
lansatberry|Raises the critical hit rate when low on HP (once).
focusband|10% chance to survive a knockout with 1 HP.
focussash|Survives one hit from full HP with 1 HP (once).
quickclaw|20% chance to move first.
kingsrock|10% chance to make the target flinch.
razorfang|10% chance to make the target flinch.
scopelens|Raises the critical hit rate.
razorclaw|Raises the critical hit rate.
widelens|Raises accuracy by 10%.
zoomlens|Raises accuracy when moving after the target.
brightpowder|Lowers the foe's accuracy by 10%.
laxincense|Lowers the foe's accuracy by 5%.
lifeorb|Moves hit 30% harder, at a cost of 10% max HP.
expertbelt|Super effective moves hit 20% harder.
muscleband|Physical moves hit 10% harder.
wiseglasses|Special moves hit 10% harder.
metronome|Repeating a move hits harder and harder.
whiteherb|Restores any lowered stat (once).
mentalherb|Cures infatuation (once).
powerherb|Skips the charge turn of a two-turn move (once).
lightclay|Screens last 8 turns.
damprock|Rain lasts 8 turns.
heatrock|Sun lasts 8 turns.
smoothrock|Sandstorm lasts 8 turns.
icyrock|Hail lasts 8 turns.
toxicorb|Badly poisons its holder.
flameorb|Burns its holder.
stickybarb|Hurts its holder each turn; sticks to what hits it.
ironball|Halves Speed; grounds the holder.
machobrace|Halves Speed.
shedshell|Can always switch out.
rockyhelmet|Hurts attackers that make contact.
eviolite|Raises the Defense and Sp. Def of Pokemon that can still evolve.
airballoon|Immune to Ground moves until it pops.
ejectbutton|Switches the holder out when it is hit.
redcard|Forces the attacker out when the holder is hit.
absorbbulb|Raises Sp. Atk when hit by a Water move (once).
cellbattery|Raises Attack when hit by an Electric move (once).
destinyknot|Spreads infatuation to the attacker.
blackbelt|Fighting moves hit 10% harder.
blackglasses|Dark moves hit 10% harder.
charcoal|Fire moves hit 10% harder.
dragonfang|Dragon moves hit 10% harder.
hardstone|Rock moves hit 10% harder.
magnet|Electric moves hit 10% harder.
metalcoat|Steel moves hit 10% harder.
miracleseed|Grass moves hit 10% harder.
mysticwater|Water moves hit 10% harder.
nevermeltice|Ice moves hit 10% harder.
poisonbarb|Poison moves hit 10% harder.
sharpbeak|Flying moves hit 10% harder.
silkscarf|Normal moves hit 10% harder.
silverpowder|Bug moves hit 10% harder.
softsand|Ground moves hit 10% harder.
spelltag|Ghost moves hit 10% harder.
twistedspoon|Psychic moves hit 10% harder.
flameplate|Fire moves hit 20% harder.
splashplate|Water moves hit 20% harder.
zapplate|Electric moves hit 20% harder.
meadowplate|Grass moves hit 20% harder.
icicleplate|Ice moves hit 20% harder.
fistplate|Fighting moves hit 20% harder.
toxicplate|Poison moves hit 20% harder.
earthplate|Ground moves hit 20% harder.
skyplate|Flying moves hit 20% harder.
mindplate|Psychic moves hit 20% harder.
insectplate|Bug moves hit 20% harder.
stoneplate|Rock moves hit 20% harder.
spookyplate|Ghost moves hit 20% harder.
dracoplate|Dragon moves hit 20% harder.
dreadplate|Dark moves hit 20% harder.
ironplate|Steel moves hit 20% harder.
occaberry|Halves one super effective Fire hit (once).
passhoberry|Halves one super effective Water hit (once).
wacanberry|Halves one super effective Electric hit (once).
rindoberry|Halves one super effective Grass hit (once).
yacheberry|Halves one super effective Ice hit (once).
chopleberry|Halves one super effective Fighting hit (once).
kebiaberry|Halves one super effective Poison hit (once).
shucaberry|Halves one super effective Ground hit (once).
cobaberry|Halves one super effective Flying hit (once).
payapaberry|Halves one super effective Psychic hit (once).
tangaberry|Halves one super effective Bug hit (once).
chartiberry|Halves one super effective Rock hit (once).
kasibberry|Halves one super effective Ghost hit (once).
habanberry|Halves one super effective Dragon hit (once).
colburberry|Halves one super effective Dark hit (once).
babiriberry|Halves one super effective Steel hit (once).
firegem|Boosts the first Fire move (once).
watergem|Boosts the first Water move (once).
electricgem|Boosts the first Electric move (once).
grassgem|Boosts the first Grass move (once).
icegem|Boosts the first Ice move (once).
fightinggem|Boosts the first Fighting move (once).
poisongem|Boosts the first Poison move (once).
groundgem|Boosts the first Ground move (once).
flyinggem|Boosts the first Flying move (once).
psychicgem|Boosts the first Psychic move (once).
buggem|Boosts the first Bug move (once).
rockgem|Boosts the first Rock move (once).
ghostgem|Boosts the first Ghost move (once).
dragongem|Boosts the first Dragon move (once).
darkgem|Boosts the first Dark move (once).
steelgem|Boosts the first Steel move (once).
normalgem|Boosts the first Normal move (once).
"""


def load_items() -> List[dict]:
    out = []
    for line in _ITEMS.strip().splitlines():
        iid, desc = line.split("|", 1)
        out.append({"id": iid, "name": item_name(iid), "desc": desc})
    return out


_ITEM_NAMES = {"przcureberry": "PRZ Cure Berry", "psncureberry": "PSN Cure Berry", "miracleberry": "Miracle Berry",
               "mysteryberry": "Mystery Berry", "mintberry": "Mint Berry", "iceberry": "Ice Berry", "burntberry": "Burnt Berry",
               "bitterberry": "Bitter Berry", "dragonfang": "Dragon Fang", "kingsrock": "King's Rock", "nevermeltice": "Never-Melt Ice",
               "blackbelt": "Black Belt", "poisonbarb": "Poison Barb", "sharpbeak": "Sharp Beak", "silkscarf": "Silk Scarf",
               "silverpowder": "SilverPowder", "softsand": "Soft Sand", "twistedspoon": "TwistedSpoon", "miracleseed": "Miracle Seed",
               "mysticwater": "Mystic Water", "hardstone": "Hard Stone", "metalcoat": "Metal Coat", "blackglasses": "BlackGlasses",
               "cellbattery": "Cell Battery", "brightpowder": "BrightPowder", "laxincense": "Lax Incense"}


def item_name(iid: str) -> str:
    if iid in _ITEM_NAMES:
        return _ITEM_NAMES[iid]
    for suffix in ("berry", "plate", "gem", "orb", "band", "sash", "lens", "claw", "herb", "rock", "clay", "bulb", "ball", "barb",
                   "shell", "button", "card", "helmet", "balloon", "knot", "tag", "belt", "glasses", "sludge", "brace", "fang", "bell"):
        if iid.endswith(suffix) and len(iid) > len(suffix):
            return iid[:-len(suffix)].capitalize() + (" " if suffix not in ("berry",) else " ") + suffix.capitalize()
    return iid.capitalize()
