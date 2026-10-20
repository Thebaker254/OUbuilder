"""poke-env adapter: turns a live battle into a brain.Situation and the brain's choice back
into an order. The view-building code only uses getattr on the battle objects, so it is
tested with fakes; the Player subclass is created lazily so this module imports without poke-env.

UNTESTED against a live server in the authoring sandbox (no PyPI/npm access there). The
adapter was written against the poke-env 0.16.1 source."""
from __future__ import annotations

import json
import os
import random
import re
import time
from dataclasses import replace
from typing import Dict, Optional

from .brain import PERSONAS, MonView, Persona, Situation, decide, pick_forced_switch
from .predict import Memory
from .calc import Combatant, combatant_from_set
from .dex import Dex
from . import humans
from .ids import to_id
from .sets import PokemonSet, parse_team
from .stats_sets import threat_combatant

STATUS = {"slp": "slp", "par": "par", "brn": "brn", "psn": "psn", "tox": "tox", "frz": "frz"}
WEATHER = {"RAINDANCE": "rain", "SUNNYDAY": "sun", "SANDSTORM": "sandstorm", "HAIL": "hail"}
FORCED_ONLY = {"struggle", "recharge"}


def norm_move_id(mid: str) -> str:
    """poke-env may report 'hiddenpowerice60'; the dex uses 'hiddenpowerice'."""
    mid = to_id(mid)
    return re.sub(r"^(hiddenpower[a-z]+?)\d+$", r"\1", mid) if mid.startswith("hiddenpower") else mid


def _name(x) -> str:
    return getattr(x, "name", str(x)).lower()


def _team_key(agent):
    """The six Pokemon and their moves, so the same team under two different names is still recognised as the same team."""
    ctx = getattr(agent, "ctx", None)
    sm = getattr(ctx, "set_moves", None)
    return tuple(sorted((k, tuple(sorted(v))) for k, v in sm.items())) if sm else None


def _same_team(a, b) -> bool:
    ka, kb = _team_key(a), _team_key(b)
    return ka is not None and ka == kb


class Context:
    """Everything an agent needs that is not in the battle object."""

    def __init__(self, dex: Dex, team_text: str, usage=None, persona: Persona = PERSONAS["greedy"],
                 rng: Optional[random.Random] = None):
        self.dex, self.usage, self.persona = dex, usage, persona
        self.rng = rng or random.Random()
        self.mine: Dict[str, Combatant] = {}
        self.wincon = ()
        self.set_moves: Dict[str, list] = {}
        self.set_team(team_text)
        self._foe_cache: Dict[str, Combatant] = {}
        self.last_switch: Dict[str, int] = {}     # battle tag -> turn of our last voluntary switch
        self.streak: Dict[str, int] = {}          # battle tag -> consecutive voluntary switches
        self.progress: Dict[str, tuple] = {}      # battle tag -> (faint count, turn it last changed)
        self.last_offer: Dict[str, int] = {}      # battle tag -> turn of our last tie offer (unused now: offers are keyed to the turn number)
        self.struggle: Dict[str, int] = {}        # battle tag -> consecutive turns we had nothing but Struggle
        self.memory: Dict[str, Memory] = {}       # battle tag -> prediction memory
        self.foe_seen: Dict[str, tuple] = {}      # battle tag -> (species, {move id: pp}) from last turn
        self.trace: Dict[str, list] = {}          # battle tag -> one dict per decision we made (for the loss analysis)

    def set_team(self, team_text: str):
        self.mine, self.set_moves = {}, {}
        for s in parse_team(team_text):
            try:
                c = combatant_from_set(self.dex, s)
            except KeyError:
                continue
            self.mine[to_id(s.species)] = c
            self.set_moves[to_id(s.species)] = [norm_move_id(m) for m in s.moves]
        from .playbook import pick_wincons
        self.wincon = pick_wincons(list(self.mine.values()))

    def foe_combatant(self, species: str, revealed=()) -> Optional[Combatant]:
        sid = to_id(species)
        if sid not in self._foe_cache:
            c = None
            if self.usage is not None:
                e = self.usage.get(species) or self.usage.get(sid)
                if e is not None:
                    c = threat_combatant(self.dex, e)
            if c is None and self.dex.has_species(species):
                c = combatant_from_set(self.dex, PokemonSet(species=self.dex.get_species(species)["name"],
                                                            evs={k: 85 for k in ("hp", "atk", "def", "spa", "spd", "spe")}))
                c.moves = []
            self._foe_cache[sid] = c
        c = self._foe_cache[sid]
        if c is None:
            return None
        meta = dict(c.meta)
        if len((self.dex.get_species(c.species).get("abilities") if self.dex.has_species(c.species) else None) or []) > 1:
            meta["ability_guess"] = True             # the usage stats' favourite ability, not what this Pokemon has shown
        out = Combatant(c.species, list(c.types), dict(c.stats), c.level, c.ability, c.item, list(c.moves),
                        dict(c.boosts), c.status, meta)
        for m in revealed:
            m = norm_move_id(m)
            if m not in [to_id(x) for x in out.moves]:
                try:
                    self.dex.get_move(m)          # revealed status moves (Spikes, Toxic, Rest...) count too
                    out.moves.append(m)
                except KeyError:
                    pass
        return out


def _status_of(mon) -> str:
    st = getattr(mon, "status", None)
    return STATUS.get(_name(st), "") if st else ""


def _has_effect(mon, effect_name: str) -> bool:
    eff = getattr(mon, "effects", None) or {}
    return any(_name(e) == effect_name for e in eff)


def _view(ctx: Context, mon, mine: bool, usable=None) -> Optional[MonView]:
    sp = getattr(mon, "species", None)
    if not sp:
        return None
    if mine:
        c = ctx.mine.get(to_id(sp))
        if c is None:
            return None
        moves = usable if usable is not None else ctx.set_moves.get(to_id(sp), [])
    else:
        revealed = list((getattr(mon, "moves", None) or {}).keys())
        c = ctx.foe_combatant(sp, revealed)
        if c is None:
            return None
        moves = []
    if not mine:                                         # an ability the battle has shown (Snorlax's Immunity ate two Toxics live)
        ab = getattr(mon, "ability", None)
        if isinstance(ab, str) and ab:
            c = replace(c, ability=ab, meta={k: v for k, v in (c.meta or {}).items() if k != "ability_guess"})
    live = getattr(mon, "item", None)                    # what the battle says it holds: "" once used / knocked off / stolen
    if isinstance(live, str) and live != "unknown_item" and to_id(live) != to_id(c.item or ""):
        c = replace(c, item=live)
    return MonView(comb=c, hp_frac=float(getattr(mon, "current_hp_fraction", 1.0) or 0.0), status=_status_of(mon),
                   usable_moves=list(moves), boosts=dict(getattr(mon, "boosts", {}) or {}),
                   substitute=_has_effect(mon, "substitute"))


def observe_foe(ctx: Context, battle) -> Optional[tuple]:
    """What did the foe do last turn? ('switch', species) / ('move', id) / None if we can't tell.
    Compares the foe's active species and move PP with a snapshot taken at the previous decision."""
    foe = getattr(battle, "opponent_active_pokemon", None)
    tag = getattr(battle, "battle_tag", "")
    if foe is None:
        return None
    now = (to_id(foe.species), {norm_move_id(k): getattr(m, "current_pp", None)
                                for k, m in (getattr(foe, "moves", None) or {}).items()})
    prev = ctx.foe_seen.get(tag)
    ctx.foe_seen[tag] = now
    if prev is None:
        return None
    if prev[0] != now[0]:
        return ("switch", now[0])
    used = [m for m, pp in now[1].items() if m not in prev[1] or (pp is not None and prev[1].get(m) is not None and pp < prev[1][m])]
    return ("move", used[0]) if used else None


def _foe_bench(ctx: Context, battle) -> list:
    out = []
    act = getattr(battle, "opponent_active_pokemon", None)
    for m in (getattr(battle, "opponent_team", {}) or {}).values():
        if m is act or getattr(m, "fainted", False):
            continue
        v = _view(ctx, m, False)
        if v is not None:
            out.append(v)
    return out


STALL_AFTER = 120      # Showdown only allows /offertie after 100 turns
STRUGGLE_AFTER = 100   # ... so a game where we are stuck on Struggle offers from the first turn it is allowed
STALL_QUIET = 60       # no Pokemon fainted for this many turns => nobody is making progress
OFFER_EVERY = 4        # offers go out on turns where turn % OFFER_EVERY is 0 or 1


def any_pp_left(battle) -> bool:
    """True while any of OUR Pokemon that can still fight has a real move with PP left. A bot never offers a tie then: it can still make progress
    (switch to the Pokemon that has PP, keep playing). Unknown PP counts as 'has PP' so a missing field never causes an early tie."""
    for m in list((getattr(battle, "team", {}) or {}).values()):
        if getattr(m, "fainted", False):
            continue
        if not (getattr(m, "moves", None) or {}):
            return True                    # a living Pokemon whose moves we cannot see: assume it has PP
        for mv in (getattr(m, "moves", None) or {}).values():
            if norm_move_id(getattr(mv, "id", "")) == "struggle":
                continue
            pp = getattr(mv, "current_pp", None)
            if pp is None or pp > 0:
                return True
    return False


def species_with_pp(battle) -> set:
    """Species ids of our living Pokemon that still have a real move with PP (unknown counts as yes)."""
    out = set()
    for m in list((getattr(battle, "team", {}) or {}).values()):
        if getattr(m, "fainted", False):
            continue
        mvs = list((getattr(m, "moves", None) or {}).values())
        if not mvs or any(norm_move_id(getattr(mv, "id", "")) != "struggle" and (getattr(mv, "current_pp", None) is None or mv.current_pp > 0) for mv in mvs):
            out.add(to_id(getattr(m, "species", "")))
    return out


def stalemate(ctx: Context, battle) -> bool:
    """True when the game has gone a long time with no faints (e.g. PP-less Struggle mirror with Leftovers).
    Both bots then send /offertie. Showdown only ends the game when BOTH sides have offered, and an offer does not seem to survive
    into later turns, so the offers must land on the SAME turns: they are keyed to the battle's turn number (both bots see the same
    one), on two consecutive turns each time, instead of 'N turns after my own last offer' (which drifted the two bots apart and
    produced one-sided offers for 200+ turns)."""
    tag = getattr(battle, "battle_tag", "")
    turn = int(getattr(battle, "turn", 1) or 1)
    faints = sum(1 for m in list((getattr(battle, "team", {}) or {}).values())
                 + list((getattr(battle, "opponent_team", {}) or {}).values()) if getattr(m, "fainted", False))
    moves = getattr(battle, "available_moves", None) or []
    locked = bool(moves) and all(norm_move_id(getattr(m, "id", "")) == "struggle" for m in moves)
    ctx.struggle[tag] = ctx.struggle.get(tag, 0) + 1 if locked else 0
    prev = ctx.progress.get(tag)
    if prev is None or prev[0] != faints:
        ctx.progress[tag] = (faints, turn)
        return False
    if any_pp_left(battle):
        return False                       # never offer a tie while any of our Pokemon still has PP (the quiet-turns clock above keeps running)
    stuck = ctx.struggle[tag] >= 3 and turn >= STRUGGLE_AFTER          # nobody has a move left: nothing will ever change
    if not stuck and (turn < STALL_AFTER or turn - prev[1] < STALL_QUIET):
        return False
    return turn % OFFER_EVERY in (0, 1)


def _spikes(conds) -> int:
    for k, v in (conds or {}).items():
        if _name(k) == "spikes":
            return int(v)
    return 0


_ABILITY_EVENT = re.compile(r"^\|-[a-z]+\|(p[12])[a-z]?: ([^|]+)\|.*?\[from\] ability: ([^|]+)")
_ABILITY_LINE = re.compile(r"^\|-ability\|(p[12])[a-z]?: ([^|]+)\|([^|]+)")


def revealed_abilities(battle) -> Dict[str, str]:
    """{species id: ability} for the opponent's Pokemon whose ability the battle log has shown ("-immune|p2a: Snorlax|[from] ability:
    Immunity", "-ability|p2a: Tyranitar|Sand Stream"). A fallback for when poke-env does not record it on the Pokemon itself."""
    out: Dict[str, str] = {}
    role = getattr(battle, "player_role", None) or ""
    opp = {"p1": "p2", "p2": "p1"}.get(role, "")
    obs = dict(getattr(battle, "observations", None) or {})
    cur = getattr(battle, "current_observation", None)
    events = []
    for o in list(obs.values()) + ([cur] if cur is not None else []):
        events.extend(getattr(o, "events", None) or [])
    team = getattr(battle, "opponent_team", None) or {}
    for ev in events:
        line = "|".join(ev) if isinstance(ev, (list, tuple)) else str(ev)
        if not line.startswith("|"):
            line = "|" + line
        m = _ABILITY_EVENT.match(line) or _ABILITY_LINE.match(line)
        if not m or (opp and m.group(1) != opp):
            continue
        name = m.group(2).strip()
        mon = team.get(f"{m.group(1)}: {name}")
        sp = to_id(getattr(mon, "species", "") or name)
        out[sp] = m.group(3).strip()
    return out


def _events(battle) -> list:
    """Every battle-log line seen so far, in order, as '|'-joined strings."""
    obs = dict(getattr(battle, "observations", None) or {})
    out = []
    for k in sorted(obs, key=lambda x: (x if isinstance(x, int) else 0)):
        out.extend(getattr(obs[k], "events", None) or [])
    cur = getattr(battle, "current_observation", None)
    if cur is not None and cur not in obs.values():
        out.extend(getattr(cur, "events", None) or [])
    lines = []
    for ev in out:
        line = "|".join(ev) if isinstance(ev, (list, tuple)) else str(ev)
        lines.append(line if line.startswith("|") else "|" + line)
    return lines


def _nick(team: dict, mon) -> str:
    """The name the battle log uses for `mon` (its nickname): the key of the team dict is 'p1: Name'."""
    for k, v in (team or {}).items():
        if v is mon:
            return k.split(": ", 1)[-1]
    return getattr(mon, "species", "") or ""


def truant_loafing(battle, side: str, name: str, lines=None) -> bool:
    """Gen 3 Truant (Slaking): does the Pokemon `side`a: `name` loaf this turn? It alternates acting and loafing. After it used a move, it
    loafs; after a loafing turn ('cant ... ability: Truant'), it acts. Switched in during a turn, the end of that turn flips the counter, so
    it acts on its first full turn; brought in after a faint (after the end-of-turn step), it loafs first; a lead acts on turn 1.
    (Pokemon Showdown's gen 3 rules.)"""
    lines = _events(battle) if lines is None else lines
    me = f"{side}a: {name}"
    state = None                                        # True = loafs next, False = acts next
    upkeep_seen = False
    for line in lines:
        p = line.split("|")
        kind = p[1] if len(p) > 1 else ""
        if kind == "turn":
            upkeep_seen = False
            continue
        if kind == "upkeep":
            upkeep_seen = True
            continue
        actor = p[2] if len(p) > 2 else ""
        if actor != me:
            continue
        if kind == "move":
            state = True
        elif kind == "cant" and "Truant" in line:
            state = False
        elif kind in ("switch", "drag", "replace"):
            state = upkeep_seen                          # brought in after the end of a turn: loafs first
    return bool(state)


def wish_pending(lines, side: str) -> bool:
    """Did `side` ("p1"/"p2") use Wish during the turn that just ended? Then it heals at the end of this turn and a second Wish fails."""
    marks = [i for i, l in enumerate(lines) if l.startswith("|turn|")]
    if not marks:
        return False
    lo = marks[-2] if len(marks) >= 2 else 0
    for l in lines[lo:marks[-1]]:
        f = l.split("|")
        if len(f) > 3 and f[1] == "move" and f[2].startswith(side) and to_id(f[3]) == "wish" and "[still]" not in l:
            return True
    return False


def build_situation(ctx: Context, battle) -> Optional[Situation]:
    act = getattr(battle, "active_pokemon", None)
    foe = getattr(battle, "opponent_active_pokemon", None)
    if foe is None:
        return None
    foe_v = _view(ctx, foe, False)
    if foe_v is None:
        return None
    try:
        ab = revealed_abilities(battle).get(to_id(getattr(foe, "species", "") or ""))
        if ab:
            foe_v = replace(foe_v, comb=replace(foe_v.comb, ability=ab,
                                                meta={k: v for k, v in (foe_v.comb.meta or {}).items() if k != "ability_guess"}))
    except Exception:
        pass
    moves = [norm_move_id(m.id) for m in (getattr(battle, "available_moves", None) or [])]
    me_v = _view(ctx, act, True, moves) if act is not None else None
    bench = []
    for b in getattr(battle, "available_switches", None) or []:
        v = _view(ctx, b, True)
        if v is not None:
            bench.append(v)
    if me_v is None:
        # forced switch: use the first bench mon as a stand-in "me" (ignored by pick_forced_switch)
        if not bench:
            return None
        me_v = bench[0]
    opp_team = getattr(battle, "opponent_team", {}) or {}
    foe_alive = max(0, 6 - sum(1 for m in opp_team.values() if getattr(m, "fainted", False))) - 1
    weather = ""
    for w in (getattr(battle, "weather", None) or {}):
        weather = WEATHER.get(w.name, weather)
    trapped = bool(getattr(battle, "trapped", False))
    me_v.trapped = trapped
    me_loaf = foe_loaf = False
    try:
        role = getattr(battle, "player_role", None) or ""
        opp = {"p1": "p2", "p2": "p1"}.get(role, "")
        lines = None
        if act is not None and to_id(me_v.comb.ability or "") == "truant" and role:
            lines = _events(battle)
            me_loaf = truant_loafing(battle, role, _nick(battle.team, act), lines)
        if to_id(foe_v.comb.ability or "") == "truant" and opp:
            lines = lines if lines is not None else _events(battle)
            foe_loaf = truant_loafing(battle, opp, _nick(getattr(battle, "opponent_team", {}) or {}, foe), lines)
    except Exception:
        pass
    wish = False
    try:
        role = getattr(battle, "player_role", None) or ""
        if role and act is not None and any(norm_move_id(k) == "wish" for k in (getattr(act, "moves", None) or {})):
            wish = wish_pending(lines if lines is not None else _events(battle), role)
    except Exception:
        pass
    return Situation(me=me_v, foe=foe_v, bench=bench, foe_bench_alive=max(0, foe_alive), me_loafing=me_loaf, foe_loafing=foe_loaf,
                     my_wish_pending=wish, me_taunted=act is not None and _has_effect(act, "taunt"),
                     foe_taunted=_has_effect(foe, "taunt"), foe_seeded=_has_effect(foe, "leech_seed"),
                     foe_bench=_foe_bench(ctx, battle),
                     my_spikes=_spikes(getattr(battle, "side_conditions", None)),
                     foe_spikes=_spikes(getattr(battle, "opponent_side_conditions", None)),
                     can_switch=bool(bench) and not trapped, weather=weather,
                     turn=int(getattr(battle, "turn", 1) or 1),
                     foe_used=tuple(norm_move_id(k) for k in (getattr(foe, "moves", None) or {})),
                     wincon=ctx.wincon,
                     my_last_move=norm_move_id(getattr(getattr(act, "last_move", None), "id", "") or ""),
                     switch_streak=(ctx.streak.get(getattr(battle, "battle_tag", ""), 0)
                                    if int(getattr(battle, "turn", 1) or 1)
                                    - ctx.last_switch.get(getattr(battle, "battle_tag", ""), -99) <= 1 else 0))


AGENT_REGISTRY: dict = {}      # bot username -> its agent, so a finished game can look up what team the opponent was playing


def _trace(ctx: Context, battle, sit: Situation, kind: str, name: str, fainted: str = "", alt: str = ""):
    """Remember what we did and how threatened we were, so a lost game can be analysed afterwards (lossanalysis.py)."""
    try:
        from .brain import SELFKO, BOOST_MOVES, RECOVERY, _foe_best_hit
        mid = norm_move_id(name) if kind == "move" else ""
        mine = [norm_move_id(m) for m in (sit.me.usable_moves or [])]
        ctx.trace.setdefault(getattr(battle, "battle_tag", ""), []).append({
            "turn": int(sit.turn), "me": sit.me.comb.species, "me_hp": round(float(sit.me.hp_frac), 3),
            "foe": sit.foe.comb.species, "foe_hp": round(float(sit.foe.hp_frac), 3), "kind": kind, "name": name,
            "threat": round(float(_foe_best_hit(ctx.dex, sit, sit.me)), 3) if kind != "forced" else 0.0,
            "boom": mid in SELFKO, "has_boom": any(m in SELFKO for m in mine), "recover": mid in RECOVERY,
            "boost": mid in BOOST_MOVES, "fainted": fainted, "bench": len(sit.bench), "alt": alt})
    except Exception:
        pass


def choose(ctx: Context, battle):
    """Return ('move', Move) / ('switch', Pokemon) / None (caller falls back to random)."""
    avail_moves = list(getattr(battle, "available_moves", None) or [])
    avail_sw = list(getattr(battle, "available_switches", None) or [])
    if len(avail_moves) == 1 and norm_move_id(avail_moves[0].id) == "struggle" and avail_sw and not getattr(battle, "trapped", False):
        # every move of the active Pokemon is out of PP: leave for one that still has moves instead of Struggling (and bleeding) for 30 turns
        has_pp = species_with_pp(battle)
        outs = [p for p in avail_sw if to_id(p.species) in has_pp]
        sit0 = build_situation(ctx, battle)
        if outs and sit0 is not None:
            sit0 = replace(sit0, bench=[b for b in sit0.bench if to_id(b.comb.species) in {to_id(p.species) for p in outs}])
            name = pick_forced_switch(sit0, ctx.dex, ctx.persona, ctx.rng) if sit0.bench else None
            pick = next((p for p in outs if to_id(p.species) == to_id(name or "")), outs[0])
            return "switch", pick
    if len(avail_moves) == 1 and norm_move_id(avail_moves[0].id) in FORCED_ONLY:
        return "move", avail_moves[0]
    sit = build_situation(ctx, battle)
    if sit is None:
        return None
    try:
        last = ctx.progress.get(getattr(battle, "battle_tag", ""))
        if last is not None:
            sit = replace(sit, stall_turns=max(0, int(getattr(battle, "turn", 1) or 1) - last[1]))
    except Exception:
        pass
    if getattr(battle, "force_switch", False) or not avail_moves:
        name = pick_forced_switch(sit, ctx.dex, ctx.persona, ctx.rng, ctx.memory.get(getattr(battle, "battle_tag", "")))
        _trace(ctx, battle, sit, "forced", name or "", fainted=getattr(getattr(battle, "active_pokemon", None), "species", ""))
        for p in avail_sw:
            if to_id(p.species) == to_id(name or ""):
                return "switch", p
        return None
    tag = getattr(battle, "battle_tag", "")
    mem = ctx.memory.setdefault(tag, Memory())
    obs = observe_foe(ctx, battle)
    mem.observe(obs)
    try:
        sit = replace(sit, foe_last_move=(obs[1] if obs and obs[0] == "move" else ""),
                      foe_pp=tuple((norm_move_id(k), getattr(m, "current_pp", None)) for k, m in
                                   (getattr(getattr(battle, "opponent_active_pokemon", None), "moves", None) or {}).items()
                                   if getattr(m, "current_pp", None) is not None))
    except Exception:
        pass
    act = decide(sit, ctx.dex, ctx.persona, ctx.rng, mem)
    if act is None:
        return None
    _trace(ctx, battle, sit, act.kind, act.name, alt=getattr(act, 'alt', '') or '')
    if act.kind == "move":
        for m in avail_moves:
            if norm_move_id(m.id) == norm_move_id(act.name):
                return "move", m
        return None
    for p in avail_sw:
        if to_id(p.species) == to_id(act.name):
            tag, turn = getattr(battle, "battle_tag", ""), int(getattr(battle, "turn", 1) or 1)
            ctx.streak[tag] = ctx.streak.get(tag, 0) + 1 if turn - ctx.last_switch.get(tag, -99) <= 1 else 1
            ctx.last_switch[tag] = turn
            return "switch", p
    return None


# ----------------------------------------------------------------------------- poke-env glue

def player_class():
    """Create the Player subclass lazily so importing this module never needs poke-env."""
    from poke_env.player import Player

    class DamageAgent(Player):
        def __init__(self, ctx: Context, log_path: Optional[str] = None, label: str = "", **kw):
            super().__init__(**kw)
            self.ctx, self.log_path, self.label = ctx, log_path, label or ctx.persona.name
            self.team_name = ""
            AGENT_REGISTRY[self.username] = self
            self.last_opponent = ""          # id of whoever we last played (arena.py: no endless rematches)
            self.last_game = None            # details of the game that just ended (live evolution reads this)
            self.errors = 0
            self.rejected = False            # set when the server refuses our team
            self.reject_reason = ""
            self.avatar_seen = None          # the avatar id the server last said we wear (see avatars.py)
            orig = self.ps_client._handle_message

            async def watching(message: str):
                if "|updateuser|" in message or "sprites/trainers/" in message:
                    from .avatars import parse_avatar_pm, parse_updateuser
                    av = parse_updateuser(message, self.username) or parse_avatar_pm(message)
                    if av:
                        self.avatar_seen = av
                if "Your team was rejected" in message:
                    self.rejected = True
                    self.reject_reason = message.replace("\n", " ")[-200:]
                await orig(message)
            self.ps_client._handle_message = watching

        def choose_move(self, battle):
            try:
                if stalemate(self.ctx, battle):
                    import asyncio
                    asyncio.run_coroutine_threadsafe(
                        self.ps_client.send_message("/offertie", battle.battle_tag), self.ps_client.loop)
            except Exception:
                pass
            try:
                r = choose(self.ctx, battle)
            except Exception:           # never let a bug in the heuristic forfeit a game
                self.errors += 1
                r = None
            if r is None:
                return self.choose_random_move(battle)
            return self.create_order(r[1])

        def _battle_finished_callback(self, battle):
            self.last_opponent = to_id(getattr(battle, "opponent_username", "") or "")
            if not self.log_path:
                return
            opp = AGENT_REGISTRY.get(battle.opponent_username)
            opp_team = getattr(opp, "team_name", "") if opp is not None else ""
            rec = {"time": time.strftime("%Y-%m-%d %H:%M:%S"), "tag": battle.battle_tag, "agent": self.username,
                   "persona": self.label, "team": self.team_name, "opponent": battle.opponent_username,
                   "won": battle.won, "result": ("win" if battle.won is True else "loss" if battle.won is False else "draw"),
                   "turns": battle.turn, "errors": self.errors, "opp_team": opp_team,
                   "opp_persona": getattr(opp, "label", "") if opp is not None else "",
                   "human": humans.is_human(getattr(battle, "opponent_username", "")),
                   "mirror": bool(opp_team and (opp_team == self.team_name or _same_team(opp, self)))}
            try:                                      # kept in memory for the live-evolution loss analysis, not written to the log
                tag = battle.battle_tag
                self.last_game = {"record": rec, "trace": self.ctx.trace.pop(tag, []),
                                  "team": [getattr(m, "species", "") for m in (battle.team or {}).values()],
                                  "mine_alive": sum(1 for m in (battle.team or {}).values() if not getattr(m, "fainted", False)),
                                  "foe_alive": max(0, 6 - sum(1 for m in (battle.opponent_team or {}).values() if getattr(m, "fainted", False)))}
            except Exception:
                self.last_game = None
            os.makedirs(os.path.dirname(self.log_path) or ".", exist_ok=True)
            with open(self.log_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(rec) + "\n")

    return DamageAgent
