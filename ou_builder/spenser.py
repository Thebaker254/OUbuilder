"""Spenser: a bot that follows a written guide (examples/spenser_guide.txt) for one fixed team (examples/spenser_team.txt).

The guide is a human player's plan (20-1 with this team) and it is followed as written: lead matchups for Lanturn, the rules of each
of the six Pokemon, and a plan for every common opponent. Where the guide is silent the bot falls back, in order, to
  1. what the "fartgpt" replays show that player did in the same spot (Book, built by reading the replays), then
  2. the ordinary scoring brain (brain.py).

`decide_script` is called from brain.decide for any persona with script="spenser". It returns an Action, or None when no rule applies.

How to read the code: one function per Pokemon (h_lanturn, h_gengar ...) holds that Pokemon's rules; PLANS holds, per opposing
species, which of our Pokemon should be out against it ("fight") and who to switch to otherwise ("go", best first). The guide's
sentence each rule comes from is quoted in the comments.

State kept per battle (on the battle's Memory object): when we last used Taunt, when the foe first used Toxic on Lanturn, how long
Blissey has been badly poisoned. Everything else is read from the Situation (see brain.Situation: foe_last_move is the move the foe
used last turn, foe_used the moves it has shown).
"""
from __future__ import annotations

import glob
import json
import math
import os
import threading
import time
from collections import Counter, defaultdict
from typing import Dict, List, Optional, Tuple

from .brain import Action, MonView, Situation, _dmg, _faster, _field, _foe_best_hit, _speed
from .dex import Dex, effectiveness
from .ids import to_id
from . import movelogic as ml

# --------------------------------------------------------------------------- facts

FIGHTING = {"brickbreak", "crosschop", "dynamicpunch", "focuspunch", "superpower", "submission", "lowkick", "karatechop", "highjumpkick",
            "jumpkick", "seismictoss", "counter", "reversal", "vitalthrow", "armthrust", "revenge", "rollingkick", "sky uppercut",
            "skyuppercut", "triplekick", "hiddenpowerfighting"}
ICE_MOVES = {"icebeam", "icepunch", "blizzard", "icywind", "aurorabeam", "hiddenpowerice", "powdersnow"}
# species that can carry an Ice move (so "no Ice move revealed" does not yet mean "confirmed none")
ICE_CAPABLE = {"zapdos", "blissey", "suicune", "milotic", "starmie", "gengar", "salamence", "tyranitar", "snorlax", "raikou", "swampert",
               "jirachi", "celebi", "gyarados", "lanturn", "registeel", "claydol", "forretress", "heracross", "machamp", "cloyster", "jynx",
               "dewgong", "lapras", "articuno", "walrein", "kingdra", "slowbro", "slowking", "vaporeon", "espeon", "umbreon", "blastoise"}
EQ_USERS = {"metagross", "salamence", "swampert", "tyranitar", "snorlax", "gyarados", "heracross", "dugtrio", "golem", "rhydon", "nidoking",
            "machamp", "donphan", "steelix", "gliscor", "marowak", "flygon", "cradily"}
SPECIAL_SALA = {"dragonclaw", "fireblast", "flamethrower", "hiddenpowerflying", "hiddenpowergrass", "hiddenpowerfire", "hiddenpowerice",
                "overheat"}
POISON_OR_STEEL = ("Poison", "Steel")
RAPID_SPINNERS = {"claydol", "starmie", "forretress", "donphan", "hitmontop", "blastoise", "tentacruel"}   # the guide: Claydol; others are the usual spinners
STATUS_BAD_FOR_PROTECT = ("slp", "frz", "brn", "psn", "tox")
SWITCH_DECAY = 0.45             # chance multiplier per switch already made in a row
SPIKES_TURNS_TAUNT = 2          # Gen 3 Taunt lasts two turns

# opposing species -> (our Pokemon that fight it, our Pokemon to switch to - best first). From "Specific enemies" and the lead matchups.
PLANS: Dict[str, Tuple[Tuple[str, ...], Tuple[str, ...]]] = {
    "metagross": (("skarmory", "flygon"), ("skarmory", "flygon")),
    "salamence": (("skarmory", "flygon"), ("skarmory", "flygon")),          # physical; a mixed one is handled in plan_for()
    "swampert": (("gyarados",), ("gyarados",)),
    "suicune": (("lanturn", "blissey"), ("lanturn", "blissey")),
    "zapdos": (("blissey", "lanturn"), ("blissey", "lanturn", "flygon")),
    "raikou": (("blissey", "lanturn"), ("blissey", "lanturn", "flygon")),
    "jolteon": (("blissey", "lanturn"), ("blissey", "lanturn", "flygon")),
    "tyranitar": (("flygon",), ("flygon",)),
    "blissey": (("gengar", "skarmory", "flygon"), ("gengar", "skarmory")),
    "snorlax": (("gengar", "skarmory"), ("gengar", "skarmory")),
    "skarmory": (("lanturn", "gengar"), ("lanturn", "gengar")),
    "registeel": (("gengar", "flygon"), ("gengar", "flygon")),                # "Switch to Gengar or Flygon."
    "milotic": (("lanturn", "gyarados", "blissey"), ("lanturn", "gyarados", "blissey")),
    # Claydol: "Do not switch Gengar in, let it use Rapid Spin" - no plan; the 40% HP exception is in _core()
    "gengar": (("blissey",), ("blissey",)),
    "starmie": (("blissey", "lanturn"), ("blissey", "lanturn")),
    "heracross": (("gyarados",), ("gyarados",)),
    "celebi": (("skarmory",), ("skarmory",)),
    "forretress": (("gengar",), ("gengar",)),
}
# Lanturn as the LEAD ("Lanturn Lead matchups") answers some foes differently from the general plan above.
LANTURN_LEAD_GO = {"blissey": ("skarmory",), "snorlax": ("skarmory",), "registeel": ("gengar", "flygon"), "tyranitar": ("flygon",)}


# --------------------------------------------------------------------------- per-battle state

def state(mem) -> dict:
    if mem is None:
        return {}
    st = getattr(mem, "spenser", None)
    if st is None:
        st = {"foe": "", "taunt_turn": -9, "taunt_foe": "", "toxic_turn": None, "tox_turns": 0, "last_turn": -1}
        try:
            mem.spenser = st
        except Exception:
            pass
    return st


# --------------------------------------------------------------------------- a decision's view of the position

class T:
    def __init__(self, sit: Situation, dex: Dex, st: dict):
        self.sit, self.dex, self.st = sit, dex, st
        self.me, self.foe = sit.me, sit.foe
        self.mid, self.fid = to_id(self.me.comb.species), to_id(self.foe.comb.species)
        # "We should avoid using Protect against Sleeping or Frozen opponents." (so Protect is simply not on the menu then)
        # "We Should avoid using protect if we are frozen, asleep, burned, or poisoned." (the status damage would just tick on)
        nop = {"protect", "detect"} if (sit.foe.status in ("slp", "frz") or sit.me.status in STATUS_BAD_FOR_PROTECT) else set()
        self.moves = {to_id(m): m for m in self.me.usable_moves if to_id(m) not in nop}
        self.bench = {to_id(b.comb.species): b for b in sit.bench if b.hp_frac > 0}
        self.revealed = {to_id(m) for m in (sit.foe_used or ())}
        self.known = set(ml.known_foe_moves(sit))
        self.last = to_id(sit.my_last_move)
        self.foe_last = to_id(getattr(sit, "foe_last_move", "") or "")
        self.turn = sit.turn
        self.fld = _field(sit)
        self.faster = _faster(self.me, self.foe)

    # ---- actions
    def can(self, mv: str) -> bool:
        return mv in self.moves

    def move(self, mv: str, why: str) -> Optional[Action]:
        if mv not in self.moves:
            return None
        return Action("move", self.moves[mv], 1.0, "spenser: " + why)

    def go(self, prefs, why: str, careful: bool = True) -> Optional[Action]:
        """Switch to the first of `prefs` that is alive. With `careful`, skip ones the foe's best hit would knock out (if another is OK)."""
        if not self.sit.can_switch or self.me.trapped:
            return None
        alive = [p for p in prefs if p in self.bench and p != self.mid]
        if not alive:
            return None
        healthy = [p for p in alive if self.bench[p].hp_frac >= 0.4]       # do not bring in something that is nearly dead
        if healthy:
            alive = healthy
        if careful:
            ok = [p for p in alive if _foe_best_hit(self.dex, self.sit, self.bench[p]) < self.bench[p].hp_frac * 0.95]
            if ok:
                alive = ok
        b = self.bench[alive[0]]
        return Action("switch", b.comb.species, 1.0, "spenser: " + why)

    # ---- numbers
    def dmg(self, att: MonView, dfn: MonView, mv: str) -> Tuple[float, float]:
        return _dmg(self.dex, att, dfn, mv, self.fld)

    def my_best(self, names) -> List[Tuple[float, float, str]]:
        out = []
        for n in names:
            if n in self.moves:
                a, mx = self.dmg(self.me, self.foe, self.moves[n])
                out.append((a, mx, n))
        return sorted(out, reverse=True)

    def foe_hit(self, target: Optional[MonView] = None) -> Tuple[float, float]:
        """(best average, best max) fraction of target's max HP that the foe's known/likely moves do."""
        return ml._foe_hit_vs(self.sit, self.dex, target or self.me)

    @property
    def foe_boosted(self) -> bool:
        return any(v > 0 for k, v in (self.foe.boosts or {}).items() if k in ("atk", "def", "spa", "spd", "spe"))

    def foe_physical(self) -> bool:
        st = self.foe.comb.stats
        return st.get("atk", 0) > st.get("spa", 0)

    def taunted_foe(self) -> bool:
        return self.st.get("taunt_foe") == self.fid and self.turn - self.st.get("taunt_turn", -9) <= SPIKES_TURNS_TAUNT

    def foe_ice_capable(self) -> bool:
        return self.fid in ICE_CAPABLE

    def foe_may_have_guts(self) -> bool:
        """"Avoid inflicting status on Pokemon that may have Guts": any species that can have the ability."""
        return foe_may_have_guts(self.dex, self.foe.comb.species, self.foe.comb.ability)

    def confirmed_no_ice(self) -> bool:
        """The foe has no usable Ice move: none revealed and either a species that cannot carry one, or four moves shown with none of them
        Ice, or every Ice move it showed is out of PP."""
        shown = self.revealed
        ice = shown & ICE_MOVES
        if ice:
            pp = dict(getattr(self.sit, "foe_pp", ()) or ())
            return all(pp.get(m) == 0 for m in ice)
        return (self.fid not in ICE_CAPABLE) or len(shown) >= 4

    def se_vs(self, target_types, moves) -> bool:
        for m in moves:
            try:
                ty = self.dex.get_move(m)["type"]
            except KeyError:
                continue
            if effectiveness(ty, target_types) >= 2.0:
                return True
        return False


# --------------------------------------------------------------------------- helpers for the plans

STATUS_MOVES = {"willowisp", "toxic", "thunderwave", "glare", "stunspore", "poisonpowder", "poisongas"}


def foe_may_have_guts(dex, species: str, ability: str = "") -> bool:
    if to_id(ability or "") == "guts":
        return True
    try:
        return any(to_id(a) == "guts" for a in (dex.get_species(species).get("abilities") or []))
    except Exception:
        return False


def sanitize(sit: Situation, dex: Dex, forced: bool = False) -> Situation:
    """The guide's "avoid" rules for the fallback layers (fartgpt's book, the ordinary brain): no Protect against a sleeping or frozen foe, none right
    after a Protect (it fails about half the time, and the book kept clicking it turn after turn), no status move against a Pokemon that may have Guts;
    and the switch-ins he should (almost) never make (see bad_switch_ins). `forced`: a replacement after a faint, where something has to come in."""
    from dataclasses import replace
    foe = sit.foe
    drop = set()
    if foe.status in ("slp", "frz") or to_id(getattr(sit, "my_last_move", "") or "") in ("protect", "detect"):
        drop |= {"protect", "detect"}
    if foe_may_have_guts(dex, foe.comb.species, foe.comb.ability):
        drop |= STATUS_MOVES
    keep = [m for m in sit.me.usable_moves if to_id(m) not in drop]
    if drop and keep and len(keep) != len(sit.me.usable_moves):
        sit = replace(sit, me=replace(sit.me, usable_moves=keep))
    return veto_switch_ins(sit, dex, forced)


def veto_switch_ins(sit: Situation, dex: Dex, forced: bool = False) -> Situation:
    """Take the switch-ins he should (almost) never make off the bench. After a faint (forced) they are only taken off while something else is left."""
    from dataclasses import replace
    bad = bad_switch_ins(sit, dex)
    if not bad:
        return sit
    bench = [b for b in sit.bench if to_id(b.comb.species) not in bad]
    if len(bench) == len(sit.bench) or (forced and not [b for b in bench if b.hp_frac > 0]):
        return sit
    return replace(sit, bench=bench)


def bad_switch_ins(sit: Situation, dex: Dex) -> set:
    """Species that must not come in against what is out now:
      - Gengar on Metagross unless Earthquake is expected (gengar_into_metagross_ok);
      - Flygon on a foe that may carry an Ice move (Ice Beam is 4x on it: Swampert, Zapdos, Suicune ...) when the guide's own plan for that foe
        does not bring Flygon in (it does against Blissey, Tyranitar ...; it never does against Swampert), unless the foe is confirmed to have
        none (T.confirmed_no_ice: four moves shown and none of them Ice)."""
    bad = set()
    if not gengar_into_metagross_ok(sit):
        bad.add("gengar")
    try:
        t = T(sit, dex, {})
        plan = PLANS.get(t.fid)
        in_plan = bool(plan) and "flygon" in (tuple(plan[0]) + tuple(plan[1]))
        if t.fid in ICE_CAPABLE and not in_plan and not t.confirmed_no_ice():
            bad.add("flygon")
    except Exception:
        pass
    return bad


def gengar_into_metagross_ok(sit: Situation) -> bool:
    """Gengar only comes in on Metagross when Earthquake is expected (it is Levitating; Explosion is no reason, Meteor Mash hits it fine):
    the Metagross has shown Earthquake or used it last turn."""
    if to_id(sit.foe.comb.species) != "metagross":
        return True
    used = {to_id(m) for m in (sit.foe_used or ())}
    return "earthquake" in used or to_id(getattr(sit, "foe_last_move", "") or "") == "earthquake"


def plan_for(t: T) -> Optional[Tuple[Tuple[str, ...], Tuple[str, ...]]]:
    fid = t.fid
    plan = PLANS.get(fid)
    if plan is None:
        return None
    fight, go = plan
    if fid == "salamence":
        # "If it's Mixed (Dragon Claw, Fire Blast, Flamethrower, Hidden Power ...) Ice Beam it with Lanturn; avoid Skarmory, Flygon,
        #  Blissey in front of it. If it's physical (Choice Band or Dragon Dance) switch to Skarmory or Flygon."
        if salamence_mixed(t):
            return (("lanturn",), ("lanturn", "blissey"))
    if fid in ("zapdos", "raikou"):
        # Flygon only fights it with Rock Slide once Hidden Power Ice is ruled out.
        if not t.confirmed_no_ice():
            fight = ("blissey", "lanturn")
    if fid == "swampert" and "gyarados" not in t.bench and t.mid != "gyarados":
        fight = ("gengar", "flygon", "skarmory")
        go = ("gengar", "flygon", "skarmory")
    if fid == "claydol" and t.sit.foe_spikes > 0:
        fight = ("gengar",)                      # "Switch to Gengar to prevent it from Rapid spinning away our Spikes layers."
        go = ("gengar",)
    if fid == "metagross":
        go = ("skarmory", "flygon") if t.sit.foe_spikes < 3 and fid == "metagross" else ("flygon", "skarmory")
    return fight, go


def salamence_mixed(t: T) -> bool:
    shown = t.revealed
    if shown & SPECIAL_SALA:
        return True
    if "brickbreak" in shown and not ({"dragondance", "earthquake", "rockslide"} & shown):
        return True
    return False


def salamence_physical(t: T) -> bool:
    shown = t.revealed
    return bool({"dragondance", "earthquake", "rockslide"} & shown) or to_id(t.foe.comb.item or "") == "choiceband"


def rest_revealed(t: T) -> bool:
    return "rest" in t.revealed


def wisp_ok(t: T) -> bool:
    f = t.foe
    if t.foe_may_have_guts():
        return False
    if f.status or f.substitute or "Fire" in f.comb.types or to_id(f.comb.ability or "") in ("waterveil", "flashfire"):
        return False
    return not rest_revealed(t)


# abilities that block a status move outright (shown by the battle: Snorlax's Immunity)
ABILITY_BLOCKS = {"immunity": {"toxic", "poisonpowder", "poisongas"}, "limber": {"thunderwave", "stunspore", "glare"},
                  "insomnia": {"spore", "sleeppowder", "hypnosis", "lovelykiss", "sing", "yawn"},
                  "vitalspirit": {"spore", "sleeppowder", "hypnosis", "lovelykiss", "sing", "yawn"},
                  "waterveil": {"willowisp"}, "flashfire": {"willowisp"}, "voltabsorb": {"thunderwave"}}


def ability_blocks(foe) -> set:
    """Moves the foe's KNOWN ability blocks (a guessed ability from the usage stats does not count)."""
    if (getattr(foe.comb, "meta", None) or {}).get("ability_guess"):
        return set()
    return ABILITY_BLOCKS.get(to_id(getattr(foe.comb, "ability", "") or ""), set())


def toxic_ok(t: T) -> bool:
    f = t.foe
    return (not t.foe_may_have_guts() and not f.status and not f.substitute and not any(x in f.comb.types for x in POISON_OR_STEEL)
            and "toxic" not in ability_blocks(f))


def alternate(t: T, first: str, second: str, why: str) -> Optional[Action]:
    """Alternate two moves: after `first` play `second`, otherwise play `first`."""
    if t.last == first and t.can(second):
        return t.move(second, why)
    if t.can(first):
        return t.move(first, why)
    return t.move(second, why) if t.can(second) else None


def protect_ok(t: T) -> bool:
    """Protect works for certain only if we did not just use it."""
    return t.can("protect") and t.last != "protect"


# --------------------------------------------------------------------------- Lanturn

def h_lanturn(t: T) -> Optional[Action]:
    f, st, sit = t.fid, t.st, t.sit
    lead = t.turn == 1
    # ---- lead matchups
    if f in ("metagross", "salamence", "swampert"):
        # "use Protect turn 1 vs Metagross, Salamence, Swampert. If they use Earthquake, switch to Skarmory and set a layer of Spikes."
        if lead and protect_ok(t):
            return t.move("protect", "turn 1 Protect vs " + f)
        if f == "metagross":
            return t.go(plan_for(t)[1], "Metagross: Protect once, then Skarmory / Flygon")
        if t.foe_last in ("earthquake", "rockslide") or "earthquake" in t.revealed:
            a = t.go(("skarmory",), f"{f} used {t.foe_last or 'Earthquake'}: Skarmory and Spikes")
            if a:
                return a
        if f == "salamence" and not salamence_physical(t):
            return best_special(t, ("icebeam", "thunderbolt"), "Salamence: spam Ice Beam")
        if f == "swampert":
            return t.go(("gyarados",), "Swampert: Gyarados")
        if f == "salamence":
            return t.go(("skarmory", "flygon"), "physical Salamence: Skarmory / Flygon") or best_special(t, ("icebeam",), "Ice Beam")
    if f == "suicune":
        # "alternate between Thunderbolt/Protect unless the suicune has any calm mind stacks, in that case spam thunderbolt. If it has
        #  calm mind stacks and uses rest, immediately switch to Skarmory and use Roar."
        cm = (t.foe.boosts or {}).get("spa", 0) > 0
        if cm and (t.foe_last == "rest" or t.foe.status == "slp"):
            return t.go(("skarmory",), "Suicune rested with Calm Mind stacks: Skarmory, then Roar")
        if cm:
            return t.move("thunderbolt", "Suicune has Calm Mind stacks: spam Thunderbolt")
        if t.last == "thunderbolt" and protect_ok(t):
            return t.move("protect", "Suicune: alternate Thunderbolt / Protect")
        if t.last == "protect" or not protect_ok(t):
            return t.move("thunderbolt", "Suicune: alternate Thunderbolt / Protect")
        return t.move("protect", "Suicune: scout, then alternate") if (lead or len(t.revealed) < 3) else t.move("thunderbolt", "Suicune: Thunderbolt")
    if f in ("zapdos", "raikou", "skarmory"):
        # Zapdos: "Ice Beam, then if they used a super effective hidden power, switch to Blissey. If they used Toxic, Ice Beam again, then
        #  switch to Blissey."   Skarmory: "Spam Thunderbolt. ... switch to Gengar."
        atk = "icebeam" if f != "skarmory" else "thunderbolt"
        out = ("blissey", "flygon") if f != "skarmory" else ("gengar",)
        hp_moves = [m for m in t.revealed if m.startswith("hiddenpower")]
        if t.se_vs(t.me.comb.types, hp_moves):
            return t.go(out, f"{f} showed a super effective Hidden Power")
        toxicd = t.foe_last == "toxic" or t.me.status in ("tox", "psn") or "toxic" in t.revealed and st.get("toxic_turn") is not None
        if toxicd:
            if st.get("toxic_turn") is None:
                st["toxic_turn"] = t.turn
                return t.move(atk, f"{f} used Toxic: {atk} once more")
            if t.turn > st["toxic_turn"]:
                return t.go(out, f"{f} Toxic: now switch")
        return t.move(atk, f"{f}: {atk}")
    if f == "milotic":
        # "Spam Thunderbolt. Alternate between thunderbolt and protect unless they have revealed Recover."
        if "recover" in t.revealed:
            return t.move("thunderbolt", "Milotic has Recover: spam Thunderbolt")
        return alternate(t, "thunderbolt", "protect", "Milotic: alternate Thunderbolt / Protect")
    # ---- every other foe
    plan = plan_for(t)
    # "Lanturn should assume that any Pokemon that has Earthquake usage will use Earthquake on it, so Lanturn should switch unless it
    #  knows it is faster and can KO with Ice Beam or Thunderbolt (Hydro Pump can miss ...)."
    eq = "earthquake" in t.known or (f in EQ_USERS and not t.revealed)
    if eq:
        kos = [x for x in t.my_best(("icebeam", "thunderbolt")) if x[1] >= t.foe.hp_frac]
        if t.faster and kos:
            return t.move(kos[0][2], "faster and KOs before the Earthquake")
        dest = (LANTURN_LEAD_GO.get(f) or (plan[1] if plan else ()) or ("flygon", "skarmory", "gengar", "blissey"))
        a = t.go(dest, f"{f} may Earthquake: leave")
        if a:
            return a
    return best_special(t, ("thunderbolt", "icebeam", "hydropump"), f"attack {f}")


def best_special(t: T, names, why: str) -> Optional[Action]:
    """Highest-damage of the named moves. Hydro Pump only when Lanturn lives through the foe's best hit ("can miss")."""
    me = t.me
    _, foe_mx = t.foe_hit()
    scored = []
    for avg, mx, n in t.my_best(names):
        if n == "hydropump" and foe_mx >= me.hp_frac:
            continue
        ko = mx >= t.foe.hp_frac
        scored.append((avg + (0.5 if ko else 0.0), n))
    if not scored:
        return None
    scored.sort(reverse=True)
    return t.move(scored[0][1], why)


# --------------------------------------------------------------------------- Gengar

def h_gengar(t: T) -> Optional[Action]:
    f, foe, me = t.fid, t.foe, t.me
    # Taunt: "Taunt is for opposing Skarmory to prevent them from setting up spikes"; Forretress: "keep it Taunted to prevent Spikes"
    if f in ("skarmory", "forretress") and t.can("taunt") and not t.taunted_foe():
        t.st.update(taunt_turn=t.turn, taunt_foe=t.fid)
        return t.move("taunt", f"Taunt {f}: no Spikes")
    # Taunt also shuts off Rest / Soft-Boiled / Recover, which is what stops a healer from walling Gengar
    if t.can("taunt") and not t.taunted_foe() and (t.revealed & {"rest", "softboiled", "recover", "milkdrink", "moonlight", "morningsun", "synthesis"}):
        t.st.update(taunt_turn=t.turn, taunt_foe=t.fid)
        return t.move("taunt", f"Taunt {f}: no healing")
    if f == "skarmory":
        # "If 2HKO available, go for it."
        best = t.my_best(("thunderbolt", "icepunch"))
        if best and best[0][0] * 2 >= foe.hp_frac:
            return t.move(best[0][2], "2HKO on Skarmory")
    if f == "blissey":
        # "Switch to Gengar, use Will-O-Wisp (if it has no status), then switch to Skarmory, Protect, then switch back to Gengar and
        #  taunt (as long as that Blissey stays out), loop."
        if not foe.status and wisp_ok(t) and t.can("willowisp"):
            return t.move("willowisp", "Blissey: burn it")
        if not t.taunted_foe() and t.can("taunt"):
            t.st.update(taunt_turn=t.turn, taunt_foe=t.fid)
            return t.move("taunt", "Blissey: Taunt so it cannot Softboiled")
        return t.go(("skarmory", "flygon"), "Blissey loop: back to Skarmory for Protect")
    if f == "registeel":
        # "Prioritize Taunt to avoid Thunder Wave if we are not already Paralyzed, then Burn it, then stay in until it switches out."
        if me.status == "par":
            a = t.go(("flygon",), "paralyzed against Registeel: Flygon")
            if a:
                return a
        if t.can("taunt") and not t.taunted_foe() and me.status != "par":
            t.st.update(taunt_turn=t.turn, taunt_foe=t.fid)
            return t.move("taunt", "Registeel: Taunt first (no Thunder Wave)")
        if not foe.status and wisp_ok(t) and t.can("willowisp"):
            return t.move("willowisp", "Registeel: burn it")
        best = t.my_best(("thunderbolt", "icepunch"))
        if best:
            return t.move(best[0][2], "Registeel: stay in and attack")
    if f == "claydol":
        if wisp_ok(t) and t.can("willowisp"):
            return t.move("willowisp", "Claydol: burn it (Gengar blocks Rapid Spin)")
        best = t.my_best(("icepunch", "thunderbolt"))
        if best and best[0][0] >= 0.5:
            return t.move(best[0][2], "Claydol: big hit")
        return None
    # "Wil-o-wisp anything that hasn't been revealed to have Rest"
    if not foe.status and wisp_ok(t) and t.can("willowisp"):
        return t.move("willowisp", "burn it")
    # "Switch to Skarmory or Flygon after inflicting Burn to physical attackers. Switch to Blissey or Lanturn after Burning Salamence so
    #  they can KO with Ice Beam."
    if foe.status == "brn" and (t.foe_physical() or f == "salamence"):
        if f == "salamence":
            a = t.go(("blissey", "lanturn"), "burned Salamence: Ice Beam it")
        else:
            plan = plan_for(t)
            order = tuple(x for x in (plan[1] if plan else ()) if x not in ("gengar",)) + ("skarmory", "flygon")
            if f == "snorlax" and "shadowball" in t.revealed:
                order = ("skarmory", "flygon")
            a = t.go(order, f"burned {f}: switch around")
        if a:
            return a
    # "Thunderbolt/Ice Punch should be avoided unless they can deal more than 50% HP to the opponent."
    best = t.my_best(("thunderbolt", "icepunch"))
    if best and (best[0][0] >= 0.5 or best[0][1] >= foe.hp_frac):
        return t.move(best[0][2], "big hit")
    plan = plan_for(t)
    a = t.go(tuple(x for x in (plan[1] if plan else ()) if x != "gengar") + ("skarmory", "flygon", "blissey", "lanturn"), "Gengar has nothing to do here")
    if a:
        return a
    return t.move(best[0][2], "only attack left") if best else None


# --------------------------------------------------------------------------- Gyarados

def h_gyarados(t: T) -> Optional[Action]:
    """Dragon Dance as many times as it can get away with, keeping enough HP to land the hits that follow.

    "it shouldn't Dragon Dance until it can only take 1 more hit ... if it can use it twice, then 2HKO whatever is in front of it, while that opp is
    only dealing <20% HP damage to Gyarados, then Gyarados needs to save at least 40% of its HP so it can successfully deal those 2 Hits.
    At any time that Gyarados can 1 Hit KO something, it should check first if it can get away with another Dragon Dance before KO'ing ...
    It should prefer to use Hidden Power over Double-Edge if both can KO."
    """
    me, foe, f = t.me, t.foe, t.fid
    attacks = ("hiddenpowerflying", "earthquake", "doubleedge")
    d_avg, d_max = t.foe_hit()
    if foe.status in ("slp", "frz"):
        d_avg = d_max = 0.0
    stage = (me.boosts or {}).get("atk", 0)
    cands = t.my_best(attacks)

    def hits_to_ko(boost_up: int) -> int:
        view = MonView(comb=me.comb, hp_frac=me.hp_frac, status=me.status, usable_moves=me.usable_moves,
                       boosts=dict(me.boosts or {}, atk=min(6, stage + boost_up), spe=min(6, (me.boosts or {}).get("spe", 0) + boost_up)),
                       substitute=me.substitute)
        best = 0.0
        for n in attacks:
            if n in t.moves:
                a, _ = _dmg(t.dex, view, foe, t.moves[n], t.fld)
                best = max(best, a * (0.9 if n == "doubleedge" else 1.0))
        return 99 if best <= 0.005 else max(1, math.ceil(foe.hp_frac / best - 1e-9))

    # Heracross: assume Rock Slide (4x), so never set up against it
    no_dd = f == "heracross" or ("roar" in t.known or "haze" in t.known or "whirlwind" in t.known)
    if t.can("dragondance") and stage < 6 and not no_dd:
        n_next = hits_to_ko(1)
        reserve = n_next * d_max
        if me.hp_frac - d_max >= reserve + 0.02 and d_max < me.hp_frac:
            return t.move("dragondance", f"Dragon Dance (needs {n_next} hit(s) after, reserve {reserve:.0%})")
    ko = [(a, mx, n) for a, mx, n in cands if a >= foe.hp_frac * 0.98 or mx >= foe.hp_frac * 1.05]
    if ko:
        order = {"hiddenpowerflying": 0, "earthquake": 1, "doubleedge": 2}        # Double-Edge costs HP: only if nothing else KOs
        ko.sort(key=lambda x: order.get(x[2], 3))
        return t.move(ko[0][2], "KO")
    n_now = hits_to_ko(0)
    safe_to_hit = d_max * (n_now - (1 if t.faster else 0)) < me.hp_frac - 0.01
    if safe_to_hit and cands:
        pick = max(cands, key=lambda x: x[0] * (0.9 if x[2] == "doubleedge" else 1.0))
        return t.move(pick[2], "attack")
    # "Revenge Intimidate ... if Gyarados isn't faster and can't 1HKO or Setup Dragon Dance safely, it can switch out to Flygon or Skarmory."
    a = t.go(("flygon", "skarmory"), "Gyarados cannot win here: Intimidate, then out")
    if a:
        return a
    return t.move(max(cands)[2], "attack") if cands else None


# --------------------------------------------------------------------------- Blissey

def h_blissey(t: T) -> Optional[Action]:
    me, foe, f, st = t.me, t.foe, t.fid, t.st
    # "If this blissey has Toxic successfully used on it. Switch after at most 2 turns."
    if me.status == "tox":
        st["tox_turns"] = st.get("tox_turns", 0) + 1
        if st["tox_turns"] >= 2:
            plan = plan_for(t)
            a = t.go(tuple(x for x in (plan[1] if plan else ()) if x != "blissey") + ("skarmory", "flygon", "lanturn", "gengar"), "badly poisoned: switch")
            if a:
                return a
    else:
        st["tox_turns"] = 0
    # "If any of our Pokemon are frozen, we should switch into Blissey and prioritize using Aromatherapy."
    if t.can("aromatherapy") and any(b.status in ("frz", "slp") for b in t.bench.values()):
        return t.move("aromatherapy", "a teammate is frozen or asleep: Aromatherapy first")
    # "Softboiled if our HP is 57% or lower." (Suicune: "making sure to use softboiled if Blissey ever gets below 60% HP")
    limit = 0.60 if f == "suicune" else 0.57
    if me.hp_frac <= limit and t.can("softboiled"):
        return t.move("softboiled", f"HP {me.hp_frac:.0%}: Soft-Boiled")
    # "Aromatherapy if any of our teammates are inflicted by any status. Do not use it to cure our own Blissey, since it has Natural Cure"
    if t.can("aromatherapy") and any(b.status for b in t.bench.values()):
        return t.move("aromatherapy", "a teammate has a status")
    # "Ice Beam if we see Salamence or Flygon"
    if f in ("salamence", "flygon") and t.can("icebeam"):
        return t.move("icebeam", f"{f}: Ice Beam")
    ib = t.my_best(("icebeam",))
    avg, mx = t.foe_hit()
    if "Ghost" in foe.comb.types and ib:
        return t.move("icebeam", f"{f}: Ice Beam (Seismic Toss does nothing to a Ghost)")
    # "Seismic Toss against anything that can't deal more than 40% damage to this Blissey"
    if avg <= 0.40 and t.can("seismictoss"):
        return t.move("seismictoss", "Seismic Toss")
    plan = plan_for(t)
    a = t.go(tuple(x for x in (plan[1] if plan else ()) if x != "blissey") + ("skarmory", "lanturn", "flygon"), f"{f} hits Blissey for more than 40%")
    if a:
        return a
    return t.move("seismictoss", "Seismic Toss") or (t.move("icebeam", "Ice Beam") if ib else None)


# --------------------------------------------------------------------------- Flygon

def h_flygon(t: T) -> Optional[Action]:
    me, foe, f = t.me, t.foe, t.fid
    eq = t.my_best(("earthquake",))
    rock = t.my_best(("rockslide",))
    avg_in, mx_in = t.foe_hit()
    # "Should switch out before leaving itself vulnerable to being KO'd."
    ice_threat = bool(t.known & ICE_MOVES) or (t.foe_ice_capable() and not t.confirmed_no_ice() and f in ("zapdos", "raikou", "blissey", "suicune"))
    dragon_threat = f == "salamence"
    can_ko_first = bool(t.faster and eq and eq[0][1] >= foe.hp_frac)
    if (mx_in >= me.hp_frac * 0.9 or ice_threat or dragon_threat) and not can_ko_first:
        plan = plan_for(t)
        dest = tuple(x for x in (plan[1] if plan else ()) if x != "flygon") + ("skarmory", "blissey", "lanturn", "gengar")
        if f in ("zapdos", "raikou") and t.confirmed_no_ice() and mx_in < me.hp_frac * 0.9:
            pass
        else:
            a = t.go(dest, "Flygon would be KO'd / is weak to " + (f if not ice_threat else "Ice"))
            if a:
                return a
    # "Toxic ... then switch around": after Toxic go to a Protect user
    if t.last == "toxic":
        a = t.go(("skarmory", "lanturn", "blissey"), "Toxic landed: switch around")
        if a:
            return a
    # "Earthquake also removes Metagross / Registeel: Protect first and after every Earthquake (heals, and punishes Explosion)."
    if f in ("metagross", "registeel"):
        return alternate(t, "protect", "earthquake", f"{f}: Protect / Earthquake")
    if f == "tyranitar":
        # "alternate between Earthquake and Protect UNLESS the Tyranitar has +1 to any of its stats"
        if t.foe_boosted:
            return t.move("earthquake", "boosted Tyranitar: Earthquake only")
        return alternate(t, "protect", "earthquake", "Tyranitar: Protect / Earthquake")
    if f in ("zapdos", "raikou") and rock and t.confirmed_no_ice():
        return t.move("rockslide", "Rock Slide: no Hidden Power Ice")
    # "Earthquake should also be used anytime it can KO something slower than our Flygon."
    if eq and t.faster and eq[0][1] >= foe.hp_frac:
        return t.move("earthquake", "KO a slower foe")
    # "Toxic can be used on anything not immune to poison (snorlax included) and anything confirmed to have no Ice type moves"
    if t.can("toxic") and toxic_ok(t) and t.confirmed_no_ice() and foe.hp_frac > 0.4:
        return t.move("toxic", "Toxic")
    # "Protect should be used to heal in between attacking our opponents. Especially if they are poisoned."
    poisoned = foe.status in ("psn", "tox")
    if protect_ok(t) and (me.hp_frac < 0.999 or poisoned or foe.status == "brn"):
        return t.move("protect", "Protect: heal / let the status work")
    pool = eq + rock
    if pool:
        pool.sort(reverse=True)
        return t.move(pool[0][2], "attack")
    return None


# --------------------------------------------------------------------------- Skarmory

def h_skarmory(t: T) -> Optional[Action]:
    me, foe, f, sit = t.me, t.foe, t.fid, t.sit
    avg_in, mx_in = t.foe_hit()
    # "Roar anything with any boosted stats."
    if t.foe_boosted and t.can("roar") and sit.foe_bench_alive > 0:
        return t.move("roar", "Roar the boosts away")
    # Specific enemies first
    if f == "blissey":
        # loop: Gengar (Wisp) -> Skarmory (Protect) -> Gengar (Taunt)
        if protect_ok(t):
            return t.move("protect", "Blissey loop: Protect")
        return t.go(("gengar", "flygon"), "Blissey loop: back to Gengar")
    if f == "metagross":
        # "protect again, then, if Skarmory, alternate Spikes/Protect until they are at 3 layers, if they are, alternate Protect/Roar."
        if sit.foe_spikes < 3 and t.can("spikes"):
            if t.last == "protect" or not protect_ok(t):
                return t.move("spikes", "Metagross: Protect / Spikes")
            return t.move("protect", "Metagross: Protect / Spikes")
        return alternate(t, "protect", "roar", "Metagross: Protect / Roar")
    if f == "claydol" and protect_ok(t) and t.last != "spikes":
        return t.move("protect", "Claydol: Protect on alternating turns")
    # "When facing a rapid spin user, spam Drill Peck instead of setting spikes."
    dp = t.my_best(("drillpeck",))
    if (f in RAPID_SPINNERS or "rapidspin" in t.revealed) and dp:
        return t.move("drillpeck", "Rapid Spin user: Drill Peck instead of Spikes")
    # "Roar opposing Skarmory if our Drill Peck score is high (unless Drill Peck can 1HKO)."
    if f == "skarmory" and dp and t.can("roar") and sit.foe_bench_alive > 0:
        if dp[0][1] >= foe.hp_frac:
            return t.move("drillpeck", "Drill Peck can 1HKO the Skarmory")
        if dp[0][0] >= 0.20:
            return t.move("roar", f"Drill Peck score is high ({dp[0][0]:.0%}) vs Skarmory: Roar")
    # "#1 priority is setting spikes if there are none on the field."
    if sit.foe_spikes == 0 and t.can("spikes") and sit.foe_bench_alive > 0:
        return t.move("spikes", "#1 priority: Spikes")
    # "Multiple layers are not needed, but they are good to place if they are safe to do so. Prefer keeping skarmory alive and high HP."
    if 1 <= sit.foe_spikes < 3 and t.can("spikes") and me.hp_frac >= 0.7 and mx_in < 0.25 and sit.foe_bench_alive > 1 and t.last != "spikes":
        return t.move("spikes", "another layer is safe")
    # "Protect is very useful for healing, alternating turns, as long as we are not letting anything stack boosts or Spikes."
    foe_stacking = t.foe_boosted or ("spikes" in t.known and sit.my_spikes < 3) or bool(t.known & ml.SETUP_MOVES)
    if protect_ok(t) and not foe_stacking and (me.hp_frac < 0.999 or foe.status in ("psn", "tox", "brn")):
        return t.move("protect", "Protect: heal")
    # Drill Peck is the last resort ("lower than normal priority")
    dp = t.my_best(("drillpeck",))
    if dp and (dp[0][1] >= foe.hp_frac or not protect_ok(t) or me.hp_frac >= 0.999):
        return t.move("drillpeck", "Drill Peck (low priority)")
    if protect_ok(t):
        return t.move("protect", "Protect")
    return t.move("roar", "Roar") if t.can("roar") and sit.foe_bench_alive else (t.move("drillpeck", "Drill Peck") if dp else None)


HANDLERS = {"lanturn": h_lanturn, "gengar": h_gengar, "gyarados": h_gyarados, "blissey": h_blissey, "flygon": h_flygon, "skarmory": h_skarmory}


# --------------------------------------------------------------------------- the main entry points

def decide_script(sit: Situation, dex: Dex, persona, rng, mem) -> Optional[Action]:
    """Spenser's turn. None = the guide has no rule for this position (or a switching loop needs breaking)."""
    st = state(mem)
    sit = veto_switch_ins(sit, dex)
    act = _script(sit, dex, persona, rng, mem)
    # count turns spent only switching / protecting (for "switched/protected 3 turns in a row")
    if act is not None and (act.kind == "switch" or to_id(act.name) in ("protect", "detect")):
        st["passive_run"] = st.get("passive_run", 0) + 1
    elif act is not None:
        st["passive_run"] = 0
    run = max(st.get("sw_run", 0), getattr(sit, "switch_streak", 0) or 0)
    if act is not None and act.kind == "switch":
        # Every voluntary switch in a row makes the next one less likely (1, 0.45, 0.2, 0.09 ...); it resets when something else is played.
        if run and rng.random() >= SWITCH_DECAY ** run:
            st["sw_run"] = 0
            return None
        st["sw_run"] = run + 1
        st["sw_vs"] = st.get("sw_vs", 0) + 1                 # voluntary switches since this foe came out (for hit_instead)
    else:
        st["sw_run"] = 0
    if act is not None:
        act = learned_override(sit, act, rng)
        if act is not None and act.kind == "switch" and getattr(act, "alt", "") == "learned":
            st["sw_run"] = run + 1
    return act


def hp_lost(sit: Situation) -> Tuple[float, float]:
    """(team HP lost, foe team HP lost) in Pokemon-equivalents, counting fainted ones as fully lost and unseen foes as untouched."""
    mine = 6 - (sit.me.hp_frac + sum(b.hp_frac for b in sit.bench))
    unseen = max(0, sit.foe_bench_alive - len(sit.foe_bench or []))
    theirs = 6 - (sit.foe.hp_frac + sum(b.hp_frac for b in (sit.foe_bench or [])) + unseen)
    return mine, theirs


def press(t: T) -> Optional[Action]:
    """The guide: after 3+ turns of only switching / protecting while our team has lost more total HP% than theirs, attack, or status
    the foe if it has none yet."""
    f = t.foe
    if not f.status and not f.substitute and not t.foe_may_have_guts():
        if t.can("willowisp") and wisp_ok(t) and t.foe_physical():
            return t.move("willowisp", "behind after passive turns: burn it")
        if t.can("toxic") and toxic_ok(t) and (t.confirmed_no_ice() or t.mid != "flygon"):
            return t.move("toxic", "behind after passive turns: poison it")
        if t.can("thunderwave") and not any(x in f.comb.types for x in ("Ground", "Electric")):
            return t.move("thunderwave", "behind after passive turns: paralyse it")
    atk = t.my_best(tuple(m for m in t.moves if m not in STATUS_MOVES and m not in
                          ("protect", "detect", "roar", "spikes", "taunt", "aromatherapy", "softboiled", "dragondance", "rest")))
    atk = [x for x in atk if x[0] > 0.005]
    if atk:
        return t.move(atk[0][2], "behind after passive turns: attack")
    return None


HIT_FOES = ("metagross", "salamence")           # physical attackers that a Spenser team just has to hit
NO_CLICK = {"explosion", "selfdestruct", "focuspunch"}


def hit_instead(t: T, act: Action) -> Action:
    """"When facing Metagross and Salamence ... if we have a super effective move, we just need to click it instead of switching. One
    switch can be okay to get the right Pokemon in." So a planned switch against them becomes an attack when
      - the Pokemon we have out owns a super effective damaging move (Ice Beam on Salamence, Earthquake on Metagross ...), or
      - we already switched once against this foe (st['sw_vs']) and the Pokemon out could still take a hit: hit with its best move."""
    if act.kind != "switch" or t.fid not in HIT_FOES or t.me.status in ("slp", "frz"):
        return act
    cands = []
    for key, mv in t.moves.items():
        if key in NO_CLICK or key in ("protect", "detect"):
            continue
        try:
            info = t.dex.get_move(mv)
        except KeyError:
            continue
        if info.get("category") == "Status":
            continue
        avg, _ = t.dmg(t.me, t.foe, mv)
        if avg > 0.005:
            cands.append((effectiveness(info["type"], t.foe.comb.types), avg, key))
    if not cands:
        return act
    se = [c for c in cands if c[0] >= 2.0]
    if se:
        best = max(se, key=lambda c: c[1])
        _, hit_max = t.foe_hit()
        _, my_max = t.dmg(t.me, t.foe, t.moves[best[2]])
        if hit_max >= t.me.hp_frac and not (t.faster and my_max >= t.foe.hp_frac):
            return act                                  # it would knock us out first (the guide's Earthquake switch to Skarmory): the one switch
        return t.move(best[2], f"vs {t.fid}: super effective, click it instead of switching") or act
    if t.st.get("sw_vs", 0) >= 1:
        _, hit_max = t.foe_hit()
        if hit_max < t.me.hp_frac:                      # not about to be knocked out: stop switching and hit it
            best = max(cands, key=lambda c: c[1])
            return t.move(best[2], f"vs {t.fid}: already switched once, hit it") or act
    return act


def _script(sit: Situation, dex: Dex, persona, rng, mem) -> Optional[Action]:
    st0 = state(mem)
    if st0.get("passive_run", 0) >= 3:
        mine, theirs = hp_lost(sit)
        if mine > theirs:
            t0 = T(sit, dex, st0)
            if t0.mid in HANDLERS and t0.me.usable_moves and sit.me.status not in ("slp", "frz"):
                a = press(t0)
                if a is not None:
                    return a
    act = _core(sit, dex, persona, rng, mem)
    if act is None or act.kind != "switch":
        return act
    act = hit_instead(T(sit, dex, state(mem)), act)
    if act.kind != "switch":
        return act
    # "If we plan to switch, and our opponent has no boosted stats, we should Protect if we didn't last turn."
    t = T(sit, dex, state(mem))
    if (t.me.status not in ("slp", "frz") and t.can("protect") and t.last != "protect" and not t.foe_boosted
            and t.fid and act.name != t.me.comb.species):
        return t.move("protect", "about to switch, foe not boosted: Protect first")
    return act


def _core(sit: Situation, dex: Dex, persona, rng, mem) -> Optional[Action]:
    if persona.follow < 1.0 and rng is not None and rng.random() > persona.follow:
        return None
    st = state(mem)
    t = T(sit, dex, st)
    if t.mid not in HANDLERS or not t.me.usable_moves:
        return None
    blissey_ok = ("blissey" in t.bench and t.bench["blissey"].hp_frac > 0.3 and t.bench["blissey"].status not in ("frz", "slp") and sit.can_switch)
    frozen = sit.me.status in ("frz", "slp") or any(b.status in ("frz", "slp") for b in sit.bench)
    if t.mid == "blissey" and any(b.status in ("frz", "slp") for b in t.bench.values()) and t.can("aromatherapy") and sit.me.status not in ("frz", "slp"):
        return h_blissey(t)                                  # already in: cure them before anything else
    if frozen and t.mid != "blissey" and blissey_ok and sit.switch_streak < 3:
        # "If any of our Pokemon are frozen or asleep, we should switch into Blissey and prioritize using Aromatherapy."
        a = t.go(("blissey",), "a frozen/sleeping Pokemon: Blissey and Aromatherapy", careful=False)
        if a:
            return a
    if sit.me.status in ("slp", "frz"):
        return None
    if st.get("foe") != t.fid:                               # a new foe: forget what we noted about the last one
        st.update(foe=t.fid, toxic_turn=None, sw_vs=0)
    if sit.switch_streak >= 3:
        return None                                          # anti-loop: let the ordinary brain break a switching cycle
    # anti-stalemate: ten turns of the same Pokemon against the same foe without the foe losing HP (it keeps healing) - let the
    # fallback (fartgpt's book, then the ordinary brain) try something else for a turn
    hist = st.setdefault("hist", [])
    if hist and (hist[-1][0], hist[-1][1]) != (t.mid, t.fid):
        del hist[:]
    hist.append((t.mid, t.fid, t.foe.hp_frac))
    if len(hist) > 10:
        del hist[0]
    if len(hist) >= 10 and t.foe.hp_frac >= hist[0][2] - 0.05 and t.sit.turn > 10:
        del hist[:]
        return None
    # Claydol: "If it has 40% HP or less, Protect, then switch Gengar in." (otherwise Gengar stays out: let it Rapid Spin)
    if t.fid == "claydol" and t.mid != "gengar" and t.foe.hp_frac <= 0.40 and "gengar" in t.bench and t.bench["gengar"].hp_frac > 0.4:
        if protect_ok(t) and sit.can_switch:
            return t.move("protect", "Claydol at 40% or less: Protect, then Gengar")
        a = t.go(("gengar",), "Claydol at 40% or less: Gengar", careful=False)
        if a:
            return a
    # "When to switch this Gengar in: vs Snorlax if the Snorlax has no Status; vs anything that just used a fighting move."
    if t.mid != "gengar" and "gengar" in t.bench and t.bench["gengar"].hp_frac > 0.4 and sit.can_switch:
        if t.foe_last in FIGHTING or (t.fid == "snorlax" and not t.foe.status):
            a = t.go(("gengar",), f"Gengar switch-in: {t.foe_last or 'Snorlax without a status'}", careful=False)
            if a:
                return a
    if t.mid == "gyarados":
        return h_gyarados(t)
    plan = plan_for(t)
    if t.mid == "gengar" and plan is not None and t.mid not in plan[0] and (t.foe_physical() or t.fid == "salamence"):
        # Gengar's own job against physical attackers: burn it first, then (burned) switch around - the handler does both
        if (t.can("willowisp") and wisp_ok(t) and not t.foe.status) or t.foe.status == "brn":
            return h_gengar(t)
    lead_go = LANTURN_LEAD_GO.get(t.fid) if t.mid == "lanturn" else None
    if plan is not None and t.mid not in plan[0]:
        # "Lanturn: Metagross/Salamence/Swampert: Protect on turn 1 first" is handled inside h_lanturn
        if not (t.mid == "lanturn" and t.fid in ("metagross", "salamence", "swampert") and (t.turn == 1 or t.last == "protect")):
            a = t.go(lead_go or plan[1], f"vs {t.fid}: " + "/".join(plan[1]))
            if a:
                return a
    elif plan is not None and t.mid == "lanturn" and lead_go and t.fid in LANTURN_LEAD_GO:
        a = t.go(lead_go, f"Lanturn lead vs {t.fid}")
        if a:
            return a
    return HANDLERS[t.mid](t)


def forced_switch(sit: Situation, dex: Dex, persona, rng, mem=None) -> Optional[str]:
    """Who comes in after a faint. The guide: after a physical attacker KOs one of ours, send in Gyarados for Intimidate; otherwise the
    first choice of the plan against what is out."""
    st = state(mem)
    t = T(sit, dex, st)
    foe = sit.foe
    plan = plan_for(t)
    last = t.foe_last
    physical_ko = False
    if last:
        try:
            physical_ko = dex.get_move(last)["category"] == "Physical"
        except KeyError:
            physical_ko = False
    if "gyarados" in t.bench and t.bench["gyarados"].hp_frac > 0.3 and (physical_ko or (not last and t.foe_physical())):
        if t.fid not in ("zapdos", "raikou", "tyranitar", "metagross"):          # Rock / Electric would just kill it: use the plan
            return t.bench["gyarados"].comb.species
    if plan:
        for p in plan[1]:
            if p in t.bench:
                return t.bench[p].comb.species
    return None


# --------------------------------------------------------------------------- the fartgpt replays

BOOK_FILE = "spenser_book.json"
PLAYER = "fartgpt"
MIN_SEEN = 3
REPLAY_DIRS = (os.path.join("runs", "replays", "manual"), os.path.join("runs", "replays"), "replays_fartgpt", "replays_pro", "replays")


def replay_dirs(out_dir: str = ""):
    """Where to look for fartgpt's replays: the usual folders, plus this run's own replay folder."""
    extra = (os.path.join(out_dir, "replays"),) if out_dir else ()
    return list(REPLAY_DIRS) + [d for d in extra if d not in REPLAY_DIRS]


class Book:
    """What the human player ("fartgpt") did, per spot, in the replays - used where the guide has no rule.

    A spot is (our active species, the foe's active species). The book stores how often each action was chosen there: 'move:<id>' or
    'switch:<species>'. Built in the background from every replay in which a player called fartgpt took part; each file is read once."""

    def __init__(self, path: Optional[str] = None):
        self.path = path
        self.lock = threading.RLock()
        self.spots: Dict[str, Counter] = defaultdict(Counter)
        self.leads: Counter = Counter()
        self.seen: set = set()
        self.games = 0
        self.scanning = False
        if path and os.path.isfile(path):
            try:
                with open(path, encoding="utf-8") as fh:
                    d = json.load(fh)
                for k, v in d.get("spots", {}).items():
                    self.spots[k] = Counter(v)
                self.leads = Counter(d.get("leads", {}))
                self.seen, self.games = set(d.get("seen", [])), d.get("games", 0)
            except (OSError, ValueError):
                pass

    def add_log(self, log: str) -> bool:
        names, active, nick = {}, {}, {}
        action = {"p1": None, "p2": None}
        snap, turn_seen = None, False
        events: List[Tuple[str, str, str, tuple]] = []
        forced = {"p1": False, "p2": False}
        lead = {}
        for raw in log.splitlines():
            if not raw.startswith("|"):
                continue
            p = raw.split("|")
            if len(p) < 2:
                continue
            tag = p[1]
            if tag == "player" and len(p) > 3 and p[3]:
                names[p[2]] = p[3]
            elif tag == "turn":
                if snap:
                    for side in ("p1", "p2"):
                        foe_side = "p2" if side == "p1" else "p1"
                        if action[side] and snap.get(side) and snap.get(foe_side):
                            events.append((side, snap[side], snap[foe_side], action[side]))
                snap = dict(active)
                action = {"p1": None, "p2": None}
                forced = {"p1": False, "p2": False}
                turn_seen = True
            elif tag in ("switch", "drag") and len(p) > 3:
                side = p[2][:2]
                sp = to_id(p[3].split(",")[0])
                if side not in active or not turn_seen:
                    lead.setdefault(side, sp)
                if turn_seen and tag == "switch" and not forced[side] and action[side] is None:
                    action[side] = ("switch", sp)
                active[side] = sp
            elif tag == "move" and len(p) > 3 and turn_seen and "[from]" not in raw:
                side = p[2][:2]
                if action[side] is None:
                    action[side] = ("move", to_id(p[3]))
            elif tag == "faint" and len(p) > 2:
                forced[p[2][:2]] = True
        me_side = next((s for s, n in names.items() if n.lower() == PLAYER), None)
        if me_side is None or not events:
            return False
        with self.lock:
            self.games += 1
            if me_side in lead:
                self.leads[lead[me_side]] += 1
            for side, mine, foe, act in events:
                if side == me_side:
                    self.spots[f"{mine}|{foe}"][f"{act[0]}:{act[1]}"] += 1
        return True

    def scan(self, folders=None, progress=None, quiet_secs: float = 5.0) -> int:
        from .playbook_mine import _read
        used, now = 0, time.time()
        for folder in folders or REPLAY_DIRS:
            if not os.path.isdir(folder):
                continue
            files = []
            for ext in ("*.html", "*.log", "*.txt", "*.json"):
                files += glob.glob(os.path.join(folder, "**", ext), recursive=True)
            for i, f in enumerate(sorted(set(files)), 1):
                try:
                    st = os.stat(f)
                    key = f"{os.path.abspath(f)}:{st.st_size}"
                    if key in self.seen or now - st.st_mtime < quiet_secs:
                        continue
                    if self.add_log(_read(f)):
                        used += 1
                    with self.lock:
                        self.seen.add(key)
                except Exception:
                    continue
                if progress and i % 500 == 0:
                    progress(f"  Spenser's book: read {i}/{len(files)} replay files in {folder}")
        return used

    def scan_async(self, folders=None, done=None):
        if self.scanning:
            return
        self.scanning = True

        def run():
            try:
                self.scan(folders)
                self.save()
            finally:
                self.scanning = False
                if done:
                    done()
        threading.Thread(target=run, daemon=True).start()

    def best(self, mine: str, foe: str, legal) -> Optional[Tuple[str, str, int, int]]:
        """(kind, name, times, total) for the action fartgpt chose most often in this spot that is legal now, or None."""
        with self.lock:
            c = self.spots.get(f"{to_id(mine)}|{to_id(foe)}")
            if not c:
                return None
            total = sum(c.values())
            for key, n in c.most_common():
                kind, name = key.split(":", 1)
                if n >= MIN_SEEN and legal(kind, name):
                    return kind, name, n, total
        return None

    def save(self):
        if not self.path:
            return
        try:
            os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
            tmp = self.path + ".tmp"
            with self.lock:
                d = {"games": self.games, "seen": sorted(self.seen), "leads": dict(self.leads),
                     "spots": {k: dict(v) for k, v in self.spots.items()}}
                with open(tmp, "w", encoding="utf-8") as fh:
                    json.dump(d, fh)
            os.replace(tmp, self.path)
        except OSError:
            pass

    def report(self, min_n: int = 5) -> str:
        with self.lock:
            leads = self.leads.most_common()
            rows = sorted(((sum(c.values()), k, c) for k, c in self.spots.items() if sum(c.values()) >= min_n), reverse=True)
            games = self.games
        out = [f"What {PLAYER} did in {games} replays (spots seen at least {min_n} times). Use it to check the guide against real play.", ""]
        if leads:
            out.append("Leads: " + ", ".join(f"{k} {n}" for k, n in leads))
            out.append("")
        for n, k, c in rows[:80]:
            mine, foe = k.split("|")
            out.append(f"{mine} vs {foe} ({n}x): " + ", ".join(f"{a.split(':')[1]} {100 * v / n:.0f}%" for a, v in c.most_common(4)))
        return "\n".join(out)


BOOK: Optional[Book] = None


def activate(out_dir: str) -> Book:
    global BOOK
    BOOK = Book(os.path.join(out_dir, BOOK_FILE))
    return BOOK


def book_decide(sit: Situation) -> Optional[Action]:
    """Fallback: what fartgpt did here. None when the book has nothing (or is not loaded)."""
    if BOOK is None:
        return None
    usable = {to_id(m): m for m in sit.me.usable_moves}
    bench = {to_id(b.comb.species): b for b in sit.bench if b.hp_frac > 0}

    def legal(kind: str, name: str) -> bool:
        if kind == "move":
            return name in usable
        return sit.can_switch and not sit.me.trapped and name in bench
    r = BOOK.best(sit.me.comb.species, sit.foe.comb.species, legal)
    if r is None:
        return None
    kind, name, n, total = r
    if kind == "move":
        return Action("move", usable[name], 0.8, f"fartgpt did this {n}/{total} times")
    return Action("switch", bench[name].comb.species, 0.8, f"fartgpt did this {n}/{total} times")


# --------------------------------------------------------------------------- learning from his own games

LEARN_FILE = "spenser_learned.json"
LEARN_MIN_BAD = 5            # tries of a choice in one matchup before it can be judged
LEARN_MIN_ALT = 3            # tries of the replacement before it can be trusted
LEARN_BAD_RATE = 0.25        # win rate at or below this = a habit that loses
LEARN_GOOD_RATE = 0.45       # a replacement must win at least this often
LEARN_MAX_P = 0.75           # never fully hand over the turn: he still follows the guide some of the time


class Learned:
    """What happened after each choice Spenser made, by spot (his Pokemon vs the foe's) -> "move:name" / "switch:name" -> [wins, tries]. A choice is
    counted once per game (a game where he clicked it five times is one try), so one long loss does not drown the evidence."""

    def __init__(self, path: str = ""):
        self.path = path
        self.table: Dict[str, Dict[str, List[int]]] = {}
        self.games = 0
        self.lock = threading.Lock()
        self.load()

    def load(self):
        if not self.path or not os.path.exists(self.path):
            return
        try:
            with open(self.path, encoding="utf-8") as fh:
                d = json.load(fh)
            self.table = {k: {a: [int(v[0]), int(v[1])] for a, v in row.items()} for k, row in d.get("table", {}).items()}
            self.games = int(d.get("games", 0))
        except (OSError, ValueError, KeyError, TypeError, IndexError):
            self.table = {}

    def save(self):
        if not self.path:
            return
        try:
            with self.lock:
                blob = json.dumps({"games": self.games, "table": self.table})
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                fh.write(blob)
            os.replace(tmp, self.path)
        except OSError:
            pass

    @staticmethod
    def spot(me: str, foe: str) -> str:
        return f"{to_id(me)}|{to_id(foe)}"

    def record(self, trace, won) -> int:
        """One finished game (the list of per-decision dicts from agents._trace). Draws (won None) are skipped. Returns choices counted."""
        if won is None or not trace:
            return 0
        seen = set()
        for d in trace:
            kind = d.get("kind")
            if kind not in ("move", "switch") or not d.get("name"):
                continue
            seen.add((self.spot(d.get("me", ""), d.get("foe", "")), f"{kind}:{to_id(d['name'])}"))
        with self.lock:
            for sp, ch in seen:
                e = self.table.setdefault(sp, {}).setdefault(ch, [0, 0])
                e[0] += 1 if won else 0
                e[1] += 1
            self.games += 1
        return len(seen)

    def rate(self, sp: str, ch: str):
        e = self.table.get(sp, {}).get(ch)
        return (e[0] / e[1], e[1]) if e and e[1] else (None, 0)

    def better(self, sit: Situation, act: Action):
        """(replacement choice "kind:name", p) when `act` has been losing in this spot and a legal alternative has been winning; else None."""
        sp = self.spot(sit.me.comb.species, sit.foe.comb.species)
        row = self.table.get(sp)
        if not row:
            return None
        r, n = self.rate(sp, f"{act.kind}:{to_id(act.name)}")
        if r is None or n < LEARN_MIN_BAD or r > LEARN_BAD_RATE:
            return None
        usable = {to_id(m) for m in sit.me.usable_moves}
        bench = {to_id(b.comb.species) for b in sit.bench if b.hp_frac > 0}
        best = None
        for ch, (w, t) in row.items():
            if t < LEARN_MIN_ALT or w / t < LEARN_GOOD_RATE or ch == f"{act.kind}:{to_id(act.name)}":
                continue
            kind, name = ch.split(":", 1)
            if kind == "move" and name not in usable:
                continue
            if kind == "switch" and not (sit.can_switch and not sit.me.trapped and name in bench):
                continue
            if best is None or w / t > best[0]:
                best = (w / t, ch)
        if best is None:
            return None
        return best[1], min(LEARN_MAX_P, (LEARN_BAD_RATE - r) + 0.5 + 0.05 * min(n, 10))

    def report(self) -> str:
        lines = [f"What Spenser has learned from his own games ({self.games} games). A choice is judged once it has {LEARN_MIN_BAD} tries; "
                 f"at <= {LEARN_BAD_RATE:.0%} wins he swaps it for an alternative that has won >= {LEARN_GOOD_RATE:.0%} (at least {LEARN_MIN_ALT} tries).", ""]
        bad = []
        for sp, row in self.table.items():
            for ch, (w, t) in row.items():
                if t >= LEARN_MIN_BAD and w / t <= LEARN_BAD_RATE:
                    bad.append((w / t, -t, sp, ch, w, t))
        for r, _, sp, ch, w, t in sorted(bad)[:60]:
            lines.append(f"  AVOIDS  {sp.replace('|', ' vs '):28s} {ch:24s} won {w}/{t}")
        if not bad:
            lines.append("  (no losing habit found yet)")
        return "\n".join(lines) + "\n"


LEARNED: Optional[Learned] = None


def activate_learning(out_dir: str) -> Learned:
    global LEARNED
    LEARNED = Learned(os.path.join(out_dir, LEARN_FILE))
    return LEARNED


def learned_override(sit: Situation, act: Action, rng) -> Action:
    """Swap a script action that keeps losing in this exact spot for one that has been winning (probabilistic, so he keeps exploring)."""
    if LEARNED is None or act is None:
        return act
    try:
        r = LEARNED.better(sit, act)
        if r is None or rng.random() >= r[1]:
            return act
        kind, name = r[0].split(":", 1)
        usable = {to_id(m): m for m in sit.me.usable_moves}
        if kind == "move":
            return Action("move", usable[name], act.score, f"learned: {act.name} keeps losing here, {usable[name]} has won", "learned")
        for b in sit.bench:
            if to_id(b.comb.species) == name:
                return Action("switch", b.comb.species, act.score, f"learned: {act.name} keeps losing here, {b.comb.species} has won", "learned")
    except Exception:
        pass
    return act
