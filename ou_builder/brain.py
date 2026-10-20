"""Decision logic for the practice agents. Pure Python, no poke-env import, so it is
unit-testable. The poke-env adapter (agents.py) turns a live battle into a `Situation`
and calls `decide()`.

Idea: score every legal action (each usable move, each switch-in) with a simple
damage-aware heuristic, then let the persona decide how strictly to follow the ranking
(always the best, or sometimes the runner-up). Deliberately simple and predictable; it
is a sparring partner that produces varied, sensible games, not a strong player."""
from __future__ import annotations

import random
from dataclasses import dataclass, field, replace
from typing import List, Optional

from .calc import Combatant, Field, damage
from .dex import Dex
from . import movelogic as ml
from .ids import to_id

SLEEP_MOVES = {"spore", "sleeppowder", "hypnosis", "lovelykiss", "sing", "yawn", "grasswhistle"}
PARA_MOVES = {"thunderwave", "stunspore", "glare"}
TOXIC_MOVES = {"toxic", "poisonpowder"}
BURN_MOVES = {"willowisp"}
RECOVERY = {"recover", "softboiled", "milkdrink", "moonlight", "morningsun", "synthesis", "slackoff"}
BOOST_MOVES = {"swordsdance", "calmmind", "bulkup", "dragondance", "curse", "agility", "amnesia"}
SKIP = {"protect", "detect", "counter", "mirrorcoat", "bide", "destinybond", "perishsong",
        "encore", "taunt", "torment", "mimic", "transform", "metronome", "sketch", "attract",
        "painsplit", "psychup", "foresight", "haze", "roar", "whirlwind", "batonpass", "mist"}
# moves the scorer has no opinion about: they exist as a (below-chip) option so playbook rules can pick them
PLAYBOOK_ONLY = {"counter", "mirrorcoat", "roar", "whirlwind", "taunt", "protect", "detect"}
SELFKO = {"explosion", "selfdestruct"}
LASTING_WHY = {"lay spikes (early, many foes left)", "set up", "put to sleep", "toxic", "paralyze", "burn", "leech seed"}
IMMUNE_TO_STATUS = {  # type -> status ids it cannot receive
    "Steel": {"tox", "psn"}, "Poison": {"tox", "psn"}, "Fire": {"brn"}, "Electric": {"par"}, "Ice": {"frz"},
}
# ability -> status ids it cannot receive. The foe's ability counts once the battle has shown it (agents.py), or when it is the only one
# the species can have; a Snorlax that has not shown Immunity yet may still be Thick Fat.
ABILITY_BLOCKS_STATUS = {"immunity": {"tox", "psn"}, "limber": {"par"}, "insomnia": {"slp"}, "vitalspirit": {"slp"},
                         "waterveil": {"brn"}, "flashfire": {"brn"}, "magmaarmor": {"frz"}}


@dataclass
class MonView:
    comb: Combatant                      # stats/types/ability/item/moves as best known
    hp_frac: float = 1.0
    status: str = ""                     # slp par brn psn tox frz or ""
    usable_moves: List[str] = field(default_factory=list)   # our mons: moves with PP; foe: ignored
    boosts: dict = field(default_factory=dict)
    substitute: bool = False
    trapped: bool = False


@dataclass
class Situation:
    me: MonView
    foe: MonView
    bench: List[MonView] = field(default_factory=list)       # our alive, non-active mons
    foe_bench_alive: int = 5
    foe_bench: List[MonView] = field(default_factory=list)   # foe mons we have seen (alive, not active)
    my_spikes: int = 0                    # layers on OUR side
    foe_spikes: int = 0                   # layers on THEIR side
    can_switch: bool = True
    weather: str = ""
    turn: int = 1
    my_last_move: str = ""                # id of the move we used last turn (Endure cannot be chained)
    switch_streak: int = 0                # consecutive turns in which we voluntarily switched (0 = none)
    foe_used: tuple = ()                  # ids of moves the foe's ACTIVE Pokemon has shown this game
    wincon: tuple = ()                    # species ids of our team's likely win condition(s)
    foe_last_move: str = ""               # id of the move the foe used last turn ("" = unknown / it switched)
    foe_pp: tuple = ()                    # (move id, pp left) for the foe's active moves we have seen
    stall_turns: int = 0                  # turns since the last faint on either side (0 while things are happening)
    me_loafing: bool = False              # Truant: our active Pokemon will do nothing this turn (it acted last turn)
    foe_loafing: bool = False             # Truant: the foe's active Pokemon will do nothing this turn
    my_wish_pending: bool = False         # our side used Wish last turn: it heals at the end of this one (a second Wish fails)
    me_taunted: bool = False              # our active Pokemon is Taunted (status moves fail)
    foe_taunted: bool = False             # the foe is still Taunted (another Taunt fails)
    foe_seeded: bool = False              # the foe is already Leech Seeded


@dataclass(frozen=True)
class Action:
    kind: str          # "move" | "switch"
    name: str          # move name or species
    score: float = 0.0
    why: str = ""
    alt: str = ""      # set when a random "variation" (mixup / explore) played this INSTEAD of the best-ranked action: the best one's name

    def key(self):
        return (self.kind, self.name)


@dataclass(frozen=True)
class Persona:
    name: str
    mixup: float = 0.0          # chance to play the runner-up instead of the best action
    attack_bias: float = 1.0    # scales damage-based scores
    status_bias: float = 1.0    # scales status / setup / hazard scores
    switch_bias: float = 1.0    # scales the value of switching (and lowers the threshold)
    boom_bias: float = 1.0      # willingness to use Explosion/Self-Destruct
    recover_below: float = 0.5  # use recovery moves under this HP fraction
    noise: float = 0.04         # gaussian jitter on every score, so near-ties are broken randomly
    explore: float = 0.06       # chance to sample from the top 3 plays instead of taking the best
    predict: float = 0.0        # 0..1 weight on "expected payoff against the foe's likely play" (see predict.py)
    tit_for_tat: bool = False   # if the foe did NOT make the play we predicted last turn, change approach
    rare_team: bool = False     # arena only: always take the least-played team in the pool
    fixed_team: str = ""        # arena only: name of a team file this bot always plays (never rotated, not in the pool)
    playbook: str = ""          # extra rule file (examples/ or data/) used only by this persona, on top of the shared playbook
    no_quota: bool = False      # arena only: has no required number of games (slow bots); plays until the round ends
    fav: tuple = ()             # up to 2 species this bot likes: it only picks teams that carry them (play style is unchanged)
    cartridge: bool = False     # Noland: pick moves with the Pokemon Emerald Battle Factory AI (cartridge.py); our logic only breaks ties
    avatar: str = ""            # a trainer avatar this bot always wears (otherwise it picks a random one once and keeps it); "a,b" = alternates between them, one switch per game
    author: str = ""            # arena only: this bot plays ONLY teams of this dump author (see teamdump.roster_for), not the evolving pool
    nick: str = ""              # how the bot's Showdown name is spelled after "Bot" (default: the persona name capitalised)
    cart_plus: bool = False     # Thorton: the cartridge AI plus an extra scoring script and a switch layer (thorton.py)
    cart_mix: float = 1.0       # cartridge bots only: share of turns the cartridge AI picks the move (the rest use the ordinary brain); evolvable
    script: str = ""            # "spenser": a hand-written guide (spenser.py) decides first; the ordinary brain only fills the gaps
    follow: float = 1.0         # scripted bots: share of turns that obey the guide (the rest use the book / ordinary brain); evolvable, kept high
    margin_weight: float = -1.0 # >= 0 overrides margin.WEIGHT for this bot (how much a clean win counts above a narrow one)
    even_team: bool = False     # arena only: always plays the established pool team whose win rate is closest to 50% (Norman); never mutated
    evolved: bool = False       # a bot live evolution made (named after its parent + a hex number, e.g. greedy00)
    best_team: bool = False     # arena only: always plays the pool team with the best win rate so far (re-picked after every game); never mutated
    team_cycle: str = ""        # arena only: folder in examples/ (or data/) whose team files this bot plays one after the other, a new one every game
    sticky: bool = False        # evolve runs: this Ev bot plays ONE pool team for all its games (its team_pick), chosen at birth
    team_pick: str = ""         # the pool team a sticky bot plays (re-picked only if that team is culled from the pool)
    plan: float = 1.0           # strength of the long-term plan layer (plan.py: key Pokemon, threats, scouting); 0 = off; evolvable
    rules: float = 0.85         # share of decisions that also obey the universal rules (rules.py); evolvable. Not used by cartridge / scripted bots
    pro_bias: float = 0.0       # how strongly the bot is pulled toward what strong people do in the same spot (mixgov.pro_nudge); 0 = off; evolvable
    off: tuple = ()             # testing only: names of globalrules.py items to switch off for this bot
    depth: int = 0              # base lookahead turns for the search brain (search.py); it deepens as Pokemon faint. 0 = old one-ply scoring only


FAV_SWITCH_BONUS = 0.0      # a favourite only decides which TEAM a bot picks; it never changes how it plays


def fav_bonus(persona, species: str) -> float:
    """Small score bonus when `species` is one of the persona's favourites."""
    fav = getattr(persona, "fav", ()) or ()
    return 0.0                  # (kept so old callers work; favourites do not affect play)


PERSONAS = {
    "greedy": Persona("greedy", noise=0.02, explore=0.04, predict=0.3),
    "mixup": Persona("mixup", mixup=0.20, explore=0.04, predict=0.3),
    "aggro": Persona("aggro", mixup=0.05, attack_bias=1.25, status_bias=0.7, switch_bias=0.6, boom_bias=1.6,
                     recover_below=0.35, predict=0.2),
    "stall": Persona("stall", mixup=0.05, attack_bias=0.85, status_bias=1.4, switch_bias=1.4, boom_bias=0.3,
                     recover_below=0.6, predict=0.4),
    # plays the obvious high-value line while the foe does too; once the foe deviates, answers the deviation
    "tft": Persona("tft", mixup=0.05, explore=0.03, predict=0.8, tit_for_tat=True),
    # always plays the team that has had the fewest games (see arena.py), so new and neglected teams get tested
    "rare": Persona("rare", mixup=0.05, explore=0.04, predict=0.3, rare_team=True),
    # patient setup player: favours boosting, status and hazards over trading hits, switches less
    "setup": Persona("setup", mixup=0.05, attack_bias=0.9, status_bias=1.5, switch_bias=0.8, boom_bias=0.5,
                     recover_below=0.55, predict=0.3),
    # Noland (named after the Battle Factory Frontier Brain): plays like the Emerald cartridge's strongest trainer AI.
    # Plays random teams from the pool, no favourite species, never mutated; ties between equally scored moves go to our playbook.
    "noland": Persona("noland", mixup=0.0, explore=0.0, noise=0.0, predict=0.3, cartridge=True, avatar="noland-gen3"),
    # BotNorman: the neutral bot. No bias to any style (every number at its neutral value, no noise or favourites), and the team it plays is the
    # established pool team closest to a 50% win rate, so it measures teams against an even opponent (the default sparring partner).
    "norman": Persona("norman", mixup=0.0, explore=0.04, noise=0.02, predict=0.3, even_team=True, nick="Norman", avatar="norman-gen3"),
    # BotSpenser: always plays examples/spenser_team.txt (Lanturn lead). Since version 2 he runs on the Claude engine with his own handlers
    # (spenserbot.py; notes at the end of examples/spenser_guide.txt). The guide-only version is "spenser_classic" (spenser.py, old team).
    # Never rotated, and its mutated variants keep the team and the guide (only the fallback brain's numbers and `follow` change).
    "spenser": Persona("spenser", noise=0.0, explore=0.0, mixup=0.0, predict=0.3, fixed_team="spenser_team.txt",
                       script="spenser", nick="Spenser", avatar="spenser-gen3", margin_weight=0.8),
    # The guide-only Spenser (spenser.py), kept for comparison: lost his last 61 live games. Not in the default line-up.
    "spenser_classic": Persona("spenser_classic", noise=0.0, explore=0.0, mixup=0.0, predict=0.3, fixed_team="spenser_team_classic.txt",
                               script="spenser_classic", nick="SpenserClassic", avatar="spenser-gen3", margin_weight=0.8),
    # BotOfficerJohnny: plays the one Arcanine / Breloom / Spikes team in examples/officerjohnny/ (more team files there would be cycled).
    # Since version 2 he runs on the Claude engine with his own handlers (johnnybot.py: ABR's replays and the team's write-up, plus what his
    # own losses taught). The team is unchanged. The first version (johnny.py) is "officerjohnny_classic".
    "officerjohnny": Persona("officerjohnny", noise=0.0, explore=0.0, mixup=0.0, predict=0.3, team_cycle="officerjohnny",
                             script="officerjohnny", nick="OfficerJohnny", avatar="officer-gen2", margin_weight=0.8),
    "officerjohnny_classic": Persona("officerjohnny_classic", noise=0.0, explore=0.0, mixup=0.0, predict=0.3, team_cycle="officerjohnny",
                                     script="johnny", nick="OfficerJohnnyClassic", avatar="officer-gen2", margin_weight=0.8),
    # BotClaude: plays examples/claude_team.txt from the flowchart in examples/claude_guide.txt (claudebot.py): Gengar scouts, Skarmory lays Spikes,
    # Blissey cures, Tyranitar / Swampert / Zapdos hit. Its "who comes in" is worked out with the damage calculator, not looked up.
    "claude": Persona("claude", noise=0.0, explore=0.0, mixup=0.0, predict=0.3, fixed_team="claude_team.txt", script="claude", nick="Claude",
                      avatar="scientist-gen3", margin_weight=0.8),
    # BotGary: always plays whichever team in the pool has the best win rate (other bots' games only), re-checked after every game.
    # BotSerral: Gary's team choice and brain, plus pro_bias: it follows what strong people do in each spot (promix.py) as long as the play makes sense.
    "serral": Persona("serral", mixup=0.0, noise=0.02, explore=0.04, predict=0.3, best_team=True, pro_bias=1.0, nick="Serral", avatar="gentleman-gen2"),
    "gary": Persona("gary", mixup=0.0, noise=0.02, explore=0.04, predict=0.3, best_team=True, nick="Gary", avatar="blue-gen3two"),
    # BotThorton (the Battle Factory head of Platinum / HGSS): Noland's cartridge AI, optimised (thorton.py): the game's own move scores plus
    # a fourth scoring script (real damage incl. Hidden Power types, moves that cannot work, status / setup / recovery / Spikes / Explosion
    # timing) and a switch layer the cartridge lacks (danger, outclassed, absorbing abilities, clearly better answers). Plays the pool like Noland.
    "thorton": Persona("thorton", mixup=0.0, explore=0.0, noise=0.0, predict=0.3, cartridge=True, cart_plus=True, nick="Thorton",
                       avatar="thorton"),
    # BotPalmer: Noland's battle logic (the Emerald cartridge AI) on Gary's team choice: always the pool team with the best win rate.
    "palmer": Persona("palmer", mixup=0.0, explore=0.0, noise=0.0, predict=0.3, cartridge=True, best_team=True, nick="Palmer", avatar="palmer"),
    # the old one-ply brain, kept as a baseline for bench-brain and as a weaker sparring partner
    "legacy": Persona("legacy", mixup=0.05, predict=0.3, depth=0),
    # experimental: looks one turn ahead through the whole team (deeper as Pokemon faint) and protects its win condition.
    # In the offline simulator it did NOT beat the one-ply bots, so it is not in the default arena line-up.
    "lookahead": Persona("lookahead", mixup=0.05, explore=0.03, predict=0.3, depth=1, no_quota=True),
}

# ---- one bot per team-dump author: plays only that author's teams (their dump file plus teams elsewhere credited "by" them)
_AUTHOR_BASE = dict(mixup=0.03, explore=0.02, predict=0.3)
_AUTHORS = (            # persona name, Showdown name after "Bot", dump author, avatar
    ("abr", "ABR", "ABR", "blue"),
    ("made0fmoss", "made0fmoss", "made0fmoss", "pryce-gen2"),
    ("mayo", "mayo", "mayo", "idol"),
    ("mcmeghan", "McMeghan", "McMeghan", "bruno-gen3"),
    ("mielke", "mielke", "mielke", "koga-gen3"),
    ("miscauthors", "MiscAuthors", "miscAuthors", "bill-gen3"),
    ("zinc", "zinc", "zinc", "bea"),
    ("johnald", "Johnald", "Johnald", "bugcatcher-gen3rs"),
    ("samples", "Samples", "Samples", "acetrainer-gen3rs,acetrainerf-gen3rs"),
    ("mdragon", "MDragon", "MDragon", "pokemaniac-gen3rs"),
    ("spreek", "Spreek", "Spreek", "hiker-gen3"),
)
for _n, _nick, _au, _av in _AUTHORS:
    PERSONAS[_n] = Persona(_n, author=_au, nick=_nick, avatar=_av, **_AUTHOR_BASE)
# ABR plays with the Stall bot's weights
PERSONAS["abr"] = replace(PERSONAS["stall"], name="abr", author="ABR", nick="ABR", avatar="blue")


# a temporary bot for one run: plays only the teams chosen on the control page (copied to data/guest/ when the run starts)
PERSONAS["guest"] = Persona("guest", mixup=0.03, explore=0.02, predict=0.3, team_cycle="guest", nick="Guest", avatar="")


_OLD_EV = __import__("re").compile(r"^ev\d+x\d+$")


def is_evolved_name(name: str) -> bool:
    """True for a bot live evolution made: registered ones carry the flag, old ones were called ev3x2."""
    p = PERSONAS.get(name)
    return bool(p is not None and p.evolved) or bool(_OLD_EV.match(name or ""))


def bot_name(persona_name: str) -> str:
    """The Showdown username a persona logs in with (before any round suffix): 'Bot' + its nick."""
    p = PERSONAS.get(persona_name)
    return "Bot" + ((p.nick if p is not None and p.nick else "") or persona_name.capitalize())


# ----------------------------------------------------------------------------- helpers

def _mid(name: str) -> str:
    return to_id(name)


def endeavor_damage(att_hp_frac: float, att_max_hp: float, dfn_hp_frac: float, dfn_max_hp: float, dfn_types) -> float:
    """Endeavor drops the target to the user's current HP (Normal type, so Ghosts are immune; fails if the target
    already has less). Returned as a fraction of the target's MAX HP."""
    if "Ghost" in (dfn_types or ()):
        return 0.0
    return max(0.0, (dfn_hp_frac * dfn_max_hp - att_hp_frac * att_max_hp) / max(dfn_max_hp, 1.0))


def _dmg(dex: Dex, att: MonView, dfn: MonView, move: str, fld: Field) -> tuple:
    """(avg fraction of defender's MAX hp, max fraction) for one move; (0,0) if unknown."""
    if _mid(move) == "endeavor":
        d = endeavor_damage(att.hp_frac, att.comb.stats["hp"], dfn.hp_frac, dfn.comb.stats["hp"], dfn.comb.types)
        return d, d
    try:
        r = damage(_with_state(att), _with_state(dfn), move, dex, fld)
    except KeyError:
        return 0.0, 0.0
    acc = _accuracy(dex, move)
    return (r.min_pct + r.max_pct) / 200.0 * acc, r.max_pct / 100.0


def _with_state(v: MonView) -> Combatant:
    c = replace(v.comb)
    c.boosts = dict(v.boosts or v.comb.boosts)
    c.status = v.status if v.status in ("brn",) else c.status if v.status != "" else ""
    c.meta = dict(c.meta, hp_frac=v.hp_frac)          # Reversal / Flail power depends on the user's HP
    return c


def _accuracy(dex: Dex, move: str) -> float:
    try:
        a = dex.get_move(move).get("accuracy", 100)
    except KeyError:
        return 1.0
    if a is True or a is None:
        return 1.0
    return max(0.3, min(1.0, float(a) / 100.0))


def _speed(v: MonView) -> float:
    s = v.comb.stats["spe"]
    b = v.boosts.get("spe", 0) if v.boosts else 0
    s = s * (2 + b) / 2 if b >= 0 else s * 2 / (2 - b)
    return s / 4 if v.status == "par" else s


def _sand_immune(v: MonView) -> bool:
    return (any(t in ("Rock", "Ground", "Steel") for t in v.comb.types)
            or to_id(v.comb.ability) in ("sandveil", "sandstorm"))


def _faster(a: MonView, b: MonView) -> Optional[bool]:
    sa, sb = _speed(a), _speed(b)
    return None if sa == sb else sa > sb


def _field(sit: Situation) -> Field:
    return Field(weather=sit.weather)


def _foe_best_hit(dex: Dex, sit: Situation, target: MonView) -> float:
    """Expected fraction of target's max HP that the foe's best known move removes."""
    moves = sit.foe.comb.moves or []
    best = 0.0
    for m in moves:
        avg, _ = _dmg(dex, sit.foe, target, m, _field(sit))
        best = max(best, avg)
    if not moves:  # unknown set: assume STAB with their better attacking stat
        c = sit.foe.comb
        for t in c.types:
            best = max(best, 0.0)
    return best


def _foe_threat_moves(dex: Dex, sit: Situation, target: MonView):
    out = []
    for m in sit.foe.comb.moves or []:
        avg, mx = _dmg(dex, sit.foe, target, m, _field(sit))
        out.append((avg, mx, m))
    return out


def known_ability(view) -> str:
    """The Pokemon's ability id when it is KNOWN (shown in battle, the only one its species can have, or a set we were given); '' when it
    is only the usage stats' guess (a Snorlax that has not shown Immunity may still be Thick Fat)."""
    c = view.comb
    if (getattr(c, "meta", None) or {}).get("ability_guess"):
        return ""
    return _mid(c.ability or "")


def _status_ok(target: MonView, sid: str) -> bool:
    if target.status or target.substitute:
        return False
    for t in target.comb.types:
        if sid in IMMUNE_TO_STATUS.get(t, ()):
            return False
    if sid in ABILITY_BLOCKS_STATUS.get(known_ability(target), ()):
        return False                      # live: a Flygon kept clicking Toxic into a Snorlax that had shown Immunity
    return True


# ----------------------------------------------------------------------------- scoring

def score_moves(sit: Situation, dex: Dex, p: Persona) -> List[Action]:
    me, foe = sit.me, sit.foe
    fld = _field(sit)
    out: List[Action] = []
    asleep = me.status == "slp"
    moves = list(me.usable_moves)
    faster = _faster(me, foe)
    foe_hit = max([a for a, _, _ in _foe_threat_moves(dex, sit, me)] or [0.0])
    ko_scores: List[float] = []        # scores of attacks that knock the foe out before it moves

    for mv in moves:
        mid = _mid(mv)
        adj = 0.0
        if mid in ml.HANDLED and not asleep:
            r = ml.special_score(mid, sit, dex, p)
            if r is not None:
                if r[0] == "skip":
                    continue
                if r[0] == "set":
                    sc = r[1] * (p.status_bias if r[1] > 0 and mid not in ml.COUNTERS | ml.BOOMS else 1.0)
                    if sc > 0 or mid in PLAYBOOK_ONLY:
                        out.append(Action("move", mv, sc, r[2] or mid))
                    continue
                adj = r[1]
        if mid in SKIP:
            if mid in PLAYBOOK_ONLY and not asleep:
                out.append(Action("move", mv, -0.05, "only when a playbook rule asks for it"))
            continue
        if asleep:
            # only Sleep Talk is useful; Rest fails while asleep
            if mid == "sleeptalk":
                out.append(Action("move", mv, 0.9, "sleep talk while asleep"))
            continue
        if mid == "sleeptalk":
            continue  # fails when awake
        try:
            mdata = dex.get_move(mv)
        except KeyError:
            continue

        if mid in SELFKO:
            avg, mx = _dmg(dex, me, foe, mv, fld)
            ko = mx >= foe.hp_frac
            s = min(avg, foe.hp_frac) * p.attack_bias
            s -= 0.55 * me.hp_frac                       # losing our mon is a real cost
            s += 0.5 if (ko and faster is not False) else 0.0
            if me.hp_frac < 0.35 or foe_hit >= me.hp_frac:  # about to die anyway
                s += 0.4
            if foe.comb.types and any(t == "Ghost" for t in foe.comb.types):
                s = -9
            out.append(Action("move", mv, s * (p.boom_bias if s > 0 else 1.0), "explosion"))
            continue

        if mdata["category"] != "Status":
            avg, mx = _dmg(dex, me, foe, mv, fld)
            if mx <= 0:
                continue
            s = min(avg, foe.hp_frac)
            if mx >= foe.hp_frac:
                s += 0.5 if faster is not False else 0.2
            if foe.substitute:
                s *= 0.7
            if mid in ("dreameater",) and foe.status != "slp":
                s = 0.0
            if mid == "focuspunch":
                # Moves last and does nothing if we are hit, so it is a prediction move: only worth clicking when the
                # foe is not going to hit us. The prediction layer raises it when a switch is expected.
                cannot_hit = foe_hit <= 0.0 or foe.status in ("slp", "frz")
                if not cannot_hit:
                    s *= 0.3
            s += adj + ml.berry_attack_bonus(sit, dex, mid)
            if mid == "rapidspin":
                s += ml.spin_bonus(sit, foe)             # its real job: clearing hazards / Leech Seed
            up = ml.foe_setup_threat(sit)
            if up >= 1 and mx < foe.hp_frac:
                s *= 1.0 + min(0.5, 0.15 * up)            # a boosted foe snowballs: hit it before it sweeps
            s = s * p.attack_bias + 0.06                 # chip damage beats doing nothing
            out.append(Action("move", mv, s, "damage"))
            if mx >= foe.hp_frac and faster is not False and mid not in ml.BOOMS:
                ko_scores.append(s)
            continue

        # ---- status / utility moves
        s, why = 0.0, ""
        if mid in SLEEP_MOVES:
            s, why = ml.sleep_score(sit, dex, p, mid, _accuracy(dex, mv))
        elif mid in PARA_MOVES and _status_ok(foe, "par"):
            ft = foe.comb.types
            if mid == "thunderwave" and any(t == "Ground" for t in ft):
                s = 0.0
            else:
                s, why = (0.5 if _speed(foe) >= _speed(me) else 0.25), "paralyze"
        elif mid in TOXIC_MOVES and _status_ok(foe, "tox"):
            s, why = 0.5, "toxic"
        elif mid in BURN_MOVES and _status_ok(foe, "brn"):
            physical = foe.comb.stats["atk"] > foe.comb.stats["spa"]
            s, why = (0.5 if physical else 0.15), "burn"
        elif mid in RECOVERY:
            if me.hp_frac <= p.recover_below:
                s, why = 0.9 - me.hp_frac * 0.4, "recover"
                if foe_hit >= 0.5:        # they out-damage the heal; do not loop
                    s *= 0.4
        elif mid == "rest":
            if me.hp_frac <= p.recover_below - 0.05 or (me.status in ("tox", "psn", "brn", "par") and me.hp_frac < 0.7):
                s, why = 0.95 - me.hp_frac * 0.4, "rest"
                if foe_hit >= 0.6:
                    s *= 0.4
        elif mid == "spikes":
            s, why = ml.spikes_score(sit, dex, p, me, foe, foe_hit)
        elif mid in BOOST_MOVES:
            s, why = ml.setup_score(sit, dex, p, mid)
        elif mid == "endure":
            has_flail = any(_mid(x) in ("reversal", "flail") for x in moves)
            sand_hurts = sit.weather == "sandstorm" and not _sand_immune(me)
            foe_max = max([m for _, m, _ in _foe_threat_moves(dex, sit, me)] or [0.0])
            if (has_flail and foe_max >= me.hp_frac and me.hp_frac <= 0.6 and not sand_hurts
                    and _mid(sit.my_last_move) != "endure"):
                s, why = 0.95, "endure into low-HP Reversal/Flail"
        elif mid == "leechseed":
            if "Grass" not in foe.comb.types and not foe.substitute and sit.turn:
                s, why = 0.3 * ml.time_value(sit), "leech seed"
        elif mid == "substitute":
            if me.hp_frac > 0.5 and not me.substitute and foe_hit < 0.25:
                s, why = 0.3, "substitute"
        elif mid in ("sandstorm", "raindance", "sunnyday", "hail"):
            wanted = {"sandstorm": "sandstorm", "raindance": "rain", "sunnyday": "sun", "hail": "hail"}[mid]
            if sit.weather != wanted:
                s, why = 0.25, "weather"
            # Reversal/Flail teams need sand gone (end-of-turn chip would finish a 1-HP user), but only once the
            # opposing sand setter (Tyranitar) cannot just switch back in.
            if (sit.weather == "sandstorm" and mid != "sandstorm"
                    and any(_mid(x) in ("reversal", "flail") for v in [me] + sit.bench for x in v.comb.moves)
                    and not any(to_id(v.comb.species) == "tyranitar" for v in sit.foe_bench + [foe])):
                s, why = 0.6, "remove sand for Reversal/Flail"
        elif mid in ("reflect", "lightscreen"):
            s, why = 0.2, "screen"
        elif mid == "wish":
            if me.hp_frac < 0.7:
                s, why = 0.45, "wish"
        sid = "slp" if mid in SLEEP_MOVES else "par" if mid in PARA_MOVES else "tox" if mid in TOXIC_MOVES else "brn" if mid in BURN_MOVES else ""
        if sid in ("par", "tox", "brn") and s > 0:
            s *= ml.status_time_factor(sit, foe)              # it keeps paying every turn: worth more early / with foes left
        if sid:
            s *= ml.status_cure_factor(foe, sid)              # a Lum / Chesto... berry on the foe soaks it up
        if s > 0:
            late = 0.3 if sit.turn > 200 else 1.0      # long games: stop stalling, prefer damage
            out.append(Action("move", mv, s * p.status_bias * late, why))
    if ko_scores:
        # A sure knockout comes first: the lasting effects below wait one turn (the foe's replacement comes in for free).
        cap = max(ko_scores) - 0.02
        out = [replace(a, score=min(a.score, cap)) if a.why in LASTING_WHY and a.score > cap else a for a in out]
    return out


def score_switches(sit: Situation, dex: Dex, p: Persona, best_move_score: float) -> List[Action]:
    if not sit.can_switch or sit.me.trapped or not sit.bench:
        return []
    if sit.turn > 150:                      # anti-stall: very long games stop voluntary switching
        return []
    me, foe = sit.me, sit.foe
    cur_in = _foe_best_hit(dex, sit, me)
    cur_fast = _faster(me, foe)
    # Only consider leaving if we are meaningfully threatened or not threatening at all.
    cur_out = max([a for a, _, _ in (_dmg_list(dex, me, foe, _field(sit)))] or [0.0])
    cur_max = max([mx for _, mx, _ in (_dmg_list(dex, me, foe, _field(sit)))] or [0.0])
    # Faster is no comfort when our hit does not finish it: we hit first and are then knocked out anyway (a bad trade).
    in_danger = cur_in >= me.hp_frac * 0.9 and (cur_fast is not True or cur_max < foe.hp_frac)
    outclassed = cur_out < 0.12 and best_move_score < 0.35 and cur_in >= 0.2
    sweeping = ml.foe_setup_threat(sit) >= 2 and cur_max < foe.hp_frac       # a boosted foe we cannot stop: do not feed it
    fainting = me.hp_frac <= 0.0
    gated = in_danger or outclassed or sweeping
    pb = min(1.0, max(0.0, getattr(p, "pro_bias", 0.0)))
    if not gated and (cur_in < 0.25 or cur_out >= 0.6):
        # a bot that follows strong players also considers a switch when threatened a little and not clearly winning the exchange
        if pb <= 0 or cur_in < 0.12 or cur_out >= 0.75:
            return []
    from . import globalrules as _g
    real_entry = _g.on(p, "entry")
    flat = 0.125 * sit.my_spikes if sit.my_spikes else 0.0
    out = []
    for b in sit.bench:
        take = _foe_best_hit(dex, sit, b)
        give = max([a for a, _, _ in _dmg_list(dex, b, foe, _field(sit))] or [0.0])
        hazard = _g.entry_cost(sit, b) if real_entry else flat      # 1/8, 1/6, 1/4 by layers; Flying / Levitate take none
        if real_entry and (hazard >= b.hp_frac or hazard + take >= b.hp_frac * 0.95):
            continue                                         # it would faint on the way in
        # We eat a free hit on the way in (foe attacks the incoming mon).
        s = 0.55 * (cur_in - take) + 0.45 * give - 0.15 - hazard
        s -= 0.6 * max(0.0, take - b.hp_frac)            # incoming mon would just die
        if b.hp_frac < 0.35:
            s -= 0.3
        if b.status == "slp":
            s -= 0.3
        if sit.switch_streak >= 1:          # every switch in a row costs more than the last (a bait-and-answer double switch is fine, loops are not);
            s -= 0.12 * sit.switch_streak ** 2   # it resets as soon as something else is done
        s -= ml.berry_switch_penalty(sit, dex)             # leaving with a pinch berry about to pay off wastes it
        bmoves = {to_id(x) for x in (b.comb.moves or [])}
        if sweeping:
            if bmoves & (ml.PHAZERS | {"haze"}):
                s += 0.3                                     # answers the boosts directly
            if "taunt" in bmoves and not ml.boost_total(foe):
                s += 0.1
        if gated:
            s += 0.2 * ml._worth(me, dex, sit, True) if in_danger else 0.0   # keep the Pokemon that matter alive
        elif not (give - cur_out >= 0.3 - 0.15 * pb and take <= cur_in * (0.5 + 0.2 * pb)) or (pb and b.hp_frac < 0.5):
            continue                                         # not gated: only switch to a clearly better matchup (a reason, never just to switch)
        out.append(Action("switch", b.comb.species, s * p.switch_bias + fav_bonus(p, b.comb.species), "switch"))
    return out


def _dmg_list(dex, att, dfn, fld):
    res = []
    for m in (att.usable_moves or att.comb.moves or []):
        try:
            if dex.get_move(m)["category"] == "Status":
                continue
        except KeyError:
            continue
        a, mx = _dmg(dex, att, dfn, m, fld)
        res.append((a, mx, m))
    return res


def rank_actions(sit: Situation, dex: Dex, p: Persona, mem=None) -> List[Action]:
    moves = score_moves(sit, dex, p)
    best = max([a.score for a in moves] or [0.0])
    acts = moves + score_switches(sit, dex, p, best)
    acts.sort(key=lambda a: -a.score)
    return acts


REST_SLEEP_TURNS = 2      # Gen 3 Rest: asleep for exactly two turns, awake and moving on the third


def rest_wake(sit: Situation, mem) -> Situation:
    """After our own Rest the sleep length is known (unlike sleep from a foe). On the turn the Pokemon wakes up it still shows as asleep, but
    Sleep Talk would only fail: show it as awake so it attacks instead."""
    try:
        info = getattr(mem, "rest_info", None) if mem is not None else None
        if info and sit.me.status == "slp" and info[0] == _mid(sit.me.comb.species) and sit.turn - info[1] > REST_SLEEP_TURNS:
            return replace(sit, me=replace(sit.me, status=""))
    except Exception:
        pass
    return sit


def track_rest(sit: Situation, mem) -> None:
    """Remember the turn we used Rest (seen on the next decision through my_last_move) and which Pokemon used it."""
    if mem is None:
        return
    sp = _mid(sit.me.comb.species)
    info = getattr(mem, "rest_info", None)
    if _mid(sit.my_last_move) == "rest" and (info is None or info[0] != sp or sit.turn - info[1] > REST_SLEEP_TURNS + 1):
        mem.rest_info = (sp, sit.turn - 1)
    elif info and (info[0] != sp or (sit.me.status != "slp" and sit.turn - info[1] > 1)):
        mem.rest_info = None


def decide(sit: Situation, dex: Dex, persona: Persona, rng: Optional[random.Random] = None,
           mem=None) -> Optional[Action]:
    try:
        track_rest(sit, mem)
    except Exception:
        pass
    sit = rest_wake(sit, mem)
    act = None
    try:
        from . import globalrules as _g
        if _g.on(persona, "doomed") and sit.me.usable_moves:
            from . import doomed as _dm
            sit, bad, all_bad = _dm.filter_situation(sit, dex)
            if all_bad and sit.can_switch and not sit.me.trapped and sit.bench:
                name = pick_forced_switch(replace(sit, me=sit.bench[0]), dex, persona, rng, mem)
                if name:
                    act = Action("switch", name, 0.5, "every move left would fail: " + ", ".join(sorted(set(bad.values()))))
    except Exception:
        pass
    if act is None:
        try:
            from . import globalrules as _g
            from . import endgame as _eg
            if _g.on(persona, "endgame") and _eg.applies(sit):
                r = _eg.solve_endgame(sit, dex)
                if r is not None:
                    act = Action("move", r["name"], r["win"],
                                 f"endgame solver: {r['win']:.1%} to win (depth {r['depth']}, {r['secs']}s)")
        except Exception:
            act = None
    if act is None:
        act = _decide(sit, dex, persona, rng, mem)
    try:
        from . import rules
        rules.note_action(mem, act)
    except Exception:
        pass
    try:
        from . import mixgov
        mixgov.record(mem, persona.name, act)
    except Exception:
        pass
    return act


STALL_BREAK = 24          # turns without a faint before a bot starts looking for a switch that gets something done
STALL_RAMP = 30           # ... and the chance rises over this many further turns


def stall_break(sit: Situation, dex: Dex, rng) -> Optional[Action]:
    """Nothing has fainted for a long time (a mirror of walls, two Blissey throwing Seismic Toss): switch to a healthy Pokemon that hurts the foe
    clearly more than the active one does and survives its best hit. Not on a turn right after another switch (loops stay rare). None = play on."""
    if sit.stall_turns < STALL_BREAK or not sit.can_switch or sit.me.trapped or not sit.bench or sit.switch_streak >= 1:
        return None
    ramp = min(1.0, (sit.stall_turns - STALL_BREAK) / STALL_RAMP)
    if rng.random() >= 0.2 + 0.6 * ramp:
        return None
    cur_out = max([a for a, _, _ in _dmg_list(dex, sit.me, sit.foe, _field(sit))] or [0.0])
    best, best_s = None, 0.0
    for b in sit.bench:
        if b.hp_frac < 0.5 or b.status == "slp":
            continue
        give = max([a for a, _, _ in _dmg_list(dex, b, sit.foe, _field(sit))] or [0.0])
        take = _foe_best_hit(dex, sit, b)
        if give < cur_out + 0.08 or take >= b.hp_frac * 0.8:
            continue
        s = give - 0.5 * take
        if s > best_s:
            best, best_s = b, s
    if best is None:
        return None
    return Action("switch", best.comb.species, best_s, f"stall breaker: nothing has fainted for {sit.stall_turns} turns, this one hurts the foe more")


# Bots that run on the Claude engine (claudebot.py) with their own per-species handlers: script -> module
ENGINE_SCRIPTS = {"claude": "claudebot", "spenser": "spenserbot", "officerjohnny": "johnnybot"}


def _engine_bot(script: str):
    import importlib
    return importlib.import_module("." + ENGINE_SCRIPTS[script], __package__)


def _decide(sit: Situation, dex: Dex, persona: Persona, rng: Optional[random.Random] = None,
            mem=None) -> Optional[Action]:
    """Pick an action. Returns None when nothing scores (caller should fall back to a random legal order).

    Not deterministic on purpose: scores get a little jitter, `mixup` sometimes plays the runner-up,
    and `explore` sometimes samples among the top three (weighted by score)."""
    rng = rng or random
    claude_fallback = False
    try:
        sb_sit = sit
        if persona.script in ENGINE_SCRIPTS:
            from . import claudebot
            sb_sit = claudebot.sanitize(sit, dex, mem)
        act = stall_break(sb_sit, dex, rng)
    except Exception:
        act = None
    if act is not None:
        return act
    if persona.script.startswith("coach"):
        from . import coachbot
        try:
            act = coachbot.decide_script(sit, dex, persona, rng, mem)
        except Exception:                      # never lose a turn to a bug in the plan
            act = None
        if act is not None:
            return act
        persona = replace(persona, script="")
    elif persona.script in ENGINE_SCRIPTS:
        from . import claudebot
        bot = _engine_bot(persona.script)
        try:
            act = bot.decide_script(sit, dex, persona, rng, mem)
        except Exception:                      # never lose a turn to a bug in the flowchart
            act = None
        if act is not None:
            return act
        try:
            sit = claudebot.sanitize(sit, dex, mem)    # the flowchart's "never" rules also bind the ordinary brain
            if hasattr(bot, "sanitize") and bot is not claudebot:
                sit = bot.sanitize(sit, dex)
        except Exception:
            pass
        claude_fallback = True
        persona = replace(persona, script="")
    elif persona.script == "johnny":
        from . import johnny
        try:
            act = johnny.decide_script(sit, dex, persona, rng, mem)
        except Exception:                      # never lose a turn to a bug in the script
            act = None
        if act is not None:
            return act
        try:
            sit = johnny.sanitize(sit, dex)
        except Exception:
            pass
        persona = replace(persona, script="")
    elif persona.script:
        from . import spenser
        try:
            act = spenser.decide_script(sit, dex, persona, rng, mem)
        except Exception:                      # never lose a turn to a bug in the script
            act = None
        if act is not None:
            return act
        try:
            sit = spenser.sanitize(sit, dex)       # the guide's "avoid" rules also bind the fallback layers
            act = spenser.book_decide(sit)
        except Exception:
            act = None
        if act is not None:
            return act
        persona = replace(persona, script="")
    if persona.cartridge:
        from .cartridge import cartridge_decide
        try:
            if persona.cart_plus:                  # Thorton: the optimised cartridge AI
                from . import thorton
                act = thorton.decide(sit, dex, persona, rng, mem)
            else:
                act = cartridge_decide(sit, dex, persona, rng, mem)
        except Exception:                      # never lose a turn to a bug here: use the ordinary brain
            act = None
        if act is not None:
            return act
        persona = replace(persona, cartridge=False)
    if not claude_fallback:                    # the global facts (globalrules.py): the foe's real hitting power, its Rest turns
        from . import globalrules as _g
        sit = _g.prepare(sit, dex, persona, mem)
    if persona.depth > 0:
        from .search import search_decide
        try:
            act = search_decide(sit, dex, persona, rng, mem)
        except Exception:                      # never lose a turn to a bug in the search: fall back to the old scoring
            act = None
        if act is not None:
            return act
    if persona.predict > 0:
        from .predict import rank_with_prediction
        ranked = rank_with_prediction(sit, dex, persona, mem)
    else:
        ranked = rank_actions(sit, dex, persona)
    if not ranked:
        from . import globalrules as _g
        if claude_fallback or _g.on(persona, "last"):   # never a random move (Claude's replays: 170 random Toxics / Spikes)
            try:
                return _g.last_resort(sit, dex, mem, rng if isinstance(rng, random.Random) else None)
            except Exception:
                return None
        return None
    from .search import apply_playbook
    ranked = apply_playbook(ranked, sit, dex, persona)
    try:
        from . import mixgov
        ranked = mixgov.nudge(ranked, mem)
        if persona.pro_bias > 0:
            ranked = mixgov.pro_nudge(ranked, sit, dex, mem, persona)
    except Exception:
        pass
    try:
        from . import rules as _rules
        ranked = _rules.facts(ranked, sit, dex)
    except Exception:
        pass
    try:
        from . import globalrules as _g
        ranked = _g.facts(ranked, sit, dex, persona, mem)
    except Exception:
        pass
    if persona.plan > 0:
        from . import plan as _plan
        ranked = _plan.apply(ranked, sit, dex, mem, persona)
    if persona.rules > 0 and rng.random() < persona.rules:
        try:
            from . import rules
            ranked = rules.apply(ranked, sit, dex, mem)
        except Exception:                      # a bug in the rule layer must never cost a turn
            pass
        try:
            from . import globalrules as _g
            ranked = _g.style(ranked, sit, dex, persona, mem)
        except Exception:
            pass
    if persona.noise > 0:
        ranked = sorted((replace(a, score=a.score + rng.gauss(0, persona.noise)) for a in ranked),
                        key=lambda a: -a.score)
    if len(ranked) >= 2 and persona.mixup > 0 and rng.random() < persona.mixup:
        # runner-up, but never a clearly bad one (otherwise the "mix-up" is just throwing)
        # (0.8: only a near-tie. A far weaker move is never "a mix-up", it is just a blunder)
        if ranked[1].score >= max(0.15, ranked[0].score * 0.8):
            return replace(ranked[1], why=ranked[1].why + " [mixup]", alt=ranked[0].name)
    if len(ranked) >= 2 and persona.explore > 0 and rng.random() < persona.explore:
        top = [a for a in ranked[:3] if a.score >= max(0.1, ranked[0].score * 0.8)]
        if len(top) >= 2:
            pick = rng.choices(top, weights=[max(a.score, 0.01) for a in top])[0]
            return pick if pick is ranked[0] else replace(pick, why=pick.why + " [explore]", alt=ranked[0].name)
    return ranked[0]


def pick_forced_switch(sit: Situation, dex: Dex, persona: Persona, rng: Optional[random.Random] = None, mem=None) -> Optional[str]:
    """Choose the replacement after a faint (or after U-turn-like effects). `sit.me` is the dead/old mon and ignored."""
    if persona.cart_plus:
        from . import thorton
        try:
            r = thorton.forced_switch(sit, dex, persona, rng, mem)
            if r:
                return r
        except Exception:
            pass
    if persona.script.startswith("coach"):
        from . import coachbot
        try:
            r = coachbot.forced_switch(sit, dex, persona, rng)
            if r:
                return r
        except Exception:
            pass
    elif persona.script in ENGINE_SCRIPTS:
        try:
            r = _engine_bot(persona.script).forced_switch(sit, dex, persona, rng, mem)
            if r:
                return r
        except Exception:
            pass
    elif persona.script == "johnny":
        from . import johnny
        try:
            r = johnny.forced_switch(sit, dex, persona, rng)
            if r:
                return r
        except Exception:
            pass
    elif persona.script:
        from . import spenser
        try:
            sit = spenser.sanitize(sit, dex, forced=True)
            r = spenser.forced_switch(sit, dex, persona, rng)
            if r:
                return r
        except Exception:
            pass
    if persona.depth > 0:
        from .search import search_forced_switch
        try:
            r = search_forced_switch(sit, dex, persona, rng)
            if r:
                return r
        except Exception:
            pass
    best, best_s = None, -9.0
    from . import globalrules as _g
    for b in sit.bench:
        take = _foe_best_hit(dex, sit, b)
        give = max([a for a, _, _ in _dmg_list(dex, b, sit.foe, _field(sit))] or [0.0])
        f = _faster(b, sit.foe)
        s = 0.5 * give - 0.5 * take + (0.1 if f else 0.0) + 0.3 * b.hp_frac
        if _g.on(persona, "entry"):
            cost = _g.entry_cost(sit, b)
            s -= cost
            if cost >= b.hp_frac:
                s -= 5.0                                     # our own Spikes would knock it out on the way in
            elif cost + take >= b.hp_frac * 0.95:
                s -= 0.6
        if b.status == "slp":
            s -= 0.3
        s += fav_bonus(persona, b.comb.species)
        if persona.plan > 0 and not persona.cartridge:
            from . import plan as _plan
            s += _plan.forced_bonus(sit, dex, persona, b)
        if ml._mid(sit.my_last_move) == "batonpass":
            s += ml.pass_receiver_bonus(sit, dex, b)
        try:
            from .search import forced_switch_bonus
            s += forced_switch_bonus(sit, dex, persona, b.comb.species)
        except Exception:
            pass
        if s > best_s:
            best, best_s = b.comb.species, s
    return best


# bots made by the `coach` command (examples/coach/*.json) become personas too
try:
    from .coachreg import register_all as _register_coaches
    _register_coaches(PERSONAS, Persona)
except Exception:
    pass
