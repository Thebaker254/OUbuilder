"""The roguelike's local web page: `python -m ou_builder rogue`.  Listens on 127.0.0.1 only; every call needs the token that the
page we served carries (so other websites cannot drive it). Python standard library only."""
from __future__ import annotations

import json
import os
import re
import secrets
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Callable, Optional

from . import rogue_battle, rogue_data, rogue_game
from .ids import to_id

HERE = os.path.dirname(os.path.abspath(__file__))
PAGE = os.path.join(HERE, "web", "rogue.html")


def species_types_of(dex):
    def types(showdown_name: str):
        for n in (showdown_name, showdown_name.split("-")[0]):
            try:
                return dex.get_species(n)["types"]
            except KeyError:
                continue
        return ["Normal"]
    return types


def default_runner(persona: str, fmt: str):
    import asyncio

    def run(my_text, foe_text, dex):
        return asyncio.run(rogue_battle.fight(my_text, foe_text, dex, persona, fmt))
    return run


class RogueApp:
    """All the game logic behind the page, so tests can call it without HTTP."""

    def __init__(self, dex, save_path: str, runner: Optional[Callable] = None, seed: Optional[int] = None, persona: str = "greedy",
                 fmt: str = rogue_battle.FORMAT, pokemon_csv: Optional[str] = None):
        self.dex, self.save_path = dex, save_path
        self.runner = runner or default_runner(persona, fmt)
        self.lock = threading.RLock()
        self.run = rogue_game.Run(rogue_data.load_pokemon(pokemon_csv), rogue_data.load_moves(dex), rogue_data.load_items(),
                                  species_types_of(dex), seed=seed, dex=dex)
        self.error = ""
        self.thread: Optional[threading.Thread] = None
        if rogue_game.load_run(self.run, save_path) and self.run.phase == "battling":
            self.run.phase = "prepare"                    # the server stopped mid-battle: it doesn't count

    def save(self):
        rogue_game.save_run(self.run, self.save_path)

    def state(self) -> dict:
        with self.lock:
            v = self.run.view()
            v["error"] = self.error
            return v

    def act(self, action: str, body: dict) -> dict:
        """Run one player action; raises RunError for things that aren't allowed."""
        r = self.run
        with self.lock:
            self.error = ""
            if action == "new":
                if self.thread and self.thread.is_alive():
                    raise rogue_game.RunError("Wait for the battle to finish.")
                r.reset()
            elif action == "starter":
                r.choose_starter(int(body["index"]))
            elif action == "buy":
                r.buy(body["kind"], int(body["uid"]))
            elif action == "give":
                (r.give_move if body["kind"] == "move" else r.give_item)(int(body["uid"]), int(body["mon"]))
            elif action == "take":
                (r.take_move if body["kind"] == "move" else r.take_item)(int(body["mon"]), int(body["uid"]))
            elif action == "hold":
                r.make_held(int(body["mon"]), int(body["uid"]))
            elif action == "sell":
                r.sell(body["kind"], int(body["uid"]), int(body["mon"]) if body.get("mon") is not None else None)
            elif action == "battle":
                self.start_battle()
            elif action == "ack":
                r.acknowledge()
            else:
                raise rogue_game.RunError("Unknown action.")
            self.save()
            return self.state()

    def start_battle(self):
        r = self.run
        sides = r.begin_battle()
        area = r.area
        mine = rogue_battle.team_text(sides["mine"], r)
        foe = rogue_battle.team_text(sides["enemy"], r)

        def work():
            try:
                res = self.runner(mine, foe, self.dex)
                with self.lock:
                    r.finish_battle(res.get("won"), res.get("log") or [], area)
                    self.save()
            except BaseException as ex:                   # no server, a rejected team ...: the battle doesn't count
                with self.lock:
                    r.phase = "prepare"
                    self.error = f"The battle could not be played ({type(ex).__name__}: {ex}). Is the Showdown server running?"
                    self.save()
        self.thread = threading.Thread(target=work, daemon=True)
        self.thread.start()

    def replay(self) -> dict:
        with self.lock:
            p = self.run.pending
            if not p:
                return {"log": []}
            return {"log": p["log"], "wave": p["wave"], "area": p["area"]}


def make_handler(app: RogueApp, token: str, port: int):
    page = open(PAGE, encoding="utf-8").read().replace("__TOKEN__", token)

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _host_ok(self) -> bool:
            host = (self.headers.get("Host") or "").split(":")[0]
            return host in ("127.0.0.1", "localhost")

        def _send(self, code: int, body: bytes, ctype: str):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, code: int, obj):
            self._send(code, json.dumps(obj).encode("utf-8"), "application/json")

        def do_GET(self):
            if not self._host_ok():
                return self._json(403, {"error": "bad host"})
            path = self.path.split("?")[0]
            if path == "/":
                return self._send(200, page.encode("utf-8"), "text/html; charset=utf-8")
            if self.headers.get("X-Token") != token:
                return self._json(403, {"error": "bad token"})
            if path == "/api/state":
                return self._json(200, app.state())
            if path == "/api/replay":
                return self._json(200, app.replay())
            self._json(404, {"error": "not found"})

        def do_POST(self):
            if not self._host_ok() or self.headers.get("X-Token") != token:
                return self._json(403, {"error": "bad token"})
            m = re.match(r"^/api/([a-z]+)$", self.path.split("?")[0])
            if not m:
                return self._json(404, {"error": "not found"})
            try:
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n) or b"{}") if n else {}
                return self._json(200, app.act(m.group(1), body))
            except rogue_game.RunError as ex:
                return self._json(400, {"error": str(ex)})
            except (KeyError, ValueError, TypeError) as ex:
                return self._json(400, {"error": f"bad request ({ex})"})

    return H


def serve(app: RogueApp, port: int = 8765, open_browser: bool = True):
    token = secrets.token_hex(16)
    httpd = ThreadingHTTPServer(("127.0.0.1", port), make_handler(app, token, port))
    url = f"http://127.0.0.1:{port}/"
    print(f"Roguelike running at {url}  (Ctrl+C to stop)", flush=True)
    if open_browser:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
