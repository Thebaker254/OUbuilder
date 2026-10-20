"""The Pokemon Emerald trainer AI, run as the cartridge runs it.

The three scripts of the Battle Frontier / Battle Factory Brain flag set - Basic (CHECK_BAD_MOVE), Strong (TRY_TO_FAINT) and Expert
(CHECK_VIABILITY) - are the game's own script file (pret/pokeemerald data/battle_ai_scripts.s, compiled into emerald_ai.json by
scripts/build_emerald_ai.py). This module is the interpreter for the script commands (battle_ai_script_commands.c) plus the bridge from
this project's battle state to the game's: it answers "what is the target's Defense stage", "is the target faster", "what is the type
effectiveness" and so on, and runs every usable move through every script, exactly as the game does:

    score[move] = 100 ; for each script in (Basic, Strong, Expert): run it for that move, adding what `score` commands say (never below 0)

Because the scripts are the real ones, every move in the game gets the rules the game gives it (each move has an effect id in
battle_moves.h and the scripts branch on that), including the ones nobody remembers.

Things the game knows that this project does not, and what is done instead (all of them make the bot slightly less informed, never more):
  * the target's ability is guessed like the game guesses it (one ability: that one; two: a coin flip, re-rolled at each question),
    unless it is a trapping ability;
  * the target's held item is unknown (hold effect 0); the user's own item is known;
  * Reflect / Light Screen / Safeguard / Mist, confusion, Leech Seed, Taunt, Encore, Disable, Yawn, Perish Song are not tracked by this
    project's battle state, so the scripts see them as absent (Spikes layers, status, stat stages, HP, weather, last moves are tracked);
  * Hidden Power is Normal type with power 1 in the game's table, and the AI scripts treat it that way (as the cartridge does);
  * gender is unknown (treated as genderless), so the scripts never spend Attract.
Cartridge quirks kept on purpose: `get_weather` keeps its previous result when there is no weather; a STAB neutral hit reads as
60 in the effectiveness check (so "neutral" never matches it); the dual-type immunity glitch (an immune type listed before another
non-neutral type makes the AI think the move works) follows the type chart order of the game's table.
"""
from __future__ import annotations

import json
import os
import random
from typing import Dict, List, Optional

from .ids import to_id

_DATA = None
_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "emerald_ai.json")
SCRIPTS = ("AI_CheckBadMove", "AI_TryToFaint", "AI_CheckViability")      # Basic, Strong, Expert
IGNORED_POWER_EFFECTS = ("EFFECT_EXPLOSION", "EFFECT_DREAM_EATER", "EFFECT_RAZOR_WIND", "EFFECT_SKY_ATTACK", "EFFECT_RECHARGE",
                         "EFFECT_SKULL_BASH", "EFFECT_SOLAR_BEAM", "EFFECT_SPIT_UP", "EFFECT_FOCUS_PUNCH", "EFFECT_SUPERPOWER",
                         "EFFECT_ERUPTION", "EFFECT_OVERHEAT")
HOLD = {"leftovers": "LEFTOVERS", "choiceband": "CHOICE_BAND", "lumberry": "CURE_STATUS", "chestoberry": "CURE_SLP",
        "sitrusberry": "RESTORE_HP", "oranberry": "RESTORE_HP", "lightball": "LIGHT_BALL", "thickclub": "THICK_CLUB",
        "machobrace": "MACHO_BRACE", "brightpowder": "EVASION_UP", "laxincense": "EVASION_UP",
        "figyberry": "CONFUSE_SPICY", "wikiberry": "CONFUSE_DRY", "magoberry": "CONFUSE_SWEET", "aguavberry": "CONFUSE_BITTER",
        "iapapaberry": "CONFUSE_SOUR"}
STAT_KEYS = {"atk": "STAT_ATK", "def": "STAT_DEF", "spe": "STAT_SPEED", "spa": "STAT_SPATK", "spd": "STAT_SPDEF",
             "accuracy": "STAT_ACC", "evasion": "STAT_EVASION"}
STATUS1 = {"slp": "STATUS1_SLEEP", "psn": "STATUS1_POISON", "brn": "STATUS1_BURN", "par": "STATUS1_PARALYSIS",
           "frz": "STATUS1_FREEZE", "tox": "STATUS1_TOXIC_POISON"}


def data() -> Optional[dict]:
    """The compiled game data, or None when emerald_ai.json is missing (the caller then uses the older hand-written rules)."""
    global _DATA
    if _DATA is None:
        try:
            with open(_PATH, encoding="utf-8") as fh:
                d = json.load(fh)
            d["moves"] = {int(k): v for k, v in d["moves"].items()}
            d["ability_ids"] = {k[8:].replace("_", "").lower(): v for k, v in d["const"].items() if k.startswith("ABILITY_")}
            d["type_ids"] = {k[5:].lower(): v for k, v in d["const"].items()
                             if k.startswith("TYPE_") and not k.startswith(("TYPE_MUL", "TYPE_EFFECT"))}
            _DATA = d
        except (OSError, ValueError, KeyError):
            _DATA = False
    return _DATA or None


def game_move(mid: str) -> Optional[int]:
    """Game move id for a Showdown move id (every Hidden Power is MOVE_HIDDEN_POWER)."""
    d = data()
    mid = to_id(mid)
    if mid.startswith("hiddenpower"):
        mid = "hiddenpower"
    return d["move_ids"].get(mid) if d else None


class Mon:
    """One battler as the scripts see it."""

    def __init__(self):
        self.types = [0, 0]
        self.hp_pct = 100
        self.status1 = 0
        self.status2 = 0
        self.status3 = 0
        self.stages = [6] * 8
        self.ability = 0
        self.abilities: List[int] = []
        self.hold = 0
        self.level = 100
        self.moves: List[int] = []
        self.used: List[int] = []
        self.last_move = 0
        self.first_turn = 0
        self.protect_uses = 0


class Run:
    """Everything one scoring pass needs: the two battlers, the field, the dice."""

    def __init__(self, sit, dex, rng: random.Random, d: dict):
        from .brain import _faster, _field
        self.sit, self.dex, self.rng, self.d = sit, dex, rng, d
        self.c = d["const"]
        self.fld = _field(sit)
        self.user = self._mon(sit.me, True)
        self.target = self._mon(sit.foe, False)
        self.fr = 0                                             # funcResult
        self.faster = _faster(sit.me, sit.foe)
        self.slots = list(sit.me.usable_moves)[:4]
        self.rolls = [100 - rng.randrange(16) for _ in range(4)]
        self.pc = 0
        self.stack: List[int] = []
        self.idx = 0
        self.considered = 0
        self.score = [100] * 4
        self.done = False
        self._dmg_cache: Dict[tuple, float] = {}

    # ------------------------------------------------------------------ state bridge
    def _tid(self, name: str) -> int:
        return self.d["type_ids"].get(to_id(name), self.c.get("TYPE_MYSTERY", 9))

    def _mon(self, view, is_user: bool) -> Mon:
        m = Mon()
        c = view.comb
        ts = [self._tid(t) for t in (c.types or [])][:2] or [self.c.get("TYPE_MYSTERY", 9)]
        m.types = [ts[0], ts[-1]]
        m.hp_pct = max(0, min(100, int(view.hp_frac * 100)))
        m.level = c.level
        if view.status in STATUS1:
            m.status1 = self.c.get(STATUS1[view.status], 0)
            if view.status == "slp":
                m.status1 = 2
        if getattr(view, "substitute", False):
            m.status2 |= self.c.get("STATUS2_SUBSTITUTE", 0)
        for k, v in (view.boosts or {}).items():
            if k in STAT_KEYS:
                m.stages[self.c[STAT_KEYS[k]]] = max(0, min(12, 6 + int(v)))
        ab = self.d["ability_ids"].get(to_id(c.ability or ""), 0)
        m.ability = ab
        if is_user:
            m.hold = self.c.get("HOLD_EFFECT_" + HOLD.get(to_id(c.item or ""), "NONE"), 0)
            m.moves = [game_move(x) or 0 for x in (view.usable_moves or [])][:4]
            m.last_move = game_move(self.sit.my_last_move) or 0
            m.first_turn = 2 if not self.sit.my_last_move else 0
        else:
            m.moves = []
            m.used = [game_move(x) for x in (self.sit.foe_used or ()) if game_move(x)]
            m.last_move = game_move(getattr(self.sit, "foe_last_move", "")) or 0
            m.first_turn = 2 if not getattr(self.sit, "foe_last_move", "") else 0
            try:
                sp = self.dex.get_species(c.species)
                m.abilities = [self.d["ability_ids"].get(to_id(a), 0) for a in (sp.get("abilities") or [])][:2]
            except Exception:
                m.abilities = [ab] if ab else []
        return m

    def _stage(self, mon: Mon, stat: int) -> int:
        return mon.stages[stat]

    # ------------------------------------------------------------------ the game's formulas
    def gm(self, mv: int) -> dict:
        return self.d["moves"].get(mv, {})

    def effect_of(self, mv: int) -> int:
        return self.gm(mv).get("effect", 0)

    def type_calc(self, mv: int) -> int:
        """gBattleMoveDamage after TypeCalc, starting from 40 (what the effectiveness commands read), mapped to the AI_EFFECTIVENESS values."""
        gm = self.gm(mv)
        mtype = gm.get("type", 0)
        dmg = 40
        if mtype in self.user.types:
            dmg = dmg * 15 // 10
        levit = self.c.get("ABILITY_LEVITATE", -1)
        t = self.target
        real_ab = t.ability or (t.abilities[0] if len(t.abilities) == 1 else 0)
        if not (real_ab == levit and mtype == self.c["TYPE_GROUND"]):
            chart = self.d["type_chart"]
            i = 0
            end, fores = self.c["TYPE_ENDTABLE"], self.c["TYPE_FORESIGHT"]
            while i + 2 < len(chart) and chart[i] != end:
                if chart[i] == fores:
                    i += 3
                    continue
                if chart[i] == mtype:
                    if chart[i + 1] == t.types[0]:
                        dmg = dmg * chart[i + 2] // 10
                        if dmg == 0 and chart[i + 2] != 0:
                            dmg = 1
                    if chart[i + 1] == t.types[1] and t.types[0] != t.types[1]:
                        dmg = dmg * chart[i + 2] // 10
                        if dmg == 0 and chart[i + 2] != 0:
                            dmg = 1
                i += 3
        return {120: 80, 240: 160, 30: 20, 15: 10}.get(dmg, dmg)

    def hit_fraction(self, slot: int) -> float:
        """Full-roll damage of the user's move in `slot` as a fraction of the target's max HP (AI_CalcDmg x TypeCalc, no crit)."""
        key = slot
        if key in self._dmg_cache:
            return self._dmg_cache[key]
        from .brain import _dmg
        try:
            _, mx = _dmg(self.dex, self.sit.me, self.sit.foe, self.slots[slot], self.fld)
        except Exception:
            mx = 0.0
        self._dmg_cache[key] = mx
        return mx

    def can_faint(self, slot: int) -> bool:
        gm = self.gm(self.considered)
        if gm.get("power", 0) < 2:
            return False
        mx = max(1, int(self.sit.foe.comb.stats.get("hp", 300)))
        dmg = max(1, int(self.hit_fraction(slot) * mx * self.rolls[slot] / 100.0))      # "moves always do at least 1 damage"
        return int(self.sit.foe.hp_frac * mx) <= dmg

    def how_powerful(self, slot: int) -> int:
        ign = {self.c[e] for e in IGNORED_POWER_EFFECTS if e in self.c}
        gm = self.gm(self.considered)
        if gm.get("power", 0) > 1 and gm.get("effect") not in ign:
            dmgs = []
            for k, name in enumerate(self.slots):
                g = game_move(name)
                gk = self.gm(g) if g else {}
                if g and gk.get("effect") not in ign and gk.get("power", 0) > 1:
                    dmgs.append(max(1.0, self.hit_fraction(k) * self.rolls[k] / 100.0 * 1000))
                else:
                    dmgs.append(0.0)
            dmgs += [0.0] * (4 - len(dmgs))
            return 2 if all(x <= dmgs[slot] for x in dmgs) else 1
        return 0

    def target_ability(self) -> int:
        t = self.target
        for trap in ("ABILITY_SHADOW_TAG", "ABILITY_MAGNET_PULL", "ABILITY_ARENA_TRAP"):
            if t.ability and t.ability == self.c.get(trap):
                return t.ability
        ab = t.abilities
        if len(ab) >= 2 and ab[0] and ab[1]:
            return ab[self.rng.randrange(2)]
        if ab:
            return ab[0]
        return t.ability

    def check_ability(self, who: int, wanted: int) -> int:
        if who == 1:
            return 1 if self.user.ability == wanted else (2 if self.user.ability == 0 else 0)
        t = self.target
        ab = t.abilities
        ability = wanted
        for trap in ("ABILITY_SHADOW_TAG", "ABILITY_MAGNET_PULL", "ABILITY_ARENA_TRAP"):
            if t.ability and t.ability == self.c.get(trap):
                ability = t.ability
                break
        else:
            if ab and ab[0]:
                if len(ab) >= 2 and ab[1]:
                    ability = ab[0] if (ab[0] != wanted and ab[1] != wanted) else 0
                else:
                    ability = ab[0]
            elif len(ab) >= 2:
                ability = ab[1]
        if ability == 0:
            return 2
        return 1 if ability == wanted else 0

    def weather(self) -> Optional[int]:
        w = {"rain": "AI_WEATHER_RAIN", "sandstorm": "AI_WEATHER_SANDSTORM", "sun": "AI_WEATHER_SUN", "hail": "AI_WEATHER_HAIL"}.get(self.sit.weather)
        return self.c.get(w) if w else None

    def side_status(self, who: int) -> int:
        n = self.sit.my_spikes if who == 1 else self.sit.foe_spikes
        return self.c.get("SIDE_STATUS_SPIKES", 0) if n > 0 else 0

    # ------------------------------------------------------------------ the interpreter
    def run_script(self, label: str, slot: int):
        prog, labels = self.d["scripts"]["prog"], self.d["scripts"]["labels"]
        tables = self.d["scripts"]["tables"]
        self.pc, self.stack, self.done, self.idx = labels[label], [], False, slot
        name = self.slots[slot] if slot < len(self.slots) else None
        mv = game_move(name) if name else 0
        self.considered = mv or 0
        if not name or not self.considered:
            return
        steps = 0
        while not self.done and steps < 4000:
            steps += 1
            op, args = prog[self.pc]
            a = [x[1] for x in args]
            nxt = self.pc + 1
            jump = None
            u, t = self.user, self.target
            who = lambda b: u if b == 1 else t      # AI_USER = 1, AI_TARGET = 0
            if op == "score":
                self.score[slot] = max(0, self.score[slot] + a[0])
            elif op == "end":
                if self.stack:
                    nxt = self.stack.pop()
                else:
                    self.done = True
            elif op == "goto":
                jump = a[0]
            elif op == "call":
                self.stack.append(nxt)
                jump = a[0]
            elif op == "if_random_less_than":
                if self.rng.randrange(256) < a[0]:
                    jump = a[1]
            elif op in ("if_hp_less_than", "if_hp_more_than", "if_hp_equal", "if_hp_not_equal"):
                hp = who(a[0]).hp_pct
                ok = {"if_hp_less_than": hp < a[1], "if_hp_more_than": hp > a[1], "if_hp_equal": hp == a[1], "if_hp_not_equal": hp != a[1]}[op]
                if ok:
                    jump = a[2]
            elif op in ("if_status", "if_not_status", "if_status2", "if_not_status2", "if_status3", "if_not_status3"):
                m = who(a[0])
                cur = m.status1 if op.endswith("status") else m.status2 if "status2" in op else m.status3
                has = bool(cur & a[1])
                if has != op.startswith("if_not"):
                    jump = a[2]
            elif op in ("if_side_affecting", "if_not_side_affecting"):
                has = bool(self.side_status(a[0]) & a[1])
                if has != op.startswith("if_not"):
                    jump = a[2]
            elif op in ("if_less_than", "if_more_than", "if_equal", "if_not_equal", "if_equal_", "if_not_equal_"):
                fr = self.fr
                ok = {"if_less_than": fr < a[0], "if_more_than": fr > a[0], "if_equal": fr == a[0], "if_equal_": fr == a[0],
                      "if_not_equal": fr != a[0], "if_not_equal_": fr != a[0]}[op]
                if ok:
                    jump = a[1]
            elif op in ("if_move", "if_not_move"):
                if (self.considered == a[0]) == (op == "if_move"):
                    jump = a[1]
            elif op in ("if_in_bytes", "if_in_hwords", "if_not_in_bytes", "if_not_in_hwords"):
                tab = [x for x in tables.get(args[0][1], []) if x not in (-1, 0xFF, 0xFFFF)]
                if (self.fr in tab) == (not op.startswith("if_not")):
                    jump = a[1]
            elif op == "if_effect":
                if self.effect_of(self.considered) == a[0]:
                    jump = a[1]
            elif op == "if_not_effect":
                if self.effect_of(self.considered) != a[0]:
                    jump = a[1]
            elif op in ("if_stat_level_less_than", "if_stat_level_more_than", "if_stat_level_equal", "if_stat_level_not_equal"):
                lv = who(a[0]).stages[a[1]]
                ok = {"if_stat_level_less_than": lv < a[2], "if_stat_level_more_than": lv > a[2],
                      "if_stat_level_equal": lv == a[2], "if_stat_level_not_equal": lv != a[2]}[op]
                if ok:
                    jump = a[3]
            elif op == "if_type_effectiveness":
                if self.type_calc(self.considered) == a[0]:
                    jump = a[1]
            elif op == "if_can_faint":
                if self.can_faint(slot):
                    jump = a[0]
            elif op == "if_target_faster":
                if self.faster is False:
                    jump = a[0]
            elif op == "if_user_faster":
                if self.faster is True:
                    jump = a[0]
            elif op in ("if_has_move", "if_doesnt_have_move"):
                if a[0] == 1:
                    has = a[1] in u.moves
                else:
                    has = a[1] in t.used
                if has == (op == "if_has_move"):
                    jump = a[2]
            elif op in ("if_has_move_with_effect", "if_doesnt_have_move_with_effect"):
                pool = u.moves if a[0] == 1 else t.used
                has = any(m and self.effect_of(m) == a[1] for m in pool)
                if has == (op == "if_has_move_with_effect"):
                    jump = a[2]
            elif op == "if_user_has_no_attacking_moves":
                if not any(m and self.gm(m).get("power", 0) != 0 for m in u.moves):
                    jump = a[0]
            elif op == "if_target_not_taunted":
                jump = a[0]                                   # taunt is not tracked: never taunted
            elif op == "if_status_in_party":
                # jump if anyone in that side's party (active included) has a matching major status. AI_USER = 1, AI_TARGET = 0. Heal Bell /
                # Aromatherapy check the TARGET's side (a known quirk of the game's script): it is the player's mons that must have a status.
                # Only foe Pokemon we have seen are known to us.
                views = ([self.sit.me] + list(self.sit.bench or [])) if a[0] == 1 else ([self.sit.foe] + list(getattr(self.sit, "foe_bench", None) or []))
                for v in views:
                    bits = self.c.get(STATUS1.get(v.status, ""), 0) if v.status in STATUS1 else 0
                    if v.status == "slp":
                        bits = 2
                    if bits & a[1]:
                        jump = a[2]
                        break
            elif op in ("if_any_move_disabled", "if_any_move_encored", "if_flash_fired", "if_holds_item",
                        "if_random_safari_flee"):
                pass                                          # not tracked / never true for the Frontier flag set
            elif op == "if_level_cond":
                lu, lt = u.level, t.level
                ok = (lu > lt) if a[0] == 0 else (lu < lt) if a[0] == 1 else (lu == lt)
                if ok:
                    jump = a[1]
            elif op == "if_target_is_ally":
                pass
            elif op == "if_not_double_battle":
                jump = a[0]
            elif op in ("if_ability", "if_no_ability"):
                r = self.check_ability(a[0], a[1])
                if r == (1 if op == "if_ability" else 0):          # an answer of 2 ("cannot tell") satisfies neither
                    jump = a[2]
            elif op in ("if_type", "if_no_type"):
                m = u if a[0] == 1 else t
                has = a[1] in m.types
                if has == (op == "if_type"):
                    jump = a[2]
            elif op == "get_ability":
                self.fr = u.ability if a[0] == 1 else self.target_ability()
            elif op == "get_hold_effect":
                self.fr = u.hold if a[0] == 1 else 0
            elif op == "get_gender":
                self.fr = self.c.get("MON_GENDERLESS", 255)
            elif op == "get_curr_move_type":
                self.fr = self.gm(self.considered).get("type", 0)
            elif op == "get_user_type1":
                self.fr = u.types[0]
            elif op == "get_user_type2":
                self.fr = u.types[1]
            elif op == "get_target_type1":
                self.fr = t.types[0]
            elif op == "get_target_type2":
                self.fr = t.types[1]
            elif op == "get_considered_move_effect":
                self.fr = self.effect_of(self.considered)
            elif op == "get_how_powerful_move_is":
                self.fr = self.how_powerful(slot)
            elif op == "get_last_used_bank_move":
                self.fr = u.last_move if a[0] == 1 else t.last_move
            elif op == "get_move_effect_from_result":
                self.fr = self.effect_of(self.fr)
            elif op == "get_move_power_from_result":
                self.fr = self.gm(self.fr).get("power", 0)
            elif op == "get_move_type_from_result":
                self.fr = self.gm(self.fr).get("type", 0)
            elif op == "get_protect_count":
                self.fr = who(a[0]).protect_uses
            elif op == "get_stockpile_count":
                self.fr = 0
            elif op == "get_turn_count":
                self.fr = max(0, int(self.sit.turn) - 1)
            elif op == "get_used_held_item":
                self.fr = 0
            elif op == "get_weather":
                w = self.weather()
                if w is not None:
                    self.fr = w                               # no weather: the previous result stays (cartridge behaviour)
            elif op == "count_usable_party_mons":
                self.fr = len([b for b in self.sit.bench if b.hp_frac > 0]) if a[0] == 1 else max(0, int(self.sit.foe_bench_alive))
            elif op == "is_first_turn_for":
                self.fr = who(a[0]).first_turn
            elif op in ("flee", "watch"):
                self.done = True
            else:
                raise KeyError("unhandled AI command " + op)
            self.pc = nxt if jump is None else jump


def score_moves(sit, dex, rng: Optional[random.Random] = None) -> Optional[Dict[str, int]]:
    """{move: score} for every usable move after Basic, Strong and Expert AI; None when the game data file is missing."""
    d = data()
    if d is None:
        return None
    rng = rng or random.Random()
    r = Run(sit, dex, rng, d)
    n = len(r.slots)
    for script in SCRIPTS:
        for slot in range(n):
            r.run_script(script, slot)
    out = {}
    for slot, name in enumerate(r.slots):
        out[name] = r.score[slot] if game_move(name) else 100          # a move the game does not have: neutral
    return out


def trace(sit, dex, rng: Optional[random.Random] = None) -> List[str]:
    """Readable per-move result of each script (for checks and for the bot-notes file)."""
    d = data()
    if d is None:
        return ["emerald_ai.json missing"]
    rng = rng or random.Random()
    r = Run(sit, dex, rng, d)
    lines = []
    for slot, name in enumerate(r.slots):
        row = []
        for script in SCRIPTS:
            before = r.score[slot]
            r.run_script(script, slot)
            row.append(f"{script[3:]} {r.score[slot] - before:+d}")
        lines.append(f"{name}: {r.score[slot]} ({', '.join(row)})")
    return lines
