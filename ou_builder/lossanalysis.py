"""Look at a game a bot just lost and say what went wrong, in numbers a mutation can act on.

The agent keeps a trace of its own decisions (agents._trace): for each turn the active Pokemon on both sides and their HP, what
we did, how hard the foe's best known attack would hit us (`threat`, as a fraction of our max HP), and whether the move was an
Explosion, a recovery move, or a setup move. From that we count habits that lose games:

  stayed in while a KO was expected        -> switch more
  switched too much / ping-ponged          -> switch less
  Explosion into a healthy foe             -> explode less
  died holding an unused Explosion         -> explode more
  recovered into big hits (a losing loop)  -> recover earlier / attack instead
  boosted while under pressure             -> less setup
  a very long stalled game                 -> less stalling

`analyze()` returns the diagnosis in words and `nudges`: {parameter: direction}, where direction is in units of that parameter's
typical step (botevo.EVOLVABLE). The caller turns it into a child bot. `team_notes()` does the same for teams: which Pokemon
keep fainting first and which ones never get used.
"""
from __future__ import annotations

from collections import Counter
from typing import Dict, List, Optional


def analyze(trace: List[dict], won: Optional[bool] = False) -> dict:
    """Diagnose one game from our decision trace. Returns {"tags": [...], "text": str, "nudges": {param: units}, "died": [...],
    "unused": [], "stats": {...}}."""
    dec = [t for t in trace if t.get("kind") in ("move", "switch")]
    n = len(dec)
    died = [t.get("fainted") for t in trace if t.get("kind") == "forced" and t.get("fainted")]
    used = {t.get("me") for t in dec if t.get("me")}
    out = {"tags": [], "text": "", "nudges": {}, "died": died, "used": sorted(used), "stats": {"decisions": n}}
    if n == 0:
        out["text"] = "no decisions were recorded"
        return out
    sw = [t for t in dec if t["kind"] == "switch"]
    sw_rate = len(sw) / n
    ping = sum(1 for a, b in zip(dec, dec[1:]) if a["kind"] == "switch" and b["kind"] == "switch")
    stay_threat = [t for t in dec if t["kind"] == "move" and t.get("threat", 0) >= max(0.25, t.get("me_hp", 1) * 0.9)
                   and not t.get("boom") and not t.get("recover")]
    booms = [t for t in dec if t.get("boom")]
    boom_bad = [t for t in booms if t.get("foe_hp", 0) >= 0.7]
    boom_missed = [t for t in dec if t.get("has_boom") and not t.get("boom") and t.get("threat", 0) >= t.get("me_hp", 1) * 0.9
                   and t.get("bench", 0) >= 1]
    rec_loop = [t for t in dec if t.get("recover") and t.get("threat", 0) >= 0.5]
    setup_waste = [t for t in dec if t.get("boost") and t.get("threat", 0) >= 0.4]
    rand = [t for t in dec if t.get("alt")]
    out["stats"].update({"random_plays": len(rand)})
    out["stats"].update({"switch_rate": round(sw_rate, 2), "ping_pong": ping, "stayed_threatened": len(stay_threat),
                         "explosions": len(booms), "explosions_into_healthy": len(boom_bad), "unused_explosion_deaths": len(boom_missed),
                         "recover_loops": len(rec_loop), "setup_under_pressure": len(setup_waste)})
    tags, nudges, bits = [], {}, []

    def add(tag, text, **nud):
        tags.append(tag)
        bits.append(text)
        for k, v in nud.items():
            nudges[k] = nudges.get(k, 0.0) + v

    if won is not False:
        out["text"] = "not a loss"
        return out
    if len(stay_threat) >= 5 and len(stay_threat) >= 0.25 * n and sw_rate < 0.2:
        add("stayed-in", f"stayed in {len(stay_threat)} times while a KO was expected (switched on {sw_rate:.0%} of turns)", switch_bias=1.0)
    if sw_rate > 0.45 or ping >= 3:
        add("too-many-switches", f"switched on {sw_rate:.0%} of turns ({ping} back-to-back switches)", switch_bias=-1.0)
    if boom_bad:
        add("bad-explosion", f"{len(boom_bad)} Explosion(s) into a healthy foe", boom_bias=-1.0)
    elif boom_missed and not booms:
        add("unused-explosion", f"{len(boom_missed)} turns facing a KO with Explosion unused", boom_bias=1.0)
    if len(rec_loop) >= 3:
        add("recover-loop", f"recovered {len(rec_loop)} times into hits of 50%+", recover_below=-1.0, attack_bias=0.5)
    if len(setup_waste) >= 2:
        add("setup-under-pressure", f"set up {len(setup_waste)} times while under pressure", status_bias=-1.0)
    if len(rand) >= 2 and len(rand) >= 0.1 * n:
        ex = rand[0]
        add("random-plays", f"{len(rand)} random variation plays (e.g. {ex.get('name')} instead of {ex.get('alt')})", mixup=-1.0, explore=-1.0)
    if n >= 120:
        add("stalled", f"a {n}-decision game", status_bias=-1.0, attack_bias=1.0)
    if not tags and n <= 20:
        add("fast-loss", f"lost in only {n} decisions", switch_bias=0.5)
    if not tags:
        add("no-pattern", "no clear habit stands out")
    out["tags"], out["nudges"] = tags, nudges
    first = f"; {died[0]} fainted first" if died else ""
    out["text"] = "; ".join(bits) + first
    return out


def team_notes(infos: List[dict], team_species: List[str]) -> dict:
    """infos: the per-loss analysis dicts for one team. Returns {"suspect": species or "", "unused": species or "", "text": str}."""
    first = Counter(i["died"][0] for i in infos if i.get("died"))
    deaths = Counter(s for i in infos for s in i.get("died", []))
    used = Counter(s for i in infos for s in i.get("used", []))
    suspect = first.most_common(1)[0][0] if first else ""
    unused = ""
    if infos:
        idle = [s for s in team_species if used.get(s, 0) <= max(0, len(infos) // 5)]
        unused = idle[0] if idle else ""
    bits = []
    if suspect:
        bits.append(f"{suspect} fainted first in {first[suspect]} of {len(infos)} losses")
    if unused:
        bits.append(f"{unused} barely played")
    return {"suspect": suspect, "unused": unused, "deaths": dict(deaths), "text": "; ".join(bits)}
