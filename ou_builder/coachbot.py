"""Plays a team from the plan the coach wrote (coach.py): switch to the planned answer, otherwise do the Pokemon's jobs.

Per turn, in order (the first rule that applies decides; if none does the ordinary brain plays the turn):
  1. Behind after 3 passive turns -> attack / status (same rule as Spenser's).
  2. A frozen / sleeping Pokemon -> the cleric (Aromatherapy / Heal Bell) comes in and cures.
  3. The planned answer: if the active Pokemon is not one of the plan's answers to this foe (or it would be knocked out and is
     slower) -> switch to the best planned answer that is healthy and safe (Protect first when the foe is unboosted).
  4. Jobs: phaze boosts, recover when low, Spikes, Taunt setup/healers, spread one status, set up when safe, Protect to stall status
     damage, otherwise the strongest attack.
Helpers (T, wisp_ok, toxic_ok, press ...) are Spenser's: they are not about his team.
"""
from __future__ import annotations

import json
from typing import Dict, Optional

from . import movelogic as ml
from . import spenser
from .brain import Action, Situation
from .coachreg import load_plan_file, plan_files
from .ids import to_id

_PLANS: Dict[str, dict] = {}
RECOVER = {"recover", "softboiled", "milkdrink", "moonlight", "morningsun", "synthesis", "slackoff", "rest"}
SETUPS = ml.SETUP_MOVES
CURES = ("aromatherapy", "healbell")
BAD_ATTACKS = {"explosion", "selfdestruct", "focuspunch", "counter", "mirrorcoat", "dreameater", "snore"}


def plan_of(script: str) -> Optional[dict]:
    name = script.split(":", 1)[1] if ":" in script else script
    if name not in _PLANS:
        for f in plan_files():
            p = load_plan_file(f)
            if p and p["name"] == name:
                _PLANS[name] = p
                break
    return _PLANS.get(name)


def _spin(t) -> bool:
    return t.fid in spenser_spinners() or "rapidspin" in t.revealed


def spenser_spinners():
    from .rules import SPINNERS
    return SPINNERS


def decide_script(sit: Situation, dex, persona, rng, mem) -> Optional[Action]:
    plan = plan_of(persona.script)
    if plan is None:
        return None
    st = spenser.state(mem)
    act = _script(sit, dex, persona, rng, mem, plan)
    if act is not None and (act.kind == "switch" or to_id(act.name) in ("protect", "detect")):
        st["passive_run"] = st.get("passive_run", 0) + 1
    elif act is not None:
        st["passive_run"] = 0
    run = st.get("sw_run", 0)
    if act is not None and act.kind == "switch":
        if run >= 2:                                       # two voluntary switches in a row: a third is a loop
            st["sw_run"] = 0
            return None
        st["sw_run"] = run + 1
    else:
        st["sw_run"] = 0
    return act


def _script(sit, dex, persona, rng, mem, plan) -> Optional[Action]:
    if persona.follow < 1.0 and rng is not None and rng.random() > persona.follow:
        return None
    st = spenser.state(mem)
    t = spenser.T(sit, dex, st)
    if not t.me.usable_moves or t.mid not in plan["mons"]:
        return None
    # 1. behind after passive turns
    if st.get("passive_run", 0) >= 3 and sit.me.status not in ("slp", "frz"):
        mine, theirs = spenser.hp_lost(sit)
        if mine > theirs:
            a = spenser.press(t)
            if a is not None:
                return a
    # 2. frozen / sleeping teammates -> cleric
    sick = sit.me.status in ("frz", "slp") or any(b.status in ("frz", "slp") for b in sit.bench)
    clerics = tuple(sid for sid, m in plan["mons"].items() if "cleric" in m["roles"] and sid != t.mid
                    and sid in t.bench and t.bench[sid].status not in ("frz", "slp") and t.bench[sid].hp_frac > 0.3)
    if sick:
        cure = next((c for c in CURES if t.can(c)), None)
        if cure and any(b.status in ("frz", "slp") for b in sit.bench):
            return t.move(cure, "a teammate is frozen or asleep: cure it")
        if clerics and sit.can_switch and sit.switch_streak < 3 and not (cure and sit.me.status not in ("frz", "slp")):
            a = t.go(clerics, "a frozen/sleeping Pokemon: bring the cleric", careful=False)
            if a:
                return a
    if sit.me.status in ("slp", "frz"):
        return None
    if sit.switch_streak >= 3:
        return None
    # 3. the planned answer
    a = _switch_plan(t, plan)
    if a is not None:
        return a
    # 4. jobs
    return _jobs(t, plan)


def _switch_plan(t, plan) -> Optional[Action]:
    sit = t.sit
    if not sit.can_switch or t.me.trapped:
        return None
    ans = plan["answers"].get(t.fid)
    avg, mx = t.foe_hit()
    in_danger = mx >= t.me.hp_frac and not t.faster and not _can_ko(t)
    if ans is None and not in_danger:
        return None
    if ans is not None and not in_danger:
        if t.mid in ans["switch"][:2] or t.mid in ans["stay"]:
            return None
        if not ans["switch"]:
            return None
    prefs = tuple(ans["switch"]) if ans else ()
    if in_danger:
        prefs = prefs + tuple(sid for sid in t.bench if sid not in prefs)
    prefs = tuple(p for p in prefs if p != t.mid)
    a = t.go(prefs, f"vs {t.fid}: " + ("planned answer" if not in_danger else "would be knocked out"))
    if a is None:
        return None
    if (t.can("protect") and t.last != "protect" and not t.foe_boosted and not in_danger):
        return t.move("protect", "about to switch, foe not boosted: Protect first")
    return a


def _can_ko(t) -> bool:
    best = t.my_best(tuple(m for m in t.moves if m not in BAD_ATTACKS))
    return bool(best) and best[0][0] >= t.foe.hp_frac * 0.98


def _jobs(t, plan) -> Optional[Action]:
    me, foe, sit = t.me, t.foe, t.sit
    avg_in, mx_in = t.foe_hit()
    roles = plan["mons"][t.mid]["roles"]
    # phaze boosts
    if t.foe_boosted and sit.foe_bench_alive > 0:
        for r in ("roar", "whirlwind"):
            if t.can(r):
                return t.move(r, "phaze the boosts")
    # recover
    for r in RECOVER:
        if t.can(r) and me.hp_frac <= 0.57 and avg_in < 0.5 and not (r == "rest" and me.status == "slp"):
            return t.move(r, f"HP {me.hp_frac:.0%}: recover")
    # cure teammates
    for c in CURES:
        if t.can(c) and any(b.status for b in sit.bench):
            return t.move(c, "a teammate has a status")
    # Spikes
    if t.can("spikes") and sit.foe_bench_alive > 0 and not _spin(t):
        if sit.foe_spikes == 0:
            return t.move("spikes", "set Spikes")
        if sit.foe_spikes < 3 and me.hp_frac >= 0.7 and mx_in < 0.25 and sit.foe_bench_alive > 1 and t.last != "spikes":
            return t.move("spikes", "another layer is safe")
    # Taunt a setup / hazard / healing foe
    if t.can("taunt") and not t.taunted_foe() and (t.known & (SETUPS | RECOVER | {"spikes"}) or t.fid in ("skarmory", "forretress")):
        t.st.update(taunt_turn=t.turn, taunt_foe=t.fid)
        return t.move("taunt", "Taunt: stop the setup / hazards / healing")
    # one status
    if not foe_status_blocked(t):
        if t.can("willowisp") and spenser.wisp_ok(t) and t.foe_physical():
            return t.move("willowisp", "burn the physical attacker")
        if t.can("toxic") and spenser.toxic_ok(t):
            return t.move("toxic", "poison it")
        if t.can("thunderwave") and not t.faster and not any(x in foe.comb.types for x in ("Ground", "Electric")):
            return t.move("thunderwave", "paralyse the faster foe")
        for mv in ("glare", "spore", "sleeppowder", "hypnosis", "stunspore"):
            if t.can(mv) and "Ghost" not in foe.comb.types:
                return t.move(mv, "status it")
    # set up when it is safe
    for mv in SETUPS:
        if t.can(mv) and _setup_safe(t, mv):
            return t.move(mv, "set up: the foe cannot punish it")
    # Protect: stall status damage / Leftovers (never when the rules ban it: T already removed it from the menu)
    foe_stacking = t.foe_boosted or bool(t.known & (SETUPS | {"spikes"}))
    if t.can("protect") and t.last != "protect" and not foe_stacking and (foe.status in ("psn", "tox", "brn") or
                                                                           (me.hp_frac < 0.999 and "leftovers" in (to_id(me.comb.item or "")))):
        return t.move("protect", "Protect: let the status damage / Leftovers tick")
    # the strongest attack
    atk = [x for x in t.my_best(tuple(m for m in t.moves if m not in BAD_ATTACKS and m not in ml.PROTECTS and m not in STATUS_AND_UTIL))
           if x[0] > 0.03]
    if atk:
        ko = [x for x in atk if x[0] >= foe.hp_frac * 0.98]
        pick = max(ko or atk, key=lambda x: x[0])
        return t.move(pick[2], "attack" if not ko else "KO")
    return None


STATUS_AND_UTIL = {"willowisp", "toxic", "thunderwave", "glare", "stunspore", "spore", "sleeppowder", "hypnosis", "spikes", "roar", "whirlwind",
                   "taunt", "aromatherapy", "healbell", "rest", "softboiled", "recover", "wish", "haze", "substitute", "batonpass"} | SETUPS


def foe_status_blocked(t) -> bool:
    f = t.foe
    return bool(f.status) or f.substitute or t.foe_may_have_guts()


def _setup_safe(t, mv: str) -> bool:
    me = t.me
    stage_key = ml.ATTACK_STAT.get(mv, "atk")
    if (me.boosts or {}).get(stage_key, 0) >= 2:
        return False
    if t.known & {"roar", "whirlwind", "haze", "perishsong"}:
        return False
    avg, mx = t.foe_hit()
    return me.hp_frac >= 0.7 and mx * 2 < me.hp_frac


def forced_switch(sit, dex, persona, rng, mem=None) -> Optional[str]:
    plan = plan_of(persona.script)
    if plan is None:
        return None
    t = spenser.T(sit, dex, spenser.state(mem))
    ans = plan["answers"].get(t.fid)
    if ans:
        for sid in ans["switch"]:
            if sid in t.bench:
                return t.bench[sid].comb.species
    return None
