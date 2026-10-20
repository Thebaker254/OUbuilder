"""BotOfficerJohnny: the Breloom / Arcanine spikes-offense team, played the way its builder describes it and the way ABR (as "hagata")
played it in five replays. The replay choices are the rules; the forum write-up fills in the reasons.

Rules, by Pokemon (the number in brackets is where it came from: R = seen in the replays, W = the write-up):
  Arcanine    lead. Turn 1 Thief on anything that holds an item (R,W); Extreme Speed to finish a weak foe or beat Dugtrio (R,W);
              Hidden Power Ice on Salamence / Flygon / Zapdos-type foes (W); Intimidate-switch into physical attackers (W).
  Breloom     pivots on Water / Ground / Rock moves (W). Substitute first, then Spore, then Focus Punch behind the Substitute (R,W);
              Mach Punch to finish a weak foe and against Dragon Dance Tyranitar / Dugtrio (R,W).
  Registeel   Thunder Wave, Seismic Toss, and Explosion when it is low or the foe is a boosted threat (R,W); Hidden Power Grass on Swampert.
  Tyranitar   Pursuit on a foe that is about to leave (R,W); Ice Beam on Dugtrio / Salamence / Flygon / Zapdos; Thunderbolt on Skarmory /
              Milotic / Suicune; Hidden Power Grass on Swampert (W).
  Flygon      pivots on Electric / Ground moves (W); Dragon Dance when safe, then Earthquake, which breaks Blissey and the waters (W).
  Forretress  Spikes while the foe has bench left, Rapid Spin as soon as our side has Spikes, Explosion when low or when it is the best trade (R,W).
Anything the rules do not cover goes to the ordinary brain."""
from __future__ import annotations

from typing import Optional, Tuple

from .brain import Action, _foe_best_hit
from .dex import effectiveness
from .ids import to_id
from . import spenser
from .spenser import T, protect_ok, SWITCH_DECAY

NO_PURSUIT = ("Dark", "Ghost")
PIVOT_TYPES = {"Water": ("breloom", "registeel", "tyranitar"), "Ground": ("breloom", "flygon"), "Rock": ("breloom", "registeel")}
SWITCHERS = {"gengar", "starmie", "celebi", "alakazam", "espeon", "jirachi", "claydol", "cloyster", "zapdos", "snorlax", "blissey", "skarmory"}
TWAVE_SKIP = ("Ground", "Electric")
HEAL_MOVES = {"recover", "softboiled", "rest", "moonlight", "synthesis", "morningsun", "milkdrink", "slackoff"}

# foe species -> (who fights it, who comes in), after the write-up and the replays
PLANS = {
    "salamence": ((), ("arcanine", "registeel", "tyranitar")),
    "metagross": ((), ("arcanine", "flygon", "dugtrio", "breloom")),
    "swampert": ((), ("registeel", "tyranitar", "breloom")),
    "tyranitar": (("breloom",), ("breloom", "arcanine", "registeel")),
    "dugtrio": (("arcanine",), ("arcanine", "breloom", "tyranitar")),
    "gengar": (("tyranitar",), ("tyranitar", "registeel", "arcanine")),
    "skarmory": (("tyranitar",), ("tyranitar", "arcanine", "registeel", "charizard")),
    "zapdos": (("tyranitar",), ("flygon", "tyranitar", "arcanine", "registeel")),
    "raikou": ((), ("flygon", "registeel", "tyranitar")),
    "suicune": ((), ("registeel", "forretress", "breloom")),       # Ice Beam / Surf: steel resists both (Breloom only if go() allows it)
    "milotic": ((), ("registeel", "forretress", "breloom")),
    "blissey": (("flygon",), ("flygon", "breloom", "arcanine")),
    "snorlax": ((), ("registeel", "arcanine", "forretress")),
    "starmie": ((), ("tyranitar", "breloom", "flygon")),
    "celebi": ((), ("flygon", "tyranitar", "arcanine")),
    "forretress": ((), ("arcanine", "flygon", "charizard")),
    "gyarados": ((), ("registeel", "tyranitar", "breloom")),
    "heracross": ((), ("flygon", "tyranitar", "registeel")),
    "jirachi": ((), ("arcanine", "flygon", "registeel")),
    "cloyster": ((), ("breloom", "tyranitar", "registeel")),
}


def state(mem) -> dict:
    if mem is None:
        return {"thief": set(), "dd": 0, "sw_run": 0, "last_turn": -1, "pursuit": 0, "foe": ""}
    st = getattr(mem, "johnny", None)
    if st is None:
        st = {"foe": "", "thief": set(), "dd": 0, "sw_run": 0, "last_turn": -1, "pursuit": 0}
        try:
            mem.johnny = st
        except Exception:
            pass
    return st


class J(T):
    def move(self, mv: str, why: str) -> Optional[Action]:
        a = super().move(mv, why)
        return Action(a.kind, a.name, a.score, "johnny: " + why) if a else None

    def breloom_risky(self) -> bool:
        """Breloom is 4x weak to Ice and 2x to Fire / Flying / Poison / Psychic: not into a foe that has shown one or can carry Ice."""
        shown = set()
        for m in self.revealed:
            try:
                shown.add(self.dex.get_move(m)["type"])
            except KeyError:
                pass
        return bool(shown & {"Ice", "Fire", "Flying", "Poison", "Psychic"}) or self.fid in spenser.ICE_CAPABLE or self.ftype("Flying", "Fire", "Ghost", "Psychic", "Poison")

    def go(self, prefs, why: str, careful: bool = True) -> Optional[Action]:
        ok = []
        for p in prefs:
            b = self.bench.get(p)
            if b is None or p == self.mid:
                continue
            if p == "breloom" and self.breloom_risky():
                continue
            if b.hp_frac < 0.25 and p not in ("registeel", "forretress"):
                continue                                        # not a Pokemon on its last legs, just to eat a hit
            if self.revealed and seen_hit(self, b)[1] >= b.hp_frac * 0.8:
                continue                                        # the foe has already shown a move that would take it out
            ok.append(p)
        if not ok:
            return None
        a = super().go(tuple(ok), why, careful)
        return Action(a.kind, a.name, a.score, "johnny: " + why) if a else None

    def pick(self, names):
        """Highest-damage of the named moves we have (name, share of foe max HP) or None."""
        r = self.my_best([n for n in names if n in self.moves])
        return (r[0][2], r[0][1]) if r else None

    def ftype(self, *ts) -> bool:
        return any(x in self.foe.comb.types for x in ts)

    def hp_move(self, typ: str) -> Optional[str]:
        for m in self.moves:
            if m == "hiddenpower" + typ.lower():
                return m
        return None

    def best_of_all(self, why: str, skip=()) -> Optional[Action]:
        ranked = self.my_best([m for m in self.moves if m not in skip and self._dmg_move(m)])
        return self.move(ranked[0][2], why) if ranked else None

    def _dmg_move(self, m: str) -> bool:
        try:
            return self.dex.get_move(m).get("category") != "Status" and m not in ("explosion", "selfdestruct", "focuspunch")
        except KeyError:
            return False


def kill_now(t: J, names) -> Optional[str]:
    """A named move that surely (max roll) KOs the foe this turn."""
    for avg, mx, n in t.my_best([n for n in names if n in t.moves]):
        if avg >= t.foe.hp_frac:
            return n
    return None


def foe_scarier(t: J) -> bool:
    return t.foe_boosted or t.fid in ("salamence", "metagross", "tyranitar", "dugtrio")


# --------------------------------------------------------------------------- the six handlers

def h_arcanine(t: J) -> Optional[Action]:
    f, st = t.foe, t.st
    if t.turn == 1 and "thief" not in t.last and t.can("thief") and not f.status == "slp" and t.fid not in st["thief"]:
        st["thief"].add(t.fid)
        return t.move("thief", "turn 1: Thief")
    ko = kill_now(t, ("extremespeed",))
    if ko and (t.fid == "dugtrio" or not t.faster or f.hp_frac <= 0.4):
        return t.move(ko, "Extreme Speed finishes it")
    if t.fid == "dugtrio":
        return t.move("extremespeed", "Dugtrio: Extreme Speed") if t.can("extremespeed") else None
    ice = t.hp_move("Ice")
    if ice and t.fid in ("salamence", "flygon", "zapdos", "gliscor", "altaria", "kingdra", "dragonite", "breloom"):
        return t.move(ice, f"Hidden Power Ice on {t.fid}")
    # thieve a foe that still holds an item (Leftovers), once, if it is healthy enough to matter and we are not in danger
    if (t.can("thief") and t.fid not in st["thief"] and f.hp_frac > 0.5 and t.foe_hit()[1] < t.me.hp_frac * 0.5
            and not t.foe_boosted):
        st["thief"].add(t.fid)
        return t.move("thief", "Thief")
    fire = t.pick(("flamethrower", "flareblitz", "fireblast", "overheat"))
    if fire and effectiveness("Fire", f.comb.types) >= 1.0:
        return t.move(fire[0], "Fire attack")
    return t.best_of_all("Arcanine: best attack")


def h_breloom(t: J) -> Optional[Action]:
    me, f, st = t.me, t.foe, t.st
    sub = me.substitute
    asleep = f.status == "slp"
    ko = kill_now(t, ("machpunch",))
    if ko and f.hp_frac <= 0.35:
        return t.move(ko, "Mach Punch finishes it")
    if t.fid in ("dugtrio", "tyranitar") and t.can("machpunch") and (t.foe_boosted or t.fid == "dugtrio" or f.hp_frac < 0.5):
        return t.move("machpunch", f"Mach Punch on {t.fid}")
    ghost = t.ftype("Ghost")
    fight_ok = not ghost and not t.ftype("Flying") or asleep
    if asleep and t.can("focuspunch") and (sub or me.hp_frac >= 0.6) and not ghost:
        return t.move("focuspunch", "foe asleep: Focus Punch")
    if asleep and t.can("machpunch") and not ghost and not sub:
        return t.move("machpunch", "foe asleep, no Substitute: Mach Punch")
    # Substitute only on a turn we can afford it: the foe cannot take half our HP, we are not already worn down, and not twice in a row
    afford = seen_hit(t)[1] < 0.35 and (t.foe_hit()[1] < 0.5 or f.status or not t.faster is False)
    if (not asleep and not sub and t.can("substitute") and me.hp_frac > 0.6 and not f.substitute and t.last != "substitute"
            and afford and (f.status or t.last in ("", "spore") or t.sit.switch_streak or t.turn <= 2 or not t.can("spore"))):
        return t.move("substitute", "Substitute first (a switch-in or a free turn)")
    clause = any(x.status == "slp" and x.hp_frac > 0 for x in [f] + list(t.sit.foe_bench or ()))     # Sleep Clause: only one foe asleep
    prot = t.foe_last in ("protect", "detect")
    if prot and not sub and t.can("substitute") and me.hp_frac > 0.5 and t.last != "substitute":
        return t.move("substitute", "foe is Protecting: free Substitute")
    can_spore = (t.can("spore") and not f.status and not t.ftype("Grass") and not f.substitute and not clause and not prot
                 and not t.foe_may_have_guts())
    if can_spore:
        return t.move("spore", "Spore")
    if sub and t.can("focuspunch") and f.status and not ghost and f.status != "slp":
        return t.move("focuspunch", "behind a Substitute: Focus Punch")
    if sub and t.can("focuspunch") and not ghost and not prot:
        return t.move("focuspunch", "behind a Substitute: Focus Punch")
    if t.can("machpunch") and not ghost:
        return t.move("machpunch", "Mach Punch")
    return t.best_of_all("Breloom: best attack", skip=("focuspunch",))


def h_registeel(t: J) -> Optional[Action]:
    me, f = t.me, t.foe
    boom = t.can("explosion") and not t.ftype("Ghost")
    if boom:
        _, mxd = t.dmg(me, f, t.moves["explosion"])
        if mxd >= f.hp_frac * 0.9 and (me.hp_frac < 0.45 or t.foe_boosted or f.status == "par"):
            return t.move("explosion", "Explosion: KO / big chip while it is a good trade")
        if me.hp_frac < 0.3 and f.hp_frac > 0.4:
            return t.move("explosion", "Explosion before it falls")
    grass = t.hp_move("Grass")
    if grass and (t.fid in ("swampert", "gengar", "suicune", "milotic", "quagsire") or kill_now(t, (grass,))):
        return t.move(grass, "Hidden Power Grass")
    if (t.can("thunderwave") and not f.status and not t.ftype(*TWAVE_SKIP) and not f.substitute and t.fid != "blissey"):
        return t.move("thunderwave", "Thunder Wave")
    if t.can("seismictoss") and not t.ftype("Ghost"):
        return t.move("seismictoss", "Seismic Toss")
    return t.best_of_all("Registeel: best attack")


def h_tyranitar(t: J) -> Optional[Action]:
    me, f, st = t.me, t.foe, t.st
    pur_ok = t.can("pursuit") and not t.ftype(*NO_PURSUIT)
    if pur_ok:
        _, mxp = t.dmg(me, f, t.moves["pursuit"])
        # about to leave: it cannot hurt us much and we can hurt it, or it is a known pivot / its type is bad against ours
        leaving = (t.fid in SWITCHERS or t.ftype("Ghost", "Psychic")) and t.foe_hit()[1] < me.hp_frac * 0.7
        if mxp >= f.hp_frac:
            return t.move("pursuit", "Pursuit KOs")
        if leaving and t.sit.foe_bench_alive > 1 and (t.fid == "gengar" or st["pursuit"] % 2 == 0):
            st["pursuit"] += 1
            return t.move("pursuit", "Pursuit on a foe that wants out")
    table = (("dugtrio", "icebeam"), ("salamence", "icebeam"), ("flygon", "icebeam"), ("zapdos", "icebeam"), ("gliscor", "icebeam"),
             ("skarmory", "thunderbolt"), ("milotic", "thunderbolt"), ("suicune", "thunderbolt"), ("gyarados", "thunderbolt"),
             ("swampert", "hiddenpowergrass"), ("quagsire", "hiddenpowergrass"), ("blissey", "icebeam"), ("snorlax", "icebeam"))
    for sp, mv in table:
        if t.fid == sp and t.can(mv):
            return t.move(mv, f"{mv} on {sp}")
    return t.best_of_all("Tyranitar: best attack")


def h_flygon(t: J) -> Optional[Action]:
    me, f, st = t.me, t.foe, t.st
    boost = (me.boosts or {}).get("atk", 0)
    avg_in, mx_in = t.foe_hit()
    eq = t.my_best(("earthquake",))
    if eq and t.faster and eq[0][1] >= f.hp_frac and not t.ftype("Flying"):
        return t.move("earthquake", "Earthquake KOs")
    safe = mx_in < me.hp_frac * 0.4 and not t.foe_boosted
    if t.can("dragondance") and boost < 1 and safe and f.hp_frac > 0.3:
        return t.move("dragondance", "Dragon Dance: nothing here threatens it")
    if t.fid in ("skarmory", "forretress", "metagross", "celebi") and t.can("fireblast"):
        return t.move("fireblast", "Fire Blast: neutral hit on a Flying / Steel foe")
    if eq and not t.ftype("Flying") and t.fid not in ("zapdos", "skarmory"):
        return t.move("earthquake", "Earthquake")
    return t.best_of_all("Flygon: best attack")


def h_forretress(t: J) -> Optional[Action]:
    me, f, sit = t.me, t.foe, t.sit
    boom_ok = t.can("explosion") and not t.ftype("Ghost")
    avg_in, mx_in = t.foe_hit()
    sh_avg, sh_mx = seen_hit(t)
    outsped_down = (not t.faster) and sh_mx >= me.hp_frac * 0.45 and (getattr(sit, "foe_spikes", 0) or 0) >= 1 and f.hp_frac > 0.5
    if boom_ok and (me.hp_frac < 0.35 or mx_in >= me.hp_frac or outsped_down) and f.hp_frac > 0.3:
        return t.move("explosion", "Explosion before it goes down for nothing")
    if t.can("rapidspin") and sit.my_spikes and not t.ftype("Ghost") and not (t.fid in ("dugtrio",)):
        return t.move("rapidspin", "Rapid Spin: Spikes on our side")
    layers = getattr(sit, "foe_spikes", 0) or 0
    if t.can("spikes") and layers < 3 and sit.foe_bench_alive >= (2 if layers else 1) and not t.taunted_foe():
        return t.move("spikes", f"Spikes (layer {layers + 1})")
    fire = t.hp_move("Fire")
    if fire and t.fid in ("forretress", "skarmory", "celebi", "metagross") and f.hp_frac > 0.0:
        return t.move(fire, "Hidden Power Fire")
    if boom_ok and f.hp_frac >= 0.5 and mx_in >= me.hp_frac * 0.6:
        return t.move("explosion", "trade it off")
    return t.best_of_all("Forretress: best attack")


HANDLERS = {"arcanine": h_arcanine, "breloom": h_breloom, "registeel": h_registeel, "tyranitar": h_tyranitar,
            "flygon": h_flygon, "forretress": h_forretress}


def other_handler(t: J) -> Optional[Action]:
    """Charizard / Dugtrio in the variants."""
    if t.mid == "charizard":
        if t.can("substitute") and not t.me.substitute and t.me.hp_frac > 0.5 and not t.ftype("Water", "Rock"):
            return t.move("substitute", "Substitute")
        if t.me.substitute and t.can("focuspunch") and not t.ftype("Ghost"):
            return t.move("focuspunch", "Focus Punch behind the Substitute")
        return t.best_of_all("Charizard: best attack")
    if t.mid == "dugtrio":
        eqm = t.pick(("earthquake", "rockslide", "aerialace"))
        return t.move(eqm[0], "Dugtrio: best attack") if eqm else None
    return None


# --------------------------------------------------------------------------- switching

def plan_for(t: J):
    return PLANS.get(t.fid)


def seen_hit(t: J, target=None) -> Tuple[float, float]:
    """(average, max) share of target's HP that the foe's REVEALED damaging moves do. Guessed moves are not used: the foe's set is a
    usage-based guess, and leaving on a guess made this bot switch almost every turn."""
    target = target or t.me
    best = mx = 0.0
    for m in t.revealed:
        try:
            if t.dex.get_move(m)["category"] == "Status" or m in ("explosion", "selfdestruct"):
                continue
        except KeyError:
            continue
        a, x = t.dmg(t.foe, target, m)
        best, mx = max(best, a), max(mx, x)
    return best, mx


def wants_out(t: J) -> Optional[Tuple[str, ...]]:
    """Switch-out rules: pivots (W) on moves the foe has REALLY used, and 'would be knocked out'. Returns who to bring in, or None to stay.
    A voluntary switch is followed by at least two turns without another one (unless the foe has shown a move that knocks us out)."""
    me, f, mid, st = t.me, t.foe, t.mid, t.st
    if not t.sit.can_switch or me.trapped or me.status == "slp" and mid != "breloom":
        return None
    avg_in, mx_in = seen_hit(t)
    ko_shown = mx_in >= me.hp_frac * 0.95 and not (t.faster and kill_now(t, tuple(t.moves)))
    if t.turn - st.get("out_turn", -9) <= 2 and not ko_shown:
        return None
    shown_types = set()
    for m in t.revealed:
        try:
            shown_types.add(t.dex.get_move(m)["type"])
        except KeyError:
            pass
    dest = ()
    plan = plan_for(t)
    if plan:
        dest = tuple(x for x in plan[1] if x != mid)
    kos_us_fast = t.faster and kill_now(t, tuple(t.moves)) is not None
    out = None
    if mid == "arcanine" and t.turn > 1 and not kos_us_fast and t.fid != "dugtrio":
        for ty in ("Water", "Ground", "Rock"):
            if ty in shown_types and mx_in >= 0.3:
                out = PIVOT_TYPES[ty] + dest
                break
        if out is None and t.fid in ("swampert", "suicune", "milotic", "golem", "kingdra", "tyranitar") and mx_in >= 0.3:
            out = ("breloom", "registeel", "tyranitar")
    elif mid == "flygon" and ("Ice" in shown_types or f.comb.types and "Ice" in f.comb.types and mx_in >= 0.3) and mx_in >= 0.4:
        out = ("registeel", "arcanine", "tyranitar") + dest
    elif mid == "breloom" and t.ftype("Ghost") and not me.substitute:
        out = dest or ("tyranitar", "registeel")
    elif mid == "breloom" and ({"Flying", "Fire"} & shown_types) and mx_in >= me.hp_frac * 0.7:
        out = dest
    elif mid == "tyranitar" and ({"Water", "Fighting", "Ground"} & shown_types) and mx_in >= me.hp_frac * 0.6:
        out = ("breloom", "registeel", "flygon") + dest
    if out is None and ko_shown:
        if mid in ("registeel", "forretress") and t.can("explosion") and not t.ftype("Ghost"):
            return None                                   # these go out with a bang instead
        out = dest
    if out:
        st["out_turn"] = t.turn
    return out


def _core(sit, dex, persona, rng, mem, no_out: bool = False) -> Optional[Action]:
    st = state(mem)
    t = J(sit, dex, st)
    if not t.fid or not t.mid:
        return None
    if st.get("foe") != t.fid:
        st["foe"] = t.fid
        st["pursuit"] = 0
        st["sw_run"] = st.get("sw_run", 0)
    # a sleeping or frozen Pokemon just lets the ordinary brain pick
    if t.me.status in ("slp", "frz") and t.mid != "breloom":
        return None
    out = None if no_out else wants_out(t)
    if out:
        a = t.go(out, f"{t.mid} should not stay in against {t.fid}")
        if a is not None:
            return a
    h = HANDLERS.get(t.mid)
    if h is not None and t.me.usable_moves:
        return h(t)
    return other_handler(t)


def decide_script(sit, dex, persona, rng, mem) -> Optional[Action]:
    st = state(mem)
    if getattr(persona, "follow", 1.0) < 1.0 and rng.random() > persona.follow:
        return None
    act = _core(sit, dex, persona, rng, mem)
    if act is None:
        return None
    run = max(st.get("sw_run", 0), getattr(sit, "switch_streak", 0) or 0)
    if act.kind == "switch":
        if run and rng.random() >= SWITCH_DECAY ** run:      # each switch in a row makes the next less likely (1, .45, .2, .09 ...), not a hard stop:
            st["sw_run"] = 0                                 # stay in and use the Pokemon's own rules (NOT the ordinary brain: it clicks Focus Punch)
            return _core(sit, dex, persona, rng, mem, no_out=True)
        st["sw_run"] = run + 1
    else:
        st["sw_run"] = 0
    return act


def forced_switch(sit, dex, persona, rng, mem=None) -> Optional[str]:
    """Who comes in after a faint: the plan against what is out; Arcanine for its Intimidate against a physical attacker."""
    st = state(mem)
    t = J(sit, dex, st)
    plan = PLANS.get(t.fid)
    order = list(plan[1]) if plan else []
    if t.foe_physical() and "arcanine" in t.bench and t.fid not in ("swampert", "suicune", "milotic", "tyranitar"):
        order.insert(0, "arcanine")
    for p in order:
        if p in t.bench and t.bench[p].hp_frac > 0.3:
            return t.bench[p].comb.species
    return None


def sanitize(sit, dex):
    """For the turns the rules leave to the ordinary brain: no Focus Punch without a Substitute (or a sleeping foe), no Explosion/Self-Destruct
    on a healthy Pokemon with several foes unseen, no Spore into Sleep Clause."""
    from dataclasses import replace
    me, foe = sit.me, sit.foe
    drop = set()
    if not me.substitute and foe.status != "slp":
        drop.add("focuspunch")
    if any(x.status == "slp" and x.hp_frac > 0 for x in [foe] + list(sit.foe_bench or ())):
        drop.add("spore")
    keep = [m for m in me.usable_moves if to_id(m) not in drop]
    if not drop or not keep or len(keep) == len(me.usable_moves):
        return sit
    return replace(sit, me=replace(me, usable_moves=keep))
