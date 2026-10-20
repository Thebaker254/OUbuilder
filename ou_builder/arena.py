"""Practice arena on a LOCAL Showdown server: several heuristic agents (different personas)
play each other, and you can join the same local ladder from your browser.

Start the server first (separate window):
    cd pokemon-showdown
    node pokemon-showdown start --no-security
UNTESTED against a live server in the authoring sandbox. Everything that can be tested
without a server (brain, adapter with fakes, team generation, review aggregation) is."""
from __future__ import annotations

import asyncio
import re
import glob
import json
import math
import os
import random
import time
from collections import Counter, defaultdict
from typing import List, Optional

from .agents import Context, player_class
from .brain import PERSONAS, bot_name, is_evolved_name
from .core_builder import BuildConfig, build_team
from .dex import Dex
from .ids import to_id
from .replay import parse_replay
from .sets import clean_team_file, fix_hidden_power_ivs, format_team, parse_team
from .stats_sets import standard_set
from .validate import validate_cached, validate_team


# ----------------------------------------------------------------------------- team pool

def write_anchor(team_path: str, species: str):
    """Remember which Pokemon a team was built around (the anchor is not always slot 1 / the lead)."""
    try:
        open(os.path.splitext(team_path)[0] + ".anchor", "w", encoding="utf-8").write(species)
    except OSError:
        pass


def read_anchor(team_path: str):
    try:
        return open(os.path.splitext(team_path)[0] + ".anchor", encoding="utf-8").read().strip() or None
    except OSError:
        return None


def make_teams(stats, dex: Dex, lib, n: int, out_dir: str, skip=(), include_files=()) -> List[str]:
    """Build n teams anchored on the most-used mons (one archetype-ish team per anchor).
    Teams that fail Showdown validation (when PS_DIR is set) are not written."""
    os.makedirs(out_dir, exist_ok=True)
    written = []
    skip = {to_id(s) for s in skip}
    for e in stats.ranked(60):
        if len(written) >= n:
            break
        if to_id(e.name) in skip or not dex.has_species(e.name):
            continue
        try:
            res = build_team(standard_set(e), stats, dex, BuildConfig(), lib)
        except Exception as ex:               # one bad anchor must not stop the batch
            print(f"  skipped {e.name}: {ex}")
            continue
        text = format_team([m.pset for m in res.team])
        ok, msgs = validate_cached(text)
        if ok is False:
            print(f"  {e.name}: failed validation ({msgs[:1]}), skipped")
            continue
        path = os.path.join(out_dir, f"{to_id(e.name)}.txt")
        open(path, "w", encoding="utf-8").write(text)
        write_anchor(path, res.anchor.name)
        written.append(path)
        print(f"  {e.name:<12} -> {path}   [{', '.join(m.name for m in res.team)}]")
    for f in include_files:
        dest = os.path.join(out_dir, os.path.basename(f))
        if os.path.abspath(f) != os.path.abspath(dest):
            open(dest, "w", encoding="utf-8").write(open(f, encoding="utf-8").read())
        clean_team_file(dest)
        written.append(dest)
    return written


def load_pool(teams_dir: str) -> list:
    pool = []
    for f in sorted(glob.glob(os.path.join(teams_dir, "*.txt"))):
        ch = clean_team_file(f)            # strip nicknames / Shiny flags from the file itself
        if ch:
            print(f"  cleaned {os.path.basename(f)}: removed {', '.join(ch)}")
        text = open(f, encoding="utf-8").read()
        sets = parse_team(text)
        if sets:
            # poke-env rewrites Hidden Power IVs with a table that is wrong for Gen 3, so write explicit,
            # correct IVs ourselves (it leaves explicit non-31 IVs alone).
            pool.append((os.path.splitext(os.path.basename(f))[0], format_team(sets)))
    return pool


# ----------------------------------------------------------------------------- running games

TEAM_PLAYED: Counter = Counter()       # team name -> games played so far (all bots); the "rare" bot reads this


def teams_in_use(me=None) -> set:
    """Names of the teams every OTHER bot is playing right now. Two bots on the same team can meet each other, and that
    game is a coin flip that drags the team's win rate towards 50%, so a bot picking a team avoids these."""
    from .agents import AGENT_REGISTRY
    return {getattr(a, "team_name", "") for a in AGENT_REGISTRY.values() if a is not me and getattr(a, "team_name", "")}


def least_played(pool, rng=None, avoid=()):
    """The (name, text) in pool with the fewest games (not one in `avoid` if any alternative exists); ties broken at random."""
    free = [p for p in pool if p[0] not in avoid] or list(pool)
    fewest = min(TEAM_PLAYED[n] for n, _ in free)
    cands = [p for p in free if TEAM_PLAYED[p[0]] == fewest]
    return (rng or random).choice(cands)


BEST_MIN_GAMES = 30         # games a team needs to count as "established" for BotGary


def team_rates(log_path: str, skip=()) -> dict:
    """{team: (points, games)} from the game log. Mirror matches are left out (they say nothing about a team); `skip` lists
    personas whose games are ignored (none by default: every bot's games count, BotGary's too)."""
    out: dict = {}
    if not log_path or not os.path.exists(log_path):
        return out
    for g in load_games(log_path):
        if g.get("mirror") or g.get("persona") in skip or not g.get("team"):
            continue
        draw = g.get("result") == "draw" or (g.get("result") is None and g.get("won") is None)
        pts = 0.5 if draw else (1.0 if g.get("won") else 0.0)
        e = out.setdefault(g["team"], [0.0, 0])
        e[0] += pts
        e[1] += 1
    return {k: (v[0], v[1]) for k, v in out.items()}


def best_team(pool, log_path: str, skip=(), rng=None):
    """(name, text) of the pool team with the best win rate among the ESTABLISHED teams (at least BEST_MIN_GAMES games); ties go
    to more games. If no team is established yet, a random team from the pool."""
    rates = team_rates(log_path, skip)
    cands = [(rates[n][0] / rates[n][1], rates[n][1], n, t) for n, t in pool if n in rates and rates[n][1] >= BEST_MIN_GAMES]
    if cands:
        _, _, n, t = max(cands, key=lambda c: (c[0], c[1]))
        return n, t
    return (rng or random).choice(list(pool))


def even_team(pool, log_path: str, skip=(), rng=None):
    """(name, text) of the pool team whose win rate is closest to 50% among the ESTABLISHED teams (at least BEST_MIN_GAMES games);
    ties go to more games. If no team is established yet, a random team from the pool. (BotNorman)"""
    rates = team_rates(log_path, skip)
    cands = [(abs(rates[n][0] / rates[n][1] - 0.5), -rates[n][1], n, t) for n, t in pool if n in rates and rates[n][1] >= BEST_MIN_GAMES]
    if cands:
        _, _, n, t = min(cands, key=lambda c: (c[0], c[1]))
        return n, t
    return (rng or random).choice(list(pool))


def rate_picked(persona) -> bool:
    """True for bots whose team is chosen by its win rate (Gary / Palmer / Serral: the best; Norman: the most even)."""
    return bool(persona is not None and (getattr(persona, "best_team", False) or getattr(persona, "even_team", False)))


def rate_team(persona, pool, log_path, skip=(), rng=None):
    return (even_team if getattr(persona, "even_team", False) else best_team)(pool, log_path, skip, rng)


def _team_species(text):
    try:
        return [to_id(x.species) for x in parse_team(text)]
    except Exception:
        return []


FAV_MIN_TEAMS = 4          # a favourite Pokemon decides every team pick only when at least this many pool teams carry it


def fav_team(persona, pool, rng=None, avoid=()):
    """(name, text) for a bot with favourite Pokemon: the least-played team that carries one (team order is left alone);
    if no team has one, just the least-played team."""
    fav = [to_id(f) for f in (getattr(persona, "fav", ()) or ())]
    if not fav:
        return least_played(pool, rng, avoid)
    hits = [p for p in pool if any(f in _team_species(p[1]) for f in fav)]
    hits = [p for p in hits if p[0] not in avoid] or hits
    if not hits:
        return least_played(pool, rng, avoid)
    # Only one or two pool teams carry the favourite: do not play that one team game after game (seen live: Norman89, a Starmie fan, on the
    # pool's only Starmie team over and over). The favourite's teams then get their share, the rest of the time any least-played team.
    if len(hits) < FAV_MIN_TEAMS < len(pool) and (rng or random).random() >= len(hits) / FAV_MIN_TEAMS:
        return least_played(pool, rng, avoid)
    fewest = min(TEAM_PLAYED[n] for n, _ in hits)
    name, text = (rng or random).choice([p for p in hits if TEAM_PLAYED[p[0]] == fewest])
    return name, text


ROSTERS: dict = {}          # author id -> [(team title, text)] the author bots draw from (see teamdump.roster_for)


def author_ids() -> set:
    return {to_id(p.author) for p in PERSONAS.values() if p.author}


def roster(persona) -> list:
    """The teams a dump-author bot may play: that author's dump plus teams elsewhere credited 'by' them. Loaded once."""
    key = to_id(persona.author)
    if key not in ROSTERS:
        from .teamdump import load_all, roster_for
        ROSTERS[key] = roster_for(persona.author, load_all("."), author_ids())
    return ROSTERS[key]


def roster_team(persona, rng=None, avoid=()):
    """(name, text) for a dump-author bot: its least-played team, preferring one nobody else is playing right now."""
    r = roster(persona)
    if not r:
        raise SystemExit(f"{persona.name} has no teams: put the team dump (data\\teamdump.txt) in place, see build-dump in HOW_TO_RUN.txt.")
    return least_played(r, rng, avoid)


def _persona_of(ag):
    return getattr(getattr(ag, "ctx", None), "persona", None)


def fixed_team(persona):
    """(name, packed-ready text) of the team a persona always plays, from data/ or examples/."""
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for p in (os.path.join("data", persona.fixed_team), os.path.join(here, "data", persona.fixed_team),
              os.path.join("examples", persona.fixed_team), os.path.join(here, "examples", persona.fixed_team)):
        if os.path.exists(p):
            sets = parse_team(open(p, encoding="utf-8").read())
            return persona.name, format_team(sets)
    raise SystemExit(f"Agent '{persona.name}' needs its team file {persona.fixed_team} in data\\ or examples\\.")


def _slurp(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def cycle_teams(persona):
    """[(name, text), ...] of the team files in the folder a cycling bot plays (examples/<team_cycle>/*.txt, or data/), sorted by file name."""
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for base in (os.path.join("data", persona.team_cycle), os.path.join(here, "data", persona.team_cycle),
                 os.path.join("examples", persona.team_cycle), os.path.join(here, "examples", persona.team_cycle)):
        files = sorted(glob.glob(os.path.join(base, "*.txt")))
        if files:
            return [(f"{persona.name}_{os.path.splitext(os.path.basename(f))[0]}",
                     format_team(parse_team(_slurp(f)))) for f in files]
    raise SystemExit(f"Agent '{persona.name}' needs team files in examples\\{persona.team_cycle}\\ (or data\\).")


def next_cycle_team(ag):
    """The next team in a cycling bot's folder (wraps around)."""
    teams = cycle_teams(ag.ctx.persona)
    i = getattr(ag, "cycle_i", -1) + 1
    ag.cycle_i = i
    return teams[i % len(teams)]


class NameTaken(Exception):
    """The server still has bots with these names logged in (usually from an earlier round in this same process)."""


def make_agents(dex: Dex, usage, pool, personas, battle_format, replay_dir, log_path, seed=None, suffix=""):
    from poke_env import AccountConfiguration
    Agent = player_class()
    rng = random.Random(seed)
    agents = []
    for i, pname in enumerate(personas):
        cyc = None
        if PERSONAS[pname].fixed_team:
            team_name, team_text = fixed_team(PERSONAS[pname])
        elif PERSONAS[pname].team_cycle:
            cyc = 0
            team_name, team_text = cycle_teams(PERSONAS[pname])[0]
        elif PERSONAS[pname].author:
            team_name, team_text = roster_team(PERSONAS[pname], rng, teams_in_use())
        elif PERSONAS[pname].sticky and PERSONAS[pname].team_pick in dict(pool):
            team_name, team_text = PERSONAS[pname].team_pick, dict(pool)[PERSONAS[pname].team_pick]
        elif rate_picked(PERSONAS[pname]):
            team_name, team_text = rate_team(PERSONAS[pname], pool, log_path, (), rng)
        elif PERSONAS[pname].rare_team:
            team_name, team_text = least_played(pool, rng)
        else:
            team_name, team_text = pool[i % len(pool)]
        ctx = Context(dex, team_text, usage, PERSONAS[pname], random.Random(rng.random()))
        ag = Agent(ctx, log_path=log_path, label=pname,
                   account_configuration=AccountConfiguration(f"{bot_name(pname)}{suffix}"[:18], None),
                   battle_format=battle_format, team=team_text,
                   save_replays=os.path.join(replay_dir, pname), max_concurrent_battles=1)
        ag.team_name = team_name
        if cyc is not None:
            ag.cycle_i = cyc
        agents.append(ag)
    return agents


def sticky_team(ag, pool):
    """(name, text) of the one team a newborn Ev bot plays for all its games, or None if the bot is not sticky. If that team
    has been culled from the pool the bot picks another (the least played) and keeps that one from then on."""
    p = _persona_of(ag)
    if p is None or not getattr(p, "sticky", False) or not pool:
        return None
    pick = getattr(ag, "sticky_name", "") or getattr(p, "team_pick", "")
    d = dict(pool)
    if pick in d:
        ag.sticky_name = pick
        return pick, d[pick]
    name, text = least_played(pool, None, teams_in_use(ag))
    ag.sticky_name = name
    ctl = getattr(ag, "ctl", None)
    if ctl is not None:
        try:
            ctl.live.set_bot_team(getattr(ag, "label", ag.username), name)
        except Exception:
            pass
    return name, text


def _rotate_cycle(ag) -> bool:
    p = _persona_of(ag)
    if p is None or not getattr(p, "team_cycle", ""):
        return False
    name, text = next_cycle_team(ag)
    ag.update_team(text)
    ag.ctx.set_team(text)
    ag.team_name = name
    return True


def _rotate(ag, pool, step: int, index: int):
    if _rotate_cycle(ag):
        return
    if not pool:
        return
    if getattr(getattr(ag, "ctx", None), "persona", None) and ag.ctx.persona.fixed_team:
        return                                         # BotSlop keeps its own team
    st = sticky_team(ag, pool)
    if st is not None:
        name, text = st
        ag.update_team(text)
        ag.ctx.set_team(text)
        ag.team_name = name
        return
    avoid = teams_in_use(ag)
    if getattr(_persona_of(ag), "author", ""):
        name, text = roster_team(ag.ctx.persona, None, avoid)
    elif rate_picked(getattr(getattr(ag, "ctx", None), "persona", None)):
        name, text = rate_team(ag.ctx.persona, pool, getattr(ag, "log_path", ""))
    elif getattr(getattr(ag, "ctx", None), "persona", None) and ag.ctx.persona.rare_team:
        name, text = least_played(pool, None, avoid)
    elif getattr(getattr(ag, "ctx", None), "persona", None) and getattr(ag.ctx.persona, "fav", None):
        name, text = fav_team(ag.ctx.persona, pool, None, avoid)
    else:
        name, text = pool[(index + step) % len(pool)]
        for k in range(1, len(pool)):                    # the next team nobody else is playing
            if name not in avoid:
                break
            name, text = pool[(index + step + k) % len(pool)]
    ag.update_team(text)
    ag.ctx.set_team(text)
    ag.team_name = name


GAME_TIMEOUT = 900      # seconds a bot may wait in the queue / play one game before we re-queue it
ROUND_END_GRACE = 90    # once the round is over, games already in progress get this many seconds to finish
USER_STOP_GRACE = 900   # ... but when a person pressed "Stop after these games" they get up to 15 minutes


class Shared:
    """Who is done. Every bot with a game quota plays until it has its quota; bots without one (the slow lookahead bot)
    play until the round ends. The round ends once `finish_fraction` of the quota bots have finished (1.0 = all of
    them; the evolve command uses 0.5). Nobody waits for anybody else, so a slow bot just falls behind."""

    def __init__(self, names, quota_names=None, finish_fraction: float = 1.0, stop_paths=(), deadline: float = 0.0,
                 max_games: int = 0):
        self.games = {n: 0 for n in names}
        self.quota = set(quota_names) if quota_names is not None else set(names)
        self.need = max(1, math.ceil(finish_fraction * len(self.quota))) if self.quota else 0
        self.finished = set()
        self.over_at: Optional[float] = None
        self.stop_paths = tuple(p for p in stop_paths if p)   # "Stop after these games": files whose existence ends the round
        self.deadline, self.max_games = deadline, max_games
        self.grace = ROUND_END_GRACE
        self.ctl = None                                        # live evolution controller, if any
        self.preset_lock = None                                # evolve runs: only one preset bot searches the ladder at a time
        self.stopped_by = ""

    def check_stop(self):
        """Ends the round when a stop file appears, the time is up, or enough games have been played. Games already
        running are allowed to finish (a longer grace than the usual end-of-round one when a person asked)."""
        if self.over_at is not None:
            return
        why = ""
        if any(os.path.exists(p) for p in self.stop_paths):
            why = "stop requested"
        elif self.deadline and time.time() > self.deadline:
            why = "time limit"
        elif self.max_games and sum(self.games.values()) >= self.max_games:
            why = "game limit"
        if why:
            self.over_at, self.stopped_by = time.time(), why
            self.grace = USER_STOP_GRACE if why == "stop requested" else ROUND_END_GRACE   # only a person's Stop gets the long wait
            print(f"  Ending after the games in progress ({why}).", flush=True)

    def done(self, me: str):
        """`me` has reached its quota or dropped out."""
        if me in self.quota:
            self.finished.add(me)
        if self.over_at is None and self.quota and len(self.finished) >= self.need:
            self.over_at = time.time()

    @property
    def round_over(self) -> bool:
        self.check_stop()
        return self.over_at is not None

    def past_grace(self) -> bool:
        self.check_stop()
        return self.over_at is not None and time.time() - self.over_at > self.grace


NO_REMATCH = ("botspenser", "botnoland")   # bots that must not play each other game after game
REMATCH_WAIT = 150                          # seconds the waiting bot holds back before queueing anyway


def _in_game(ag) -> bool:
    return any(not b.finished for b in (getattr(ag, "battles", None) or {}).values())


def rematch_holder(agent):
    """The agent `agent` should wait for, or None. Applies when the last game was against the other bot of a NO_REMATCH
    pair and that bot has not yet started a new game. Only the later-named of the two waits, so they never wait on
    each other."""
    me, other = to_id(agent.username), getattr(agent, "last_opponent", "")
    if not other or other == me or me not in NO_REMATCH or other not in NO_REMATCH or me < other:
        return None
    opp = AGENT_REGISTRY_LOOKUP(other)
    if opp is None or getattr(opp, "retired", False) or _in_game(opp):
        return None
    return opp


def AGENT_REGISTRY_LOOKUP(uid):
    from .agents import AGENT_REGISTRY
    for name, ag in AGENT_REGISTRY.items():
        if to_id(name) == uid:
            return ag
    return None


async def wait_for_new_game(agent, shared=None, timeout: float = REMATCH_WAIT, poll: float = 1.0) -> bool:
    """Hold back from the ladder until the bot we just played is in a new game. Returns True if we waited."""
    opp = rematch_holder(agent)
    if opp is None:
        return False
    print(f"  {agent.username}: just played {opp.username}; waiting until it is in a new game before queueing.", flush=True)
    t0 = time.time()
    # a short pause first: the other bot may still be finishing its post-game work before it queues
    while time.time() - t0 < timeout:
        if shared is not None and shared.round_over:
            break
        if getattr(opp, "retired", False) or _in_game(opp):
            break
        await asyncio.sleep(poll)
    agent.last_opponent = ""
    return True


def is_preset(agent) -> bool:
    p = getattr(getattr(agent, "ctx", None), "persona", None)
    return p is not None and not is_evolved_name(getattr(p, "name", "") or "")


def ev_bots_alive(shared) -> bool:
    ctl = getattr(shared, "ctl", None)
    return bool(ctl is not None and any(not getattr(a, "retired", False) and not is_preset(a) for a in ctl.all_agents))


async def _preset_turn(agent, shared, task_holder, poll: float = 1.0):
    """Evolve runs: presets must only meet Ev bots. Showdown does the pairing, so only one preset is allowed to search at a
    time (the others wait here); with an Ev bot searching too, the two are what the ladder pairs. Returns True if the lock was taken."""
    if getattr(shared, "ctl", None) is None or not is_preset(agent) or not ev_bots_alive(shared):
        return False
    if shared.preset_lock is None:
        shared.preset_lock = asyncio.Lock()
    while True:
        try:
            await asyncio.wait_for(shared.preset_lock.acquire(), poll)
            return True
        except asyncio.TimeoutError:
            if shared.round_over or getattr(agent, "retired", False):
                return False


async def _worker(agent, idx, pool, total, batch, bad_log, shared: Optional[Shared] = None, quota: bool = True):
    """One bot's ladder loop. Independent of the other bots, so one stuck bot cannot freeze the rest."""
    shared = shared or Shared([agent.username])
    me = agent.username
    played, rejects, idle, step = 0, 0, 0, 0
    while (not quota or played < total) and rejects < 6 and idle < 3 and pool:
        if getattr(agent, "retired", False):
            print(f"  {me}: culled, leaving the arena after {played} games.", flush=True)
            break
        if shared.round_over:
            print(f"  {me}: the round is over, stopping at {played} games.", flush=True)
            break
        agent.rejected = False
        await wait_for_new_game(agent, shared)
        have_turn = await _preset_turn(agent, shared, None)
        task = asyncio.ensure_future(agent.ladder(1))
        t0 = time.time()
        ended = False
        while not task.done():
            await asyncio.sleep(1.0)
            if have_turn and _in_game(agent):
                have_turn = False
                shared.preset_lock.release()        # matched: the next preset may search now
            if shared.past_grace():             # the round ended while this game was running; give it a minute, then drop it
                ended = True
                task.cancel()
                break
            if agent.rejected or time.time() - t0 > GAME_TIMEOUT:
                task.cancel()
                break
            shared.check_stop()
            if shared.over_at is not None and time.time() - shared.over_at > 8 and not any(
                    not b.finished for b in agent.battles.values()):
                ended = True                    # round is over and this bot is only waiting in the queue: nobody is coming
                task.cancel()
                break
        try:
            await task
            finished = True
        except BaseException:           # cancelled or failed
            finished = False
        if have_turn:
            shared.preset_lock.release()
        if ended and not finished:
            break
        if finished and not agent.rejected:
            played += 1
            idle = 0
            shared.games[me] = played
            agent.games_done = played
            TEAM_PLAYED[agent.team_name] += 1
            try:
                from . import avatars
                if len(avatars.forced_of(agent)) > 1:                 # Samples: the other acetrainer picture for the next game
                    await avatars.swap_avatar(agent)
            except Exception:
                pass
            if shared.ctl is not None:                       # live evolution: learn from this game, then take the least-played team
                try:
                    await shared.ctl.after_game(agent)
                except Exception as ex:
                    print(f"  live evolution step failed ({type(ex).__name__}: {ex}); carrying on.", flush=True)
                if getattr(getattr(getattr(agent, "ctx", None), "persona", None), "team_cycle", ""):
                    _rotate_cycle(agent)
                elif rate_picked(getattr(getattr(agent, "ctx", None), "persona", None)):
                    _rotate(agent, pool, 0, idx)                                  # the best team may have changed
                elif not getattr(getattr(getattr(agent, "ctx", None), "persona", None), "fixed_team", ""):
                    _rotate_least(agent, pool)
            elif getattr(getattr(agent, "ctx", None), "persona", None) and (agent.ctx.persona.rare_team or rate_picked(agent.ctx.persona)
                                                                              or getattr(agent.ctx.persona, "team_cycle", "")):   # pick the next team right away
                _rotate(agent, pool, 0, idx)
            if shared.ctl is None and played % batch == 0:
                step += 1
                _rotate(agent, pool, step, idx)
            if played % 5 == 0:
                print(f"  {me}: {played}/{total if quota else 'no quota'} games", flush=True)
            if quota and played >= total:
                shared.done(me)
            continue
        if not agent.rejected:
            idle += 1                    # waited a long time with no game: not the team's fault, just try again
            print(f"  {me}: no opponent for {GAME_TIMEOUT // 60} minutes; trying again ({idle}/3).", flush=True)
            continue
        rejects += 1
        why = agent.reject_reason or "rejected"
        print(f"  {me}: team '{agent.team_name}' was rejected ({why[:120]}); dropping it and trying another.", flush=True)
        with open(bad_log, "a", encoding="utf-8") as f:
            f.write(f"{agent.team_name}\t{why}\n")
        own = _persona_of(agent)
        if getattr(own, "author", ""):                 # a dump-author bot loses that team from its own list, not from the pool
            ROSTERS[to_id(own.author)] = [p for p in roster(own) if p[0] != agent.team_name]
            if not roster(own):
                print(f"  {me}: none of its teams are accepted by the server; stopping this bot.", flush=True)
                break
        else:
            pool[:] = [p for p in pool if p[0] != agent.team_name]
            if not pool:
                break
        step += 1
        _rotate(agent, pool, step, idx)
    shared.done(me)
    print(f"  {me}: finished ({played} games, {rejects} rejected teams).", flush=True)
    if getattr(agent, "retired", False):
        try:
            await close_agents([agent])                 # free the name on the server
        except BaseException:
            pass


async def _avatars(agents, games_of=None):
    """Every bot wears the avatar it picked the first time it logged in (runs/avatars.json); a new bot picks one now.
    Evolved bots only get one after EARN_GAMES games (games_of(agent) says how many they have played)."""
    from . import avatars
    await avatars.setup(agents, games_of=games_of)


async def _heartbeat(agents, workers_done):
    """Prints a status line every minute so you can tell 'running' from 'frozen'."""
    t0 = time.time()
    while not workers_done.is_set():
        try:
            await asyncio.wait_for(workers_done.wait(), 60)
        except asyncio.TimeoutError:
            pass
        if workers_done.is_set():
            return
        live = sum(1 for a in agents for b in a.battles.values() if not b.finished) // 2 or \
            sum(1 for a in agents for b in a.battles.values() if not b.finished)
        done = ", ".join(f"{a.username[3:]} {getattr(a, 'games_done', 0)}" for a in agents)
        print(f"  [{int((time.time() - t0) / 60)} min] still running. Games finished: {done}. Battles in progress: {live}",
              flush=True)
        busy = [a.username[3:] for a in agents if any(not b.finished for b in a.battles.values())]
        if busy and live:
            print(f"    waiting on: {', '.join(busy)}", flush=True)


async def close_agents(agents):
    """Log the bots out properly. poke-env keeps each bot's connection on its own background loop, so it stays open
    after the arena finishes; the server then keeps 'BotGreedy' ... logged in and the NEXT round of an overnight run
    fails with 'Someone is already using the name' and plays zero games."""
    try:
        from poke_env.concurrency import POKE_LOOP
    except Exception:
        POKE_LOOP = None
    from .agents import AGENT_REGISTRY
    for a in agents:
        if AGENT_REGISTRY.get(getattr(a, "username", None)) is a:
            AGENT_REGISTRY.pop(a.username, None)          # a closed bot no longer "uses" its team
        client = getattr(a, "ps_client", None)
        if client is None:
            continue
        try:
            if POKE_LOOP is not None:
                fut = asyncio.run_coroutine_threadsafe(client.stop_listening(), POKE_LOOP)
                await asyncio.wait_for(asyncio.wrap_future(fut), 5)
            else:
                await asyncio.wait_for(client.stop_listening(), 5)
        except BaseException:
            pass
    await asyncio.sleep(1.5)


async def check_logged_in(agents, wait: float = 10.0):
    """Raise NameTaken if any bot has not managed to log in after `wait` seconds."""
    t0 = time.time()
    while time.time() - t0 < wait:
        flags = [getattr(getattr(a, "ps_client", None), "logged_in", None) for a in agents]
        if all(f is None or f.is_set() for f in flags):
            return
        await asyncio.sleep(0.5)
    bad = [a.username for a in agents
           if getattr(getattr(a, "ps_client", None), "logged_in", None) is not None
           and not a.ps_client.logged_in.is_set()]
    if bad:
        raise NameTaken(", ".join(bad))


def _no_quota(agent) -> bool:
    return bool(getattr(getattr(getattr(agent, "ctx", None), "persona", None), "no_quota", False))


async def _ladder_loop(agents, pool, total_games: int, batch: int, bad_log: str, finish_fraction: float = 1.0,
                       stop_paths=(), deadline: float = 0.0, max_games: int = 0):
    done = asyncio.Event()

    async def run():
        try:
            quota = [a for a in agents if not _no_quota(a)] or list(agents)       # all slow bots: they get a quota after all
            shared = Shared([a.username for a in agents], [a.username for a in quota], finish_fraction, stop_paths, deadline, max_games)
            await asyncio.gather(*(_worker(a, i, pool, total_games, batch, bad_log, shared, quota=a in quota)
                                   for i, a in enumerate(agents)))
        finally:
            done.set()
    try:
        await check_logged_in(agents)
        await _avatars(agents)
        await asyncio.gather(run(), _heartbeat(agents, done))
    finally:
        await close_agents(agents)


def _rotate_least(ag, pool):
    if _rotate_cycle(ag):
        return
    if not pool:
        return
    st = sticky_team(ag, pool)
    if st is not None:
        ag.update_team(st[1])
        ag.ctx.set_team(st[1])
        ag.team_name = st[0]
        return
    persona = getattr(getattr(ag, "ctx", None), "persona", None)
    avoid = teams_in_use(ag)
    if getattr(persona, "author", ""):
        name, text = roster_team(persona, None, avoid)
    elif persona is not None and getattr(persona, "fav", None):
        name, text = fav_team(persona, pool, None, avoid)
    else:
        name, text = least_played(pool, None, avoid)
    ag.update_team(text)
    ag.ctx.set_team(text)
    ag.team_name = name


class LiveCtl:
    """Connects a LiveEvolver to the running arena: tells it about every finished game, starts the bots it creates, stops the
    ones it culls, and applies the Cull button's request file."""

    def __init__(self, live, pool, make_one, bad_log, batch, cull_file=None):
        self.live, self.pool, self.make_one, self.bad_log, self.batch, self.cull_file = live, pool, make_one, bad_log, batch, cull_file
        self.all_agents: list = []
        self.by_label: dict = {}
        self.tasks: set = set()
        self.shared: Optional[Shared] = None

    def register(self, ag):
        if ag not in self.all_agents:
            self.all_agents.append(ag)
        self.by_label[getattr(ag, "label", ag.username)] = ag
        ag.ctl = self

    def apply_retires(self, retires):
        for r in retires:
            ag = self.by_label.get(r)
            if ag is not None:
                ag.retired = True

    async def after_game(self, agent):
        info = getattr(agent, "last_game", None)
        won = None
        if info and info.get("record"):
            won = info["record"].get("won")
        msgs = await asyncio.to_thread(self.live.on_game, getattr(agent, "label", agent.username), agent.team_name, won, info)
        for m in msgs:
            print(m, flush=True)
        await self.apply_events()
        await self.maybe_award_avatar(agent)

    def games_of(self, agent) -> int:
        return int(self.live.life_b.get(getattr(agent, "label", agent.username), [0, 0])[1])

    async def maybe_award_avatar(self, agent):
        """An evolved bot that is still alive after EARN_GAMES games picks a random avatar and keeps it for good."""
        from . import avatars
        if getattr(agent, "retired", False) or not avatars.is_evolved(agent) or self.games_of(agent) < avatars.EARN_GAMES:
            return
        if getattr(agent, "avatar_asked", False) or avatars.AvatarBook().get(agent.username):
            return
        agent.avatar_asked = True
        await _avatars([agent], self.games_of)

    async def apply_events(self):
        spawns, retires = self.live.drain_events()
        self.apply_retires(retires)
        for name in spawns:
            try:
                await self.spawn(name)
            except Exception as ex:
                print(f"  could not start new bot {name}: {type(ex).__name__}: {ex}", flush=True)

    async def spawn(self, pname):
        if self.shared is not None and self.shared.round_over:
            return                                       # the round is ending; a new bot would just sit in the queue
        ag = self.make_one(pname)
        self.register(ag)
        _rotate_least(ag, self.pool)
        await check_logged_in([ag])
        t_av = asyncio.ensure_future(_avatars([ag], self.games_of))          # in the background: the new bot starts playing straight away
        self.tasks.add(t_av)
        t = asyncio.ensure_future(_worker(ag, len(self.all_agents), self.pool, 10 ** 9, self.batch, self.bad_log, self.shared, quota=False))
        self.tasks.add(t)
        print(f"  new bot {ag.username} joined the arena.", flush=True)

    async def poll_cull(self):
        if not self.cull_file or not os.path.exists(self.cull_file):
            return
        try:
            scope = open(self.cull_file, encoding="utf-8").read().strip() or "both"
            os.remove(self.cull_file)
        except OSError:
            return
        scope = scope if scope in ("teams", "bots", "both") else "both"
        res = await asyncio.to_thread(self.live.cull_negative, scope)
        for m in res["messages"]:
            print(m, flush=True)
        print(f"  Cull button ({scope}): retired {len(res['teams'])} teams (the worst half of the pool) and {len(res['bots'])} bots with a record below 50%.", flush=True)
        await self.apply_events()


async def _live_loop(agents, pool, batch: int, bad_log: str, ctl: "LiveCtl", shared: Shared):
    """Live evolution: no game quotas; everybody keeps playing until a stop file, the time limit or the game limit."""
    done = asyncio.Event()
    ctl.shared = shared
    shared.ctl = ctl

    async def run():
        try:
            for a in agents:
                ctl.register(a)
            ctl.tasks = {asyncio.ensure_future(_worker(a, i, pool, 10 ** 9, batch, bad_log, shared, quota=False))
                         for i, a in enumerate(agents)}
            while True:
                pending = {t for t in ctl.tasks if not t.done()}
                if not pending:
                    break
                await asyncio.wait(pending, timeout=2)
        finally:
            done.set()

    async def watch():
        while not done.is_set():
            shared.check_stop()
            try:
                await ctl.poll_cull()
            except Exception as ex:
                print(f"  cull request failed ({type(ex).__name__}: {ex})", flush=True)
            try:
                await asyncio.wait_for(done.wait(), 2)
            except asyncio.TimeoutError:
                pass
    try:
        await check_logged_in(agents)
        await _avatars(agents, ctl.games_of)
        await asyncio.gather(run(), watch(), _heartbeat(ctl.all_agents, done))
    finally:
        await close_agents(ctl.all_agents or agents)


async def _league_loop(agents, pool, rounds: int):
    step = 0
    for r in range(rounds):
        for i in range(len(agents)):
            for j in range(i + 1, len(agents)):
                await agents[i].battle_against(agents[j], n_battles=1)
        step += 1
        for i, a in enumerate(agents):
            _rotate(a, pool, step, i)
        print(f"  league round {r + 1}/{rounds} done")
    await close_agents(agents)


def mutate_focus(focus: str, teams_dir, out_dir, stats, dex, lib, n: int = 4, validate: bool = True):
    """After an arena run: write n one-change mutants of the focus team (or of the best-performing team)."""
    from .mutate import best_team, mutate_team, write_mutants
    games = load_games(os.path.join(out_dir, "games.jsonl"))
    name = best_team(games, 8) if focus == "auto" else os.path.splitext(os.path.basename(focus))[0]
    if not name:
        print("Mutation: no team has 8 decided games yet, so there is no 'best' team to mutate. "
              "Use --focus teams\\<name>.txt to pick one.")
        return []
    path = os.path.join(teams_dir, name + ".txt")
    if not os.path.exists(path):
        print(f"Mutation: {path} not found.")
        return []
    print(f"\nMutating focus team '{name}' (anchor kept exactly as is):")
    anchor = read_anchor(path)
    muts = mutate_team(open(path, encoding="utf-8").read(), stats, dex, lib, n, anchor=anchor, name=name)
    if not muts:
        print("  no mutations found.")
        return []
    check = (lambda t: validate_cached(t)) if validate else None
    paths = write_mutants(name, muts, teams_dir, out_dir, check, anchor=anchor)
    print(f"  {len(paths)} mutant team(s) added to {teams_dir}. Run the arena again, then review-batch shows "
          f"each mutant next to its parent.")
    return paths


def run_arena(dex, usage, teams_dir, mode, games, personas, battle_format="gen3ou",
              out_dir="runs", batch=2, seed=None, validate=True, focus=None, mutants=4, lib=None, shuffle=False,
              finish_fraction=1.0, live_factory=None, stop_paths=(), deadline=0.0, max_games=0, cull_file=None):
    """live_factory(pool) -> LiveEvolver turns this into a live-evolution session (see liveevo.py); stop_paths / deadline /
    max_games end any run early once the games in progress finish."""
    pool = []
    found = load_pool(teams_dir)
    for i, (name, text) in enumerate(found, 1):
        if not validate:
            pool.append((name, text))
            continue
        print(f"  Checking team {i}/{len(found)} with Showdown: {name} (first time can take a while; results are remembered)", flush=True)
        ok, msgs = validate_cached(text, battle_format)
        if ok is False:
            print(f"  Team '{name}' rejected by Showdown, leaving it out: {msgs[:2]}")
            continue
        pool.append((name, text))
    if not pool:
        raise SystemExit(f"No team files in {teams_dir}. Run 'make-teams' first (or copy .txt teams there).")
    if validate:
        for pname in list(personas):                   # bots with their own fixed team (BotSlop)
            if PERSONAS[pname].fixed_team:
                _, ftext = fixed_team(PERSONAS[pname])
                ok, msgs = validate_cached(ftext, battle_format)
                if ok is False:
                    print(f"  {pname}'s own team was rejected by Showdown ({msgs[:2]}); leaving that bot out.")
                    personas = [x for x in personas if x != pname]
    if validate:
        for pname in list(personas):                   # cycling bots: every team in the folder must pass
            if PERSONAS[pname].team_cycle:
                bad = False
                for tname, ttext in cycle_teams(PERSONAS[pname]):
                    ok, msgs = validate_cached(ttext, battle_format)
                    if ok is False:
                        print(f"  {tname} was rejected by Showdown ({msgs[:2]}); leaving {pname} out.")
                        bad = True
                if bad:
                    personas = [x for x in personas if x != pname]
    if validate:
        for pname in list(personas):                   # dump-author bots: check each of their teams once (results are remembered)
            if not PERSONAS[pname].author:
                continue
            good = []
            rost = roster(PERSONAS[pname])
            for i, (name, text) in enumerate(rost, 1):
                print(f"  Checking {pname} team {i}/{len(rost)} with Showdown: {name} (first time only; results are remembered)", flush=True)
                ok, msgs = validate_cached(text, battle_format)
                if ok is False:
                    print(f"  {pname}: team '{name}' rejected by Showdown, leaving it out: {msgs[:2]}")
                else:
                    good.append((name, text))
            ROSTERS[to_id(PERSONAS[pname].author)] = good
    for pname in list(personas):
        if PERSONAS[pname].author and not roster(PERSONAS[pname]):
            print(f"  {pname}: no usable teams for this author (is data\\teamdump.txt up to date? see build-dump); leaving that bot out.")
            personas = [x for x in personas if x != pname]
    if shuffle:
        random.Random(seed).shuffle(pool)             # a different team order each round, so the same teams are not always benched
    os.makedirs(out_dir, exist_ok=True)
    replay_dir = os.path.join(out_dir, "replays")
    log_path = os.path.join(out_dir, "games.jsonl")
    TEAM_PLAYED.clear()
    for g in load_games(log_path):                    # games from earlier runs count, so the rare bot evens things out
        if g.get("team"):
            TEAM_PLAYED[g["team"]] += 1
    ladder_args = (pool, games, batch, os.path.join(out_dir, "bad_teams.txt"), finish_fraction, stop_paths, deadline, max_games)
    live = live_factory(pool) if live_factory is not None else None
    cur = {"suffix": ""}
    for suffix in ("", "2", "3", "4", "5"):
        cur["suffix"] = suffix
        agents = make_agents(dex, usage, pool, personas, battle_format, replay_dir, log_path, seed, suffix)
        print(f"Arena: {', '.join(a.username for a in agents)} | {len(pool)} teams | mode={mode}")
        if mode != "ladder":
            asyncio.run(_league_loop(agents, pool, games))
            break
        print("Open http://localhost:8000 , pick any name, choose Gen 3 OU, paste a team, and press Battle! to join.")
        try:
            if live is not None:
                make_one = lambda pname: make_agents(dex, usage, pool, [pname], battle_format, replay_dir, log_path, seed, cur["suffix"])[0]
                ctl = LiveCtl(live, pool, make_one, ladder_args[3], batch, cull_file)
                shared = Shared([a.username for a in agents], [], 1.0, stop_paths, deadline, max_games)
                asyncio.run(_live_loop(agents, pool, batch, ladder_args[3], ctl, shared))
                print("  " + live.summary(), flush=True)
            else:
                asyncio.run(_ladder_loop(agents, *ladder_args))
            break
        except NameTaken as e:
            print(f"  The server still has these bot names logged in from an earlier round ({e}). "
                  f"Trying again with different names (restart the server to get the plain names back).", flush=True)
    else:
        raise SystemExit("The server keeps refusing the bot names. Restart the Showdown server and run again.")
    print(f"Done. Replays in {replay_dir}, game log in {log_path}")
    if focus:
        mutate_focus(focus, teams_dir, out_dir, usage, dex, lib, mutants, validate)


# ----------------------------------------------------------------------------- review

def load_games(log_path: str) -> list:
    if not os.path.exists(log_path):
        return []
    out = []
    for line in open(log_path, encoding="utf-8"):
        line = line.strip()
        if line:
            try:
                out.append(json.loads(line))
            except ValueError:
                pass
    return out


def review_batch(out_dir="runs", human_prefix: Optional[str] = None) -> str:
    """Aggregate games.jsonl + replay files into a markdown summary per team and persona."""
    games = load_games(os.path.join(out_dir, "games.jsonl"))
    uniq = games                          # one line per side per battle
    by_team = defaultdict(lambda: [0, 0])
    by_persona = defaultdict(lambda: [0, 0])
    vs_human = [0, 0]
    errors = 0
    is_draw = lambda g: g.get("result") == "draw" or (g.get("result") is None and g.get("won") is None)   # old logs: no result field
    draws = [g for g in uniq if is_draw(g)]
    uniq = [g for g in uniq if not is_draw(g)]       # ties are reported separately, not as losses
    for g in uniq:
        w = 1 if g.get("won") else 0
        if not g.get("mirror"):                      # same team on both sides: a coin flip, says nothing about the team
            by_team[g["team"]][0] += w
            by_team[g["team"]][1] += 1
        by_persona[g["persona"]][0] += w
        by_persona[g["persona"]][1] += 1
        errors += g.get("errors", 0)
        opp = (g.get("opponent") or "")
        if not opp.lower().startswith("bot"):
            vs_human[0] += w
            vs_human[1] += 1
    lines = ["# Arena batch review", "", f"Games logged: {len(uniq) + len(draws)} (each bot-vs-bot battle appears once per side); "
             f"draws/ties: {len(draws)} (left out of the win rates)", ""]
    lines += ["## Team results (bot pilots, so relative signals only)", "", "| Team | W | L | Win % |", "|---|---|---|---|"]
    for t, (w, n) in sorted(by_team.items(), key=lambda kv: -kv[1][0] / max(1, kv[1][1])):
        lines.append(f"| {t} | {w} | {n - w} | {100 * w / n:.0f}% |")
    try:
        lineage = json.load(open(os.path.join(out_dir, "lineage.json"), encoding="utf-8"))
    except (OSError, ValueError):
        lineage = {}
    rows = []
    for child, info in sorted(lineage.items()):
        if child in by_team:
            cw, cn = by_team[child]
            pw, pn = by_team.get(info["parent"], [0, 0])
            pr = f"{100 * pw / pn:.0f}% ({pn})" if pn else "-"
            rows.append(f"| {child} | {info['change']} | {100 * cw / cn:.0f}% ({cn}) | {pr} |")
    if rows:
        lines += ["", "## Mutations vs their parent team", "", "| Mutant | Change | Win % (games) | Parent win % (games) |",
                  "|---|---|---|---|"] + rows + ["", "_A mutant only beats its parent if the gap is bigger than the noise of that few games._"]
    lines += ["", "## Persona results", "", "| Persona | W | L | Win % |", "|---|---|---|---|"]
    for t, (w, n) in sorted(by_persona.items()):
        lines.append(f"| {t} | {w} | {n - w} | {100 * w / n:.0f}% |")
    if vs_human[1]:
        lines += ["", f"Games against non-bot players (you): {vs_human[0]}-{vs_human[1] - vs_human[0]}"]
    lines += ["", f"Heuristic errors caught (random fallback used): {errors}", ""]
    try:
        from .benchmark import report as bench_report
        lines += bench_report(games).splitlines() + [""]
    except Exception:
        pass

    # replay-level patterns
    faint_by_mon = defaultdict(Counter)
    wasted = Counter()
    done_tags = set()
    for f in sorted(glob.glob(os.path.join(out_dir, "replays", "*", "*.html"))):
        agent = os.path.basename(os.path.dirname(f))
        try:
            r = parse_replay(open(f, encoding="utf-8").read(), bot_name(agent))
        except Exception:
            continue
        tag = os.path.basename(f).split(" - ", 1)[-1]
        if (tag, agent) in done_tags:
            continue
        done_tags.add((tag, agent))
        for fa in r["faints"]:
            if fa["who"] == r["us"]:
                faint_by_mon[fa["species"]][fa["cause"]] += 1
        for mv, n in (r["into_immunities"].get(r["us"], {}) or {}).items():
            wasted[mv] += n
    if faint_by_mon:
        lines += ["## What knocks out our mons most (all bot-side replays)", ""]
        for sp, c in sorted(faint_by_mon.items(), key=lambda kv: -sum(kv[1].values()))[:10]:
            lines.append(f"- {sp}: fainted {sum(c.values())}x, mostly to {', '.join(f'{m} ({n})' for m, n in c.most_common(3))}")
        lines.append("")
    if wasted:
        lines += ["## Moves wasted into immunities", "", ", ".join(f"{m} x{n}" for m, n in wasted.most_common(8)), ""]
    return "\n".join(lines)


# ----------------------------------------------------------------------------- wider team pool

def species_in_pool(teams_dir: str) -> Counter:
    """How many team files each species appears in."""
    c = Counter()
    for f in glob.glob(os.path.join(teams_dir, "*.txt")):
        try:
            sets = parse_team(open(f, encoding="utf-8").read())
        except Exception:
            continue
        for sid in {to_id(s.species) for s in sets}:
            c[sid] += 1
    return c


def cover_library(stats, dex: Dex, lib, teams_dir: str, per_species: int = 2, centralised: int = 3, progress=print) -> List[str]:
    """For every species in the set library that no team in `teams_dir` uses yet, build `per_species` different teams
    around it. Variety comes from (a) a different library set as the anchor when there is one, and (b) keeping the
    most common team members of the existing pool, and the first team's mons, out of the candidate pool, so the
    result is not the same Suicune/Forretress/Gengar shell again."""
    from .core_builder import BuildConfig
    used = species_in_pool(teams_dir)
    common = {sid for sid, _ in used.most_common(centralised)}
    names = {sid: sets[0].species for sid, sets in lib.by_species.items() if sets}
    todo = [sid for sid in names if sid not in used and dex.has_species(names[sid])]
    progress(f"{len(todo)} library species are not in any team yet; building {per_species} teams for each.")
    written = []
    os.makedirs(teams_dir, exist_ok=True)
    for sid in sorted(todo):
        sets = lib.sets_for(names[sid])
        avoid = set(common)
        seen_texts = set()
        for i in range(per_species):
            anchor = sets[i % len(sets)]
            try:
                res = build_team(anchor, stats, dex, BuildConfig(avoid=set(avoid)), lib)
            except Exception as ex:
                progress(f"  {names[sid]}: skipped ({ex})")
                break
            text = format_team([m.pset for m in res.team])
            key = tuple(sorted(to_id(m.name) for m in res.team))
            if key in seen_texts or len(res.team) < 6:
                progress(f"  {names[sid]} #{i + 1}: same/short team, skipped")
                avoid |= {to_id(m.name) for m in res.team if m.name != res.anchor.name}
                continue
            seen_texts.add(key)
            ok, msgs = validate_cached(text)
            avoid |= {to_id(m.name) for m in res.team if m.name != res.anchor.name}
            if ok is False:
                progress(f"  {names[sid]} #{i + 1}: failed validation ({msgs[:1]}), skipped")
                continue
            path = os.path.join(teams_dir, f"cover-{sid}-{i + 1}.txt")
            open(path, "w", encoding="utf-8").write(text)
            write_anchor(path, res.anchor.name)
            written.append(path)
            progress(f"  {names[sid]:<12} #{i + 1} -> {path}   [{', '.join(m.name for m in res.team)}]")
    return written
