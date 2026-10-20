"""Universal rules: the parts of Spenser's guide that are not about his team, applied to the ordinary bots.

They only ever nudge the scores the bot already worked out (a ban is a big penalty, a "do this first" is a big bonus), so a bot
with no better option still plays something. Each decision applies them with probability `persona.rules` (evolvable), so the
ladder can show whether more or less of this helps. Noland (cartridge) and the scripted bots do not use this layer.

  1. No Protect / Detect while we are frozen, asleep, burned or poisoned, nor against a sleeping or frozen foe.
  2. No status move on a foe that already has a status, or that may have Guts.
  3. A frozen or sleeping Pokemon on our team: use Aromatherapy / Heal Bell if we have it, else switch to a teammate that does.
  4. After 3 turns in a row of only switching / Protecting while our team has lost more HP than theirs: attack or status.
  5. No Spikes against a foe that has Rapid Spin (shown, or a usual spinner).
"""
from __future__ import annotations

from dataclasses import replace
from typing import List

from .ids import to_id

STATUS_MOVES = {"willowisp", "toxic", "thunderwave", "glare", "stunspore", "poisonpowder", "poisongas", "hypnosis", "sleeppowder",
                "spore", "lovelykiss", "sing", "grasswhistle", "yawn"}
CURES = {"aromatherapy", "healbell"}
PASSIVE = {"protect", "detect"}
SPINNERS = {"claydol", "starmie", "forretress", "donphan", "hitmontop", "blastoise", "tentacruel"}
BAN = -5.0
BIG = 5.0


def hp_lost(sit):
    """(our team's HP lost, the foe team's) in Pokemon-equivalents; fainted ones count as fully lost, unseen foes as untouched."""
    mine = 6 - (sit.me.hp_frac + sum(b.hp_frac for b in sit.bench))
    unseen = max(0, sit.foe_bench_alive - len(sit.foe_bench or []))
    theirs = 6 - (sit.foe.hp_frac + sum(b.hp_frac for b in (sit.foe_bench or [])) + unseen)
    return mine, theirs


def foe_may_have_guts(dex, foe) -> bool:
    try:
        from .spenser import foe_may_have_guts as g
        return bool(g(dex, foe.comb.species, foe.comb.ability or ""))
    except Exception:
        return False


_STATUS_OF = {"toxic": "tox", "poisonpowder": "tox", "poisongas": "psn", "willowisp": "brn", "thunderwave": "par", "glare": "par",
              "stunspore": "par", "hypnosis": "slp", "sleeppowder": "slp", "spore": "slp", "lovelykiss": "slp", "sing": "slp",
              "grasswhistle": "slp", "yawn": "slp"}


def status_immune(mid: str, foe) -> bool:
    """The foe cannot get this move's status at all: its typing, or an ability it has shown (Immunity, Limber, Insomnia ...)."""
    sid = _STATUS_OF.get(mid)
    if not sid:
        return False
    from .brain import ABILITY_BLOCKS_STATUS, IMMUNE_TO_STATUS, known_ability
    types = foe.comb.types or ()
    if any(sid in IMMUNE_TO_STATUS.get(t, ()) for t in types) or (mid == "thunderwave" and "Ground" in types):
        return True
    return sid in ABILITY_BLOCKS_STATUS.get(known_ability(foe), ())


def passive_run(mem) -> int:
    return int(getattr(mem, "rules_passive", 0) or 0) if mem is not None else 0


def note_action(mem, act) -> None:
    """Called after every decision: counts the turns in a row that were only a switch or a Protect."""
    if mem is None or act is None:
        return
    try:
        passive = act.kind == "switch" or to_id(act.name) in PASSIVE
        mem.rules_passive = (passive_run(mem) + 1) if passive else 0
    except Exception:
        pass


def apply(ranked: List, sit, dex, mem=None) -> List:
    """Return `ranked` with the rules' nudges applied (re-sorted). Never returns an empty list for a non-empty one."""
    if not ranked:
        return ranked
    me, foe = sit.me, sit.foe
    ban_protect = me.status in ("slp", "frz", "brn", "psn", "tox") or foe.status in ("slp", "frz")
    guts = foe_may_have_guts(dex, foe)
    foe_spins = to_id(foe.comb.species) in SPINNERS or "rapidspin" in {to_id(x) for x in (sit.foe_used or ())}
    sick = [b for b in [me] + list(sit.bench) if b.status in ("frz", "slp")]
    cure_here = [m for m in me.usable_moves if to_id(m) in CURES]
    cure_bench = {to_id(b.comb.species) for b in sit.bench
                  if b.hp_frac > 0.3 and b.status not in ("frz", "slp") and any(to_id(m) in CURES for m in b.usable_moves)}
    behind = False
    if passive_run(mem) >= 3:
        mine, theirs = hp_lost(sit)
        behind = mine > theirs
    out = []
    for a in ranked:
        s = a.score
        mid = to_id(a.name) if a.kind == "move" else ""
        if a.kind == "move":
            if mid in PASSIVE and ban_protect:
                s += BAN
            if mid in STATUS_MOVES and (foe.status or guts or foe.substitute or status_immune(mid, foe)):
                s += BAN
            if mid == "spikes" and foe_spins:
                s += BAN
            if sick and mid in CURES and mid and mid in {to_id(m) for m in cure_here}:
                s += BIG
            if behind:
                if mid in PASSIVE:
                    s += BAN
                elif mid in STATUS_MOVES and not foe.status and not guts and not status_immune(mid, foe):
                    s += 0.4
        else:
            if sick and me.status not in ("frz", "slp") and not cure_here and to_id(a.name) in cure_bench:
                s += BIG
            elif sick and me.status in ("frz", "slp") and to_id(a.name) in cure_bench:
                s += BIG
            if behind:
                s -= 1.0
        out.append(a if s == a.score else replace(a, score=s, why=(a.why + " [rules]").strip()))
    out.sort(key=lambda x: -x.score)
    return out


SLEEP_MOVES = {"spore", "sleeppowder", "hypnosis", "lovelykiss", "sing", "grasswhistle", "yawn"}


def sleeping_foes(sit) -> bool:
    """Sleep Clause: one foe asleep already (the active one or any we have seen) means no other foe can be put to sleep."""
    try:
        return any(f.status == "slp" and f.hp_frac > 0 for f in [sit.foe] + list(sit.foe_bench or ()))
    except Exception:
        return False


def facts(ranked: List, sit, dex) -> List:
    """Things that are simply true of the game, applied to every decision of the ordinary brain (not a style choice, so not random):
      * Sleep Clause: a sleep move is wasted while another foe is asleep.
      * Focus Punch fails when anything hits us first: not without a Substitute, unless the foe is asleep.
      * Protect / Detect right after a Protect / Detect fails about half the time (and more after that): marked down.
    A penalty, not a ban, so a position with nothing better still gets played."""
    if not ranked:
        return ranked
    me, foe = sit.me, sit.foe
    clause = sleeping_foes(sit)
    no_fp = not me.substitute and foe.status not in ("slp", "frz")
    out = []
    for a in ranked:
        if a.kind != "move":
            out.append(a)
            continue
        m = to_id(a.name)
        s, why = 0.0, ""
        if m in SLEEP_MOVES and clause:
            s, why = BAN, "Sleep Clause"
        elif m in ("protect", "detect") and to_id(getattr(sit, "my_last_move", "") or "") in ("protect", "detect"):
            s, why = -0.7, "Protect right after Protect usually fails"
        elif m == "focuspunch" and no_fp:
            s, why = -0.8, "Focus Punch without a Substitute"
        out.append(a if not s else replace(a, score=a.score + s, why=(a.why + f" [{why}]").strip()))
    out.sort(key=lambda x: -x.score)
    return out
