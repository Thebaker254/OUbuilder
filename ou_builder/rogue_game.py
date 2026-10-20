"""The roguelike's rules (no battles, no web): money, shop, inventory, enemy teams. Everything here is plain data in / data out so it
can be tested without a Showdown server. The numbers a person may want to tweak are the constants just below."""
from __future__ import annotations

import json
import math
import os
import random
from typing import Dict, List, Optional

from . import rogue_data as rd

START_MONEY = 3
WIN_REWARD = 4              # paid after every battle (the plan: tweak later)
LOSS_REWARD = 4             # also paid after a loss, so a bad fight is not a dead end
SELL_PRICE = 2              # a Pokemon, a move or an item sells for this
ITEM_PRICE = 6
MAX_TEAM = 6
MAX_MOVES = 4
STARTER_COSTS = (1, 2)      # the first Pokemon is one of three from this price range
STARTER_CHOICES = 3
SHOP_MONS, SHOP_MOVES, SHOP_ITEMS = 3, 3, 3         # at least 2 of each
LIVES = 3
BOSS_WAVE = 40              # every 40th battle is a boss battle: special Pokemon only show up there
ENEMY_PER_BATTLE = 1.2
STARTER_PAYS = True         # the chosen first Pokemon is paid for out of the starting $3


def enemy_budget(battles_done: int) -> int:
    """(battles so far + 1) * 1.2, rounded down."""
    return int(math.floor(round((battles_done + 1) * ENEMY_PER_BATTLE, 9)))


def enemy_extra_moves(battles_done: int) -> int:
    return min(3, battles_done // 2)               # enemy Pokemon learn extra moves as the run goes on


def enemy_items(battles_done: int) -> int:
    return 1 if battles_done >= 4 else 0


class RunError(Exception):
    """A move the player may not make (shown to them as a message)."""


def damaging(moves: Dict[str, dict], mid: str) -> bool:
    return moves[mid]["category"] != "Status"


def power(moves: Dict[str, dict], mid: str) -> int:
    bp = moves[mid]["bp"]
    return bp if bp > 0 else 40                    # variable-power moves count as a middling hit


class Run:
    """One run. `moves` = rogue_data.load_moves(dex); `species_types` maps a Showdown species name to its types (first = primary)."""

    def __init__(self, pokemon: List[dict], moves: Dict[str, dict], items: List[dict], species_types, seed: Optional[int] = None,
                 dex=None):
        self.pokemon, self.moves, self.items, self.dex = pokemon, moves, items, dex
        self.by_name = {p["name"]: p for p in pokemon}
        self.types = species_types
        self.rng = random.Random(seed)
        self.reset()

    # ------------------------------------------------------------------ state
    def reset(self):
        self.uid = 0
        self.phase = "starter"                       # starter -> prepare -> battling -> result -> prepare ... -> over
        self.money = START_MONEY
        self.battles = 0                             # battles fought so far
        self.wins = 0
        self.lives = LIVES
        self.team: List[dict] = []
        self.inv_moves: List[dict] = []
        self.inv_items: List[dict] = []
        self.shop: dict = {"mons": [], "moves": [], "items": []}
        self.area = ""
        self.last_area = ""
        self.starter_choices = self._starter_choices()
        self.enemy: List[dict] = []
        self.pending = None                          # the finished battle waiting to be watched
        self.messages: List[str] = []

    def _next_uid(self) -> int:
        self.uid += 1
        return self.uid

    def to_dict(self) -> dict:
        keys = ("uid", "phase", "money", "battles", "wins", "lives", "team", "inv_moves", "inv_items", "shop", "area", "last_area",
                "starter_choices", "enemy", "pending")
        return {k: getattr(self, k) for k in keys}

    def load_dict(self, d: dict):
        for k, v in d.items():
            setattr(self, k, v)

    # ------------------------------------------------------------------ pieces
    def _types_of(self, name: str) -> List[str]:
        return list(self.types(self.by_name[name]["showdown"]))

    def weighted_moves(self, n: int, exclude=()) -> List[str]:
        pool = [m for m in self.moves if m not in exclude]
        out: List[str] = []
        for _ in range(min(n, len(pool))):
            ws = [rd.move_weight(self.moves[m]["pp"]) for m in pool]
            pick = self.rng.choices(pool, ws)[0]
            out.append(pick)
            pool.remove(pick)
        return out

    def starting_move(self, name: str) -> str:
        """One random move of the Pokemon's primary type, chosen by PP weight."""
        ptype = self._types_of(name)[0]
        pool = [m for m, v in self.moves.items() if v["type"] == ptype]
        if not pool:
            pool = list(self.moves)
        return self.rng.choices(pool, [rd.move_weight(self.moves[m]["pp"]) for m in pool])[0]

    def new_mon(self, name: str, extra_moves: int = 0, items: int = 0) -> dict:
        mv = [self.starting_move(name)]
        mv += self.weighted_moves(extra_moves, exclude=mv)
        mon = {"uid": self._next_uid(), "name": name, "moves": [{"uid": self._next_uid(), "id": m} for m in mv[:MAX_MOVES]],
               "items": []}
        for it in self.rng.sample(self.items, min(items, len(self.items))):
            mon["items"].append({"uid": self._next_uid(), "id": it["id"]})
        return mon

    def _starter_choices(self) -> List[str]:
        pool = [p["name"] for p in self.pokemon if not p["special"] and p["areas"] and STARTER_COSTS[0] <= p["cost"] <= STARTER_COSTS[1]]
        return self.rng.sample(pool, min(STARTER_CHOICES, len(pool)))

    def pick_area(self) -> str:
        opts = [a for a in rd.AREAS if a != self.last_area] or rd.AREAS
        return self.rng.choice(opts)

    # ------------------------------------------------------------------ starting a run
    def choose_starter(self, index: int):
        if self.phase != "starter":
            raise RunError("The run has already started.")
        try:
            name = self.starter_choices[index]
        except IndexError:
            raise RunError("No such Pokemon.")
        if STARTER_PAYS:
            self.money -= self.by_name[name]["cost"]
        self.team.append(self.new_mon(name))
        it = self.rng.choice(self.items)
        self.inv_items.append({"uid": self._next_uid(), "id": it["id"]})
        for m in self.weighted_moves(2):
            self.inv_moves.append({"uid": self._next_uid(), "id": m})
        self.area = self.pick_area()
        self.phase = "prepare"
        self.starter_choices = []

    # ------------------------------------------------------------------ the shop
    def make_shop(self, area: str):
        """Pokemon from the area I just fought in, priced near my team's average; plus moves (by PP odds) and items."""
        pool = [p for p in self.pokemon if area in p["areas"] and not p["special"] and p["cost"] > 0]
        avg = sum(self.by_name[m["name"]]["cost"] for m in self.team) / len(self.team) if self.team else 1.0
        near = [p for p in pool if abs(p["cost"] - avg) <= 0.5]
        self.rng.shuffle(near)
        chosen = near[:SHOP_MONS]
        if len(chosen) < SHOP_MONS:                        # not enough at that price: the closest ones
            rest = [p for p in pool if p not in chosen]
            self.rng.shuffle(rest)
            rest.sort(key=lambda p: abs(p["cost"] - avg))
            chosen += rest[:SHOP_MONS - len(chosen)]
        self.shop = {
            "mons": [{"uid": self._next_uid(), "name": p["name"], "price": p["cost"]} for p in chosen],
            "moves": [{"uid": self._next_uid(), "id": m, "price": rd.move_price(self.moves[m]["pp"])}
                      for m in self.weighted_moves(SHOP_MOVES)],
            "items": [{"uid": self._next_uid(), "id": it["id"], "price": ITEM_PRICE}
                      for it in self.rng.sample(self.items, min(SHOP_ITEMS, len(self.items)))],
        }

    def buy(self, kind: str, uid: int):
        self._need("prepare")
        key = {"mon": "mons", "move": "moves", "item": "items"}.get(kind)
        if key is None:
            raise RunError("Unknown shop item.")
        entry = next((e for e in self.shop[key] if e["uid"] == uid), None)
        if entry is None:
            raise RunError("That is no longer in the shop.")
        if entry["price"] > self.money:
            raise RunError(f"You need ${entry['price']} for that.")
        if kind == "mon" and len(self.team) >= MAX_TEAM:
            raise RunError(f"Your team is full ({MAX_TEAM}). Sell a Pokemon first.")
        self.money -= entry["price"]
        self.shop[key] = [e for e in self.shop[key] if e["uid"] != uid]
        if kind == "mon":
            self.team.append(self.new_mon(entry["name"]))
        elif kind == "move":
            self.inv_moves.append({"uid": self._next_uid(), "id": entry["id"]})
        else:
            self.inv_items.append({"uid": self._next_uid(), "id": entry["id"]})

    # ------------------------------------------------------------------ inventory
    def _need(self, *phases):
        if self.phase not in phases:
            raise RunError("You can't do that right now.")

    def _mon(self, uid: int) -> dict:
        m = next((m for m in self.team if m["uid"] == uid), None)
        if m is None:
            raise RunError("No such Pokemon.")
        return m

    def add_move(self, mon: dict, mid: str) -> Optional[str]:
        """Give `mon` the move. With 4 already, one is lost: the weakest damaging move when adding a damaging one, a random
        'other' move when adding an 'other' one. Returns the id of the move that was lost (or None)."""
        if mid in [m["id"] for m in mon["moves"]]:
            raise RunError(f"{mon['name']} already knows {self.moves[mid]['name']}.")
        entry = {"uid": self._next_uid(), "id": mid}
        if len(mon["moves"]) < MAX_MOVES:
            mon["moves"].append(entry)
            return None
        dmg = [m for m in mon["moves"] if damaging(self.moves, m["id"])]
        oth = [m for m in mon["moves"] if not damaging(self.moves, m["id"])]

        def weakest(ms):
            low = min(power(self.moves, m["id"]) for m in ms)
            return self.rng.choice([m for m in ms if power(self.moves, m["id"]) == low])
        if damaging(self.moves, mid):
            lost = weakest(dmg) if dmg else self.rng.choice(oth)
        else:
            lost = self.rng.choice(oth) if oth else weakest(dmg)
        mon["moves"][mon["moves"].index(lost)] = entry
        return lost["id"]

    def give_move(self, inv_uid: int, mon_uid: int):
        self._need("prepare")
        mon = self._mon(mon_uid)
        mv = next((m for m in self.inv_moves if m["uid"] == inv_uid), None)
        if mv is None:
            raise RunError("That move is not in your inventory.")
        lost = self.add_move(mon, mv["id"])
        self.inv_moves.remove(mv)
        label = self.moves[mv["id"]]["name"]
        self.say(f"{mon['name']} learned {label}." + (f" It forgot {self.moves[lost]['name']}." if lost else ""))

    def give_item(self, inv_uid: int, mon_uid: int):
        self._need("prepare")
        mon = self._mon(mon_uid)
        it = next((i for i in self.inv_items if i["uid"] == inv_uid), None)
        if it is None:
            raise RunError("That item is not in your inventory.")
        self.inv_items.remove(it)
        mon["items"].append(it)

    def make_held(self, mon_uid: int, item_uid: int):
        """A Pokemon can carry several items, but only the first one is held in battle. This moves one to the front."""
        self._need("prepare")
        mon = self._mon(mon_uid)
        it = next((i for i in mon["items"] if i["uid"] == item_uid), None)
        if it is None:
            raise RunError("It doesn't carry that.")
        mon["items"].remove(it)
        mon["items"].insert(0, it)

    def take_move(self, mon_uid: int, move_uid: int):
        """Put a move back into the inventory. Every Pokemon keeps at least one move."""
        self._need("prepare")
        mon = self._mon(mon_uid)
        mv = next((m for m in mon["moves"] if m["uid"] == move_uid), None)
        if mv is None:
            raise RunError("It doesn't know that move.")
        if len(mon["moves"]) <= 1:
            raise RunError("A Pokemon needs at least one move.")
        mon["moves"].remove(mv)
        self.inv_moves.append(mv)

    def take_item(self, mon_uid: int, item_uid: int):
        self._need("prepare")
        mon = self._mon(mon_uid)
        it = next((i for i in mon["items"] if i["uid"] == item_uid), None)
        if it is None:
            raise RunError("It doesn't carry that.")
        mon["items"].remove(it)
        self.inv_items.append(it)

    def sell(self, kind: str, uid: int, mon_uid: Optional[int] = None):
        """Sell a Pokemon, or a move / item (from the inventory, or off a Pokemon when mon_uid is given). Each pays SELL_PRICE."""
        self._need("prepare")
        if kind == "mon":
            mon = self._mon(uid)
            if len(self.team) <= 1:
                raise RunError("You can't sell your last Pokemon.")
            self.team.remove(mon)
            self.inv_moves += mon["moves"]                 # what it carried goes back to the inventory
            self.inv_items += mon["items"]
        elif kind in ("move", "item"):
            if mon_uid is not None:
                mon = self._mon(mon_uid)
                src = mon["moves"] if kind == "move" else mon["items"]
                if kind == "move" and len(src) <= 1:
                    raise RunError("A Pokemon needs at least one move.")
            else:
                src = self.inv_moves if kind == "move" else self.inv_items
            entry = next((e for e in src if e["uid"] == uid), None)
            if entry is None:
                raise RunError("You don't have that.")
            src.remove(entry)
        else:
            raise RunError("You can't sell that.")
        self.money += SELL_PRICE

    # ------------------------------------------------------------------ battles
    def build_enemy(self) -> List[dict]:
        """The next enemy team: total cost = floor((battles + 1) * 1.2), from the next area. A boss wave adds a special Pokemon."""
        budget = enemy_budget(self.battles)
        wave = self.battles + 1
        pool = [p for p in self.pokemon if self.area in p["areas"] and not p["special"] and p["cost"] > 0]
        team: List[dict] = []
        left = budget
        if wave % BOSS_WAVE == 0:
            bosses = [p for p in self.pokemon if p["special"] and p["cost"] <= budget] or \
                     sorted([p for p in self.pokemon if p["special"]], key=lambda p: p["cost"])[:3]
            boss = self.rng.choice(bosses)
            team.append(boss)
            left -= boss["cost"]
        while len(team) < MAX_TEAM and left > 0:
            fits = [p for p in pool if p["cost"] <= left]
            if not fits:
                break
            target = left / max(1, MAX_TEAM - len(team))
            fits.sort(key=lambda p: abs(p["cost"] - target))
            team.append(self.rng.choice(fits[:5]))
            left -= team[-1]["cost"]
        if not team:                                       # nothing at this price in this area: the cheapest there is
            cheapest = min(p["cost"] for p in pool)
            team.append(self.rng.choice([p for p in pool if p["cost"] == cheapest]))
        extra, held = enemy_extra_moves(self.battles), enemy_items(self.battles)
        self.enemy = [self.new_mon(p["name"], extra, held) for p in team]
        return self.enemy

    def begin_battle(self) -> dict:
        self._need("prepare")
        if not self.team:
            raise RunError("You have no Pokemon.")
        self.build_enemy()
        self.phase = "battling"
        return {"mine": self.team, "enemy": self.enemy}

    def finish_battle(self, won: Optional[bool], log: List[str], area_fought: str):
        """The battle is over (not yet watched). The result is held back until the player has watched the replay."""
        self.pending = {"won": bool(won), "log": log, "area": area_fought, "wave": self.battles + 1}
        self.phase = "result"

    def acknowledge(self) -> dict:
        """The player watched the replay: pay out, count the battle, restock the shop from the area just fought, pick the next area."""
        self._need("result")
        res = self.pending
        self.pending = None
        won = res["won"]
        self.battles += 1
        if won:
            self.wins += 1
        else:
            self.lives -= 1
        self.money += WIN_REWARD if won else LOSS_REWARD
        if self.lives <= 0:
            self.phase = "over"
            return {"won": won, "over": True}
        self.last_area = res["area"]
        self.make_shop(res["area"])
        self.area = self.pick_area()
        self.phase = "prepare"
        return {"won": won, "over": False}

    def say(self, text: str):
        self.messages.append(text)
        del self.messages[:-20]

    # ------------------------------------------------------------------ view for the page
    def view(self) -> dict:
        def mon_view(m):
            sp = self.by_name.get(m["name"], {})
            return {"uid": m["uid"], "name": m["name"], "showdown": sp.get("showdown", m["name"]), "cost": sp.get("cost", 0),
                    "types": self._types_of(m["name"]) if m["name"] in self.by_name else [],
                    "moves": [self.move_view(x) for x in m["moves"]], "items": [self.item_view(x) for x in m["items"]]}
        return {
            "phase": self.phase, "money": self.money, "battles": self.battles, "wins": self.wins, "lives": self.lives,
            "wave": self.battles + 1, "area": self.area, "boss": (self.battles + 1) % BOSS_WAVE == 0,
            "enemy_budget": enemy_budget(self.battles),
            "team": [mon_view(m) for m in self.team],
            "inv_moves": [self.move_view(x) for x in self.inv_moves], "inv_items": [self.item_view(x) for x in self.inv_items],
            "shop": {"mons": [dict(e, **{"showdown": self.by_name[e["name"]]["showdown"],
                                           "types": self._types_of(e["name"])}) for e in self.shop["mons"]],
                     "moves": [dict(self.move_view(e), price=e["price"]) for e in self.shop["moves"]],
                     "items": [dict(self.item_view(e), price=e["price"]) for e in self.shop["items"]]},
            "starters": [{"index": i, "name": n, "showdown": self.by_name[n]["showdown"], "cost": self.by_name[n]["cost"],
                          "types": self._types_of(n)} for i, n in enumerate(self.starter_choices)],
            "messages": self.messages, "limits": {"team": MAX_TEAM, "moves": MAX_MOVES, "sell": SELL_PRICE},
        }

    def move_view(self, e: dict) -> dict:
        m = self.moves[e["id"]]
        return {"uid": e["uid"], "id": e["id"], "name": m["name"], "type": m["type"], "category": m["category"], "bp": m["bp"], "pp": m["pp"]}

    def item_view(self, e: dict) -> dict:
        it = next((i for i in self.items if i["id"] == e["id"]), None) or {"name": e["id"], "desc": ""}
        return {"uid": e["uid"], "id": e["id"], "name": it["name"], "desc": it["desc"]}


# --------------------------------------------------------------------------- saving

def save_run(run: Run, path: str):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(run.to_dict(), f)
    os.replace(tmp, path)


def load_run(run: Run, path: str) -> bool:
    try:
        with open(path, encoding="utf-8") as f:
            run.load_dict(json.load(f))
        return True
    except (OSError, ValueError):
        return False
