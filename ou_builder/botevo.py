"""Bot evolution: a small population of bot variants whose "personality" numbers (how much they favour attacking,
switching, status, Explosion, how often they mix up, how hard they predict ...) are tuned by selection.

Variants are made from the ordinary bots (greedy, mixup, aggro, stall, tft, setup), play in the arena beside the
other bots, and are ranked by win rate. Variants with at least MIN_GAMES games that rank in the bottom part are retired
and replaced by children of the best ones (one parent with a few numbers nudged, or a blend of two parents).

The population lives in <out_dir>/evolved_bots.json. Variant names are the bot they grew from plus a hex number (greedy00, greedy01 ...) and
the bots log in as BotGreedy00. A variant you like can be copied into brain.py as a permanent bot."""
from __future__ import annotations

import json
import math
import os
import random
from collections import defaultdict
from dataclasses import asdict, fields, replace
from typing import Dict, List, Optional, Tuple

from .brain import PERSONAS, Persona

# field: (lowest, highest, typical nudge)
EVOLVABLE: Dict[str, Tuple[float, float, float]] = {
    "mixup": (0.0, 0.25, 0.04),
    "attack_bias": (0.6, 1.8, 0.12),
    "status_bias": (0.4, 1.6, 0.12),
    "switch_bias": (0.3, 1.6, 0.12),
    "boom_bias": (0.3, 2.0, 0.15),
    "recover_below": (0.2, 0.7, 0.05),
    "noise": (0.0, 0.10, 0.015),
    "explore": (0.0, 0.10, 0.015),
    "predict": (0.0, 0.60, 0.08),
    "follow": (0.85, 1.0, 0.03),           # only used (and only mutated) for scripted bots (Spenser): share of turns that obey the guide
    "rules": (0.0, 1.0, 0.10),             # share of decisions that also obey the universal rules (rules.py); not used by cartridge / scripted bots
    "plan": (0.0, 1.5, 0.12),              # strength of the long-term plan layer (plan.py); not used by cartridge / scripted bots
    "pro_bias": (0.0, 1.5, 0.12),          # how strongly the bot is pulled toward what strong people do in the same spot (mixgov.pro_nudge); not for cartridge / scripted bots
    "cart_mix": (0.3, 1.0, 0.10),          # only used (and only mutated) for variants of a cartridge bot (Noland)
}
# The ordinary bots every evolved variant (greedy00 ...) is made from at the start. Edit this list, or use `evolve --ev-bases a,b,c`.
BASES = ("greedy", "mixup", "aggro", "stall", "tft", "setup", "spenser", "serral", "norman")


def set_bases(names) -> List[str]:
    """Replace the list of bots the evolved variants are made from (unknown names are ignored). Returns the list in force."""
    global BASES
    keep = tuple(n for n in names if n in PERSONAS and n not in BASES_BLOCKED)
    if keep:
        BASES = keep
    return list(BASES)


BASES_BLOCKED = ("lookahead",)      # no game quota / search brain: variants of it would never get judged


def mutable_keys(params: dict) -> List[str]:
    """The numbers a mutation may touch: all of them, except cart_mix for variants that are not cartridge bots and
    follow for variants that are not scripted."""
    return [k for k in EVOLVABLE if (k != "cart_mix" or params.get("cartridge")) and (k != "follow" or params.get("scripted"))
            and (k not in ("rules", "plan", "pro_bias") or not (params.get("cartridge") or params.get("scripted")))]
FILE = "evolved_bots.json"


def _path(out_dir: str) -> str:
    return os.path.join(out_dir, FILE)


def load_bots(out_dir: str) -> dict:
    try:
        d = json.load(open(_path(out_dir), encoding="utf-8"))
    except (OSError, ValueError):
        d = {}
    d.setdefault("active", {})
    d.setdefault("retired", {})
    return d


def save_bots(out_dir: str, d: dict):
    os.makedirs(out_dir, exist_ok=True)
    json.dump(d, open(_path(out_dir), "w", encoding="utf-8"), indent=1)


# Whether child bots keep the one pool team they picked at birth (True) or take a different team every game like their parents (False).
# Set by `evolve --sticky-teams` (the "Child bots keep one team" box on the Overnight page). A bot's saved team is kept either way.
STICKY = False
# Whether child bots keep their parent's team rule (Norman: the pool team closest to 50%; Gary / Palmer / Serral: the best one). Off (the
# default): every child plays the pool like an ordinary bot. Set by `evolve --inherit-team-rule` (the "Child bots inherit their parent's
# team rule" box on the Overnight page).
INHERIT_TEAM_RULE = False


def make_persona(name: str, info: dict) -> Persona:
    base = PERSONAS.get(info.get("base", "greedy")) or PERSONAS["greedy"]
    vals = {k: min(EVOLVABLE[k][1], max(EVOLVABLE[k][0], info["params"][k])) for k in EVOLVABLE if k in info["params"]}
    if "tit_for_tat" in info["params"]:
        vals["tit_for_tat"] = bool(info["params"]["tit_for_tat"])
    vals["fav"] = tuple(info["params"].get("fav") or ())
    if base.script:         # a scripted bot's variants keep its team, its guide and its rule file (they still earn their own avatar)
        return replace(base, name=name, rare_team=False, evolved=True, avatar=info.get("avatar", ""), author="", nick=info.get("nick", ""), **vals)
    keep_rule = INHERIT_TEAM_RULE and (base.best_team or base.even_team)
    return replace(base, name=name, rare_team=False, evolved=True, best_team=base.best_team if keep_rule else False,
                   even_team=base.even_team if keep_rule else False, fixed_team="", avatar=info.get("avatar", ""), author="", nick=info.get("nick", ""),
                   sticky=bool(info.get("sticky", False)) and STICKY and not keep_rule, team_pick=info.get("team", ""), **vals)


def register(bots: dict) -> List[str]:
    """Make the active variants known to the arena (PERSONAS); returns their names."""
    names = sorted(bots["active"])
    for n in names:
        PERSONAS[n] = make_persona(n, bots["active"][n])
    return names


def params_of(p: Persona) -> dict:
    d = {k: round(float(getattr(p, k)), 4) for k in EVOLVABLE}
    d["tit_for_tat"] = bool(p.tit_for_tat)
    d["fav"] = list(p.fav)
    d["cartridge"] = bool(p.cartridge)
    d["scripted"] = bool(p.script)
    return d


def describe(base: str, params: dict) -> str:
    """One line: which ordinary bot it grew from, how its numbers differ from that bot, and its favourite Pokemon."""
    ref = params_of(PERSONAS[base]) if base in PERSONAS else {}
    diffs = [f"{k} {params[k]:g}" for k in EVOLVABLE if k in params and abs(params[k] - ref.get(k, params[k])) >= 0.03]
    if bool(params.get("tit_for_tat")) != bool(ref.get("tit_for_tat")):
        diffs.append(f"tit_for_tat {bool(params.get('tit_for_tat'))}")
    fav = params.get("fav") or []
    return f"from {base}: " + (", ".join(diffs) or "same numbers") + (f"; plays teams with {', '.join(fav)}" if fav else "")


def mutate_fav(params: dict, rng: random.Random, species, chance: float = 0.12) -> List[str]:
    """Rarely give a bot a favourite Pokemon, swap it, or drop it (in place). `species`: names it may pick from."""
    species = list(species or [])
    if not species or rng.random() >= chance:
        return []
    fav = list(params.get("fav") or [])
    r = rng.random()
    if fav and r < 0.3:
        gone = fav.pop(rng.randrange(len(fav)))
        params["fav"] = fav
        return [f"no longer favours {gone}"]
    new = rng.choice(species)
    if new in fav:
        return []
    if len(fav) >= 2:
        fav.pop(0)
    fav.append(new)
    params["fav"] = fav
    return [f"favours {new}"]


def _clamp(k: str, v: float) -> float:
    lo, hi, _ = EVOLVABLE[k]
    return round(min(hi, max(lo, v)), 4)


def _default_of(k: str) -> float:
    f = Persona.__dataclass_fields__.get(k)
    return float(f.default) if f is not None else 0.0


def mutate_params(params: dict, rng: random.Random, strength: float = 1.0, species=None) -> Tuple[dict, List[str]]:
    """Nudge 2-4 numbers (and rarely flip tit_for_tat or change the favourite Pokemon). Returns (new params, what changed)."""
    new = dict(params)
    keys = rng.sample(mutable_keys(new), k=rng.randint(2, 4))
    changed = []
    for k in keys:
        lo, hi, sd = EVOLVABLE[k]
        cur = new.get(k, _default_of(k))                    # bots saved before a number existed do not have it yet
        v = _clamp(k, cur + rng.gauss(0, sd * strength))
        if abs(v - cur) >= 1e-4:
            changed.append(f"{k} {cur:g} -> {v:g}")
            new[k] = v
    if rng.random() < 0.08:
        new["tit_for_tat"] = not new.get("tit_for_tat", False)
        changed.append(f"tit_for_tat -> {new['tit_for_tat']}")
    changed += mutate_fav(new, rng, species)
    return new, changed


def crossover(a: dict, b: dict, rng: random.Random) -> dict:
    """Each number is a random blend of the two parents (tit_for_tat from one of them)."""
    out = {}
    for k in EVOLVABLE:
        w = rng.random()
        out[k] = _clamp(k, w * a.get(k, _default_of(k)) + (1 - w) * b.get(k, _default_of(k)))
    out["cartridge"] = bool(a.get("cartridge"))
    out["scripted"] = bool(a.get("scripted"))
    out["tit_for_tat"] = a.get("tit_for_tat", False) if rng.random() < 0.5 else b.get("tit_for_tat", False)
    out["fav"] = list((a if rng.random() < 0.5 else b).get("fav") or [])
    return out


def persona_scores(games: list) -> Dict[str, Tuple[float, int]]:
    """{persona: (score, games)} over every game logged (a win is 1, a draw 0.5)."""
    out: Dict[str, List[float]] = defaultdict(lambda: [0.0, 0])
    for g in games:
        p = g.get("persona")
        if not p:
            continue
        draw = g.get("result") == "draw" or (g.get("result") is None and g.get("won") is None)
        out[p][0] += 0.5 if draw else (1.0 if g.get("won") else 0.0)
        out[p][1] += 1
    return {k: (v[0], v[1]) for k, v in out.items()}


def rate(score: float, n: int) -> float:
    return (score + 1.0) / (n + 2.0)


def _new_name(bots: dict, base: str) -> str:
    """A newborn is named after the bot it grew from plus a hex counter: greedy00, greedy01 ... greedy0f, greedy10 ..."""
    taken = set(bots["active"]) | set(bots["retired"]) | {n for n, p in PERSONAS.items() if not p.evolved}
    k = 0
    while f"{base}{k:02x}" in taken:
        k += 1
    return f"{base}{k:02x}"


def nick_of(name: str) -> str:
    """Showdown spelling after 'Bot': Greedy00 (Bot + nick must fit 18 characters)."""
    return name[:1].upper() + name[1:]


def seed(bots: dict, pop: int, round_no: int, rng: random.Random, progress=print, species=None, fav_share: float = 0.4) -> List[str]:
    """Add variants of the ordinary bots until `pop` are active. Returns the new names."""
    made = []
    while len(bots["active"]) < pop:
        base = rng.choice([b for b in BASES if b in PERSONAS])
        params, changed = mutate_params(params_of(PERSONAS[base]), rng, 1.5)
        if species and rng.random() < fav_share and not params.get("fav"):
            params["fav"] = [rng.choice(list(species))]
            changed.append(f"favours {params['fav'][0]}")
        name = _new_name(bots, base)
        bots["active"][name] = {"base": base, "nick": nick_of(name), "params": params, "parent": base, "born": round_no,
                                "change": "variant of " + base + ": " + ("; ".join(changed) or "no change")}
        made.append(name)
    return made


def evolve_bots(bots: dict, games: list, pop: int, round_no: int, rng: random.Random, min_games: int = 100,
                keep: float = 0.5, progress=print) -> dict:
    """Retire the weaker variants that have had enough games, then refill to `pop` with children of the stronger ones.
    Returns {"table": [(name, rate, games)], "retired": [...], "born": [...]} for the round summary."""
    sc = persona_scores(games)
    active = sorted(bots["active"])
    table = sorted(((n, rate(*sc.get(n, (0.0, 0))), sc.get(n, (0.0, 0))[1]) for n in active), key=lambda r: -r[1])
    eligible = [r for r in table if r[2] >= min_games]
    k = max(1, math.ceil(len(eligible) * keep)) if eligible else 0
    losers = [r[0] for r in eligible[k:]] if len(eligible) >= 2 else []
    for n in losers:
        info = bots["active"].pop(n)
        info["retired_round"] = round_no
        info["final"] = {"rate": round(rate(*sc.get(n, (0.0, 0))), 3), "games": sc.get(n, (0.0, 0))[1]}
        bots["retired"][n] = info
    parents = [r[0] for r in table if r[0] in bots["active"] and r[2] >= min(min_games, 30)] or \
              [r[0] for r in table if r[0] in bots["active"]]
    parents = parents[:max(2, (len(parents) + 1) // 2)]
    born = []
    while len(bots["active"]) < pop:
        pairs = [p for p in parents if bool(bots["active"][p]["params"].get("scripted")) == False]
        if len(parents) >= 2 and rng.random() < 0.3 and len(pairs) == len(parents):
            pa, pb = rng.sample(parents, 2)
            params = crossover(bots["active"][pa]["params"], bots["active"][pb]["params"], rng)
            params, changed = mutate_params(params, rng, 0.5)
            info = {"base": bots["active"][pa]["base"], "params": params, "parent": f"{pa} x {pb}", "born": round_no,
                    "change": f"blend of {pa} and {pb}" + ("; " + "; ".join(changed) if changed else "")}
        elif parents:
            pa = rng.choice(parents)
            params, changed = mutate_params(bots["active"][pa]["params"], rng)
            info = {"base": bots["active"][pa]["base"], "params": params, "parent": pa, "born": round_no,
                    "change": f"child of {pa}: " + ("; ".join(changed) or "no change")}
        else:
            born += seed(bots, pop, round_no, rng, progress)
            break
        name = _new_name(bots, info["base"])
        info["nick"] = nick_of(name)
        bots["active"][name] = info
        born.append(name)
    return {"table": table, "retired": losers, "born": born}


def summary_lines(res: dict, bots: dict, games: list, base_names: List[str]) -> List[str]:
    sc = persona_scores(games)
    lines = ["", "## Bot evolution", "",
             "| Bot | Games | Win % | Made from | Change |", "|---|---|---|---|---|"]
    for n, r, g in res["table"]:
        info = bots["active"].get(n) or bots["retired"].get(n) or {}
        tag = " (retired)" if n in res["retired"] else ""
        lines.append(f"| {n}{tag} | {g} | {100 * r:.0f}% | {info.get('parent', '')} | {info.get('change', '')} |")
    if res["born"]:
        lines += ["", "New this round: " + ", ".join(f"{n} ({bots['active'][n]['change']})" for n in res["born"])]
    ref = [(n, sc.get(n, (0.0, 0))) for n in base_names if n not in bots["active"] and n in sc]
    if ref:
        lines += ["", "For comparison, the ordinary bots (all games so far): " +
                  ", ".join(f"{n} {100 * rate(*v):.0f}% ({v[1]})" for n, v in sorted(ref, key=lambda x: -rate(*x[1])))]
    return lines


def pool_species(pool, min_teams: int = 3) -> List[str]:
    """Species that appear in at least `min_teams` of the (name, text) teams: safe picks for a favourite."""
    from collections import Counter
    from .sets import parse_team
    c = Counter()
    for _, text in pool:
        try:
            c.update({st.species for st in parse_team(text)})
        except Exception:
            pass
    return sorted(k for k, v in c.items() if v >= min_teams)
