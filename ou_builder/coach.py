"""The coach: reads a team and writes a game plan for it, so a bot can play that team consistently without anyone writing a guide.

What it does (no replays needed):
  1. Gives each Pokemon its jobs from its moves (spikes, phaze, cure status, spread status, recover, set up, protect, taunt ...).
  2. Takes the most-used Pokemon from the usage stats and, for each, computes with the damage calculator how every member of the
     team does against it: what it takes from the foe's usual attacks, what it deals back, who is faster.
  3. Turns that into "against X, switch to A, then B" answers and "A can stay in against X".
  4. Writes three files into examples/coach/ : <name>_team.txt, <name>.json (the plan the bot reads) and <name>_guide.txt (the same plan
     as text, in the style of Spenser's guide, so you can read it and change the JSON if you disagree).

The bot that plays it (coachbot.py) uses the plan for switching and the generic job rules for moves; the universal rules (rules.py)
apply too. `python -m ou_builder coach team.txt --name Foo` makes a bot called BotFoo.
"""
from __future__ import annotations

import json
import os
from typing import Dict, List, Optional

from .brain import MonView
from .calc import combatant_from_set
from .dex import Dex
from .ids import to_id
from .sets import parse_team
from .stats_sets import standard_set, threat_combatant

VERSION = 1
SPIKE = {"spikes"}
PHAZE = {"roar", "whirlwind"}
CURE = {"aromatherapy", "healbell"}
STATUS = {"willowisp", "toxic", "thunderwave", "glare", "stunspore", "poisonpowder", "hypnosis", "sleeppowder", "spore", "lovelykiss", "sing"}
RECOVER = {"recover", "softboiled", "milkdrink", "moonlight", "morningsun", "synthesis", "slackoff", "rest", "wish"}
SETUP = {"swordsdance", "dragondance", "calmmind", "bulkup", "curse", "agility", "amnesia"}
PROTECT = {"protect", "detect"}
SPIN = {"rapidspin"}
BOOM = {"explosion", "selfdestruct"}
COUNTER = {"counter", "mirrorcoat"}
CAN_STAY_TAKE = 0.40            # a foe's usual best hit may remove at most this much of a Pokemon for it to "stay in"
SWITCH_MAX_TAKE = 0.60          # never plan to bring something in that the foe's usual best hit takes more than this from


def roles_of(moves: List[str]) -> List[str]:
    ids = {to_id(m) for m in moves}
    out = []
    for name, group in (("spiker", SPIKE), ("phazer", PHAZE), ("cleric", CURE), ("status", STATUS), ("recovery", RECOVER),
                        ("setup", SETUP), ("protect", PROTECT), ("spinner", SPIN), ("boom", BOOM)):
        if ids & group:
            out.append(name)
    if "taunt" in ids:
        out.append("taunter")
    if ids & COUNTER:
        out.append("counter")
    return out


def _view(comb, hp: float = 1.0) -> MonView:
    return MonView(comb, hp_frac=hp, usable_moves=list(comb.moves or []))


def _best_hit(dex, att, dfn, field) -> float:
    from .brain import _dmg
    best = 0.0
    for m in att.usable_moves:
        try:
            if not dex.is_damaging(m):
                continue
        except KeyError:
            continue
        a, _ = _dmg(dex, att, dfn, m, field)
        best = max(best, a)
    return best


def matchups(team_sets, dex: Dex, stats, n_foes: int = 40) -> Dict[str, Dict[str, dict]]:
    """{foe species: {my species id: {take, give, faster, net}}} from the calculator, for the n most used foes."""
    from .calc import Field
    from .brain import _faster
    fld = Field(weather="")
    mine = []
    for s in team_sets:
        try:
            mine.append((to_id(s.species), _view(combatant_from_set(dex, s))))
        except KeyError:
            continue
    out: Dict[str, Dict[str, dict]] = {}
    for e in stats.ranked():
        if len(out) >= n_foes:
            break
        sp = e.name
        if not dex.has_species(sp):
            continue
        atk = threat_combatant(dex, e)
        try:
            dfn = combatant_from_set(dex, standard_set(e))
        except KeyError:
            dfn = None
        if atk is None or dfn is None:
            continue
        foe_att, foe_def = _view(atk), _view(dfn)
        row = {}
        for sid, v in mine:
            take = _best_hit(dex, foe_att, v, fld)
            give = _best_hit(dex, v, foe_def, fld)
            fast = _faster(v, foe_def)
            net = min(1.0, give) - take + (0.15 if fast else 0.0) + (0.25 if take < 0.02 else 0.0)
            row[sid] = {"take": round(take, 3), "give": round(give, 3), "faster": bool(fast), "net": round(net, 3)}
        out[to_id(sp)] = {"_name": sp, **row}
    return out


def build_plan(team_text: str, dex: Dex, stats, name: str, nick: str = "", avatar: str = "", n_foes: int = 40) -> dict:
    sets = parse_team(team_text)
    if len(sets) < 2:
        raise ValueError("the team needs at least two Pokemon")
    mons = {}
    for s in sets:
        mons[to_id(s.species)] = {"species": s.species, "roles": roles_of(s.moves), "moves": [to_id(m) for m in s.moves]}
    table = matchups(sets, dex, stats, n_foes)
    answers, stay = {}, {}
    for fid, row in table.items():
        cand = []
        for sid in mons:
            r = row.get(sid)
            if r is None:
                continue
            cand.append((r["net"], sid, r))
        cand.sort(reverse=True)
        good = [sid for net, sid, r in cand if r["take"] <= SWITCH_MAX_TAKE]
        answers[fid] = {"name": row["_name"], "switch": good[:3],
                        "stay": [sid for net, sid, r in cand if r["take"] <= CAN_STAY_TAKE and r["give"] >= r["take"] * 0.8][:4]}
    key = to_id(name)
    persona = key if key else "coach"
    from .brain import PERSONAS
    if persona in PERSONAS:
        persona = "coach" + persona
    plan = {"version": VERSION, "name": name, "persona": persona, "nick": nick or name, "avatar": avatar,
            "team_file": f"{key}_team.txt", "lead": to_id(sets[0].species), "mons": mons, "answers": answers}
    return plan


def guide_text(plan: dict, matrix: Optional[dict] = None) -> str:
    L = [f"Game plan for {plan['nick']} (written by the coach from the team and the damage calculator).", "",
         "Everything below is read by the bot from " + to_id(plan["name"]) + ".json; edit that file to change the plan.", "",
         "General gameplan:",
         "-Use Protect when it is safe: it scouts moves, wastes the foe's PP and gives status damage another turn.",
         "-Set Spikes early if the team has a spiker (unless the foe has Rapid Spin); status the foe once; keep switching to the best answer.",
         "-Keep as many Pokemon alive as possible.", "", "Each Pokemon and its jobs:"]
    for sid, m in plan["mons"].items():
        L.append(f"-{m['species']}: " + (", ".join(m["roles"]) or "attacker") + "  (" + ", ".join(m["moves"]) + ")")
    L += ["", "Specific enemies (switch-in order, and who can stay in):"]
    for fid, a in plan["answers"].items():
        sw = " or ".join(plan["mons"][s]["species"] for s in a["switch"])
        st = ", ".join(plan["mons"][s]["species"] for s in a["stay"]) or "none"
        if sw:
            L.append(f"{a['name']}: Switch to {sw}. Can stay in: {st}.")
        else:
            L.append(f"{a['name']}: nothing on the team takes its usual hit well; play the best attack and switch only if about to be knocked out.")
    L += ["", "Additional notes (universal rules, shared with every bot):",
          "-No Protect while we are frozen, asleep, burned or poisoned, or against a sleeping or frozen foe.",
          "-No status on a Pokemon that may have Guts or already has a status.",
          "-A frozen or sleeping teammate: switch to a Pokemon with Aromatherapy / Heal Bell and use it.",
          "-After 3 turns in a row of only switching or Protecting, if we have lost more HP than the foe: attack or status.",
          "-No Spikes against a Rapid Spin user.", ""]
    return "\n".join(L)


def write_bot(team_text: str, dex: Dex, stats, name: str, out_dir: str = "", nick: str = "", avatar: str = "",
              n_foes: int = 40) -> dict:
    """Make the plan and write <out_dir>/<name>_team.txt, <name>.json and <name>_guide.txt. Returns the plan."""
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    out_dir = out_dir or os.path.join(here, "examples", "coach")
    os.makedirs(out_dir, exist_ok=True)
    plan = build_plan(team_text, dex, stats, name, nick, avatar, n_foes)
    key = to_id(name)
    with open(os.path.join(out_dir, plan["team_file"]), "w", encoding="utf-8") as fh:
        fh.write(team_text if team_text.endswith("\n") else team_text + "\n")
    with open(os.path.join(out_dir, key + ".json"), "w", encoding="utf-8") as fh:
        json.dump(plan, fh, indent=1)
    with open(os.path.join(out_dir, key + "_guide.txt"), "w", encoding="utf-8") as fh:
        fh.write(guide_text(plan))
    return plan
