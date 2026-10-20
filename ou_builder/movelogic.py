"""Move-specific decision logic.

Most moves are scored by the general rules in brain.score_moves (damage, status, setup, recovery...). The moves here have
their own reasoning, because "when is this a good idea" depends on things the general rules do not look at:

  protect / detect        scouting, stalling poison / sand, blocking a known Explosion, Wish + Protect, consecutive-use failure
  counter / mirrorcoat    which of the foe's known attacks it can answer, whether we survive them, what we hit back for
  explosion / selfdestruct  a full risk/reward estimate (see boom_score)
  thief / covet / knockoff / trick   item rules: Thief only when WE hold nothing
  taunt, roar / whirlwind, haze, substitute

and the held items that change decisions (pinch berries such as Salac, status-curing berries on the foe).

Gen 3 facts used here:
  - Counter hits back double the damage of the last PHYSICAL hit. Hidden Power counts as physical for Counter whatever its
    type (so Counter answers every Hidden Power, special ones too). Mirror Coat answers special hits but not Hidden Power.
    Counter does nothing to a Ghost, Mirror Coat nothing to a Dark. Both have negative priority (we move last), so we must
    survive the hit, and they fail if the foe does not attack or if we switch out.
  - Protect/Detect work 1/2 the time if used again straight after, then 1/4...
  - If both sides' last Pokemon faint to Explosion, the user loses. Damp stops Explosion/Self-Destruct altogether.
  - Pinch berries (Salac, Liechi, Petaya, Ganlon, Apicot) raise a stat once HP is 25% or lower.

Each scorer returns a tuple, or None when the general rules should handle the move:
    ("set", score, why)   use this score instead of the general one
    ("add", delta, why)   run the general (damage) scoring and add delta
    ("skip",)             never offer this move
"""
from __future__ import annotations

import math
from typing import List, Optional, Tuple

from .ids import to_id

PROTECTS = {"protect", "detect"}
COUNTERS = {"counter", "mirrorcoat"}
BOOMS = {"explosion", "selfdestruct"}
THIEVES = {"thief", "covet"}
HANDLED = PROTECTS | COUNTERS | BOOMS | THIEVES | {"knockoff", "trick", "taunt", "roar", "whirlwind", "haze", "substitute", "batonpass"}

PINCH_BERRIES = {"salacberry": "spe", "liechiberry": "atk", "petayaberry": "spa", "ganlonberry": "def", "apicotberry": "spd",
                 "starfberry": "random"}
STATUS_CURE_ITEMS = {"lumberry": {"slp", "par", "brn", "psn", "tox", "frz"}, "chestoberry": {"slp"}, "rawstberry": {"brn"},
                     "pechaberry": {"psn", "tox"}, "cheriberry": {"par"}, "aspearberry": {"frz"}}
UTILITY_MOVES = {"spikes", "rapidspin", "recover", "softboiled", "milkdrink", "slackoff", "moonlight", "morningsun", "synthesis",
                 "rest", "wish", "toxic", "thunderwave", "willowisp", "calmmind", "swordsdance", "dragondance", "bulkup",
                 "curse", "substitute", "leechseed", "sleeppowder", "hypnosis", "lovelykiss", "spore", "agility", "amnesia",
                 "protect", "detect", "batonpass", "reflect", "lightscreen"}
SETUP_MOVES = {"swordsdance", "dragondance", "calmmind", "bulkup", "curse", "agility", "amnesia"}
RECOVER_MOVES = {"recover", "softboiled", "milkdrink", "slackoff", "moonlight", "morningsun", "synthesis", "rest"}


def _mid(x) -> str:
    return to_id(str(x))


def item_id(view) -> str:
    return to_id(getattr(view.comb, "item", "") or "")


def pinch_stat(view) -> str:
    """Stat a held, unused pinch berry would raise ('' if none)."""
    return PINCH_BERRIES.get(item_id(view), "")


def status_cure_factor(foe, sid: str) -> float:
    """How much a status move is worth against a foe holding a berry that cures it (the berry is used up by the first hit)."""
    return 0.35 if sid in STATUS_CURE_ITEMS.get(item_id(foe), ()) else 1.0


# ----------------------------------------------------------------------------- shared reads of the position

def known_foe_moves(sit) -> List[str]:
    out: List[str] = []
    for m in list(sit.foe.comb.moves or []) + list(sit.foe_used or ()):
        mid = _mid(m)
        if mid and mid not in out:
            out.append(mid)
    return out


def _category(dex, mid: str) -> str:
    try:
        return dex.get_move(mid)["category"]
    except Exception:
        return ""


def foe_attacks(sit, dex) -> List[tuple]:
    """(move id, avg fraction of OUR max hp, max fraction, category, used-this-game) for each damaging move the foe has shown or is
    thought to carry, strongest first."""
    from .brain import _dmg, _field
    used = {_mid(m) for m in (sit.foe_used or ())}
    out = []
    for mid in known_foe_moves(sit):
        cat = _category(dex, mid)
        if mid.startswith("hiddenpower") and not cat:
            cat = "Special"
        if cat not in ("Physical", "Special"):
            continue
        avg, mx = _dmg(dex, sit.foe, sit.me, mid, _field(sit))
        out.append((mid, avg, mx, cat, mid in used))
    out.sort(key=lambda t: -t[1])
    return out


def _weights(attacks: List[tuple]) -> List[float]:
    """Rough chance the foe picks each damaging move: stronger moves and moves already used this game are more likely."""
    w = [((a[1] + 0.05) ** 2) * (1.5 if a[4] else 1.0) for a in attacks]
    z = sum(w) or 1.0
    return [x / z for x in w]


def foe_attack_prob(sit, dex, attacks: Optional[List[tuple]] = None) -> float:
    """Chance the foe uses a damaging move this turn rather than switching or using status."""
    attacks = foe_attacks(sit, dex) if attacks is None else attacks
    if not attacks:
        return 0.35
    p = 0.78
    item = item_id(sit.foe)
    if item.startswith("choice") and sit.foe_used:
        p = 0.9
    if sit.foe.status == "slp":
        p = 0.3
    # a foe that is about to be knocked out by us is more likely to switch (only if it has somewhere to go)
    if sit.foe_bench and sit.foe.hp_frac < 0.3:
        p -= 0.1
    return max(0.2, min(0.95, p))


def my_bulk(view) -> float:
    """0..1: how much of a wall this Pokemon is (HP x average defence), for judging what losing it costs."""
    st = view.comb.stats
    return max(0.0, min(1.0, st["hp"] * (st["def"] + st["spd"]) / 2.0 / 110000.0))


def _foe_hit_vs(sit, dex, target) -> Tuple[float, float]:
    from .brain import _dmg, _field
    best, mx = 0.0, 0.0
    for mid in known_foe_moves(sit):
        a, m = _dmg(dex, sit.foe, target, mid, _field(sit))
        best, mx = max(best, a), max(mx, m)
    return best, mx


# ----------------------------------------------------------------------------- Counter / Mirror Coat

def counter_returns(sit, dex, mid: str) -> Tuple[float, float, float]:
    """For Counter / Mirror Coat now: (expected damage dealt as a fraction of the FOE'S max HP, chance we are KO'd before it matters,
    chance it works at all). The three come from the foe's known attacks, weighted by how likely each is."""
    from .brain import _dmg
    me, foe = sit.me, sit.foe
    types = foe.comb.types or []
    if (mid == "counter" and "Ghost" in types) or (mid == "mirrorcoat" and "Dark" in types):
        return 0.0, 0.0, 0.0
    attacks = foe_attacks(sit, dex)
    if not attacks:
        return 0.0, 0.0, 0.0
    weights = _weights(attacks)
    me_hp_abs = me.comb.stats["hp"]
    foe_hp_abs = max(1.0, foe.comb.stats["hp"])
    dealt = killed = works = 0.0
    for (m, avg, mx, cat, _), w in zip(attacks, weights):
        hp_move = m.startswith("hiddenpower")
        if mid == "counter":
            ok = cat == "Physical" or hp_move                  # Gen 3: every Hidden Power is answered by Counter
        else:
            ok = cat == "Special" and not hp_move              # ... and none is answered by Mirror Coat
        if not ok:
            continue
        if mx >= me.hp_frac:                                   # this hit can KO us before Counter ever lands
            killed += w * (1.0 if avg >= me.hp_frac else 0.5)
            if avg >= me.hp_frac:
                continue
        works += w
        taken_abs = min(avg, me.hp_frac) * me_hp_abs
        dealt += w * min(foe.hp_frac, 2.0 * taken_abs / foe_hp_abs)
    return dealt, killed, works


def score_counter(sit, dex, p, mid: str) -> tuple:
    me, foe = sit.me, sit.foe
    if me.substitute:
        return ("set", -0.1, "counter: our Substitute would take the hit")
    dealt, killed, works = counter_returns(sit, dex, mid)
    if works <= 0 and killed <= 0:
        return ("set", -0.05, "counter: nothing to answer")
    p_att = foe_attack_prob(sit, dex)
    value = p_att * dealt
    if dealt >= foe.hp_frac * 0.98:                             # a KO is worth more than the raw damage
        value += p_att * works * 0.35
    if foe.substitute:
        value *= 0.3
    risk = p_att * killed * 0.7 * max(me.hp_frac, 0.3)         # if the hit kills us we get nothing and lose the Pokemon
    # not worth it if the foe is much more likely to just switch
    if foe.hp_frac < 0.25 and sit.foe_bench:
        value *= 0.7
    return ("set", value - risk, f"counter: {dealt:.2f} back, {killed:.0%} KO'd first")


# ----------------------------------------------------------------------------- Protect / Detect

def score_protect(sit, dex, p, mid: str) -> tuple:
    me, foe = sit.me, sit.foe
    last = _mid(sit.my_last_move)
    if last in PROTECTS:
        return ("set", -0.4, "protect: would fail half the time")
    s, why = -0.05, "protect"
    known = known_foe_moves(sit)
    # 1. block a self-KO: the foe loses its Pokemon for nothing
    if any(m in BOOMS for m in known) and "Ghost" not in (me.comb.types or []):
        _, mx_boom = _foe_hit_vs(sit, dex, me)
        w = 0.55
        if foe.hp_frac < 0.6:
            w += 0.15
        if mx_boom >= me.hp_frac:
            w += 0.2
        s, why = max(s, w), "protect: foe may explode"
    # 2. Wish + Protect: the heal lands while the attack is wasted
    if last == "wish":
        s, why = max(s, 0.85), "protect: Wish is coming"
    # 3. let poison / burn / sand work
    if foe.status in ("tox", "psn", "brn") and me.status not in ("tox", "psn", "brn"):
        gain = 0.45 if foe.status == "tox" else 0.3
        if foe.hp_frac > 0.25 and sit.foe_bench_alive:
            s, why = max(s, gain), "protect: let the status work"
    if sit.weather == "sandstorm":
        from .brain import _sand_immune
        if _sand_immune(me) and not _sand_immune(foe) and foe.hp_frac < 0.9:
            s, why = max(s, 0.25), "protect: sand chips the foe"
    # 4. scouting a foe whose set we do not know, when we are not in danger
    if len(foe.comb.moves or []) < 2 and sit.turn <= 3 and me.hp_frac > 0.6:
        s, why = max(s, 0.12), "protect: scout"
    # 5. Leftovers makes a free turn worth a little
    if item_id(me) == "leftovers" and me.hp_frac < 0.95:
        s += 0.08
    # things that make it pointless
    from . import globalrules as _g
    boosted = any(v > 0 for k, v in (foe.boosts or {}).items() if k in ("atk", "def", "spa", "spd", "spe"))
    ticking = foe.status in ("tox", "psn", "brn") or sit.weather in ("sandstorm", "hail")
    if _g.on(p, "phaze") and boosted and not ticking and last != "wish":
        s -= 0.4                                               # a boosted foe just boosts again
    elif _g.on(p, "protect") and not boosted and _g.foe_may_boost(sit) and not ticking and last != "wish" \
            and not (any(m in BOOMS for m in known)):
        s -= 0.3                                               # a scouting Protect hands a Dragon Dance / Curse lead a free boost
    if foe.status in ("slp", "frz"):
        s -= 0.3
    if me.status in ("tox", "psn", "brn") or "leechseed" in (me.boosts or {}):
        s -= 0.25                                              # we take the damage while the foe sits there
    if foe.hp_frac < 0.15 and not sit.foe_bench_alive:
        s -= 0.2
    return ("set", s, why)


# ----------------------------------------------------------------------------- Explosion / Self-Destruct

def _boom_value_vs(sit, dex, target, mid: str) -> Tuple[float, float]:
    """(chance of KO, damage as a fraction of target's CURRENT hp) for one target."""
    from .brain import _dmg, _field
    types = target.comb.types or []
    if "Ghost" in types:
        return 0.0, 0.0
    avg, mx = _dmg(dex, sit.me, target, mid, _field(sit))
    th = max(target.hp_frac, 0.01)
    if avg >= th:
        ko = 1.0
    elif mx >= th:
        ko = 0.5
    else:
        ko = 0.0
    return ko, min(1.0, avg / th)


def _worth(view, dex, sit, mine: bool) -> float:
    """How much a Pokemon matters: HP left, scaled by how threatening (foe) or how bulky (ours) it is."""
    if mine:
        w = view.hp_frac * (0.45 + 0.55 * my_bulk(view))
        if view.status in ("slp", "frz"):
            w *= 0.6
        elif view.status:
            w *= 0.85
        return w
    from .brain import _dmg, _field
    team = [sit.me] + list(sit.bench)
    hits = []
    for t in team:
        best = 0.0
        for mid in known_foe_moves(sit) if view is sit.foe else [_mid(m) for m in (view.comb.moves or [])]:
            a, _ = _dmg(dex, view, t, mid, _field(sit))
            best = max(best, a)
        hits.append(best)
    threat = min(1.0, (sum(hits) / max(1, len(hits))) * 1.4)
    w = view.hp_frac * (0.5 + 0.5 * threat)
    boosts = view.boosts or {}
    w += min(0.35, 0.08 * sum(max(0, boosts.get(k, 0)) for k in ("atk", "spa", "spe")))
    if view.status in ("slp", "frz"):
        w *= 0.6
    return w


def boom_score(sit, dex, p, mid: str) -> tuple:
    """Explosion / Self-Destruct: expected value of what it removes, minus what it costs, with the places it goes wrong:
       no one left to come in (and the double-KO loss), Ghosts, Damp, a Substitute, a foe that switches to a resist or a Ghost,
       a faster foe that knocks us out first, a Protect, and the trade not being worth it when we are not in danger."""
    from .brain import _faster
    me, foe = sit.me, sit.foe
    if to_id(foe.comb.ability) == "damp":
        return ("set", -9.0, "boom: Damp")
    if not sit.bench:
        return ("set", -9.0, "boom: last Pokemon (and a double KO loses)")
    alive_me, alive_foe = 1 + len(sit.bench), 1 + sit.foe_bench_alive

    # --- what it does to the active foe
    ko_a, frac_a = _boom_value_vs(sit, dex, foe, mid)
    worth_foe = _worth(foe, dex, sit, mine=False)
    val_active = worth_foe * (ko_a + (1 - ko_a) * 0.6 * frac_a ** 1.5)
    if foe.substitute:
        val_active *= 0.2
    # --- what it does if the foe switches (only Pokemon we have seen count; the rest is assumed to be worth half)
    seen = [b for b in sit.foe_bench if b.hp_frac > 0]
    if seen:
        vals = []
        for b in seen:
            ko, fr = _boom_value_vs(sit, dex, b, mid)
            vals.append(_worth(b, dex, sit, mine=False) * (ko + (1 - ko) * 0.6 * fr ** 1.5))
        # a switch-in is whoever is most likely to come in; the average of the seen ones is the best guess we have
        val_switch = sum(vals) / len(vals)
        if any("Ghost" in (b.comb.types or []) for b in seen):
            val_switch *= 0.7
    else:
        val_switch = 0.5 * val_active
    # how likely is the foe to leave? more likely when our attacks threaten it and it has a place to go
    from .brain import _dmg_list, _field
    our_best_mx = max([m for _, m, _ in _dmg_list(dex, me, foe, _field(sit)) if m] or [0.0])
    p_sw = 0.0
    if sit.foe_bench_alive:
        p_sw = 0.35 if our_best_mx >= foe.hp_frac * 0.8 else 0.15
        if not seen:
            p_sw *= 0.8
    ev = (1 - p_sw) * val_active + p_sw * val_switch
    if any(m in PROTECTS for m in known_foe_moves(sit)):
        ev *= 0.8
    # --- will it even go off? A faster foe that KOs us first wins that race.
    foe_avg, foe_mx = _foe_hit_vs(sit, dex, me)
    faster = _faster(me, foe)
    land = 1.0
    if faster is False and foe_mx >= me.hp_frac:
        land = 1.0 - foe_attack_prob(sit, dex)
    elif faster is None and foe_mx >= me.hp_frac:
        land = 0.5 + 0.5 * (1.0 - foe_attack_prob(sit, dex))
    # --- what it costs
    cost = _worth(me, dex, sit, mine=True)
    cost *= 1.0 + 0.1 * max(0, alive_foe - alive_me)           # losing a Pokemon hurts more when behind
    in_danger = foe_mx >= me.hp_frac or me.hp_frac < 0.3
    if in_danger:
        cost *= 0.5                                            # it is probably lost anyway
    if me.hp_frac < 0.15:
        cost *= 0.5
    score = ev * land - cost
    if sit.foe_bench_alive == 0:                               # taking the last foe wins on the spot (we still have a bench)
        score += 1.5 * ko_a * land
    elif ko_a >= 1.0 and alive_foe <= 2 and alive_me >= alive_foe:
        score += 0.3
    why = f"boom: ev {ev:.2f} x land {land:.2f} - cost {cost:.2f}"
    return ("set", score * (p.boom_bias if score > 0 else 1.0), why)


# ----------------------------------------------------------------------------- items: Thief, Covet, Knock Off, Trick

def score_item_move(sit, dex, p, mid: str) -> tuple:
    me, foe = sit.me, sit.foe
    mine, theirs = item_id(me), item_id(foe)
    sticky = to_id(foe.comb.ability) == "stickyhold"
    if mid in THIEVES:
        if mine:
            return ("skip",)                                   # Thief / Covet only when we hold nothing
        if theirs and not sticky:
            val = {"leftovers": 0.14, "choiceband": 0.1, "choicespecs": 0.1, "lumberry": 0.08, "salacberry": 0.05}.get(theirs, 0.05)
            return ("add", val, "steals " + theirs)
        return ("add", 0.0, "")
    if mid == "knockoff":
        if theirs and not sticky:
            return ("add", 0.08 if theirs in ("leftovers", "choiceband", "choicespecs", "lumberry") else 0.03, "knocks off " + theirs)
        return ("add", 0.0, "")
    if mid == "trick":
        if mine in ("choiceband", "choicespecs", "choicescarf") and theirs and not theirs.startswith("choice"):
            return ("set", 0.4 if foe.hp_frac > 0.5 else 0.15, "trick: hand over the Choice item")
        return ("skip",)
    return ("add", 0.0, "")


# ----------------------------------------------------------------------------- Taunt, Roar / Whirlwind, Haze, Substitute

def score_taunt(sit, dex, p) -> tuple:
    foe = sit.foe
    known = known_foe_moves(sit)
    util = [m for m in known if m in UTILITY_MOVES]
    s = -0.05
    if util:
        s = 0.12 + 0.1 * min(len(util), 3)
        if any(m in RECOVER_MOVES for m in util):
            s += 0.15
        if "spikes" in known and sit.my_spikes < 3:
            s += 0.2
        if any(m in SETUP_MOVES for m in util) and not any(v > 0 for v in (foe.boosts or {}).values()):
            s += 0.15                                          # stops it before it starts; useless once boosted
    if any(v > 0 for v in (foe.boosts or {}).values()):
        s -= 0.1
    if _mid(sit.my_last_move) == "taunt":
        s -= 0.25                                              # still active
    if foe.substitute:
        s -= 0.1
    _, foe_mx = _foe_hit_vs(sit, dex, sit.me)
    if foe_mx >= sit.me.hp_frac:
        s -= 0.3
    return ("set", s, "taunt")


def score_phaze(sit, dex, p) -> tuple:
    me, foe = sit.me, sit.foe
    if not sit.foe_bench_alive:
        return ("set", -0.5, "phaze: nothing to drag in")
    boosts = foe.boosts or {}
    up = sum(max(0, v) for k, v in boosts.items() if k in ("atk", "def", "spa", "spd", "spe"))
    s, why = -0.05, "phaze"
    from . import globalrules as _g
    if up >= (1 if _g.on(p, "phaze") else 2):                  # Thorton: Roar at +1 already, before it is a sweep
        s, why = 0.35 + 0.12 * min(up, 4), "phaze: strip the boosts"
    # Each Spikes layer and each foe Pokemon we have not seen yet makes a drag-in worth more: the layers hurt whatever comes
    # in, and an unrevealed one is a scouting gain (and, with layers up, a fresh victim). The two multiply a little.
    layers = min(3, max(0, sit.foe_spikes))
    unseen = max(0, sit.foe_bench_alive - len(sit.foe_bench or []))
    if layers or unseen:
        s += 0.12 * layers + unseen * (0.01 + 0.03 * layers)
        why = "phaze: " + ", ".join(x for x in (f"{layers} spikes layer(s)" if layers else "",
                                               f"{unseen} unrevealed foe(s)" if unseen else "") if x)
        if layers:
            s = max(s, 0.1 + 0.12 * layers)
    if foe.status == "slp":
        s -= 0.25                                              # waking it up with a fresh Pokemon
    if foe.substitute:
        s -= 0.15
    _, foe_mx = _foe_hit_vs(sit, dex, me)
    if foe_mx >= me.hp_frac:
        s *= 0.5 if s > 0 else 1.0
    return ("set", s, why)


def score_haze(sit, dex, p) -> tuple:
    foe, me = sit.foe, sit.me
    f_up = sum(max(0, v) for k, v in (foe.boosts or {}).items() if k in ("atk", "def", "spa", "spd", "spe"))
    m_up = sum(max(0, v) for k, v in (me.boosts or {}).items() if k in ("atk", "def", "spa", "spd", "spe"))
    from . import globalrules as _g
    need = 1 if _g.on(p, "phaze") else 2
    if f_up >= need and m_up <= f_up - need:
        return ("set", 0.5 + 0.1 * min(f_up, 4) - 0.1 * m_up, "haze the boosts")
    return ("set", -0.1, "haze: nothing to remove")


def score_substitute(sit, dex, p) -> tuple:
    me, foe = sit.me, sit.foe
    if me.substitute or me.hp_frac <= 0.26:
        return ("set", 0.0, "")
    mymoves = {_mid(m) for m in me.usable_moves}
    focus = "focuspunch" in mymoves
    if me.hp_frac <= (0.35 if focus else 0.5):
        return ("set", 0.0, "")
    _, foe_mx = _foe_hit_vs(sit, dex, me)
    if foe_mx >= 0.25 and foe.status not in ("slp", "frz"):
        return ("set", 0.0, "")                                # a single hit breaks it
    s, why = 0.3, "substitute"
    known = known_foe_moves(sit)
    if foe.status in ("slp", "frz"):
        s += 0.3
    elif foe.status == "par":
        s += 0.1
    if any(m in ("toxic", "thunderwave", "willowisp", "hypnosis", "sleeppowder", "spore", "lovelykiss", "leechseed") for m in known):
        s += 0.15
    if mymoves & {"calmmind", "swordsdance", "dragondance", "bulkup", "curse", "endeavor", "focuspunch", "batonpass"}:
        s += 0.15
    # Salac / Liechi... + Endeavor: the Substitute is the cost that sets up the low-HP play
    if "endeavor" in mymoves and pinch_stat(me):
        s += 0.15
    if foe_mx <= 0.0:
        s += 0.1
    return ("set", s, why)


# ----------------------------------------------------------------------------- held items: pinch berries

def berry_will_trigger(sit, dex) -> bool:
    """We hold a pinch berry, and the foe's likely hit leaves us alive but at 25% or less."""
    me = sit.me
    if not pinch_stat(me) or me.hp_frac <= 0.25:
        return False
    avg, mx = _foe_hit_vs(sit, dex, me)
    return avg > 0 and mx < me.hp_frac and me.hp_frac - avg <= 0.25


def berry_attack_bonus(sit, dex, mid: str) -> float:
    """Extra value for attacking while a pinch berry is about to trigger (we want to take that hit and use the boost)."""
    if not berry_will_trigger(sit, dex):
        return 0.0
    st = pinch_stat(sit.me)
    if st == "spe":
        return 0.15
    cat = _category(dex, mid)
    if st == "atk":
        return 0.12 if cat == "Physical" else 0.05
    if st == "spa":
        return 0.12 if cat == "Special" else 0.05
    return 0.06


def berry_switch_penalty(sit, dex) -> float:
    """Leaving the field with a berry about to pay off wastes it."""
    return 0.2 if berry_will_trigger(sit, dex) else 0.0


# ----------------------------------------------------------------------------- entry point

def special_score(mid: str, sit, dex, p) -> Optional[tuple]:
    if mid in PROTECTS:
        return score_protect(sit, dex, p, mid)
    if mid in COUNTERS:
        return score_counter(sit, dex, p, mid)
    if mid in BOOMS:
        return boom_score(sit, dex, p, mid)
    if mid in THIEVES or mid in ("knockoff", "trick"):
        return score_item_move(sit, dex, p, mid)
    if mid == "taunt":
        return score_taunt(sit, dex, p)
    if mid in ("roar", "whirlwind"):
        return score_phaze(sit, dex, p)
    if mid == "haze":
        return score_haze(sit, dex, p)
    if mid == "substitute":
        return score_substitute(sit, dex, p)
    if mid == "batonpass":
        return score_batonpass(sit, dex, p)
    return None


# ----------------------------------------------------------------------------- tempo: lasting effects are worth more the earlier they start
#
# Spikes, poison, paralysis, burn and sleep keep paying every turn after they are used, and Spikes pay again on every
# Pokemon the foe still has to bring in. So the value of using them is highest early and with many foe Pokemon left, and
# that value has to be weighed against a plain attack, which pays once.

BOOST_KEYS = ("atk", "def", "spa", "spd", "spe")
ATTACK_STAT = {"swordsdance": "atk", "dragondance": "atk", "bulkup": "atk", "curse": "atk", "calmmind": "spa",
               "agility": "spe", "amnesia": "spd"}
PHYSICAL_SETUP = {"swordsdance", "dragondance", "bulkup", "curse"}
SPECIAL_SETUP = {"calmmind"}
SPIKE_LAYER_VALUE = (1.0, 0.65, 0.4)          # a first layer is worth much more than the third
SLEEP_BLOCK_ABILITIES = {"insomnia", "vitalspirit"}
PHAZERS = {"roar", "whirlwind"}


def boost_total(view, keys=("atk", "spa", "spe", "def", "spd")) -> int:
    return sum(max(0, v) for k, v in (view.boosts or {}).items() if k in keys)


def time_value(sit) -> float:
    """~0.65 with one foe Pokemon left, ~1.15 with five, +0.1 in the first turns. Multiplies the worth of a lasting effect."""
    t = 0.53 + 0.12 * min(max(sit.foe_bench_alive, 0) + 1, 6)
    if sit.turn <= 6:
        t += 0.1
    return t


def _has_move(view, mid: str) -> bool:
    return any(_mid(m) == mid for m in (view.comb.moves or []))


def sleep_clause_blocks(sit) -> bool:
    """Sleep Clause: only one of the foe's Pokemon may be asleep from our moves. A foe on the bench that is asleep (and was not
    put there by its own Rest) means a second sleep move simply fails."""
    for v in sit.foe_bench:
        if v.status == "slp" and not _has_move(v, "rest"):
            return True
    return False


def sleep_blocked_by_foe(sit) -> str:
    """Why a sleep move is useless against the active foe ('' = it is fine)."""
    foe = sit.foe
    if foe.status:
        return "already has a status"
    if foe.substitute:
        return "substitute"
    if to_id(foe.comb.ability or "") in SLEEP_BLOCK_ABILITIES:
        return "ability"
    if sleep_clause_blocks(sit):
        return "sleep clause"
    return ""


def sleep_score(sit, dex, p, mid: str, accuracy: float = 1.0) -> Tuple[float, str]:
    """A sleeping foe loses most of its turns, so this is among the strongest plays there is. Scored high, scaled by accuracy
    and by what the foe can do about it (Rest / Sleep Talk / a Lum or Chesto berry)."""
    if sleep_blocked_by_foe(sit):
        return 0.0, ""
    s = 0.95 if mid != "yawn" else 0.7          # Yawn gives the foe a turn to switch out
    known = known_foe_moves(sit)
    if "rest" in known or "sleeptalk" in known:
        s *= 0.6
    s *= time_value(sit) / 1.0
    s *= max(0.3, accuracy)
    if sit.foe.hp_frac < 0.25:
        s *= 0.5                                  # about to be knocked out anyway
    return s, "put to sleep"


def status_time_factor(sit, foe) -> float:
    """Poison / paralysis / burn: scaled by how long the foe will be around (its HP and its team) and how early we are."""
    f = time_value(sit)
    f *= 0.55 + 0.45 * min(1.0, foe.hp_frac / 0.7)
    return f


def spikes_score(sit, dex, p, me, foe, foe_hit: float) -> Tuple[float, str]:
    """Spikes add 1/8, 1/6, 1/4 on EVERY switch-in for the rest of the game, so the first layer is worth a lot, most of all when
    the foe has many Pokemon left. A Spikes user that just keeps attacking is wasting its job."""
    if sit.foe_spikes >= 3 or sit.foe_bench_alive < 1:
        return 0.0, ""
    s = SPIKE_LAYER_VALUE[sit.foe_spikes] * (0.3 + 0.12 * min(sit.foe_bench_alive, 5))
    if sit.turn <= 8:
        s += 0.1
    if any(_has_move(v, "rapidspin") for v in sit.foe_bench + [foe]):
        s *= 0.8                                   # a known spinner will take it down again
    if foe_hit >= 0.6 and me.hp_frac <= foe_hit:
        s *= 0.8                                   # we may not get to click it twice, but one layer still counts
    if foe.status in ("slp", "frz"):
        s += 0.2                                   # a free turn
    if _mid(sit.my_last_move) == "spikes" and sit.foe_spikes == 0:
        s *= 0.15                                  # the layer we just laid is gone at once (Rapid Spin): do not feed the loop
    elif sit.foe_spikes >= 1 and _has_move(foe, "rapidspin"):
        s *= 0.6                                   # the foe in front of us is a spinner
    s *= _stall_decay(sit.turn)
    return s, "lay spikes (early, many foes left)"


def _stall_decay(turn: int) -> float:
    """Hazard play stops being worth it in very long games (a Spikes / Rapid Spin standoff)."""
    return 1.0 if turn <= 60 else 0.5 if turn <= 120 else 0.2


def spin_bonus(sit, foe) -> float:
    """Rapid Spin is a physical attack, but its real job is removing hazards (and Leech Seed) from our side."""
    if "Ghost" in (foe.comb.types or []):
        return 0.0                                 # no effect on a Ghost, so no spin either
    b = 0.0
    loop = 1.0
    if _has_move(foe, "spikes") or "spikes" in [_mid(m) for m in (sit.foe_used or ())]:
        loop *= 0.6                                # the foe in front of us lays them straight back
    if _mid(sit.my_last_move) == "rapidspin":
        loop *= 0.5                                # spinning every turn against a layer-per-turn foe goes nowhere
    if sit.my_spikes > 0 and sit.bench:
        b += (0.35 + 0.15 * sit.my_spikes) * min(1.0, 0.5 + 0.25 * len(sit.bench))
    if "leechseed" in (sit.me.boosts or {}):
        b += 0.3
    return b * loop * _stall_decay(sit.turn)


def _setup_attack_ok(me, mid: str, dex) -> bool:
    """Does this Pokemon actually have an attack that a boost to the move's stat would improve?"""
    want = "Physical" if mid in PHYSICAL_SETUP else "Special" if mid in SPECIAL_SETUP else None
    if want is None or any(_mid(m) == "batonpass" for m in (me.usable_moves or me.comb.moves or [])):
        return True                                 # a Baton Pass user boosts for whoever receives it
    for m in me.usable_moves or me.comb.moves or []:
        if _category(dex, _mid(m)) == want:
            return True
    return False


def setup_score(sit, dex, p, mid: str) -> Tuple[float, str]:
    """Self-boosting: worth it when the foe cannot punish the turn, we have an attack the boost improves, and there is a team
    left to sweep. More worth the earlier it happens (a boost lasts until we leave), less once we are already at +2."""
    me, foe = sit.me, sit.foe
    if not _setup_attack_ok(me, mid, dex):
        return 0.0, ""
    key = ATTACK_STAT.get(mid, "atk")
    stage = (me.boosts or {}).get(key, 0)
    foe_avg, foe_mx = _foe_hit_vs(sit, dex, me)
    big = mid in ("dragondance", "swordsdance", "calmmind")
    if stage >= 4 or (stage >= 2 and not (big and foe_avg < 0.12)):
        return 0.0, ""                              # +2 is enough to start attacking, unless the foe cannot touch us
    if foe_mx >= me.hp_frac and foe.status not in ("slp", "frz"):
        return 0.0, ""                              # it would be KO'd while setting up
    hits_to_live = (me.hp_frac / foe_avg) if foe_avg > 0 else 9.0
    if hits_to_live < 2.0 and foe.status not in ("slp", "frz"):
        return 0.0, ""
    s = 0.82 - 0.14 * stage
    s += 0.25 if foe_avg < 0.15 else 0.1 if foe_avg < 0.3 else 0.0
    if foe.status in ("slp", "frz"):
        s += 0.3
    elif foe.status == "par":
        s += 0.08
    if foe_attack_prob(sit, dex) < 0.45:
        s += 0.12
    s *= 0.6 + 0.1 * min(sit.foe_bench_alive + 1, 4)       # boosts have more to sweep through early
    known = known_foe_moves(sit)
    if any(m in PHAZERS or m in ("haze", "encore", "perishsong") for m in known):
        s *= 0.6
    if me.hp_frac < 0.5:
        s *= 0.6
    if _has_move(me, "batonpass") or any(_mid(m) == "batonpass" for m in me.usable_moves):
        s += 0.12                                   # boosts are exactly what a passer wants to collect first
    return s, "set up"


def score_batonpass(sit, dex, p) -> tuple:
    """Baton Pass moves boosts (and Substitute, Leech Seed...) to the next Pokemon. Rule of thumb:
    - boosted by 1+ stages: pass, the more the better (the boosts are the whole point);
    - not boosted but a setup move is still a safe click: set up FIRST (that move scores higher), passing is a poor choice;
    - not boosted and it cannot safely set up: a 'dry' pass is still fine to get out of a bad matchup."""
    me, foe = sit.me, sit.foe
    if not sit.can_switch or me.trapped or not sit.bench:
        return ("skip",)
    up = boost_total(me, ("atk", "spa", "spe", "def", "spd"))
    foe_avg, foe_mx = _foe_hit_vs(sit, dex, me)
    if up >= 1:
        s = 0.55 + 0.17 * min(up, 4)
        if me.hp_frac < 0.3:
            s += 0.1                               # nothing more to do here, get the boosts out
        if up >= 2 and foe_mx < me.hp_frac * 0.8:
            s -= 0.1                               # safe to take one more boost first
        return ("set", s, "baton pass the boosts")
    can_set_up = False
    for m in me.usable_moves:
        if _mid(m) in SETUP_MOVES:
            sc, _ = setup_score(sit, dex, p, _mid(m))
            if sc > 0:
                can_set_up = True
    if can_set_up:
        return ("set", 0.02, "baton pass: set up first")
    s = 0.0
    threatened = foe_mx >= me.hp_frac * 0.8
    if threatened or me.hp_frac < 0.4:
        s = 0.34 + 0.1 * min(1.0, foe_avg)
        if me.substitute:
            s += 0.2
    elif "leechseed" in (me.boosts or {}):
        s = 0.2
    return ("set", s, "dry baton pass out of a bad spot")


def foe_setup_threat(sit) -> int:
    """Total stat stages the active foe is up (attack, special attack, speed, defences)."""
    return boost_total(sit.foe)


def foe_may_setup(sit) -> bool:
    return any(m in SETUP_MOVES for m in known_foe_moves(sit))


def pass_receiver_bonus(sit, dex, b) -> float:
    """After a Baton Pass: who gets the most from the passed boosts? An attacker whose attacking stat is up, or a fast mon when
    speed is up; a Pokemon that cannot use the boosts (no matching attack) gets nothing."""
    boosts = sit.me.boosts or {}
    phys = boosts.get("atk", 0)
    spec = boosts.get("spa", 0)
    spe = boosts.get("spe", 0)
    cats = [_category(dex, _mid(m)) for m in (b.comb.moves or [])]
    bonus = 0.0
    if phys > 0 and "Physical" in cats:
        bonus += 0.18 * min(phys, 3)
    if spec > 0 and "Special" in cats:
        bonus += 0.18 * min(spec, 3)
    if spe > 0:
        bonus += 0.08 * min(spe, 3)
    if boosts.get("def", 0) > 0 or boosts.get("spd", 0) > 0:
        bonus += 0.05 * min(boosts.get("def", 0) + boosts.get("spd", 0), 4)
    return bonus
