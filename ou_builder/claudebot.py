"""BotClaude: the Gengar / Skarmory / Blissey / Tyranitar / Swampert / Zapdos team, played from the flowchart in examples/claude_guide.txt.

The idea of the team ("scout, then spend the right tool"): Gengar leads and takes away what the foe's lead wants to do (Taunt for hazards and
healing, Will-O-Wisp for physical attackers); Skarmory lays Spikes; Blissey cures and paralyses; Tyranitar, Swampert and Zapdos do the damage.
Nothing here is looked up from a table of foes: every "who comes in" is worked out with the damage calculator on the position in front of us
(what the foe's moves do to each of ours, what each of ours does back, who is faster, what our own side's Spikes cost on the way in), and the
handlers below only add the rules that the calculator cannot know (Taunt/Wisp/Spikes timing, Rest, cures, sleep turns).

Per turn, in order (the first rule that applies decides; if none does the ordinary brain plays the turn, with the "never" rules of
sanitize() applied to it, and never a random move):
  1. A passive streak (3+ turns of only switching / Protecting) while we are behind -> attack or status (not when it would just get the
     active Pokemon knocked out: a 34% Gengar Wisped into Claydol's Psychic in the replays).
  2. A frozen / sleeping teammate -> Blissey comes in and cures (not for our own Rest sleep on a Pokemon that has Sleep Talk).
  3. The foe is asleep from its own Rest and cannot move this turn -> a free turn: Spikes if they still pay, else the best hit, else the
     Pokemon that hits it hardest comes in. Never a switch away from it, never a status move into it.
  4. Anti-loop: every voluntary switch in a row is less likely than the last (1, 0.45, 0.2 ...), and no switch at all after three.
  5. Stalemate: ten turns of the same pair with the foe's HP not dropping -> hand the turn to the fallback.
  6. About to be knocked out -> the best answer comes in.
  7. The active Pokemon's handler (h_<name>): its own rules, in the order of the guide.
  8. Outclassed (we do almost nothing, it hurts us) or someone else is clearly better -> the best answer comes in.

Lessons from the replays (runs/replays/claude, 12 W / 1 L / 3 ties vs the evolved Blissey/Claydol/Dugtrio/Milotic/Skarmory/Tyranitar team):
  * all three ties were our Skarmory alone against a resting Claydol: Skarmory had no attacking move, so it Roared a foe with no bench
    (235 failed Roars), then Struggled to turn 200+. Skarmory now carries Drill Peck instead of Roar (offline sim: same score as with Roar;
    dropping Protect or Toxic instead was clearly worse), and Roar is never used with nothing to drag in.
  * a sleeping foe was "run from" 100+ times (the threat calc did not know it could not move), and low-HP Pokemon were switched into our own
    Spikes and died on entry. Both are now part of the calculation.
  * the loss: Gengar stayed in on Blissey (Wisp on a special attacker, then 10% Thunderbolts) and Tyranitar clicked Pursuit into a Claydol that
    was Earthquaking it rather than fleeing.
Round 2 (20 more replays, 13 with the round-1 code: 9 W / 4 L / 0 ties; Norman now brings the beerlover balance and Trapless offense teams):
  * special variants (Hydro Pump Swampert) hit 2-3x harder than the usage set the calc assumes: per-battle calibration (observe_hits /
    calibrate) scales the foe's attacking stat by what its hits really did, for the flowchart and the fallback brain alike.
  * "physical or special" now comes from the moves the foe has shown (Gengar Wisped a special Swampert twice).
  * the cure rule sent an 85% Blissey into a Focus Punch Tyranitar to wake a Swampert that was only resting: Blissey must survive coming in,
    and our own 2-turn Rest sleep is not "cured".
  * a 23-turn Blissey mirror with Tyranitar on the bench: wall_breaker() hands a healer to the teammate that hits it twice as hard.
  * a Toxiced Blissey Soft-Boiled at 10-30% until it died: low and badly poisoned -> out to anyone who survives.
"""
from __future__ import annotations

from dataclasses import replace
from typing import List, Optional, Tuple

from . import movelogic as ml
from . import spenser
from .brain import Action, Situation, _dmg_list, _faster, _field, _foe_best_hit
from .ids import to_id
from .spenser import T, SWITCH_DECAY, protect_ok, wisp_ok, toxic_ok

TAUNT_TARGETS = {"skarmory", "forretress", "blissey", "celebi", "jirachi", "suicune", "milotic", "claydol", "starmie", "exeggutor", "registeel"}
SPINNERS = {"claydol", "starmie", "forretress", "donphan", "hitmontop"}
PHYSICAL_WISP = {"metagross", "salamence", "snorlax", "tyranitar", "gyarados", "dugtrio", "charizard", "arcanine", "flygon", "swampert", "registeel"}
PURSUIT_FOES = {"gengar", "starmie", "celebi", "jirachi", "exeggutor", "claydol", "magneton", "espeon", "alakazam", "slowbro", "slowking",
                "metagross", "latias", "latios", "medicham"}
HEALERS = {"rest", "softboiled", "recover", "milkdrink", "moonlight", "morningsun", "synthesis", "wish"}
NO_CLICK = {"explosion", "selfdestruct", "focuspunch"}
UTILITY = {"willowisp", "toxic", "thunderwave", "spikes", "roar", "taunt", "aromatherapy", "softboiled", "protect", "rest", "sleeptalk"}
STATUS_INFLICT = {"willowisp", "toxic", "thunderwave", "glare", "stunspore", "poisonpowder", "hypnosis", "sleeppowder", "spore", "lovelykiss"}
PHAZE = {"roar", "whirlwind"}
# species that often carry a boosting move even when the usage set guessed for them does not (Dragon Dance Tyranitar, Curse Snorlax ...)
# (only in the first turns, the lead match-up where both live cases happened, and while it has shown fewer than two moves)
SETUP_SPECIES = {"tyranitar", "snorlax", "salamence", "gyarados", "suicune", "raikou", "jirachi", "celebi", "heracross"}
SPIKES_COST = {0: 0.0, 1: 1 / 8, 2: 1 / 6, 3: 1 / 4}
REST_SLEEP = 2                 # Gen 3 Rest: asleep for exactly two turns, moves again on the third
OUTCLASSED_GIVE = 0.10         # "we do almost nothing": our best hit is under this share of the foe's HP ...
OUTCLASSED_TAKE = 0.18         # ... while its best hit takes at least this much of ours


def grounded(view) -> bool:
    c = view.comb
    return "Flying" not in (c.types or ()) and to_id(c.ability or "") != "levitate"


def entry_cost(sit: Situation, view) -> float:
    """Share of max HP our own side's Spikes take from `view` on the way in."""
    return SPIKES_COST.get(min(3, max(0, sit.my_spikes)), 0.0) if grounded(view) else 0.0


def note_foe_rest(sit: Situation, st: dict) -> None:
    """Remember the turn the foe used Rest (it shows up on the next decision as foe_last_move). Forgotten when another foe comes out."""
    fid = to_id(sit.foe.comb.species)
    if to_id(getattr(sit, "foe_last_move", "") or "") == "rest" and sit.foe.status == "slp":
        st["foe_rest"] = (fid, sit.turn - 1)
    elif st.get("foe_rest") and (st["foe_rest"][0] != fid or sit.foe.status != "slp"):
        st["foe_rest"] = None


def foe_sleep_factor(sit: Situation, st: dict) -> float:
    """How much of the foe's damage to expect this turn: 0 when it is asleep from its own Rest and cannot wake this turn, about half when it is
    asleep with an unknown counter, 0.25 when frozen, 1 otherwise. Sleep Talk (shown) keeps the full threat."""
    foe = sit.foe
    if getattr(sit, "foe_loafing", False):
        return 0.0                                  # Truant: the foe does nothing this turn
    if foe.status not in ("slp", "frz"):
        return 1.0
    used = {to_id(m) for m in (sit.foe_used or ())}
    if foe.status == "slp" and "sleeptalk" in used:
        return 1.0
    if foe.status == "frz":
        return 0.25
    r = (st or {}).get("foe_rest")
    if r and r[0] == to_id(foe.comb.species) and sit.turn <= r[1] + REST_SLEEP:
        return 0.0
    return 0.5


# --------------------------------------------------------------------------- what the foe's hits really do (calibration)
# The usage-stats set is a guess. A special Swampert (Hydro Pump / Ice Beam) or a Choice Band user hits much harder than the averaged set, and
# in the replays Skarmory kept "Protecting to tick Leftovers" while losing 30-40% a turn to one. So the bot remembers, per battle, what each
# foe move actually took off each of our Pokemon, and scales that foe's moves of the same category by how much harder they hit than predicted.
OBS_MAX_MULT = 1.6             # a crit doubles damage: never let one roll scale everything more than this
# species that (nearly) always carry recovery in ADV OU, so a stalemate against them is spotted before they show it
USUAL_HEALERS = {"blissey", "chansey", "milotic", "starmie", "celebi", "slowbro", "slowking", "vaporeon", "umbreon", "skarmory", "suicune",
                 "claydol", "snorlax", "regice", "regirock", "registeel", "lanturn", "swampert", "zapdos", "jirachi", "moltres"}
HEAL_MOVES = {"rest", "softboiled", "recover", "milkdrink", "moonlight", "morningsun", "synthesis", "slackoff", "wish", "protect", "detect"}


def _cat(dex, mid: str) -> str:
    if mid.startswith("hiddenpower"):
        return "Special"
    try:
        return dex.get_move(mid)["category"]
    except KeyError:
        return ""


def _end_turn_change(sit: Situation, view) -> float:
    """What the end of the turn did to `view` besides the foe's hit: Leftovers, sand, burn / poison (roughly)."""
    d = 0.0
    if to_id(view.comb.item or "") == "leftovers":
        d += 1 / 16
    if sit.weather == "sandstorm" and not any(x in (view.comb.types or ()) for x in ("Rock", "Ground", "Steel")):
        d -= 1 / 16
    if view.status in ("brn", "psn"):
        d -= 1 / 8
    return d


def observe_hits(sit: Situation, dex, st: dict) -> None:
    """Compare our HP now with the snapshot from the previous decision: the drop on the Pokemon that faced the foe's last move is that move's
    real damage. Recorded as st['obs'][(foe, move, ours)] = largest share seen, and st['mult'][(foe, category)] = observed / predicted."""
    if st is None:
        return
    prev = st.get("snap")
    fid = to_id(sit.foe.comb.species)
    mid = to_id(sit.me.comb.species)
    fm = to_id(getattr(sit, "foe_last_move", "") or "")
    if prev and fm and prev.get("fid") == fid and prev.get("turn") == sit.turn - 1 and mid in prev.get("hp", {}):
        cat = _cat(dex, fm)
        mine = to_id(getattr(sit, "my_last_move", "") or "")
        if cat in ("Physical", "Special") and not (prev.get("mid") == mid and mine in HEAL_MOVES):
            before = prev["hp"][mid]
            dropped = before - sit.me.hp_frac + _end_turn_change(sit, sit.me)
            if dropped >= 0.05:
                obs = st.setdefault("obs", {})
                key = (fid, fm, mid)
                obs[key] = max(obs.get(key, 0.0), dropped)
                try:
                    from .brain import _dmg
                    pred, _ = _dmg(dex, sit.foe, replace(sit.me, hp_frac=before), fm, _field(sit))
                except Exception:
                    pred = 0.0
                if pred > 0.02:
                    k = min(OBS_MAX_MULT, dropped / pred)
                    mult = st.setdefault("mult", {})
                    if k > mult.get((fid, cat), 1.0):
                        mult[(fid, cat)] = k
    if prev and prev.get("fid") == fid and prev.get("turn") == sit.turn - 1 and sit.foe.hp_frac - prev.get("fhp", 1.0) >= 0.2:
        st.setdefault("healers", set()).add(fid)              # it healed itself (more than Leftovers): a wall that recovers
    snap = {to_id(b.comb.species): b.hp_frac for b in sit.bench}
    snap[mid] = sit.me.hp_frac
    st["snap"] = {"turn": sit.turn, "fid": fid, "mid": mid, "hp": snap, "fhp": sit.foe.hp_frac}


def foe_threat(sit: Situation, dex, st: Optional[dict], target) -> Tuple[float, float]:
    """(avg, max) share of `target`'s max HP the foe's best known move takes, corrected by what its hits really did this battle."""
    from .brain import _dmg
    st = st or {}
    fid, tid = to_id(sit.foe.comb.species), to_id(target.comb.species)
    mult, obs = st.get("mult", {}), st.get("obs", {})
    best = mx = 0.0
    for m in ml.known_foe_moves(sit):
        a, x = _dmg(dex, sit.foe, target, m, _field(sit))     # (the foe's stats are already calibrated: see calibrate())
        o = obs.get((fid, m, tid), 0.0)
        if o:
            a, x = max(a, o), max(x, o * 1.1)
        best, mx = max(best, a), max(mx, x)
    return best, mx


def calibrate(sit: Situation, st: Optional[dict]) -> Situation:
    """The foe's attacking stats scaled by how much harder its hits landed than predicted this battle, so every calculation (the flowchart's
    and the fallback brain's) sees the real threat."""
    mult = (st or {}).get("mult", {})
    fid = to_id(sit.foe.comb.species)
    ka, ks = mult.get((fid, "Physical"), 1.0), mult.get((fid, "Special"), 1.0)
    if ka <= 1.0 and ks <= 1.0:
        return sit
    stats = dict(sit.foe.comb.stats)
    stats["atk"] = stats.get("atk", 0) * max(1.0, ka)
    stats["spa"] = stats.get("spa", 0) * max(1.0, ks)
    return replace(sit, foe=replace(sit.foe, comb=replace(sit.foe.comb, stats=stats)))


def foe_is_physical(sit: Situation, dex) -> bool:
    """Judged by the attacks it has SHOWN when there are any (a special Swampert is special), else by its stats."""
    cats = [_cat(dex, to_id(m)) for m in (sit.foe_used or ())]
    cats = [c for c in cats if c in ("Physical", "Special")]
    if cats:
        return cats.count("Physical") > cats.count("Special")
    st = sit.foe.comb.stats
    return st.get("atk", 0) > st.get("spa", 0)


class C(T):
    """Spenser's view of the position, with Claude's wording and a few helpers for working out the best answer."""

    def __init__(self, sit: Situation, dex, st: dict):
        super().__init__(sit, dex, st)
        self.sleep_f = foe_sleep_factor(sit, st)

    def move(self, mv: str, why: str) -> Optional[Action]:
        if mv not in self.moves:
            return None
        return Action("move", self.moves[mv], 1.0, "claude: " + why)

    def go(self, prefs, why: str, careful: bool = True) -> Optional[Action]:
        prefs = [p for p in prefs if p in self.bench and entry_cost(self.sit, self.bench[p]) < self.bench[p].hp_frac]
        a = super().go(tuple(prefs), why, careful)
        if a is not None:
            return Action(a.kind, a.name, a.score, "claude: " + why)
        return None

    def foe_hit(self, target=None) -> Tuple[float, float]:
        avg, mx = foe_threat(self.sit, self.dex, self.st, target or self.me)
        return avg * self.sleep_f, mx * self.sleep_f

    def foe_physical(self) -> bool:
        return foe_is_physical(self.sit, self.dex)

    @property
    def foe_sleeping_free(self) -> bool:
        return self.sleep_f == 0.0

    def attacks(self) -> List[Tuple[float, float, str]]:
        names = [m for m in self.moves if m not in UTILITY and m not in NO_CLICK]
        return [x for x in self.my_best(tuple(names)) if x[0] > 0.0]

    def best_attack(self) -> Optional[Tuple[float, float, str]]:
        a = self.attacks()
        return a[0] if a else None

    def answers(self, exclude=()) -> List[Tuple[float, str]]:
        """Bench Pokemon ranked by how well they meet the foe: what they do back, minus what the foe's best hit and our own Spikes cost them on
        the way in, with a bonus for being faster. Anything that would be knocked out coming in (or is nearly dead) comes last; anything our
        Spikes alone would knock out is left out."""
        out = []
        for sid, b in self.bench.items():
            if sid in exclude or sid == self.mid:
                continue
            cost = entry_cost(self.sit, b)
            if cost >= b.hp_frac:
                continue
            avg, mx = self.foe_hit(b)
            give = max([a for a, _, _ in _dmg_list(self.dex, b, self.foe, self.fld)] or [0.0])
            # coming in costs a free hit, so what the foe does to it counts double
            s = 0.5 * min(1.0, give) - 1.0 * avg - cost + (0.1 if _faster(b, self.foe) else 0.0)
            left = b.hp_frac - cost
            if mx >= left * 0.95:
                s -= 0.6
            if left < 0.4:
                s -= 0.3
            if b.status in ("slp", "frz"):
                s -= 0.5
            out.append((s, sid))
        return sorted(out, reverse=True)

    def in_danger(self) -> bool:
        """The foe's best hit knocks the active Pokemon out and we do not get there first with a KO of our own."""
        avg, mx = self.foe_hit()
        best = self.best_attack()
        return mx >= self.me.hp_frac * 0.9 and not (self.faster and best and best[1] >= self.foe.hp_frac)

    def in_danger_from_status(self) -> bool:
        return False

    def stay_score(self) -> float:
        avg, mx = self.foe_hit()
        best = self.best_attack()
        s = 0.5 * min(1.0, best[0] if best else 0.0) - avg + (0.1 if self.faster else 0.0)
        if mx >= self.me.hp_frac * 0.95 and not (self.faster and best and best[1] >= self.foe.hp_frac):
            s -= 0.6
        return s

    def survivors(self) -> List[str]:
        """Bench Pokemon that come in, take the foe's best hit and our own Spikes, and are still standing (with some HP to spare)."""
        out = []
        for sid, b in self.bench.items():
            if sid == self.mid or b.status in ("slp", "frz"):
                continue
            _, mx = self.foe_hit(b)
            if b.hp_frac - entry_cost(self.sit, b) - mx >= 0.15:
                out.append(sid)
        return out

    def leave_for_better(self, why: str, margin: float = 0.3, exclude=(), only=None) -> Optional[Action]:
        """Switch to the best answer when it is clearly (by `margin`) better than staying. `only`: consider just these."""
        if not self.sit.can_switch or self.me.trapped:
            return None
        ans = self.answers(exclude)
        if only is not None:
            ans = [x for x in ans if x[1] in only]
        if not ans:
            return None
        s, sid = ans[0]
        if s >= self.stay_score() + margin:
            return self.go((sid,), f"{why} -> {sid}", careful=False)
        return None

    def hardest_hitter(self, setup_bonus: bool = False) -> Optional[Tuple[float, str]]:
        """The bench Pokemon that does the most to the foe and gets in alive (for free turns). With `setup_bonus`, a Pokemon that can boost on
        the free turn counts as hitting 1.5x as hard (it gets a free Dragon Dance / Calm Mind)."""
        best = None
        for sid, b in self.bench.items():
            cost = entry_cost(self.sit, b)
            if b.status in ("slp", "frz") or b.hp_frac - cost < 0.25:
                continue
            give = max([a for a, _, _ in _dmg_list(self.dex, b, self.foe, self.fld)] or [0.0])
            if setup_bonus and {to_id(m) for m in (b.usable_moves or b.comb.moves or [])} & {"dragondance", "calmmind", "swordsdance", "bulkup", "curse"}:
                give *= 1.5
            if best is None or give > best[0]:
                best = (give, sid)
        return best


# --------------------------------------------------------------------------- Gengar
def h_gengar(t: C) -> Optional[Action]:
    f, foe = t.fid, t.foe
    # Taunt is for the foes whose plan is Spikes or healing; keep it on them for as long as they stay out.
    if t.can("taunt") and not t.taunted_foe() and (f in ("skarmory", "forretress", "blissey", "celebi") or t.revealed & HEALERS):
        t.st.update(taunt_turn=t.turn, taunt_foe=t.fid)
        return t.move("taunt", f"Taunt {f}: no hazards / healing")
    # Will-O-Wisp the physical attacker once (never a Fire type, Guts, a statused foe, or one that showed Rest), unless Gengar can KO it now.
    best = t.best_attack()
    can_ko = bool(best) and best[1] >= foe.hp_frac
    if t.can("willowisp") and not foe.status and wisp_ok(t) and t.foe_physical() and f not in TAUNT_TARGETS and not can_ko:
        return t.move("willowisp", f"burn {f}")
    # The replays: Gengar stayed on a Taunted Blissey, burned it (a special attacker) and traded 10% Thunderbolts for 22% Ice Beams.
    # Once its own job here is done, it hands the foe to whoever hits it hardest.
    give = best[0] if best else 0.0
    if give < 0.25:
        a = t.leave_for_better(f"Gengar's job vs {f} is done, it only chips", margin=0.0)
        if a:
            return a
    return None


# --------------------------------------------------------------------------- Skarmory
def h_skarmory(t: C) -> Optional[Action]:
    me, foe, f, sit = t.me, t.foe, t.fid, t.sit
    avg_in, mx_in = t.foe_hit()
    if t.foe_boosted and t.can("roar") and sit.foe_bench_alive > 0:
        return t.move("roar", "Roar the boosts away")
    spinner = f in SPINNERS or "rapidspin" in t.revealed
    if sit.foe_spikes == 0 and t.can("spikes") and sit.foe_bench_alive > 0 and mx_in < me.hp_frac * 0.9:
        return t.move("spikes", "#1 job: Spikes")
    if 1 <= sit.foe_spikes < 3 and t.can("spikes") and me.hp_frac >= 0.55 and mx_in < 0.3 and sit.foe_bench_alive > 1 and not spinner:
        return t.move("spikes", f"layer {sit.foe_spikes + 1}: safe")
    # The job is done (3 layers, or nothing left to hurt) or it is being worn down: leave to the answer.
    if (sit.foe_spikes >= 3 or sit.foe_bench_alive == 0 or me.hp_frac < 0.4) and avg_in >= 0.15:
        a = t.leave_for_better(f"Skarmory has done its job / is worn down vs {f}", margin=0.0)
        if a:
            return a
    foe_stacking = t.foe_boosted or ("spikes" in t.known and sit.my_spikes < 3) or bool(t.known & ml.SETUP_MOVES)
    if t.can("toxic") and toxic_ok(t) and avg_in < 0.15 and (f in TAUNT_TARGETS or foe.hp_frac >= 0.9 or sit.foe_bench_alive == 0):
        return t.move("toxic", f"Toxic {f}")
    if protect_ok(t) and not foe_stacking and (foe.status in ("psn", "tox", "brn") or me.hp_frac < 0.999) and avg_in < 0.3:
        return t.move("protect", "Protect: let Leftovers / the poison tick")
    if t.can("roar") and sit.foe_bench_alive > 0 and sit.foe_spikes >= 2 and avg_in < 0.3 and sit.foe.status not in ("slp",):
        return t.move("roar", "Roar into the Spikes")
    # Drill Peck: the replays' three ties were a Skarmory with no attack left alone against a resting Claydol.
    # (Drill Peck: when the foe has nothing left to Roar in, or a walled foe Skarmory beats; a foe beating Skarmory gets the answer instead.)
    peck = t.my_best(("drillpeck",))
    if peck and peck[0][0] > 0.0:
        if sit.foe_bench_alive == 0 or (peck[0][0] >= 0.2 and avg_in < 0.2) or peck[0][1] >= foe.hp_frac:
            return t.move("drillpeck", f"Drill Peck {f}")
    return None


# --------------------------------------------------------------------------- Blissey
def h_blissey(t: C) -> Optional[Action]:
    me, foe, f, sit = t.me, t.foe, t.fid, t.sit
    avg_in, mx_in = t.foe_hit()
    if me.status == "tox":
        t.st["tox_turns"] = t.st.get("tox_turns", 0) + 1
        if t.st["tox_turns"] >= 2:
            a = t.leave_for_better("badly poisoned: switch (Natural Cure)", margin=-1.0)
            if a:
                return a
        # the replays: a Toxiced Blissey Soft-Boiled at 10-30% five turns running and died to the poison. Low and poisoned: anyone who lives.
        if t.st["tox_turns"] >= 3 and me.hp_frac < 0.5:
            safe = t.survivors()
            if safe:
                a = t.leave_for_better("badly poisoned and low: out now (Natural Cure)", margin=-9.0, only=safe)
                if a:
                    return a
    else:
        t.st["tox_turns"] = 0
    if t.can("aromatherapy") and any(b.status for b in t.bench.values()):
        return t.move("aromatherapy", "a teammate has a status")
    if me.hp_frac <= 0.55 and t.can("softboiled") and avg_in < 0.5:
        return t.move("softboiled", f"HP {me.hp_frac:.0%}: Soft-Boiled")
    # Paralyse the faster, healthy attacker once (not Ground, not already statused, not a foe that may have Guts).
    if (t.can("thunderwave") and not foe.status and not foe.substitute and not t.foe_may_have_guts() and "Ground" not in foe.comb.types
            and "Electric" not in foe.comb.types and f != "blissey" and not t.faster and foe.hp_frac > 0.5 and avg_in < 0.35):
        return t.move("thunderwave", f"paralyse {f}")
    st = t.best_attack()
    if "Ghost" in foe.comb.types and not st:
        a = t.leave_for_better("Seismic Toss does nothing to a Ghost", margin=0.0)
        if a:
            return a
    return None


# --------------------------------------------------------------------------- Tyranitar
def h_tyranitar(t: C) -> Optional[Action]:
    me, foe, f, sit = t.me, t.foe, t.fid, t.sit
    avg_in, mx_in = t.foe_hit()
    if (t.foe_last and ml_is_fighting(t.foe_last)) and sit.can_switch:
        a = t.leave_for_better(f"{f} used a Fighting move: Tyranitar's weakness", margin=0.0)
        if a:
            return a
    pur = t.my_best(("pursuit",))
    if pur:
        p_avg, p_max, _ = pur[0]
        others = [x for x in t.attacks() if x[2] != "pursuit"]
        best_avg = others[0][0] if others else 0.0
        # Pursuit pays when it finishes the foe anyway, or when the foe has a reason to run (a Ghost / Psychic that cannot hurt Tyranitar),
        # where its doubled power beats our best hit. A foe that is hitting us hard (Claydol's Earthquake in the replays) stays and takes a 40.
        ko_now = p_max >= foe.hp_frac and (t.faster or avg_in < me.hp_frac)
        will_flee = (f in PURSUIT_FOES or "Ghost" in foe.comb.types or "Psychic" in foe.comb.types) and avg_in < 0.2 and not t.foe_sleeping_free
        if (ko_now and p_avg >= best_avg * 0.5) or (will_flee and 2 * p_avg >= best_avg):
            return t.move("pursuit", f"Pursuit on {f}" + (" (finishes it)" if ko_now else " (it will want to leave)"))
    return None


def ml_is_fighting(move_id: str) -> bool:
    return to_id(move_id) in spenser.FIGHTING


# --------------------------------------------------------------------------- Swampert / Zapdos: Rest, everything else is the ordinary brain's
def _rester(t: C) -> Optional[Action]:
    me = t.me
    avg_in, mx_in = t.foe_hit()
    if me.hp_frac <= 0.45 and t.can("rest") and me.status != "slp" and mx_in < me.hp_frac + 0.5 and avg_in < 0.45:
        return t.move("rest", f"HP {me.hp_frac:.0%}: Rest")
    return None


h_swampert = h_zapdos = _rester


HANDLERS = {"gengar": h_gengar, "skarmory": h_skarmory, "blissey": h_blissey, "tyranitar": h_tyranitar, "swampert": h_swampert, "zapdos": h_zapdos}


# --------------------------------------------------------------------------- free turns
def free_turns_left(t: C) -> int:
    """Turns (this one included) the foe stays asleep from its own Rest: Rest on turn R -> it cannot move on R+1 and R+2."""
    r = t.st.get("foe_rest")
    if not r or r[0] != t.fid:
        return 0
    return max(0, r[1] + REST_SLEEP - t.turn + 1)


def free_turn(t: C) -> Optional[Action]:
    """The foe is asleep from its Rest and will not move this turn: Spikes if they still pay, otherwise the best hit, otherwise bring in the
    Pokemon that hits it hardest (it comes in for free). Rest-sleep Claydol was 'run from' 100+ times in the replays."""
    sit = t.sit
    left = free_turns_left(t)
    # a sleeper is the safest moment to set up: one free boost per free turn (only up to +2, then hit)
    for bm in ("dragondance", "calmmind", "swordsdance", "bulkup", "curse"):
        if t.can(bm) and max((t.me.boosts or {}).get(k, 0) for k in ("atk", "spa")) < 2:
            return t.move(bm, f"{t.fid} is asleep: free {bm}")
    if t.can("spikes") and sit.foe_spikes < 3 and sit.foe_bench_alive > 0:
        return t.move("spikes", f"{t.fid} is asleep: free Spikes layer")
    best = t.best_attack()
    mine = best[0] if best else 0.0
    # two or more free turns left: someone who hits much harder (or sets up) can come in and still act for free
    if left >= 2 and sit.can_switch and not t.me.trapped and sit.switch_streak == 0:
        h = t.hardest_hitter(setup_bonus=True)
        if h and h[0] >= max(0.2, 1.5 * mine, mine + 0.15):
            a = t.go((h[1],), f"{t.fid} is asleep ({left} free turns): {h[1]} comes in for free", careful=False)
            if a:
                return a
    if best and best[0] >= 0.08:
        return t.move(best[2], f"{t.fid} is asleep: free hit")
    if sit.can_switch and not t.me.trapped and sit.switch_streak == 0:
        h = t.hardest_hitter()
        if h and h[0] >= max(0.15, (best[0] if best else 0.0) + 0.1):
            a = t.go((h[1],), f"{t.fid} is asleep: bring in the hardest hitter", careful=False)
            if a:
                return a
    if best:
        return t.move(best[2], f"{t.fid} is asleep: hit it")
    return None


# --------------------------------------------------------------------------- the entry points
def _no_rule(t: C) -> Optional[Action]:
    return None


def _rester_or_none(t: C) -> Optional[Action]:
    """Default handler for a Pokemon without its own rules: Rest when low (if it has Rest), otherwise the shared rules / brain decide."""
    return _rester(t) if t.can("rest") else None


def decide_script(sit: Situation, dex, persona, rng, mem, handlers=None) -> Optional[Action]:
    """The flowchart's turn. `handlers` = {species id: handler}; another bot (Spenser) can run the same engine with its own handlers.
    A species with no handler still gets every shared rule (sleep turns, switch-in costs, danger, wall breaking ...)."""
    st = spenser.state(mem)
    act = _script(sit, dex, persona, rng, mem, handlers if handlers is not None else HANDLERS)
    if act is not None and (act.kind == "switch" or to_id(act.name) in ("protect", "detect")):
        st["passive_run"] = st.get("passive_run", 0) + 1
    elif act is not None:
        st["passive_run"] = 0
    run = max(st.get("sw_run", 0), getattr(sit, "switch_streak", 0) or 0)
    if act is not None and act.kind == "switch":
        if run and rng.random() >= SWITCH_DECAY ** run:                # graded anti-loop
            st["sw_run"] = 0
            return None
        st["sw_run"] = run + 1
    else:
        st["sw_run"] = 0
    return act


def _script(sit: Situation, dex, persona, rng, mem, handlers=None) -> Optional[Action]:
    handlers = HANDLERS if handlers is None else handlers
    st = spenser.state(mem)
    note_foe_rest(sit, st)
    observe_hits(sit, dex, st)
    sit = calibrate(sit, st)
    if persona.follow < 1.0 and rng is not None and rng.random() > persona.follow:
        return None
    t = C(sit, dex, st)
    if not t.me.usable_moves:
        return None
    # 1. behind after a passive streak
    if st.get("passive_run", 0) >= 3 and sit.me.status not in ("slp", "frz") and not t.in_danger():
        mine, theirs = spenser.hp_lost(sit)
        if mine > theirs:
            a = spenser.press(t)
            if a is not None and not (a.kind == "move" and to_id(a.name) in STATUS_INFLICT and sit.foe.status):
                return Action(a.kind, a.name, a.score, a.why.replace("spenser:", "claude:"))
    # 2. frozen / sleeping teammate: Blissey cures (our own Rest sleep with Sleep Talk on hand is just slept through)
    frozen_mate = any(b.status in ("frz", "slp") for b in t.bench.values())
    if t.mid == "blissey" and frozen_mate and t.can("aromatherapy") and sit.me.status not in ("frz", "slp"):
        return t.move("aromatherapy", "a teammate is frozen or asleep: Aromatherapy first")
    # Blissey only comes in when it survives the hit it takes coming in (the replays: an 85% Blissey sent into Focus Punch Tyranitar to "cure" a
    # Swampert that was only resting), and our own Rest sleep (two turns, then it wakes by itself) is not worth a cure.
    bl = t.bench.get("blissey")
    blissey_ok = bl is not None and bl.status not in ("frz", "slp") and "blissey" in t.survivors() and bl.hp_frac - entry_cost(sit, bl) > 0.3
    own_rest = bool(getattr(mem, "rest_info", None)) and mem.rest_info[0] == t.mid
    me_cure = sit.me.status == "frz" or (sit.me.status == "slp" and not t.can("sleeptalk") and not own_rest)
    if (frozen_mate or me_cure) and t.mid != "blissey" and blissey_ok and sit.can_switch and sit.switch_streak < 2:
        a = t.go(("blissey",), "a frozen / sleeping Pokemon: Blissey cures", careful=False)
        if a:
            return a
    if sit.me.status in ("slp", "frz"):
        return None
    if st.get("foe") != t.fid:
        st.update(foe=t.fid, taunt_turn=-9, taunt_foe="", tox_turns=0)
    # 3. the foe cannot move this turn
    if t.foe_sleeping_free:
        a = free_turn(t)
        if a is not None:
            return a
    # 4. anti-loop
    if sit.switch_streak >= 3:
        return None
    # 5. stalemate guard
    hist = st.setdefault("hist", [])
    if hist and (hist[-1][0], hist[-1][1]) != (t.mid, t.fid):
        del hist[:]
    hist.append((t.mid, t.fid, t.foe.hp_frac))
    if len(hist) > 10:
        del hist[0]
    if len(hist) >= 10 and t.foe.hp_frac >= hist[0][2] - 0.05 and sit.turn > 10:
        del hist[:]
        return None
    # 6. about to be knocked out: the best answer comes in (Protect first when that is the Pokemon's own habit, see below) - but only an answer
    #    that survives the hit it takes coming in. Otherwise every switch just feeds the foe another free hit (in the simulator one Swampert
    #    walked through the team while Tyranitar and Blissey swapped in and out); then we stay and hit.
    if t.in_danger() and t.last != "protect":
        safe = t.survivors()
        if safe:
            a = t.leave_for_better("about to be knocked out", margin=-9.0, only=safe)
            if a:
                return _protect_first(t, a)
    act = handlers.get(t.mid, _rester_or_none)(t)
    if act is None:
        # 8. outclassed: we barely scratch it and it hurts us; or someone on the bench is clearly better here
        best = t.best_attack()
        give = best[0] if best else 0.0
        avg_in, _ = t.foe_hit()
        if give < OUTCLASSED_GIVE and avg_in >= OUTCLASSED_TAKE and t.survivors():
            act = t.leave_for_better("outclassed: we barely scratch it", margin=0.0, only=t.survivors())
        healthy = [sid for sid in t.survivors() if t.bench[sid].hp_frac - entry_cost(sit, t.bench[sid]) >= 0.5]
        if act is None and sit.switch_streak == 0 and not t.foe_sleeping_free and healthy:
            act = wall_breaker(t, give, healthy)
        if act is None and sit.switch_streak == 0 and not t.foe_sleeping_free and healthy:
            # losing the exchange badly (it takes 30%+ a turn and twice what we deal): a smaller edge is enough to go
            losing = avg_in >= 0.3 and avg_in >= 2 * give
            act = t.leave_for_better("someone else is clearly better here" + (" (losing the exchange)" if losing else ""),
                                     margin=0.15 if losing else 0.35, only=healthy)
    if act is None or act.kind != "switch":
        return act
    return _protect_first(t, act)


def wall_breaker(t: C, give: float, healthy) -> Optional[Action]:
    """No progress against a foe that heals: in the replays our Blissey spent 23 turns trading 15% Seismic Tosses with a Soft-Boiling Blissey
    while Tyranitar (a 2HKO) sat on the bench. When the foe has shown healing (or Leftovers-walls us: our best hit is under 20%), the healthy
    teammate that hits it at least twice as hard and for 30%+ comes in."""
    heals = (bool(t.revealed & (HEALERS | {"slackoff", "rest"})) or t.fid in t.st.get("healers", set())
             or t.fid in USUAL_HEALERS)
    if give >= 0.2 or not (heals or give < 0.1):
        return None
    best = None
    for sid in healthy:
        b = t.bench[sid]
        g = max([a for a, _, _ in _dmg_list(t.dex, b, t.foe, t.fld)] or [0.0])
        if g >= max(0.3, 2 * give) and (best is None or g > best[0]):
            best = (g, sid)
    if best is None:
        return None
    return t.go((best[1],), f"no progress vs {t.fid} ({give:.0%} a turn into its healing): {best[1]} hits it for {best[0]:.0%}", careful=False)


def _protect_first(t: C, act: Action) -> Action:
    """A Pokemon with Protect that is about to leave scouts the foe's move first (unless the foe is stacking boosts, or Protect already failed)."""
    # not against a foe that can boost: the scouting Protect hands it a free Dragon Dance / Curse (live: Lanturn Protected, Tyranitar danced
    # twice and swept six; Lanturn Protected and Snorlax Cursed)
    setup = bool((t.known | {to_id(m) for m in (t.foe.comb.moves or ())}) & ml.SETUP_MOVES) or (t.fid in SETUP_SPECIES and len(t.revealed) < 2 and t.turn <= 3)
    if (t.can("protect") and t.last != "protect" and not t.foe_boosted and not setup and t.me.status not in ("slp", "frz")
            and not t.in_danger_from_status()):
        return t.move("protect", "about to switch, foe not boosted: Protect first")
    return act


def forced_switch(sit: Situation, dex, persona, rng, mem=None) -> Optional[str]:
    """After a faint: the best answer to what is out (our own Spikes on the way in counted)."""
    st = spenser.state(mem)
    t = C(calibrate(sit, st), dex, st)
    ans = [sid for s, sid in t.answers()]
    if not ans:
        return None
    return t.bench[ans[0]].comb.species


# --------------------------------------------------------------------------- the fallback (ordinary brain) under the flowchart's "never" rules
def sanitize(sit: Situation, dex, mem=None) -> Situation:
    """What the ordinary brain may NOT do when it plays a turn for Claude (every one of these was seen in the replays):
      - Roar / Whirlwind with nothing to drag in (235 failed Roars), Spikes at three layers or with no foe left to hurt;
      - a status move into a foe that already has one, is behind a Substitute or is immune; Will-O-Wisp on a special attacker;
      - Protect right after Protect;
      - a switch to a Pokemon our own Spikes (or Spikes plus the foe's best hit) would knock out on the way in;
      - any switch while the foe sleeps through its Rest, unless the active Pokemon does nothing to it.
    Moves are only taken away while at least one move is left."""
    st = spenser.state(mem)
    sit = calibrate(sit, st)
    foe = sit.foe
    drop = set()
    if sit.foe_bench_alive <= 0:
        drop |= PHAZE
    if sit.foe_spikes >= 3 or sit.foe_bench_alive <= 0:
        drop.add("spikes")
    ftypes = foe.comb.types or ()
    if foe.status or foe.substitute:
        drop |= STATUS_INFLICT
    if "Steel" in ftypes or "Poison" in ftypes:
        drop |= {"toxic", "poisonpowder"}
    if "Fire" in ftypes or not foe_is_physical(sit, dex):
        drop.add("willowisp")
    if "Ground" in ftypes or "Electric" in ftypes:
        drop.add("thunderwave")
    drop |= spenser.ability_blocks(foe)
    # Protect against a boosted foe that takes no residual damage only gives it time (live: Skarmory Protect / Toxic while Snorlax Cursed)
    if any(v > 0 for k, v in (foe.boosts or {}).items() if k in ("atk", "def", "spa", "spd", "spe")) and foe.status not in ("psn", "tox", "brn"):
        drop |= {"protect", "detect"}
    if to_id(getattr(sit, "my_last_move", "") or "") in ("protect", "detect"):
        drop |= {"protect", "detect"}
    if foe.status in ("slp", "frz"):
        drop |= {"protect", "detect"}
    keep = [m for m in sit.me.usable_moves if to_id(m) not in drop]
    if keep and len(keep) != len(sit.me.usable_moves):
        sit = replace(sit, me=replace(sit.me, usable_moves=keep))
    # switch-ins that die on the way in
    f = foe_sleep_factor(sit, st)
    ok = []
    for b in sit.bench:
        cost = entry_cost(sit, b)
        hit = foe_threat(sit, dex, st, b)[0] * f
        if cost >= b.hp_frac or cost + hit >= b.hp_frac * 0.95:
            continue
        ok.append(b)
    if len(ok) != len(sit.bench):
        sit = replace(sit, bench=ok, can_switch=sit.can_switch and bool(ok))
    if f == 0.0 and sit.can_switch:
        mine = max([a for a, _, _ in _dmg_list(dex, sit.me, foe, _field(sit))] or [0.0])
        if mine >= 0.05:
            sit = replace(sit, can_switch=False)
    return sit


def last_resort(sit: Situation, dex) -> Optional[Action]:
    """The brain scored nothing (every move would fail or does nothing): never hand the turn to a random order. Hit if anything hits, else the
    first move that cannot simply fail, else whatever is left."""
    moves = list(sit.me.usable_moves or [])
    if not moves:
        return None
    best = None
    for a, mx, m in _dmg_list(dex, sit.me, sit.foe, _field(sit)):
        if best is None or a > best[0]:
            best = (a, m)
    if best and best[0] > 0:
        return Action("move", best[1], 0.0, "claude: nothing else does anything: hit")
    useless = PHAZE if sit.foe_bench_alive <= 0 else set()
    if sit.foe.status:
        useless = useless | STATUS_INFLICT
    for m in moves:
        if to_id(m) not in useless and to_id(m) not in ("spikes", "protect", "detect"):
            return Action("move", m, 0.0, "claude: last resort")
    return Action("move", moves[0], 0.0, "claude: last resort")
