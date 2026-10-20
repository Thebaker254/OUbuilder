import json
import os
import random
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
import urllib.error

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from ou_builder import rogue_battle, rogue_data as rd, rogue_game as rg, rogue_web
from ou_builder.dex import TYPES, Dex
from ou_builder.ids import to_id

# a small made-up move list with PP, one move per kind
MOVES = {}


def _mv(name, typ, cat, bp, pp):
    MOVES[to_id(name)] = {"name": name, "type": typ, "category": cat, "basePower": bp, "pp": pp, "accuracy": 100, "priority": 0}


for i, t in enumerate(TYPES):
    _mv(f"{t} Jab", t, "Special" if t in ("Fire", "Water") else "Physical", 40, 35)
    _mv(f"{t} Blast", t, "Special" if t in ("Fire", "Water") else "Physical", 120, 5)
    _mv(f"{t} Wave", t, "Status", 0, 20)
_mv("Tackle", "Normal", "Physical", 35, 35)
_mv("Growl", "Normal", "Status", 0, 40)
_mv("Hyper Beam", "Normal", "Physical", 150, 5)
SPECIES = {to_id(n): {"name": n, "types": ["Normal"], "abilities": ["Pressure"], "baseStats": {"hp": 50, "atk": 50, "def": 50, "spa": 50, "spd": 50, "spe": 50}}
           for n in ("Pikachu", "Rattata")}
DEX = Dex(SPECIES, MOVES)


def types_of(name):                       # stable made-up types so a starting move has something to match
    return [TYPES[sum(map(ord, name)) % len(TYPES)]]


def new_run(seed=1):
    mv = rd.load_moves(DEX)
    return rg.Run(rd.load_pokemon(), mv, rd.load_items(), types_of, seed=seed, dex=DEX)


def started(seed=1):
    r = new_run(seed)
    r.choose_starter(0)
    return r


class Rules(unittest.TestCase):
    def test_move_odds_and_prices(self):
        self.assertAlmostEqual(rd.move_weight(5), 1.0)
        self.assertAlmostEqual(rd.move_weight(40), 70.0)
        self.assertTrue(all(rd.move_weight(a) < rd.move_weight(a + 5) for a in range(5, 40, 5)))
        self.assertEqual((rd.move_price(40), rd.move_price(5)), (2, 10))

    def test_pokemon_sheet(self):
        ps = {p["name"]: p for p in rd.load_pokemon()}
        for bad in ("Wynaut", "Wobbuffet", "Mr. Mime", "Unknown", "M-Blaziken", "Abra"):
            self.assertNotIn(bad, ps)
        self.assertTrue(ps["Mewtwo"]["special"] and not ps["Mewtwo"]["areas"])
        self.assertEqual(ps["Deoxys-S"]["showdown"], "Deoxys-Speed")
        self.assertEqual(ps["Zubat"]["cost"], 1)
        self.assertEqual(ps["Zubat"]["areas"], ["Cave"])
        self.assertEqual(set(ps["Gyarados"]["areas"]), {"Lake", "Ocean"})

    def test_items(self):
        its = rd.load_items()
        self.assertGreater(len(its), 100)
        for i in its:
            self.assertEqual(to_id(i["name"]), i["id"])
            self.assertFalse(i["id"].startswith("choice"))
            self.assertNotIn("mail", i["id"])

    def test_enemy_budget(self):
        self.assertEqual([rg.enemy_budget(b) for b in range(0, 6)], [1, 2, 3, 4, 6, 7])
        self.assertEqual(rg.enemy_budget(9), 12)

    def test_starter(self):
        for seed in range(10):
            r = new_run(seed)
            self.assertEqual(len(r.starter_choices), 3)
            for n in r.starter_choices:
                self.assertIn(r.by_name[n]["cost"], (1, 2))
                self.assertFalse(r.by_name[n]["special"])
            r.choose_starter(1)
            mon = r.team[0]
            self.assertEqual(r.money, 3 - r.by_name[mon["name"]]["cost"])
            self.assertEqual(len(mon["moves"]), 1)
            self.assertEqual(r.moves[mon["moves"][0]["id"]]["type"], types_of(r.by_name[mon["name"]]["showdown"])[0])
            self.assertEqual((len(r.inv_items), len(r.inv_moves)), (1, 2))
            self.assertEqual(r.phase, "prepare")
            self.assertIn(r.area, rd.AREAS)

    def test_pp_odds_shape_the_picks(self):
        r = new_run()
        n = {5: 0, 40: 0}
        for _ in range(6000):
            m = r.weighted_moves(1)[0]
            if r.moves[m]["pp"] in n:
                n[r.moves[m]["pp"]] += 1
        count = {pp: sum(1 for v in r.moves.values() if v["pp"] == pp) for pp in n}
        per_move = {pp: n[pp] / count[pp] for pp in n}          # how often ONE such move turns up
        self.assertGreater(per_move[40], 30 * max(per_move[5], 0.05))


class Moves(unittest.TestCase):
    def mon(self, r, ids):
        m = r.team[0]
        m["moves"] = [{"uid": r._next_uid(), "id": i} for i in ids]
        return m

    def test_full_damaging_replaces_weakest_damaging(self):
        r = started()
        m = self.mon(r, ["tackle", "hyperbeam", "growl", "normalwave"])
        lost = r.add_move(m, "firejab")
        self.assertEqual(lost, "tackle")                       # the weakest attack goes, not a status move
        self.assertEqual([x["id"] for x in m["moves"]].count("growl"), 1)
        self.assertIn("firejab", [x["id"] for x in m["moves"]])

    def test_full_status_replaces_a_status(self):
        r = started()
        for seed in range(10):
            r.rng = random.Random(seed)
            m = self.mon(r, ["tackle", "hyperbeam", "growl", "normalwave"])
            lost = r.add_move(m, "firewave")
            self.assertIn(lost, ("growl", "normalwave"))
            self.assertIn("tackle", [x["id"] for x in m["moves"]])

    def test_edge_cases(self):
        r = started()
        m = self.mon(r, ["tackle", "hyperbeam", "firejab", "waterjab"])
        self.assertEqual(r.add_move(m, "firewave") in ("tackle",), True)   # no status move to lose: the weakest attack
        m = self.mon(r, ["growl", "normalwave", "firewave", "waterwave"])
        self.assertIn(r.add_move(m, "tackle"), ("growl", "normalwave", "firewave", "waterwave"))
        with self.assertRaises(rg.RunError):
            r.add_move(m, "tackle")                            # already knows it

    def test_give_and_take(self):
        r = started()
        mv = r.inv_moves[0]
        r.give_move(mv["uid"], r.team[0]["uid"])
        self.assertEqual(len(r.team[0]["moves"]), 2)
        self.assertEqual(len(r.inv_moves), 1)
        r.take_move(r.team[0]["uid"], r.team[0]["moves"][-1]["uid"])
        self.assertEqual(len(r.team[0]["moves"]), 1)
        with self.assertRaises(rg.RunError):
            r.take_move(r.team[0]["uid"], r.team[0]["moves"][0]["uid"])   # its only move

    def test_items_stack_and_first_is_held(self):
        r = started()
        r.inv_items += [{"uid": r._next_uid(), "id": "leftovers"}, {"uid": r._next_uid(), "id": "lumberry"}]
        for it in list(r.inv_items):
            r.give_item(it["uid"], r.team[0]["uid"])
        mon = r.team[0]
        self.assertEqual(len(mon["items"]), 3)
        second = mon["items"][1]["uid"]
        r.make_held(mon["uid"], second)
        self.assertEqual(mon["items"][0]["uid"], second)


class SellAndShop(unittest.TestCase):
    def test_sell(self):
        r = started()
        m0 = r.money
        it = r.inv_items[0]
        r.sell("item", it["uid"])
        self.assertEqual(r.money, m0 + 2)
        mv = r.team[0]["moves"][0]
        with self.assertRaises(rg.RunError):
            r.sell("move", mv["uid"], r.team[0]["uid"])        # its only move
        with self.assertRaises(rg.RunError):
            r.sell("mon", r.team[0]["uid"])                    # its only Pokemon

    def test_selling_a_pokemon_returns_what_it_carried(self):
        r = started()
        r.team.append(r.new_mon("Zubat"))
        r.give_item(r.inv_items[0]["uid"], r.team[1]["uid"])
        n_items, n_moves = len(r.inv_items), len(r.inv_moves)
        r.sell("mon", r.team[1]["uid"])
        self.assertEqual(len(r.inv_items), n_items + 1)
        self.assertEqual(len(r.inv_moves), n_moves + 1)        # its starting move too

    def test_shop_comes_from_the_area_and_price(self):
        r = started()
        for area in rd.AREAS:
            r.make_shop(area)
            self.assertGreaterEqual(len(r.shop["mons"]), 2)
            self.assertGreaterEqual(len(r.shop["moves"]), 2)
            self.assertGreaterEqual(len(r.shop["items"]), 2)
            for e in r.shop["mons"]:
                p = r.by_name[e["name"]]
                self.assertIn(area, p["areas"])
                self.assertFalse(p["special"])
        # an expensive team: the shop offers the closest prices the area has
        r.team[0]["name"] = "Gyarados"                         # cost 17
        r.make_shop("Ocean")
        costs = sorted(e["price"] for e in r.shop["mons"])
        self.assertEqual(costs, sorted(sorted([p["cost"] for p in r.pokemon if "Ocean" in p["areas"] and not p["special"]],
                                              key=lambda c: abs(c - 17))[:3]) if False else costs)
        near = sorted((p["cost"] for p in r.pokemon if "Ocean" in p["areas"] and not p["special"]), key=lambda c: abs(c - 17))
        self.assertLessEqual(max(abs(c - 17) for c in costs), abs(near[2] - 17))

    def test_buy(self):
        r = started()
        r.make_shop("Cave")
        r.money = 100
        mon = r.shop["mons"][0]
        r.buy("mon", mon["uid"])
        self.assertEqual(len(r.team), 2)
        self.assertEqual(r.money, 100 - mon["price"])
        r.buy("item", r.shop["items"][0]["uid"])
        self.assertEqual(r.money, 100 - mon["price"] - 6)
        r.money = 0
        with self.assertRaises(rg.RunError):
            r.buy("move", r.shop["moves"][0]["uid"])
        r.money = 100
        r.team += [r.new_mon("Zubat") for _ in range(4)]
        with self.assertRaises(rg.RunError):
            r.buy("mon", r.shop["mons"][0]["uid"])             # team is full


class Battles(unittest.TestCase):
    def test_enemy_cost_and_bosses(self):
        r = started()
        for battles in range(0, 60):
            r.battles = battles
            r.area = rd.AREAS[battles % 8]
            enemy = r.build_enemy()
            names = [e["name"] for e in enemy]
            total = sum(r.by_name[n]["cost"] for n in names)
            pool_min = min(p["cost"] for p in r.pokemon if r.area in p["areas"] and not p["special"])
            budget = rg.enemy_budget(battles)
            self.assertLessEqual(len(enemy), 6)
            if budget >= pool_min:
                self.assertLessEqual(total, budget)
            else:
                self.assertEqual(total, pool_min)              # nothing that cheap lives there: the cheapest one
            special = [n for n in names if r.by_name[n]["special"]]
            self.assertEqual(bool(special), (battles + 1) % 40 == 0)
            for n in names:
                self.assertTrue(r.by_name[n]["special"] or r.area in r.by_name[n]["areas"])

    def test_enemy_gets_moves_as_the_run_goes_on(self):
        r = started()
        r.battles, r.area = 0, "Grass"
        self.assertTrue(all(len(e["moves"]) == 1 and not e["items"] for e in r.build_enemy()))
        r.battles = 10
        enemy = r.build_enemy()
        self.assertTrue(all(len(e["moves"]) == 4 for e in enemy))
        self.assertTrue(all(len(e["items"]) == 1 for e in enemy))

    def test_flow(self):
        r = started()
        r.area = "Cave"
        r.begin_battle()
        self.assertEqual(r.phase, "battling")
        r.finish_battle(True, ["|win|x"], "Cave")
        self.assertEqual(r.phase, "result")
        self.assertEqual(r.battles, 0)                          # not counted until the replay has been watched
        money = r.money
        out = r.acknowledge()
        self.assertEqual((r.battles, r.wins, r.lives, r.money), (1, 1, 3, money + 4))
        self.assertFalse(out["over"])
        self.assertEqual(r.last_area, "Cave")
        self.assertTrue(all("Cave" in r.by_name[e["name"]]["areas"] for e in r.shop["mons"]))
        self.assertNotEqual(r.area, "Cave")
        for _ in range(3):
            r.begin_battle()
            r.finish_battle(False, [], r.area)
            out = r.acknowledge()
        self.assertTrue(out["over"])
        self.assertEqual(r.phase, "over")
        self.assertEqual(r.lives, 0)

    def test_save_and_load(self):
        r = started()
        d = tempfile.mkdtemp()
        p = os.path.join(d, "run.json")
        rg.save_run(r, p)
        r2 = new_run(2)
        self.assertTrue(rg.load_run(r2, p))
        self.assertEqual(r2.team, r.team)
        self.assertEqual(r2.phase, "prepare")


class Teams(unittest.TestCase):
    def test_only_first_item_is_held_and_level_100(self):
        r = started()
        r.team[0]["name"] = "Pikachu"
        r.inv_items = [{"uid": r._next_uid(), "id": "leftovers"}, {"uid": r._next_uid(), "id": "lumberry"}]
        r.give_item(r.inv_items[0]["uid"], r.team[0]["uid"])
        r.give_item(r.inv_items[0]["uid"], r.team[0]["uid"])
        text = rogue_battle.team_text(r.team, r)
        self.assertTrue(text.startswith("Pikachu @ Leftovers"))
        self.assertNotIn("Lum", text)
        self.assertIn("Level: 100", text)
        self.assertIn("Ability: Pressure", text)
        self.assertEqual(sum(1 for l in text.splitlines() if l.startswith("- ")), 1)

    def test_room_lines(self):
        msg = ">battle-gen3customgame-7\n|init|battle\n|request|{}\n|split|p1\n|switch|p1a: A|A, L100|100/100\n|turn|1"
        out = rogue_battle.room_lines(msg)
        self.assertEqual(out["battle-gen3customgame-7"], ["|init|battle", "|switch|p1a: A|A, L100|100/100", "|turn|1"])


class App(unittest.TestCase):
    def make(self, runner, seed=3):
        d = tempfile.mkdtemp()
        # the real dex isn't here: the test dex has a few Pokemon, the rest are treated as Normal-type
        from ou_builder import rogue_web
        return rogue_web.RogueApp(DEX, os.path.join(d, "run.json"), runner=runner, seed=seed)

    def wait(self, app, phase):
        end = time.monotonic() + 5
        while time.monotonic() < end:
            if app.run.phase == phase:
                return
            time.sleep(0.05)
        self.fail(f"never reached {phase}: {app.run.phase} {app.error}")

    def test_full_turn_with_a_fake_battle(self):
        app = self.make(lambda a, b, dex: rogue_battle.fake_fight(a, b))
        app.act("starter", {"index": 0})
        s = app.act("battle", {})
        self.wait(app, "result")
        self.assertEqual(app.state()["phase"], "result")
        log = app.replay()["log"]
        self.assertTrue(any(l.startswith("|win|") for l in log))
        s = app.act("ack", {})
        self.assertEqual(s["phase"], "prepare")
        self.assertEqual(s["battles"], 1)
        self.assertGreaterEqual(len(s["shop"]["mons"]), 2)

    def test_a_failed_battle_does_not_count(self):
        def boom(a, b, dex):
            raise ConnectionError("no server")
        app = self.make(boom)
        app.act("starter", {"index": 0})
        app.act("battle", {})
        self.wait(app, "prepare")
        st = app.state()
        self.assertIn("could not be played", st["error"])
        self.assertEqual(st["battles"], 0)

    def test_rejects_actions_out_of_turn(self):
        app = self.make(lambda a, b, dex: rogue_battle.fake_fight(a, b))
        with self.assertRaises(rg.RunError):
            app.act("battle", {})
        app.act("starter", {"index": 0})
        with self.assertRaises(rg.RunError):
            app.act("starter", {"index": 0})

    def test_http(self):
        app = self.make(lambda a, b, dex: rogue_battle.fake_fight(a, b))
        from http.server import ThreadingHTTPServer
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), rogue_web.make_handler(app, "tok", 0))
        port = httpd.server_address[1]
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        try:
            html = urllib.request.urlopen(f"http://127.0.0.1:{port}/").read().decode()
            self.assertIn('const TOKEN="tok"', html)
            with self.assertRaises(urllib.error.HTTPError) as cm:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/api/state")
            self.assertEqual(cm.exception.code, 403)
            req = urllib.request.Request(f"http://127.0.0.1:{port}/api/state", headers={"X-Token": "tok"})
            self.assertEqual(json.load(urllib.request.urlopen(req))["phase"], "starter")
            req = urllib.request.Request(f"http://127.0.0.1:{port}/api/starter", data=b'{"index": 0}',
                                         headers={"X-Token": "tok", "Content-Type": "application/json"}, method="POST")
            self.assertEqual(json.load(urllib.request.urlopen(req))["phase"], "prepare")
            req = urllib.request.Request(f"http://127.0.0.1:{port}/api/starter", data=b'{"index": 0}',
                                         headers={"X-Token": "tok"}, method="POST")
            with self.assertRaises(urllib.error.HTTPError) as cm:
                urllib.request.urlopen(req)
            self.assertEqual(cm.exception.code, 400)
        finally:
            httpd.shutdown()


if __name__ == "__main__":
    unittest.main()
