"""Viability lab: are lesser-used Pokemon better than their usage says?

The question is answered with SLOT SWAPS on proven teams, played on the live Showdown server (real mechanics: Substitute, Taunt,
screens, Baton Pass ... which is often exactly what a lesser-used Pokemon is good for):

  1. THE MODERN META. Teams from your team dumps / pool / examples that carry a year >= `since` in their title ("[2025] ...", default 2022),
     plus the Slop sample team. Usage comes from replays_pro (team sides that showed the Pokemon, replays uploaded since `since`).
  2. GAUNTLET and HOSTS. Two disjoint sets of modern teams, each chosen to be as different from each other as possible (species overlap),
     starting from the most "meta" team. Hosts are the proven teams the candidates get tried in; the gauntlet is who everyone plays.
  3. CANDIDATES. Every legal, fully evolved Pokemon that the compendium lists for a role (OU and Non-OU) or that real teams / the set
     library have a set for, whose modern usage is under `max_usage` (default 3%), plus any you name. Sets come from (in order):
     data/lab_sets.txt (yours), real teams (the most common set seen), the set library, usage stats.
  4. SLOT SWAP. In each host the candidate replaces the member whose JOB is most like its own: compendium roles, what its moves do
     (Spikes, spin, phazing, recovery, setup, status, Explosion), physical / special, typing. The lead stays the lead slot.
  5. PAIRED GAMES. The original host and every swapped version play every gauntlet team the same number of times, with the same pilot
     bot on both sides. The score of a candidate is the average win-rate difference (swapped minus original) over all host / gauntlet
     pairs, with a standard error. Being "as good as" the meta Pokemon it replaced is already a finding.

Caveats printed in every report: the bots are the pilots (a Pokemon whose value is in subtle play may be underrated), the candidate
plays one set in one slot, and a few hundred games still leave several percentage points of noise.

Commands: `python -m ou_builder lab plan|run|report|usage` (see HOW_TO_RUN.txt). `--sim` runs the offline simulator instead of the server:
only for a quick smoke test, it has no Substitute / Taunt / screens / Baton Pass.
"""
from __future__ import annotations

import glob
import json
import math
import os
import random
import re
import time
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field
from typing import Dict, List, Optional, Tuple

from .ids import to_id
from .sets import PokemonSet, format_team, parse_team

LAB_DIR = os.path.join("runs", "lab")
YEAR = re.compile(r"\[(20\d\d)\]")
# Gen 3 OU bans (Showdown's validator is the final word when it is available)
UBERS = {"mewtwo", "mew", "lugia", "hooh", "kyogre", "groudon", "rayquaza", "latios", "latias", "deoxys", "deoxysattack",
         "deoxysdefense", "deoxysspeed", "wobbuffet", "wynaut"}
CONTROL_X = 2                    # the original hosts play twice as many games: every swapped version of a host is compared with them
MIN_SIDES = 200                  # fewer replay team sides than this: usage is taken from the modern teams instead
MIN_BST = 420                    # below this a "candidate" is almost always an unevolved Pokemon
SETUP = {"swordsdance", "dragondance", "calmmind", "bulkup", "curse", "agility", "amnesia", "bellydrum", "irondefense", "cosmicpower"}
RECOVERY = {"recover", "softboiled", "milkdrink", "slackoff", "moonlight", "morningsun", "synthesis", "rest", "wish"}
STATUS = {"toxic", "thunderwave", "willowisp", "stunspore", "glare", "spore", "sleeppowder", "hypnosis", "lovelykiss", "sing",
          "leechseed", "yawn"}
PHAZE = {"roar", "whirlwind", "haze"}
BOOM = {"explosion", "selfdestruct"}


# ----------------------------------------------------------------------------- team sources
@dataclass
class TeamRec:
    name: str
    text: str
    year: int = 0                # 0 = no year in the title
    source: str = ""

    @property
    def species(self) -> List[str]:
        return [to_id(s.species) for s in parse_team(self.text)]


def _year(name: str) -> int:
    m = YEAR.search(name or "")
    return int(m.group(1)) if m else 0


def load_teams(root: str = ".") -> List[TeamRec]:
    """Every team we can find, de-duplicated (same species and moves = same team): the pool (teams/), your dumps (TeamDumps/*.txt,
    data/teamdump.txt, examples/teamdump.txt) and examples/lab/*.txt (the Slop sample, the historic thread teams)."""
    from .teamdump import split_dump
    out: List[TeamRec] = []
    seen = set()

    def add(name, text, source):
        try:
            mons = parse_team(text)
        except Exception:
            return
        if len(mons) != 6:
            return
        sig = tuple(sorted((to_id(s.species), tuple(sorted(to_id(m) for m in s.moves))) for s in mons))
        if sig in seen:
            return
        seen.add(sig)
        out.append(TeamRec(name, format_team(mons), _year(name), source))

    for p in sorted(glob.glob(os.path.join(root, "teams", "*.txt"))):
        add(os.path.splitext(os.path.basename(p))[0], open(p, encoding="utf-8", errors="replace").read(), "pool")
    dumps = sorted(glob.glob(os.path.join(root, "TeamDumps", "*.txt"))) + [os.path.join(root, "data", "teamdump.txt"),
                                                                           os.path.join(root, "examples", "teamdump.txt")]
    dumps += sorted(p for p in glob.glob(os.path.join(root, "examples", "lab", "*.txt")) if not p.endswith("lab_sets.txt"))
    for p in dumps:
        if not os.path.isfile(p):
            continue
        text = open(p, encoding="utf-8", errors="replace").read()
        if "===" in text:
            for name, t in split_dump(text, any_format=False):
                add(name, t, os.path.basename(p))
        else:
            add(os.path.splitext(os.path.basename(p))[0], text, os.path.basename(p))
    return out


def modern(teams: List[TeamRec], since: int) -> List[TeamRec]:
    return [t for t in teams if t.year >= since]


# ----------------------------------------------------------------------------- usage from replays_pro
def mine_usage(root: str = ".", since: int = 2022, cache: bool = True) -> Tuple[Dict[str, float], int]:
    """({species id: share of team sides that showed it}, team sides counted) from replays_pro/*.json uploaded in or after `since`.
    Only Pokemon that came out are seen (Gen 3 has no team preview), so a Pokemon that stays in the back is slightly undercounted."""
    folder = os.path.join(root, "replays_pro")
    files = sorted(glob.glob(os.path.join(folder, "*.json")))
    key = f"{since}:{len(files)}:{int(max((os.path.getmtime(f) for f in files), default=0))}"
    cpath = os.path.join(root, LAB_DIR, "usage.json")
    if cache and os.path.exists(cpath):
        try:
            with open(cpath, encoding="utf-8") as fh:
                c = json.load(fh)
            if c.get("key") == key:
                return c["usage"], c["sides"]
        except (OSError, ValueError):
            pass
    t0 = time.mktime((since, 1, 1, 0, 0, 0, 0, 0, -1)) if since else 0
    counts, sides = Counter(), 0
    for f in files:
        try:
            with open(f, encoding="utf-8") as fh:
                d = json.load(fh)
        except (OSError, ValueError):
            continue
        if not isinstance(d, dict) or d.get("formatid", "gen3ou") != "gen3ou" or (d.get("uploadtime") or 0) < t0:
            continue
        seen = {"p1": set(), "p2": set()}
        for line in (d.get("log") or "").splitlines():
            if line.startswith(("|switch|", "|drag|", "|replace|")):
                p = line.split("|")
                if len(p) > 3:
                    seen.setdefault(p[2][:2], set()).add(to_id(p[3].split(",")[0]))
        for s in seen.values():
            if s:
                sides += 1
                counts.update(s)
    usage = {k: v / sides for k, v in counts.items()} if sides else {}
    if cache:
        try:
            os.makedirs(os.path.dirname(cpath), exist_ok=True)
            with open(cpath, "w", encoding="utf-8") as fh:
                json.dump({"key": key, "usage": usage, "sides": sides}, fh)
        except OSError:
            pass
    return usage, sides


def team_usage(usage: Dict[str, float], teams: List[TeamRec]) -> Dict[str, float]:
    """Fallback usage when there are no replays: share of the modern teams that carry the species."""
    c = Counter(s for t in teams for s in set(t.species))
    return {k: v / max(1, len(teams)) for k, v in c.items()}


# ----------------------------------------------------------------------------- choosing teams
def _jaccard(a, b) -> float:
    a, b = set(a), set(b)
    return len(a & b) / max(1, len(a | b))


def pick_diverse(teams: List[TeamRec], n: int, usage: Dict[str, float], exclude=()) -> List[TeamRec]:
    """n teams, as different from each other as possible: start from the most 'meta' team (highest summed usage), then repeatedly add the
    team whose closest already-picked team is the least similar (ties: more meta)."""
    pool = [t for t in teams if t.name not in set(exclude)]
    if not pool or n <= 0:
        return []
    meta = lambda t: sum(usage.get(s, 0.0) for s in t.species)
    pool.sort(key=lambda t: (-meta(t), t.name))
    picked = [pool.pop(0)]
    while pool and len(picked) < n:
        best = max(pool, key=lambda t: (-max(_jaccard(t.species, p.species) for p in picked), meta(t), t.name))
        pool.remove(best)
        picked.append(best)
    return picked


# ----------------------------------------------------------------------------- candidates and their sets
@dataclass
class Candidate:
    species: str
    sets: List[str]                  # Showdown text of each set to try
    usage: float = 0.0
    why: str = ""


def _set_key(s: PokemonSet):
    return tuple(sorted(to_id(m) for m in s.moves))


def sets_from_teams(teams: List[TeamRec]) -> Dict[str, List[PokemonSet]]:
    """{species id: [sets, most common move-set first]} from real teams (the same four moves count as one set)."""
    by = defaultdict(Counter)
    example = {}
    for t in teams:
        for s in parse_team(t.text):
            k = (to_id(s.species), _set_key(s))
            by[k[0]][k[1]] += 1
            example.setdefault(k, s)
    return {sid: [example[(sid, mk)] for mk, _ in c.most_common()] for sid, c in by.items()}


def user_sets(root: str = ".") -> Dict[str, List[PokemonSet]]:
    """Sets you want tried: data/lab_sets.txt (yours) first, then examples/lab/lab_sets.txt (shipped: sets from guides)."""
    out = defaultdict(list)
    for p in (os.path.join(root, "data", "lab_sets.txt"), os.path.join(root, "examples", "lab", "lab_sets.txt")):
        if os.path.exists(p):
            with open(p, encoding="utf-8", errors="replace") as fh:
                for s in parse_team(fh.read()):
                    out[to_id(s.species)].append(s)
    return out


def legal_species(dex, sid: str) -> bool:
    if sid in UBERS or not dex.has_species(sid):
        return False
    try:
        bst = sum(dex.get_species(sid)["baseStats"].values())
    except Exception:
        return False
    return bst >= MIN_BST or sid in ("dugtrio", "smeargle", "ninjask")


def pick_candidates(dex, usage: Dict[str, float], teams: List[TeamRec], roles=None, lib=None, stats=None, max_usage: float = 0.03,
                    names=(), auto: int = 12, sets_per: int = 1, root: str = ".") -> List[Candidate]:
    """Named candidates first (any usage), then the automatic ones: lesser-used Pokemon with a role in the compendium or a real set,
    ranked by how many roles the compendium gives them and how much real teams (any era) used them."""
    team_sets = sets_from_teams(teams)
    mine = user_sets(root)

    def sets_for(sid) -> List[str]:
        got = []
        for src in (mine.get(sid, []), team_sets.get(sid, []), (lib.sets_for(sid) if lib else [])):
            for s in src:
                if len(got) >= sets_per:
                    break
                if s.moves and _set_key(s) not in {_set_key(parse_team(g)[0]) for g in got}:
                    got.append(s.to_options_text() if s.has_options else format_team([s]))   # options are settled per host
        if not got and stats is not None:
            e = stats.get(sid)
            if e is not None:
                try:
                    from .stats_sets import standard_set
                    got.append(format_team([standard_set(e)]))
                except Exception:
                    pass
        return got

    out, seen = [], set()
    for n in names:
        sid = to_id(n)
        if not sid or sid in seen:
            continue
        seen.add(sid)
        if not dex.has_species(sid):
            continue
        ss = sets_for(sid)
        out.append(Candidate(dex.get_species(sid)["name"], ss, usage.get(sid, 0.0), "named" + ("" if ss else " (no set found: add one to data/lab_sets.txt)")))
    if auto <= 0:
        return out
    role_n = {}
    if roles is not None:
        idx = roles.role_index()[0]
        role_n = {sid: len(r) for sid, r in idx.items()}
    era_use = Counter(s for t in teams for s in set(t.species))
    vrel, vrank = vr_maps(root)
    pool = set(role_n) | set(team_sets) | (set(lib.by_species) if lib else set()) | set(vrel)
    ranked = []
    for sid in pool:
        if sid in seen or not legal_species(dex, sid) or usage.get(sid, 0.0) >= max_usage:
            continue
        if vrel.get(sid, 0.0) >= VR_TOP:
            continue                                   # the players already rank it near the top: nothing to discover
        ss = sets_for(sid)
        if not ss:
            continue
        # the players' "relevant but not top" list counts most (a VR relevance of 0.3 is worth 12 points: as much as 6 roles)
        ranked.append((-(role_n.get(sid, 0) * 2 + min(era_use.get(sid, 0), 10) + VR_WEIGHT * vrel.get(sid, 0.0)), sid, ss))
    ranked.sort()
    for score, sid, ss in ranked[:auto]:
        vr_txt = f"; VR #{vrank[sid]} (relevance {vrel[sid]:.2f})" if sid in vrank else "; not in the VR"
        out.append(Candidate(dex.get_species(sid)["name"], ss, usage.get(sid, 0.0),
                             f"{role_n.get(sid, 0)} compendium roles, on {era_use.get(sid, 0)} known teams{vr_txt}"))
    return out


VR_TOP = 0.6           # VR relevance at or above this: already rated highly by the players, not a lab candidate
VR_WEIGHT = 40.0       # points per unit of VR relevance in the automatic candidate ranking


def vr_maps(root: str = "."):
    """(species id -> current VR relevance, species id -> current VR rank); empty without data/vr."""
    try:
        from . import vr
        rounds = vr.cached(root)
        return vr.current_relevance(rounds), vr.current_rank(rounds)
    except Exception:
        return {}, {}


# ----------------------------------------------------------------------------- which slot does a candidate take?
def features(s: PokemonSet, dex, roles=None) -> dict:
    moves = {to_id(m) for m in s.moves}
    phys = spec = 0
    for m in moves:
        try:
            mv = dex.get_move(m)
        except KeyError:
            continue
        if mv.get("category") == "Physical":
            phys += 1
        elif mv.get("category") == "Special":
            spec += 1
    jobs = set()
    if "spikes" in moves:
        jobs.add("spikes")
    if "rapidspin" in moves:
        jobs.add("spin")
    if moves & PHAZE:
        jobs.add("phaze")
    if moves & RECOVERY:
        jobs.add("recovery")
    if moves & SETUP:
        jobs.add("setup")
    if moves & STATUS:
        jobs.add("status")
    if moves & BOOM:
        jobs.add("boom")
    if "batonpass" in moves:
        jobs.add("pass")
    try:
        types = set(dex.get_species(s.species)["types"])
    except Exception:
        types = set()
    att = "phys" if phys > spec else "spec" if spec > phys else "mixed"
    return {"roles": roles.role_ids(s.species) if roles is not None else set(), "jobs": jobs, "att": att, "types": types}


def slot_scores(host: List[PokemonSet], cand: PokemonSet, dex, roles=None) -> List[Tuple[float, int]]:
    """[(similarity, slot index)] best first. Roles count most, then what the moves do, then attack category, then typing."""
    fc = features(cand, dex, roles)
    out = []
    for i, s in enumerate(host):
        f = features(s, dex, roles)
        sc = 2.0 * _jaccard(fc["roles"], f["roles"]) + 1.5 * _jaccard(fc["jobs"], f["jobs"])
        sc += 0.5 if fc["att"] == f["att"] else 0.0
        sc += 0.3 * _jaccard(fc["types"], f["types"])
        # never take away the team's only spiker / spinner unless the candidate does that job too
        for job in ("spikes", "spin"):
            if job in f["jobs"] and job not in fc["jobs"] and sum(job in features(x, dex, roles)["jobs"] for x in host) == 1:
                sc -= 1.0
        out.append((round(sc, 3), i))
    return sorted(out, key=lambda x: (-x[0], x[1]))


def swap(host_text: str, cand_text: str, slot: int, threats=None, dex=None) -> str:
    """The host with the candidate in `slot`. A candidate set with Smogon options ("Surf / Hydro Pump") gets the options that suit this
    host (setopts.py) when the meta threats are known, else its first options."""
    mons = parse_team(host_text)
    mons[slot] = parse_team(cand_text)[0]
    if threats and dex is not None and mons[slot].has_options:
        try:
            from .setopts import resolve_team
            mons = resolve_team(mons, threats, dex, skip={j for j in range(len(mons)) if j != slot})
        except Exception:
            pass
    return format_team(mons)


# ----------------------------------------------------------------------------- the plan
@dataclass
class Plan:
    name: str
    since: int
    pilot: str
    games: int                                   # games per (team, gauntlet team) pair
    gauntlet: List[dict] = field(default_factory=list)       # {name, text}
    hosts: List[dict] = field(default_factory=list)          # {id, name, text}
    variants: List[dict] = field(default_factory=list)       # {id, host, candidate, set, slot, replaced, similarity, text}
    candidates: List[dict] = field(default_factory=list)     # {species, usage, why, sets}
    usage_sides: int = 0
    notes: List[str] = field(default_factory=list)

    def teams(self) -> Dict[str, str]:
        """{team id: text} for every team the pilot plays (hosts and variants)."""
        d = {h["id"]: h["text"] for h in self.hosts}
        d.update({v["id"]: v["text"] for v in self.variants})
        return d

    def save(self, folder: str):
        os.makedirs(folder, exist_ok=True)
        json.dump(asdict(self), open(os.path.join(folder, "plan.json"), "w", encoding="utf-8"), indent=1)

    @classmethod
    def load(cls, folder: str) -> "Plan":
        return cls(**json.load(open(os.path.join(folder, "plan.json"), encoding="utf-8")))

    def total_games(self) -> int:
        return (len(self.variants) + CONTROL_X * len(self.hosts)) * len(self.gauntlet) * self.games


def make_plan(dex, name: str, root: str = ".", since: int = 2022, n_hosts: int = 6, n_gauntlet: int = 12, games: int = 4,
              candidates=(), auto: int = 12, max_usage: float = 0.03, sets_per: int = 1, slots: int = 1, pilot: str = "norman",
              roles=None, lib=None, stats=None, validate=None, hosts_named=(), rng_seed: int = 1) -> Plan:
    teams = load_teams(root)
    mod = modern(teams, since)
    usage, sides = mine_usage(root, since)
    plan = Plan(name=name, since=since, pilot=pilot, games=games, usage_sides=sides)
    if sides < MIN_SIDES:
        usage = team_usage(usage, mod)
        plan.notes.append(f"Only {sides} replays_pro team sides from {since} on: usage is the share of modern teams that carry each Pokemon.")
    if validate:
        ok = []
        for t in mod:
            r, _ = validate(t.text)
            if r is not False:
                ok.append(t)
        if len(ok) < len(mod):
            plan.notes.append(f"{len(mod) - len(ok)} modern team(s) failed Showdown's check and were left out.")
        mod = ok
    if len(mod) < 4:
        raise SystemExit(f"Only {len(mod)} teams from {since} or later were found (titles need a year like [2025]). Lower --since or add dumps.")
    named = [t for t in mod if any(to_id(h) and to_id(h) in to_id(t.name) for h in hosts_named)]
    gauntlet = pick_diverse(mod, n_gauntlet, usage, exclude=[t.name for t in named])
    rest = [t for t in mod if t.name not in {g.name for g in gauntlet}]
    hosts = named + pick_diverse(rest, max(0, n_hosts - len(named)), usage, exclude=[t.name for t in named])
    plan.gauntlet = [{"name": t.name, "text": t.text} for t in gauntlet]
    plan.hosts = [{"id": f"H{i + 1:02d}", "name": t.name, "text": t.text} for i, t in enumerate(hosts)]
    cands = pick_candidates(dex, usage, teams, roles, lib, stats, max_usage, candidates, auto, sets_per, root)
    threats = None
    if stats is not None:
        try:
            from .core_builder import pick_threats
            threats = pick_threats(dex, stats, 20, set(), lib)
        except Exception:
            threats = None
    plan.candidates = [{"species": c.species, "usage": round(c.usage, 4), "why": c.why, "sets": c.sets} for c in cands]
    for h in plan.hosts:
        host_sets = parse_team(h["text"])
        host_ids = [to_id(s.species) for s in host_sets]
        for c in cands:
            if to_id(c.species) in host_ids:
                continue                                     # Species Clause: the host already has it
            for k, st in enumerate(c.sets):
                cs = parse_team(st)[0]
                for sim_score, slot in slot_scores(host_sets, cs, dex, roles)[:slots]:
                    text = swap(h["text"], st, slot, threats, dex)
                    if validate:
                        r, msgs = validate(text)
                        if r is False:
                            plan.notes.append(f"{c.species} set {k + 1} in {h['id']} slot {slot + 1} rejected by Showdown: {msgs[:1]}")
                            continue
                    plan.variants.append({"id": f"{h['id']}+{to_id(c.species)}#{k + 1}@{slot + 1}", "host": h["id"], "candidate": c.species,
                                          "set": k + 1, "slot": slot + 1, "replaced": host_sets[slot].species,
                                          "similarity": sim_score, "text": text})
    return plan


# ----------------------------------------------------------------------------- jobs and results
def results_path(folder: str) -> str:
    return os.path.join(folder, "games.jsonl")


def load_results(folder: str) -> List[dict]:
    out = []
    p = results_path(folder)
    if os.path.exists(p):
        for line in open(p, encoding="utf-8"):
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if r.get("persona") == "labpilot" or r.get("lab"):
                out.append(r)
    return out


def jobs_left(plan: Plan, done: List[dict], seed: int = 1) -> List[Tuple[str, str]]:
    """[(team id, gauntlet team name)] still to play. Ordered in passes (every pair once, then every pair a second time ...), shuffled
    inside a pass, so stopping early leaves every team with about the same number of games."""
    have = Counter((r.get("team"), r.get("opp_team")) for r in done)
    teams = list(plan.teams())
    hosts = {h["id"] for h in plan.hosts}
    gnames = [g["name"] for g in plan.gauntlet]
    rng = random.Random(seed)
    out = []
    for k in range(plan.games):
        pass_jobs = []
        for t in teams:
            mult = CONTROL_X if t in hosts else 1
            for g in gnames:
                extra = (k + 1) * mult - have[(t, g)]
                pass_jobs.extend([(t, g)] * max(0, extra))
                have[(t, g)] += max(0, extra)
        rng.shuffle(pass_jobs)
        out.extend(pass_jobs)
    return out


def _cell(rs) -> Tuple[float, int]:
    n = len(rs)
    if not n:
        return 0.0, 0
    w = sum(1.0 if r.get("result") == "win" else 0.5 if r.get("result") == "draw" else 0.0 for r in rs)
    return w / n, n


def score(plan: Plan, done: List[dict]) -> List[dict]:
    """One row per candidate (and set): average (swapped - original) win rate over host / gauntlet pairs, its standard error, and the
    per-host detail."""
    by = defaultdict(list)
    for r in done:
        by[(r.get("team"), r.get("opp_team"))].append(r)
    gnames = [g["name"] for g in plan.gauntlet]
    rows = []
    groups = defaultdict(list)
    for v in plan.variants:
        groups[(v["candidate"], v["set"])].append(v)
    use = {c["species"]: c["usage"] for c in plan.candidates}
    for (cand, setno), vs in groups.items():
        diffs, var, games, per_host = [], 0.0, 0, []
        wr_all = []
        for v in vs:
            hd, hn = [], 0
            for g in gnames:
                pv, nv = _cell(by[(v["id"], g)])
                pc, nc = _cell(by[(v["host"], g)])
                if nv == 0 or nc == 0:
                    continue
                d = pv - pc
                diffs.append(d)
                hd.append(d)
                var += 0.25 / nv + 0.25 / nc                 # the binomial worst case: a 1-game cell has no usable variance of its own
                games += nv
                hn += nv
                wr_all.append(pv)
            if hd:
                per_host.append({"host": v["host"], "replaced": v["replaced"], "slot": v["slot"], "delta": sum(hd) / len(hd), "games": hn})
        if not diffs:
            rows.append({"candidate": cand, "set": setno, "delta": None, "se": None, "games": 0, "per_host": [], "usage": use.get(cand, 0.0)})
            continue
        k = len(diffs)
        mean = sum(diffs) / k
        se = math.sqrt(max(var, 1e-9)) / k
        rows.append({"candidate": cand, "set": setno, "delta": mean, "se": se, "z": mean / se if se > 0 else 0.0, "games": games,
                     "winrate": sum(wr_all) / len(wr_all), "per_host": per_host, "usage": use.get(cand, 0.0)})
    rows.sort(key=lambda r: (r["delta"] is None, -(r["delta"] or 0.0)))
    return rows


def verdict(row: dict) -> str:
    if row.get("delta") is None:
        return "no games yet"
    z = row["z"]
    if z >= 2.0:
        return "BETTER than what it replaced"
    if z >= 1.0:
        return "probably better (needs more games)"
    if z > -1.0:
        return "as good as what it replaced"
    if z > -2.0:
        return "probably worse"
    return "worse than what it replaced"


def report(plan: Plan, done: List[dict]) -> str:
    rows = score(plan, done)
    host_wr = {}
    by_team = defaultdict(list)
    for r in done:
        by_team[r.get("team")].append(r)
    for h in plan.hosts:
        host_wr[h["id"]] = _cell(by_team[h["id"]])
    played = len(done)
    lines = [f"# Viability lab: {plan.name}", "",
             f"Meta: teams from {plan.since} on; usage from {plan.usage_sides} replays_pro team sides. Pilot (both sides): {plan.pilot}. "
             f"Games: {played} of {plan.total_games()} planned ({plan.games} per team / gauntlet pair).", "",
             "Score = average over host x gauntlet pairs of (win rate of the host WITH the candidate - win rate of the original host).",
             "+5% means the swapped team won 5 percentage points more often than the original. se = standard error; |delta| < 2 se is noise.",
             "", "## Candidates", "",
             "VR = the players' current Viability Ranking (data/vr; '-' = they do not rank it).", "",
             "| candidate | set | modern usage | VR | delta | se | verdict | games | in (host: replaced, delta) |",
             "|---|---|---|---|---|---|---|---|---|"]
    _, vrank = vr_maps(plan.root if getattr(plan, "root", "") else ".")
    for r in rows:
        vrs = f"#{vrank[to_id(r['candidate'])]}" if to_id(r["candidate"]) in vrank else "-"
        if r["delta"] is None:
            lines.append(f"| {r['candidate']} | {r['set']} | {r['usage']:.1%} | {vrs} | - | - | no games yet | 0 | |")
            continue
        hosts = "; ".join(f"{h['host']}: {h['replaced']} {h['delta']:+.0%}" for h in r["per_host"])
        lines.append(f"| {r['candidate']} | {r['set']} | {r['usage']:.1%} | {vrs} | {r['delta']:+.1%} | {r['se']:.1%} | {verdict(r)} | {r['games']} | {hosts} |")
    lines += ["", "## Hosts (original teams)", "", "| id | team | win rate vs the gauntlet | games |", "|---|---|---|---|"]
    for h in plan.hosts:
        wr, n = host_wr[h["id"]]
        lines.append(f"| {h['id']} | {h['name']} | {wr:.0%} | {n} |")
    lines += ["", "## Gauntlet", ""] + [f"- {g['name']}" for g in plan.gauntlet]
    lines += ["", "## Candidate sets", ""]
    for c in plan.candidates:
        lines.append(f"### {c['species']}  (modern usage {c['usage']:.1%}; {c['why']})")
        for k, s in enumerate(c["sets"], 1):
            lines += [f"set {k}:", "```", s.strip(), "```"]
    if plan.notes:
        lines += ["", "## Notes", ""] + [f"- {n}" for n in plan.notes]
    lines += ["", "## Caveats", "",
              "- The bots pilot every team. A Pokemon whose value is in careful play (prediction, timing) can be underrated, one the bots",
              "  happen to play well overrated. Read a few replays of the top candidates before believing them.",
              "- One set in one slot per host. A different set, slot or teammates can change the answer.",
              "- Noise: with ~200 games per candidate the standard error is about 3-5 points. Re-run with more games for anything close."]
    return "\n".join(lines) + "\n"


# ----------------------------------------------------------------------------- running the games
def run_sim(plan: Plan, folder: str, dex, max_games: int = 0, seed: int = 1, progress=print) -> int:
    """Offline simulator (smoke test only: no Substitute / Taunt / screens / Baton Pass)."""
    from .brain import PERSONAS
    from .sim import Battle, brain_player
    teams = plan.teams()
    gtext = {g["name"]: g["text"] for g in plan.gauntlet}
    todo = jobs_left(plan, load_results(folder), seed)
    if max_games:
        todo = todo[:max_games]
    rng = random.Random(seed)
    os.makedirs(folder, exist_ok=True)
    n = 0
    with open(results_path(folder), "a", encoding="utf-8") as fh:
        for tid, gname in todo:
            r = random.Random(rng.random())
            p0 = brain_player(dex, PERSONAS[plan.pilot], random.Random(r.random()))
            p1 = brain_player(dex, PERSONAS[plan.pilot], random.Random(r.random()))
            if r.random() < 0.5:
                w = Battle(dex, teams[tid], gtext[gname], p0, p1, r).run().winner
            else:
                w = {0: 1, 1: 0, -1: -1}[Battle(dex, gtext[gname], teams[tid], p1, p0, r).run().winner]
            res = "win" if w == 0 else "loss" if w == 1 else "draw"
            fh.write(json.dumps({"lab": plan.name, "sim": True, "persona": "labpilot", "team": tid, "opp_team": gname, "result": res}) + "\n")
            n += 1
            if progress and n % 50 == 0:
                progress(f"  {n}/{len(todo)} games")
    return n


def run_live(plan: Plan, folder: str, dex, usage=None, workers: int = 3, max_games: int = 0, seed: int = 1, battle_format: str = "gen3ou",
             save_replays: bool = False, stop_path: str = "", deadline: float = 0.0, progress=print) -> int:
    """Play the plan's remaining games on the local Showdown server: `workers` pairs of bots (BotLab<i>a = the pilot, BotLab<i>b = the
    gauntlet side) play in parallel. Every finished game is appended to games.jsonl at once, so the run can be stopped and resumed."""
    import asyncio
    from poke_env import AccountConfiguration
    from .agents import Context, player_class
    from .brain import PERSONAS
    Agent = player_class()
    teams = plan.teams()
    gtext = {g["name"]: g["text"] for g in plan.gauntlet}
    todo = jobs_left(plan, load_results(folder), seed)
    if max_games:
        todo = todo[:max_games]
    if not todo:
        return 0
    os.makedirs(folder, exist_ok=True)
    log = results_path(folder)
    rdir = os.path.join(folder, "replays") if save_replays else False
    rng = random.Random(seed)
    persona = PERSONAS[plan.pilot]
    first = next(iter(teams.values()))
    pairs = []
    stamp = str(int(time.time()) % 1000)
    for i in range(max(1, workers)):
        a = Agent(Context(dex, first, usage, persona, random.Random(rng.random())), log_path=log, label="labpilot",
                  account_configuration=AccountConfiguration(f"BotLab{stamp}{i}a"[:18], None), battle_format=battle_format, team=first,
                  save_replays=rdir, max_concurrent_battles=1)
        b = Agent(Context(dex, first, usage, persona, random.Random(rng.random())), log_path=None, label="labfoe",
                  account_configuration=AccountConfiguration(f"BotLab{stamp}{i}b"[:18], None), battle_format=battle_format, team=first,
                  save_replays=False, max_concurrent_battles=1)
        pairs.append((a, b))
    queue = list(todo)
    played = [0]
    t0 = time.time()

    def stop() -> bool:
        return bool((stop_path and os.path.exists(stop_path)) or (deadline and time.time() > deadline))

    async def worker(a, b):
        while queue and not stop():
            tid, gname = queue.pop(0)
            for ag, name, text in ((a, tid, teams[tid]), (b, gname, gtext[gname])):
                ag.update_team(text)
                ag.ctx.set_team(text)
                ag.team_name = name
            try:
                await asyncio.wait_for(a.battle_against(b, n_battles=1), timeout=1200)
            except asyncio.TimeoutError:
                progress(f"  a game {tid} vs {gname} took over 20 minutes; skipped (it will be retried on the next run)")
                continue
            played[0] += 1
            if progress and played[0] % 20 == 0:
                rate = played[0] / max(1.0, time.time() - t0) * 3600
                progress(f"  {played[0]}/{len(todo)} games ({rate:.0f} per hour)")

    async def main():
        await asyncio.gather(*(worker(a, b) for a, b in pairs))

    asyncio.run(main())
    return played[0]
