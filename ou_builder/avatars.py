"""Trainer avatars for the bots: each bot picks one at random the first time it ever logs in, then keeps it forever.

The choice is remembered in runs/avatars.json ({"BotAggro": "erika-gen2", ...}) and sent to the server as `/avatar <id>` after
every login. Where the list of avatar ids comes from, best first:
  1. the Showdown server source: the OFFICIAL_AVATARS sets in server/chat-plugins/avatars.(ts|js) - exactly the ids the server accepts;
  2. a sprites/trainers folder of *.png files in the Showdown folder (or a pokemon-showdown-client folder beside it);
  3. avatar_ids.txt next to this file (a short built-in list, used only when neither is found).
The server answers every login with `|updateuser|name|named|avatar|...`, so the bot checks that the avatar it asked for is the one it
got. An id the server refuses is skipped and another is tried; only an avatar that was confirmed is remembered."""
from __future__ import annotations

import asyncio
import glob
import json
import os
import random
import re
import threading
from typing import Dict, List, Optional

from .ids import to_id

BOOK = os.path.join("runs", "avatars.json")
EARN_GAMES = 50                                  # an evolved bot must survive this many games before it gets an avatar


def is_evolved(agent) -> bool:
    """True for the bots live evolution created (ev3x1 ...): they have to earn an avatar."""
    p = getattr(getattr(agent, "ctx", None), "persona", None)
    from .brain import is_evolved_name
    return bool(p is not None and is_evolved_name(getattr(p, "name", "") or "") and not getattr(p, "avatar", ""))


def forced_of(agent) -> List[str]:
    p = getattr(getattr(agent, "ctx", None), "persona", None)
    return [x.strip() for x in (getattr(p, "avatar", "") or "").split(",") if x.strip()]
_ID = re.compile(r"^[a-z0-9][a-z0-9\-_]{0,60}$")


def _from_server_source(ps_dir: str) -> List[str]:
    out: List[str] = []
    for rel in (("server", "chat-plugins", "avatars.ts"), ("dist", "server", "chat-plugins", "avatars.js"),
                ("server", "chat-plugins", "avatars.js")):
        p = os.path.join(ps_dir, *rel)
        if not os.path.isfile(p):
            continue
        try:
            text = open(p, encoding="utf-8", errors="replace").read()
        except OSError:
            continue
        for m in re.finditer(r"OFFICIAL_AVATARS\w*\s*(?::[^=]+)?=\s*new Set\(\s*\[(.*?)\]", text, re.S):
            out += re.findall(r"""['"]([a-z0-9\-_]+)['"]""", m.group(1))
        if out:
            break
    return out


def _from_sprites(ps_dir: str) -> List[str]:
    roots = [ps_dir, os.path.join(ps_dir, ".."), os.path.join(ps_dir, "..", "pokemon-showdown-client")]
    for r in roots:
        for pat in (os.path.join(r, "play.pokemonshowdown.com", "sprites", "trainers"),
                    os.path.join(r, "sprites", "trainers"), os.path.join(r, "static", "sprites", "trainers")):
            ids = [os.path.splitext(os.path.basename(f))[0] for f in glob.glob(os.path.join(pat, "*.png"))]
            if ids:
                return ids
    return []


def _builtin() -> List[str]:
    p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "avatar_ids.txt")
    try:
        return [l.strip() for l in open(p, encoding="utf-8") if l.strip() and not l.startswith("#")]
    except OSError:
        return []


def avatar_ids(ps_dir: Optional[str] = None) -> List[str]:
    """The avatar ids to choose from (sorted, no duplicates, no '-masters'-style duplicates are removed - all are kept)."""
    ps_dir = ps_dir or os.environ.get("PS_DIR") or ""
    ids: List[str] = []
    if ps_dir and os.path.isdir(ps_dir):
        ids = _from_server_source(ps_dir) or _from_sprites(ps_dir)
    ids = ids or _builtin()
    return sorted({i for i in ids if _ID.match(i)})


def ev_nick(avatar: str) -> str:
    """'Ev' + the first word of the avatar id (everything after the first '-' is ignored): blue-gen3two -> EvBlue."""
    word = re.sub(r"[^A-Za-z0-9]", "", (avatar or "").split("-")[0]).capitalize() or "Bot"
    return ("Ev" + word)[:14]                    # 'Bot' + nick must fit Showdown's 18 characters


def pick_birth(used_avatars, used_nicks, rng: Optional[random.Random] = None, ids: Optional[List[str]] = None):
    """The avatar and nick a newborn Ev bot gets: an avatar nobody wears whose EvName is free, else any free EvName, else a numbered one."""
    rng = rng or random.Random()
    ids = list(ids) if ids else avatar_ids()
    if not ids:
        return "", ""
    low = {n.lower() for n in used_nicks}
    free = [i for i in ids if i not in used_avatars and ev_nick(i).lower() not in low]
    if not free:
        free = [i for i in ids if ev_nick(i).lower() not in low]
    if free:
        av = rng.choice(free)
        return av, ev_nick(av)
    av = rng.choice(ids)
    base = ev_nick(av)[:12]
    k = 2
    while f"{base}{k}".lower() in low:
        k += 1
    return av, f"{base}{k}"


class AvatarBook:
    """username -> avatar id, saved as JSON. One book per process; safe to call from several threads."""

    def __init__(self, path: str = BOOK):
        self.path, self.lock = path, threading.RLock()
        try:
            self.data: Dict[str, str] = json.load(open(path, encoding="utf-8"))
        except (OSError, ValueError):
            self.data = {}

    def get(self, username: str) -> Optional[str]:
        return self.data.get(to_id(username))

    def set(self, username: str, avatar: str):
        with self.lock:
            self.data[to_id(username)] = avatar
            os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
            tmp = self.path + ".tmp"
            json.dump(self.data, open(tmp, "w", encoding="utf-8"), indent=1, sort_keys=True)
            os.replace(tmp, self.path)

    def taken(self) -> set:
        return set(self.data.values())


def parse_updateuser(message: str, username: str) -> Optional[str]:
    """If `message` holds a `|updateuser|NAME|NAMED|AVATAR|...` line for `username`, the avatar id in it (lowercase)."""
    for line in message.splitlines():
        parts = line.split("|")
        if len(parts) >= 5 and parts[1] == "updateuser" and to_id(parts[2]) == to_id(username):
            return parts[4].strip().lower()
    return None


_PM_AVATAR = re.compile(r"sprites/trainers/([a-z0-9][a-z0-9\-_]*)\.png", re.I)


def parse_avatar_pm(message: str) -> Optional[str]:
    """Your server answers /avatar with a private message holding the new trainer picture
    (`|pm| Bot|~|/raw <img src=".../sprites/trainers/chuck.png" ...>`); returns that avatar id, else None."""
    for line in message.splitlines():
        if "|pm|" in line and "/raw" in line:
            m = _PM_AVATAR.search(line)
            if m:
                return m.group(1).lower()
    return None


async def apply_avatar(agent, book: AvatarBook, ids: List[str], rng: Optional[random.Random] = None, tries: int = 3,
                       wait: float = 2.0, say=print, games: Optional[int] = None) -> Optional[str]:
    """Make `agent` wear its avatar: the remembered one, else a new random one that the server confirms. Returns the avatar or None."""
    rng = rng or random.Random()
    client = getattr(agent, "ps_client", None)
    if client is None:
        return None
    name = agent.username
    forced = [x.strip() for x in (getattr(getattr(getattr(agent, "ctx", None), "persona", None), "avatar", "") or "").split(",") if x.strip()]
    remembered = book.get(name)
    if is_evolved(agent) and not forced and not remembered and (games is None or games < EARN_GAMES):
        return None                                # an evolved bot has not earned an avatar yet; it keeps the default for now
    if forced:                                     # a bot with set avatars (Noland, the author bots) only ever wears one of those
        mine = remembered if remembered in forced else None
        cands = [mine] if mine else rng.sample(forced, len(forced))
    else:
        mine = remembered
        cands = [mine] if mine else []
        if not mine:
            pool = [i for i in ids if i not in book.taken()] or list(ids)      # different bots get different avatars while there are enough
            rng.shuffle(pool)
            cands = pool[:tries]
    for av in cands:
        if getattr(agent, "avatar_seen", None) == av:
            ok = True
        else:
            agent.avatar_seen = None
            try:
                fut = asyncio.run_coroutine_threadsafe(client.send_message(f"/avatar {av}"), client.loop)
                await asyncio.wait_for(asyncio.wrap_future(fut), 5)
            except Exception as ex:
                say(f"  {name}: could not send /avatar ({type(ex).__name__}); carrying on without one.")
                return None
            ok = False
            for _ in range(int(wait / 0.25)):
                if getattr(agent, "avatar_seen", None) == av:
                    ok = True
                    break
                await asyncio.sleep(0.25)
        if ok:
            if book.get(name) != av:
                book.set(name, av)
                say(f"  {name}: picked avatar {av}.")
            return av
        if mine:                                   # the remembered one is not accepted right now: keep it, try again next login
            say(f"  {name}: the server did not confirm avatar {av}.")
            return None
    say(f"  {name}: no avatar was accepted by the server ({', '.join(cands) or 'none tried'}); it keeps its default.")
    return None


async def swap_avatar(agent, book: Optional[AvatarBook] = None, wait: float = 2.0, say=print) -> Optional[str]:
    """For a bot with two or more set avatars (Samples): switch to the next one. Called after each finished game. Never raises."""
    try:
        forced = forced_of(agent)
        client = getattr(agent, "ps_client", None)
        if len(forced) < 2 or client is None:
            return None
        book = book or AvatarBook()
        cur = getattr(agent, "avatar_seen", None) or book.get(agent.username)
        nxt = forced[(forced.index(cur) + 1) % len(forced)] if cur in forced else forced[0]
        agent.avatar_seen = None
        fut = asyncio.run_coroutine_threadsafe(client.send_message(f"/avatar {nxt}"), client.loop)
        await asyncio.wait_for(asyncio.wrap_future(fut), 5)
        for _ in range(int(wait / 0.25)):
            if getattr(agent, "avatar_seen", None) == nxt:
                book.set(agent.username, nxt)
                return nxt
            await asyncio.sleep(0.25)
    except Exception:
        pass
    return None


async def setup(agents, ps_dir: Optional[str] = None, book: Optional[AvatarBook] = None, say=print, games_of=None):
    """Give every agent its avatar. Never raises: a failure here must not stop a run."""
    try:
        ids = avatar_ids(ps_dir)
        if not ids and not any(getattr(getattr(getattr(a, "ctx", None), "persona", None), "avatar", "") for a in agents):
            say("  avatars: no avatar list found (set the Showdown folder); bots keep their default avatars.")
            return
        book = book or AvatarBook()
        await asyncio.gather(*(apply_avatar(a, book, ids, say=say, games=(games_of(a) if games_of else None)) for a in agents))      # all bots at once, not one after another
    except Exception as ex:
        say(f"  avatars: skipped ({type(ex).__name__}: {ex})")
