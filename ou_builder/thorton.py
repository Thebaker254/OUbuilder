"""BotThorton: Noland's cartridge AI, optimised.

Noland (cartridge.py / emerald_ai.py) plays exactly like the Pokemon Emerald Battle Factory Brain: every move starts at 100 and the game's
three AI scripts (Basic, Strong, Expert) add or subtract points; the top score is played. That AI has well-known blind spots, and it
never switches on its own. Thorton keeps the cartridge's scores as the base and adds a fourth script ("Thorton") plus a switch layer.

MOVE SCORING (points on the cartridge's own scale; the game's scripts move a score by -12 .. +10):
  T1 real damage   the cartridge sees Hidden Power as a 1-power Normal move and ignores held items and calc details: the hardest hitter gets
                   +4, others in proportion; a sure KO (by the real calc) +6, +3 more for a priority move when we are slower or about to fall.
  T2 dead moves    -20 for a move that cannot work with what the battle has shown: no effect on the type / revealed ability, status into a
                   statused / Substitute / Sleep Clause foe, Spikes at 3 layers or with no foe left, Roar with nothing to drag in, Protect
                   twice in a row, healing at full HP, Explosion into a Ghost, Dream Eater on an awake foe, Sleep Talk while awake.
  T3 status        sleep +5 (Sleep Clause respected), Toxic on a foe we cannot hurt much +3, Thunder Wave on a faster attacker +3,
                   Will-O-Wisp on a physical attacker +3; none of it into a foe that is about to knock us out (-4).
  T4 setup         a boost move +3 when the foe barely hurts us and we are healthy, -6 when the foe can knock us out.
  T5 recovery      +6 below 50% HP when the heal outpaces the foe's hit, -4 above 80%.
  T6 Spikes        +3 for the first layer with 3+ foes left, +1 for later ones; -4 when the foe is a known spinner with its bench intact.
  T7 Explosion     +4 when it KOs or takes 60%+ while we are low / about to fall anyway, -6 otherwise (not on the last foe, never on a Ghost).
  T8 free turns    the foe sleeps through its own Rest: status moves -6, the best hit / setup +3.
  T10 cures       Aromatherapy / Heal Bell +6 when we are badly poisoned / burned / paralysed or a teammate sleeps / is badly poisoned.
  T9 boosted foe   Roar / Whirlwind / Haze +6 (the cartridge waits for +3); no Protect into a boosted foe that takes no residual damage.

SWITCHING (the cartridge almost never switches; these run before the move choice, using the same damage calculator as the Claude engine:
own Spikes on entry, calibrated foe damage, sleep turns):
  S1 danger        the foe's best hit KOs us, we do not KO first and we still have 50%+ HP -> the best answer that survives coming in,
                   if it does better than staying. (Unguarded - any HP, any survivor - it cost 0.07: it fed the foe free hits.)
  S2 outclassed    our best hit < 10% while it takes 20%+ of us -> the best surviving answer, if it does better than staying.
  S3 absorb        the foe's last attack is absorbed by a bench Pokemon (Volt / Water Absorb, Flash Fire, Levitate) and it is our weakness.
  S4 clearly better a healthy surviving answer scores 0.4 better than staying.
  Never: while the foe sleeps through its Rest, a switch-in our own Spikes (or Spikes + the hit) would knock out, a 4th switch in a row;
  every switch in a row is less likely (x0.45). After a faint the best answer comes in (not the cartridge's "next in the party").
"""
from __future__ import annotations

import random
from dataclasses import replace
from typing import Dict, Optional

from . import claudebot as cb
from . import movelogic as ml
from . import spenser
from .brain import Action, _dmg, _faster, _field
from .dex import effectiveness
from .ids import to_id

SLEEP = {"spore", "sleeppowder", "hypnosis", "lovelykiss", "sing", "grasswhistle", "yawn"}
STATUS = SLEEP | {"toxic", "poisonpowder", "poisongas", "willowisp", "thunderwave", "stunspore", "glare"}
HEAL = {"recover", "softboiled", "milkdrink", "slackoff", "moonlight", "morningsun", "synthesis", "rest", "wish"}
SETUP = {"swordsdance", "dragondance", "calmmind", "bulkup", "curse", "agility", "amnesia", "irondefense", "cosmicpower", "growth",
         "meditate", "howl", "sharpen", "tailglow", "bellydrum", "acidarmor", "barrier"}
ABSORB = {"voltabsorb": "Electric", "waterabsorb": "Water", "flashfire": "Fire", "levitate": "Ground"}
DEAD = -20
import os as _os
OFF = set(filter(None, _os.environ.get("THOFF", "").split(",")))      # experiments: switch terms off (t1..t8, s1..s4)


S1_HP = float(_os.environ.get("TH_S1HP", 0.5))          # S1 only for a Pokemon worth saving (50%+ HP) ...
S1_MARGIN = float(_os.environ.get("TH_S1M", 0.0))        # ... and only to an answer that does better than staying
SW_MARGIN = float(_os.environ.get("TH_SWM", 0.4))


def on(term: str) -> bool:
    return term not in OFF


def _move(dex, mv):
    try:
        return dex.get_move(mv)
    except KeyError:
        return None


def _real_type(dex, mid: str, m: dict) -> str:
    return m.get("type", "")


def _clause(sit) -> bool:
    return any(x.status == "slp" and x.hp_frac > 0 for x in [sit.foe] + list(sit.foe_bench or ()))


def _abilities(dex, species: str) -> set:
    try:
        return {to_id(a) for a in dex.get_species(species).get("abilities") or []}
    except Exception:
        return set()


def thorton_scores(sit, dex, rng, st: dict) -> Dict[str, float]:
    """The cartridge's scores plus the Thorton script (points on the cartridge scale)."""
    from .cartridge import score_moves
    base = score_moves(sit, dex, rng)
    t = cb.C(sit, dex, st)
    me, foe = sit.me, sit.foe
    fld = _field(sit)
    avg_in, mx_in = t.foe_hit()
    faster = _faster(me, foe) is True
    foe_kos_us = mx_in >= me.hp_frac * 0.95
    free = t.foe_sleeping_free
    fab = to_id(foe.comb.ability or "")
    boosted = any(v > 0 for k, v in (foe.boosts or {}).items() if k in ("atk", "def", "spa", "spd", "spe"))
    blocks = spenser.ability_blocks(foe)
    dmg = {}
    for mv in me.usable_moves:
        m = _move(dex, mv)
        if m and m.get("category") != "Status":
            a, x = _dmg(dex, me, foe, mv, fld)
            if to_id(mv) in ("explosion", "selfdestruct"):
                continue
            dmg[mv] = (a, x, m)
    top = max([a for a, _, _ in dmg.values()] or [0.0])
    out: Dict[str, float] = {}
    for mv in me.usable_moves:
        mid = to_id(mv)
        m = _move(dex, mv)
        s = float(base.get(mv, 100))
        if m is None:
            out[mv] = s
            continue
        cat = m.get("category")
        d = 0.0
        # ---- T2 dead moves
        dead = False
        if cat != "Status":
            mt = _real_type(dex, mid, m)
            if effectiveness(mt, foe.comb.types) == 0 or ABSORB.get(fab) == mt:
                dead = True
            if mid == "dreameater" and foe.status != "slp":
                dead = True
            if mid in ("explosion", "selfdestruct") and "Ghost" in (foe.comb.types or ()):
                dead = True
            if mid == "focuspunch" and not me.substitute and foe.status != "slp" and avg_in > 0.05:
                d -= 6
        else:
            if mid in STATUS and (foe.status or foe.substitute or mid in blocks):
                dead = True
            if mid in SLEEP and _clause(sit):
                dead = True
            if mid in ("toxic", "poisonpowder", "poisongas") and any(x in foe.comb.types for x in ("Poison", "Steel")):
                dead = True
            if mid == "willowisp" and "Fire" in foe.comb.types:
                dead = True
            if mid in ("thunderwave",) and any(x in foe.comb.types for x in ("Ground", "Electric")):
                dead = True
            if mid == "spikes" and (sit.foe_spikes >= 3 or sit.foe_bench_alive <= 0):
                dead = True
            if mid in ("roar", "whirlwind") and sit.foe_bench_alive <= 0:
                dead = True
            if mid in ("protect", "detect") and to_id(sit.my_last_move) in ("protect", "detect"):
                dead = True
            if mid in ("protect", "detect") and boosted and foe.status not in ("psn", "tox", "brn") and on("t9"):
                dead = True                                  # Protect only gives a boosted foe another turn
            if mid in HEAL and me.hp_frac >= 0.999:
                dead = True
            if mid == "sleeptalk" and me.status != "slp":
                dead = True
            if mid in ("aromatherapy", "healbell") and not (me.status or any(b.status for b in sit.bench)):
                dead = True
        if dead and on("t2"):
            out[mv] = s + DEAD
            continue
        # ---- T1 real damage: only where the cartridge is blind (Hidden Power = a 1-power Normal move to it, so it is marked "not the
        #      strongest" (-1) and never "can faint" (+4)); the cartridge's own "strongest move" and KO rules stay as they are
        if mv in dmg and mid.startswith("hiddenpower") and on("t1"):
            a, x, _ = dmg[mv]
            if a >= top * 0.999 and top > 0.02:
                d += 1
            if x >= foe.hp_frac:
                d += 4
        # ---- T3 status
        if mid in STATUS and on("t3"):
            if foe_kos_us and not free:
                d -= 4
            elif mid in SLEEP:
                d += 5
            elif mid in ("toxic", "poisonpowder") and top < 0.25 and foe.hp_frac > 0.5:
                d += 3
            elif mid in ("thunderwave", "stunspore", "glare") and not faster and foe.hp_frac > 0.4:
                d += 3
            elif mid == "willowisp" and cb.foe_is_physical(sit, dex):
                d += 3
            if free and mid not in SLEEP:
                d -= 6
        # ---- T4 setup
        if mid in SETUP and on("t4"):
            if foe_kos_us and not free:
                d -= 6
            elif (avg_in < 0.2 or free) and me.hp_frac > 0.6:
                d += 3
        # ---- T5 recovery
        if mid in HEAL and on("t5"):
            heal = 1.0 if mid == "rest" else 0.5
            if me.hp_frac < 0.5 and avg_in < min(heal, 1.0 - me.hp_frac) and not (mid == "rest" and mx_in >= 1.0):
                d += 6
            elif me.hp_frac > 0.8:
                d -= 4
        # ---- T6 Spikes
        if mid == "spikes" and on("t6"):
            spinner = t.fid in cb.SPINNERS or "rapidspin" in t.revealed
            if spinner and sit.foe_bench_alive > 0:
                d -= 4
            elif sit.foe_spikes == 0 and sit.foe_bench_alive >= 3:
                d += 3
            elif sit.foe_bench_alive >= 2:
                d += 1
            if foe_kos_us:
                d -= 3
        # ---- T7 Explosion
        if mid in ("explosion", "selfdestruct") and on("t7"):
            a, x = _dmg(dex, me, foe, mv, fld)
            good = (a >= foe.hp_frac or a >= 0.6) and sit.foe_bench_alive > 0
            if good and (me.hp_frac < 0.35 or (foe_kos_us and not faster)):
                d += 4
            else:
                d -= 6
        # ---- T10 cures: a badly poisoned / burned / paralysed user (or a sleeping teammate) is cured before it Soft-Boils itself to death
        if mid in ("aromatherapy", "healbell") and on("t10") and (me.status in ("tox", "brn", "par")
                                                                   or any(b.status in ("slp", "tox", "frz") for b in sit.bench)):
            d += 6
        # ---- T9 phazing: the cartridge only Roars at +3; a boosted foe is Roared / Hazed at once
        if mid in ("roar", "whirlwind", "haze") and boosted and on("t9") and (mid == "haze" or sit.foe_bench_alive > 0):
            d += 6
        # ---- T8 free turns
        if free and on("t8") and mv in dmg and dmg[mv][0] >= top * 0.99 and top > 0.05:
            d += 3
        if free and on("t8") and mid in SETUP:
            d += 3
        out[mv] = s + d
    return out


# --------------------------------------------------------------------------- switching
def _switch(sit, dex, st: dict, rng) -> Optional[Action]:
    if not sit.can_switch or sit.me.trapped or not sit.bench or sit.me.status == "frz":
        return None
    if sit.switch_streak >= 3:
        return None
    t = cb.C(sit, dex, st)
    if t.foe_sleeping_free:
        return None
    run = max(st.get("sw_run", 0), sit.switch_streak or 0)
    if run and rng.random() >= spenser.SWITCH_DECAY ** run:
        return None
    safe = t.survivors()
    best = t.best_attack()
    give = best[0] if best else 0.0
    avg_in, _ = t.foe_hit()
    # S1 danger
    if t.in_danger() and safe and on("s1") and sit.me.hp_frac >= S1_HP:
        a = t.leave_for_better("thorton: about to be knocked out", margin=S1_MARGIN, only=safe)
        if a:
            return a
    # S3 absorb: the foe's last attack is soaked by a bench ability and it hurts us
    last = to_id(sit.foe_last_move or "")
    lm = _move(dex, last) if last else None
    if lm and lm.get("category") != "Status" and avg_in >= 0.25 and on("s3"):
        for sid in safe:
            b = t.bench[sid]
            if ABSORB.get(to_id(b.comb.ability or "")) == lm.get("type"):
                return t.go((sid,), f"thorton: {b.comb.ability} absorbs {last}", careful=False)
    # S2 outclassed
    if give < cb.OUTCLASSED_GIVE and avg_in >= 0.2 and safe and on("s2"):
        a = t.leave_for_better("thorton: outclassed", margin=0.0, only=safe)
        if a:
            return a
    # S4 clearly better
    healthy = [sid for sid in safe if t.bench[sid].hp_frac - cb.entry_cost(sit, t.bench[sid]) >= 0.5]
    if healthy and sit.switch_streak == 0 and on("s4"):
        a = t.leave_for_better("thorton: a teammate is clearly better here", margin=SW_MARGIN, only=healthy)
        if a:
            return a
    return None


def decide(sit, dex, persona, rng: Optional[random.Random] = None, mem=None) -> Optional[Action]:
    """Thorton's turn. None = no opinion (the ordinary brain plays)."""
    from .brain import decide as brain_decide
    rng = rng or random.Random()
    st = spenser.state(mem)
    cb.note_foe_rest(sit, st)
    cb.observe_hits(sit, dex, st)
    sit = cb.calibrate(sit, st)
    if persona.cart_mix < 1.0 and rng.random() > persona.cart_mix:
        return brain_decide(sit, dex, replace(persona, cartridge=False, cart_plus=False), rng, mem)
    plain = replace(persona, cartridge=False, cart_plus=False, noise=0.0, mixup=0.0, explore=0.0)
    act = _switch(sit, dex, st, rng) if on("sw") else None
    if act is not None:
        st["sw_run"] = st.get("sw_run", 0) + 1
        return Action(act.kind, act.name, act.score, act.why.replace("claude: ", ""))
    st["sw_run"] = 0
    if not sit.me.usable_moves:
        return brain_decide(sit, dex, plain, rng, mem)
    scores = thorton_scores(sit, dex, rng, st)
    best = max(scores.values(), default=0)
    if best <= 0:
        return brain_decide(sit, dex, plain, rng, mem)
    tied = [mv for mv, s in scores.items() if s >= best - 0.25]
    if len(tied) == 1:
        return Action("move", tied[0], float(best), f"thorton {best:.1f}")
    if persona.predict > 0:                                 # the same tie-break as Noland: prediction, then the playbook
        from .predict import rank_with_prediction
        ranked = rank_with_prediction(sit, dex, plain, mem)
    else:
        from .brain import rank_actions
        ranked = rank_actions(sit, dex, plain)
    from .search import apply_playbook
    ranked = apply_playbook(ranked, sit, dex, plain)
    for a in ranked:
        if a.kind == "move" and a.name in tied:
            return replace(a, why=f"thorton {best:.1f}, tie broken by the brain ({a.why})")
    return Action("move", tied[0], float(best), f"thorton {best:.1f}")


def forced_switch(sit, dex, persona, rng, mem=None) -> Optional[str]:
    """After a faint: the best answer to what is out (our Spikes on the way in, calibrated foe damage)."""
    return cb.forced_switch(sit, dex, persona, rng, mem)
