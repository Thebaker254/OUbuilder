"""Moves that cannot do anything this turn, and what to do when that is all a Pokemon has left.

From the replays of 18 Oct 2026 (Norman's line, 24 games). Turns thrown away on moves that fail or do nothing:
  - Blissey clicked Calm Mind at +6 for 15 turns, then Soft-Boiled at 99-100% HP for 15 more (its Ice Beam was out of PP and Thunderbolt hit a
    Volt Absorb Jolteon), then Thunderbolt into the Volt Absorb another 30 times;
  - Wish while its own Wish was still pending ("Wish [still] -fail"), many times, in four games;
  - Taunt into a Pokemon that was still Taunted ("Taunt [still] -fail") every other turn for 20 turns;
  - Leech Seed into a seeded foe, Substitute without the HP for one, Baton Pass with nobody left to pass to.

doomed_moves(sit, dex) names every usable move that will fail or change nothing. brain.decide() takes them away before any engine decides
(the ordinary brain, the Claude engine, Spenser's guide, the cartridge AI all see the shorter list); when every usable move is doomed and a
switch is possible the bot switches to its best replacement instead of wasting the turn. Off for a bot with "doomed" in persona.off.
"""
from __future__ import annotations

from typing import Dict

from .ids import to_id

HEALS = {"recover", "softboiled", "milkdrink", "slackoff", "moonlight", "morningsun", "synthesis"}
STATUS_MOVES = {"toxic": "tox", "poisonpowder": "psn", "poisongas": "psn", "thunderwave": "par", "stunspore": "par", "glare": "par",
                "willowisp": "brn", "spore": "slp", "sleeppowder": "slp", "hypnosis": "slp", "lovelykiss": "slp", "sing": "slp",
                "grasswhistle": "slp", "yawn": "slp"}
CLERIC = {"aromatherapy", "healbell"}
WEATHER = {"sandstorm": "sandstorm", "raindance": "rain", "sunnyday": "sun", "hail": "hail"}
PHAZE = {"roar", "whirlwind"}
CURSE_STATS = ("atk", "def")
FIXED = {"seismictoss", "nightshade", "superfang", "dragonrage", "sonicboom", "psywave"}


def _mid(m) -> str:
    return to_id(m or "")


def _boost_moves(dex, mid: str):
    try:
        b = dex.get_move(mid).get("boosts")
    except KeyError:
        return None
    try:
        if b and dex.get_move(mid).get("target") == "self":
            return b
    except KeyError:
        pass
    return None


def _is_status(dex, mid: str) -> bool:
    try:
        return dex.get_move(mid).get("category") == "Status"
    except KeyError:
        return False


def _no_effect_attack(sit, dex, mid: str) -> bool:
    """An attack that deals no damage at all to the foe (type immunity, or an ability it has SHOWN: Volt Absorb, Levitate...)."""
    from .brain import _dmg, _field
    from dataclasses import replace
    if mid in ("counter", "mirrorcoat", "bide", "endeavor", "explosion", "selfdestruct") or _is_status(dex, mid):
        return False
    try:
        dex.get_move(mid)
    except KeyError:
        return False
    foe = sit.foe
    if (foe.comb.meta or {}).get("ability_guess"):
        foe = replace(foe, comb=replace(foe.comb, ability=""))        # only count an ability the foe has shown
    try:
        _, mx = _dmg(dex, sit.me, foe, mid, _field(sit))
    except Exception:
        return False
    if mx > 0.0:
        return False
    if mid in FIXED:
        return _type_immune(dex, mid, foe)            # the calculator may not know fixed damage: only a type immunity is sure
    return True


def _type_immune(dex, mid: str, foe) -> bool:
    try:
        t = dex.get_move(mid)["type"]
    except KeyError:
        return False
    imm = {"Normal": "Ghost", "Fighting": "Ghost", "Ghost": "Normal"}
    return imm.get(t, "") in (foe.comb.types or [])


def doomed_moves(sit, dex) -> Dict[str, str]:
    """{move id: why} for every usable move that fails or does nothing this turn."""
    from .brain import _status_ok
    me, foe = sit.me, sit.foe
    out: Dict[str, str] = {}
    boosts = me.boosts or {}
    team_status = bool(me.status) or any(b.status for b in sit.bench)
    for m in me.usable_moves or []:
        mid = _mid(m)
        why = ""
        if mid in HEALS and me.hp_frac >= 0.95:
            why = "heal at full HP"
        elif mid == "rest" and me.hp_frac >= 0.99 and not me.status:
            why = "Rest at full HP fails"
        elif mid == "wish" and getattr(sit, "my_wish_pending", False):
            why = "our Wish is still coming"
        elif mid == "taunt" and getattr(sit, "foe_taunted", False):
            why = "the foe is still Taunted"
        elif mid == "leechseed" and (getattr(sit, "foe_seeded", False) or "Grass" in (foe.comb.types or []) or foe.substitute):
            why = "Leech Seed cannot land"
        elif mid == "substitute" and (me.substitute or me.hp_frac <= 0.26):
            why = "no Substitute possible"
        elif mid == "batonpass" and not sit.bench:
            why = "nobody to pass to"
        elif mid == "spikes" and sit.foe_spikes >= 3:
            why = "three layers already"
        elif mid in STATUS_MOVES and not _status_ok(foe, STATUS_MOVES[mid]):
            why = "the foe cannot get that status"
        elif mid in CLERIC and not team_status:
            why = "nobody has a status to cure"
        elif mid == "refresh" and me.status not in ("psn", "tox", "brn", "par"):
            why = "nothing to refresh"
        elif mid in WEATHER and sit.weather == WEATHER[mid]:
            why = "that weather is already up"
        elif mid in PHAZE and not sit.foe_bench_alive:
            why = "the foe has nothing to switch to"
        elif mid == "haze" and not any(v for v in boosts.values()) and not any(v for v in (foe.boosts or {}).values()):
            why = "no boosts to clear"
        elif mid == "bellydrum" and (me.hp_frac <= 0.5 or boosts.get("atk", 0) >= 6):
            why = "Belly Drum cannot work"
        elif mid == "curse" and "Ghost" not in (me.comb.types or []) and all(boosts.get(k, 0) >= 6 for k in CURSE_STATS):
            why = "boosts maxed"
        elif mid == "dreameater" and foe.status != "slp":
            why = "the foe is awake"
        elif mid in ("sleeptalk", "snore") and me.status != "slp":
            why = "awake"
        elif getattr(sit, "me_taunted", False) and _is_status(dex, mid):
            why = "we are Taunted"
        else:
            b = _boost_moves(dex, mid)
            if b and all(boosts.get(k, 0) >= 6 for k, v in b.items() if v > 0) and any(v > 0 for v in b.values()):
                why = "boosts maxed"
            elif _no_effect_attack(sit, dex, mid):
                why = "no effect on the foe"
        if why:
            out[mid] = why
    return out


def filter_situation(sit, dex):
    """(sit with the doomed moves taken out of me.usable_moves, {doomed}, all_doomed)."""
    from dataclasses import replace
    bad = doomed_moves(sit, dex)
    if not bad:
        return sit, bad, False
    keep = [m for m in sit.me.usable_moves if _mid(m) not in bad]
    if not keep:
        return sit, bad, True
    return replace(sit, me=replace(sit.me, usable_moves=keep)), bad, False
