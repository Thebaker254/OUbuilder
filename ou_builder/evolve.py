"""evolve: an unattended loop that improves the team pool by selection.

One round =
  1. play ~500 games on the local ladder (bots pilot your teams),
  2. rank every team by its win rate IN THIS ROUND (draws count half; a small prior keeps 1-0 flukes from ranking first),
  3. retire the bottom half (moved to teams_retired/, or deleted with --hard-delete),
  4. fill the pool back up to 100 teams with one-change mutants of randomly chosen survivors,
  5. write a round summary, and go again.
  (Step 4 in detail: every surviving team is mutated ONCE, in random order, until the pool holds about 90 teams; then
  10 "counter-meta" teams are built against the teams now in the pool, to reach 100.)

Safety rails for running overnight:
  - a round that did not reach most of its games (server down, bots stuck) does NOT cull anything;
  - teams the server rejected are retired too;
  - create a file named STOP inside runs/evolve to finish the current round and stop;
  - re-running continues from the saved round number.
Win rates over ~10 games per team are noisy. Selection still drifts the pool the right way, but do not read much
into any single team's rank."""
from __future__ import annotations

import glob
import json
import os
import random
import shutil
import time
from typing import Dict, List, Optional, Tuple

from .arena import load_games, load_pool, read_anchor, run_arena, write_anchor
from .sets import format_team
from .ids import to_id
from .mutate import mutate_team
from .sets import parse_team


def team_scores(games: list, since: int = 0) -> Dict[str, Tuple[float, int]]:
    """{team: (score, games)} from games[since:]; a win is 1, a draw 0.5."""
    out: Dict[str, List[float]] = {}
    for g in games[since:]:
        t = g.get("team")
        if not t or g.get("mirror"):
            continue
        draw = g.get("result") == "draw" or (g.get("result") is None and g.get("won") is None)
        v = 0.5 if draw else (1.0 if g.get("won") else 0.0)
        e = out.setdefault(t, [0.0, 0])
        e[0] += v
        e[1] += 1
    return {t: (v[0], v[1]) for t, v in out.items()}


def rank_teams(names: List[str], scores: Dict[str, Tuple[float, int]], rng: random.Random) -> List[Tuple[str, float, int]]:
    """Best first. Rate = (score + 1) / (games + 2), so unplayed teams sit at 0.5 and tiny samples are pulled to the middle."""
    rows = []
    for n in names:
        sc, g = scores.get(n, (0.0, 0))
        rows.append(((sc + 1.0) / (g + 2.0), rng.random(), n, g))
    rows.sort(reverse=True)
    return [(n, rate, g) for rate, _, n, g in rows]


def split_survivors(ranking: List[Tuple[str, float, int]], keep: float = 0.5) -> Tuple[List[str], List[str]]:
    k = max(1, int(round(len(ranking) * keep)))
    return [r[0] for r in ranking[:k]], [r[0] for r in ranking[k:]]


def retire(teams_dir: str, retired_dir: str, names: List[str], hard: bool = False) -> int:
    n = 0
    os.makedirs(retired_dir, exist_ok=True)
    for name in names:
        for ext in (".txt", ".anchor"):
            src = os.path.join(teams_dir, name + ext)
            if not os.path.exists(src):
                continue
            if hard:
                os.remove(src)
            else:
                dst = os.path.join(retired_dir, name + ext)
                if os.path.exists(dst):
                    os.remove(dst)
                shutil.move(src, dst)
        n += 1
    return n


def _root(name: str) -> str:
    import re
    return re.sub(r"(-g\d+-\d+)+$", "", name)


def _team_key(text: str) -> tuple:
    return tuple(sorted((to_id(s.species), to_id(s.item), tuple(sorted(to_id(m) for m in s.moves)))
                        for s in parse_team(text)))


def refill(teams_dir: str, target: int, stats, dex, lib, rng: random.Random, round_no: int, out_dir: str,
           validate=None, counter_n: int = 0, max_passes: int = 3, progress=print, human_weight: float = 50.0,
           cover_n: int = 0, dump_n: int = 0, dump_path: Optional[str] = None) -> List[str]:
    """Top the pool up to `target` teams:
      0. add cover_n "cover" teams, each built around a random Pokemon that no team in the pool uses any more,
         then dump_n teams picked from the team dump file (see teamdump.py);
      1. mutate each existing team ONCE (one-change variants), in random order, until the pool holds target - counter_n teams;
      2. add counter_n "counter-meta" teams built against what is in the pool now (plus any human games).
    Returns the new team names."""
    from .core_builder import pick_threats
    names = sorted(os.path.splitext(os.path.basename(f))[0] for f in glob.glob(os.path.join(teams_dir, "*.txt")))
    if not names:
        return []
    texts = {n: open(os.path.join(teams_dir, n + ".txt"), encoding="utf-8").read() for n in names}
    seen = {_team_key(t) for t in texts.values() if parse_team(t)}
    lin_path = os.path.join(out_dir, "lineage.json")
    try:
        lineage = json.load(open(lin_path, encoding="utf-8"))
    except (OSError, ValueError):
        lineage = {}
    if len(names) >= target:
        progress(f"    pool already has {len(names)} teams (target {target}); not creating any new ones.")
        return []
    made, counter = [], {}
    threats = pick_threats(dex, stats, 20, set(), lib)
    cache: dict = {}
    counter_n = min(counter_n, max(0, target - len(names)))
    cover_n = min(cover_n, max(0, target - len(names) - counter_n))
    dump_n = min(dump_n, max(0, target - len(names) - counter_n - cover_n))
    # ---- cover teams: random Pokemon that dropped out of the pool, so good ones are not lost for good
    if cover_n > 0:
        try:
            cover_made = _cover_teams(teams_dir, cover_n, stats, dex, lib, rng, round_no, validate, seen, lineage, progress)
        except Exception as ex:
            progress(f"    cover-team step failed ({type(ex).__name__}: {ex}); continuing without it.")
            cover_made = []
        made.extend(cover_made)
    else:
        cover_made = []
    dump_made: List[str] = []
    if dump_n > 0:
        try:
            dump_made = _dump_teams(teams_dir, dump_n, dex, rng, round_no, validate, seen, lineage, out_dir, dump_path, progress)
        except Exception as ex:
            progress(f"    team-dump step failed ({type(ex).__name__}: {ex}); continuing without it.")
        made.extend(dump_made)
    quota = max(0, target - counter_n - len(names) - len(cover_made) - len(dump_made))
    parents = list(names)
    t0 = time.time()
    base = len(made)                                   # cover and dump teams are already in `made`; the quota counts mutants only
    for _pass in range(max_passes):
        if len(made) - base >= quota:
            break
        rng.shuffle(parents)
        progressed = False
        for parent in parents:
            if len(made) - base >= quota:
                break
            try:
                muts = mutate_team(texts[parent], stats, dex, lib, 4,
                                   anchor=read_anchor(os.path.join(teams_dir, parent + ".txt")), rng=rng,
                                   threats=threats, cache=cache, name=parent)
            except Exception as ex:                              # a parent that cannot be mutated is just skipped
                progress(f"    could not mutate {parent}: {type(ex).__name__}: {ex}")
                continue
            rng.shuffle(muts)
            for m in muts:
                key = _team_key(m.text)
                if key in seen:
                    continue
                if validate is not None:
                    ok, msgs = validate(m.text)
                    if ok is False:
                        continue
                root = _root(parent)
                k = counter.get(root, 0) + 1
                while os.path.exists(os.path.join(teams_dir, f"{root}-g{round_no}-{k}.txt")):
                    k += 1
                counter[root] = k
                name = f"{root}-g{round_no}-{k}"
                path = os.path.join(teams_dir, name + ".txt")
                open(path, "w", encoding="utf-8").write(m.text)
                anchor = read_anchor(os.path.join(teams_dir, parent + ".txt"))
                if anchor:
                    write_anchor(path, anchor)
                lineage[name] = {"parent": parent, "op": m.op, "change": m.description, "round": round_no,
                                 "calc_delta": round(m.delta, 4)}
                seen.add(key)
                made.append(name)
                progressed = True
                if (len(made) - base) % 5 == 0 or len(made) - base == quota:
                    progress(f"    mutants {len(made) - base}/{quota} ({int(time.time() - t0)} s)")
                break
        if not progressed:
            break
    if len(made) - base < quota:
        progress(f"    only {len(made) - base} of {quota} mutants could be made (no new one-change variants found).")
    # ---- counter-meta teams
    if counter_n > 0:
        try:
            from .meta import auto_alpha, collect_meta, counter_teams
            from .validate import validate_cached
            meta = collect_meta(teams_dir, out_dir, human_weight)
            if meta.n_teams:
                progress(f"    building {counter_n} counter-meta teams against {meta.n_teams:g} teams "
                         f"(most common: {', '.join(n for n, _ in meta.top(5))})")
                made_c = 0
                for res in counter_teams(stats, meta, dex, lib, counter_n * 2, auto_alpha(meta), progress=progress):
                    if made_c >= counter_n:
                        break
                    text = format_team([m.pset for m in res.team])
                    key = _team_key(text)
                    if key in seen:
                        continue
                    if validate is not None:
                        ok, _ = validate(text)
                        if ok is False:
                            continue
                    name = f"counter-g{round_no}-{to_id(res.anchor.name)}"
                    path = os.path.join(teams_dir, name + ".txt")
                    open(path, "w", encoding="utf-8").write(text)
                    write_anchor(path, res.anchor.name)
                    lineage[name] = {"parent": None, "op": "counter-meta", "round": round_no,
                                     "change": f"built to beat the current pool, anchor {res.anchor.name}"}
                    seen.add(key)
                    made.append(name)
                    made_c += 1
                progress(f"    {made_c} counter-meta teams added.")
        except Exception as ex:
            progress(f"    counter-meta step failed ({type(ex).__name__}: {ex}); continuing without it.")
    json.dump(lineage, open(lin_path, "w", encoding="utf-8"), indent=1)
    return made


def _cover_teams(teams_dir, n, stats, dex, lib, rng, round_no, validate, seen, lineage, progress) -> List[str]:
    """Build up to n teams, each around a randomly chosen Pokemon that no team currently in the pool contains."""
    from .arena import species_in_pool, write_anchor
    from .core_builder import BuildConfig, build_team
    from .role_suggest import set_for
    used = species_in_pool(teams_dir)
    common = {sid for sid, _ in used.most_common(3)}          # keep the usual shell out so the teams really differ
    names = {}
    if lib:
        names.update({sid: ss[0].species for sid, ss in lib.by_species.items() if ss})
    for e in stats.ranked(80):
        names.setdefault(to_id(e.name), e.name)
    free = [nm for sid, nm in names.items() if sid not in used and dex.has_species(nm)]
    rng.shuffle(free)
    progress(f"    cover teams: {len(free)} Pokemon are in no team right now; building {n} around random ones.")
    made = []
    for nm in free:
        if len(made) >= n:
            break
        pset, _src = set_for(nm, stats, lib, dex)
        if pset is None:
            continue
        try:
            res = build_team(pset, stats, dex, BuildConfig(avoid=set(common)), lib)
        except Exception:
            continue
        if len(res.team) < 6:
            continue
        text = format_team([m.pset for m in res.team])
        key = _team_key(text)
        if key in seen:
            continue
        if validate is not None:
            ok, _ = validate(text)
            if ok is False:
                continue
        name = f"cover-g{round_no}-{to_id(res.anchor.name)}"
        path = os.path.join(teams_dir, name + ".txt")
        if os.path.exists(path):
            continue
        open(path, "w", encoding="utf-8").write(text)
        write_anchor(path, res.anchor.name)
        lineage[name] = {"parent": None, "op": "cover", "round": round_no,
                         "change": f"built around {res.anchor.name}, which no team in the pool used"}
        seen.add(key)
        made.append(name)
        progress(f"    cover {len(made)}/{n}: {res.anchor.name}")
    if len(made) < n:
        progress(f"    only {len(made)} of {n} cover teams could be built.")
    return made


def _dump_teams(teams_dir, n, dex, rng, round_no, validate, seen, lineage, out_dir, dump_path, progress) -> List[str]:
    """Add n teams picked from the team dump (examples/teamdump.txt or data/teamdump.txt): ones not used before and
    not already in the pool, preferring the ones that bring in the most Pokemon the pool no longer has."""
    from .arena import species_in_pool, write_anchor
    from .teamdump import _sig, find_dump, find_samples, load_samples, load_used, pick_from_dump, save_used, split_dump
    path = find_dump(".", dump_path)
    samples_dir = find_samples(".")
    if not path and not samples_dir:
        progress("    team dump: no teamdump.txt found (put one in the data folder); skipping.")
        return []
    teams = split_dump(open(path, encoding="utf-8", errors="replace").read()) if path else []
    if samples_dir:                                  # the SampleTeams folder is one more author (teams already in the dump are skipped)
        teams += load_samples(samples_dir, {_sig(t) for _, t in teams})
    used = load_used(out_dir)
    picks = pick_from_dump(teams, n, species_in_pool(teams_dir), used, seen, _team_key, rng, validate, dex, progress)
    save_used(out_dir, used)
    left = sum(1 for _ in teams) - len(used)
    made = []
    for name, text, new in picks:
        slug = to_id(name)[:24] or "team"
        tname, k = f"dump-g{round_no}-{slug}", 2
        while os.path.exists(os.path.join(teams_dir, tname + ".txt")):
            tname, k = f"dump-g{round_no}-{slug}-{k}", k + 1
        path_t = os.path.join(teams_dir, tname + ".txt")
        open(path_t, "w", encoding="utf-8").write(text)
        mons = parse_team(text)
        write_anchor(path_t, mons[0].species)
        lineage[tname] = {"parent": None, "op": "dump", "round": round_no,
                          "change": f"picked from the team dump ('{name}'); {new} Pokemon the pool did not have"}
        seen.add(_team_key(text))
        made.append(tname)
        progress(f"    dump {len(made)}/{n}: {name} ({new} new Pokemon)")
    if len(made) < n:
        progress(f"    only {len(made)} of {n} dump teams were usable (about {max(0, left)} unused teams left in the dump).")
    return made


def summary_md(round_no, ranking, survivors, retired, made, games_played, rejected, lineage) -> str:
    out = [f"# Evolution round {round_no}", "",
           f"Games logged this round: {games_played}. Teams ranked: {len(ranking)}. Kept {len(survivors)}, retired {len(retired)}, "
           f"mutants added {len(made)}." + (f" Rejected by the server: {', '.join(rejected)}." if rejected else ""), "",
           "## Best teams this round", "", "| Team | Rate (smoothed) | Games |", "|---|---|---|"]
    for n, rate, g in ranking[:15]:
        out.append(f"| {n} | {100 * rate:.0f}% | {g} |")
    out += ["", "## Worst teams (retired)", "", "| Team | Rate | Games |", "|---|---|---|"]
    for n, rate, g in ranking[-10:]:
        out.append(f"| {n} | {100 * rate:.0f}% | {g} |")
    if made:
        out += ["", "## New mutants", ""]
        for n in made:
            L = lineage.get(n, {})
            out.append(f"- {n}  <-  {L.get('parent', '?')}: {L.get('change', '')}")
    return "\n".join(out) + "\n"


def run_evolution(dex, usage, lib, teams_dir="teams", out_dir="runs", personas=None, round_games=500, target=100,
                  keep=0.5, rounds=0, hours=0.0, battle_format="gen3ou", seed=None, validate=True, hard_delete=False,
                  min_fraction=0.4, mode="ladder", counter_n=10, progress=print, cover_n=5, dump_n=5, dump_path=None,
                  what="teams", bot_pop=6, min_team_games=100, min_bot_games=100, finish_fraction=0.5):
    """what: "teams" evolves the team pool, "bots" evolves bot variants on a frozen pool, "both" does both from the
    same games. A round ends when finish_fraction of the bots that have a game quota have played theirs (the slow
    lookahead bot has no quota and just plays until then)."""
    from . import botevo
    from .arena import PERSONAS
    personas = list(personas or ["greedy", "mixup", "aggro", "stall", "tft"])
    do_teams, do_bots = what in ("teams", "both"), what in ("bots", "both")
    evo_dir = os.path.join(out_dir, "evolve")
    os.makedirs(evo_dir, exist_ok=True)
    retired_dir = teams_dir.rstrip("/\\") + "_retired"
    state_path = os.path.join(evo_dir, "state.json")
    try:
        state = json.load(open(state_path, encoding="utf-8"))
    except (OSError, ValueError):
        state = {"round": 0}
    rng = random.Random(seed)
    stop_file = os.path.join(evo_dir, "STOP")
    stop_games = os.path.join(evo_dir, "STOP_GAMES")          # "Stop after these games": end the round now, tidy up, stop
    cull_file = os.path.join(evo_dir, "CULL")
    for f in (stop_games, cull_file):
        if os.path.exists(f):
            os.remove(f)                                       # leftovers from an earlier run
    t_start = time.time()
    log_path = os.path.join(out_dir, "games.jsonl")
    bad_path = os.path.join(out_dir, "bad_teams.txt")
    done_rounds = 0
    while True:
        if os.path.exists(stop_file):
            progress("STOP file found; stopping before the next round.")
            break
        if rounds and done_rounds >= rounds:
            break
        if hours and (time.time() - t_start) > hours * 3600:
            progress(f"Time limit of {hours} hours reached; stopping.")
            break
        state["round"] += 1
        r = state["round"]
        start = len(load_games(log_path))
        bad_start = _count_lines(bad_path)
        pool_n = len(load_pool(teams_dir))
        bots = botevo.load_bots(out_dir) if do_bots else {"active": {}, "retired": {}}
        if do_bots and len(bots["active"]) < bot_pop:
            for n in botevo.seed(bots, bot_pop, r, rng, progress, species=botevo.pool_species(load_pool(teams_dir))):
                progress(f"  new bot variant {n}: {bots['active'][n]['change']}")
            botevo.save_bots(out_dir, bots)
        round_personas = personas + [n for n in botevo.register(bots) if n not in personas]
        n_quota = max(1, sum(1 for x in round_personas if not PERSONAS[x].no_quota))
        progress(f"\n===== Evolution round {r} ({what}): {pool_n} teams, {len(round_personas)} bots, playing about {round_games} games =====")
        want_lines = round_games * 2                      # each bot-vs-bot battle is logged once per side
        attempts = 0
        while True:
            got = len(load_games(log_path)) - start
            if got >= want_lines * min_fraction or attempts >= 4:
                break
            remaining = max(2, want_lines - got)
            per_agent = max(2, -(-remaining // n_quota))
            batch = max(1, per_agent // max(1, pool_n))      # enough games per team slot that every team gets played
            attempts += 1
            try:
                run_arena(dex, usage, teams_dir, mode, per_agent, round_personas, battle_format, out_dir, batch,
                          None if seed is None else seed + r * 10 + attempts, validate, None, 0, lib, shuffle=True,
                          finish_fraction=finish_fraction, stop_paths=(stop_games,))
            except SystemExit as e:
                progress(f"  arena stopped: {e}")
            except Exception as e:
                progress(f"  arena error: {type(e).__name__}: {e}")
            got = len(load_games(log_path)) - start
            progress(f"  round {r}: {got} game records so far (about {want_lines} if every bot with a quota finished).")
            if os.path.exists(stop_games):
                progress("  Stop after these games: finishing the round with the games played so far.")
                break
            if got < want_lines * min_fraction:
                progress("  too few games; waiting 30 s before trying again (is the Showdown server still running? If the log says 'Someone is already using the name', restart the server).")
                time.sleep(30)
        games = load_games(log_path)
        played = len(games) - start
        stopping = os.path.exists(stop_games)
        if played < want_lines * min_fraction and not (stopping and played > 0):
            progress(f"  Round {r}: only {played} game records (needed {int(want_lines * min_fraction)}). Not culling anything. Stopping so you can check the server.")
            state["round"] -= 1
            break
        names = sorted(os.path.splitext(os.path.basename(f))[0] for f in glob.glob(os.path.join(teams_dir, "*.txt")))
        rejected = _bad_since(bad_path, bad_start)
        rejected = [n for n in rejected if n in names]
        made, retired_names, survivors = [], list(rejected), [n for n in names if n not in rejected]
        scores = team_scores(games, 0)                    # every game so far, so a team's record only counts once it is big enough
        ranked = rank_teams([n for n in names if n not in rejected], scores, rng)
        if do_teams:
            eligible = [x for x in ranked if x[2] >= min_team_games]
            young = len(ranked) - len(eligible)
            _, losers = split_survivors(eligible, keep) if len(eligible) >= 2 else (eligible, [])
            retired_names = losers + rejected
            survivors = [x[0] for x in ranked if x[0] not in set(losers)]
            retire(teams_dir, retired_dir, retired_names, hard_delete)
            progress(f"  retired {len(losers)} of the {len(eligible)} teams with {min_team_games}+ games ({young} younger teams are safe), "
                     f"plus {len(rejected)} rejected by the server; {len(survivors)} teams remain.")
            check = None
            if validate:
                from .validate import validate_cached
                check = lambda t: validate_cached(t, battle_format)
            made = refill(teams_dir, target, usage, dex, lib, rng, r, out_dir, check, counter_n, progress=progress, cover_n=cover_n,
                          dump_n=dump_n, dump_path=dump_path)
        extra = ""
        if do_bots:
            res = botevo.evolve_bots(bots, games, bot_pop, r, rng, min_bot_games, keep, progress)
            botevo.save_bots(out_dir, bots)
            extra = "\n".join(botevo.summary_lines(res, bots, games, personas)) + "\n"
            progress(f"  bots: retired {len(res['retired'])} ({', '.join(res['retired']) or 'none'}), added {len(res['born'])} "
                     f"({', '.join(res['born']) or 'none'}); best now {res['table'][0][0]} {100 * res['table'][0][1]:.0f}%" if res["table"] else "  bots: none yet")
        try:
            lineage = json.load(open(os.path.join(out_dir, "lineage.json"), encoding="utf-8"))
        except (OSError, ValueError):
            lineage = {}
        md = summary_md(r, ranked, survivors, retired_names, made, played, rejected, lineage) + extra
        open(os.path.join(evo_dir, f"round-{r:03d}.md"), "w", encoding="utf-8").write(md)
        json.dump(state, open(state_path, "w", encoding="utf-8"))
        top = ", ".join(f"{n} {100 * rate:.0f}%" for n, rate, _ in ranked[:3])
        progress(f"  added {len(made)} new teams; pool is now {len(load_pool(teams_dir))} teams. Top: {top}")
        done_rounds += 1
        if os.path.exists(cull_file):                          # the Cull button was pressed during the round
            try:
                scope = open(cull_file, encoding="utf-8").read().strip() or "both"
                os.remove(cull_file)
                from .liveevo import offline_cull
                res = offline_cull(teams_dir, out_dir, scope if scope in ("teams", "bots", "both") else "both", 10, 12, hard_delete)
                progress(f"  Cull button: retired {len(res['teams'])} teams and {len(res['bots'])} bot variants with a record below 50%.")
            except Exception as ex:
                progress(f"  Cull request failed: {type(ex).__name__}: {ex}")
        if stopping:
            os.remove(stop_games)
            progress("  Stopped after the games, as asked.")
            break
    progress(f"\nEvolution finished after {done_rounds} round(s). Summaries are in {evo_dir}.")


def _count_lines(path: str) -> int:
    try:
        return sum(1 for _ in open(path, encoding="utf-8"))
    except OSError:
        return 0


def _bad_since(path: str, start: int) -> List[str]:
    try:
        lines = open(path, encoding="utf-8").read().splitlines()[start:]
    except OSError:
        return []
    return sorted({l.split("\t")[0] for l in lines if l.strip()})


def run_evolution_live(dex, usage, lib, teams_dir="teams", out_dir="runs", personas=None, target=100, hours=0.0, max_games=0,
                       battle_format="gen3ou", seed=None, validate=True, hard_delete=False, what="both", bot_pop=12, window=30,
                       cull_losses=18, per_loss=True, min_pool=12, progress=print, cover_n=5, dump_n=5, counter_n=0,
                       dump_path=None, refresh_every=300, learn=True, replay_every=2000, keep_replays=3000):
    """Live evolution (see liveevo.py): one long arena session in which every loss is analysed, every `window` games each bot and
    team is judged (cull at `cull_losses` losses, clone a 10-0, mutate), and new bots and teams join while the games go on."""
    from . import botevo
    from .arena import PERSONAS
    from .liveevo import LiveEvolver
    personas = list(personas or ["greedy", "mixup", "aggro", "stall", "tft"])
    do_teams, do_bots = what in ("teams", "both"), what in ("bots", "both")
    evo_dir = os.path.join(out_dir, "evolve")
    os.makedirs(evo_dir, exist_ok=True)
    state_path = os.path.join(evo_dir, "state.json")
    try:
        state = json.load(open(state_path, encoding="utf-8"))
    except (OSError, ValueError):
        state = {"round": 0}
    state["round"] += 1
    session = state["round"]
    stop_games, stop_file, cull_file = (os.path.join(evo_dir, n) for n in ("STOP_GAMES", "STOP", "CULL"))
    for f in (stop_games, stop_file, cull_file):
        if os.path.exists(f):
            os.remove(f)
    rng = random.Random(seed)
    log_path = os.path.join(out_dir, "games.jsonl")
    start_games = len(load_games(log_path))
    bots = botevo.load_bots(out_dir) if do_bots else {"active": {}, "retired": {}}
    if do_bots and not bots["active"]:
        for n in botevo.seed(bots, min(4, bot_pop), session, rng, progress, species=botevo.pool_species(load_pool(teams_dir)), fav_share=0.5):
            progress(f"  starting bot variant {n}: {bots['active'][n]['change']}")
        botevo.save_bots(out_dir, bots)
    run_personas = personas + [n for n in botevo.register(bots) if n not in personas]
    check = None
    if validate:
        from .validate import validate_cached
        check = lambda t: validate_cached(t, battle_format)
    if do_teams and len(load_pool(teams_dir)) < target:
        progress(f"  Filling the pool up to {target} teams before starting...")
        refill(teams_dir, target, usage, dex, lib, rng, session, out_dir, check, counter_n, progress=progress, cover_n=cover_n,
               dump_n=dump_n, dump_path=dump_path)
    progress(f"\n===== Live evolution, session {session} ({what}): window {window} games, cull at {cull_losses}+ losses, "
             f"{'analyse every bot loss, ' if per_loss and do_bots else ''}{target} teams max, {bot_pop} bot variants max =====")
    if do_bots:
        for n in sorted(bots["active"]):
            progress(f"  bot {n}: {botevo.describe(bots['active'][n]['base'], bots['active'][n]['params'])}")
    holder = {}

    def refresh():
        import glob as _g
        n_files = len(_g.glob(os.path.join(teams_dir, "*.txt")))
        return refill(teams_dir, min(target, n_files + cover_n + dump_n), usage, dex, lib, rng, session, out_dir, check, 0,
                      progress=progress, cover_n=cover_n, dump_n=dump_n, dump_path=dump_path)

    def factory(pool):
        holder["live"] = LiveEvolver(dex, usage, lib, teams_dir, out_dir, pool, what, window, cull_losses, target, bot_pop, min_pool,
                                     check, rng, progress, per_loss, hard_delete, session, load_games(log_path),
                                     refresh if (cover_n or dump_n) else None, refresh_every, learn,
                                     replay_every, keep_replays)
        return holder["live"]
    deadline = time.time() + hours * 3600 if hours else 0.0
    try:
        run_arena(dex, usage, teams_dir, "ladder", 10 ** 9, run_personas, battle_format, out_dir, 1, seed, validate, None, 0, lib,
                  shuffle=True, live_factory=factory, stop_paths=(stop_games, stop_file), deadline=deadline, max_games=max_games,
                  cull_file=cull_file)
    except SystemExit as e:
        progress(f"  arena stopped: {e}")
    except Exception as e:
        progress(f"  arena error: {type(e).__name__}: {e}")
    live = holder.get("live")
    games = load_games(log_path)
    played = len(games) - start_games
    lines = [f"# Live evolution, session {session}", "", f"{played} game records this session.", ""]
    if live is not None:
        lines += [live.summary(), ""]
        sc = botevo.persona_scores(games[start_games:])
        lines += ["## Bots this session", "", "| Bot | Games | Win % | Made from | Change |", "|---|---|---|---|---|"]
        for n, (score, g) in sorted(sc.items(), key=lambda kv: -botevo.rate(*kv[1])):
            info = live.bots["active"].get(n) or live.bots["retired"].get(n) or {}
            tag = " (retired)" if n in live.bots["retired"] else ""
            lines.append(f"| {n}{tag} | {g} | {100 * botevo.rate(score, g):.0f}% | {info.get('parent', '')} | {info.get('change', '')} |")
    open(os.path.join(evo_dir, f"live-{session:03d}.md"), "w", encoding="utf-8").write("\n".join(lines) + "\n")
    json.dump(state, open(state_path, "w", encoding="utf-8"))
    for f in (stop_games, stop_file):
        if os.path.exists(f):
            os.remove(f)
    progress(f"\nLive evolution finished: {played} games. Summary in {evo_dir}.")
