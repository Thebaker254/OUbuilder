"""Live evolution: selection that happens while the games are being played, instead of once per 500-game round.

Rules (all numbers can be set before a session):
  * Every LOSS a bot takes is analysed (lossanalysis.py) and the bot spawns a child variant adjusted for what went wrong.
  * Every WINDOW (10) games, for each bot and for each team separately:
      - CULL: a bot variant or team with `cull_losses` or more losses in that window is retired. (The built-in bots are never
        retired; they are the yardsticks. The pool never shrinks below `min_pool` teams.)
      - 10-0: it is CLONED first (an exact copy that keeps its record clean), then mutated.
      - otherwise a teams gets a one-change mutant (bots already mutate on every loss, so they do not also mutate here).
  * New teams are only made while the pool has fewer than `target` teams; new bot variants only while there are fewer than
    `bot_pop` of them. When the bot population is full, a loss can still make a child if a variant with a below-50% record
    (and at least a window of games) can be retired to make room.
  * A "cull" request retires the worst HALF of the team pool by win rate (teams with at least a window of games; the pool never
    drops below `min_pool`) and every bot variant whose record is below 50%.
  * A genetic line (an original and its variants, by root name) holds at most 2 teams: the original and the one variant being
    tried. No new clone, mutant or lead order is made for a line until the variant (or the original) has been retired.

The class does no network or game work: the arena calls on_game() after every finished game (from a worker thread) and then
drains `spawn_q` / `retire_q` to start or stop bots. Teams are added to / removed from the shared `pool` list and the teams
folder directly.
"""
from __future__ import annotations

import json
import os
import random
import shutil
import threading
import time
from typing import Dict, List, Optional, Tuple

from . import benchmark, botevo, foemodel, humans, learnbook, lossanalysis, margin, mixgov, promine, promix, valuemodel
from .arena import read_anchor, write_anchor
from .brain import PERSONAS
from .evolve import _root, _team_key, retire
from .ids import to_id
from .sets import format_team, parse_team


def clone_max_losses(window: int) -> int:
    """How many losses a window may contain and still count as 'dominant' (cloned). 10 games: none (10-0, a 0.1% fluke at 50%);
    longer windows allow a few losses so the bar stays equally hard to reach by luck (30 games: up to 6)."""
    from math import comb
    k, cum = -1, 0.0
    while k < window:
        nxt = cum + comb(window, k + 1) / 2 ** window
        if nxt > 0.002:
            break
        k, cum = k + 1, nxt
    return max(0, k)


def _rate(v) -> float:
    return (v[0] + 1.0) / (v[1] + 2.0)


REPORT_EVERY = 25              # games between the cheap report files


class LiveEvolver:
    def __init__(self, dex, usage, lib, teams_dir: str, out_dir: str, pool: list, what: str = "both", window: int = 10,
                 cull_losses: int = 7, target: int = 100, bot_pop: int = 12, min_pool: int = 12, validate=None,
                 rng: Optional[random.Random] = None, progress=print, per_loss: bool = True, hard_delete: bool = False,
                 session: int = 1, games: Optional[list] = None, refresh_fn=None, refresh_every: int = 300, learn: bool = True,
                 replay_every: int = 2000, keep_replays: int = 3000):
        self.dex, self.usage, self.lib = dex, usage, lib
        self.teams_dir, self.out_dir, self.pool = teams_dir, out_dir, pool
        self.retired_dir = teams_dir.rstrip("/\\") + "_retired"
        self.do_teams, self.do_bots = what in ("teams", "both"), what in ("bots", "both")
        self.window, self.cull_losses = max(2, int(window)), max(1, int(cull_losses))
        self.clone_max = clone_max_losses(self.window)
        self.target, self.bot_pop, self.min_pool = int(target), int(bot_pop), int(min_pool)
        self.validate, self.rng, self.progress = validate, rng or random.Random(), progress
        self.per_loss, self.hard, self.session = per_loss, hard_delete, int(session)
        self.lock = threading.RLock()
        self.bots = botevo.load_bots(out_dir)
        self.spawn_q: List[str] = []
        self.retire_q: List[str] = []
        self.win_t: Dict[str, list] = {}               # team -> [wins, losses, draws] since its last evaluation
        self.win_b: Dict[str, list] = {}
        self.alive_b: Dict[str, list] = {}             # bot -> Pokemon left in each win this window
        self.mar_b: Dict[str, list] = {}               # bot -> [Pokemon left summed over wins, wins], everything so far
        self.mar_t: Dict[str, list] = {}               # same per team
        self.left_hist: Dict[int, int] = {}            # Pokemon left alive in a win -> number of wins
        self.life_t: Dict[str, list] = {}              # team -> [score, games], everything so far
        self.life_b: Dict[str, list] = {}
        self.loss_t: Dict[str, list] = {}              # team -> analysis dicts of its losses this window
        self.gen = 0
        self.refresh_fn, self.refresh_every, self.total, self.last_refresh = refresh_fn, int(refresh_every), 0, 0
        self.pace_log: list = []                        # (persona, time, turns, won, opponent) of the games this run: see pace.py
        self.replay_every, self.keep_replays = max(0, int(replay_every)), int(keep_replays)
        self.bench_t = benchmark.tally(games or [], "team")          # results against the fixed sparring partners, per team and per bot
        self.bench_b = benchmark.tally(games or [], "persona")
        self.counts = {"culled_teams": 0, "culled_bots": 0, "clones": 0, "team_mutants": 0, "bot_children": 0, "loss_analyses": 0}
        self._threats = None
        self._cache: dict = {}
        self._seen = set()
        for g in games or []:
            sc = 0.5 if (g.get("result") == "draw" or (g.get("result") is None and g.get("won") is None)) else (1.0 if g.get("won") else 0.0)
            for tbl, key in ((self.life_t, None if g.get("mirror") else g.get("team")), (self.life_b, g.get("persona"))):
                if key:
                    e = tbl.setdefault(key, [0.0, 0])
                    e[0] += sc
                    e[1] += 1
        self._seen_lead = set()                            # (team, lead) pairs already tried: _team_key ignores order, this does not
        for _, text in pool:
            try:
                self._seen.add(_team_key(text))
                self._seen_lead.add((_team_key(text), to_id(parse_team(text)[0].species)))
            except Exception:
                pass
        botevo.register(self.bots)
        self.learn = learnbook.activate(os.path.join(out_dir, "learned_playbook.json")) if learn else None
        if self.learn is not None:
            self.learn.seed_async("replays_pro")                  # starting table from strong players' games (background)
        self.foe = foemodel.activate(os.path.join(out_dir, "foe_model.json")) if learn else None
        self._foe_dirs = [(os.path.join(out_dir, "replays"), 1.0, True), ("replays_pro", foemodel.pro_weight())]
        self.promix = promix.activate(out_dir) if learn else None
        self.pro = promine.activate(out_dir) if learn else None
        if self.pro is not None:
            self.pro.scan_async(["replays_pro"])                 # leads and move timing from strong players (background)
        try:
            from . import spenser
            self.spen = spenser.activate(out_dir)
            self.spen_learn = spenser.activate_learning(out_dir)      # ... and what happened after his own choices
        except Exception:
            self.spen = None
            self.spen_learn = None
        self.value = valuemodel.activate(out_dir) if learn else None
        self.replay_cycle()                                       # in the background: learn from the replays not read yet, then delete old ones

    # ------------------------------------------------------------------ small helpers
    def _say(self, msgs: list, text: str):
        msgs.append(text)

    def mutable_bot(self, label: str) -> bool:
        p = PERSONAS.get(label)
        if p is None or (p.fixed_team and not p.script) or p.no_quota or p.rare_team or (p.best_team and not p.evolved) or p.author:
            return False
        info = self.bots["active"].get(label)
        if info is not None:
            return info.get("base") in botevo.BASES        # a family whose base was taken off the list (Noland) stops having children
        return label in botevo.BASES

    def _margin_weight(self, label: str):
        """Per-bot override of the win-margin weight (Spenser: the guide wants as many Pokemon kept alive as possible)."""
        w = getattr(PERSONAS.get(label), "margin_weight", -1.0)
        return w if w is not None and w >= 0 else None

    def team_names(self) -> List[str]:
        return [n for n, _ in self.pool]

    def drain_events(self) -> Tuple[List[str], List[str]]:
        with self.lock:
            s, r = self.spawn_q, self.retire_q
            self.spawn_q, self.retire_q = [], []
        return s, r

    # ------------------------------------------------------------------ the entry point the arena calls
    def on_game(self, label: str, team: str, won: Optional[bool], info: Optional[dict] = None) -> List[str]:
        msgs: List[str] = []
        with self.lock:
            sc = 0.5 if won is None else (1.0 if won else 0.0)
            mirror = bool(info and (info.get("record") or {}).get("mirror"))
            for tbl, key in ((self.life_t, None if mirror else team), (self.life_b, label)):
                if key:
                    e = tbl.setdefault(key, [0.0, 0])
                    e[0] += sc
                    e[1] += 1
            if info and info.get("record"):
                g = dict(info["record"], persona=label, team=team, won=won)
                benchmark.add(self.bench_t, g, "team")
                benchmark.add(self.bench_b, g, "persona")
            if info and info.get("record"):
                rec = dict(info["record"], persona=label, t=time.time())
                self.pace_log.append({k: rec.get(k) for k in ("persona", "t", "turns", "won", "opp_persona")})
                if len(self.pace_log) > 30000:
                    del self.pace_log[:5000]
            mine_alive, foe_alive = margin.alive_of(info)
            if won is True and mine_alive is not None and not mirror:
                for tbl, key in ((self.mar_b, label), (self.mar_t, team)):
                    if key:
                        e = tbl.setdefault(key, [0, 0])
                        e[0] += mine_alive
                        e[1] += 1
                self.alive_b.setdefault(label, []).append(mine_alive)
                self.left_hist[mine_alive] = self.left_hist.get(mine_alive, 0) + 1
            try:
                if getattr(self, "spen_learn", None) is not None and info and info.get("trace") and not mirror \
                        and getattr(PERSONAS.get(label), "script", "") == "spenser":
                    self.spen_learn.record(info["trace"], won)
            except Exception:
                pass
            if self.learn is not None and info and info.get("trace") and not mirror:
                hw = humans.WEIGHT if (info.get("record") or {}).get("human") else 1.0       # a game against a person counts more
                self.learn.record(info["trace"], margin.game_score(won, mine_alive, foe_alive, self._margin_weight(label)), hw)
            if self.replay_every and self.total and self.total % self.replay_every == 0:
                self.replay_cycle()                               # every N games: read the new replays, then delete the old ones
            diag = None
            if won is False and info and info.get("trace"):
                diag = lossanalysis.analyze(info["trace"], False)
                diag["team"] = info.get("team") or []
                self.counts["loss_analyses"] += 1
            if self.do_bots and self.mutable_bot(label):
                self._bot_game(label, won, diag, msgs)
            if self.do_teams and not mirror and team in self.team_names():
                self._team_game(team, won, diag, msgs)
            self.total += 1
            if self.total % REPORT_EVERY == 0:
                self.write_reports()                              # so a force-stop still leaves current files
            if self.refresh_fn and self.do_teams and self.refresh_every and self.total - self.last_refresh >= self.refresh_every:
                self.last_refresh = self.total
                self._refresh(msgs)
        return msgs

    def _refresh(self, msgs):
        """Every so often add a few cover teams and teams from the team dump (while the pool has room)."""
        if not self.team_room():
            return
        try:
            made = self.refresh_fn() or []
        except Exception as ex:
            self._say(msgs, f"  refresh failed ({type(ex).__name__}: {ex})")
            return
        have = set(self.team_names())
        for n in made:
            if n in have:
                continue
            try:
                text = open(os.path.join(self.teams_dir, n + ".txt"), encoding="utf-8").read()
                self.pool.append((n, format_team(parse_team(text))))
                self._seen.add(_team_key(text))
            except Exception:
                continue
        if made:
            self._say(msgs, f"  [refresh] added {len(made)} new teams (cover / team dump): {', '.join(made[:6])}")

    # ------------------------------------------------------------------ bots
    def _bot_game(self, label: str, won, diag, msgs):
        w = self.win_b.setdefault(label, [0, 0, 0])
        w[0 if won is True else 1 if won is False else 2] += 1
        if won is False and self.per_loss and diag is not None:
            child = self._bot_child(label, diag["nudges"], diag["text"], msgs)
            if child:
                self._say(msgs, f"  [loss] {label}: {diag['text'] or 'no clear pattern'} -> new variant {child}")
        if sum(w) >= self.window:
            self.win_b[label] = [0, 0, 0]
            self._bot_window(label, w, msgs)

    def _bot_window(self, label: str, w: list, msgs):
        g = sum(w)
        wins, losses = w[0], w[1]
        if label in self.bots["active"] and losses >= self.cull_losses:
            saved = benchmark.rescue(self.bench_b, label)
            if saved is None:
                self._retire_bot(label, f"{wins}-{losses} in its last {g}", msgs)
                return
            self.counts["spared"] = self.counts.get("spared", 0) + 1
            self._say(msgs, f"  [kept] bot {label} went {wins}-{losses} but scores {saved[0] * 100:.0f}% against the sparring partners "
                            f"({saved[1]} games): its losses came from who it faced.")
        alive = self.alive_b.pop(label, [])
        narrow = (len(alive) >= margin.NARROW_MIN_WINS and sum(alive) / len(alive) <= margin.NARROW_ALIVE
                  and not (losses <= self.clone_max and wins == g - losses))
        if narrow and self.per_loss:
            m = self._bot_child(label, {}, f"wins are narrow ({sum(alive) / len(alive):.1f} Pokemon left on average)", msgs)
            if m:
                self._say(msgs, f"  [narrow] {label} won {wins} of {g} but left only {sum(alive) / len(alive):.1f} Pokemon on average: "
                                f"mutated as {m} ({self.bots['active'][m]['change']})")
        if losses <= self.clone_max and wins == g - losses and wins > 0:
            c = self._bot_child(label, {}, "dominant: exact clone", msgs, clone=True)
            if c:
                self._say(msgs, f"  [{wins}-{losses}] {label} is dominant: cloned as {c}")
                self.counts["clones"] += 1
            m = self._bot_child(label, {}, "mutation of a dominant bot", msgs)
            if m:
                self._say(msgs, f"  [{wins}-{losses}] {label}: mutated as {m} ({self.bots['active'][m]['change']})")
        elif not self.per_loss:
            m = self._bot_child(label, {}, f"window {wins}-{losses}", msgs)
            if m:
                self._say(msgs, f"  [window] {label} {wins}-{losses}: mutated as {m}")

    def _fav_species(self):
        """Species that appear in at least 3 pool teams (so a favourite always has teams to choose from)."""
        from collections import Counter
        c = Counter()
        for _, text in self.pool:
            try:
                c.update({st.species for st in parse_team(text)})
            except Exception:
                pass
        return sorted(k for k, v in c.items() if v >= 3)

    def _params_of(self, label: str) -> Tuple[dict, str]:
        info = self.bots["active"].get(label)
        if info:
            return dict(info["params"]), info["base"]
        return botevo.params_of(PERSONAS[label]), label

    def _free_bot_slot(self, exclude: str, msgs) -> bool:
        cands = []
        for n in self.bots["active"]:
            v = self.life_b.get(n, [0.0, 0])
            if n != exclude and v[1] >= self.window and _rate(v) < 0.5:
                cands.append((_rate(v), n))
        if not cands:
            return False
        cands.sort()
        self._retire_bot(cands[0][1], "population full and its record is below 50%", msgs)
        return True

    def _bot_child(self, parent: str, nudges: dict, note: str, msgs, clone: bool = False) -> Optional[str]:
        if len(self.bots["active"]) >= self.bot_pop and not self._free_bot_slot(parent, msgs):
            return None
        params, base = self._params_of(parent)
        changed = []
        if not clone:
            if nudges:
                for k, u in nudges.items():
                    if k in botevo.EVOLVABLE:
                        v = botevo._clamp(k, params[k] + u * botevo.EVOLVABLE[k][2])
                        if abs(v - params[k]) >= 1e-4:
                            changed.append(f"{k} {params[k]:g} -> {v:g}")
                            params[k] = v
                free = [k for k in botevo.mutable_keys(params) if k not in nudges]
                k = self.rng.choice(free)
                v = botevo._clamp(k, params[k] + self.rng.gauss(0, botevo.EVOLVABLE[k][2] * 0.7))
                if abs(v - params[k]) >= 1e-4:
                    changed.append(f"{k} {params[k]:g} -> {v:g}")
                    params[k] = v
            else:
                params, changed = botevo.mutate_params(params, self.rng, 0.9, self._fav_species())
        if not clone and nudges:
            changed += botevo.mutate_fav(params, self.rng, self._fav_species())
        if not clone and not params.get("fav"):          # keep a share of the bots team-picky, each on a different Pokemon
            have = [i["params"].get("fav") for i in self.bots["active"].values() if i["params"].get("fav")]
            if len(have) < max(2, self.bot_pop // 3):
                taken = {f for fl in have for f in fl}
                opts = [x for x in self._fav_species() if x not in taken] or self._fav_species()
                if opts:
                    params["fav"] = [self.rng.choice(opts)]
                    changed.append(f"favours {params['fav'][0]}")
        name = botevo._new_name(self.bots, base)
        info = {"base": base, "params": params, "parent": parent, "born": self.session,
                "change": (("exact clone of " if clone else "child of ") + parent +
                           (": " + "; ".join(changed) if changed else "")),
                "why": note}
        info["nick"] = botevo.nick_of(name)         # its Showdown name (and replay files) are Bot + this: BotGreedy00
        try:                                   # a newborn picks its avatar now
            from . import avatars
            from .brain import PERSONAS
            act = list(self.bots["active"].values())
            used_av = {a.strip() for p in PERSONAS.values() for a in (p.avatar or "").split(",") if a.strip()}
            used_av |= {i.get("avatar") for i in act if i.get("avatar")}
            av, _ = avatars.pick_birth(used_av, set(), self.rng)
            if av:
                info["avatar"] = av
        except Exception:
            pass
        try:                                   # a newborn picks ONE pool team now and plays it for all its games
            if botevo.STICKY and not PERSONAS[base].script and self.pool:
                taken = {i.get("team") for i in self.bots["active"].values() if i.get("sticky")}
                fav = [to_id(f) for f in (params.get("fav") or ())]
                names = [n for n, _ in self.pool]
                if fav:
                    mine = [n for n, t in self.pool if any(to_id(s.species) in fav for s in parse_team(t))]
                    names = mine or names
                free = [n for n in names if n not in taken] or names
                info["sticky"], info["team"] = True, self.rng.choice(free)
        except Exception:
            pass
        self.bots["active"][name] = info
        botevo.save_bots(self.out_dir, self.bots)
        botevo.register(self.bots)
        self.spawn_q.append(name)
        self.counts["bot_children"] += 1
        return name

    def set_bot_team(self, label: str, team: str):
        """A sticky bot's team was culled from the pool and it picked another: remember it."""
        info = self.bots["active"].get(label)
        if info is None or not info.get("sticky"):
            return
        info["team"] = team
        botevo.save_bots(self.out_dir, self.bots)
        botevo.register(self.bots)

    def _retire_bot(self, name: str, why: str, msgs):
        info = self.bots["active"].pop(name, None)
        if info is None:
            return
        v = self.life_b.get(name, [0.0, 0])
        info["retired_session"] = self.session
        info["final"] = {"rate": round(_rate(v), 3), "games": v[1], "why": why}
        self.bots["retired"][name] = info
        botevo.save_bots(self.out_dir, self.bots)
        self.retire_q.append(name)
        self.counts["culled_bots"] += 1
        self._say(msgs, f"  [cull] bot {name} retired: {why}")

    # ------------------------------------------------------------------ teams
    def _team_game(self, team: str, won, diag, msgs):
        w = self.win_t.setdefault(team, [0, 0, 0])
        w[0 if won is True else 1 if won is False else 2] += 1
        if diag is not None:
            self.loss_t.setdefault(team, []).append(diag)
        if sum(w) >= self.window:
            self.win_t[team] = [0, 0, 0]
            losses = self.loss_t.pop(team, [])
            self._team_window(team, w, losses, msgs)

    def _team_window(self, team: str, w: list, losses: list, msgs):
        g = sum(w)
        wins, lost = w[0], w[1]
        if lost >= self.cull_losses and len(self.pool) > self.min_pool:
            saved = benchmark.rescue(self.bench_t, team)
            if saved is None:
                self._retire_team(team, f"{wins}-{lost} in its last {g}", msgs)
                return
            self.counts["spared"] = self.counts.get("spared", 0) + 1
            self._say(msgs, f"  [kept] team {team} went {wins}-{lost} but scores {saved[0] * 100:.0f}% against the sparring partners "
                            f"({saved[1]} games): its losses came from who it faced.")
        if lost >= self.cull_losses:
            self._say(msgs, f"  [cull] {team} has {lost} losses in {g} but the pool is at its minimum ({self.min_pool}); kept.")
        species = []
        try:
            species = [s.species for s in parse_team(dict(self.pool).get(team, ""))]
        except Exception:
            pass
        notes = lossanalysis.team_notes(losses, species) if losses else {"suspect": "", "text": ""}
        if lost <= self.clone_max and wins == g - lost and wins > 0:
            c = self._team_clone(team, msgs)
            if c:
                self._say(msgs, f"  [{wins}-{lost}] team {team} is dominant: cloned as {c}")
        lead_sp = ""
        try:
            lead_sp = to_id(parse_team(dict(self.pool).get(team, ""))[0].species)
        except Exception:
            pass
        suspect = notes.get("suspect", "")
        if (suspect and to_id(suspect) == lead_sp and self.rng.random() < 0.6) or self.rng.random() < self.LEAD_SHARE:
            m = self._team_lead_variant(team, suspect, msgs)
            if m:
                self._say(msgs, f"  [window] team {team} {wins}-{lost}: new lead order {m} ({self._lead_note(m)})")
                return
        m = self._team_mutant(team, suspect, msgs)
        if m:
            self._say(msgs, f"  [window] team {team} {wins}-{lost}: mutant {m}" + (f" ({notes['text']})" if notes.get("text") else ""))

    def _lead_note(self, name: str) -> str:
        try:
            return json.load(open(os.path.join(self.out_dir, "lineage.json"), encoding="utf-8")).get(name, {}).get("change", "")
        except (OSError, ValueError):
            return ""

    MAX_LINE = 2             # a genetic line (the original plus its variants) holds at most this many teams at once

    def line_size(self, team: str) -> int:
        """How many teams of `team`'s genetic line (same root name: the original and every variant of it) are in the pool."""
        root = _root(team)
        return sum(1 for n, _ in self.pool if _root(n) == root)

    def line_full(self, team: str) -> bool:
        return self.line_size(team) >= self.MAX_LINE

    def team_room(self) -> bool:
        return len(self.pool) < self.target

    def _retire_team(self, name: str, why: str, msgs):
        retire(self.teams_dir, self.retired_dir, [name], self.hard)
        self.pool[:] = [p for p in self.pool if p[0] != name]
        self.win_t.pop(name, None)
        self.loss_t.pop(name, None)
        self.counts["culled_teams"] += 1
        self._say(msgs, f"  [cull] team {name} retired: {why} ({len(self.pool)} teams left)")

    def _new_team_name(self, parent: str) -> str:
        root = _root(parent)
        k = 1
        while True:
            self.gen += 1
            name = f"{root}-g{self.session}{self.gen:03d}-{k}"
            if not os.path.exists(os.path.join(self.teams_dir, name + ".txt")):
                return name
            k += 1

    def _add_team(self, name: str, text: str, parent: str, op: str, change: str):
        path = os.path.join(self.teams_dir, name + ".txt")
        open(path, "w", encoding="utf-8").write(text)
        anchor = read_anchor(os.path.join(self.teams_dir, parent + ".txt"))
        if anchor:
            write_anchor(path, anchor)
        sets = parse_team(text)
        self.pool.append((name, format_team(sets)))
        try:
            self._seen.add(_team_key(text))
        except Exception:
            pass
        lin_path = os.path.join(self.out_dir, "lineage.json")
        try:
            lin = json.load(open(lin_path, encoding="utf-8"))
        except (OSError, ValueError):
            lin = {}
        lin[name] = {"parent": parent, "op": op, "change": change, "round": self.session}
        json.dump(lin, open(lin_path, "w", encoding="utf-8"), indent=1)

    def _team_clone(self, parent: str, msgs) -> Optional[str]:
        if not self.team_room() or self.line_full(parent):
            return None
        try:
            text = open(os.path.join(self.teams_dir, parent + ".txt"), encoding="utf-8").read()
        except OSError:
            return None
        name = self._new_team_name(parent)
        self._add_team(name, text, parent, "clone", "exact copy of an unbeaten team")
        self.counts["clones"] += 1
        return name

    def _team_mutant(self, parent: str, suspect: str, msgs) -> Optional[str]:
        if not self.team_room():
            return None
        if self.line_full(parent):
            return None
        from .core_builder import pick_threats
        from .mutate import mutate_team
        try:
            text = open(os.path.join(self.teams_dir, parent + ".txt"), encoding="utf-8").read()
            if self._threats is None:
                self._threats = pick_threats(self.dex, self.usage, 20, set(), self.lib)
            muts = mutate_team(text, self.usage, self.dex, self.lib, 6, anchor=read_anchor(os.path.join(self.teams_dir, parent + ".txt")),
                               rng=self.rng, threats=self._threats, cache=self._cache, name=parent)
        except Exception as ex:
            self._say(msgs, f"  could not mutate {parent}: {type(ex).__name__}: {ex}")
            return None
        if suspect:                                       # prefer a change that touches the Pokemon that keeps fainting first
            muts.sort(key=lambda m: 0 if suspect.lower() in m.description.lower() else 1)
        else:
            self.rng.shuffle(muts)
        for m in muts:
            try:
                key = _team_key(m.text)
            except Exception:
                continue
            if key in self._seen:
                continue
            if self.validate is not None:
                ok, _ = self.validate(m.text)
                if ok is False:
                    continue
            name = self._new_team_name(parent)
            self._add_team(name, m.text, parent, m.op, m.description)
            self.counts["team_mutants"] += 1
            return name
        return None

    LEAD_SHARE = 0.25            # share of team mutations that only change who leads

    def _team_lead_variant(self, parent: str, suspect: str, msgs) -> Optional[str]:
        """Same six Pokemon and sets, a different one in slot 1. Gen 3 has no team preview and the bots choose their own switches, so
        the only thing the order decides is the lead."""
        if not self.team_room():
            return None
        if self.line_full(parent):
            return None
        try:
            text = open(os.path.join(self.teams_dir, parent + ".txt"), encoding="utf-8").read()
            sets = parse_team(text)
            key = _team_key(text)
        except Exception:
            return None
        if len(sets) < 2:
            return None
        cur = to_id(sets[0].species)
        opts = [i for i in range(1, len(sets)) if (key, to_id(sets[i].species)) not in self._seen_lead]
        if not opts:
            return None
        weights = [self.pro.lead_weight(sets[i].species) if self.pro is not None else 1.0 for i in opts]
        pick = self.rng.choices(opts, weights=weights)[0]          # leads that win more in strong play are tried more often
        new = [sets[pick]] + [s for i, s in enumerate(sets) if i != pick]
        name = self._new_team_name(parent)
        self._add_team(name, format_team(new), parent, "lead", f"lead {sets[0].species} -> {sets[pick].species}")
        self._seen_lead.add((key, to_id(sets[pick].species)))
        self._seen_lead.add((key, cur))
        self.counts["team_mutants"] += 1
        self.counts["lead_changes"] = self.counts.get("lead_changes", 0) + 1
        return name

    # ------------------------------------------------------------------ the Cull button
    def cull_negative(self, scope: str = "both") -> dict:
        """Retire the worst half of the team pool by win rate (teams with at least a window of games), and every bot variant
        whose record so far is below 50%."""
        out = {"teams": [], "bots": []}
        msgs: List[str] = []
        with self.lock:
            if scope in ("teams", "both"):
                rates = {n: self.life_t[n][0] / self.life_t[n][1] for n in self.team_names()
                         if self.life_t.get(n, [0.0, 0])[1] >= self.window}
                for n in worst_half(rates, len(self.pool), self.min_pool):
                    v = self.life_t[n]
                    self._retire_team(n, f"record {v[0]:g}/{v[1]} (in the worst half of the pool)", msgs)
                    out["teams"].append(n)
            if scope in ("bots", "both"):
                for n in list(self.bots["active"]):
                    v = self.life_b.get(n, [0.0, 0])
                    if v[1] >= self.window and v[0] / v[1] < 0.5:
                        self._retire_bot(n, f"record {v[0]:g}/{v[1]} (below 50%)", msgs)
                        out["bots"].append(n)
        out["messages"] = msgs
        return out

    def margin_report(self) -> str:
        """Average Pokemon left alive in WINS, per bot and per team (6.0 would be a sweep every time)."""
        out = [f"Average Pokemon left alive in wins (of 6). Learned-playbook score weight for margin: {margin.WEIGHT:g} (margin.py).", ""]
        nwins = sum(self.left_hist.values())
        if nwins:
            out.append("How the wins finished this run (Pokemon left alive: share of wins) - the bots are working toward 6-0 when the right side grows:")
            out.append("  " + "   ".join(f"{k} left: {100 * self.left_hist.get(k, 0) / nwins:.0f}%" for k in range(1, 7)))
            out.append("")
        for title, tbl in (("Bots", self.mar_b), ("Teams", self.mar_t)):
            rows = sorted(((v[0] / v[1], k, v[1]) for k, v in tbl.items() if v[1] >= 5), reverse=True)
            out.append(f"{title} (at least 5 wins):")
            out += [f"  {k:<22} {a:4.2f} left   ({n} wins)" for a, k, n in rows[:40]] or ["  (not enough wins yet)"]
            out.append("")
        return "\n".join(out)

    def replay_cycle(self):
        """Background: every model reads the replays it has not read yet (foe model, position value, Spenser's book), then replays beyond the
        newest `keep_replays` that all of them have read are deleted (see replaystore.py)."""
        from . import replaystore
        models = {"foe": self.foe, "value": self.value, "spen": getattr(self, "spen", None), "mix": getattr(self, "promix", None)}
        if not any(models.values()):
            return
        protected = {n for n in PERSONAS if n}
        replaystore.cycle_async(self.out_dir, models, self._foe_dirs, self.keep_replays, self.progress, protected)

    def write_reports(self):
        """The cheap, always-current files; written every REPORT_EVERY games and again at a clean end (a force-stop kills the process before summary())."""
        from . import pace
        for name, fn in (("pace.txt", lambda: pace.report(list(self.pace_log), 6.0, born=set(self.bots['active']) | set(self.bots['retired']))),
                         ("action_mix.txt", mixgov.report),
                         ("spenser_learned.txt", lambda: self.spen_learn.report() if getattr(self, "spen_learn", None) is not None else "")):
            try:
                text = fn()
                if text:
                    with open(os.path.join(self.out_dir, name), "w", encoding="utf-8") as fh:
                        fh.write(text)
            except Exception:
                pass
        try:
            if getattr(self, "spen_learn", None) is not None:
                self.spen_learn.save()
        except Exception:
            pass

    def summary(self) -> str:
        c = self.counts
        learned = ""
        if self.learn is not None:
            self.learn.recompute()
            self.learn.save()
            learned = f"; learned playbook: {len(self.learn.bonus)} patterns from {self.learn.games} games (learned_playbook.txt)"
        if self.foe is not None:
            self.foe.save()
            try:
                open(os.path.join(self.out_dir, "foe_model.txt"), "w", encoding="utf-8").write(self.foe.report())
            except OSError:
                pass
            learned += f"; foe model: {self.foe.decisions:.0f} decisions (foe_model.txt)"
        spared = self.counts.get("spared", 0)
        if spared:
            learned += f"; {spared} culls cancelled by the sparring-partner score"
        if getattr(self, "spen", None) is not None:
            try:
                self.spen.save()
                with open(os.path.join(self.out_dir, "spenser_book.txt"), "w", encoding="utf-8") as fh:
                    fh.write(self.spen.report())
            except Exception:
                pass
        try:
            with open(os.path.join(self.out_dir, "benchmark.md"), "w", encoding="utf-8") as fh:
                fh.write(benchmark.report_tables(self.bench_b, self.bench_t))
        except Exception:
            pass
        if self.mar_b or self.mar_t:
            try:
                with open(os.path.join(self.out_dir, "margin.txt"), "w", encoding="utf-8") as fh:
                    fh.write(self.margin_report())
            except OSError:
                pass
            tot = [sum(v[0] for v in self.mar_b.values()), sum(v[1] for v in self.mar_b.values())]
            if tot[1]:
                learned += f"; wins leave {tot[0] / tot[1]:.1f} Pokemon on average (margin.txt)"
        if self.pro is not None:
            self.pro.save()
            try:
                with open(os.path.join(self.out_dir, "pro_usage.txt"), "w", encoding="utf-8") as fh:
                    fh.write(self.pro.report())
            except OSError:
                pass
            learned += f"; pro play: {self.pro.games} replays (pro_usage.txt)"
        self.write_reports()
        if self.value is not None:
            learned += "; position value: " + ("ON" if self.value.on else "off") + " (value_model.txt)"
        return (f"live evolution: {c['loss_analyses']} losses analysed, {c['bot_children']} bot variants made, {c['team_mutants']} team mutants, "
                f"{c['clones']} clones, {c['culled_teams']} teams and {c['culled_bots']} bots culled; "
                f"{len(self.pool)} teams and {len(self.bots['active'])} variants now" + learned)


def worst_half(rates: Dict[str, float], pool_size: int, min_pool: int) -> List[str]:
    """Half of the whole pool (rounded down), lowest win rates first. Only teams with a rate (enough games) can be cut, so
    fewer are cut when too few are rated, and the pool never drops below `min_pool`."""
    n = min(pool_size // 2, len(rates), max(0, pool_size - min_pool))
    return sorted(rates, key=lambda k: (rates[k], k))[:n]


def offline_cull(teams_dir: str, out_dir: str, scope: str = "both", min_games: int = 10, min_pool: int = 12, hard: bool = False) -> dict:
    """The Cull button when nothing is running: same rule, applied to the files using the game log."""
    from .arena import load_games
    games = load_games(os.path.join(out_dir, "games.jsonl"))
    life_t: Dict[str, list] = {}
    life_b: Dict[str, list] = {}
    for g in games:
        sc = 0.5 if (g.get("result") == "draw" or (g.get("result") is None and g.get("won") is None)) else (1.0 if g.get("won") else 0.0)
        for tbl, key in ((life_t, None if g.get("mirror") else g.get("team")), (life_b, g.get("persona"))):
            if key:
                e = tbl.setdefault(key, [0.0, 0])
                e[0] += sc
                e[1] += 1
    res = {"teams": [], "bots": []}
    if scope in ("teams", "both"):
        import glob
        names = sorted(os.path.splitext(os.path.basename(f))[0] for f in glob.glob(os.path.join(teams_dir, "*.txt")))
        rates = {n: life_t[n][0] / life_t[n][1] for n in names if life_t.get(n, [0, 0])[1] >= min_games}
        bad = worst_half(rates, len(names), min_pool)
        if bad:
            retire(teams_dir, teams_dir.rstrip("/\\") + "_retired", bad, hard)
        res["teams"] = bad
    if scope in ("bots", "both"):
        bots = botevo.load_bots(out_dir)
        for n in list(bots["active"]):
            v = life_b.get(n, [0, 0])
            if v[1] >= min_games and v[0] / v[1] < 0.5:
                info = bots["active"].pop(n)
                info["final"] = {"rate": round(_rate(v), 3), "games": v[1], "why": "cull button"}
                bots["retired"][n] = info
                res["bots"].append(n)
        botevo.save_bots(out_dir, bots)
    return res
