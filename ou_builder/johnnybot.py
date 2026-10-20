"""BotOfficerJohnny, version 2: the same Arcanine / Breloom / Spikes team (examples/officerjohnny/, unchanged), played on the Claude engine
(claudebot.py).

Why: his last 43 live games were 43 losses, most of them 6-2 or 6-3, nearly all against the evolved Blissey / Claydol / Dugtrio / Milotic /
Skarmory / Tyranitar stall team. In the offline simulator the first version (johnny.py, kept as persona "officerjohnny_classic") scored
0.04 against the pool. Its rules were a fixed table of "who fights what" and every handler always returned a move, so nothing ever left a
bad match-up: Arcanine traded 6% Flamethrowers for 31% Seismic Tosses with Blissey for four turns, Flygon came in on Blissey's Ice Beam and
died, Breloom Mach Punched a Claydol (resisted) until Psychic took it, Forretress laid Spikes into a Rapid Spin Claydol.
The engine decides every switch with the damage calculator on the position in front of it (our own Spikes on entry, sleep turns,
calibrated foe damage, survivors only, wall breaking against healers). The handlers below keep the team's own know-how (the write-up and
ABR's replays) and hand back None whenever "hit it with the best move or find a better match-up" is the right answer, so the engine can
switch.

  ARCANINE    Thief once on a healthy foe that cannot hurt it much (it takes the foe's Leftovers); Extreme Speed to finish, and always on
              Dugtrio; Hidden Power Ice on Dragons / Flyers.
  BRELOOM     Spore (Sleep Clause, not Grass, no Substitute, no Guts); against a sleeping foe Substitute then Focus Punch behind it; Focus
              Punch behind a Substitute; Mach Punch to finish or against a Dugtrio / boosted Tyranitar. Never Focus Punch unprotected into
              a foe that can hit it.
  REGISTEEL   Thunder Wave (not Ground / Electric / Natural Cure Blissey); Explosion when low and it is a good trade.
  TYRANITAR   (special) Claude's Tyranitar: Pursuit only when it finishes or the foe will flee; else the best hit.
  FLYGON      out when the foe has shown an Ice move (or is an Ice-capable special wall) and it is not faster with a KO.
  FORRETRESS  Rapid Spin our Spikes away; Spikes while they pay (once against a spinner); Explosion before it goes down for nothing.
"""
from __future__ import annotations

from typing import Optional

from . import claudebot as cb
from . import johnny as jc
from .brain import Action
from .dex import effectiveness
from .spenser import ICE_MOVES

ICE_HITTERS = {"blissey", "chansey", "milotic", "suicune", "starmie", "swampert", "lapras", "cloyster", "walrein", "jynx", "regice",
               "dewgong", "vaporeon", "jirachi", "snorlax", "gengar", "salamence", "tyranitar"}
HP_ICE_TARGETS = ("salamence", "flygon", "zapdos", "gliscor", "altaria", "kingdra", "dragonite", "breloom", "celebi", "exeggutor")
EXPLODE_OK = 0.45           # Explosion is worth it when it takes this much of the foe (or KOs)


def _st(t: cb.C) -> dict:
    st = t.st
    st.setdefault("thief", set())
    return st


def _sleep_clause(t: cb.C) -> bool:
    return any(x.status == "slp" and x.hp_frac > 0 for x in [t.foe] + list(t.sit.foe_bench or ()))


def _ftype(t: cb.C, *ts) -> bool:
    return any(x in (t.foe.comb.types or ()) for x in ts)


def _foe_rest_sleep(t: cb.C) -> bool:
    return cb.free_turns_left(t) > 0


def h_arcanine(t: cb.C) -> Optional[Action]:
    st, foe, f = _st(t), t.foe, t.fid
    avg_in, mx_in = t.foe_hit()
    es = t.my_best(("extremespeed",))
    if es and es[0][0] >= foe.hp_frac and (not t.faster or foe.hp_frac <= 0.4 or f == "dugtrio"):
        return t.move("extremespeed", "Extreme Speed finishes it")
    if f == "dugtrio" and t.can("extremespeed"):
        return t.move("extremespeed", "Dugtrio: Extreme Speed first")
    if (t.can("thief") and f not in st["thief"] and foe.hp_frac > 0.5 and mx_in < 0.35 and not t.foe_boosted
            and foe.status != "slp" and not foe.substitute):
        st["thief"].add(f)
        return t.move("thief", f"Thief: take {f}'s item")
    for n in t.moves:
        if n == "hiddenpowerice" and f in HP_ICE_TARGETS:
            hp = t.my_best((n,))
            fire = t.my_best(("flamethrower",))
            if hp and (not fire or hp[0][0] >= fire[0][0]):
                return t.move(n, f"Hidden Power Ice on {f}")
    return None


def h_breloom(t: cb.C) -> Optional[Action]:
    me, foe, f = t.me, t.foe, t.fid
    sub = me.substitute
    avg_in, mx_in = t.foe_hit()
    ghost = _ftype(t, "Ghost")
    asleep = foe.status == "slp"
    mp = t.my_best(("machpunch",))
    if mp and mp[0][0] >= foe.hp_frac and not ghost:
        return t.move("machpunch", "Mach Punch finishes it")
    if (f == "dugtrio" or (f == "tyranitar" and t.foe_boosted)) and mp and not ghost:
        return t.move("machpunch", f"Mach Punch: {f} is faster")
    fp = t.my_best(("focuspunch",)) if not ghost else []
    if asleep and not ghost:
        wakes_soon = _foe_rest_sleep(t) and cb.free_turns_left(t) <= 1
        if not sub and t.can("substitute") and me.hp_frac > 0.3 and not wakes_soon and t.last != "substitute":
            return t.move("substitute", f"{f} is asleep: Substitute")
        if fp:
            return t.move("focuspunch", f"{f} is asleep: Focus Punch")
    can_spore = (t.can("spore") and not foe.status and not _ftype(t, "Grass") and not foe.substitute and not _sleep_clause(t)
                 and t.foe_last not in ("protect", "detect") and not t.foe_may_have_guts())
    if can_spore and not (mx_in >= me.hp_frac and not t.faster):
        return t.move("spore", f"Spore {f}")
    if sub and fp and t.foe_last not in ("protect", "detect"):
        return t.move("focuspunch", "behind a Substitute: Focus Punch")
    # a Substitute is worth it against a foe that is paralysed / poisoned or barely hurts us
    if (not sub and t.can("substitute") and me.hp_frac > 0.55 and t.last != "substitute" and fp
            and (foe.status in ("par", "psn", "tox", "brn") or mx_in < 0.25)):
        return t.move("substitute", "Substitute, then Focus Punch")
    return None


def h_registeel(t: cb.C) -> Optional[Action]:
    me, foe, f = t.me, t.foe, t.fid
    avg_in, mx_in = t.foe_hit()
    if t.can("explosion") and not _ftype(t, "Ghost") and not t.foe_sleeping_free:
        _, mxd = t.dmg(me, foe, t.moves["explosion"])
        good = mxd >= min(foe.hp_frac, EXPLODE_OK) and foe.hp_frac > 0.25
        if good and (me.hp_frac < 0.3 or (mx_in >= me.hp_frac and not t.faster)):
            return t.move("explosion", "Explosion: it goes down anyway, take the foe with it")
    if (t.can("thunderwave") and not foe.status and not foe.substitute and not _ftype(t, "Ground", "Electric") and f != "blissey"
            and foe.hp_frac > 0.4 and not t.foe_may_have_guts() and t.sit.foe_bench_alive > 0):
        return t.move("thunderwave", f"Thunder Wave {f}")
    return None


def h_flygon(t: cb.C) -> Optional[Action]:
    foe, f = t.foe, t.fid
    eq = t.my_best(("earthquake",))
    kos = t.faster and eq and eq[0][1] >= foe.hp_frac
    ice = bool(t.revealed & ICE_MOVES) or (f in ICE_HITTERS and not t.revealed)
    if ice and not kos:
        safe = t.survivors()
        if safe:
            a = t.leave_for_better(f"{f} has an Ice move: Flygon out", margin=-0.3, only=safe)
            if a:
                return a
    return None


def h_forretress(t: cb.C) -> Optional[Action]:
    me, foe, f, sit = t.me, t.foe, t.fid, t.sit
    avg_in, mx_in = t.foe_hit()
    if t.can("explosion") and not _ftype(t, "Ghost") and not t.foe_sleeping_free:
        _, mxd = t.dmg(me, foe, t.moves["explosion"])
        good = mxd >= min(foe.hp_frac, EXPLODE_OK) and foe.hp_frac > 0.25
        if good and (me.hp_frac < 0.3 or (mx_in >= me.hp_frac and not t.faster)):
            return t.move("explosion", "Explosion before it goes down for nothing")
    if t.can("rapidspin") and sit.my_spikes and not _ftype(t, "Ghost") and mx_in < me.hp_frac:
        return t.move("rapidspin", "Rapid Spin: Spikes on our side")
    layers = sit.foe_spikes or 0
    spinner = f in cb.SPINNERS or "rapidspin" in t.revealed
    if (t.can("spikes") and layers < (1 if spinner else 3) and sit.foe_bench_alive >= (2 if layers else 1) and not t.taunted_foe()
            and mx_in < me.hp_frac * 0.6):
        return t.move("spikes", f"Spikes (layer {layers + 1})")
    return None


HANDLERS = {"arcanine": h_arcanine, "breloom": h_breloom, "registeel": h_registeel, "tyranitar": cb.h_tyranitar,
            "flygon": h_flygon, "forretress": h_forretress}


def decide_script(sit, dex, persona, rng, mem):
    import os
    h = HANDLERS
    if os.environ.get("JB_DROP"):
        h = {k: v for k, v in HANDLERS.items() if k not in os.environ["JB_DROP"].split(",")}
    return cb.decide_script(sit, dex, persona, rng, mem, handlers=h)


def forced_switch(sit, dex, persona, rng, mem=None):
    return cb.forced_switch(sit, dex, persona, rng, mem)


def sanitize(sit, dex):
    """On top of the engine's "never" rules: no Focus Punch without a Substitute (or a sleeping foe), no Spore into Sleep Clause."""
    return jc.sanitize(sit, dex)
