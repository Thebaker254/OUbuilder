"""Playbook: plain-text "if you see X, do Y" rules, plus win-condition detection.

Human players do not search the game tree on every turn. They know what to do against the common Pokemon
(see Tyranitar -> bring in a Rock resist), keep their team's win condition alive, and only calculate far
ahead in the endgame. The search in search.py handles the calculating; this module supplies the knowledge.

Rules live in a text file (data/playbook.txt, else examples/playbook.txt) so you can read and edit them.
One rule per line:

    vs tyranitar: switch to resist Rock unless foe has used crunch, pursuit, fireblast, icebeam, hiddenpower   # +0.30
    vs magneton, magnezone: use thunderbolt   # +0.20
    vs gengar: avoid explosion
    vs zapdos with skarmory: switch to blissey   # only while Skarmory is the one out

Format:  vs <foe species, ...> [with <our species, ...>]: <action> [if <condition> [and <condition> ...]] [unless foe has used <move, ...>] [# +bonus]
         ('*' means any Pokemon. "if" and "while" mean the same thing.)

Conditions (all of them must be true for the rule to apply). N is a percent: 50 or 50% (or 0.5).
    my hp above|below N                 our active Pokemon's HP
    foe hp above|below N                the foe's active Pokemon's HP (as shown in the battle, so a percent)
    my atk|def|spa|spd|spe below N     our active Pokemon's stat stage (below 1 = until it is at +1)
    foe can switch to <X, ...> [with hp above|below N]      a foe Pokemon matching X that we have ALREADY SEEN this
    foe cannot switch to <X, ...>       battle, is still alive and is on their bench (we never guess at unrevealed ones)
    I can switch to <X, ...> [with hp above|below N]        same for OUR bench (nothing if we are trapped)
    I cannot switch to <X, ...>
    foe bench hp above N                at least one seen foe bench Pokemon is above N
    foe bench hp below N                every seen foe bench Pokemon is below N (also true when none have been seen)
    target hp above|below N             only for "switch to ..." rules: the HP of the Pokemon we would bring in
    turn is|above|below N               the battle turn ("turn is 1" = the lead turn)
    my spikes above|below N             layers of Spikes on our side / on the foe's side
    foe spikes above|below N
    weather is sand|rain|sun|hail|none
    my substitute up|down               substitutes (the foe's is visible too)
    foe substitute up|down
    foe knows <move, ...>               the foe's active Pokemon has shown it OR usually runs it (from usage data)
    foe does not know <move, ...>       neither shown nor usual
    foe has used <move, ...>            it has actually shown one of these this game (hidden powers show their type:
                                        hiddenpowerfighting, hiddenpowerground ...)
    I survive <move, ...>               the foe's move(s), listed here and known to us (see "foe knows"), cannot KO our
                                        active Pokemon at its current HP even on a max roll ("I survive *" = its best known attack)
  <X> is a species or role=<id>, exactly as everywhere else.
Examples:
    vs tyranitar: switch to resist Rock if my hp above 60 and target hp above 50   # +0.3
    vs skarmory with salamence: use dragondance if my hp above 70 and foe cannot switch to role=physicalwalls
    vs blissey: prefer attack if foe hp below 40 and foe bench hp below 30   # +0.2
    vs * with role=sweepers: prefer switch if my hp below 35 and I can switch to role=physicalwalls with hp above 50
Anywhere a Pokemon name goes you can write role=<id> to mean "any Pokemon with that compendium role", e.g.
    vs role=wallbreakers with role=physicalwalls: switch to role=rockresists
(python -m ou_builder roles shows role names; the id is the short name in lower case without spaces.)
Actions: prefer <switch|attack|boost|recover|status|hazard>   favour that whole kind of play
         switch to resist <Type>        bring in a Pokemon that resists that type
         switch to <Pokemon, ...>       bring in one of these Pokemon
         use <move, ...>                click one of these moves
         avoid <move, ...>              do not click these moves
         stay in                        do not switch out
Bonus is added to the action's score (a full healthy Pokemon is worth 1.0). Default 0.25. Lines starting with # are
comments. A rule applies only while the foe's active Pokemon is the named species and, if given, the "unless" moves
have not been seen yet.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import List, Optional

from .dex import Dex, effectiveness
from .ids import to_id

DEFAULT_BONUS = 0.25


@dataclass
class Rule:
    foes: tuple
    kind: str                    # "switch_resist" | "switch_to" | "use" | "avoid" | "stay"
    args: tuple = ()
    unless: tuple = ()
    bonus: float = DEFAULT_BONUS
    text: str = ""
    mine: tuple = ()             # empty = applies whatever our active Pokemon is
    cond: tuple = ()             # ("atk", 1) = only while our active Pokemon's atk stage is below +1 (first such condition)
    conds: tuple = ()            # every condition on the rule (Cond objects)


@dataclass(frozen=True)
class Cond:
    kind: str                    # my_hp foe_hp my_stat foe_can foe_cannot my_can my_cannot foe_bench_hp target_hp turn
                                 # my_spikes foe_spikes weather my_sub foe_sub foe_knows foe_not_know foe_used survive
    op: str = ""                 # "above" | "below" | ""
    n: float = 0.0               # HP as a fraction 0..1, or a stat stage
    args: tuple = ()             # species / role tokens (can / cannot) or the stat name


@dataclass
class PlayCtx:
    """What the rules may look at besides the two active Pokemon. Built from the battle by search.play_ctx()."""
    my_hp: float = 1.0
    foe_hp: float = 1.0
    my_bench: tuple = ()         # ((species, hp fraction), ...) our alive, switchable Pokemon (empty when trapped)
    foe_bench: tuple = ()        # ((species, hp fraction), ...) foe Pokemon seen so far, alive, not active
    turn: int = 1
    my_spikes: int = 0
    foe_spikes: int = 0
    weather: str = ""
    my_sub: bool = False
    foe_sub: bool = False
    foe_knows: tuple = ()        # move ids the foe's active Pokemon has shown or usually runs
    foe_used: tuple = ()         # move ids it has actually shown this game
    foe_dmg: tuple = ()          # ((move id, max damage as a fraction of OUR max HP), ...) for every move in foe_knows


@dataclass
class Playbook:
    rules: List[Rule] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)
    roles: object = None          # roles.Roles, so rules can say role=rockresists

    def __len__(self):
        return len(self.rules)

    def needs_damage(self) -> bool:
        """True if any rule has an "I survive" condition (the damage calculation is only done when it is needed)."""
        return any(c.kind == "survive" for r in self.rules for c in r.conds)


_PCT = r"(\d*\.?\d+)\s*(%?)"
_C_HP = re.compile(r"^(my|foe)\s+hp\s+(above|below)\s+" + _PCT + "$", re.I)
_C_STAT = re.compile(r"^my\s+(atk|def|spa|spd|spe)\s+below\s+(-?\d+)$", re.I)
_C_CAN = re.compile(r"^(foe|i)\s+(can|cannot)\s+switch\s+to\s+(.+?)(?:\s+with\s+hp\s+(above|below)\s+" + _PCT + ")?$", re.I)
_C_BENCH = re.compile(r"^foe\s+bench\s+hp\s+(above|below)\s+" + _PCT + "$", re.I)
_C_TARGET = re.compile(r"^(?:target|its)\s+hp\s+(above|below)\s+" + _PCT + "$", re.I)


_C_TURN = re.compile(r"^turn\s+(is|above|below)\s+(\d+)$", re.I)
_C_SPIKES = re.compile(r"^(my|foe)\s+spikes\s+(above|below)\s+(\d+)$", re.I)
_C_WEATHER = re.compile(r"^weather\s+is\s+(sand|sandstorm|rain|sun|hail|none)$", re.I)
_C_SUB = re.compile(r"^(my|foe)\s+substitute\s+(up|down)$", re.I)
_C_KNOWS = re.compile(r"^foe\s+(knows|does\s+not\s+know|has\s+used)\s+(.+)$", re.I)
_C_SURVIVE = re.compile(r"^I\s+survive\s+(.+)$", re.I)


def _frac(num: str, pct: str) -> float:
    """'50' / '50%' -> 0.5;  '0.5' -> 0.5;  '1' -> 0.01 (percent unless written as a decimal)."""
    v = float(num)
    return v / 100.0 if (pct or "." not in num or v > 1) else v


def parse_cond(text: str) -> Optional[Cond]:
    t = text.strip().rstrip(".")
    m = _C_STAT.match(t)
    if m:
        return Cond("my_stat", "below", float(m.group(2)), (m.group(1).lower(),))
    m = _C_HP.match(t)
    if m:
        return Cond(m.group(1).lower() + "_hp", m.group(2).lower(), _frac(m.group(3), m.group(4)))
    m = _C_CAN.match(t)
    if m:
        who = "foe" if m.group(1).lower() == "foe" else "my"
        kind = f"{who}_{'can' if m.group(2).lower() == 'can' else 'cannot'}"
        if m.group(4) and kind.endswith("cannot"):
            return None                                   # "cannot switch to X with hp ..." is not meaningful
        return Cond(kind, (m.group(4) or "").lower(), _frac(m.group(5), m.group(6)) if m.group(4) else 0.0, _ids(m.group(3)))
    m = _C_TURN.match(t)
    if m:
        return Cond("turn", m.group(1).lower(), float(m.group(2)))
    m = _C_SPIKES.match(t)
    if m:
        return Cond(m.group(1).lower() + "_spikes", m.group(2).lower(), float(m.group(3)))
    m = _C_WEATHER.match(t)
    if m:
        w = m.group(1).lower()
        return Cond("weather", "is", 0.0, ("sandstorm" if w in ("sand", "sandstorm") else "" if w == "none" else w,))
    m = _C_SUB.match(t)
    if m:
        return Cond(m.group(1).lower() + "_sub", m.group(2).lower())
    m = _C_KNOWS.match(t)
    if m:
        kw = re.sub(r"\s+", " ", m.group(1).lower())
        return Cond({"knows": "foe_knows", "does not know": "foe_not_know", "has used": "foe_used"}[kw], "", 0.0, _ids(m.group(2)))
    m = _C_SURVIVE.match(t)
    if m:
        return Cond("survive", "", 0.0, _ids(m.group(1)))
    m = _C_BENCH.match(t)
    if m:
        return Cond("foe_bench_hp", m.group(1).lower(), _frac(m.group(2), m.group(3)))
    m = _C_TARGET.match(t)
    if m:
        return Cond("target_hp", m.group(1).lower(), _frac(m.group(2), m.group(3)))
    return None


_LINE = re.compile(r"^vs\s+(?P<foes>[^:]+?)(?:\s+with\s+(?P<mine>[^:]+))?:\s*(?P<body>.+)$", re.I)


def _ids(text: str) -> tuple:
    """'Metagross, role=rockresists' -> ('metagross', 'role=rockresists')"""
    out = []
    for x in re.split(r"[,/]", text):
        x = x.strip()
        if not x:
            continue
        if x == "*":
            out.append("*")
        elif x.lower().startswith("role="):
            r = x[5:].strip().lower().replace(" ", "")
            out.append("role=" + r)
        else:
            out.append(to_id(x))
    return tuple(out)


def parse_playbook(text: str) -> Playbook:
    pb = Playbook()
    for n, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        bonus = DEFAULT_BONUS
        m = re.search(r"#\s*\+?(-?\d*\.?\d+)\s*$", line)
        if m:
            bonus = float(m.group(1))
            line = line[:m.start()].strip()
        else:
            line = line.split("#")[0].strip()
        mm = _LINE.match(line)
        if not mm:
            pb.errors.append(f"line {n}: could not read '{raw.strip()}'")
            continue
        foes = _ids(mm.group("foes"))
        mine = _ids(mm.group("mine")) if mm.group("mine") else ()
        body = mm.group("body").strip()
        unless = ()
        u = re.search(r"\s+unless\s+foe\s+has\s+used\s+(.+?)(?=\s+(?:while|if)\s+|$)", body, re.I)
        if u:
            unless = _ids(u.group(1))
            body = (body[:u.start()] + body[u.end():]).strip()
        conds, bad = [], False
        w = re.search(r"\s+(?:while|if)\s+(.+)$", body, re.I)
        if w:
            for clause in re.split(r"\s+and\s+", w.group(1).strip(), flags=re.I):
                c = parse_cond(clause)
                if c is None:
                    pb.errors.append(f"line {n}: could not read the condition '{clause.strip()}' in '{raw.strip()}'")
                    bad = True
                    break
                conds.append(c)
            body = body[:w.start()].strip()
        if bad:
            continue
        cond = next(((c.args[0], int(c.n)) for c in conds if c.kind == "my_stat"), ())
        low = body.lower()
        if low.startswith("switch to resist"):
            rule = Rule(foes, "switch_resist", (body[len("switch to resist"):].strip().capitalize(),), unless, bonus, raw.strip())
        elif low.startswith("switch to"):
            rule = Rule(foes, "switch_to", _ids(body[len("switch to"):]), unless, bonus, raw.strip())
        elif low.startswith("use"):
            rule = Rule(foes, "use", _ids(body[3:]), unless, bonus, raw.strip())
        elif low.startswith("avoid"):
            rule = Rule(foes, "avoid", _ids(body[5:]), unless, bonus, raw.strip())
        elif low.startswith("prefer"):
            cat = to_id(body[6:])
            if cat not in ("switch", "attack", "boost", "recover", "status", "hazard", "phaze", "protect"):
                pb.errors.append(f"line {n}: 'prefer' needs one of switch/attack/boost/recover/status/hazard in '{raw.strip()}'")
                continue
            rule = Rule(foes, "prefer", (cat,), unless, bonus, raw.strip())
        elif low.startswith("stay in"):
            rule = Rule(foes, "stay", (), unless, bonus, raw.strip())
        else:
            pb.errors.append(f"line {n}: unknown action in '{raw.strip()}'")
            continue
        rule.mine = mine
        rule.cond = cond
        rule.conds = tuple(conds)
        pb.rules.append(rule)
    return pb


def load_playbook(path: Optional[str] = None, roles="auto", only_path: bool = False) -> Playbook:
    """only_path: look for `path` by name in data/ and examples/ (or as given) and nothing else (persona rule files)."""
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    pb = Playbook()
    if only_path and path:
        spots = [path, os.path.join("data", path), os.path.join(here, "data", path), os.path.join("examples", path),
                 os.path.join(here, "examples", path)]
    else:
        spots = ([path] if path else []) + ["data/playbook.txt", os.path.join(here, "data", "playbook.txt"),
                                            os.path.join(here, "examples", "playbook.txt")]
    for p in spots:
        if p and os.path.exists(p):
            with open(p, encoding="utf-8") as f:
                pb = parse_playbook(f.read())
            break
    if roles == "auto":
        try:
            from .roles import load_roles
            roles = load_roles()
        except Exception:
            roles = None
    pb.roles = roles
    return pb


def _matches(tokens: tuple, species: str, roles) -> bool:
    sid = to_id(species)
    for t in tokens:
        if t == "*" or t == "any":
            return True
        if t.startswith("role="):
            if roles is not None and t[5:] in roles.role_ids(species):
                return True
        elif t == sid:
            return True
    return False


def _hp_ok(op: str, n: float, hp: float) -> bool:
    return hp > n if op == "above" else hp < n


def _bench_has(entries, tokens, roles, op: str = "", n: float = 0.0) -> bool:
    return any(_matches(tokens, sp, roles) and (not op or _hp_ok(op, n, hp)) for sp, hp in entries)


def conds_ok(conds: tuple, pb_roles, my_boosts, ctx: Optional[PlayCtx], kind: str, target_hp: Optional[float]) -> bool:
    for c in conds:
        k = c.kind
        if k == "my_stat":
            if (my_boosts or {}).get(c.args[0], 0) >= c.n:
                return False
        elif k == "target_hp":
            if kind == "switch" and target_hp is not None and not _hp_ok(c.op, c.n, target_hp):
                return False                              # only switch candidates have a target; other actions are not filtered
        elif ctx is None:
            return False                                  # the rule needs battle details this caller did not supply
        elif k == "my_hp":
            if not _hp_ok(c.op, c.n, ctx.my_hp):
                return False
        elif k == "foe_hp":
            if not _hp_ok(c.op, c.n, ctx.foe_hp):
                return False
        elif k in ("foe_can", "foe_cannot"):
            has = _bench_has(ctx.foe_bench, c.args, pb_roles, c.op, c.n)
            if has != (k == "foe_can"):
                return False
        elif k in ("my_can", "my_cannot"):
            has = _bench_has(ctx.my_bench, c.args, pb_roles, c.op, c.n)
            if has != (k == "my_can"):
                return False
        elif k == "turn":
            if not (ctx.turn == c.n if c.op == "is" else ctx.turn > c.n if c.op == "above" else ctx.turn < c.n):
                return False
        elif k in ("my_spikes", "foe_spikes"):
            have = ctx.my_spikes if k == "my_spikes" else ctx.foe_spikes
            if not (have > c.n if c.op == "above" else have < c.n):
                return False
        elif k == "weather":
            if ctx.weather != c.args[0]:
                return False
        elif k in ("my_sub", "foe_sub"):
            if (ctx.my_sub if k == "my_sub" else ctx.foe_sub) != (c.op == "up"):
                return False
        elif k == "foe_knows":
            if not any(a in ctx.foe_knows for a in c.args):
                return False
        elif k == "foe_not_know":
            if any(a in ctx.foe_knows for a in c.args):
                return False
        elif k == "foe_used":
            if not any(a in ctx.foe_used for a in c.args):
                return False
        elif k == "survive":
            dmg = dict(ctx.foe_dmg)
            ids = list(dmg) if c.args == ("*",) else [a for a in c.args if a in dmg]
            if not ids or any(dmg[i] >= ctx.my_hp for i in ids):   # unknown moves cannot be judged, so the rule does not fire
                return False
        elif k == "foe_bench_hp":
            hps = [hp for _, hp in ctx.foe_bench]
            if c.op == "above":
                if not any(hp > c.n for hp in hps):
                    return False
            elif any(hp >= c.n for hp in hps):
                return False
    return True


def action_bonus(pb: Playbook, dex: Dex, foe_species: str, foe_used: set, kind: str, name: str,
                 target_types=None, my_species: str = "", my_boosts=None, ctx: Optional[PlayCtx] = None,
                 target_hp: Optional[float] = None) -> float:
    """Total bonus from matching rules for one candidate action.
    kind 'move' (name = move id) or 'switch' (name = species, target_types = its types, target_hp = its HP fraction).
    ctx: HP and bench details for the conditions (see PlayCtx)."""
    from .learnbook import learned_bonus
    total = learned_bonus(foe_species, ctx, kind, name)       # what the evolve runs have learned (0 unless learning is active)
    if not pb or not pb.rules:
        return total
    fid = to_id(foe_species)
    for r in pb.rules:
        if not _matches(r.foes, foe_species, pb.roles):
            continue
        if r.mine and not _matches(r.mine, my_species, pb.roles):
            continue
        if r.unless and any(u in foe_used for u in r.unless):
            continue
        if r.conds and not conds_ok(r.conds, pb.roles, my_boosts, ctx, kind, target_hp):
            continue
        if r.kind == "switch_resist":
            if kind == "switch" and target_types:
                if effectiveness(r.args[0], target_types) < 1.0:
                    total += r.bonus
        elif r.kind == "switch_to":
            if kind == "switch" and _matches(r.args, name, pb.roles):
                total += r.bonus
        elif r.kind == "prefer":
            from .playbook_mine import classify_move
            cat = "switch" if kind == "switch" else classify_move(to_id(name))
            if cat == r.args[0]:
                total += r.bonus
        elif r.kind == "use":
            if kind == "move" and to_id(name) in r.args:
                total += r.bonus
        elif r.kind == "avoid":
            if kind == "move" and to_id(name) in r.args:
                total -= abs(r.bonus)
        elif r.kind == "stay":
            if kind == "switch":
                total -= abs(r.bonus)
    return total


# ----------------------------------------------------------------------------- win condition

SETUP = {"swordsdance", "dragondance", "calmmind", "bulkup", "curse", "agility", "bellydrum", "amnesia"}
WALLISH = {"softboiled", "recover", "milkdrink", "moonlight", "morningsun", "synthesis", "wish", "rest"}


def wincon_scores(combatants: list) -> list:
    """[(score, species id), ...] best first. Heuristic: a fast, strong attacker, especially one that can set up or
    that wins through Reversal/Flail, scores high; pure walls and Spikes/status support score low."""
    scored = []
    for c in combatants:
        moves = {to_id(m) for m in c.moves}
        offense = max(c.stats["atk"], c.stats["spa"])
        s = offense / 320.0 + c.stats["spe"] / 450.0
        if moves & SETUP:
            s += 0.55
        if moves & {"reversal", "flail"}:
            s += 0.25
        if moves & {"spikes", "toxic", "willowisp"} and offense < 250:
            s -= 0.3
        if moves & WALLISH and not moves & SETUP and offense < 260:
            s -= 0.35
        if moves & {"explosion", "selfdestruct"} and not moves & SETUP:
            s -= 0.15
        scored.append((s, to_id(c.species)))
    scored.sort(reverse=True)
    return scored


def pick_wincons(combatants: list, n: int = 1) -> tuple:
    """Guess which of our Pokemon wins the game (see wincon_scores). Returns species ids. A heuristic, not a team analysis."""
    scored = wincon_scores(combatants)
    if not scored:
        return ()
    out = [scored[0][1]]
    for s, sid in scored[1:n]:
        if s >= scored[0][0] * 0.9:
            out.append(sid)
    return tuple(out)
