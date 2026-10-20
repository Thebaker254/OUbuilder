"""Command line: python -m ou_builder <command> ..."""
from __future__ import annotations

import argparse
import os
import sys
import time

from .analysis import member_from_set, threat_matrix, coverage_score, audit
from .core_builder import BuildConfig, build_team, pick_threats
from .dex import Dex
from .ids import to_id
from .report import matrix_csv, matrix_table, render_build, type_report
from .replay import opponent_team_text, parse_replay, render_review, review_to_json
from .friends_foes import friends_foes, to_csv
from .setlib import DEFAULT_URL, SetLibrary, fetch_sets
from .sets import format_team, parse_set, parse_team
from .stats import StatsUnavailable, UsageStats, fetch_usage
from .validate import validate_cached, validate_team


def _load_stats(a) -> UsageStats:
    if a.stats_file:
        return UsageStats.from_file(a.stats_file)
    return fetch_usage(a.format, a.cutoff, a.month, a.cache_dir)


def _load_dex(a) -> Dex:
    if not os.path.exists(a.dex):
        sys.exit(f"{a.dex} not found. Generate it with:\n  PS_DIR=/path/to/pokemon-showdown node node/dump_dex.js {a.dex}")
    return Dex.load(a.dex)


def _load_lib(a, dex):
    if a.sets_file and os.path.exists(a.sets_file):
        lib = SetLibrary.from_file(a.sets_file, dex)
        print(f"Set library: {lib.summary()} ({a.sets_file})")
        return lib
    print(f"No set library at {a.sets_file} (run 'fetch-sets' to add one); using averaged usage-stats sets.")
    return None


def _load_roles(a):
    from .roles import load_roles
    r = load_roles(a.compendium)
    if r is None:
        print("(No compendium found. Put ADV_OU_TEAMBUILDING_COMPENDIUM.txt in data\\compendium.txt to enable role checks.)")
    return r


def cmd_roles(a):
    from .roles import role_summary
    r = _load_roles(a)
    if r is None:
        sys.exit("Compendium file not found.")
    if a.species:
        print(f"{a.species}: " + (role_summary(a.species, r) or "not listed in the compendium"))
    elif a.role:
        key = r.find_key(a.role)
        if not key:
            sys.exit(f"No role matching {a.role!r}. Use 'roles' with no options to list them.")
        print(f"{key}")
        for tier in ("OU", "Non-OU"):
            names = [e.species + (f" ({e.note})" if e.note else "") + ("*" if e.situational else "")
                     for e in r.table[key][tier]]
            print(f"  {tier}: {', '.join(names) or '-'}")
    else:
        for k in r.keys():
            print(f"{k}  [{len(r.table[k]['OU'])} OU, {len(r.table[k]['Non-OU'])} non-OU]")


def cmd_role_gaps(a):
    from .role_suggest import suggest_for_role
    from .roles import missing_roles
    dex, st = _load_dex(a), _load_stats(a)
    r = _load_roles(a)
    if r is None:
        sys.exit("Compendium file not found.")
    lib = _load_lib(a, dex)
    sets = parse_team(open(a.team, encoding="utf-8").read())
    members = [member_from_set(dex, s, "given") for s in sets]
    threats = pick_threats(dex, st, a.threats, set(), lib)
    if a.role:
        key = r.find_key(a.role)
        if not key:
            sys.exit(f"No role matching {a.role!r}.")
        wanted = [(key, "asked", f"Candidates for {key}")]
    else:
        wanted = missing_roles([m.name for m in members], r)
        if not wanted:
            print("Every required role is covered by the team.")
            return
    for key, level, msg in wanted:
        print(f"\n{msg}  [{key}]")
        ranked, nodata = suggest_for_role(key, r, members, threats, dex, st, lib, a.top)
        for x in ranked:
            note = f" [{x['note']}]" if x["note"] else ""
            print(f"  {x['name']:<12} {x['tier']:<7} coverage {x['coverage']:.2f} ({x['gain']:+.3f}){note}  via {x['source']}")
        if nodata:
            print(f"  No set data (add via fetch-sets / a pokepaste): {', '.join(nodata)}")


def cmd_smogon_sets(a):
    from . import smogon_sets
    from .roles import DEFAULT_PATHS
    dex = _load_dex(a)
    comp = a.compendium or next((p for p in DEFAULT_PATHS if os.path.exists(p)), None)
    smogon_sets.run(a.sets_file, None if a.no_roles else comp, dex, download_first=a.download)


def cmd_fetch_sets(a):
    path = fetch_sets(a.url or [DEFAULT_URL], a.sets_file)
    try:                                       # the Smogon dex sets (examples/smogon_rs_sets.txt) are added back after every download
        from . import smogon_sets
        if os.path.exists(smogon_sets.SHIPPED):
            new, _ = smogon_sets.merge(path, open(smogon_sets.SHIPPED, encoding="utf-8").read())
            print(f"Smogon RS dex sets added back: {len(new)}")
    except Exception as ex:
        print(f"(Could not add the Smogon dex sets: {ex})")
    dex = Dex.load(a.dex) if os.path.exists(a.dex) else None
    lib = SetLibrary.from_file(path, dex)
    print(f"Saved to {path}: {lib.summary()}")
    if lib.skipped:
        print(f"  Could not parse {len(lib.skipped)} block(s): {', '.join(lib.skipped[:5])}")
    if lib.unknown_species:
        print(f"  Species not in Gen 3 data (ignored): {', '.join(sorted(lib.unknown_species))}")
    if lib.unknown_moves:
        top = sorted(lib.unknown_moves.items(), key=lambda kv: -kv[1])[:10]
        print("  Moves the data does not know (calc will skip them): " + ", ".join(f"{m} x{n}" for m, n in top))


def cmd_friends_foes(a):
    st = _load_stats(a)
    names = [x.species for x in parse_team(open(a.team, encoding="utf-8").read())]
    res = friends_foes(names, st)
    os.makedirs(a.out, exist_ok=True)
    path = os.path.join(a.out, "friends_foes.csv")
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(to_csv(res))
    for r in res["rows"]:
        print(f"\n{r['member']}  {r['note']}")
        print("  Teammates:  ", ", ".join(r["teammates"]) or "-")
        print("  Checks:     ", ", ".join(r["checks"]) or "-")
        print("  Counters to your counters:", ", ".join(r["counters"]) or "-")
    print("\nMost common checks across the team:", ", ".join(f"{n} x{c}" for n, c in res["team_checks"][:10]))
    print(f"Wrote {path}")


def cmd_review_replay(a):
    text = open(a.file, encoding="utf-8", errors="replace").read()
    r = parse_replay(text, a.me or "")
    rep_text = render_review(r)
    print(rep_text)
    os.makedirs(a.out, exist_ok=True)
    base = os.path.splitext(os.path.basename(a.file))[0]
    with open(os.path.join(a.out, base + ".json"), "w", encoding="utf-8") as f:
        f.write(review_to_json(r))
    with open(os.path.join(a.out, base + ".md"), "w", encoding="utf-8") as f:
        f.write(rep_text)
    print(f"Saved {a.out}/{base}.json and .md")
    if a.save_opponent:
        os.makedirs(os.path.dirname(a.save_opponent) or ".", exist_ok=True)
        with open(a.save_opponent, "w", encoding="utf-8") as f:
            f.write(opponent_team_text(r))
        print(f"Saved the opponent's revealed team (partial sets) to {a.save_opponent}")


def cmd_fetch(a):
    st = fetch_usage(a.format, a.cutoff, a.month, a.cache_dir)
    print(f"Loaded {st.meta}; {len(st.entries)} species. Top 10:")
    for e in st.ranked(10):
        print(f"  {e.name:<14}{e.usage * 100:5.1f}%")


def cmd_inspect(a):
    """Show the raw stats layout for one species (for diagnosing format problems)."""
    import json
    st = _load_stats(a)
    e = st.get(a.species)
    if not e:
        sys.exit(f"{a.species} not found in the stats.")
    print("Top-level keys:", list(e.raw.keys()))
    for key, val in e.raw.items():
        if isinstance(val, dict):
            first = list(val.items())[:3]
            print(f"\n{key}  ({len(val)} entries), first 3:")
            for k, v in first:
                print("  ", json.dumps(k), "->", json.dumps(v))
        else:
            print(f"\n{key}: {val!r}")
    print(f"\nParsed checks understood: {len(e.checks())} of {len(e.raw.get('Checks and Counters', {}))}")


def cmd_build(a):
    dex, st = _load_dex(a), _load_stats(a)
    anchor = parse_set(open(a.set, encoding="utf-8").read())
    cfg = BuildConfig(n_threats=a.threats, roles=_load_roles(a), lead=a.lead)
    lib = _load_lib(a, dex)
    res = build_team(anchor, st, dex, cfg, lib)
    out_dir = os.path.join(a.out, to_id(res.anchor.name))
    os.makedirs(out_dir, exist_ok=True)
    team_text = format_team([m.pset for m in res.team])
    with open(os.path.join(out_dir, "team.txt"), "w", encoding="utf-8") as f:
        f.write(team_text)
    with open(os.path.join(out_dir, "report.md"), "w", encoding="utf-8") as f:
        f.write(render_build(res, dex))
    with open(os.path.join(out_dir, "threat_matrix.csv"), "w", encoding="utf-8") as f:
        f.write(matrix_csv(res.rows))
    print(f"Team: {', '.join(m.name for m in res.team)}")
    print(f"Coverage score {res.coverage:.2f}; wrote {out_dir}/{{team.txt,report.md,threat_matrix.csv}}")
    for f_ in res.findings:
        if f_.level == "warn":
            print(f"  WARN: {f_.text}")
    ok, msgs = validate_team(team_text)
    print("Validation:", "skipped" if ok is None else ("OK" if ok else "FAILED"))
    for m in msgs:
        print("  ", m)


def cmd_analyze(a):
    dex, st = _load_dex(a), _load_stats(a)
    sets = parse_team(open(a.team, encoding="utf-8").read())
    members = [member_from_set(dex, s, "given") for s in sets]
    threats = pick_threats(dex, st, a.threats, set(), _load_lib(a, dex))
    rows = threat_matrix(members, threats, dex)
    print(type_report(members), "\n")
    print(matrix_table(rows), f"\n\nCoverage score: {coverage_score(rows):.2f}\n")
    roles = _load_roles(a)
    if roles is not None:
        from .roles import role_summary
        print("Roles:\n" + "\n".join(f"  {m.name}: {role_summary(m.name, roles) or '(not listed)'}" for m in members) + "\n")
    for f in audit(members, rows, threats, st, dex, roles):
        print(f"- {f.level.upper()}: {f.text}")


def _complete_text(a, sets, dex, st) -> str:
    from .complete import complete_team
    res = complete_team(sets, st, dex, BuildConfig(roles=_load_roles(a)), _load_lib(a, dex), a.size)
    print(f"Partial team ({len(sets)} Pokemon): the builder added {len(res.added)}: {', '.join(res.added) or 'nothing'}.")
    for n in res.notes:
        print("  note:", n)
    text = format_team(res.sets)
    ok, msgs = validate_team(text)
    print("  Showdown validation of the finished team:", "skipped" if ok is None else ("OK" if ok else "FAILED"))
    for m in msgs:
        print("   ", m)
    return text


def cmd_complete(a):
    dex, st = _load_dex(a), _load_stats(a)
    sets = parse_team(open(a.team, encoding="utf-8").read())
    text = _complete_text(a, sets, dex, st)
    out = a.out or os.path.splitext(a.team)[0] + "_complete.txt"
    with open(out, "w", encoding="utf-8") as fh:
        fh.write(text if text.endswith("\n") else text + "\n")
    print(f"Wrote {out}")


def cmd_coach(a):
    from . import coach
    dex, st = _load_dex(a), _load_stats(a)
    text = open(a.team, encoding="utf-8").read()
    name = a.name or os.path.splitext(os.path.basename(a.team))[0]
    sets = parse_team(text)
    if len(sets) < a.size and not a.no_complete:
        text = _complete_text(a, sets, dex, st)
    plan = coach.write_bot(text, dex, st, name, a.out or "", a.nick or "", a.avatar or "", a.foes)
    out = a.out or os.path.join("examples", "coach")
    print(f"Wrote {out}\\{plan['team_file']}, {coach.to_id(name)}.json and {coach.to_id(name)}_guide.txt")
    print(f"Bot: Bot{plan['nick']} (agent name '{plan['persona']}'). It appears in the UI's agent list and in --agents from now on.")
    print(f"Read {coach.to_id(name)}_guide.txt to see its plan; edit {coach.to_id(name)}.json to change it.")
    for fid, an in list(plan["answers"].items())[:8]:
        print(f"  vs {an['name']}: " + (" > ".join(plan["mons"][x]["species"] for x in an["switch"]) or "no good answer"))


def cmd_rogue(a):
    from . import rogue_web
    dex = _load_dex(a)
    app = rogue_web.RogueApp(dex, a.save, seed=a.seed, persona=a.persona, fmt=a.format)
    rogue_web.serve(app, a.port, not a.no_browser)


def cmd_rogue_setup(a):
    from . import psserver
    changed = psserver.add_custom_game(a.ps_dir)
    print("Added '[Gen 3] Custom Game' to the server's formats. Restart the Showdown server." if changed
          else "The server already offers '[Gen 3] Custom Game'. Nothing to do.")


def cmd_validate(a):
    ok, msgs = validate_team(open(a.team, encoding="utf-8").read(), a.ps_dir, "gen3ou")
    print("skipped" if ok is None else ("OK" if ok else "INVALID"))
    print("\n".join(msgs))


def cmd_gauntlet(a):
    from .gauntlet import run_gauntlet
    run_gauntlet(open(a.team, encoding="utf-8").read(), a.gauntlet_dir, a.games, a.out)


def cmd_make_teams(a):
    from .arena import make_teams
    dex, st = _load_dex(a), _load_stats(a)
    lib = _load_lib(a, dex)
    inc = [a.include] if a.include else []
    if a.cover_library:
        from .arena import cover_library
        if lib is None:
            sys.exit("No set library (run fetch-sets first).")
        paths = cover_library(st, dex, lib, a.out, a.per_species)
        print(f"{len(paths)} new team files in {a.out}")
        return
    paths = make_teams(st, dex, lib, a.n, a.out, skip=(a.skip or "").split(","), include_files=inc)
    print(f"{len(paths)} team files in {a.out}")


def cmd_pace(a):
    """Games per hour, game length and waiting time of every bot (why does one bot play so many fewer games?)."""
    from .arena import load_games
    from .pace import report
    games = load_games(os.path.join(a.out, "games.jsonl"))
    from .botevo import load_bots
    b = load_bots(a.out)
    text = report(games, a.hours, born=set(b["active"]) | set(b["retired"]))
    print(text)
    with open(os.path.join(a.out, "pace.txt"), "w", encoding="utf-8") as fh:
        fh.write(text)
    print(f"(also written to {os.path.join(a.out, 'pace.txt')})")


def cmd_trim_replays(a):
    """Learn from every replay not read yet, then delete the old ones (keeps the newest --keep). Frees disk space and makes later reads fast."""
    from . import foemodel, replaystore, spenser, valuemodel
    from .brain import PERSONAS
    out = a.out
    models = {"foe": foemodel.activate(os.path.join(out, "foe_model.json")), "value": valuemodel.activate(out), "spen": spenser.activate(out)}
    foe_dirs = [(os.path.join(out, "replays"), 1.0, True), ("replays_pro", foemodel.pro_weight())]
    root = os.path.join(out, "replays")
    files = replaystore.list_replays(root)
    print(f"{len(files)} replays in {root} ({sum(f[1] for f in files) / 1e6:.0f} MB). Reading the ones no model has read yet (this can take a while the first time)...")
    msg = replaystore.cycle(out, models, foe_dirs, a.keep, print, {n for n in PERSONAS if n})
    print(msg)


def cmd_prune_replays(a):
    from .replaycut import prune
    prune(".")


def cmd_fetch_replays(a):
    from .fetch_replays import fetch_all, replay_ids
    ids = replay_ids(open(a.urls, encoding="utf-8", errors="replace").read())
    if not ids:
        sys.exit(f"No replay.pokemonshowdown.com links found in {a.urls}.")
    print(f"{len(ids)} replay links. Downloading to {a.out} (about {len(ids) * a.delay / 60:.1f} minutes)...")
    got, skipped, failed = fetch_all(ids, a.out, a.delay)
    print(f"Done: {got} downloaded, {skipped} already there, {len(failed)} failed.")
    if failed:
        print("Failed (private/expired links, or no internet): " + ", ".join(failed[:10]) + (" ..." if len(failed) > 10 else ""))
        print("You can open those in a browser and save the page as .html into the same folder.")


def cmd_playbook_mine(a):
    from .playbook_mine import mine_folder, write_all
    try:                                                       # the same replays also feed the bots' "pro_bias" (what strong people do)
        from . import promix
        pm = promix.activate("runs")
        n_new = pm.scan_folders([a.replays])
        pm.save()
        with open(os.path.join("runs", "pro_mix.txt"), "w", encoding="utf-8") as fh:
            fh.write("# What strong people do, per Pokemon. pro_bias pulls bots toward this.\n\n" + pm.report())
        print(f"Pro mix (what strong people do, used by pro_bias): {pm.decisions:.0f} decisions; runs\\pro_mix.json")
    except Exception as ex:
        print(f"(pro mix not updated: {type(ex).__name__}: {ex})")
    t = mine_folder(a.replays, roles=_load_roles(a))
    if not t.games:
        sys.exit(f"No usable replays found under {a.replays}. Put downloaded replay files (.html, .log or .json) there.")
    paths = write_all(t, a.out, a.min_foe, a.min_pair, a.min_share)
    ov = t.overall
    n = sum(ov.values()) or 1
    print(f"{t.games} replays, {t.decisions} decisions: " + ", ".join(f"{k} {100 * ov[k] / n:.0f}%" for k in ov))
    print("Wrote:\n  " + "\n  ".join(paths))
    if a.append:
        os.makedirs("data", exist_ok=True)
        draft = open(paths[1], encoding="utf-8").read()
        with open(os.path.join("data", "playbook.txt"), "a", encoding="utf-8") as f:
            f.write("\n# ---- mined from replays (review these) ----\n" + draft)
        print("Appended the draft rules to data\\playbook.txt")


def cmd_evolve(a):
    from . import humans
    humans.set_weight(getattr(a, "human_weight", 50.0))
    from .brain import PERSONAS
    from .evolve import run_evolution
    dex, st = _load_dex(a), _load_stats(a)
    personas = [x.strip() for x in a.agents.split(",") if x.strip()]
    for x in personas:
        if x not in PERSONAS:
            sys.exit(f"Unknown agent {x!r}. Choose from: {', '.join(PERSONAS)}")
    lib = _load_lib(a, dex)
    from . import botevo
    botevo.STICKY = bool(getattr(a, "sticky_teams", False))
    botevo.INHERIT_TEAM_RULE = bool(getattr(a, "inherit_team_rule", False))
    if botevo.INHERIT_TEAM_RULE:
        print("Child bots of Norman / Gary / Palmer / Serral keep their parent's team rule (most even / best pool team).")
    print("Child bots: " + ("each keeps the one pool team it picked at birth" if botevo.STICKY else "take a different pool team every game"))
    if getattr(a, "sparring", ""):
        from . import benchmark
        print("Sparring partners:", ", ".join(benchmark.set_sparring([x.strip() for x in a.sparring.split(",") if x.strip()])))
    if a.style == "live":
        from .evolve import run_evolution_live
        run_evolution_live(dex, st, lib, a.teams, a.out, personas, a.target, a.hours, a.max_games, a.format, a.seed, not a.no_validate,
                           a.hard_delete, a.what, a.bot_pop, a.window, a.cull_losses, not a.no_loss_analysis, 12, cover_n=a.cover_teams,
                           dump_n=a.dump_teams, counter_n=0, dump_path=a.team_dump, refresh_every=a.refresh_every, learn=not a.no_learn,
                           replay_every=a.replay_every, keep_replays=a.keep_replays)
        return
    run_evolution(dex, st, lib, a.teams, a.out, personas, a.round_games, a.target, a.keep, a.rounds, a.hours,
                  a.format, a.seed, not a.no_validate, a.hard_delete, counter_n=a.counter_teams, cover_n=a.cover_teams,
                  dump_n=a.dump_teams, dump_path=a.team_dump, what=a.what, bot_pop=a.bot_pop,
                  min_team_games=a.min_team_games, min_bot_games=a.min_bot_games, finish_fraction=a.finish_fraction)


def cmd_bench_brain(a):
    from .bench import load_teams, random_teams, report, run_bench
    dex = _load_dex(a)
    teams = load_teams(a.teams) if os.path.isdir(a.teams) else []
    if len(teams) < 2:
        print(f"Fewer than 2 teams in {a.teams}; using random teams built from the usage stats instead.")
        teams = random_teams(_load_stats(a), dex, 14, seed=a.seed)
    r = run_bench(dex, teams, a.a, a.b, a.games, a.seed, a.max_turns)
    print(report(r))


def cmd_clean_teams(a):
    import glob
    from .sets import clean_team_file
    n = 0
    for f in sorted(glob.glob(os.path.join(a.teams, "*.txt"))):
        ch = clean_team_file(f)
        if ch:
            n += 1
            print(f"  {os.path.basename(f)}: removed {', '.join(ch)}")
    print(f"{n} team file(s) cleaned in {a.teams}.")


def cmd_build_dump(a):
    import glob
    from .teamdump import build_dump
    files = sorted(glob.glob(os.path.join(a.dumps, "*.txt")))
    if not files:
        raise SystemExit(f"No .txt dump files in {a.dumps}.")
    r = build_dump(files, a.samples or None, a.out)
    print(f"{r['files']} dump files, {r['headers']} entries: {r['skipped']} skipped (incomplete or repeated within a file), "
          f"{r['duplicates']} repeated across files; {r['kept']} teams written to {a.out}"
          + (f" and one file each to {a.samples}." if a.samples else "."))


def cmd_counter_meta(a):
    from .meta import auto_alpha, collect_meta, counter_team
    dex, st = _load_dex(a), _load_stats(a)
    lib = _load_lib(a, dex)
    meta = collect_meta(a.teams, a.runs, a.human_weight)
    if meta.n_teams == 0:
        sys.exit(f"No teams found in {a.teams} or human games in {a.runs}. Run make-teams / play some games first.")
    alpha = a.alpha if a.alpha is not None else auto_alpha(meta)
    print(f"Local field: {meta.n_teams:g} weighted teams ({dict(meta.sources)}); weight on local field = {alpha}")
    print("Most common there: " + ", ".join(f"{n} {100 * f:.0f}%" for n, f in meta.top(10)))
    res, ranking = counter_team(st, meta, dex, lib, a.candidates, alpha)
    text = format_team([m.pset for m in res.team])
    ok, msgs = validate_cached(text)
    if ok is False:
        sys.exit("Counter team failed Showdown validation:\n  " + "\n  ".join(msgs))
    os.makedirs(a.teams, exist_ok=True)
    path = os.path.join(a.teams, f"counter_{to_id(res.anchor.name)}.txt")
    open(path, "w", encoding="utf-8").write(text)
    print(f"\nBest anchor: {res.anchor.name}   team: {', '.join(m.name for m in res.team)}")
    print("Anchor ranking:", ", ".join(f"{n} {s}" for n, s in ranking))
    print(f"Saved {path}  (validation: {'skipped' if ok is None else 'OK'}). It will join the arena pool next run.")


def cmd_local_stats(a):
    from .local_stats import collect, usage_text, write_all
    st = collect(a.replays)
    if not st.battles:
        sys.exit(f"No usable replays found under {a.replays}. Play some arena games first "
                 f"(or put downloaded replay .html files in {a.replays}\\manual).")
    paths = write_all(st, a.out, a.min_count)
    print("\n".join(usage_text(st).splitlines()[:18]))
    print(f"\n{st.battles} battles. Wrote:\n  " + "\n  ".join(paths))


def cmd_strip_nicknames(a):
    import glob
    n = 0
    for f in sorted(glob.glob(os.path.join(a.teams, "*.txt"))):
        text = open(f, encoding="utf-8").read()
        sets = parse_team(text)
        if not sets or not any(s.nickname for s in sets):
            continue
        open(f, "w", encoding="utf-8").write(format_team(sets))
        n += 1
        print(f"  cleaned {f}")
    print(f"{n} team file(s) had nicknames removed.")


def cmd_mutate(a):
    from .arena import mutate_focus
    dex, st = _load_dex(a), _load_stats(a)
    lib = _load_lib(a, dex)
    mutate_focus(a.team, a.teams, a.out, st, dex, lib, a.n, not a.no_validate)


def cmd_arena(a):
    from .arena import run_arena
    from .brain import PERSONAS
    dex = _load_dex(a)
    st = _load_stats(a)
    personas = [x.strip() for x in a.agents.split(",") if x.strip()]
    for x in personas:
        if x not in PERSONAS:
            sys.exit(f"Unknown agent {x!r}. Choose from: {', '.join(PERSONAS)}")
    lib = _load_lib(a, dex) if a.focus else None
    run_arena(dex, st, a.teams, a.mode, a.games, personas, a.format, a.out, a.batch, a.seed, not a.no_validate,
              a.focus, a.mutants, lib)


def cmd_phone(a):
    from .phone import build
    build(".", a.out, public=a.public, blank=a.blank)


def cmd_vr(a):
    from . import vr
    rounds = vr.load(".")
    text = vr.report(rounds, a.top)
    os.makedirs("runs", exist_ok=True)
    with open(os.path.join("runs", "vr_report.md"), "w", encoding="utf-8") as fh:
        fh.write(text)
    print(text)
    print("Written to runs/vr_report.md")


def cmd_lab(a):
    """Viability lab (lab.py): plan slot-swap tests of lesser-used Pokemon, play them, report."""
    from . import lab
    folder = os.path.join(lab.LAB_DIR, a.name)
    dex = _load_dex(a)
    if a.action == "usage":
        use, sides = lab.mine_usage(".", a.since)
        print(f"Usage in replays_pro since {a.since} ({sides} team sides):")
        for sid, u in sorted(use.items(), key=lambda x: -x[1])[:a.top]:
            print(f"  {sid:<14} {u:6.1%}")
        return
    if a.action in ("plan", "all") and (a.action == "plan" or not os.path.exists(os.path.join(folder, "plan.json"))):
        try:
            st = _load_stats(a)
        except Exception:
            st = None
        lib = _load_lib(a, dex)
        roles = _load_roles(a)
        check = None
        if not a.no_validate:
            from .validate import validate_cached
            check = lambda t: validate_cached(t, a.format)
        if a.action == "plan" and os.path.exists(os.path.join(folder, "plan.json")) and not a.force:
            sys.exit(f"{folder} already has a plan. Use another --name, or --force to replace it (its games are kept only if the team ids match).")
        names = [x.strip() for x in (a.candidates or "").split(",") if x.strip()]
        hosts = [x.strip() for x in (a.host or "").split(",") if x.strip()]
        print("Planning: reading teams, replays_pro usage and sets (the Showdown check of new teams can take a while the first time)...", flush=True)
        plan = lab.make_plan(dex, a.name, ".", a.since, a.hosts, a.gauntlet, a.games, names, a.auto, a.max_usage, a.sets, a.slots,
                             a.pilot, roles, lib, st, check, hosts)
        plan.save(folder)
        print(f"Plan saved to {folder}\\plan.json: {len(plan.hosts)} hosts, {len(plan.gauntlet)} gauntlet teams, {len(plan.candidates)} candidates, "
              f"{len(plan.variants)} swapped teams -> {plan.total_games()} games ({a.games} per pair).")
        for c in plan.candidates:
            print(f"  {c['species']:<12} usage {c['usage']:5.1%}  {c['why']}")
        for n in plan.notes:
            print("  note: " + n)
        if a.action == "plan":
            return
    plan = lab.Plan.load(folder)
    if a.action in ("run", "all"):
        deadline = time.time() + a.hours * 3600 if a.hours else 0.0
        if a.sim:
            print("Offline simulator (smoke test only: no Substitute / Taunt / screens / Baton Pass)...", flush=True)
            n = lab.run_sim(plan, folder, dex, a.max_games)
        else:
            try:
                st = _load_stats(a)
            except Exception:
                st = None
            print(f"Playing on the local Showdown server with {a.workers} bot pairs (stop: create {folder}\\STOP, or Ctrl+C; it resumes)...", flush=True)
            n = lab.run_live(plan, folder, dex, st, a.workers, a.max_games, battle_format=a.format, save_replays=a.replays,
                             stop_path=os.path.join(folder, "STOP"), deadline=deadline)
        print(f"{n} games played.")
    text = lab.report(plan, lab.load_results(folder))
    open(os.path.join(folder, "report.md"), "w", encoding="utf-8").write(text)
    print(text)
    print(f"Saved to {folder}\\report.md")


def cmd_ui(a):
    from .webui import serve
    serve(a.port, not a.no_browser)


def cmd_review_batch(a):
    from .arena import review_batch
    text = review_batch(a.out)
    path = os.path.join(a.out, "batch_review.md")
    os.makedirs(a.out, exist_ok=True)
    open(path, "w", encoding="utf-8").write(text)
    print(text)
    print(f"\nSaved to {path}")


def main(argv=None):
    p = argparse.ArgumentParser(prog="ou_builder")
    p.add_argument("--format", default="gen3ou")
    p.add_argument("--cutoff", type=int, default=1500)
    p.add_argument("--month", help="YYYY-MM (default: newest published)")
    p.add_argument("--stats-file", help="local chaos JSON instead of downloading")
    p.add_argument("--cache-dir", default="data/cache")
    p.add_argument("--dex", default="data/dex.json")
    p.add_argument("--compendium", help="role table .txt (default: data/compendium.txt, else examples/ADV_OU_TEAMBUILDING_COMPENDIUM.txt)")
    p.add_argument("--sets-file", default="data/gen3ou_sets.txt", help="library of real sets (see fetch-sets)")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("fetch-stats").set_defaults(fn=cmd_fetch)
    ff = sub.add_parser("friends-foes", help="teammates, checks and counters-to-counters for each member of a team file")
    ff.add_argument("--team", required=True)
    ff.add_argument("--out", default="reports")
    ff.set_defaults(fn=cmd_friends_foes)
    rr = sub.add_parser("review-replay", help="summarise a Showdown replay (.html or raw log)")
    rr.add_argument("--file", required=True)
    rr.add_argument("--me", help="your Showdown username (default: player 1)")
    rr.add_argument("--out", default="runs/replays")
    rr.add_argument("--save-opponent", help="write the opponent's revealed team to this path (partial sets)")
    rr.set_defaults(fn=cmd_review_replay)
    sm = sub.add_parser("smogon-sets", help="add every Smogon RS dex set (OU, UUBL, UU, RU) to the Common Spreads and give new Pokemon their compendium roles")
    sm.add_argument("--download", action="store_true", help="refresh examples/smogon_rs_sets.txt from the Smogon dex data first (needs internet)")
    sm.add_argument("--no-roles", action="store_true", help="do not touch the roles compendium")
    sm.set_defaults(fn=cmd_smogon_sets)
    fs = sub.add_parser("fetch-sets", help="download common ladder sets from pokepast.es")
    fs.add_argument("--url", action="append", help="pokepast.es link (repeatable; default: the Gen 3 OU common spreads paste)")
    fs.set_defaults(fn=cmd_fetch_sets)
    i = sub.add_parser("inspect-stats", help="print one species' raw stats entry (diagnostics)")
    i.add_argument("--species", required=True)
    i.set_defaults(fn=cmd_inspect)
    b = sub.add_parser("build", help="build a team around the anchor set in --set")
    b.add_argument("--set", required=True)
    b.add_argument("--out", default="reports")
    b.add_argument("--threats", type=int, default=20)
    b.add_argument("--lead", default="auto", help="auto (default: best opener), anchor, or a Pokemon name")
    b.set_defaults(fn=cmd_build)
    an = sub.add_parser("analyze", help="threat matrix + audit for an existing team file")
    an.add_argument("--team", required=True)
    an.add_argument("--threats", type=int, default=20)
    an.set_defaults(fn=cmd_analyze)
    co = sub.add_parser("coach", help="write a game plan + a bot for a team (no replays needed); see HOW_TO_RUN.txt")
    co.add_argument("team", help="the team file (Showdown export text)")
    co.add_argument("--name", help="bot name (default: the team file's name)")
    co.add_argument("--nick", help="how the Showdown name is spelled after Bot (default: the name)")
    co.add_argument("--avatar", default="", help="a trainer avatar id (default: it picks one)")
    co.add_argument("--foes", type=int, default=40, help="how many of the most used Pokemon to plan against")
    co.add_argument("--out", help="folder for the files (default: examples\\coach)")
    co.add_argument("--size", type=int, default=6, help="team size; a team with fewer Pokemon is completed by the builder")
    co.add_argument("--no-complete", action="store_true", help="do not add Pokemon to a team with fewer than --size")
    co.set_defaults(fn=cmd_coach)
    cp = sub.add_parser("complete", help="finish a partial team (1-5 Pokemon with sets): the builder adds the rest")
    cp.add_argument("team", help="the partial team file (Showdown export text)")
    cp.add_argument("--out", help="where to write the finished team (default: <team>_complete.txt)")
    cp.add_argument("--size", type=int, default=6)
    cp.set_defaults(fn=cmd_complete)
    v = sub.add_parser("validate")
    v.add_argument("--team", required=True)
    v.add_argument("--ps-dir")
    v.set_defaults(fn=cmd_validate)
    g = sub.add_parser("gauntlet")
    g.add_argument("--team", required=True)
    g.add_argument("--games", type=int, default=50)
    g.add_argument("--gauntlet-dir", default="gauntlet")
    g.add_argument("--out", default=None)
    g.set_defaults(fn=cmd_gauntlet)
    pc = sub.add_parser("pace", help="games per hour, game length and waiting time of every bot, from runs\\games.jsonl")
    pc.add_argument("--out", default="runs")
    pc.add_argument("--hours", type=float, default=0.0, help="only the last this many hours (0 = everything)")
    pc.set_defaults(fn=cmd_pace)

    tr = sub.add_parser("trim-replays", help="learn from the replays not read yet, then delete the old ones (frees disk space)")
    tr.add_argument("--out", default="runs")
    tr.add_argument("--keep", type=int, default=3000, help="newest replays to keep (default 3000)")
    tr.set_defaults(fn=cmd_trim_replays)

    fr = sub.add_parser("fetch-replays", help="download replays from a text file of replay.pokemonshowdown.com links")
    fr.add_argument("--urls", required=True, help="text file with one replay link per line")
    fr.add_argument("--out", default="replays_pro")
    fr.add_argument("--delay", type=float, default=0.7, help="seconds between downloads (be polite to the server)")
    fr.set_defaults(fn=cmd_fetch_replays)

    pm = sub.add_parser("playbook-mine", help="learn broad switch/attack/boost patterns from replays and draft playbook rules")
    pm.add_argument("--replays", default="replays_pro", help="folder of downloaded replays (.html / .log / .json), searched recursively")
    pm.add_argument("--out", default="runs/playbook")
    pm.add_argument("--min-foe", type=int, default=10, help="decisions needed before a 'facing X' rule is drafted")
    pm.add_argument("--min-pair", type=int, default=5, help="decisions needed before a 'Y vs X' rule is drafted")
    pm.add_argument("--min-share", type=float, default=0.35, help="how often players must switch against X to draft a switch rule")
    pm.add_argument("--append", action="store_true", help="also append the draft rules to data\\playbook.txt")
    pm.set_defaults(fn=cmd_playbook_mine)

    ev = sub.add_parser("evolve", help="unattended loop: play games, retire the weakest half of the teams, add mutants, repeat")
    ev.add_argument("--teams", default="teams")
    ev.add_argument("--out", default="runs")
    ev.add_argument("--agents", default="greedy,mixup,aggro,stall,tft,rare,setup,noland,spenser,claude,officerjohnny,gary,palmer,thorton,serral,lookahead")
    ev.add_argument("--round-games", type=int, default=500, help="battles per round")
    ev.add_argument("--target", type=int, default=100, help="teams in the pool after each round's refill")
    ev.add_argument("--what", choices=["teams", "bots", "both"], default="both",
                    help="what to evolve: the team pool, the bots (team pool frozen), or both from the same games")
    ev.add_argument("--sparring", default="", help="comma list of the fixed sparring-partner bots results are benchmarked against (default: norman; see benchmark.SPARRING)")
    ev.add_argument("--bot-pop", type=int, default=6, help="how many evolving bot variants to keep (bots / both)")
    ev.add_argument("--min-team-games", type=int, default=100, help="a team is only retired once it has played this many games")
    ev.add_argument("--min-bot-games", type=int, default=100, help="a bot variant is only retired once it has played this many games")
    ev.add_argument("--style", choices=["live", "rounds"], default="live",
                    help="live: judge every bot/team every --window games, analyse every bot loss; rounds: the older play-a-round-then-cull loop")
    ev.add_argument("--window", type=int, default=30, help="live: games between judgements of each bot / team")
    ev.add_argument("--cull-losses", type=int, default=18, help="live: a bot variant or team with this many losses in a window is retired")
    ev.add_argument("--no-learn", action="store_true", help="live: do not learn playbook bonuses from the games (see learnbook.py)")
    ev.add_argument("--no-loss-analysis", action="store_true", help="live: do not make a child bot after every bot loss")
    ev.add_argument("--max-games", type=int, default=0, help="live: stop after this many games (0 = no limit)")
    ev.add_argument("--human-weight", type=float, default=50.0, help="live: how many bot games one game against a person (a name not starting with Bot) is worth in the learned playbook and foe model; 1 = off")
    ev.add_argument("--replay-every", type=int, default=2000, help="live: learn from the new replays and delete old ones every this many games (0 = never)")
    ev.add_argument("--keep-replays", type=int, default=3000, help="live: how many of the newest replays to keep on disk (0 = keep all)")
    ev.add_argument("--refresh-every", type=int, default=300, help="live: add cover / team-dump teams every this many games (0 = never)")
    ev.add_argument("--finish-fraction", type=float, default=0.5,
                    help="a round ends when this fraction of the bots with a game quota have played theirs (lookahead has no quota)")
    ev.add_argument("--dump-teams", type=int, default=5, help="teams added each round from the team dump file (data/teamdump.txt, else examples/teamdump.txt)")
    ev.add_argument("--team-dump", default=None, help="path to a different team dump file")
    ev.add_argument("--cover-teams", type=int, default=5, help="cover teams added each round, built around random Pokemon no team in the pool uses any more (before the mutants)")
    ev.add_argument("--counter-teams", type=int, default=10, help="counter-meta teams added each round (the rest of the refill is one-change mutants)")
    ev.add_argument("--keep", type=float, default=0.5, help="fraction of teams kept each round")
    ev.add_argument("--rounds", type=int, default=0, help="stop after this many rounds (0 = keep going until stopped)")
    ev.add_argument("--hours", type=float, default=0.0, help="stop starting new rounds after this many hours (0 = no limit)")
    ev.add_argument("--seed", type=int)
    ev.add_argument("--no-validate", action="store_true")
    ev.add_argument("--hard-delete", action="store_true", help="really delete retired teams instead of moving them to <teams>_retired")
    ev.add_argument("--inherit-team-rule", action="store_true", help="child bots keep their parent's team rule (Norman's children play the most even pool team, Gary's / Palmer's / Serral's the best one)")
    ev.add_argument("--sticky-teams", action="store_true", help="child bots keep the one pool team they pick at birth (default: a different team every game)")
    ev.set_defaults(fn=cmd_evolve)

    bb = sub.add_parser("bench-brain", help="play two decision-makers against each other offline (no server) and report win rates")
    bb.add_argument("--teams", default="teams")
    bb.add_argument("--a", default="greedy", help="persona name, optionally name:depth or name:depth:predict; 'legacy' = old brain; 'random'")
    bb.add_argument("--b", default="legacy")
    bb.add_argument("--games", type=int, default=40)
    bb.add_argument("--seed", type=int, default=1)
    bb.add_argument("--max-turns", type=int, default=200)
    bb.set_defaults(fn=cmd_bench_brain)

    ct = sub.add_parser("clean-teams", help="remove nicknames and Shiny flags from every team file in a folder")
    ct.add_argument("--teams", default="teams")
    ct.set_defaults(fn=cmd_clean_teams)

    bd = sub.add_parser("build-dump", help="rebuild the team dump from a folder of per-author dump files (and write one file per team)")
    bd.add_argument("--dumps", default="TeamDumps", help="folder with one .txt dump per author")
    bd.add_argument("--out", default=os.path.join("data", "teamdump.txt"))
    bd.add_argument("--samples", default="SampleTeams", help="folder that gets one .txt per team ('' = skip)")
    bd.set_defaults(fn=cmd_build_dump)

    mt = sub.add_parser("make-teams", help="build a pool of teams (one per top-used anchor) for the arena")
    mt.add_argument("--n", type=int, default=6)
    mt.add_argument("--out", default="teams")
    mt.add_argument("--skip", help="comma-separated species not to use as anchors")
    mt.add_argument("--cover-library", action="store_true",
                    help="build teams for every set-library Pokemon that no team in the folder uses yet")
    mt.add_argument("--per-species", type=int, default=2, help="teams per uncovered Pokemon (with --cover-library)")
    mt.add_argument("--include", help="also copy this team file into the pool (e.g. your own team)")
    mt.set_defaults(fn=cmd_make_teams)

    cm = sub.add_parser("counter-meta", help="build a team aimed at the teams on your local ladder")
    cm.add_argument("--teams", default="teams")
    cm.add_argument("--runs", default="runs")
    cm.add_argument("--alpha", type=float, help="0-1 weight on the local field (default: grows with teams seen)")
    cm.add_argument("--human-weight", type=float, default=50.0, help="how much a human opponent's team counts")
    cm.add_argument("--candidates", type=int, default=10, help="anchors to try")
    cm.set_defaults(fn=cmd_counter_meta)

    ro = sub.add_parser("roles", help="show the compendium role table (all roles, one role, or one Pokemon)")
    ro.add_argument("--species")
    ro.add_argument("--role", help="e.g. 'rock resists', 'will-o-wisp' (absorbers/users are separate roles)")
    ro.set_defaults(fn=cmd_roles)

    rg = sub.add_parser("role-gaps", help="roles your team does not cover + ranked candidates to fill them")
    rg.add_argument("--team", required=True)
    rg.add_argument("--role", help="rank candidates for this role even if the team covers it")
    rg.add_argument("--threats", type=int, default=20)
    rg.add_argument("--top", type=int, default=8)
    rg.set_defaults(fn=cmd_role_gaps)

    ls = sub.add_parser("local-stats", help="Smogon-style usage + moveset .txt from the games on your local server")
    ls.add_argument("--replays", default="runs/replays")
    ls.add_argument("--out", default="runs/stats")
    ls.add_argument("--min-count", type=int, default=1, help="hide Pokemon seen fewer times than this in the moveset file")
    ls.set_defaults(fn=cmd_local_stats)

    sn = sub.add_parser("strip-nicknames", help="remove nicknames from every team file in a folder")
    sn.add_argument("--teams", default="teams")
    sn.set_defaults(fn=cmd_strip_nicknames)

    mu = sub.add_parser("mutate", help="write one-change variants of a focus team (anchor kept), to test in the arena")
    mu.add_argument("--team", required=True, help="teams\\x.txt or 'auto' (best win rate in runs/games.jsonl)")
    mu.add_argument("--n", type=int, default=4)
    mu.add_argument("--teams", default="teams")
    mu.add_argument("--out", default="runs")
    mu.add_argument("--no-validate", action="store_true")
    mu.set_defaults(fn=cmd_mutate)

    ar = sub.add_parser("arena", help="run heuristic bots on a LOCAL Showdown server (you can join the ladder too)")
    ar.add_argument("--teams", default="teams")
    ar.add_argument("--mode", choices=["ladder", "league"], default="ladder")
    ar.add_argument("--games", type=int, default=20, help="games per bot (ladder) or round-robin rounds (league)")
    ar.add_argument("--agents", default="greedy,mixup,aggro,stall,tft,rare,setup,noland,spenser,claude,officerjohnny,gary,palmer,thorton,serral,lookahead")
    ar.add_argument("--batch", type=int, default=2, help="ladder games per bot before rotating teams")
    ar.add_argument("--out", default="runs")
    ar.add_argument("--seed", type=int)
    ar.add_argument("--focus", help="team to mutate when the arena ends: a team file (teams\\x.txt) or 'auto' = best win rate so far")
    ar.add_argument("--mutants", type=int, default=4, help="how many one-change mutants to write for the focus team")
    ar.add_argument("--no-validate", action="store_true", help="skip the Showdown team check (teams from make-teams were already checked)")
    ar.set_defaults(fn=cmd_arena)

    vp = sub.add_parser("vr", help="the players' Viability Rankings (data/vr/*.csv): trend report -> runs/vr_report.md")
    vp.add_argument("--top", type=int, default=50)
    vp.set_defaults(fn=cmd_vr)
    pr = sub.add_parser("prune-replays", help="move replays_pro files older than data/replay_cutoff.txt to replays_pro_before_<date>")
    pr.set_defaults(fn=cmd_prune_replays)
    ph = sub.add_parser("phone", help="the Pokemon Info tab as one offline page for a phone -> runs/pokemon_info.html")
    ph.add_argument("--out", default=os.path.join("runs", "pokemon_info.html"))
    ph.add_argument("--public", action="store_true", help="the copy to share: nothing from the bots or your own teams")
    ph.add_argument("--blank", action="store_true", help="the copy to share without any replays: friends add their own by link")
    ph.set_defaults(fn=cmd_phone)
    lb = sub.add_parser("lab", help="viability lab: test lesser-used Pokemon by swapping them into proven teams (see HOW_TO_RUN.txt)")
    lb.add_argument("action", nargs="?", default="all", choices=["all", "plan", "run", "report", "usage"],
                    help="all (default) = plan if there is none, play the remaining games, report")
    lb.add_argument("--name", default="lab1", help="name of this test (folder runs\\lab\\<name>)")
    lb.add_argument("--candidates", default="", help="Pokemon to test, comma list (any usage), e.g. aggron,regirock")
    lb.add_argument("--auto", type=int, default=8, help="how many lesser-used Pokemon to add automatically (0 = only --candidates)")
    lb.add_argument("--max-usage", type=float, default=0.03, help="'lesser used' = under this share of modern team sides (0.03 = 3%%)")
    lb.add_argument("--since", type=int, default=2022, help="modern meta: teams titled with this year or later, replays uploaded since then")
    lb.add_argument("--hosts", type=int, default=6, help="proven teams the candidates are swapped into")
    lb.add_argument("--host", default="", help="host teams you want included, comma list of words from their names (e.g. slop)")
    lb.add_argument("--gauntlet", type=int, default=10, help="modern teams everyone plays")
    lb.add_argument("--games", type=int, default=4, help="games per (team, gauntlet team) pair")
    lb.add_argument("--sets", type=int, default=1, help="sets to try per candidate")
    lb.add_argument("--slots", type=int, default=1, help="slots to try per host (the most similar first)")
    lb.add_argument("--pilot", default="norman", help="the bot that plays both sides")
    lb.add_argument("--workers", type=int, default=3, help="bot pairs playing at the same time")
    lb.add_argument("--hours", type=float, default=0.0, help="stop after this many hours (0 = when done); run again to continue")
    lb.add_argument("--max-games", type=int, default=0, help="stop after this many games (0 = all)")
    lb.add_argument("--replays", action="store_true", help="save the replays (runs\\lab\\<name>\\replays)")
    lb.add_argument("--sim", action="store_true", help="offline simulator instead of the server (smoke test only)")
    lb.add_argument("--top", type=int, default=60, help="usage: how many rows")
    lb.add_argument("--force", action="store_true", help="plan: replace an existing plan")
    lb.add_argument("--no-validate", action="store_true", help="skip the Showdown legality check of the swapped teams")
    lb.set_defaults(fn=cmd_lab)

    rb = sub.add_parser("review-batch", help="summarise everything the arena has recorded in runs/")
    rb.add_argument("--out", default="runs")
    rb.set_defaults(fn=cmd_review_batch)

    ro2 = sub.add_parser("rogue", help="the roguelike: build a team with a shop, then watch the bots fight (needs the local server)")
    ro2.add_argument("--port", type=int, default=8766)
    ro2.add_argument("--save", default=os.path.join("runs", "rogue", "run.json"), help="where the current run is saved")
    ro2.add_argument("--seed", type=int, help="fixed random seed (for testing)")
    ro2.add_argument("--persona", default="greedy", help="which bot brain plays both sides")
    ro2.add_argument("--format", default="gen3customgame")
    ro2.add_argument("--no-browser", action="store_true")
    ro2.set_defaults(fn=cmd_rogue)
    rs = sub.add_parser("rogue-setup", help="add the Custom Game format to your Showdown server (the roguelike needs it)")
    rs.add_argument("--ps-dir", default=os.environ.get("PS_DIR"), required=not os.environ.get("PS_DIR"))
    rs.set_defaults(fn=cmd_rogue_setup)

    ui = sub.add_parser("ui", help="open the control page in your browser (buttons instead of commands)")
    ui.add_argument("--port", type=int, default=8765)
    ui.add_argument("--no-browser", action="store_true", help="do not open the browser by itself")
    ui.set_defaults(fn=cmd_ui)

    a = p.parse_args(argv)
    try:
        a.fn(a)
    except StatsUnavailable as e:
        sys.exit(str(e))


if __name__ == "__main__":
    main()
