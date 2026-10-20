"""Roguelike battles: turn a run's two teams into Showdown teams, let two OUBuilder bots play them on the local server
(format gen3customgame: Gen 3 rules, level 100, no legality checks), and hand back the battle log for the replay viewer."""
from __future__ import annotations

import asyncio
import random
import time
from typing import Callable, Dict, List, Optional

from .ids import to_id

FORMAT = "gen3customgame"
BATTLE_TIMEOUT = 900
EVS = "EVs: 85 HP / 85 Atk / 85 Def / 85 SpA / 85 SpD / 85 Spe"


def mon_text(mon: dict, view_mon: dict, dex, moves: Dict[str, dict]) -> str:
    """One Pokemon as Showdown text. Only the FIRST item of a stack is held in battle."""
    sp = view_mon["showdown"]
    try:
        ability = dex.get_species(sp)["abilities"][0]
    except (KeyError, IndexError):
        ability = ""
    held = view_mon["items"][0]["name"] if view_mon["items"] else ""
    lines = [f"{sp} @ {held}" if held else sp]
    if ability:
        lines.append(f"Ability: {ability}")
    lines += ["Level: 100", EVS, "Serious Nature"]
    lines += [f"- {moves[m['id']]['name']}" for m in mon["moves"]]
    return "\n".join(lines)


def team_text(mons: List[dict], run) -> str:
    out = []
    for m in mons:
        sp = run.by_name[m["name"]]
        vm = {"showdown": sp["showdown"], "items": [run.item_view(i) for i in m["items"]]}
        out.append(mon_text(m, vm, run.dex, run.moves))
    return "\n\n".join(out)


def room_lines(message: str) -> Dict[str, List[str]]:
    """Split one chunk from the server ('>battle-...' header, then protocol lines) into {room: [lines]}."""
    out: Dict[str, List[str]] = {}
    room = None
    for line in message.split("\n"):
        if line.startswith(">"):
            room = line[1:].strip()
        elif room and line.startswith("|") and not line.startswith("|request|") and not line.startswith("|split|"):
            out.setdefault(room, []).append(line)
    return out


async def fight(my_team: str, foe_team: str, dex, persona: str = "greedy", fmt: str = FORMAT, timeout: float = BATTLE_TIMEOUT) -> dict:
    """Play one battle. Returns {won, log, turns}. Needs poke-env and a running local Showdown server."""
    from poke_env import AccountConfiguration
    from .agents import Context, player_class
    from .arena import close_agents
    from .brain import PERSONAS
    Agent = player_class()
    stamp = str(int(time.time()))[-5:]
    agents = []
    for tag, text in (("Hero", my_team), ("Foe", foe_team)):
        ctx = Context(dex, text, None, PERSONAS[persona], random.Random())
        ag = Agent(ctx, label=persona, account_configuration=AccountConfiguration(f"Rogue{tag}{stamp}"[:18], None),
                   battle_format=fmt, team=text, max_concurrent_battles=1)
        agents.append(ag)
    me, foe = agents
    rooms: Dict[str, List[str]] = {}
    orig = me.ps_client._handle_message

    async def tap(message: str):
        try:
            for r, ls in room_lines(message).items():
                rooms.setdefault(r, []).extend(ls)
        except Exception:
            pass
        await orig(message)
    me.ps_client._handle_message = tap
    try:
        await asyncio.wait_for(me.battle_against(foe, n_battles=1), timeout)
    finally:
        await close_agents(agents)
    won = me.n_won_battles >= 1
    log = max(rooms.values(), key=len) if rooms else []
    turns = next((int(l.split("|")[2]) for l in reversed(log) if l.startswith("|turn|")), 0)
    return {"won": won, "log": log, "turns": turns}


def fake_fight(my_team: str, foe_team: str, dex=None, **_) -> dict:
    """A stand-in for tests and for trying the page without a server: a short made-up battle where the first team wins."""
    def first(text):
        name = text.split("\n")[0].split(" @ ")[0].strip()
        return name
    a, b = first(my_team), first(foe_team)
    log = ["|player|p1|RogueHero00000|1|", "|player|p2|RogueFoe00000|2|", "|gametype|singles", "|gen|3", "|start",
           f"|switch|p1a: {a}|{a}, L100|100/100", f"|switch|p2a: {b}|{b}, L100|100/100", "|turn|1",
           f"|move|p1a: {a}|Tackle|p2a: {b}", f"|-damage|p2a: {b}|55/100", f"|move|p2a: {b}|Tackle|p1a: {a}",
           f"|-damage|p1a: {a}|70/100", "|turn|2", f"|move|p1a: {a}|Tackle|p2a: {b}", f"|-damage|p2a: {b}|0 fnt",
           f"|faint|p2a: {b}", "|win|RogueHero00000"]
    return {"won": True, "log": log, "turns": 2}
