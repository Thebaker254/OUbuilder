"""Parse a Pokemon Showdown replay (the saved .html or the raw battle log) into a
structured summary: who led, what fainted when and to what, damage taken by cause,
hazards, and what the opponent revealed. Works for any game, either side."""
from __future__ import annotations

import html
import json
import re
from collections import defaultdict


def extract_log(text: str) -> str:
    m = re.search(r'<script[^>]*class="battle-log-data"[^>]*>(.*?)</script>', text, re.S)
    if m:
        text = html.unescape(m.group(1))
    return text.replace("\\/", "/")


def _hp_pct(s: str):
    s = s.split(" ")[0]
    if "/" not in s:
        return None
    a, b = s.split("/", 1)
    try:
        a, b = float(a), float(b)
    except ValueError:
        return None
    return 100.0 * a / b if b else None


def _kv(parts):
    """[from]/[of] tags -> dict."""
    out = {}
    for p in parts:
        m = re.match(r"\[(\w+)\]\s*(.*)", p)
        if m:
            out[m.group(1)] = m.group(2)
    return out


def parse_replay(text: str, me: str = "") -> dict:
    log = extract_log(text)
    S = {"players": {}, "winner": None, "turns": 0, "leads": {}, "faints": [], "events": [],
         "hazards": [], "switches": defaultdict(int)}
    nick = {}                      # (side, nick) -> species
    active = {}                    # side -> species
    hp = {}                        # (side, species) -> pct
    last_move = {}                 # side -> move name
    taken = defaultdict(lambda: defaultdict(float))   # (side, species) -> cause -> % of max HP
    last_cause = {}
    used = defaultdict(lambda: defaultdict(int))      # (side, species) -> move -> count
    reveals = defaultdict(lambda: {"items": set(), "abilities": set()})
    status = defaultdict(list)
    crits_on = defaultdict(int)
    wasted = defaultdict(lambda: defaultdict(int))     # attacker side -> move -> times it hit an immunity
    turn = 0

    def species_of(ref):
        side = ref[:2]
        n = ref.split(": ", 1)[1] if ": " in ref else ref
        return side, nick.get((side, n), n)

    for line in log.splitlines():
        if not line.startswith("|"):
            continue
        p = line[1:].split("|")
        k = p[0]
        if k == "player" and len(p) >= 3:
            S["players"][p[1]] = {"name": p[2], "rating": p[4] if len(p) > 4 and p[4] else ""}
        elif k == "turn":
            turn = int(p[1])
            S["turns"] = turn
        elif k in ("switch", "drag") and len(p) >= 4:
            side, n = p[1][:2], p[1].split(": ", 1)[1]
            sp = p[2].split(",")[0]
            nick[(side, n)] = sp
            first = side not in active
            active[side] = sp
            pct = _hp_pct(p[3])
            if pct is not None:
                hp[(side, sp)] = pct
            if first:
                S["leads"][side] = sp
            elif k == "switch":
                S["switches"][side] += 1
            S["events"].append((turn, f"{side} {'led' if first else 'sent out'} {sp}"))
        elif k == "move" and len(p) >= 3:
            side, sp = species_of(p[1])
            used[(side, sp)][p[2]] += 1
            last_move[side] = p[2]
            S["events"].append((turn, f"{side} {sp} used {p[2]}"))
        elif k == "-damage" and len(p) >= 3:
            side, sp = species_of(p[1])
            new = _hp_pct(p[2])
            tags = _kv(p[3:])
            old = hp.get((side, sp), 100.0)
            if new is None:
                new = 0.0
            cause = tags.get("from") or last_move.get("p2" if side == "p1" else "p1", "?")
            taken[(side, sp)][cause] += max(0.0, old - new)
            last_cause[(side, sp)] = cause
            hp[(side, sp)] = new
        elif k == "-heal" and len(p) >= 3:
            side, sp = species_of(p[1])
            pct = _hp_pct(p[2])
            tags = _kv(p[3:])
            if pct is not None:
                hp[(side, sp)] = pct
            m = re.match(r"item:\s*(.*)", tags.get("from", ""))
            if m:
                reveals[(side, sp)]["items"].add(m.group(1))
        elif k == "faint" and len(p) >= 2:
            side, sp = species_of(p[1])
            S["faints"].append({"turn": turn, "side": side, "species": sp,
                                "cause": last_cause.get((side, sp), "?")})
            hp[(side, sp)] = 0.0
            S["events"].append((turn, f"{side} {sp} fainted"))
        elif k == "-sidestart" and len(p) >= 3:
            S["hazards"].append({"turn": turn, "side": p[1][:2], "hazard": p[2].replace("move: ", "")})
        elif k in ("-item", "-enditem") and len(p) >= 3:
            side, sp = species_of(p[1])
            reveals[(side, sp)]["items"].add(p[2])
        elif k == "-ability" and len(p) >= 3:
            side, sp = species_of(p[1])
            reveals[(side, sp)]["abilities"].add(p[2])
        elif k == "-status" and len(p) >= 3:
            side, sp = species_of(p[1])
            status[(side, sp)].append((turn, p[2]))
        elif k == "-immune" and len(p) >= 2:
            atk = "p2" if p[1][:2] == "p1" else "p1"
            wasted[atk][last_move.get(atk, "?")] += 1
        elif k == "-crit" and len(p) >= 2:
            crits_on[p[1][:2]] += 1
        elif k == "win" and len(p) >= 2:
            S["winner"] = p[1]
        elif k == "tie":
            S["winner"] = "tie"

    names = {s: v["name"] for s, v in S["players"].items()}
    us = next((s for s, n in names.items() if me and (n.lower() == me.lower() or (me.lower().startswith("bot") and n.lower().startswith(me.lower())))), "p1")
    them = "p2" if us == "p1" else "p1"

    def mons(side):
        keys = {k for k in list(used) + list(taken) + list(hp) if k[0] == side}
        out = {}
        for (sd, sp) in sorted(keys, key=lambda x: x[1]):
            fa = [f for f in S["faints"] if f["side"] == sd and f["species"] == sp]
            out[sp] = {"moves": dict(used.get((sd, sp), {})),
                       "taken": {c: round(v, 1) for c, v in sorted(taken.get((sd, sp), {}).items(), key=lambda kv: -kv[1])},
                       "fainted_turn": fa[0]["turn"] if fa else None,
                       "killed_by": fa[0]["cause"] if fa else None,
                       "final_hp_pct": round(hp.get((sd, sp), 100.0), 1),
                       "items": sorted(reveals.get((sd, sp), {}).get("items", [])),
                       "abilities": sorted(reveals.get((sd, sp), {}).get("abilities", [])),
                       "status": status.get((sd, sp), [])}
        return out

    won = S["winner"] and names.get(us, "").lower() == S["winner"].lower()
    return {"us": names.get(us), "them": names.get(them),
            "ratings": {names[s]: v["rating"] for s, v in S["players"].items()},
            "winner": S["winner"], "we_won": bool(won), "turns": S["turns"],
            "leads": {names.get(s, s): sp for s, sp in S["leads"].items()},
            "our_mons": mons(us), "their_mons": mons(them),
            "faints": [{**f, "who": names.get(f["side"], f["side"])} for f in S["faints"]],
            "hazards": [{**h, "who": names.get(h["side"], h["side"])} for h in S["hazards"]],
            "switches": {names.get(s, s): n for s, n in S["switches"].items()},
            "crits_against": {names.get(s, s): n for s, n in crits_on.items()},
            "into_immunities": {names.get(s, s): dict(v) for s, v in wasted.items()},
            "events": S["events"]}


def render_review(r: dict) -> str:
    out = [f"# Replay review: {r['us']} vs {r['them']}", "",
           f"Result: **{'WIN' if r['we_won'] else 'LOSS'}** in {r['turns']} turns "
           f"(winner: {r['winner']}). Ratings: {r['ratings']}.", f"Leads: {r['leads']}", ""]
    out.append("## Faints, in order")
    for f in r["faints"]:
        out.append(f"- turn {f['turn']}: {f['who']}'s {f['species']} (last hit: {f['cause']})")
    out += ["", "## Hazards"]
    out += [f"- turn {h['turn']}: {h['hazard']} on {h['who']}'s side" for h in r["hazards"]] or ["- none"]
    for title, key in (("Our team", "our_mons"), ("Opponent (what was revealed)", "their_mons")):
        out += ["", f"## {title}"]
        for sp, m in r[key].items():
            moves = ", ".join(f"{k} x{v}" for k, v in m["moves"].items()) or "-"
            taken = ", ".join(f"{k} {v:.0f}%" for k, v in list(m["taken"].items())[:4]) or "-"
            end = f"fainted turn {m['fainted_turn']}" if m["fainted_turn"] else f"ended at {m['final_hp_pct']:.0f}%"
            extra = ""
            if m["items"] or m["abilities"]:
                extra = f"; revealed {', '.join(m['items'] + m['abilities'])}"
            out.append(f"- **{sp}**: {end}. Moves: {moves}. Damage taken by source: {taken}{extra}")
    out += ["", f"Switches: {r['switches']}. Crits against: {r['crits_against']}.",
            f"Moves used into an immunity: {r['into_immunities']}."]
    return "\n".join(out) + "\n"


def review_to_json(r: dict) -> str:
    return json.dumps(r, indent=1, default=list)


def opponent_team_text(r: dict) -> str:
    """A PARTIAL export of the opponent's team from what the replay revealed (no EVs, no
    natures; only moves seen). Good as a rough sparring partner, not as an exact set."""
    blocks = []
    for sp, m in r["their_mons"].items():
        head = sp + (f" @ {m['items'][0]}" if m["items"] else "")
        lines = [head]
        ab = [a for a in m["abilities"] if a]
        if ab:
            lines.append(f"Ability: {ab[0]}")
        lines += [f"- {mv}" for mv in list(m["moves"])[:4]]
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks) + "\n"
