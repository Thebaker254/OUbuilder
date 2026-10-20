"""Long-term plan layer: looks at the WHOLE position (our team, what we have scouted of theirs, how much is still hidden) and
turns it into a few goals that are re-worked from scratch every turn. It does not pick moves; it nudges the scores the ordinary
brain already worked out, so a plan can never leave us without a legal action.

The ideas, in the order they are worked out:

 1. KEY POKEMON. A fast, hard-hitting Pokemon (Jolteon, Aerodactyl, Gengar, Starmie, Moltres ...) is worth far more than its HP bar says,
    because once the foe's team is known it can come in, outspeed and knock out most of what is left. For each of ours we count how
    many of the foes we have seen it outspeeds and knocks out (full credit), or would knock out after one chip (part credit), and
    give unseen foes a modest prior. Teams that play a stalling game (recovery, status, bulk) lean on this far less.
    A Pokemon that is the ONLY answer to a dangerous foe (the only one that survives it and hurts it) is key too.
 2. THREATS. The foes we have seen that beat a key Pokemon (they outspeed and knock it out, or it cannot beat them).
    Those are what the rest of the team should chip, weaken, paralyse or trade with.
 3. PHASE. "scout": two or more foes are still hidden, so do not trade Pokemon away for nothing; "weaken": the team is known and
    a threat to a key Pokemon is still healthy, so remove it with the others; "sweep": nothing healthy beats a key Pokemon, so
    bring it in on a free turn and clean up.
 4. NUDGES. Keep a key Pokemon out of trades (no Explosion, no staying in to be knocked out, no switching it into a hit), use
    cheaper Pokemon as the switch fodder, prefer attacks and status on the threats, and when the coast is clear bring the key
    Pokemon in where it outspeeds and knocks out. 'Do not trade without scouting' applies to everything, not just key Pokemon.

`persona.plan` scales every nudge (0 = off, 1 = normal)."""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Dict, List, Optional, Tuple

from .ids import to_id

BOOMS = {"explosion", "selfdestruct"}
CRIPPLING = {"thunderwave", "glare", "stunspore", "willowisp", "spore", "sleeppowder", "hypnosis", "lovelykiss", "sing", "toxic"}
RECOVERY = {"recover", "softboiled", "milkdrink", "moonlight", "morningsun", "synthesis", "slackoff", "rest", "wish"}
STALLY = RECOVERY | {"protect", "detect", "toxic", "leechseed", "roar", "whirlwind", "haze", "spikes", "healbell", "aromatherapy"}
KEY_MIN = 0.40              # worth at which a Pokemon is treated as key
PRIOR_UNSEEN = 0.35         # credit given to a foe we have not seen yet
SIDE_SCALE_STALL = 0.35     # how much of the sweeper idea a stalling team uses


@dataclass
class Plan:
    style: str = "offense"                    # "offense" | "stall"
    phase: str = "scout"                      # "scout" | "weaken" | "sweep"
    unseen: int = 0
    worth: Dict[str, float] = field(default_factory=dict)       # species id -> key worth (0..1), only for ours
    role: Dict[str, str] = field(default_factory=dict)          # species id -> "sweeper" | "only answer to X"
    threats: Dict[str, float] = field(default_factory=dict)     # foe species id -> how much it matters (worth of the keys it beats)
    beats: Dict[Tuple[str, str], bool] = field(default_factory=dict)   # (foe id, ours id) -> foe beats ours
    note: str = ""

    def key_ids(self) -> List[str]:
        return [k for k, v in sorted(self.worth.items(), key=lambda kv: -kv[1]) if v >= KEY_MIN]


# --------------------------------------------------------------------------- numbers

class _Calc:
    """Damage numbers for one decision, each computed once."""

    def __init__(self, sit, dex):
        from .brain import _dmg, _faster, _field
        self.sit, self.dex, self._dmg, self._faster, self.fld = sit, dex, _dmg, _faster, _field(sit)
        self.cache: Dict[tuple, Tuple[float, float]] = {}

    def moves_of(self, v, active_foe: bool = False) -> List[str]:
        ms = list(v.usable_moves or v.comb.moves or [])
        if active_foe:
            for m in (self.sit.foe_used or ()):
                if m not in {to_id(x) for x in ms}:
                    ms.append(m)
        return ms

    def hit(self, att, dfn, active_foe: bool = False) -> Tuple[float, float]:
        """(best average, best max) fraction of dfn's max HP that att's damaging moves do."""
        key = (id(att), id(dfn), active_foe)
        if key in self.cache:
            return self.cache[key]
        best, mx = 0.0, 0.0
        for m in self.moves_of(att, active_foe):
            try:
                if self.dex.get_move(m)["category"] == "Status":
                    continue
            except KeyError:
                continue
            if to_id(m) in BOOMS:
                continue
            a, x = self._dmg(self.dex, att, dfn, m, self.fld)
            best, mx = max(best, a), max(mx, x)
        self.cache[key] = (best, mx)
        return best, mx

    def faster(self, a, b) -> bool:
        return self._faster(a, b) is True


def _team(sit) -> list:
    return [m for m in [sit.me] + list(sit.bench) if m.hp_frac > 0]


def _foes(sit) -> list:
    return [sit.foe] + [f for f in (sit.foe_bench or []) if f.hp_frac > 0]


def team_style(team, dex) -> str:
    """'stall' when most of the team recovers, protects or spreads status and hits softly; otherwise 'offense'."""
    if not team:
        return "offense"
    stally = 0
    for m in team:
        ids = {to_id(x) for x in (m.comb.moves or m.usable_moves or [])}
        if len(ids & STALLY) >= 2 or ids & RECOVERY:
            stally += 1
    return "stall" if stally * 2 > len(team) else "offense"


def analyze(sit, dex) -> Plan:
    cal = _Calc(sit, dex)
    team, foes = _team(sit), _foes(sit)
    unseen = max(0, sit.foe_bench_alive - len(sit.foe_bench or []))
    plan = Plan(style=team_style(team, dex), unseen=unseen)
    if not team:
        return plan
    scale = SIDE_SCALE_STALL if plan.style == "stall" else 1.0
    n_all = len(foes) + unseen
    for m in team:
        mid = to_id(m.comb.species)
        credit = 0.0
        for f in foes:
            if not cal.faster(m, f):
                continue
            _, mx = cal.hit(m, f, f is sit.foe)
            need = max(0.05, min(1.0, f.hp_frac))
            credit += 1.0 if mx >= need else 0.6 if mx >= 0.4 else 0.25 if mx >= 0.25 else 0.0
        credit += PRIOR_UNSEEN * unseen
        hp = m.hp_frac * (0.5 if m.status in ("slp", "frz") else 1.0)
        plan.worth[mid] = scale * hp * credit / max(1, n_all)
        if plan.worth[mid] >= KEY_MIN:
            plan.role[mid] = "sweeper"
    # the only answer to a foe that wrecks the team
    for f in foes:
        if f.hp_frac < 0.3:
            continue
        hits = sum(1 for m in team if cal.hit(f, m, f is sit.foe)[1] >= m.hp_frac * 0.5)
        if hits * 2 < len(team):
            continue
        checkers = []
        for m in team:
            tk_avg, tk_mx = cal.hit(f, m, f is sit.foe)
            gv_avg, gv_mx = cal.hit(m, f, f is sit.foe)
            ok = tk_mx < m.hp_frac * 0.9 and (gv_avg >= 0.35 or (cal.faster(m, f) and gv_mx >= f.hp_frac))
            if ok:
                checkers.append(m)
        if len(checkers) == 1:
            mid = to_id(checkers[0].comb.species)
            if plan.worth.get(mid, 0.0) < 0.6:
                plan.worth[mid] = 0.6
                plan.role[mid] = "only answer to " + to_id(f.comb.species)
    # which foes beat a key Pokemon
    keys = [m for m in team if plan.worth.get(to_id(m.comb.species), 0.0) >= KEY_MIN]
    for f in foes:
        fid = to_id(f.comb.species)
        for m in team:
            mid = to_id(m.comb.species)
            f_mx = cal.hit(f, m, f is sit.foe)[1]
            m_mx = cal.hit(m, f, f is sit.foe)[1]
            m_first = cal.faster(m, f)
            f_first = cal.faster(f, m)
            m_kos = m_mx >= f.hp_frac
            beats = f_mx >= m.hp_frac and ((f_first and not (m_first and m_kos)) or (not m_kos))
            plan.beats[(fid, mid)] = beats
        for m in keys:
            if plan.beats[(fid, to_id(m.comb.species))]:
                plan.threats[fid] = max(plan.threats.get(fid, 0.0), plan.worth[to_id(m.comb.species)])
    if unseen >= 2:
        plan.phase = "scout"
    else:
        healthy = [f for f in foes if f.hp_frac > 0.3 and to_id(f.comb.species) in plan.threats]
        plan.phase = "weaken" if healthy else "sweep"
    kn = plan.key_ids()
    plan.note = (f"{plan.phase}" + (f", key: {', '.join(kn[:2])}" if kn else ", no key mon")
                 + (f", {unseen} foe(s) unseen" if unseen else ""))
    return plan


# --------------------------------------------------------------------------- nudges

def apply(ranked: List, sit, dex, mem=None, persona=None) -> List:
    """Return `ranked` with the plan's nudges added (re-sorted). Anything that goes wrong returns the list unchanged."""
    k = float(getattr(persona, "plan", 1.0) if persona is not None else 1.0)
    if not ranked or k <= 0:
        return ranked
    try:
        plan = analyze(sit, dex)
        cal = _Calc(sit, dex)
        out = _nudge(ranked, sit, dex, plan, cal, k)
    except Exception:
        return ranked
    try:
        if mem is not None:
            mem.plan_note = plan.note
    except Exception:
        pass
    return out


def _nudge(ranked, sit, dex, plan: Plan, cal: _Calc, k: float):
    me, foe = sit.me, sit.foe
    mid, fid = to_id(me.comb.species), to_id(foe.comb.species)
    worth = plan.worth
    my_w = worth.get(mid, 0.0)
    my_key = my_w >= KEY_MIN
    f_mx_on_me = cal.hit(foe, me, True)[1]
    m_avg, m_mx = cal.hit(me, foe, True)
    first = cal.faster(me, foe)
    kos_first = first and m_mx >= foe.hp_frac
    endangered = my_key and plan.beats.get((fid, mid), False) and not kos_first
    threat_w = plan.threats.get(fid, 0.0)
    out = []
    for a in ranked:
        s, tags = 0.0, []
        if a.kind == "move":
            m = to_id(a.name)
            if m in BOOMS:
                if my_key:
                    s -= 1.5 * my_w; tags.append("keep key mon")
                else:
                    bavg, bmx = cal._dmg(dex, me, foe, a.name, cal.fld)
                    if threat_w and bmx >= foe.hp_frac * 0.9:
                        s += 0.5 * threat_w; tags.append("boom removes a threat to a key mon")
                    elif plan.unseen >= 2 and not (me.hp_frac < 0.25):
                        s -= 0.12 * min(4, plan.unseen); tags.append("scout before trading")
            elif endangered and m not in BOOMS:
                try:
                    dmg_move = dex.get_move(a.name)["category"] != "Status"
                except KeyError:
                    dmg_move = True
                if not (dmg_move and first and cal._dmg(dex, me, foe, a.name, cal.fld)[1] >= foe.hp_frac):
                    s -= 0.35 * my_w; tags.append("key mon is in danger")
            if threat_w and not my_key:
                try:
                    mdata = dex.get_move(a.name)
                    cat = mdata["category"]
                except KeyError:
                    cat = "Status"
                if cat != "Status" and m not in BOOMS:
                    avg, _ = cal._dmg(dex, me, foe, a.name, cal.fld)
                    s += 0.6 * threat_w * avg; tags.append("wear down a threat to a key mon")
                elif m in CRIPPLING and not foe.status and not foe.substitute:
                    s += 0.2 * threat_w; tags.append("cripple a threat to a key mon")
            if my_key and plan.phase == "sweep" and kos_first and m not in BOOMS:
                s += 0.15
        else:
            b = next((x for x in sit.bench if to_id(x.comb.species) == to_id(a.name)), None)
            if b is not None:
                bid = to_id(b.comb.species)
                bw = worth.get(bid, 0.0)
                take_avg, take_mx = cal.hit(foe, b, True)
                give_avg, give_mx = cal.hit(b, foe, True)
                b_first = cal.faster(b, foe)
                safe = take_mx < b.hp_frac * 0.6 and not plan.beats.get((fid, bid), False)
                if bw >= KEY_MIN:
                    if safe and b_first and give_mx >= foe.hp_frac and plan.phase != "scout":
                        s += 0.7 * bw; tags.append(f"bring in {bid}: outspeeds and KOs")
                    elif take_mx >= b.hp_frac * 0.95 or plan.beats.get((fid, bid), False):
                        s -= 0.9 * bw; tags.append(f"{bid} is key: do not feed it to {fid}")
                    elif not safe:
                        s -= 0.4 * bw; tags.append(f"{bid} is key: entering would cost too much HP")
                    elif plan.phase == "scout" and take_avg > 0.25:
                        s -= 0.5 * bw; tags.append("keep it hidden")
                else:
                    if safe and threat_w and give_avg >= 0.3:
                        s += 0.4 * threat_w; tags.append(f"{bid} handles {fid}, a threat to a key mon")
                    if endangered and take_mx < b.hp_frac * 0.6:
                        s += 0.6 * my_w; tags.append("save the key mon, use a cheaper one")
        if s:
            a = replace(a, score=a.score + s * k, why=(a.why + " [plan: " + "; ".join(tags) + "]").strip())
        out.append(a)
    out.sort(key=lambda x: -x.score)
    return out


def forced_bonus(sit, dex, persona, b) -> float:
    """Extra score for bringing `b` in after a faint (added to the ordinary forced-switch score)."""
    k = float(getattr(persona, "plan", 1.0) or 0.0)
    if k <= 0:
        return 0.0
    try:
        plan = analyze(sit, dex)
        cal = _Calc(sit, dex)
        bid, fid = to_id(b.comb.species), to_id(sit.foe.comb.species)
        bw = plan.worth.get(bid, 0.0)
        take_avg, take_mx = cal.hit(sit.foe, b, True)
        give_avg, give_mx = cal.hit(b, sit.foe, True)
        s = 0.0
        if bw >= KEY_MIN:
            beaten = plan.beats.get((fid, bid), False)
            if cal.faster(b, sit.foe) and give_mx >= sit.foe.hp_frac and not beaten:
                s += 0.8 * bw                                  # a free turn in front of something it outspeeds and KOs
            elif beaten or take_mx >= b.hp_frac * 0.6:
                s -= 0.9 * bw
            elif plan.phase != "sweep":
                s -= 0.2 * bw
        elif plan.threats.get(fid, 0.0) and take_mx < b.hp_frac * 0.6 and give_avg >= 0.3:
            s += 0.4 * plan.threats[fid]
        return s * k
    except Exception:
        return 0.0
