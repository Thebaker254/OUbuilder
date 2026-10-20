"""Counter-meta building: look at the teams actually present on the LOCAL ladder (the arena's team pool
plus the teams human players brought, as revealed in replays), blend them into the Smogon usage
data, and build a team aimed at beating *that* field.

Why blend instead of replace: a handful of local teams is a tiny, noisy sample, so the weight on
the local field grows with how many teams we have seen (`auto_alpha`) and never reaches 1."""
from __future__ import annotations

import copy
import glob
import os
from collections import Counter, defaultdict
from typing import List, Optional

from .brain import bot_name
from .core_builder import BuildConfig, build_team
from .dex import Dex
from .ids import to_id
from .replay import parse_replay
from .sets import PokemonSet, parse_team
from .stats import UsageStats
from .stats_sets import standard_set


class LocalMeta:
    def __init__(self):
        self.n_teams = 0.0                          # weighted number of teams seen
        self.species = Counter()                    # species id -> weighted teams containing it
        self.names = {}                             # id -> display name
        self.moves = defaultdict(Counter)           # species id -> move -> weight
        self.items = defaultdict(Counter)
        self.abilities = defaultdict(Counter)
        self.sources = Counter()

    def add_team(self, sets: List[PokemonSet], weight: float = 1.0, source: str = "pool"):
        seen = set()
        for s in sets:
            sid = to_id(s.species)
            if sid in seen:
                continue
            seen.add(sid)
            self.names[sid] = s.species
            self.species[sid] += weight
            for m in s.moves:
                self.moves[sid][m] += weight
            if s.item:
                self.items[sid][s.item] += weight
            if s.ability:
                self.abilities[sid][s.ability] += weight
        self.n_teams += weight
        self.sources[source] += 1

    def share(self, sid: str) -> float:
        return self.species[sid] / self.n_teams if self.n_teams else 0.0

    def top(self, n: int = 12):
        return [(self.names[s], self.share(s)) for s, _ in self.species.most_common(n)]


def collect_meta(teams_dir: str = "teams", runs_dir: str = "runs", human_weight: float = 50.0) -> LocalMeta:
    """Teams in the arena pool (weight 1) + teams non-bot opponents showed in saved replays (weight
    `human_weight`, because a person's choices are what we really want to beat)."""
    meta = LocalMeta()
    for f in sorted(glob.glob(os.path.join(teams_dir, "*.txt"))):
        if os.path.basename(f).startswith("counter_"):
            continue                                # do not let our own counter-teams feed back into the field
        try:
            sets = parse_team(open(f, encoding="utf-8").read())
        except Exception:
            continue
        if sets:
            meta.add_team(sets, 1.0, "pool")
    done = set()
    for f in sorted(glob.glob(os.path.join(runs_dir, "replays", "*", "*.html"))):
        agent = os.path.basename(os.path.dirname(f))
        tag = os.path.basename(f).split(" - ", 1)[-1]
        try:
            r = parse_replay(open(f, encoding="utf-8").read(), bot_name(agent))
        except Exception:
            continue
        opp = r.get("them") or ""
        if not opp or opp.lower().startswith("bot") or tag in done:
            continue                                # bot opponents are already counted through their team files
        done.add(tag)
        sets = []
        for sp, m in r["their_mons"].items():
            sets.append(PokemonSet(species=sp, item=(m["items"][0] if m["items"] else ""),
                                   ability=(m["abilities"][0] if m["abilities"] else ""),
                                   moves=list(m["moves"])[:4]))
        if sets:
            meta.add_team(sets, human_weight, "human")
    return meta


def auto_alpha(meta: LocalMeta) -> float:
    n = meta.n_teams
    return round(min(0.7, n / (n + 8.0)), 2)


def blend_stats(smogon: UsageStats, meta: LocalMeta, dex: Dex, alpha: Optional[float] = None) -> UsageStats:
    """Copy of the Smogon stats whose usage (and common moves/items) lean toward the local field."""
    a = auto_alpha(meta) if alpha is None else alpha
    body = {e.name: copy.deepcopy(e.raw) for e in smogon.entries.values()}
    ids = {to_id(n): n for n in body}
    for sid, _ in meta.species.items():
        name = ids.get(sid) or meta.names[sid]
        if name not in body:
            if not dex.has_species(name):
                continue
            body[name] = {"usage": 0.0, "Raw count": 0, "Abilities": {}, "Items": {}, "Spreads": {}, "Moves": {},
                          "Teammates": {}, "Checks and Counters": {}}
        raw = body[name]
        raw["usage"] = (1 - a) * float(raw.get("usage", 0.0)) + a * meta.share(sid)
        for key, counter in (("Moves", meta.moves[sid]), ("Items", meta.items[sid]), ("Abilities", meta.abilities[sid])):
            d = raw.setdefault(key, {})
            tot = sum(d.values()) or 1.0
            mt = sum(counter.values()) or 1.0
            for k, v in counter.items():
                key_name = next((x for x in d if to_id(x) == to_id(k)), k)
                d[key_name] = d.get(key_name, 0.0) + a * (v / mt) * tot
    return UsageStats({"data": body, "info": smogon.meta}, dict(smogon.meta, source="blended with local ladder"))


def counter_team(smogon: UsageStats, meta: LocalMeta, dex: Dex, lib=None, n_candidates: int = 10,
                 alpha: Optional[float] = None, progress=print):
    """Try the n most-used (blended) mons as anchors; return (best BuildResult, ranking list)."""
    blended = blend_stats(smogon, meta, dex, alpha)
    ranking = []
    for e in blended.ranked(n_candidates * 3):
        if len(ranking) >= n_candidates:
            break
        if not dex.has_species(e.name):
            continue
        try:
            res = build_team(standard_set(e), blended, dex, BuildConfig(), lib)
        except Exception as ex:
            progress(f"  skipped {e.name}: {ex}")
            continue
        warns = sum(1 for f in res.findings if f.level == "warn")
        ranking.append((res.coverage - 0.02 * warns, e.name, res))
        progress(f"  anchor {e.name:<12} coverage {res.coverage:.2f}, warnings {warns}")
    if not ranking:
        raise RuntimeError("No anchor produced a team.")
    ranking.sort(key=lambda r: -r[0])
    return ranking[0][2], [(n, round(s, 3)) for s, n, _ in ranking]


def counter_teams(smogon: UsageStats, meta: LocalMeta, dex: Dex, lib=None, n: int = 10, alpha: Optional[float] = None,
                  exclude=(), progress=print):
    """Up to n DIFFERENT counter teams, one per anchor, best-scoring anchors first.
    Returns [BuildResult]. `exclude` = species ids that may not be used as an anchor."""
    blended = blend_stats(smogon, meta, dex, alpha)
    skip = {to_id(x) for x in exclude}
    found = []
    for e in blended.ranked(n * 4 + len(skip)):
        if len(found) >= n * 2:
            break
        if to_id(e.name) in skip or not dex.has_species(e.name):
            continue
        try:
            res = build_team(standard_set(e), blended, dex, BuildConfig(), lib)
        except Exception as ex:
            progress(f"    counter anchor {e.name} skipped: {ex}")
            continue
        warns = sum(1 for f in res.findings if f.level == "warn")
        found.append((res.coverage - 0.02 * warns, e.name, res))
    found.sort(key=lambda r: -r[0])
    return [r for _, _, r in found[:n]]
