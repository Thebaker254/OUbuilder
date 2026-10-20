"""playbook-mine: learn broad "what do strong players do here" patterns from replays.

For every turn of every replay, from BOTH players' point of view, record:
  which Pokemon was out, which Pokemon it faced, and what it did, sorted into the three main choices
    1. switch   (switch to gain an advantage)
    2. attack   (attack for chip damage)
    3. boost    (Calm Mind, Dragon Dance, Swords Dance, Curse...)
  plus a few other buckets so nothing is hidden: recover, status (Toxic, Thunder Wave...), hazard (Spikes, Rapid Spin),
  phaze (Roar/Whirlwind), protect, other.

It writes a readable pattern report and a DRAFT of playbook rules (see playbook.py) for you to read and approve.
Forced replacements after a faint are not decisions and are left out of the choice counts (they are counted separately).
It does not know why a player chose something, only what they chose; small samples are marked as such.
"""
from __future__ import annotations

import glob
import json
import os
import re
from collections import Counter, defaultdict
from typing import Dict, List, Optional

from .ids import to_id
from .replay import extract_log

BOOST = {"swordsdance", "dragondance", "calmmind", "bulkup", "curse", "agility", "amnesia", "bellydrum",
         "irondefense", "meditate", "howl", "growth", "acidarmor", "barrier", "harden", "cosmicpower", "doubleteam",
         "minimize", "tailglow", "nastyplot", "workup", "coil", "quiverdance"}
RECOVER = {"recover", "softboiled", "milkdrink", "moonlight", "morningsun", "synthesis", "slackoff", "rest", "wish",
           "healbell", "aromatherapy", "refresh", "swallow"}
STATUS = {"toxic", "thunderwave", "willowisp", "hypnosis", "spore", "sleeppowder", "lovelykiss", "sing", "stunspore",
          "glare", "poisonpowder", "leechseed", "confuseray", "yawn", "supersonic", "swagger", "attract", "taunt",
          "encore", "torment", "disable", "substitute", "painsplit", "mimic", "perishsong", "destinybond", "counter",
          "mirrorcoat", "reflect", "lightscreen", "sandstorm", "raindance", "sunnyday", "hail", "batonpass",
          "psychup", "haze", "foresight", "mist", "safeguard", "sleeptalk", "snore", "trick", "thief", "knockoff"}
STATUS -= {"thief", "knockoff", "snore"}          # these damage; treated as attacks
HAZARD = {"spikes", "rapidspin"}
PHAZE = {"roar", "whirlwind"}
PROTECT = {"protect", "detect", "endure"}
CATEGORIES = ["switch", "attack", "boost", "recover", "status", "hazard", "phaze", "protect", "other"]
MAIN = ["switch", "attack", "boost"]


def classify_move(mid: str) -> str:
    if mid in BOOST:
        return "boost"
    if mid in RECOVER:
        return "recover"
    if mid in HAZARD:
        return "hazard"
    if mid in PHAZE:
        return "phaze"
    if mid in PROTECT:
        return "protect"
    if mid in STATUS:
        return "status"
    return "attack"


def _species(detail: str) -> str:
    return detail.split(",")[0].strip()


def _read(path: str) -> str:
    with open(path, encoding="utf-8", errors="replace") as f:
        text = f.read()
    t = text.lstrip()
    if t.startswith("{"):
        try:
            return json.loads(t).get("log", "")
        except ValueError:
            return text
    return extract_log(text)


def hp_bucket(pct: float) -> str:
    return "low" if pct < 35 else "mid" if pct < 70 else "high"


class Tally:
    def __init__(self, roles=None):
        self.roles = roles                             # roles.Roles (compendium) or None
        self.role_using = defaultdict(Counter)         # my role -> category
        self.role_facing = defaultdict(Counter)        # foe role -> category
        self.role_pair = defaultdict(Counter)          # (my role, foe role) -> category
        self.role_switch_in = defaultdict(Counter)     # foe role -> role of the Pokemon switched in
        self.games = 0
        self.decisions = 0
        self.forced = 0
        self.overall = Counter()
        self.by_hp = defaultdict(Counter)             # hp bucket -> category
        self.using = defaultdict(Counter)             # my species -> category
        self.facing = defaultdict(Counter)            # foe species -> category
        self.pair = defaultdict(Counter)              # (mine, foe) -> category
        self.pair_detail = defaultdict(Counter)       # (mine, foe, category) -> move / switch target
        self.foe_detail = defaultdict(Counter)        # (foe, category) -> move / switch target
        self.using_detail = defaultdict(Counter)      # (mine, category) -> move / switch target
        self.winner_overall = Counter()
        self.lead_turns = Counter()
        self.entered_then = defaultdict(Counter)      # (mine, foe) -> what it did on its first turn after coming in
        self.boost_vs = defaultdict(Counter)          # booster species -> foe species it boosted against
        # conditional tallies for the HP / switch-in rules. Keys use rule tokens: "tyranitar" or "role=physicalwalls".
        self.cond_my_hp = defaultdict(Counter)        # (facing token, my hp bucket) -> category
        self.cond_foe_hp = defaultdict(Counter)       # (facing token, foe hp bucket) -> category
        self.cond_bench_hp = defaultdict(Counter)     # (facing token, foe bench state) -> category
        self.cond_facing = defaultdict(Counter)       # facing token -> category (the unconditioned baseline)
        self.cond_bench_role = defaultdict(Counter)   # (facing token, role seen on foe bench) -> category, counted only while present
        self.by_foe_hp = defaultdict(Counter)         # foe hp bucket -> category
        self.by_bench_state = defaultdict(Counter)    # none / weak / healthy foe bench -> category
        self.cond_own_low = defaultdict(Counter)      # (my token, my hp bucket) -> category

    def add(self, mine, foe, cat, detail, hp, won, first_turn_in, lead, foe_hp=None, my_bench=None, foe_bench=None):
        self.decisions += 1
        self.overall[cat] += 1
        self.by_hp[hp_bucket(hp)][cat] += 1
        self.using[mine][cat] += 1
        self.facing[foe][cat] += 1
        self.pair[(mine, foe)][cat] += 1
        self.pair_detail[(mine, foe, cat)][detail] += 1
        self.foe_detail[(foe, cat)][detail] += 1
        self.using_detail[(mine, cat)][detail] += 1
        if won:
            self.winner_overall[cat] += 1
        if lead:
            self.lead_turns[cat] += 1
        if first_turn_in:
            self.entered_then[(mine, foe)][cat] += 1
        if cat == "boost":
            self.boost_vs[mine][foe] += 1
        if foe_hp is not None:
            self._add_conditional(mine, foe, cat, hp, foe_hp, foe_bench or [])
        if self.roles is not None:
            mr, fr = self.roles.role_ids(mine), self.roles.role_ids(foe)
            for a in mr:
                self.role_using[a][cat] += 1
            for b in fr:
                self.role_facing[b][cat] += 1
                for a in mr:
                    self.role_pair[(a, b)][cat] += 1
                if cat == "switch":
                    for tr in self.roles.role_ids(detail):
                        self.role_switch_in[b][tr] += 1


def bench_state(bench) -> str:
    """How healthy the foe's SEEN bench is: none seen, all weak (<35%), or at least one healthy (>=35%) Pokemon."""
    if not bench:
        return "none"
    return "weak" if all(h < 35 for _, h in bench) else "healthy"


def _add_conditional(self, mine, foe, cat, hp, foe_hp, foe_bench):
    facing = [foe] + (["role=" + r for r in self.roles.role_ids(foe)] if self.roles is not None else [])
    own = [mine] + (["role=" + r for r in self.roles.role_ids(mine)] if self.roles is not None else [])
    state = bench_state(foe_bench)
    self.by_foe_hp[hp_bucket(foe_hp)][cat] += 1
    self.by_bench_state[state][cat] += 1
    bench_roles = set()
    if self.roles is not None:
        for sp, _h in foe_bench:
            bench_roles.add(sp)                         # the Pokemon itself ...
            bench_roles.update("role=" + r for r in self.roles.role_ids(sp))      # ... and each of its roles
    for f in facing:
        self.cond_facing[f][cat] += 1
        self.cond_my_hp[(f, hp_bucket(hp))][cat] += 1
        self.cond_foe_hp[(f, hp_bucket(foe_hp))][cat] += 1
        self.cond_bench_hp[(f, state)][cat] += 1
        for r in bench_roles:                          # only roles that are present; "absent" is the baseline minus these
            self.cond_bench_role[(f, r)][cat] += 1
    for o in own:
        self.cond_own_low[(o, hp_bucket(hp))][cat] += 1


Tally._add_conditional = _add_conditional


def mine_log(log: str, t: Tally):
    names, nick = {}, {}
    active, hp, status = {}, {}, {}
    seen = {"p1": [], "p2": []}                  # species revealed so far, per side (what a viewer knows)
    mon_hp = {"p1": {}, "p2": {}}                # last known HP percent of each revealed Pokemon
    just_in = {}
    fainted = {"p1": False, "p2": False}
    action = {"p1": None, "p2": None}
    snap = None
    winner = None
    turn = 0
    seen_turn = False
    events = []                              # decisions for this game: (side, mine, foe, cat, detail, hp, first_in, lead)

    def finalize():
        if snap is None:
            return
        for side in ("p1", "p2"):
            a = action[side]
            if a is None or snap["active"].get(side) is None:
                continue
            foe_side = "p2" if side == "p1" else "p1"
            if snap["active"].get(foe_side) is None:
                continue
            kind, detail = a
            cat = "switch" if kind == "switch" else classify_move(detail)
            events.append((side, snap["active"][side], snap["active"][foe_side], cat, detail,
                           snap["hp"].get(side, 100.0), snap["fresh"].get(side, False), snap["turn"] == 1,
                           snap["hp"].get(foe_side, 100.0), snap["bench"].get(side, []), snap["bench"].get(foe_side, [])))

    for raw in log.splitlines():
        if not raw.startswith("|"):
            continue
        p = raw.split("|")
        if len(p) < 2:
            continue
        tag = p[1]
        if tag == "player" and len(p) > 3 and p[3]:           # (a later "|player|p1|" with no name means the player left: keep the name)
            names[p[2]] = p[3]
        elif tag == "turn":
            finalize()
            turn = int(p[2]) if len(p) > 2 and p[2].isdigit() else turn + 1
            seen_turn = True
            snap = {"active": dict(active), "hp": dict(hp), "turn": turn,
                    "fresh": {s: just_in.get(s, False) for s in ("p1", "p2")},
                    "bench": {s: [(sp, mon_hp[s].get(sp, 100.0)) for sp in seen[s]
                                  if sp != active.get(s) and mon_hp[s].get(sp, 100.0) > 0] for s in ("p1", "p2")}}
            action = {"p1": None, "p2": None}
            fainted = {"p1": False, "p2": False}
            just_in = {"p1": False, "p2": False}
        elif tag in ("switch", "drag", "replace") and len(p) > 3:
            side = p[2][:2]
            sp = _species(p[3])
            nick[(side, p[2].split(": ", 1)[-1])] = sp
            hpv = p[4].split(" ")[0] if len(p) > 4 else "100/100"
            try:
                a, b = hpv.split("/")
                hpp = 100.0 * float(a) / float(b)
            except ValueError:
                hpp = 100.0
            forced = fainted.get(side, False) or not seen_turn
            if tag == "switch" and seen_turn and not forced and action[side] is None:
                action[side] = ("switch", to_id(sp))
            elif tag == "switch" and seen_turn and forced:
                t.forced += 1
            active[side] = to_id(sp)
            hp[side] = hpp
            if to_id(sp) not in seen[side]:
                seen[side].append(to_id(sp))
            mon_hp[side][to_id(sp)] = hpp
            just_in[side] = True
        elif tag == "move" and len(p) > 3 and seen_turn:
            if any(x.startswith("[from]") for x in p[4:]):
                continue
            side = p[2][:2]
            if action[side] is None:
                action[side] = ("move", to_id(p[3]))
        elif tag == "cant" and len(p) > 2:
            side = p[2][:2]
            if action[side] is None:
                action[side] = None
        elif tag == "faint" and len(p) > 2:
            fainted[p[2][:2]] = True
            if active.get(p[2][:2]):
                mon_hp[p[2][:2]][active[p[2][:2]]] = 0.0
                hp[p[2][:2]] = 0.0
        elif tag in ("-damage", "-heal") and len(p) > 3:
            side = p[2][:2]
            try:
                a, b = p[3].split(" ")[0].split("/")
                hp[side] = 100.0 * float(a) / float(b)
            except ValueError:
                if p[3].startswith("0"):
                    hp[side] = 0.0
            if active.get(side):
                mon_hp[side][active[side]] = hp.get(side, 100.0)
        elif tag == "win" and len(p) > 2:
            winner = p[2]
    finalize()
    if not events:
        return
    t.games += 1
    win_side = next((s for s, n in names.items() if n == winner), None)
    for side, mine, foe, cat, detail, hpp, fresh, lead, foe_hp, my_bench, foe_bench in events:
        t.actor = names.get(side, "")                      # who made this decision (the foe model weights people higher)
        t.add(mine, foe, cat, detail, hpp, side == win_side, fresh, lead, foe_hp, my_bench, foe_bench)


def mine_folder(folder: str, progress=print, roles=None) -> Tally:
    t = Tally(roles)
    files = []
    for ext in ("*.html", "*.log", "*.txt", "*.json"):
        files += glob.glob(os.path.join(folder, "**", ext), recursive=True)
    for i, f in enumerate(sorted(set(files)), 1):
        try:
            log = _read(f)
        except OSError:
            continue
        before = t.games
        mine_log(log, t)
        if progress and i % 25 == 0:
            progress(f"  read {i}/{len(files)} replays ({t.games} usable)")
    return t


# ----------------------------------------------------------------------------- reporting

def _share(c: Counter, cat: str) -> float:
    n = sum(c.values())
    return c[cat] / n if n else 0.0


def _mix(c: Counter) -> str:
    n = sum(c.values())
    if not n:
        return "-"
    return "  ".join(f"{k} {100 * c[k] / n:.0f}%" for k in CATEGORIES if c[k])


def _top(c: Counter, k: int = 3) -> str:
    n = sum(c.values())
    return ", ".join(f"{name} ({100 * v / n:.0f}%)" for name, v in c.most_common(k)) if n else "-"


def report(t: Tally, min_foe: int = 10, min_pair: int = 5, top: int = 25) -> str:
    out = [f"# Playbook patterns mined from {t.games} replays", "",
           f"{t.decisions} decisions (both players), {t.forced} forced replacements after faints left out.",
           "Small samples are noise: anything under ~10 decisions is a hint, not a pattern.", ""]
    out += ["## 1. Overall: what do players do each turn?", "", f"- Everyone: {_mix(t.overall)}",
            f"- Players who went on to win: {_mix(t.winner_overall)}",
            f"- Turn 1 (leads): {_mix(t.lead_turns)}", ""]
    out += ["By how healthy the active Pokemon is:", ""]
    for b in ("high", "mid", "low"):
        out.append(f"- HP {b} ({'>70%' if b == 'high' else '35-70%' if b == 'mid' else '<35%'}): {_mix(t.by_hp[b])}")
    if t.by_foe_hp:
        out += ["", "By how healthy the FOE's active Pokemon is:", ""]
        for b in ("high", "mid", "low"):
            out.append(f"- Foe HP {b} ({'>70%' if b == 'high' else '35-70%' if b == 'mid' else '<35%'}): {_mix(t.by_foe_hp[b])}")
        out += ["", "By the foe's bench, counting only Pokemon already revealed:", ""]
        for b, label in (("none", "none revealed yet"), ("weak", "all revealed ones below 35% HP"),
                         ("healthy", "at least one revealed one at 35%+ HP")):
            out.append(f"- Foe bench {label}: {_mix(t.by_bench_state[b])}")
    out += ["", "## 2. By Pokemon: what it does when it is OUT (its own plan)", "",
            "| Pokemon | n | Mix | Most used moves | Switches out to |", "|---|---|---|---|---|"]
    for sp, c in sorted(t.using.items(), key=lambda kv: -sum(kv[1].values()))[:top]:
        moves = Counter()
        for cat in ("attack", "boost", "status", "hazard", "recover"):
            moves.update(t.using_detail[(sp, cat)])
        out.append(f"| {sp} | {sum(c.values())} | {_mix(c)} | {_top(moves)} | {_top(t.using_detail[(sp, 'switch')])} |")
    out += ["", "## 3. By opposing Pokemon: what players do when they FACE it", "",
            "| Facing | n | Mix | Common switch-ins | Common moves |", "|---|---|---|---|---|"]
    for sp, c in sorted(t.facing.items(), key=lambda kv: -sum(kv[1].values()))[:top]:
        moves = Counter()
        for cat in ("attack", "boost", "status", "hazard", "recover"):
            moves.update(t.foe_detail[(sp, cat)])
        out.append(f"| {sp} | {sum(c.values())} | {_mix(c)} | {_top(t.foe_detail[(sp, 'switch')])} | {_top(moves)} |")
    out += ["", f"## 4. Matchups with at least {min_pair} decisions", "",
            "| Using | vs | n | Mix | Usually |", "|---|---|---|---|---|"]
    rows = [(k, c) for k, c in t.pair.items() if sum(c.values()) >= min_pair]
    for (a, b), c in sorted(rows, key=lambda kv: -sum(kv[1].values()))[:60]:
        dom = c.most_common(1)[0][0]
        out.append(f"| {a} | {b} | {sum(c.values())} | {_mix(c)} | {dom}: {_top(t.pair_detail[(a, b, dom)], 2)} |")
    if t.roles is not None and t.role_using:
        _, labels = t.roles.role_index()
        nm = lambda r: labels.get(r, r).split(" / ")[-1] + f" ({r})"
        out += ["", "## 4b. By role (from the compendium)",
                "A Pokemon with several roles is counted once under each, so rows overlap. Actions often transfer across a role, "
                "but some depend on one Pokemon's typing or damage, so check before trusting a role rule.", "",
                "| Role (using) | n | Mix |", "|---|---|---|"]
        for r, c in sorted(t.role_using.items(), key=lambda kv: -sum(kv[1].values()))[:30]:
            out.append(f"| {nm(r)} | {sum(c.values())} | {_mix(c)} |")
        out += ["", "| Role (facing) | n | Mix | Switch-ins have the role |", "|---|---|---|---|"]
        for r, c in sorted(t.role_facing.items(), key=lambda kv: -sum(kv[1].values()))[:30]:
            out.append(f"| {nm(r)} | {sum(c.values())} | {_mix(c)} | {_top(t.role_switch_in[r], 3)} |")
        base = {k: t.overall[k] / max(1, t.decisions) for k in CATEGORIES}
        out += ["", f"| Role vs role (n >= {min_pair * 3}) | n | Mix | Lift over the overall rate |", "|---|---|---|---|"]
        rows = [(k, c) for k, c in t.role_pair.items() if sum(c.values()) >= min_pair * 3]
        rows.sort(key=lambda kv: -max(_share(kv[1], m) - base[m] for m in MAIN))
        for (a, b), c in rows[:40]:
            m = max(MAIN, key=lambda m: _share(c, m) - base[m])
            out.append(f"| {nm(a)} vs {nm(b)} | {sum(c.values())} | {_mix(c)} | {m} {100 * (_share(c, m) - base[m]):+.0f} pts |")
    out += ["", "## 5. Boosting: what Pokemon boost against", ""]
    for sp, c in sorted(t.boost_vs.items(), key=lambda kv: -sum(kv[1].values()))[:15]:
        out.append(f"- {sp} boosted {sum(c.values())}x, most often against: {_top(c, 5)}")
    out.append("")
    return "\n".join(out)


def draft_rules(t: Tally, min_foe: int = 10, min_pair: int = 5, min_share: float = 0.35, max_role_rules: int = 40) -> str:
    """Draft playbook lines. They only describe what players did; read each before using it."""
    lines = ["# DRAFT rules mined from replays. Read them, delete what looks wrong, then copy into data/playbook.txt.",
             "# Each line says what players usually did, not that it is correct. n = decisions, % = share of them.", ""]
    for sp, c in sorted(t.facing.items(), key=lambda kv: -sum(kv[1].values())):
        n = sum(c.values())
        if n < min_foe:
            continue
        sw = t.foe_detail[(sp, "switch")]
        if _share(c, "switch") >= min_share and sw:
            tops = [name for name, _ in sw.most_common(3)]
            bonus = round(0.1 + 0.3 * min(1.0, (_share(c, "switch") - 0.2)), 2)
            lines.append(f"vs {sp}: switch to {', '.join(tops)}   # +{bonus}   (mined: n={n}, switched {100 * _share(c, 'switch'):.0f}% "
                         f"of the time; top: {_top(sw, 3)})")
    lines.append("")
    for (a, b), c in sorted(t.pair.items(), key=lambda kv: -sum(kv[1].values())):
        n = sum(c.values())
        if n < min_pair:
            continue
        cat, cnt = c.most_common(1)[0]
        share = cnt / n
        if share < 0.5 or cat in ("other", "protect"):
            continue
        det = t.pair_detail[(a, b, cat)]
        top_name, top_cnt = det.most_common(1)[0]
        bonus = round(0.1 + 0.25 * (share - 0.5) * 2, 2)
        if cat == "switch":
            lines.append(f"vs {b} with {a}: switch to {top_name}   # +{bonus}   (mined: n={n}, {100 * share:.0f}% switched; "
                         f"top: {_top(det, 3)})")
        else:
            if top_cnt / n < 0.3:
                continue
            lines.append(f"vs {b} with {a}: use {top_name}   # +{bonus}   (mined: n={n}, {top_cnt}x {top_name} = "
                         f"{100 * top_cnt / n:.0f}%)")
    if t.roles is not None and t.role_pair:
        base = {k: t.overall[k] / max(1, t.decisions) for k in CATEGORIES}
        lines += ["", "# --- role-level rules (a role = a compendium job such as Rock Resists). They apply to every Pokemon with the role."]
        for b, c in sorted(t.role_facing.items(), key=lambda kv: -sum(kv[1].values())):
            n = sum(c.values())
            sw = t.role_switch_in[b]
            if n < min_foe * 3 or not sw:
                continue
            lift = _share(c, "switch") - base["switch"]
            tr, cnt = sw.most_common(1)[0]
            if _share(c, "switch") >= min_share and lift >= 0.08 and cnt / sum(sw.values()) >= 0.25:
                lines.append(f"vs role={b}: switch to role={tr}   # +{round(0.05 + min(0.25, lift), 2)}   (mined: n={n}, "
                             f"switched {100 * _share(c, 'switch'):.0f}% vs {100 * base['switch']:.0f}% overall; "
                             f"{cnt} of {sum(sw.values())} switch-ins had that role)")
        cands = []
        for (a, b), c in t.role_pair.items():
            n = sum(c.values())
            if n < min_pair * 3:
                continue
            m = max(MAIN, key=lambda m: _share(c, m) - base[m])
            lift = _share(c, m) - base[m]
            if _share(c, m) >= 0.5 and lift >= 0.15:
                cands.append((n * lift, a, b, m, n, c, lift))
        cands.sort(reverse=True)
        for _, a, b, m, n, c, lift in cands[:max_role_rules]:      # many Pokemon have several roles; keep only the strongest
            lines.append(f"vs role={b} with role={a}: prefer {m}   # +{round(0.05 + min(0.25, lift * 0.6), 2)}   "
                         f"(mined: n={n}, {100 * _share(c, m):.0f}% {m} vs {100 * base[m]:.0f}% overall)")
    cl = cond_rules(t, max(15, min_pair * 3))
    if cl:
        lines += ["", "# --- HP and bench rules. Each applies only when the condition after 'if' is true. 'Revealed' means seen so far "
                      "in the game; nothing is guessed. Mined from replays: they describe what players did, so read them first."] + cl
    return "\n".join(lines) + "\n"


_HP_COND = {"low": "{w} hp below 35", "mid": "{w} hp above 35 and {w} hp below 70", "high": "{w} hp above 70"}


def _bonus(gap: float) -> float:
    return round(0.05 + min(0.25, gap * 0.6), 2)


def cond_rules(t: Tally, min_n: int = 20, min_gap: float = 0.2, max_rules: int = 60) -> List[str]:
    """Draft rules that use HP and seen-bench conditions. A rule is only drafted when, under the condition, players chose
    that kind of play clearly more often (min_gap) than they did against the same Pokemon otherwise."""
    cats = ["switch", "attack", "boost", "recover"]
    cands = []                                                   # (weight, line)

    def consider(f, cat, c, base, cond, what, prefix="vs", extra="", group=None):
        n = sum(c.values())
        if n < min_n or sum(base.values()) < min_n:             # both the "if" group and the "otherwise" group need real samples
            return
        share, other = _share(c, cat), _share(base, cat)
        if share >= 0.4 and share - other >= min_gap:
            head = f"{prefix} {f}{extra}: prefer {cat} if {cond}"
            key = (group or cond, cat, "own" if extra else "facing", n, round(share, 3), sum(base.values()))
            cands.append((n * (share - other), key, "role=" not in head, f"{head}   # +{_bonus(share - other)}   (mined: n={n}, {100 * share:.0f}% {cat} when "
                                                f"{what}, vs {100 * other:.0f}% otherwise)"))

    for (f, b), c in list(t.cond_my_hp.items()):
        base = t.cond_facing.get(f, Counter()) - c
        for cat in cats:
            consider(f, cat, c, base, _HP_COND[b].format(w="my"), f"my HP is {b}")
    for (f, b), c in list(t.cond_foe_hp.items()):
        base = t.cond_facing.get(f, Counter()) - c
        for cat in cats:
            consider(f, cat, c, base, _HP_COND[b].format(w="foe"), f"the foe's HP is {b}")
    bench_cond = {"none": ("foe cannot switch to *", "no foe bench Pokemon is revealed yet"),
                  "weak": ("foe bench hp below 35", "every revealed foe bench Pokemon is weak"),
                  "healthy": ("foe bench hp above 35", "a revealed foe bench Pokemon is healthy")}
    for (f, b), c in list(t.cond_bench_hp.items()):
        base = t.cond_facing.get(f, Counter()) - c
        for cat in cats:
            consider(f, cat, c, base, bench_cond[b][0], bench_cond[b][1])
    for (f, r), c in list(t.cond_bench_role.items()):
        base = t.cond_facing.get(f, Counter()) - c                              # facing f with no revealed bench Pokemon of role r
        for cat in cats:
            nm = r if r.startswith("role=") else r
            kind = "a " + r + " Pokemon" if r.startswith("role=") else r
            consider(f, cat, c, base, f"foe can switch to {nm}", f"{kind} is revealed on their bench", group="bench-can")
            consider(f, cat, base, c, f"foe cannot switch to {nm}", f"no {kind} is revealed on their bench", group="bench-cannot")
    for (o, b), c in list(t.cond_own_low.items()):
        total = Counter()
        for bb in ("low", "mid", "high"):
            total += t.cond_own_low.get((o, bb), Counter())
        base = total - c
        for cat in cats:
            consider("*", cat, c, base, _HP_COND[b].format(w="my"), f"{o} is at {b} HP", extra=f" with {o}")
    cands.sort(key=lambda x: (-x[0], not x[2]))                  # strongest first; for identical data a species beats its roles
    out, seen = [], set()
    for _w, key, _sp, line in cands:
        if key in seen:                                          # a Pokemon's roles all see the same decisions
            continue
        seen.add(key)
        out.append(line)
        if len(out) >= max_rules:
            break
    return out


def write_all(t: Tally, out_dir: str, min_foe: int = 10, min_pair: int = 5, min_share: float = 0.35) -> List[str]:
    os.makedirs(out_dir, exist_ok=True)
    p1 = os.path.join(out_dir, "patterns.md")
    p2 = os.path.join(out_dir, "playbook-draft.txt")
    open(p1, "w", encoding="utf-8").write(report(t, min_foe, min_pair))
    open(p2, "w", encoding="utf-8").write(draft_rules(t, min_foe, min_pair, min_share))
    return [p1, p2]
