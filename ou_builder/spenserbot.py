"""BotSpenser, version 2: Lanturn's team played on the Claude engine (claudebot.py).

Why: in his last 61 live games the guide-only Spenser (spenser.py, kept as persona "spenser_classic") lost 61 times, nearly always 6-0, to the
evolved Blissey / Claydol / Dugtrio / Milotic / Skarmory / Tyranitar team. The guide's hard-wired plans were exploited: the "Blissey loop"
(Gengar Wisp/Taunt <-> Skarmory Protect) let one Blissey Ice Beam Gengar and Soft-Boil every time the 2-turn Taunt ran out, and it took
Flygon, Gengar and Skarmory with it. The Claude engine decides every switch with the damage calculator on the position in front of it (our
own Spikes on entry, sleep turns, calibrated foe damage, survivors only, wall breaking against healers) and leaves only the Pokemon-specific
know-how to handlers. The guide's know-how that survived testing is kept here:

  LANTURN  turn-1 Protect to scout Metagross / Salamence / Swampert; Thunderbolt / Ice Beam / Hydro Pump by damage (Hydro Pump only when Lanturn
           lives through the reply - it can miss); against an Earthquake user it leaves unless it is faster and KOs; Protect on alternate turns
           while the foe is poisoned / burned (Leftovers + status ticks).
  GYARADOS Dragon Dance as long as it keeps enough HP to land the hits it then needs (the guide's rule, with calibrated / sleep-aware damage);
           KO with Hidden Power before Double-Edge.
  FLYGON   Protect / Earthquake alternation against Metagross, Registeel and an unboosted Tyranitar; Toxic what has no Ice move; Protect to heal.
  GENGAR, SKARMORY, BLISSEY: the Claude bot's handlers (Taunt healers then hand over, Spikes, Toxic, Drill Peck; cures, Soft-Boiled).
  SKARMORY also follows the guide's "vs a Rapid Spin user, Drill Peck instead of Spikes" (Toxic it first).

TEAM (examples/spenser_team.txt; Lanturn is fixed, the rest was chosen in the offline simulator, 240 games per line, seeds 11 and 23):
  Lanturn (unchanged) / Zapdos (HP Grass) / Gyarados (unchanged) / Blissey (unchanged) / Flygon (Earthquake, Toxic, Protect, Flamethrower) /
  Skarmory (Spikes, Drill Peck, Protect, Toxic). The old team is examples/spenser_team_classic.txt. The guide Skarmory (Roar, no Toxic)
  could not break the stall team at all; Toxic on Skarmory was the single biggest change against it.
  v2.1: a Rock resist is back. Live, a Dragon Dance Tyranitar lead swept all six (Lanturn's scouting Protect gave it the first Dance;
  nothing on the team resisted Rock Slide or took Earthquake). Flygon replaced Tyranitar: offense team 22 -> 48 wins of 80, stall 61 -> 72,
  balance 60 -> 27 (Tyranitar's Pursuit on Gengar / Starmie is gone); overall 0.600 -> 0.629 (seed 11), 0.621 -> 0.633 (seed 23).
"""
from __future__ import annotations

import math
from typing import Optional

from . import claudebot as cb
from .brain import Action, MonView, _dmg
from .spenser import ICE_MOVES, alternate, protect_ok, toxic_ok

EQ_THREAT = 0.40            # an Earthquake that takes this much of Lanturn is a reason to leave


def h_lanturn(t: cb.C) -> Optional[Action]:
    f, foe, me = t.fid, t.foe, t.me
    if t.turn == 1 and f in ("metagross", "salamence", "swampert") and protect_ok(t):
        return t.move("protect", f"turn 1 Protect vs {f}: scout the set")
    avg_in, mx_in = t.foe_hit()
    # the guide: "assume any Pokemon that has Earthquake usage will use Earthquake on it, so Lanturn should switch unless it knows it is faster
    # and can KO with Ice Beam or Thunderbolt"
    eq = 0.0
    if "earthquake" in t.known:
        eq, _ = _dmg(t.dex, t.sit.foe, me, "earthquake", t.fld)        # (t.sit is calibrated: the foe's real hitting power)
        eq *= t.sleep_f
    kos = [x for x in t.my_best(("icebeam", "thunderbolt")) if x[1] >= foe.hp_frac]
    if eq >= EQ_THREAT and not (t.faster and kos):
        safe = t.survivors()
        if safe:
            a = t.leave_for_better(f"{f} may Earthquake ({eq:.0%})", margin=-0.2, only=safe)
            if a:
                return a
    if t.faster and kos:
        return t.move(kos[0][2], f"faster and {kos[0][2]} KOs {f}")
    # status on the foe: alternate Protect with the attack (Leftovers and the poison / burn tick for free)
    if foe.status in ("psn", "tox", "brn") and protect_ok(t) and t.last != "protect" and mx_in < me.hp_frac:
        return t.move("protect", f"{f} is {foe.status}: Protect while it ticks")
    scored = []
    for avg, mx, n in t.my_best(("thunderbolt", "icebeam", "hydropump", "surf")):
        if n == "hydropump" and mx_in >= me.hp_frac:
            continue                                            # "Hydro Pump can miss and should only be used if it can live after using it"
        scored.append((avg + (0.5 if mx >= foe.hp_frac else 0.0), n))
    # only claim the turn with a hit that matters: a 12% Hydro Pump into Blissey while eating 20% Seismic Tosses (the sim) is the engine's
    # business (wall breaker / outclassed / the brain), not Lanturn's
    if scored and (max(scored)[0] >= 0.25 or avg_in < 0.15):
        return t.move(max(scored)[1], f"attack {f}")
    return None


def h_gyarados(t: cb.C) -> Optional[Action]:
    """The guide: Dragon Dance as many times as it can get away with, keeping enough HP for the hits that follow; at a KO, check whether one
    more Dance is still safe first; Hidden Power before Double-Edge."""
    me, foe, f = t.me, t.foe, t.fid
    attacks = ("hiddenpowerflying", "earthquake", "doubleedge", "return", "waterfall", "surf")
    d_avg, d_max = t.foe_hit()
    stage = (me.boosts or {}).get("atk", 0)
    cands = t.my_best(attacks)

    def hits_to_ko(up: int) -> int:
        view = MonView(comb=me.comb, hp_frac=me.hp_frac, status=me.status, usable_moves=me.usable_moves,
                       boosts=dict(me.boosts or {}, atk=min(6, stage + up), spe=min(6, (me.boosts or {}).get("spe", 0) + up)),
                       substitute=me.substitute)
        best = 0.0
        for n in attacks:
            if n in t.moves:
                a, _ = _dmg(t.dex, view, foe, t.moves[n], t.fld)
                best = max(best, a * (0.9 if n == "doubleedge" else 1.0))
        return 99 if best <= 0.005 else max(1, math.ceil(foe.hp_frac / best - 1e-9))

    phazer = bool(t.known & {"roar", "whirlwind", "haze"})
    if t.can("dragondance") and stage < 6 and not phazer and me.status not in ("slp", "frz"):
        n_next = hits_to_ko(1)
        reserve = n_next * d_max
        if me.hp_frac - d_max >= reserve + 0.02 and d_max < me.hp_frac:
            return t.move("dragondance", f"Dragon Dance (then {n_next} hit(s), keeping {reserve:.0%})")
    ko = [(a, mx, n) for a, mx, n in cands if a >= foe.hp_frac * 0.98 or mx >= foe.hp_frac * 1.05]
    if ko:
        order = {"hiddenpowerflying": 0, "earthquake": 1, "waterfall": 1, "surf": 2, "return": 2, "doubleedge": 3}
        ko.sort(key=lambda x: order.get(x[2], 3))
        return t.move(ko[0][2], "KO")
    if cands and (stage > 0 or d_max * hits_to_ko(0) < me.hp_frac):
        pick = max(cands, key=lambda x: x[0] * (0.9 if x[2] == "doubleedge" else 1.0))
        return t.move(pick[2], "attack")
    return None          # cannot set up or win the exchange: the engine finds the answer (Intimidate has already done its job)


def h_flygon(t: cb.C) -> Optional[Action]:
    me, foe, f = t.me, t.foe, t.fid
    eq = t.my_best(("earthquake",))
    avg_in, mx_in = t.foe_hit()
    ice = bool(t.revealed & ICE_MOVES)
    if ice and not (t.faster and eq and eq[0][1] >= foe.hp_frac):
        safe = t.survivors()
        if safe:
            a = t.leave_for_better(f"{f} has an Ice move: Flygon out", margin=-0.3, only=safe)
            if a:
                return a
    if f in ("metagross", "registeel") or (f == "tyranitar" and not t.foe_boosted):
        return alternate(t, "protect", "earthquake", f"{f}: Protect / Earthquake")
    if eq and t.faster and eq[0][1] >= foe.hp_frac:
        return t.move("earthquake", f"Earthquake KOs {f}")
    if t.can("toxic") and toxic_ok(t) and foe.hp_frac > 0.4 and not foe.status and avg_in < 0.35:
        return t.move("toxic", f"Toxic {f}")
    if protect_ok(t) and (foe.status in ("psn", "tox", "brn") or me.hp_frac < 0.85) and mx_in < me.hp_frac:
        return t.move("protect", "Protect: heal / let the status work")
    return None


def h_skarmory(t: cb.C) -> Optional[Action]:
    """The guide: "When facing a rapid spin user, spam Drill Peck instead of setting spikes." (In the sim Skarmory laid Spikes into Claydol,
    which spun them away, over and over.) Against a spinner: Roar boosts, Toxic it, then Drill Peck; Spikes go down once it is gone."""
    f, foe, sit = t.fid, t.foe, t.sit
    spinner = f in cb.SPINNERS or "rapidspin" in t.revealed
    if spinner and sit.foe_bench_alive > 0:
        avg_in, _ = t.foe_hit()
        if t.foe_boosted and t.can("roar"):
            return t.move("roar", "Roar the boosts away")
        if t.can("toxic") and toxic_ok(t) and not foe.status:
            return t.move("toxic", f"{f} spins: Toxic it instead of Spikes")
        if foe.status in ("psn", "tox") and protect_ok(t) and t.last != "protect" and avg_in < 0.3:
            return t.move("protect", f"{f} is poisoned: Protect")
        peck = t.my_best(("drillpeck",))
        if peck and peck[0][0] > 0:
            return t.move("drillpeck", f"{f} spins: Drill Peck instead of Spikes")
    return cb.h_skarmory(t)


HANDLERS = {"lanturn": h_lanturn, "gyarados": h_gyarados, "flygon": h_flygon,
            "gengar": cb.h_gengar, "skarmory": h_skarmory, "blissey": cb.h_blissey,
            "tyranitar": cb.h_tyranitar, "swampert": cb.h_swampert, "zapdos": cb.h_zapdos}


def decide_script(sit, dex, persona, rng, mem):
    return cb.decide_script(sit, dex, persona, rng, mem, handlers=HANDLERS)


def forced_switch(sit, dex, persona, rng, mem=None):
    return cb.forced_switch(sit, dex, persona, rng, mem)
