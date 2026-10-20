"""Logic taken from the custom bots (Claude engine, Spenser, Thorton) and given to every bot that uses the ordinary brain.

FACTS (always on: they are true of the game, not a style):
  1. calibration   the foe's attacking stats are scaled by how hard its hits really landed this battle (a special Swampert, a Choice Band
                   user), so every damage estimate after that is right (claudebot.observe_hits / calibrate).
  2. Rest sleep    a foe asleep from its own Rest cannot move for exactly two turns: no switching away from it (unless we do nothing to it),
                   and a free turn is worth a boost or a Spikes layer.
  3. Spikes entry  the real cost of our own Spikes on the way in (1/8, 1/6, 1/4; nothing for Flying / Levitate), and never a switch to a
                   Pokemon that would faint on entry (Spikes, or Spikes plus the foe's best hit). In brain.score_switches / forced switch.
  4. last resort   when the brain scores nothing, Thorton's move scoring picks the move (cartridge scripts + Thorton's checks); if that finds
                   nothing either, it hits with whatever does damage. Never a random move.
  5. no scouting Protect into a likely setup sweeper (it hands over a free boost).          In movelogic.score_protect.
  6. phaze / Haze a boosted foe at +1 already; no Protect into a boosted foe that takes no residual damage.  In movelogic.

STYLE (inside the rules layer, which a bot follows `persona.rules` of the time, 85% by default, so evolution can tune it):
  7. wall breaker  no progress against a healer: the healthy teammate that hits it twice as hard (30%+) comes in.
  8. absorb        the foe's last attack is absorbed by a teammate's ability (Volt / Water Absorb, Flash Fire, Levitate) and it hurts us:
                   that teammate comes in.
  9. Natural Cure  badly poisoned (or burned / paralysed and low) with Natural Cure: switch out to cure it.
 10. accuracy      when a miss means being knocked out, a sure move that does nearly as much beats an inaccurate one (Hydro Pump, Fire Blast).

TRUANT (Slaking): a Truant Pokemon acts and loafs on alternate turns (agents.truant_loafing reads which from the battle log). Against a
  loafing foe the turn is free (boost, Spikes, status, heal; no switching away, no Protect); our own Slaking switches out on its loafing turn
  to a teammate that takes the hit (switched in during a turn, it acts on its first full turn).

DOOMED MOVES (doomed.py, from the 18 Oct replays): a move that fails or changes nothing is taken off the list before any engine decides --
  a heal at full HP, Wish while our Wish is pending, Taunt into a Taunted foe, Leech Seed into a seeded one, boosts at +6, status into a foe
  that cannot get it, an attack the foe is immune to (only abilities it has shown count), Baton Pass with nobody left, a fourth Spikes...
  If every move left is doomed, the bot switches to its best replacement.
PROTECT CYCLE: a foe that alternates Protect and another move will Protect this turn: attacks into it score lower, a boost / heal / Spikes
  scores higher.
ENDGAME (endgame.py): one Pokemon left on each side -- the exact chance to win of every move, counting misses, crits, damage rolls,
  flinches and paralysis, a few turns deep (about half a second at most). Picks the best one.
RE-TAUNT: a faster foe that has used Taunt re-Taunts as soon as it runs out, so our status moves score lower against it.

`persona.off` (a tuple of the names above: "calib", "rest", "entry", "last", "protect", "phaze", "wall", "absorb", "natcure", "acc", "truant", "doomed", "retaunt", "pcycle", "endgame")
switches single items off, for testing.
"""
from __future__ import annotations

from dataclasses import replace
from typing import List, Optional

from .ids import to_id

BAN = -5.0
SETUP = {"swordsdance", "dragondance", "calmmind", "bulkup", "curse", "agility", "amnesia", "bellydrum"}
STATUS = {"toxic", "thunderwave", "willowisp", "stunspore", "glare", "spore", "sleeppowder", "hypnosis", "lovelykiss", "sing", "poisonpowder",
          "yawn", "grasswhistle", "leechseed"}
ABSORB = {"voltabsorb": "Electric", "waterabsorb": "Water", "flashfire": "Fire", "levitate": "Ground"}
USUAL_HEALERS = {"blissey", "chansey", "milotic", "starmie", "celebi", "slowbro", "slowking", "vaporeon", "umbreon", "skarmory", "suicune",
                 "claydol", "jirachi", "zapdos", "swampert", "snorlax", "registeel", "regice", "regirock", "moltres", "quagsire", "lapras"}
HEALS = {"recover", "softboiled", "milkdrink", "slackoff", "moonlight", "morningsun", "synthesis", "rest", "wish"}


def on(persona, name: str) -> bool:
    return name not in (getattr(persona, "off", ()) or ())


def _state(mem):
    from .spenser import state
    return state(mem)


# ----------------------------------------------------------------------------- 1. calibration (+ remembering the foe's Rest for 2.)
def prepare(sit, dex, persona, mem):
    """Run before the ordinary brain scores anything. Returns the (possibly calibrated) Situation."""
    if mem is None:
        return sit
    try:
        from . import claudebot as cb
        st = _state(mem)
        cb.note_foe_rest(sit, st)
        if on(persona, "calib"):
            cb.observe_hits(sit, dex, st)
            sit = cb.calibrate(sit, st)
    except Exception:
        pass
    return sit


def foe_resting(sit, mem) -> bool:
    """The foe is asleep from its own Rest and cannot move this turn."""
    if mem is None or sit.foe.status != "slp":
        return False
    try:
        from . import claudebot as cb
        return cb.foe_sleep_factor(sit, _state(mem)) == 0.0
    except Exception:
        return False


# ----------------------------------------------------------------------------- facts on the ranked list (2.)
def facts(ranked: List, sit, dex, persona, mem) -> List:
    if not ranked:
        return ranked
    if on(persona, "truant") and getattr(sit, "me_loafing", False):
        ranked = _we_loaf(ranked, sit, dex)
    if on(persona, "retaunt"):
        ranked = _retaunt(ranked, sit, dex)
    if on(persona, "pcycle") and protect_cycle(sit, mem):
        ranked = _into_protect(ranked, sit, dex)
    loafing = on(persona, "truant") and getattr(sit, "foe_loafing", False)
    resting = on(persona, "rest") and foe_resting(sit, mem)
    if not (loafing or resting):
        return ranked
    from .brain import _dmg_list, _field, RECOVERY
    mine = max([a for a, _, _ in _dmg_list(dex, sit.me, sit.foe, _field(sit))] or [0.0])
    what = "the foe loafs this turn (Truant)" if loafing else "the foe sleeps through its Rest"
    out = []
    for a in ranked:
        s, why = 0.0, ""
        mid = to_id(a.name) if a.kind == "move" else ""
        if a.kind == "switch" and mine >= 0.05:
            s, why = -1.0, f"{what}: stay and use the free turn"
        elif mid in SETUP and max((sit.me.boosts or {}).get(k, 0) for k in ("atk", "spa")) < 2:
            s, why = 0.35, "free turn: boost"
        elif mid == "spikes" and sit.foe_spikes < 3 and sit.foe_bench_alive > 0:
            s, why = 0.3, "free turn: Spikes"
        elif mid in STATUS:
            if resting:
                s, why = BAN, "status into a sleeping foe"
            elif not sit.foe.status:
                s, why = 0.25, "free turn: status"           # a loafing Slaking can be poisoned / paralysed / burned for free
        elif loafing and mid in RECOVERY and sit.me.hp_frac < 0.7:
            s, why = 0.3, "free turn: heal"
        elif loafing and mid in ("protect", "detect"):
            s, why = -0.5, "Protect against a foe that does nothing this turn"
        out.append(a if not s else replace(a, score=a.score + s, why=(a.why + f" [{why}]").strip()))
    out.sort(key=lambda x: -x.score)
    return out


RETAUNT = 0.25
PCYCLE = 0.25
UNBLOCKED_TARGETS = {"self", "foeSide", "allySide", "allyTeam", "all", "adjacentAllyOrSelf"}


def foe_log(sit, mem) -> list:
    """[(turn, foe species, move id or "")] for the foe's last actions, one per turn (kept in mem; fed from sit.foe_last_move)."""
    if mem is None:
        return []
    log = getattr(mem, "foe_log", None)
    if log is None:
        log = []
        try:
            mem.foe_log = log
        except Exception:
            return []
    if not log or log[-1][0] != sit.turn:
        log.append((sit.turn, to_id(sit.foe.comb.species), to_id(getattr(sit, "foe_last_move", "") or "")))
        del log[:-12]
    return log


def protect_cycle(sit, mem) -> bool:
    """The foe alternates Protect with another move (Protect, X, Protect, X) and used X last turn: it Protects now.
    Replays: a Swampert and two Skarmory did this for 10-25 turns while our attackers hit the Protect every other turn."""
    log = foe_log(sit, mem)
    sp = to_id(sit.foe.comb.species)
    seq = []
    for t, s, m in reversed(log):
        if s != sp or (seq and t != seq[-1][0] - 1):
            break
        seq.append((t, m))
    ms = [m for _, m in seq]                        # newest first: ms[0] = what it did last turn
    if len(ms) < 4 or not ms[0] or ms[0] in ("protect", "detect"):
        return False
    return ms[1] in ("protect", "detect") and ms[3] in ("protect", "detect") and ms[2] not in ("protect", "detect", "")


def _into_protect(ranked: List, sit, dex) -> List:
    """The foe will Protect: a move aimed at it is wasted, a boost / heal / Spikes / Wish / Substitute is free."""
    out = []
    for a in ranked:
        s, why = 0.0, ""
        if a.kind == "move":
            try:
                tgt = dex.get_move(a.name).get("target", "normal")
            except KeyError:
                tgt = "normal"
            if to_id(a.name) == "curse" and "Ghost" not in (sit.me.comb.types or []):
                tgt = "self"
            if tgt in UNBLOCKED_TARGETS:
                if a.score > 0:
                    s, why = PCYCLE, "the foe Protects this turn: free move"
            else:
                s, why = -PCYCLE, "the foe Protects this turn (it alternates)"
        out.append(a if not s else replace(a, score=a.score + s, why=(a.why + f" [{why}]").strip()))
    out.sort(key=lambda x: -x.score)
    return out


def _retaunt(ranked: List, sit, dex) -> List:
    """A faster foe that has Taunted us re-Taunts the moment its Taunt runs out (Gen 3 Taunt is short): the status move we pick on that turn
    is the one it blocks. Replays: Skarmory Taunted a Snorlax every other turn for 40 turns and Snorlax clicked Curse into it every time."""
    from .brain import _faster
    if "taunt" not in (sit.foe_used or ()) or getattr(sit, "me_taunted", False) or getattr(sit, "foe_loafing", False):
        return ranked
    if sit.foe.status in ("slp", "frz") or _faster(sit.me, sit.foe) is not False:
        return ranked
    out = []
    for a in ranked:
        st = False
        if a.kind == "move":
            try:
                st = dex.get_move(a.name).get("category") == "Status"
            except KeyError:
                st = False
        out.append(replace(a, score=a.score - RETAUNT, why=(a.why + " [a faster Taunter will block it]").strip()) if st else a)
    out.sort(key=lambda x: -x.score)
    return out


def _we_loaf(ranked: List, sit, dex) -> List:
    """Our Truant Pokemon (Slaking) does nothing this turn: a switch to a teammate that takes the foe's hit is worth much more than a move
    that will not happen (switched in during a turn it acts on its first full turn, so the loafing turn is the time to go)."""
    from .brain import _foe_best_hit
    out = []
    for a in ranked:
        s, why = 0.0, ""
        if a.kind == "move":
            s, why = -0.5, "Truant: this move would not happen"
        elif a.kind == "switch":
            b = next((x for x in sit.bench if x.comb.species == a.name), None)
            if b is not None and b.hp_frac - entry_cost(sit, b) - _foe_best_hit(dex, sit, b) >= 0.15:
                s, why = 1.0, "Truant loafing turn: switch out"
        out.append(a if not s else replace(a, score=a.score + s, why=(a.why + f" [{why}]").strip()))
    have = {a.name for a in out if a.kind == "switch"}
    if sit.can_switch and not sit.me.trapped:                   # the brain may not have listed any switch: add the best survivor
        best = None
        for b in sit.bench:
            left = b.hp_frac - entry_cost(sit, b) - _foe_best_hit(dex, sit, b)
            if left >= 0.15 and b.comb.species not in have and b.status not in ("slp", "frz") and (best is None or left > best[0]):
                best = (left, b.comb.species)
        if best:
            from .brain import Action
            top = max([a.score for a in out] or [0.0])
            out.append(Action("switch", best[1], top + 0.5, "Truant loafing turn: switch out"))
    out.sort(key=lambda x: -x.score)
    return out


# ----------------------------------------------------------------------------- 3. Spikes on entry
def entry_cost(sit, view) -> float:
    from . import claudebot as cb
    return cb.entry_cost(sit, view)


# ----------------------------------------------------------------------------- 4. last resort
def last_resort(sit, dex, mem=None, rng=None):
    """The brain scored nothing. Thorton's move scoring decides (the Emerald cartridge's own scripts plus Thorton's checks: real damage,
    moves that cannot work, status / setup / recovery / Spikes / Explosion timing); if even that finds nothing above zero, Claude's rule:
    hit with whatever does damage. Never a random move."""
    from .brain import Action
    try:
        import random as _r
        from .thorton import thorton_scores
        sc = thorton_scores(sit, dex, rng or _r.Random(), _state(mem) if mem is not None else {})
        if sc:
            mv, best = max(sc.items(), key=lambda kv: kv[1])
            if best > 0 and mv in (sit.me.usable_moves or []):
                return Action("move", mv, 0.0, f"fallback: Thorton's scoring ({best:.0f})")
    except Exception:
        pass
    from . import claudebot as cb
    return cb.last_resort(sit, dex)


# ----------------------------------------------------------------------------- 5. / 6. are in movelogic (score_protect, score_phaze, score_haze)
SETUP_SPECIES = {"tyranitar", "snorlax", "salamence", "gyarados", "suicune", "raikou", "jirachi", "celebi", "heracross"}


def foe_may_boost(sit) -> bool:
    from . import movelogic as ml
    moves = set(ml.known_foe_moves(sit)) | {to_id(m) for m in (sit.foe.comb.moves or ())}
    if moves & SETUP:
        return True
    return to_id(sit.foe.comb.species) in SETUP_SPECIES and len(sit.foe_used or ()) < 2 and sit.turn <= 3


# ----------------------------------------------------------------------------- style (7.-10.), called from rules.apply
def style(ranked: List, sit, dex, persona, mem) -> List:
    if not ranked:
        return ranked
    from .brain import Action, _accuracy, _dmg, _dmg_list, _field, _foe_best_hit, _faster
    fld = _field(sit)
    me, foe = sit.me, sit.foe
    mine = _dmg_list(dex, me, foe, fld)
    give = max([a for a, _, _ in mine] or [0.0])
    take = _foe_best_hit(dex, sit, me)
    resting = foe_resting(sit, mem)

    def survives(b) -> bool:
        return b.hp_frac - entry_cost(sit, b) - _foe_best_hit(dex, sit, b) >= 0.15 and b.status not in ("slp", "frz")

    can_switch = sit.can_switch and not me.trapped and sit.switch_streak == 0 and not resting
    want = {}                                                    # species -> (bonus, why)
    if can_switch:
        # 7. wall breaker
        heals = bool({to_id(m) for m in (sit.foe_used or ())} & HEALS) or to_id(foe.comb.species) in USUAL_HEALERS
        if on(persona, "wall") and heals and give < 0.2:
            best = None
            for b in sit.bench:
                if b.hp_frac - entry_cost(sit, b) < 0.5 or not survives(b):
                    continue
                g = max([a for a, _, _ in _dmg_list(dex, b, foe, fld)] or [0.0])
                if g >= max(0.3, 2 * give) and (best is None or g > best[0]):
                    best = (g, b.comb.species)
            if best:
                want[best[1]] = (0.3, f"wall breaker: {best[1]} hits the healer for {best[0]:.0%}")
        # 8. absorbing ability
        last = to_id(getattr(sit, "foe_last_move", "") or "")
        if on(persona, "absorb") and last:
            try:
                mv = dex.get_move(last)
            except KeyError:
                mv = None
            if mv and mv.get("category") != "Status":
                a_last, _ = _dmg(dex, foe, me, last, fld)
                if a_last >= 0.25:
                    for b in sit.bench:
                        if ABSORB.get(to_id(b.comb.ability or "")) == mv.get("type") and survives(b):
                            want.setdefault(b.comb.species, (0.3, f"{b.comb.ability} absorbs {mv.get('name', last)}"))
        # 9. Natural Cure: only once the poison really bites (Claude's rule: 3+ turns badly poisoned and under 50%; leaving at once just
        #    handed the foe free turns in the simulator)
        tox_turns = 0
        if mem is not None:
            st = _state(mem)
            key = ("g_tox", to_id(me.comb.species))
            st[key] = st.get(key, 0) + 1 if me.status == "tox" else 0
            tox_turns = st[key]
        if on(persona, "natcure") and to_id(me.comb.ability or "") == "naturalcure" and me.hp_frac < 0.5 and (
                (me.status == "tox" and tox_turns >= 3) or (me.status in ("brn", "psn") and me.hp_frac < 0.35)):
            safe = [b for b in sit.bench if survives(b)]
            if safe:
                b = max(safe, key=lambda b: b.hp_frac - _foe_best_hit(dex, sit, b))
                want.setdefault(b.comb.species, (0.5, f"Natural Cure: switch out to cure the {me.status}"))
    out, have = [], set()
    for a in ranked:
        s, why = 0.0, ""
        if a.kind == "switch" and a.name in want:
            s, why = want[a.name]
            have.add(a.name)
        # 10. accuracy when a miss is fatal
        if on(persona, "acc") and a.kind == "move" and take >= me.hp_frac * 0.95 and _faster(me, foe) is not False:
            # we move first and its reply knocks us out: a miss means we never get another turn
            acc = _accuracy(dex, a.name)
            if acc < 0.9:
                hit, _ = _dmg(dex, me, foe, a.name, fld)
                hit = hit / max(acc, 0.01)                       # damage when it hits
                sure = max([x for x, _, m in mine if _accuracy(dex, m) >= 0.95] or [0.0])
                if sure >= 0.85 * min(hit, foe.hp_frac) and sure > 0:
                    s, why = -0.3, "a miss would be fatal: the sure move"
        out.append(a if not s else replace(a, score=a.score + s, why=(a.why + f" [{why}]").strip()))
    for sp, (bonus, why) in want.items():
        if sp not in have and APPEND.get(why.split(":")[0], False):   # the brain did not consider this switch at all
            top = max([a.score for a in out] or [0.0])
            out.append(Action("switch", sp, top * 0.5 + bonus, why))
    out.sort(key=lambda x: -x.score)
    return out


# which style switches may be ADDED when the brain did not list them (otherwise they only raise a switch the brain already considered)
APPEND = {"Natural Cure": True}
