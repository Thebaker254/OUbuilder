"""Per-Pokemon statistics from three sources, kept apart (the Viability Rankings tab shows them side by side, never mixed):

  smogon   the newest Smogon monthly usage file in data/cache (chaos JSON): sets (moves, items, abilities, spreads), teammates, checks
           and counters. Smogon publishes no win rates, so the win-rate sections are empty for this source.
  tour     replays_pro/*.json: replays of real players (tournaments and strong ladder games you downloaded). Everything is counted from
           the battle logs: what each Pokemon revealed (moves, items, abilities), who it was seen with, win rates with each teammate
           and against each opposing Pokemon, and checks / counters.
  ai       the bots' own games: runs/games.jsonl (one line per side per game: team name, result) with the team files in teams/ and
           teams_retired/ for who and which sets; checks / counters from the bots' saved replays in runs/replays/.

Checks and counters (tour, ai) are counted like Smogon's: every time the Pokemon and a foe are both out and one of them leaves the field
(fainted, switched out, or dragged out by Roar / Whirlwind), that is one encounter. score = share of the encounters the Pokemon lost
(it fainted or left), shrunk toward 50% by PRIOR encounters so a 2-for-2 does not top the list.

build_all(root) computes everything (tens of seconds on a big run) and caches it in runs/monstats.json, rebuilt when a source changes.
"""
from __future__ import annotations

import glob
import html as _html
import json
import os
import re
import threading
import time
from collections import defaultdict
from typing import Dict, List, Optional

from .ids import to_id

CACHE = os.path.join("runs", "monstats.json")
PRIOR = 4.0                   # pseudo-encounters at 50% when ranking checks / counters
TOP = 30                      # rows kept per list
MIN_PAIR = 3                  # fewest games / encounters for a row to be kept


# ----------------------------------------------------------------------------- one battle log
def _side(tok: str) -> str:
    return tok[:2] if tok[:2] in ("p1", "p2") else ""


def read_log(text: str) -> Optional[dict]:
    """A battle log (raw, or a saved .html) -> {names: {p1, p2}, winner: 'p1'|'p2'|None, mons: {side: {species: {moves, items, abilities}}},
    encounters: [(side that left, its species, the foe species, 'faint'|'switch')]}. None if it is not a usable singles log."""
    m = re.search(r'<script[^>]*class="battle-log-data"[^>]*>(.*?)</script>', text, re.S)
    if m:
        text = _html.unescape(m.group(1))
    text = text.replace("\\/", "/")
    names = {}
    nick = {"p1": {}, "p2": {}}
    active = {"p1": "", "p2": ""}
    mons = {"p1": defaultdict(lambda: {"moves": set(), "items": set(), "abilities": set()}),
            "p2": defaultdict(lambda: {"moves": set(), "items": set(), "abilities": set()})}
    enc = []
    winner = None
    inactive_loss = False

    def who(tok):
        s = _side(tok)
        if not s:
            return "", ""
        n = tok.split(":", 1)[1].strip() if ":" in tok else ""
        return s, nick[s].get(n, "")

    for line in text.split("\n"):
        if not line.startswith("|"):
            continue
        f = line.split("|")
        if len(f) < 2:
            continue
        t = f[1]
        if t == "player" and len(f) > 3 and f[2] in ("p1", "p2") and f[3]:
            names[f[2]] = f[3]
        elif t in ("switch", "drag", "replace") and len(f) > 3:
            s = _side(f[2])
            if not s:
                continue
            sp = to_id(f[3].split(",")[0])
            n = f[2].split(":", 1)[1].strip() if ":" in f[2] else sp
            o = "p2" if s == "p1" else "p1"
            prev = active[s]
            if prev and prev != sp and active[o] and t != "replace":
                enc.append((s, prev, active[o], "switch"))
            nick[s][n] = sp
            active[s] = sp
            mons[s][sp]
        elif t == "faint" and len(f) > 2:
            s, sp = who(f[2])
            if s and sp:
                o = "p2" if s == "p1" else "p1"
                if active[o]:
                    enc.append((s, sp, active[o], "faint"))
                active[s] = ""
        elif t == "move" and len(f) > 3:
            if any(x.startswith("[from]") for x in f[4:]):
                continue                                  # called by another move (Sleep Talk...): not part of the set
            s, sp = who(f[2])
            if sp:
                mons[s][sp]["moves"].add(f[3])
        elif t in ("-item", "-enditem") and len(f) > 3:
            s, sp = who(f[2])
            if sp and not (t == "-item" and any("[from] move: Trick" in x or "Thief" in x or "Covet" in x for x in f[4:])):
                mons[s][sp]["items"].add(f[3])
        elif t == "-ability" and len(f) > 3:
            s, sp = who(f[2])
            if sp:
                mons[s][sp]["abilities"].add(f[3])
        elif t == "win" and len(f) > 2:
            winner = next((s for s, n in names.items() if n == f[2]), None)
        elif t in ("-message", "message") and len(f) > 2 and "lost due to inactivity" in f[2]:
            inactive_loss = True
        if len(f) > 3:                                    # "[from] item: Leftovers" / "[from] ability: X" name what the subject holds
            for x in f[3:]:
                if x.startswith("[from] item: ") and t in ("-heal", "-damage", "-status", "-boost", "-curestatus"):
                    s, sp = who(f[2])
                    if sp:
                        mons[s][sp]["items"].add(x[len("[from] item: "):])
                elif x.startswith("[from] ability: "):
                    of = next((y[len("[of] "):] for y in f[3:] if y.startswith("[of] ")), f[2])
                    s, sp = who(of)
                    if sp:
                        mons[s][sp]["abilities"].add(x[len("[from] ability: "):])
    if not names or not any(mons[s] for s in mons) or inactive_loss:
        return None
    return {"names": names, "winner": winner, "mons": {s: dict(v) for s, v in mons.items()}, "encounters": enc}


# ----------------------------------------------------------------------------- accumulators
class Acc:
    """Counts for one source."""

    def __init__(self):
        self.games = defaultdict(int)                              # species -> games played (sides)
        self.wins = defaultdict(int)
        self.mate = defaultdict(lambda: defaultdict(lambda: [0, 0]))   # species -> mate -> [games, wins]
        self.vs = defaultdict(lambda: defaultdict(lambda: [0, 0]))     # species -> foe -> [games, wins]
        self.enc = defaultdict(lambda: defaultdict(lambda: [0, 0, 0]))  # species -> foe -> [encounters, lost by faint, lost by switch]
        self.moves = defaultdict(lambda: defaultdict(int))
        self.items = defaultdict(lambda: defaultdict(int))
        self.abilities = defaultdict(lambda: defaultdict(int))
        self.sets = defaultdict(lambda: defaultdict(lambda: [0, 0]))   # species -> set text -> [games, wins]
        self.total = 0

    def side(self, team: List[str], foes: List[str], won: Optional[bool]):
        w = 1 if won else 0
        for s in team:
            self.games[s] += 1
            self.wins[s] += w
            for m in team:
                if m != s:
                    self.mate[s][m][0] += 1
                    self.mate[s][m][1] += w
            for f in foes:
                self.vs[s][f][0] += 1
                self.vs[s][f][1] += w

    def encounters(self, enc):
        for side, sp, foe, how in enc:
            self.enc[sp][foe][0] += 1
            self.enc[sp][foe][1 if how == "faint" else 2] += 1
            self.enc[foe][sp][0] += 1                    # the foe stayed: an encounter it won

    def entry(self, sp: str) -> Optional[dict]:
        g = self.games.get(sp, 0)
        if not g:
            return None
        out = {"games": g, "share": round(g / max(1, self.total), 4), "winrate": round(self.wins[sp] / g, 4)}

        def rows(d, key):
            return sorted(([k, v] for k, v in d.items()), key=key)
        out["moves"] = [[k, round(v / g, 3)] for k, v in sorted(self.moves[sp].items(), key=lambda kv: -kv[1])][:TOP]
        out["items"] = [[k, round(v / g, 3)] for k, v in sorted(self.items[sp].items(), key=lambda kv: -kv[1])][:TOP]
        out["abilities"] = [[k, round(v / g, 3)] for k, v in sorted(self.abilities[sp].items(), key=lambda kv: -kv[1])][:TOP]
        out["teammates"] = [[k, round(n / g, 3), round(wi / n, 3), n] for k, (n, wi) in
                            sorted(self.mate[sp].items(), key=lambda kv: -kv[1][0]) if n >= MIN_PAIR][:TOP]
        out["vs"] = [[k, round(wi / n, 3), n] for k, (n, wi) in sorted(self.vs[sp].items(), key=lambda kv: -kv[1][0])
                     if n >= MIN_PAIR][:60]
        cc = []
        for k, (n, ko, sw) in self.enc[sp].items():
            if n < MIN_PAIR:
                continue
            score = (ko + sw + PRIOR * 0.5) / (n + PRIOR)
            cc.append([k, round(score, 3), n, round(ko / n, 3), round(sw / n, 3)])
        out["counters"] = sorted(cc, key=lambda r: -r[1])[:TOP]
        if self.sets.get(sp):
            out["sets"] = [{"text": t, "games": n, "winrate": round(wi / n, 3) if n else 0}
                           for t, (n, wi) in sorted(self.sets[sp].items(), key=lambda kv: -kv[1][0])][:8]
        return out


# ----------------------------------------------------------------------------- the three sources
def smogon(root: str) -> dict:
    from .usage3 import label, stats_path
    path = stats_path(root)
    if not path:
        return {"file": "", "mons": {}}
    with open(path, encoding="utf-8") as fh:
        d = json.load(fh)
    out = {}
    for name, e in (d.get("data") or {}).items():
        tot = sum((e.get("Abilities") or {}).values()) or float(e.get("Raw count") or 1)

        def pct(key, n=TOP):
            return [[k, round(v / tot, 3)] for k, v in sorted((e.get(key) or {}).items(), key=lambda kv: -kv[1]) if v / tot >= 0.005][:n]
        cc = []
        for k, v in (e.get("Checks and Counters") or {}).items():
            try:
                n, p, dd = float(v["n"]), float(v["p"]), float(v["d"])
            except (KeyError, TypeError, ValueError):
                continue
            cc.append([to_id(k), round(p, 3), int(n), round(p - 4 * dd, 3)])
        cc.sort(key=lambda r: -r[3])
        out[to_id(name)] = {"usage": round(float(e.get("usage") or 0), 4), "raw": int(e.get("Raw count") or 0),
                            "moves": pct("Moves"), "items": pct("Items"), "abilities": pct("Abilities"), "spreads": pct("Spreads", 10),
                            "teammates": [[to_id(k), v] for k, v in pct("Teammates")], "counters": cc[:TOP]}
    info = d.get("info") or {}
    return {"file": label(path), "battles": info.get("number of battles"), "mons": out}


def add_game(acc: "Acc", beh, g: dict, b: Optional[dict], sides=("p1", "p2")):
    """Count one tournament game into acc / beh; sides = whose Pokemon count (both, or one player's side)."""
    for s in sides:
        o = "p2" if s == "p1" else "p1"
        team, foes = list(g["mons"][s]), list(g["mons"][o])
        acc.side(team, foes, g["winner"] == s)
        for sp, rev in g["mons"][s].items():
            for m in rev["moves"]:
                acc.moves[sp][m] += 1
            for it in rev["items"]:
                acc.items[sp][it] += 1
            for ab in rev["abilities"]:
                acc.abilities[sp][ab] += 1
    if len(sides) == 2:
        acc.encounters(g["encounters"])
    else:                                              # only encounters with this side's Pokemon as the subject
        for side, sp, foe, how in g["encounters"]:
            if side in sides:
                acc.enc[sp][foe][0] += 1
                acc.enc[sp][foe][1 if how == "faint" else 2] += 1
            else:
                acc.enc[foe][sp][0] += 1
    if b:
        beh.add(b, sides)


def _compact(g: dict, b: Optional[dict]) -> dict:
    """One game as plain JSON for runs/tour_games.jsonl (the player filter re-counts from these)."""
    mons = {s: {sp: {k: sorted(v) for k, v in rev.items()} for sp, rev in g["mons"][s].items()} for s in ("p1", "p2")}
    bb = None
    if b:
        bb = {"winner": b["winner"], "leads": b["leads"],
              "sides": {s: {sp: dict(d, moves=sorted(d["moves"])) for sp, d in b["sides"][s].items()} for s in ("p1", "p2")}}
    return {"names": g["names"], "winner": g["winner"], "mons": mons, "encounters": g["encounters"], "beh": bb}


TOUR_GAMES = os.path.join("runs", "tour_games.jsonl")
_GAMES: Dict[str, tuple] = {}


def _tour_games(root: str) -> list:
    p = os.path.join(root, TOUR_GAMES)
    try:
        m = os.path.getmtime(p)
    except OSError:
        return []
    c = _GAMES.get(p)
    if c is None or c[0] != m:
        rows = []
        with open(p, encoding="utf-8") as fh:
            for line in fh:
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    pass
        c = (m, rows)
        _GAMES[p] = c
    return c[1]


def players(root: str) -> list:
    """[[display name, games], ...] of every player in the tournament replays, most games first."""
    n, shown = defaultdict(int), {}
    for g in _tour_games(root):
        for name in (g.get("names") or {}).values():
            k = to_id(name)
            n[k] += 1
            shown.setdefault(k, name)
    return [[shown[k], c] for k, c in sorted(n.items(), key=lambda kv: (-kv[1], kv[0]))]


def _player_game(g: dict):
    """A stored game with its sets back as sets (what add_game expects)."""
    mons = {s: {sp: {k: set(v) for k, v in rev.items()} for sp, rev in g["mons"][s].items()} for s in g["mons"]}
    b = g.get("beh")
    if b:
        b = dict(b, sides={s: {sp: dict(d, moves=set(d["moves"])) for sp, d in b["sides"][s].items()} for s in b["sides"]})
    return dict(g, mons=mons), b


_PLAYER_CACHE: Dict[tuple, dict] = {}


def player_entries(root: str, player: str, sids=None) -> dict:
    """The tournament numbers counted from one player's games only (their side): {"games": n, "mons": {sid: {"tour", "beh"}}}."""
    from .behavior import Beh
    key = to_id(player)
    games_list = _tour_games(root)
    ck = (root, key, id(games_list))
    if ck not in _PLAYER_CACHE:
        acc, beh, games = Acc(), Beh(), 0
        for g in games_list:
            sides = tuple(s for s, name in (g.get("names") or {}).items() if to_id(name) == key)
            if not sides:
                continue
            games += 1
            gg, b = _player_game(g)
            add_game(acc, beh, gg, b, sides)
        acc.total = games
        if len(_PLAYER_CACHE) > 40:
            _PLAYER_CACHE.clear()
        _PLAYER_CACHE[ck] = {"games": games, "acc": acc, "beh": beh}
    c = _PLAYER_CACHE[ck]
    out = {}
    for sp in (sids if sids is not None else set(c["acc"].games) | set(c["beh"].games)):
        e, be = c["acc"].entry(sp), c["beh"].entry(sp)
        if e or be:
            out[sp] = {"tour": e, "beh": be}
    return {"games": c["games"], "mons": out}


def all_players(root: str, min_games: int = 10) -> dict:
    """Every player with min_games or more, in one pass: {player key: {"name", "games", "mons": {sid: {"tour", "beh"}}}}."""
    from .behavior import Beh
    count, shown = defaultdict(int), {}
    rows = _tour_games(root)
    for g in rows:
        for name in (g.get("names") or {}).values():
            count[to_id(name)] += 1
            shown.setdefault(to_id(name), name)
    keep = {k for k, n in count.items() if n >= min_games}
    accs = {k: (Acc(), Beh()) for k in keep}
    for g in rows:
        names = g.get("names") or {}
        who = [(s, to_id(n)) for s, n in names.items() if to_id(n) in keep]
        if not who:
            continue
        gg, b = _player_game(g)
        for s, k in who:
            add_game(accs[k][0], accs[k][1], gg, b, (s,))
    out = {}
    for k, (acc, beh) in accs.items():
        acc.total = count[k]
        mons = {}
        for sp in set(acc.games) | set(beh.games):
            e, be = acc.entry(sp), beh.entry(sp)
            if e or be:
                mons[sp] = {"tour": e, "beh": be}
        out[k] = {"name": shown[k], "games": count[k], "mons": mons}
    return out


def tournaments(root: str, progress=None) -> dict:
    from .behavior import Beh, read_behavior
    acc = Acc()
    beh = Beh()
    os.makedirs(os.path.join(root, "runs"), exist_ok=True)
    tmp = os.path.join(root, TOUR_GAMES + ".tmp")
    games_out = open(tmp, "w", encoding="utf-8")
    from .replaycut import cutoff_ts, too_old
    cut = cutoff_ts(root)
    files = sorted(glob.glob(os.path.join(root, "replays_pro", "*.json")))
    used = 0
    for i, f in enumerate(files):
        try:
            with open(f, encoding="utf-8") as fh:
                d = json.load(fh)
        except Exception:
            continue
        if to_id(d.get("formatid") or d.get("format") or "") not in ("gen3ou",):
            continue
        if too_old(d.get("uploadtime"), ts=cut):
            continue
        g = read_log(d.get("log") or "")
        if g is None or g["winner"] is None:
            continue
        used += 1
        b = read_behavior(d.get("log") or "")
        add_game(acc, beh, g, b)
        if games_out is not None:
            games_out.write(json.dumps(_compact(g, b), separators=(",", ":")) + "\n")
        if progress and i % 500 == 0:
            progress(f"tournament replays {i}/{len(files)}")
    acc.total = used * 2
    games_out.close()
    os.replace(tmp, os.path.join(root, TOUR_GAMES))
    return {"games": used, "acc": acc, "beh": beh}


def ai(root: str, progress=None) -> dict:
    from .behavior import Beh, read_behavior
    from .sets import parse_team
    acc = Acc()
    beh = Beh()
    team_cache: Dict[str, Optional[list]] = {}

    def team(name: str):
        if name in team_cache:
            return team_cache[name]
        sets = None
        for d in ("teams", "teams_retired"):
            p = os.path.join(root, d, name + ".txt")
            if os.path.isfile(p):
                try:
                    with open(p, encoding="utf-8") as fh:
                        sets = parse_team(fh.read())
                except Exception:
                    sets = None
                break
        team_cache[name] = sets
        return sets
    path = os.path.join(root, "runs", "games.jsonl")
    sides = 0
    seen = set()
    if os.path.isfile(path):
        with open(path, encoding="utf-8") as fh:
            for i, line in enumerate(fh):
                try:
                    r = json.loads(line)
                except Exception:
                    continue
                if r.get("mirror") or r.get("won") is None:
                    continue
                k = (r.get("tag"), r.get("agent"))
                if k in seen:
                    continue
                seen.add(k)
                mine, theirs = team(r.get("team") or ""), team(r.get("opp_team") or "")
                if not mine:
                    continue
                sp = [to_id(s.species) for s in mine]
                fo = [to_id(s.species) for s in theirs] if theirs else []
                won = bool(r.get("won"))
                acc.side(sp, fo, won)
                sides += 1
                for s in mine:
                    sid = to_id(s.species)
                    for m in s.moves:
                        acc.moves[sid][m] += 1
                    if s.item:
                        acc.items[sid][s.item] += 1
                    if s.ability:
                        acc.abilities[sid][s.ability] += 1
                    t = acc.sets[sid][s.to_text().strip()]
                    t[0] += 1
                    t[1] += 1 if won else 0
                if progress and i % 50000 == 0:
                    progress(f"AI games {i}")
    acc.total = sides
    tags = set()
    for f in glob.glob(os.path.join(root, "runs", "replays", "*", "*.html")):
        m = re.search(r"(battle-[a-z0-9]+-\d+)", os.path.basename(f))
        tag = m.group(1) if m else f
        if tag in tags:
            continue                                     # both bots save the same game
        tags.add(tag)
        try:
            with open(f, encoding="utf-8", errors="replace") as fh:
                text = fh.read()
            g = read_log(text)
            b = read_behavior(text)
        except Exception:
            continue
        if g:
            acc.encounters(g["encounters"])
        if b:
            beh.add(b)
    return {"games": sides, "replays": len(tags), "acc": acc, "beh": beh}


# ----------------------------------------------------------------------------- all together, cached
VERSION = 3                   # bump when what is counted changes, so the cache is rebuilt


def _signature(root: str) -> list:
    sig = [["v", VERSION]]
    from .usage3 import stats_path
    for p in [x for x in [stats_path(root)] if x]:
        sig.append([os.path.basename(p), int(os.path.getmtime(p))])
    g = os.path.join(root, "runs", "games.jsonl")
    sig.append(["games", int(os.path.getsize(g)) // 5_000_000 if os.path.isfile(g) else 0])   # rebuilt every ~5 MB of new games
    sig.append(["pro", len(glob.glob(os.path.join(root, "replays_pro", "*.json")))])
    from .replaycut import cutoff_date
    sig.append(["cutoff", cutoff_date(root) or ""])
    return sig


def build_all(root: str, progress=None) -> dict:
    t0 = time.time()
    sm = smogon(root)
    tr = tournaments(root, progress)
    aa = ai(root, progress)
    species = set(sm["mons"]) | set(tr["acc"].games) | set(aa["acc"].games) | set(tr["beh"].games) | set(aa["beh"].games)
    mons = {}
    for sp in species:
        mons[sp] = {"smogon": sm["mons"].get(sp), "tour": tr["acc"].entry(sp), "ai": aa["acc"].entry(sp),
                    "beh": {"tour": tr["beh"].entry(sp), "ai": aa["beh"].entry(sp)}}
    return {"sig": _signature(root), "built": time.strftime("%Y-%m-%d %H:%M"), "secs": round(time.time() - t0, 1),
            "sources": {"smogon": {"file": sm["file"], "battles": sm.get("battles")},
                        "tour": {"games": tr["games"]}, "ai": {"games": aa["games"], "replays": aa["replays"]}},
            "mons": mons}


class Store:
    """The cached result plus a background rebuild when a source has changed (the page shows the old numbers meanwhile)."""

    def __init__(self, root: str):
        self.root = root
        self.data: Optional[dict] = None
        self.building = False
        self.status = ""
        self.lock = threading.Lock()
        p = os.path.join(root, CACHE)
        if os.path.isfile(p):
            try:
                with open(p, encoding="utf-8") as fh:
                    self.data = json.load(fh)
            except Exception:
                self.data = None

    def _build(self):
        try:
            d = build_all(self.root, lambda s: setattr(self, "status", s))
            os.makedirs(os.path.join(self.root, "runs"), exist_ok=True)
            tmp = os.path.join(self.root, CACHE + ".tmp")
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(d, fh)
            os.replace(tmp, os.path.join(self.root, CACHE))
            self.data = d
            self.status = ""
        except Exception as e:
            self.status = f"failed: {type(e).__name__}: {e}"
        finally:
            self.building = False

    def ensure(self):
        with self.lock:
            if self.building:
                return
            try:
                stale = self.data is None or self.data.get("sig") != _signature(self.root)
            except Exception:
                stale = self.data is None
            if stale:
                self.building = True
                self.status = "starting"
                threading.Thread(target=self._build, daemon=True).start()

    def mon(self, sid: str) -> dict:
        self.ensure()
        d = self.data or {}
        return {"ready": self.data is not None, "building": self.building, "status": self.status, "built": d.get("built"),
                "sources": d.get("sources"), "mon": (d.get("mons") or {}).get(to_id(sid))}
