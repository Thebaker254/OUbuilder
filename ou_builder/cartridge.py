"""Noland: a copy of the Pokemon Emerald Battle Factory trainer AI ("the cartridge AI") at its strongest level.

How the cartridge AI picks a move (pret/pokeemerald, data/battle_ai_scripts.s):
  * every move starts at score 100;
  * the Frontier Brain flag set runs three scripts in order: CHECK_BAD_MOVE, TRY_TO_FAINT, CHECK_VIABILITY;
  * the move with the highest score is played; ties are broken at random on the cartridge.
Here ties are broken by this project's own logic instead (see `cartridge_decide`).
The AI never plans ahead and never thinks about the opponent's team; it only scores each move on its own.

Fidelity: the three scripts are now the game's OWN (see emerald_ai.py): data/battle_ai_scripts.s from pret/pokeemerald is compiled into
emerald_ai.json and run by a small interpreter of the script commands, so every move gets exactly the Basic, Strong and Expert rules the
game gives it. `score_moves` uses that. The hand-written rules below (check_bad_move, try_to_faint, check_viability) are only the fallback
when emerald_ai.json is missing. What the bot cannot see that the game can is listed at the top of emerald_ai.py."""
from __future__ import annotations

import random
from dataclasses import replace
from typing import Dict, List, Optional

from .dex import Dex, effectiveness
from .ids import to_id

START = 100

SLEEP_MOVES = {"spore", "sleeppowder", "hypnosis", "lovelykiss", "sing", "grasswhistle", "yawn"}
POISON_MOVES = {"toxic", "poisonpowder", "poisongas"}
BURN_MOVES = {"willowisp"}
PARA_MOVES = {"thunderwave", "stunspore", "glare"}
HEAL_MOVES = {"recover", "softboiled", "milkdrink", "slackoff"}
WEATHER_HEAL = {"moonlight", "morningsun", "synthesis"}
SELFKO = {"explosion", "selfdestruct"}
DRAIN = {"gigadrain", "megadrain", "absorb", "leechlife"}
ATK_UP = {"swordsdance", "meditate", "sharpen", "howl"}
DEF_UP = {"harden", "defensecurl", "barrier", "acidarmor", "irondefense"}
SPA_UP = {"growth", "tailglow"}
SPD_UP = {"amnesia", "cosmicpower"}
SPE_UP = {"agility"}
SPE_DOWN = {"scaryface", "cottonspore", "stringshot"}
HIGH_CRIT = {"slash", "crabhammer", "crosschop", "karatechop", "razorleaf", "aeroblast", "poisontail", "blazekick",
             "razorwind", "skyattack"}
SPECIAL_TYPES = {"Fire", "Water", "Grass", "Electric", "Psychic", "Ice", "Dragon", "Dark"}
PHYSICAL_TYPES = {"Normal", "Fighting", "Flying", "Poison", "Ground", "Rock", "Bug", "Ghost", "Steel"}
ABSORBS = {"voltabsorb": "Electric", "waterabsorb": "Water", "flashfire": "Fire", "levitate": "Ground"}
STATUS_IMMUNE = {"Steel": {"tox", "psn"}, "Poison": {"tox", "psn"}, "Fire": {"brn"}, "Ice": {"frz"}}
FIXED_DAMAGE = {"seismictoss", "nightshade", "dragonrage", "sonicboom", "superfang", "psywave", "endeavor",
                "counter", "mirrorcoat", "bide", "painsplit"}


def _chance(rng, n: int) -> bool:
    """Cartridge `if_random_less_than n, skip`: the change after it applies when the roll is NOT below n."""
    return rng.randrange(256) >= n


def _stage(v, stat: str) -> int:
    """Cartridge stat stage (6 = normal)."""
    return 6 + int((getattr(v, "boosts", None) or {}).get(stat, 0))


def _has_move(view, ids) -> bool:
    return any(to_id(m) in ids for m in (view.comb.moves or []))


def _mid_type(dex: Dex, mv: str) -> str:
    try:
        return dex.get_move(mv)["type"]
    except KeyError:
        return ""


def _is_damaging(dex: Dex, mv: str) -> bool:
    try:
        return dex.get_move(mv)["category"] != "Status"
    except KeyError:
        return False


def _foe_faster(sit) -> bool:
    from .brain import _faster
    return _faster(sit.foe, sit.me) is True


def _ko_roll(sit, dex: Dex, mv: str, rng) -> bool:
    """Can the move faint the target (cartridge rolls the damage once)?"""
    from .brain import _field, _with_state
    from .calc import damage
    mid = to_id(mv)
    if mid in FIXED_DAMAGE and mid not in ("seismictoss", "nightshade", "dragonrage", "sonicboom"):
        return False
    try:
        r = damage(_with_state(sit.me), _with_state(sit.foe), mv, dex, _field(sit))
    except KeyError:
        return False
    if r.max <= 0:
        return False
    pct = r.min_pct + rng.random() * (r.max_pct - r.min_pct)
    return pct >= sit.foe.hp_frac * 100.0


# ----------------------------------------------------------------------------- script 1: CHECK_BAD_MOVE

def check_bad_move(sit, dex: Dex, mv: str) -> int:
    """Score change from the CHECK_BAD_MOVE script (a "bad" move gets -8 to -12 and so loses to any sane move)."""
    me, foe = sit.me, sit.foe
    mid = to_id(mv)
    try:
        data = dex.get_move(mv)
    except KeyError:
        return 0
    mtype = data["type"]
    ftypes = list(foe.comb.types)
    delta = 0
    if data["category"] != "Status":
        if effectiveness(mtype, ftypes) == 0:
            return -10
        if ABSORBS.get(to_id(foe.comb.ability)) == mtype:
            return -12
        if to_id(foe.comb.ability) == "wonderguard" and effectiveness(mtype, ftypes) <= 1:
            return -10
        if mid in SELFKO and to_id(foe.comb.ability) == "damp":
            return -10
        if mid == "dreameater" and foe.status != "slp":
            return -8
        return 0
    status_target_blocked = bool(foe.status) or foe.substitute
    if mid in SLEEP_MOVES:
        if status_target_blocked:
            return -10
    elif mid in POISON_MOVES:
        if status_target_blocked or any("tox" in STATUS_IMMUNE.get(t, ()) for t in ftypes):
            return -10
    elif mid in BURN_MOVES:
        if status_target_blocked or "Fire" in ftypes:
            return -10
    elif mid in PARA_MOVES:
        if status_target_blocked or effectiveness(mtype, ftypes) == 0:
            return -10
    elif mid in HEAL_MOVES | WEATHER_HEAL:
        if me.hp_frac >= 1.0:
            return -8
    elif mid == "rest":
        if me.hp_frac >= 1.0 or me.status == "slp":
            return -8
    elif mid == "sleeptalk":
        if me.status != "slp":
            return -8
    elif mid == "spikes":
        if sit.foe_spikes >= 3:
            return -10
    elif mid == "leechseed":
        if "Grass" in ftypes or foe.substitute or "leechseed" in (foe.boosts or {}):
            return -8
    elif mid == "substitute":
        if me.substitute or me.hp_frac <= 0.25:
            return -8
    elif mid in ("raindance", "sunnyday", "sandstorm", "hail"):
        wanted = {"raindance": "rain", "sunnyday": "sun", "sandstorm": "sandstorm", "hail": "hail"}[mid]
        if sit.weather == wanted:
            return -8
    elif mid == "bellydrum":
        if me.hp_frac <= 0.5 or _stage(me, "atk") >= 12:
            return -10
    elif mid in ATK_UP:
        if _stage(me, "atk") >= 12:
            return -10
    elif mid in DEF_UP:
        if _stage(me, "def") >= 12:
            return -10
    elif mid in SPA_UP:
        if _stage(me, "spa") >= 12:
            return -10
    elif mid in SPD_UP:
        if _stage(me, "spd") >= 12:
            return -10
    elif mid in SPE_UP:
        if _stage(me, "spe") >= 12:
            return -10
    elif mid in ("calmmind", "bulkup", "dragondance"):
        key = "spa" if mid == "calmmind" else "atk"
        if _stage(me, key) >= 12:
            return -10
    elif mid in ("destinybond", "perishsong", "mist", "safeguard"):
        pass
    return delta


# ----------------------------------------------------------------------------- script 2: TRY_TO_FAINT

def try_to_faint(sit, dex: Dex, mv: str, rng) -> int:
    mid = to_id(mv)
    if mid in SELFKO:
        return 0
    if not _is_damaging(dex, mv) and mid not in FIXED_DAMAGE:
        return -1
    if _ko_roll(sit, dex, mv, rng):
        bonus = 4
        try:
            prio = int(dex.get_move(mv).get("priority", 0) or 0)
        except (KeyError, TypeError, ValueError):
            prio = 0
        from .brain import _faster
        if prio > 0 and _faster(sit.me, sit.foe) is False:
            bonus += 2
        return bonus
    return 0


# ----------------------------------------------------------------------------- script 3: CHECK_VIABILITY

def _up_hp_penalty(hp: float, rng, roll: int) -> int:
    """Shared tail of the Attack/Special Attack Up handlers: no penalty above 70% HP, -2 below 40%, in between -2 unless the roll skips."""
    if hp > 70:
        return 0
    if hp < 40:
        return -2
    return -2 if _chance(rng, roll) else 0


def _defense_up(sit, dex: Dex, rng, special: bool) -> int:
    """DefenseUp / SpDefUp handlers: only looks at the move the foe used last."""
    hp = sit.me.hp_frac * 100
    if hp >= 70 and rng.randrange(256) >= 56:        # (about 22% of the time a healthy user even gets this far)
        return 0
    if hp < 40:
        return -2
    last = to_id(sit.foe_used[-1]) if sit.foe_used else ""
    damaging = bool(last) and _is_damaging(dex, last)
    if damaging:
        physical = _mid_type(dex, last) in PHYSICAL_TYPES
        if physical == special:                       # Defense Up wants a physical foe; Sp. Def Up wants a special one
            return -2
    return -2 if _chance(rng, 153) else 0             # otherwise 60% pass / 40% penalty


def check_viability(sit, dex: Dex, mv: str, rng) -> int:
    me, foe = sit.me, sit.foe
    mid = to_id(mv)
    hp = me.hp_frac * 100
    fhp = foe.hp_frac * 100
    foe_fast = _foe_faster(sit)
    ftypes = list(foe.comb.types)
    try:
        data = dex.get_move(mv)
    except KeyError:
        return 0
    mtype = data["type"]
    eff = effectiveness(mtype, ftypes) if data["category"] != "Status" else 1.0
    d = 0

    if mid in SLEEP_MOVES:
        if _has_move(foe, {"dreameater", "nightmare"}) and _chance(rng, 128):
            d += 1
    elif mid in DRAIN:
        if eff < 1 and _chance(rng, 50):
            d -= 3
    elif mid in SELFKO:
        if hp < 80 or foe_fast:
            if hp > 50:
                if _chance(rng, 50):
                    d -= 1
            else:
                if _chance(rng, 128):
                    d += 1
                if hp <= 30 and _chance(rng, 50):
                    d += 1
        elif _chance(rng, 50):
            d -= 3
    elif mid == "dreameater":
        if eff < 1:
            d -= 1
    elif mid in ATK_UP:
        if _stage(me, "atk") >= 9:
            d -= 1 if _chance(rng, 100) else 0
        elif me.hp_frac >= 1.0 and _chance(rng, 128):
            d += 2
        d += _up_hp_penalty(hp, rng, 40)
    elif mid in SPA_UP:
        if _stage(me, "spa") >= 9:
            d -= 1 if _chance(rng, 100) else 0
        elif me.hp_frac >= 1.0 and _chance(rng, 128):
            d += 2
        d += _up_hp_penalty(hp, rng, 70)
    elif mid in DEF_UP | SPD_UP:
        d += _defense_up(sit, dex, rng, mid in SPD_UP)
    elif mid in SPE_UP:
        d += 3 if (foe_fast and _chance(rng, 70)) else (0 if foe_fast else -3)
    elif mid in SPE_DOWN:
        d += 2 if (foe_fast and _chance(rng, 70)) else (0 if foe_fast else -3)
    elif mid in ("roar", "whirlwind"):
        if any(_stage(foe, k) > 8 for k in ("atk", "def", "spa", "spd", "spe")):
            d += 2 if _chance(rng, 128) else 0
        else:
            d -= 3
    elif mid == "haze":
        mine_high = any(_stage(me, k) > 8 for k in ("atk", "def", "spa", "spd"))
        foe_low = any(_stage(foe, k) < 4 for k in ("atk", "def", "spa", "spd"))
        foe_high = any(_stage(foe, k) > 8 for k in ("atk", "def", "spa", "spd"))
        mine_low = any(_stage(me, k) < 4 for k in ("atk", "def", "spa", "spd"))
        if mine_high or foe_low:
            d -= 3 if _chance(rng, 50) else 0
        elif foe_high or mine_low:
            d += 3 if _chance(rng, 50) else 0
        else:
            d -= 1 if _chance(rng, 50) else 0
    elif mid in HEAL_MOVES | WEATHER_HEAL:
        if mid in WEATHER_HEAL and sit.weather in ("rain", "hail", "sandstorm"):
            d -= 2
        if hp >= 100:
            d -= 3
        elif not foe_fast:
            d -= 8
        elif hp < 70 or not _chance(rng, 30):
            d += 2 if _chance(rng, 8) else 0
        else:
            d -= 3
    elif mid in POISON_MOVES or mid == "leechseed":
        if any(_is_damaging(dex, m) for m in me.usable_moves):
            if hp <= 50 and _chance(rng, 80):
                d -= 3
            if fhp <= 50 and _chance(rng, 50):
                d -= 3
        if _has_move(me, {"protect", "detect"} | SPD_UP) and _chance(rng, 60):
            d += 2
    elif mid in ("reflect", "lightscreen"):
        types_ok = PHYSICAL_TYPES if mid == "reflect" else SPECIAL_TYPES
        if hp < 50:
            d -= 2
        elif not any(t in types_ok for t in ftypes) and _chance(rng, 50):
            d -= 2
    elif mid == "rest":
        if foe_fast:
            if hp < 60 or (hp <= 70 and not _chance(rng, 50)):
                d += 3 if _chance(rng, 10) else 0
            else:
                d -= 3
        elif hp >= 100:
            d -= 8
        elif hp < 40 or (hp <= 50 and not _chance(rng, 70)):
            d += 3 if _chance(rng, 10) else 0
        else:
            d -= 3
    elif mid in PARA_MOVES:
        if foe_fast:
            d += 3 if _chance(rng, 20) else 0
        elif hp <= 70:
            d -= 1
    elif mid == "poisongas":
        if hp < 50:
            d -= 1
        if fhp <= 50:
            d -= 1
    elif mid in ("swagger", "flatter"):
        if _chance(rng, 128):
            d += 1
    elif mid == "substitute":
        pens = 0 if hp > 90 else 1 if hp > 70 else 2 if hp > 50 else 3
        for _ in range(pens):
            if _chance(rng, 100):
                d -= 1
        if not foe_fast and sit.foe_used:
            last = to_id(sit.foe_used[-1])
            if last in SLEEP_MOVES | POISON_MOVES | BURN_MOVES | PARA_MOVES:
                if not foe.status and _chance(rng, 100):
                    d += 1
            elif last == "leechseed":
                if _chance(rng, 100):
                    d += 1
    elif mid == "hyperbeam":
        if eff < 1:
            d -= 1
        elif (not foe_fast and hp > 40) or (foe_fast and hp >= 60):
            d -= 1
    elif mid == "superfang":
        if fhp <= 50:
            d -= 1
    elif mid in HIGH_CRIT:
        if eff > 1 and _chance(rng, 128):
            d += 1
        elif eff == 1 and _chance(rng, 192):
            d += 1
    elif mid in ("flail", "reversal"):
        if not foe_fast:
            if hp > 33:
                d -= 1
            elif hp <= 20:
                d += (1 if _chance(rng, 100) else 0) + (1 if hp < 8 else 0)
        else:
            if hp > 60:
                d -= 1
            elif hp <= 40 and _chance(rng, 100):
                d += 1
    elif mid == "sleeptalk":
        d += 10 if me.status == "slp" else -5
    elif mid == "snore":
        d += 2
    elif mid in ("lockon", "mindreader"):
        d += 2 if _chance(rng, 128) else 0
    elif mid == "destinybond":
        d -= 1
        if not foe_fast:
            if hp <= 70 and _chance(rng, 128):
                d += 1
            if hp <= 50 and _chance(rng, 128):
                d += 1
            if hp <= 30 and _chance(rng, 100):
                d += 2
    elif mid == "painsplit":
        if fhp < 80:
            d -= 1
        elif not foe_fast:
            d += 1 if hp <= 40 else -1
        else:
            d += 1 if hp <= 60 else -1
    elif mid in ("healbell", "aromatherapy"):
        if not (foe.status or me.status or any(b.status for b in sit.bench)):
            d -= 5
    elif mid == "curse":
        if "Ghost" in me.comb.types:
            if hp <= 80:
                d -= 1
        else:
            if _stage(me, "def") <= 9 and _chance(rng, 128):
                d += 1
            if _stage(me, "def") <= 7 and _chance(rng, 128):
                d += 1
    return d


# ----------------------------------------------------------------------------- scoring + choice

def score_moves(sit, dex: Dex, rng: Optional[random.Random] = None) -> Dict[str, int]:
    """{move name: final cartridge score (never below 0)} for every usable move."""
    rng = rng or random.Random()
    try:
        from . import emerald_ai
        real = emerald_ai.score_moves(sit, dex, rng)          # the game's own scripts (Basic + Strong + Expert), every move
    except Exception:
        real = None
    if real is not None:
        return real
    out: Dict[str, int] = {}
    for mv in sit.me.usable_moves:
        s = START + check_bad_move(sit, dex, mv)
        s += try_to_faint(sit, dex, mv, rng)
        s += check_viability(sit, dex, mv, rng)
        out[mv] = max(0, s)
    return out


def cartridge_decide(sit, dex: Dex, persona, rng: Optional[random.Random] = None, mem=None):
    """Noland's turn: cartridge scores pick the candidates (all moves tied for the top score); our own ranking
    (damage, prediction, playbook) picks among them. Returns None when it has no opinion (caller falls back to
    the ordinary brain): asleep, no moves, or every move scored 0."""
    from .brain import Action, decide
    rng = rng or random.Random()
    if persona.cart_mix < 1.0 and rng.random() > persona.cart_mix:
        return decide(sit, dex, replace(persona, cartridge=False), rng, mem)          # an evolved Noland: this turn the ordinary brain plays
    plain = replace(persona, cartridge=False, noise=0.0, mixup=0.0, explore=0.0)
    if sit.me.status == "slp" or not sit.me.usable_moves:
        return decide(sit, dex, plain, rng, mem)
    scores = score_moves(sit, dex, rng)
    best = max(scores.values(), default=0)
    if best <= 0:
        return decide(sit, dex, plain, rng, mem)
    tied = [mv for mv, s in scores.items() if s == best]
    if len(tied) == 1:
        return Action("move", tied[0], float(best), f"cartridge {best}")
    if persona.predict > 0:
        from .predict import rank_with_prediction
        ranked = rank_with_prediction(sit, dex, plain, mem)
    else:
        from .brain import rank_actions
        ranked = rank_actions(sit, dex, plain)
    from .search import apply_playbook
    ranked = apply_playbook(ranked, sit, dex, plain)
    for a in ranked:
        if a.kind == "move" and a.name in tied:
            return replace(a, why=f"cartridge {best}, tie broken by playbook ({a.why})")
    return Action("move", tied[0], float(best), f"cartridge {best}")
