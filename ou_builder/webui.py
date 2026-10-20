"""Browser control panel: `python -m ou_builder ui` (or double-click START_UI.bat).

A tiny web server that only listens on THIS computer (127.0.0.1). The page it serves has buttons and forms for
everything the command line does; each button starts the very same `python -m ou_builder <command>` in the background
and shows its output live. Nothing here needs extra installs (Python standard library only).

Safety: the server refuses requests whose Host header is not localhost, every API call needs a random token that only
the page we served knows (so other websites open in your browser cannot drive it), and the buttons build a fixed list
of arguments from checked values; no text from the page is ever run through a shell."""
from __future__ import annotations

import html
import json
import os
import re
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Dict, List, Optional, Tuple
from urllib.parse import parse_qs, urlparse

from .ids import to_id

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SETTINGS_PATH = os.path.join(ROOT, "data", "ui_settings.json")
EVOLVE_DEFAULTS_PATH = os.path.join(ROOT, "data", "evolve_defaults.json")   # the Overnight form as it was at the last "Start overnight run"
DEFAULT_PS_DIR = ""   # set PS_DIR in .env (see .env.example) or type it into the control page
MAX_LINES = 30000
SHOWDOWN_PORT = 8000
ROGUE_PORT = 8766
NAME_OK = re.compile(r"^[A-Za-z0-9 _.\-+()]{1,120}$")
# bots that can be ticked in the page ("legacy" is only for offline comparisons)
HIDDEN_AGENTS = {"legacy", "guest", "abr", "made0fmoss", "mayo", "mcmeghan", "mielke", "miscauthors", "zinc", "johnald", "samples", "mdragon", "spreek"}


# ----------------------------------------------------------------------------- settings

def load_settings() -> dict:
    s = {"ps_dir": os.environ.get("PS_DIR") or DEFAULT_PS_DIR}
    try:
        with open(SETTINGS_PATH, encoding="utf-8") as f:
            s.update({k: v for k, v in json.load(f).items() if isinstance(v, str)})
    except (OSError, ValueError):
        pass
    return s


def save_settings(s: dict):
    os.makedirs(os.path.dirname(SETTINGS_PATH), exist_ok=True)
    with open(SETTINGS_PATH, "w", encoding="utf-8") as f:
        json.dump(s, f, indent=1)


REPLAY_SKIP = {"humanreplays", "samples"}          # folders under runs/replays that are not the bots' own games
_latest_cache = {"t": 0.0, "v": None}


def replay_tag(path: str) -> str:
    """'battle-gen3ou-145624' from '.../BotNorman - battle-gen3ou-145624.html' (both bots save the same game under their own names)."""
    m = re.search(r"(battle-[a-z0-9]+-\d+)", os.path.basename(path))
    return m.group(1) if m else os.path.basename(path)


_DEXNUM: Dict[str, int] = {}


def _dexnums() -> Dict[str, int]:
    """species id -> national dex number (data/dexnum.json, taken from Showdown's pokedex)."""
    if not _DEXNUM:
        try:
            with open(os.path.join(ROOT, "data", "dexnum.json"), encoding="utf-8") as fh:
                _DEXNUM.update(json.load(fh))
        except Exception:
            pass
    return _DEXNUM


_SPRITE_ZIP = {}


def _sprite_bytes(web_dir: str, num: int, kind: str = "") -> Optional[bytes]:
    """The icon NNNN.png from web/sprites/ (loose files win) or web/sprites.zip; kind "front" / "back": the Ruby / Sapphire battle
    sprite from web/battle_sprites.zip (front/NNNN.png, back/NNNN.png)."""
    name = f"{num:04d}.png"
    if kind:
        name = f"{kind}/{name}"
        zpath = os.path.join(web_dir, "battle_sprites.zip")
    else:
        loose = os.path.join(web_dir, "sprites", name)
        if os.path.isfile(loose):
            with open(loose, "rb") as fh:
                return fh.read()
        zpath = os.path.join(web_dir, "sprites.zip")
    try:
        import zipfile
        z = _SPRITE_ZIP.get(zpath)
        if z is None:
            z = _SPRITE_ZIP[zpath] = zipfile.ZipFile(zpath)
        return z.read(name)
    except Exception:
        return None


def latest_replay(skip_tag: str = "") -> Optional[dict]:
    """The newest saved bot replay (by file time) whose game is not `skip_tag`: {path, tag, mtime, name}. Cached for 2 seconds."""
    now = time.time()
    if skip_tag == "" and _latest_cache["v"] is not None and now - _latest_cache["t"] < 2.0:
        return _latest_cache["v"]
    base = os.path.join(ROOT, "runs", "replays")
    best = []
    try:
        dirs = [e for e in os.scandir(base) if e.is_dir() and e.name.lower() not in REPLAY_SKIP]
    except OSError:
        dirs = []
    for d in dirs:
        try:
            for f in os.scandir(d.path):
                if f.name.endswith(".html") and f.is_file():
                    best.append((f.stat().st_mtime, f.path))
        except OSError:
            continue
    best.sort(reverse=True)
    out = None
    for mt, path in best[:50]:
        if replay_tag(path) != skip_tag:
            out = {"path": os.path.relpath(path, ROOT), "tag": replay_tag(path), "mtime": mt,
                   "name": os.path.basename(path)[:-5]}
            break
    if skip_tag == "":
        _latest_cache.update(t=now, v=out)
    return out


WATCH_SCRIPT = r"""
<div id="obWatch" style="position:fixed;top:0;left:0;right:0;z-index:9999;background:#1f2937;color:#fff;font:13px Verdana,sans-serif;
  padding:6px 12px;display:flex;gap:12px;align-items:center;flex-wrap:wrap">
  <b id="obTitle"></b><span id="obState" style="opacity:.85"></span>
  <span style="flex:1"></span>
  <label style="cursor:pointer"><input type="checkbox" id="obAuto"> Keep watching (load the next new replay when this one ends)</label>
  <span id="obWake" style="opacity:.85"></span>
  <button id="obNext" style="cursor:pointer">Next replay now</button>
</div>
<script>
(function(){
  const TOKEN="__TOKEN__", TAG="__TAG__", TITLE="__TITLE__", TURNS=__TURNS__;
  const qs=new URLSearchParams(location.search);
  const auto=document.getElementById("obAuto"), st=document.getElementById("obState");
  document.getElementById("obTitle").textContent=TITLE;
  document.body.style.paddingTop="44px";
  auto.checked=qs.get("mode")==="auto";
  auto.onchange=()=>{const u=new URL(location.href);u.searchParams.set("mode",auto.checked?"auto":"once");history.replaceState(null,"",u);if(auto.checked&&done)goNext();};
  document.getElementById("obNext").onclick=()=>goNext(true);
  let done=false, played=0, going=false;
  function battle(){try{return window.Replays&&Replays.battle;}catch(e){return null;}}
  function goNext(now){
    if(going)return; going=true;
    const tick=async()=>{
      try{
        const r=await fetch("/api/replay_latest",{headers:{"X-Token":TOKEN}});
        const j=await r.json();
        if(j&&j.tag&&j.tag!==TAG){ st.textContent="Loading the next replay..."; location.href="/watch?mode="+(auto.checked?"auto":"once")+"&_="+Date.now(); return; }
      }catch(e){}
      st.textContent="Waiting for the next game to finish...";
      setTimeout(tick,5000);
    };
    if(now) tick(); else { st.textContent="Finished. Next replay in a few seconds..."; setTimeout(tick,6000); }
  }
  // keep the screen on while this tab is showing (the Screen Wake Lock API, what video sites use); it is dropped whenever the tab is
  // hidden and taken again when it comes back
  const wk=document.getElementById("obWake"); let lock=null;
  async function wake(){
    if(!("wakeLock" in navigator)){ wk.textContent="(this browser cannot keep the screen on)"; return; }
    if(document.visibilityState!=="visible" || lock) return;
    try{ lock=await navigator.wakeLock.request("screen"); wk.textContent="Screen stays on";
         lock.addEventListener("release",()=>{ lock=null; wk.textContent=""; }); }
    catch(e){ wk.textContent="(screen may turn off: "+e.name+")"; }
  }
  document.addEventListener("visibilitychange",()=>{ if(document.visibilityState==="visible") wake(); });
  document.addEventListener("click",()=>wake());
  wake();
  // the player's own settings, chosen by clicking its buttons (it does not remember them between pages): Speed Fast, Music Off, Dark
  const WANT=[["Speed","Fast"],["Music","Off"],["Color scheme","Dark"]];
  function clickSetting(label, choice){
    const els=[...document.querySelectorAll("body *")].filter(e=>e.children.length===0 && e.textContent.trim().replace(/:$/,"")===label);
    for(const lab of els){
      let g=lab;
      for(let up=0; up<4 && g; up++){
        g=g.parentElement; if(!g) break;
        const btn=[...g.querySelectorAll("button, a, input[type=button], [role=button], label")].find(x=>(x.textContent||x.value||"").trim()===choice);
        if(btn){ if(!(btn.disabled||btn.classList.contains("cur")||btn.classList.contains("selected"))) btn.click(); return true; }
      }
    }
    return false;
  }
  const done3=new Set();
  function applySettings(){ for(const [l,c] of WANT){ if(!done3.has(l) && clickSetting(l,c)) done3.add(l); } return done3.size===WANT.length; }
  // start playing as soon as the Showdown replay player is ready (settings first, so the music never starts)
  let tries=0;
  const startT=setInterval(()=>{
    const b=battle(); tries++;
    const ok=applySettings();
    if(b && (ok || tries>12)){ clearInterval(startT); try{ if(b.paused) Replays.play ? Replays.play() : b.play(); }catch(e){ try{b.play();}catch(_){} } st.textContent="Playing";
      setTimeout(()=>{ done3.clear(); applySettings(); }, 1500); }                 // once more after it starts, in case the controls redrew
    else if(!b && tries>60){ clearInterval(startT); st.textContent="(the replay player did not load: is this computer online?)"; }
  },500);
  // notice the end of the battle
  setInterval(()=>{
    if(done)return;
    const b=battle();
    let end=false;
    if(b){ end = !!(b.ended && (b.atQueueEnd===undefined || b.atQueueEnd)); }
    if(!b || !b.paused) played++;                                           // seconds of playing (a pause does not count)
    if(!end && played > TURNS*12+60) end=true;                              // safety net if the player never reports the end
    if(end){ done=true; if(auto.checked) goNext(); else st.textContent="Finished."; }
  },1000);
})();
</script>
"""


def watch_page(token: str, mode: str = "once") -> bytes:
    """The newest bot replay, with a bar on top that starts it and, in "keep watching" mode, loads the next new replay when it ends."""
    r = latest_replay()
    if r is None:
        body = ("<!DOCTYPE html><meta charset='utf-8'><title>Waiting for a replay</title>"
                "<body style='font:16px Verdana,sans-serif;padding:40px'>No replays saved yet. This page checks again every 10 seconds."
                "<script>setTimeout(()=>location.reload(),10000)</script>")
        return body.encode("utf-8")
    with open(os.path.join(ROOT, r["path"]), encoding="utf-8", errors="replace") as fh:
        page = fh.read()
    turns = len(re.findall(r"\|turn\|\d+", page)) or 30
    title = html.escape(r["name"])
    js = (WATCH_SCRIPT.replace("__TOKEN__", token).replace("__TAG__", r["tag"]).replace("__TURNS__", str(turns))
          .replace("__TITLE__", title.replace("\\", "").replace('"', "")))
    page = page.replace("<title>", "<title>Watching: ", 1)
    i = page.rfind("</body>")
    page = page[:i] + js + page[i:] if i >= 0 else page + js
    return page.encode("utf-8")


def load_evolve_defaults() -> dict:
    try:
        with open(EVOLVE_DEFAULTS_PATH, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def save_evolve_defaults(params: dict):
    """Every evolve start becomes the new default for the form. The guest teams are for that run only, so they are not kept; the list of
    bots that existed at the time is kept so a bot added later starts ticked (it was never unticked)."""
    d = {k: v for k, v in (params or {}).items() if k != "guest_teams"}
    d["known_agents"] = agent_names()
    try:
        os.makedirs(os.path.dirname(EVOLVE_DEFAULTS_PATH), exist_ok=True)
        with open(EVOLVE_DEFAULTS_PATH, "w", encoding="utf-8") as f:
            json.dump(d, f, indent=1)
    except OSError:
        pass


def _code_stamp() -> float:
    """Newest modification time of the program's own .py files (to notice an update that the running page has not loaded)."""
    here = os.path.dirname(os.path.abspath(__file__))
    try:
        return max(os.path.getmtime(os.path.join(here, f)) for f in os.listdir(here) if f.endswith(".py"))
    except (OSError, ValueError):
        return 0.0


CODE_STAMP_AT_START = _code_stamp()


def agent_names() -> List[str]:
    from .brain import PERSONAS
    return [n for n in PERSONAS if n not in HIDDEN_AGENTS]


# ----------------------------------------------------------------------------- running things

def listener_pid(port: int) -> Optional[int]:
    """The process id listening on a local TCP port (so a Showdown server started elsewhere can be found), or None."""
    try:
        if os.name == "nt":
            out = subprocess.run(["netstat", "-ano", "-p", "TCP"], capture_output=True, text=True, timeout=15).stdout
            for line in out.splitlines():
                parts = line.split()
                if len(parts) >= 5 and parts[1].endswith(f":{port}") and parts[3].upper() == "LISTENING":
                    return int(parts[4])
        else:
            out = subprocess.run(["lsof", "-t", f"-iTCP:{port}", "-sTCP:LISTEN"], capture_output=True, text=True, timeout=15).stdout.split()
            if out:
                return int(out[0])
    except Exception:
        pass
    return None


def kill_pid(pid: int):
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True)
        else:
            os.kill(pid, signal.SIGTERM)
    except Exception:
        pass


def kill_tree(proc: subprocess.Popen):
    """Stop a program and everything it started."""
    if proc.poll() is not None:
        return
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True)
        else:
            os.killpg(proc.pid, signal.SIGTERM)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


class Runner:
    """One background program whose output we keep, line by line."""

    def __init__(self, slot: str):
        self.slot = slot
        self.lock = threading.Lock()
        self.lines: List[str] = []
        self.dropped = 0                       # lines thrown away from the front once the buffer is full
        self.proc: Optional[subprocess.Popen] = None
        self.label = ""
        self.started = 0.0
        self.exit_code: Optional[int] = None
        self.stopped_by_user = False
        self.done = threading.Event()          # set only after the last output line has been read

    @property
    def running(self) -> bool:
        return self.proc is not None and not self.done.is_set()

    def start(self, argv: List[str], cwd: str, env: dict, label: str):
        if self.running:
            raise RuntimeError(f"'{self.label}' is still running. Stop it first.")
        with self.lock:
            self.lines, self.dropped = [], 0
            self.label, self.started, self.exit_code, self.stopped_by_user = label, time.time(), None, False
            self.done = threading.Event()
        kw = {}
        if os.name == "nt":
            kw["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | getattr(subprocess, "CREATE_NO_WINDOW", 0)
        else:
            kw["start_new_session"] = True
        try:
            self.proc = subprocess.Popen(argv, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                         stdin=subprocess.DEVNULL, **kw)
        except FileNotFoundError as e:
            self._add(f"Could not start '{argv[0]}': {e}. Is it installed and on your PATH?")
            self.exit_code = -1
            self.proc = None
            return
        self._add(f"> {label}")
        threading.Thread(target=self._read, args=(self.proc,), daemon=True).start()

    def _add(self, text: str):
        with self.lock:
            self.lines.append(text)
            if len(self.lines) > MAX_LINES:
                cut = len(self.lines) - MAX_LINES
                del self.lines[:cut]
                self.dropped += cut

    def _read(self, proc: subprocess.Popen):
        buf = b""
        while True:
            chunk = proc.stdout.read1(4096) if hasattr(proc.stdout, "read1") else proc.stdout.read(1)
            if not chunk:
                break
            buf += chunk
            while True:
                m = re.search(rb"[\r\n]", buf)
                if not m:
                    break
                line, buf = buf[:m.start()], buf[m.end():]
                if line.strip():
                    self._add(line.decode("utf-8", errors="replace").rstrip())
        if buf.strip():
            self._add(buf.decode("utf-8", errors="replace").rstrip())
        code = proc.wait()
        self.exit_code = code
        self._add("--- stopped by you ---" if self.stopped_by_user else
                  ("--- finished ---" if code == 0 else f"--- ended with an error (code {code}) ---"))
        self.done.set()

    def stop(self):
        if self.running:
            self.stopped_by_user = True
            kill_tree(self.proc)

    def tail(self, since: int) -> Tuple[List[str], int]:
        with self.lock:
            start = max(0, since - self.dropped)
            return self.lines[start:], self.dropped + len(self.lines)


# ----------------------------------------------------------------------------- checked arguments

def _int(p: dict, key: str, default: int, lo: int = 0, hi: int = 10 ** 6) -> int:
    try:
        v = int(float(p.get(key, default)))
    except (TypeError, ValueError):
        v = default
    return max(lo, min(hi, v))


def _float(p: dict, key: str, default: float, lo: float = 0.0, hi: float = 1.0) -> float:
    try:
        v = float(p.get(key, default))
    except (TypeError, ValueError):
        v = default
    return max(lo, min(hi, v))


def _agents(p: dict) -> str:
    ok = set(agent_names())
    chosen = [a for a in (p.get("agents") or []) if a in ok]
    if _guest_teams(p):
        chosen.append("guest")
    return ",".join(chosen)


def _guest_teams(p: dict) -> list:
    """Copy the teams picked for the temporary 'guest' bot into data/guest/ (replacing what was there); returns the names used."""
    names = [n for n in (p.get("guest_teams") or []) if isinstance(n, str) and NAME_OK.match(n)
             and os.path.isfile(os.path.join(ROOT, "teams", n + ".txt"))]
    folder = os.path.join(ROOT, "data", "guest")
    if not names:
        return []
    os.makedirs(folder, exist_ok=True)
    for f in os.listdir(folder):
        if f.endswith(".txt"):
            os.remove(os.path.join(folder, f))
    for i, n in enumerate(names):
        with open(os.path.join(ROOT, "teams", n + ".txt"), encoding="utf-8") as src:
            text = src.read()
        with open(os.path.join(folder, f"{i + 1:02d}_{n}.txt"), "w", encoding="utf-8") as dst:
            dst.write(text)
    return names


def _team_path(name: str) -> str:
    """teams\\<name>.txt for a team that exists; raises ValueError otherwise."""
    name = (name or "").strip()
    path = os.path.join(ROOT, "teams", name + ".txt")
    if not NAME_OK.match(name) or not os.path.isfile(path):
        raise ValueError(f"No team called '{name}' in the teams folder.")
    return os.path.join("teams", name + ".txt")


def _clean_path(text: str) -> str:
    return (text or "").strip().strip('"').strip()


def _write(rel: str, text: str) -> str:
    path = os.path.join(ROOT, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    return rel


def build_argv(action: str, p: dict) -> Tuple[List[str], str]:
    """(arguments after `python -m ou_builder`, label shown in the log). Raises ValueError for bad input."""
    a = action
    if a == "fetch_stats":
        return ["fetch-stats"], "Download usage statistics"
    if a == "fetch_sets":
        return ["fetch-sets"], "Download common sets"
    if a == "make_teams":
        args = ["make-teams", "--n", str(_int(p, "n", 6, 1, 60))]
        if p.get("cover_library"):
            args += ["--cover-library", "--per-species", str(_int(p, "per_species", 2, 1, 6))]
        return args, "Make teams"
    if a == "build":
        from .ids import to_id
        from .sets import parse_set
        text = p.get("text") or ""
        try:
            pset = parse_set(text)
        except Exception:
            pset = None
        if pset is None or not getattr(pset, "species", ""):
            raise ValueError("Paste the Pokemon's set in Showdown format (name on the first line, moves starting with '-').")
        sid = to_id(pset.species)
        rel = _write(os.path.join("data", "anchors", sid + ".txt"), text)
        lead = (p.get("lead") or "auto").strip()
        if not NAME_OK.match(lead):
            lead = "auto"
        return ["build", "--set", rel, "--lead", lead, "--threats", str(_int(p, "threats", 20, 5, 60))], f"Build a team around {pset.species}"
    if a == "arena":
        agents = _agents(p)
        if not agents:
            raise ValueError("Tick at least one bot.")
        args = ["arena", "--games", str(_int(p, "games", 20, 1, 5000)), "--agents", agents,
                "--mode", "league" if p.get("mode") == "league" else "ladder", "--batch", str(_int(p, "batch", 2, 1, 50))]
        if p.get("no_validate"):
            args.append("--no-validate")
        focus = (p.get("focus") or "").strip()
        if focus == "auto":
            args += ["--focus", "auto", "--mutants", str(_int(p, "mutants", 4, 1, 12))]
        elif focus:
            args += ["--focus", _team_path(focus), "--mutants", str(_int(p, "mutants", 4, 1, 12))]
        return args, "Practice games"
    if a == "lab":
        sub = p.get("sub") if p.get("sub") in ("all", "plan", "run", "report") else "all"
        name = re.sub(r"[^A-Za-z0-9_-]", "", str(p.get("name") or "lab1"))[:40] or "lab1"
        cands = ",".join(x for x in re.split(r"[,\s]+", str(p.get("candidates") or "")) if re.fullmatch(r"[A-Za-z0-9.' -]{1,30}", x))
        hosts = ",".join(x for x in re.split(r"[,]+", str(p.get("host") or "")) if re.fullmatch(r"[A-Za-z0-9 @._-]{1,40}", x.strip()))
        pilot = str(p.get("pilot") or "norman")
        if pilot not in agent_names():
            raise ValueError(f"Unknown pilot bot {pilot!r}.")
        args = ["lab", sub, "--name", name, "--auto", str(_int(p, "auto", 8, 0, 60)),
                "--max-usage", str(_float(p, "max_usage", 0.03, 0.0, 1.0)), "--since", str(_int(p, "since", 2022, 2003, 2100)),
                "--hosts", str(_int(p, "hosts", 6, 1, 40)), "--gauntlet", str(_int(p, "gauntlet", 10, 2, 60)),
                "--games", str(_int(p, "games", 4, 1, 100)), "--sets", str(_int(p, "sets", 1, 1, 4)), "--slots", str(_int(p, "slots", 1, 1, 3)),
                "--pilot", pilot, "--workers", str(_int(p, "workers", 3, 1, 12)), "--hours", str(_float(p, "hours", 0.0, 0.0, 200.0))]
        if cands:
            args += ["--candidates", cands]
        if hosts:
            args += ["--host", hosts]
        if p.get("replays"):
            args.append("--replays")
        if p.get("no_validate"):
            args.append("--no-validate")
        if p.get("force") and sub == "plan":
            args.append("--force")
        return args, f"Viability lab ({name}: {sub})"
    if a == "evolve":
        agents = _agents(p)
        if not agents:
            raise ValueError("Tick at least one bot.")
        args = ["evolve", "--teams", "teams", "--agents", agents,
                "--round-games", str(_int(p, "round_games", 500, 10, 20000)),
                "--target", str(_int(p, "target", 60, 4, 400)),
                "--cover-teams", str(_int(p, "cover", 0, 0, 100)),
                "--dump-teams", str(_int(p, "dump", 0, 0, 100)),
                "--counter-teams", str(_int(p, "counter", 0, 0, 100)),
                "--keep", str(_float(p, "keep", 0.5, 0.1, 0.9)),
                "--what", p.get("what") if p.get("what") in ("teams", "bots", "both") else "both",
                "--bot-pop", str(_int(p, "bot_pop", 12, 2, 30)),
                *(["--sparring", ",".join(re.sub(r"[^a-z0-9]", "", x.lower()) for x in str(p.get("sparring", "")).split(",") if x.strip())]
                  if str(p.get("sparring", "")).strip() else []),
                "--min-team-games", str(_int(p, "min_team_games", 60, 0, 100000)),
                "--min-bot-games", str(_int(p, "min_bot_games", 60, 0, 100000)),
                "--style", "rounds" if p.get("style") == "rounds" else "live",
                "--window", str(_int(p, "window", 30, 3, 200)),
                "--cull-losses", str(_int(p, "cull_losses", 18, 1, 200)),
                "--refresh-every", str(_int(p, "refresh_every", 300, 0, 100000)),
                "--replay-every", str(_int(p, "replay_every", 2000, 0, 1000000)),
                "--keep-replays", str(_int(p, "keep_replays", 3000, 0, 1000000)),
                "--human-weight", str(_float(p, "human_weight", 50.0, 1.0, 1000.0))]
        if p.get("no_loss_analysis"):
            args.append("--no-loss-analysis")
        rounds, hours = _int(p, "rounds", 0, 0, 1000), _float(p, "hours", 8.0, 0.0, 240.0)
        if rounds:
            args += ["--rounds", str(rounds)]
        if hours:
            args += ["--hours", str(hours)]
        if p.get("no_validate"):
            args.append("--no-validate")
        if p.get("hard_delete"):
            args.append("--hard-delete")
        if p.get("sticky_teams"):
            args.append("--sticky-teams")
        if p.get("inherit_team_rule"):
            args.append("--inherit-team-rule")
        return args, "Overnight evolution"
    if a == "review_batch":
        return ["review-batch"], "Summarise all games"
    if a == "mutate":
        team = (p.get("team") or "").strip()
        return ["mutate", "--team", "auto" if team == "auto" else _team_path(team), "--n", str(_int(p, "n", 4, 1, 12))], "Make variants of a team"
    if a == "counter_meta":
        return ["counter-meta"], "Build a team to beat the local field"
    if a == "local_stats":
        return ["local-stats"], "Usage tables from my games"
    if a == "clean_teams":
        return ["clean-teams", "--teams", "teams"], "Remove nicknames and shiny from teams"
    if a == "trim_replays":
        return ["trim-replays", "--keep", str(_int(p, "keep", 3000, 100, 1000000))], "Free disk space (old replays)"
    if a == "fetch_replays":
        urls = [u.strip() for u in (p.get("urls") or "").splitlines() if u.strip()]
        if not urls:
            raise ValueError("Paste at least one replay link (one per line).")
        rel = _write(os.path.join("data", "replay_urls.txt"), "\n".join(urls) + "\n")
        return ["fetch-replays", "--urls", rel, "--out", "replays_pro"], "Download replays"
    if a == "playbook_mine":
        folder = _clean_path(p.get("folder")) or "replays_pro"
        args = ["playbook-mine", "--replays", folder]
        if p.get("append"):
            args.append("--append")
        return args, "Learn patterns from replays"
    if a == "bench_brain":
        spec = re.compile(r"^[a-z]+(:\d+(:[0-9.]+)?)?$")
        x, y = (p.get("a") or "lookahead").strip(), (p.get("b") or "greedy").strip()
        if not (spec.match(x) and spec.match(y)):
            raise ValueError("Bot names look like 'greedy' or 'lookahead:2'.")
        return ["bench-brain", "--a", x, "--b", y, "--games", str(_int(p, "games", 40, 2, 2000))], "Offline bot comparison"
    if a == "roles":
        args = ["roles"]
        if (p.get("species") or "").strip():
            args += ["--species", p["species"].strip()[:40]]
        elif (p.get("role") or "").strip():
            args += ["--role", p["role"].strip()[:60]]
        return args, "Roles"
    if a in ("analyze", "validate", "friends_foes", "role_gaps"):
        path = _team_path(p.get("team"))
        cmd = {"analyze": "analyze", "validate": "validate", "friends_foes": "friends-foes", "role_gaps": "role-gaps"}[a]
        args = [cmd, "--team", path]
        if a == "role_gaps" and (p.get("role") or "").strip():
            args += ["--role", p["role"].strip()[:60]]
        return args, {"analyze": "Analyse a team", "validate": "Check a team is legal", "friends_foes": "Teammates and checks",
                      "role_gaps": "Missing roles"}[a]
    if a == "review_replay":
        path = _clean_path(p.get("file"))
        if not path or not os.path.isfile(path if os.path.isabs(path) else os.path.join(ROOT, path)):
            raise ValueError("Give the full path of a replay file (.html) on this computer.")
        args = ["review-replay", "--file", path]
        if (p.get("me") or "").strip():
            args += ["--me", p["me"].strip()[:30]]
        return args, "Review a replay"
    raise ValueError(f"Unknown action '{action}'.")


# ----------------------------------------------------------------------------- the app

ROLE_LABEL = {
    "Spikers": "Spiker", "Spinners": "Spinner", "Spin-blockers": "Spin-blocker", "Physical attackers": "Physical attacker",
    "Choice Band": "Choice Band user", "Special attackers": "Special attacker", "Mixed attackers": "Mixed attacker",
    "Physical walls": "Physical wall", "Special walls": "Special wall", "Mixed walls": "Mixed wall", "Rock Resists": "Rock resist",
    "Bulky Water": "Bulky Water", "Common Rest Users": "Rest user", "Swords Dance": "Swords Dance sweeper",
    "Dragon Dance": "Dragon Dance sweeper", "Calm Mind": "Calm Mind sweeper", "Agility": "Agility sweeper", "Curse": "Curse sweeper",
    "Berry sweeper": "Berry sweeper", "Rain Sweeper": "Rain sweeper", "Baton Passers": "Baton Passer",
    "Stat Receiver": "Baton Pass receiver (boosts)", "Substitute Receiver": "Baton Pass receiver (Substitute)",
    "Wish": "Wisher", "Heal bell/Aromatherapy": "Cleric", "Phazers": "Phazer", "Taunt Users": "Taunter", "Item Removal": "Item remover",
    "Defensive Support": "Screens / support", "Leech Seed": "Leech Seeder", "Weather": "Weather setter", "Trappers": "Trapper",
    "Explosion/Self-Destruct": "Exploder", "Endeavor": "Endeavor user",
}
STATUS_LABEL = {"Will-o-Wisp": "Burner", "Thunder Wave/Paralysis": "Paralyzer", "Toxic": "Toxic user", "Sleep": "Sleeper"}
_ROLES = []


def _roles():
    if not _ROLES:
        try:
            from .roles import load_roles
            _ROLES.append(load_roles())
        except Exception:
            _ROLES.append(None)
    return _ROLES[0]


def role_label(key: str):
    """(label, category) for a compendium key such as "Spikes / Spikers"."""
    cat, _, role = key.partition(" / ")
    if cat == "Status Absorbers":
        label = "Absorbs " + role.replace("Will-O-Wisp", "burns").replace("Thunder Wave", "paralysis").replace("Toxic", "poison")
    elif cat == "Status":
        label = STATUS_LABEL.get(role, role)
    else:
        label = ROLE_LABEL.get(role, role)
    return label, cat.replace("Teambuilding Core Pokemon", "Core")


def role_chips(sid: str) -> list:
    """[[label, category, note], ...]: the jobs the ADV OU Teambuilding Compendium lists this Pokemon for (roles.py)."""
    r = _roles()
    if r is None:
        return []
    out = []
    for key, e in r.roles_of(sid):
        label, cat = role_label(key)
        out.append([label, cat, e.note + (" (situational)" if e.situational else "")])
    return out


def role_table(dex) -> list:
    """Every compendium role: [{label, cat, members: [[id, name, types, "OU"|"Non-OU", note], ...]}] in the compendium's order."""
    r = _roles()
    if r is None:
        return []
    out = []
    for key in r.keys():
        label, cat = role_label(key)
        mem, seen = [], set()
        for e in r.members(key):
            sid = to_id(e.species)
            if sid in seen:
                continue
            seen.add(sid)
            try:
                sp = dex.get_species(sid) if dex is not None else None
            except Exception:
                sp = None
            mem.append([sid, sp["name"] if sp else e.species, sp["types"] if sp else [], e.tier,
                        e.note + (" (situational)" if e.situational else "")])
        out.append({"label": label, "cat": cat, "members": mem})
    return out


class App:
    def __init__(self, port: int = 8765):
        self.port = port
        self.token = secrets.token_urlsafe(24)
        self.job = Runner("job")
        self.server = Runner("server")
        self.rogue = Runner("rogue")
        self.settings = load_settings()

    # ---- environment for child programs
    def env(self) -> dict:
        e = dict(os.environ)
        e["PS_DIR"] = self.settings.get("ps_dir", "")
        e["PYTHONUNBUFFERED"] = "1"
        e["PYTHONIOENCODING"] = "utf-8"
        return e

    def run_action(self, action: str, params: dict) -> dict:
        args, label = build_argv(action, params or {})
        if action == "evolve":                         # a leftover STOP file would end the loop immediately
            save_evolve_defaults(params)
            for n in ("STOP", "STOP_GAMES", "CULL"):
                try:
                    os.remove(os.path.join(ROOT, "runs", "evolve", n))
                except OSError:
                    pass
        self.job.start([sys.executable, "-m", "ou_builder"] + args, ROOT, self.env(), label)
        return {"ok": True, "label": label}

    # ---- the Showdown server
    @staticmethod
    def showdown_up() -> bool:
        try:
            with socket.create_connection(("127.0.0.1", SHOWDOWN_PORT), 0.3):
                return True
        except OSError:
            return False

    def server_op(self, op: str) -> dict:
        if op == "stop":
            self.server.stop()
            return {"ok": True}
        if self.showdown_up():
            return {"ok": True, "note": "The server is already running."}
        ps = self.settings.get("ps_dir", "")
        if not (ps and os.path.isfile(os.path.join(ps, "pokemon-showdown"))):
            raise ValueError("I cannot find Pokemon Showdown in that folder. Fix the folder under Settings on the Start tab.")
        if not shutil.which("node"):
            raise ValueError("Node.js is not installed (or not on PATH), so the server cannot start.")
        self.server.start(["node", "pokemon-showdown", "start", "--no-security"], ps, self.env(), "Showdown server")
        return {"ok": True}

    # ---- the roguelike (a second little web page, started from here so nobody has to type commands)
    @staticmethod
    def port_up(port: int) -> bool:
        try:
            with socket.create_connection(("127.0.0.1", port), 0.3):
                return True
        except OSError:
            return False

    @staticmethod
    def move_data_has_pp() -> bool:
        from importlib.util import find_spec
        try:
            with open(os.path.join(ROOT, "data", "dex.json"), encoding="utf-8") as f:
                moves = json.load(f).get("moves", {})
            if any("pp" in m for m in moves.values()):
                return True
        except (OSError, ValueError):
            return False
        return find_spec("poke_env") is not None               # poke-env's own Gen 3 data has the PP

    def rogue_status(self) -> dict:
        from . import psserver
        ps = self.settings.get("ps_dir", "")
        fmt = False
        try:
            fmt = bool(ps and psserver.has_custom_game(ps))
        except OSError:
            pass
        return {"showdown": self.showdown_up(), "format": fmt, "pp": self.move_data_has_pp(),
                "dex": os.path.isfile(os.path.join(ROOT, "data", "dex.json")),
                "up": self.port_up(ROGUE_PORT), "managed": self.rogue.running, "url": f"http://127.0.0.1:{ROGUE_PORT}/"}

    def rogue_op(self, op: str) -> dict:
        from . import psserver
        if op == "status":
            return self.rogue_status()
        if op == "setup":
            changed = psserver.add_custom_game(self._ps())
            if not changed:
                return {"ok": True, "note": "The server already has the battle format. Nothing to do."}
            if self.server.running:                     # we started that server: restart it so the new format loads
                self.server.stop()
                self.server.done.wait(8)
                self.server_op("start")
                return {"ok": True, "note": "Battle format added and the Showdown server restarted."}
            return {"ok": True, "note": "Battle format added. Stop and start the Showdown server (Start tab) so it takes effect."}
        if op == "stop":
            self.rogue.stop()
            return {"ok": True}
        if op == "start":
            if self.port_up(ROGUE_PORT):
                return {"ok": True, "note": "The roguelike is already running."}
            if not os.path.isfile(os.path.join(ROOT, "data", "dex.json")):
                raise ValueError("The game data file (data\\dex.json) is missing. See step A4 in the Help tab.")
            self.rogue.start([sys.executable, "-m", "ou_builder", "rogue", "--no-browser", "--port", str(ROGUE_PORT)], ROOT,
                             self.env(), "Roguelike")
            return {"ok": True, "note": "Starting..."}
        raise ValueError("Unknown roguelike action.")

    # ---- Showdown housekeeping: format list and ladder
    def _ps(self) -> str:
        ps = self.settings.get("ps_dir", "")
        if not (ps and os.path.isdir(ps)):
            raise ValueError("I cannot find the Showdown folder. Fix it under Settings on the Start tab.")
        return ps

    def formats_op(self, op: str) -> dict:
        from . import psserver
        ps = self._ps()
        if op == "restore":
            ok = psserver.restore_formats(ps)
            return {"ok": ok, "note": "The original format list is back. Restart the server." if ok else "There is no backup to restore."}
        path = psserver.trim_formats(ps)
        return {"ok": True, "note": f"Done ({os.path.basename(path)}). Stop and start the server for it to take effect; "
                                    "then only Gen 3 OU is listed. The original is saved next to it and can be restored."}

    def ladder_get(self) -> dict:
        from . import psserver
        ps = self._ps()
        rows = psserver.read_ladder(ps)
        return {"rows": rows, "exists": os.path.isfile(psserver.ladder_path(ps)), "server_up": self.showdown_up()}

    def ladder_reset(self, who: str, force: bool = False) -> dict:
        """Delete the bots' (or everyone's) ladder rows. The server keeps the ladder in memory, so it is stopped first and started
        again afterwards. A server started in another window (or left running by a closed one) is found by its port and, once you
        confirm, stopped too."""
        from . import psserver
        ps = self._ps()
        who = "all" if who == "all" else "bots"
        restart = False
        if self.showdown_up():
            if self.server.running:
                self.server.stop()
            else:
                pid = listener_pid(SHOWDOWN_PORT)
                if not force:
                    return {"ok": True, "needs_confirm": True, "pid": pid,
                            "message": "A Showdown server is already running that this page did not start" +
                                       (f" (process {pid})" if pid else "") + ". It keeps the ladder in memory, so it has to be stopped "
                                       "first. Stop it, reset the ladder and start a fresh server from this page?"}
                if pid is None:
                    raise ValueError("A server is answering on port 8000 but I cannot tell which program it is. Open Task Manager, end "
                                     "every 'Node.js JavaScript Runtime' (or run: taskkill /F /IM node.exe), then try again.")
                kill_pid(pid)
            for _ in range(40):
                if not self.showdown_up():
                    break
                time.sleep(0.25)
            if self.showdown_up():
                raise ValueError("The server is still answering after I tried to stop it. Open Task Manager, end every 'Node.js "
                                 "JavaScript Runtime', then try again.")
            restart = True
        removed = psserver.reset_ladder(ps, "gen3ou", who)
        if restart:
            self.server_op("start")
        return {"ok": True, "removed": removed, "restarted": restart}

    # ---- status
    def state(self) -> dict:
        from importlib.util import find_spec
        teams_n = len(self.team_files())
        evo = {}
        try:
            with open(os.path.join(ROOT, "runs", "evolve", "state.json"), encoding="utf-8") as f:
                evo = json.load(f)
        except (OSError, ValueError):
            pass
        ps = self.settings.get("ps_dir", "")
        return {
            "server": {"up": self.showdown_up(), "managed": self.server.running},
            "job": {"running": self.job.running, "label": self.job.label, "exit": self.job.exit_code,
                    "started": self.job.started},
            "settings": self.settings,
            "evolve_defaults": load_evolve_defaults(),
            "agents": agent_names(),
            "stale": _code_stamp() > CODE_STAMP_AT_START + 1,
            "checks": {
                "python_ok": True,
                "poke_env": find_spec("poke_env") is not None,
                "node": bool(shutil.which("node")),
                "ps_dir": bool(ps and os.path.isfile(os.path.join(ps, "pokemon-showdown"))),
                "dex": os.path.isfile(os.path.join(ROOT, "data", "dex.json")),
                "sets": os.path.isfile(os.path.join(ROOT, "data", "gen3ou_sets.txt")),
                "teams": teams_n,
            },
            "evolve": {"round": evo.get("round", 0),
                       "stop_requested": os.path.exists(os.path.join(ROOT, "runs", "evolve", "STOP")) or os.path.exists(os.path.join(ROOT, "runs", "evolve", "STOP_GAMES"))},
            "teams": teams_n,
        }

    # ---- teams
    def team_files(self) -> List[str]:
        d = os.path.join(ROOT, "teams")
        if not os.path.isdir(d):
            return []
        return sorted(f[:-4] for f in os.listdir(d) if f.endswith(".txt"))

    def teams(self) -> List[dict]:
        from .sets import parse_team
        from .teamfit import infer_archetype
        out = []
        for n in self.team_files():
            path = os.path.join(ROOT, "teams", n + ".txt")
            try:
                sets = parse_team(open(path, encoding="utf-8").read())
            except Exception:
                sets = []
            anchor = ""
            try:
                anchor = open(os.path.join(ROOT, "teams", n + ".anchor"), encoding="utf-8").read().strip()
            except OSError:
                pass
            out.append({"name": n, "species": [s.species for s in sets], "anchor": anchor,
                        "kind": infer_archetype(n, __import__("collections").Counter())})
        return out

    _vr_view_cache = None
    _monstore = None
    _names = None

    def _display_names(self) -> dict:
        """id -> display name for moves, items, abilities and species (the dex, the set library and every team file)."""
        if self._names is not None:
            return self._names
        from .ids import to_id
        names = {}
        try:
            with open(os.path.join(ROOT, "data", "dex.json"), encoding="utf-8") as fh:
                d = json.load(fh)
            for k, v in d.get("species", {}).items():
                names[to_id(k)] = v.get("name", k)
                abil = v.get("abilities") or []
                for ab in (abil.values() if isinstance(abil, dict) else abil):
                    names.setdefault(to_id(ab), ab)
            for k, v in d.get("moves", {}).items():
                names[to_id(k)] = v.get("name", k)
        except Exception:
            pass
        import re as _re
        for f in [os.path.join(ROOT, "data", "gen3ou_sets.txt")] + [os.path.join(ROOT, "teams", n + ".txt") for n in self.team_files()[:400]]:
            try:
                with open(f, encoding="utf-8") as fh:
                    for line in fh:
                        m = _re.match(r"^.*@\s*(.+?)\s*$", line)
                        if m:
                            names.setdefault(to_id(m.group(1)), m.group(1))
                        m = _re.match(r"^Ability:\s*(.+?)\s*$", line)
                        if m:
                            names.setdefault(to_id(m.group(1)), m.group(1))
            except OSError:
                pass
        self._names = names
        return names

    _labstore = None

    def lab(self) -> dict:
        """Players (ratings, luck, decision levels) and Pokemon ratings from the replay lab (replaylab.py), rebuilt in the background."""
        from . import replaylab
        if self._labstore is None:
            App._labstore = replaylab.Store(ROOT)
        return self._labstore.get()

    def speed_tiers(self) -> dict:
        """Speed at level 100 for the common Smogon spreads of every Pokemon in the newest gen3ou stats file:
        {file, mons: {id: [[speed, share, label], ...]}} (spreads giving the same Speed are merged; share = of its sets)."""
        import glob as _glob
        from .learnset import _json
        from .usage3 import label as _ulabel, stats_path as _upath
        files = [p for p in [_upath(ROOT)] if p]
        if not files:
            return {"file": "", "mons": {}}
        d = _json(files[-1]) or {}
        dexd = _json(os.path.join(ROOT, "data", "dex.json")) or {}
        allsp = dexd.get("species", {})
        plus = {"Timid", "Hasty", "Jolly", "Naive"}
        minus = {"Brave", "Relaxed", "Quiet", "Sassy"}
        out = {}
        for name, e in (d.get("data") or {}).items():
            sid = to_id(name)
            base = (allsp.get(sid) or {}).get("baseStats", {}).get("spe")
            if not base:
                continue
            sp = e.get("Spreads") or {}
            tot = sum(sp.values()) or 1
            agg = {}
            for k, v in sp.items():
                try:
                    nat, ev = k.split(":")
                    ev_spe = int(ev.split("/")[5])
                except (ValueError, IndexError):
                    continue
                x = (2 * base + 31 + ev_spe // 4) + 5
                mult = 1.1 if nat in plus else 0.9 if nat in minus else 1.0
                spd = int(x * mult)
                tag = ("+" if nat in plus else "-" if nat in minus else "") + str(ev_spe)
                a = agg.setdefault(spd, [0.0, {}])
                a[0] += v / tot
                a[1][tag] = a[1].get(tag, 0.0) + v / tot
            rows = []
            for spd, (share, tags) in agg.items():
                best = max(tags, key=tags.get)
                nat = "positive nature" if best.startswith("+") else "negative nature" if best.startswith("-") else "neutral nature"
                rows.append([spd, round(share, 4), f"{best.lstrip('+-')} Spe EVs, {nat}"])
            rows.sort(key=lambda r: -r[1])
            out[sid] = rows[:8]
        return {"file": _ulabel(files[-1]), "mons": out}

    def learnset(self, sid: str) -> dict:
        """Every move it can learn (learnset.py), with how often the tournament players and the bots used each."""
        from . import learnset, monstats
        from .ids import to_id
        if self._monstore is None:
            self._monstore = monstats.Store(ROOT)
        m = (self._monstore.mon(sid).get("mon") or {})
        share = {k: {to_id(r[0]): r[1] for r in ((m.get(k) or {}).get("moves") or [])} for k in ("tour", "ai")}
        return learnset.rows(ROOT, to_id(sid), share["tour"], share["ai"])

    def mon_stats(self, sid: str, player: str = "") -> dict:
        """One Pokemon from the three sources (monstats.py), names made readable. player: the tournament numbers come from that
        player's games only (their side)."""
        from . import monstats
        from .ids import to_id
        if self._monstore is None:
            self._monstore = monstats.Store(ROOT)
        r = self._monstore.mon(sid)
        if player and r.get("ready"):
            r = json.loads(json.dumps(r))
            pe = monstats.player_entries(ROOT, player, [to_id(sid)])
            got = pe["mons"].get(to_id(sid)) or {}
            m = r.get("mon") or {}
            m["tour"] = got.get("tour")
            m.setdefault("beh", {})["tour"] = got.get("beh")
            r["mon"] = m
            src = dict(r.get("sources") or {})
            src["tour"] = {"games": pe["games"], "player": player}
            r["sources"] = src
            r["player"] = player
        names = self._display_names()
        def nm(x):
            k = to_id(x)
            if k in names:
                return names[k]
            if x != k:
                return x                                            # already a display name
            if k.startswith("hiddenpower") and len(k) > 11:
                return "Hidden Power " + k[11:].capitalize()
            if k.endswith("berry") and len(k) > 5:
                return k[:-5].capitalize() + " Berry"
            return k.capitalize()
        m = r.get("mon")
        if m:
            m = json.loads(json.dumps(m))
            for src in ("smogon", "tour", "ai"):
                e = m.get(src)
                if not e:
                    continue
                for key in ("moves", "items", "abilities"):
                    for row in e.get(key) or []:
                        row[0] = nm(row[0])
                for key in ("teammates", "vs", "counters"):
                    for row in e.get(key) or []:
                        row.insert(1, nm(row[0]))          # [id, name, ...numbers]
                sp = []
                for row in e.get("spreads") or []:
                    try:
                        nat, ev = row[0].split(":")
                        ev = [int(x) for x in ev.split("/")]
                        lab = " / ".join(f"{v} {k}" for v, k in zip(ev, ("HP", "Atk", "Def", "SpA", "SpD", "Spe")) if v)
                        sp.append([f"{nat}: {lab}", row[1]])
                    except Exception:
                        sp.append(row)
                if sp:
                    e["spreads"] = sp
            for e in (m.get("beh") or {}).values():
                if not e:
                    continue
                for key in ("vs_lead", "on", "out_to", "out_vs"):
                    for row in e.get(key) or []:
                        row.insert(1, nm(row[0]))           # [id, name, ...]
            r["mon"] = m
            r["attacks"] = self._top_attacks(m)
        return r

    def _top_attacks(self, m: dict) -> list:
        """Its three most used attacking moves (Smogon first, then tournaments, then the bots): [{name, type, cat}]."""
        from .ids import to_id
        try:
            with open(os.path.join(ROOT, "data", "dex.json"), encoding="utf-8") as fh:
                moves = json.load(fh).get("moves", {})
        except OSError:
            return []
        out, seen = [], set()
        for src in ("smogon", "tour", "ai"):
            for row in ((m.get(src) or {}).get("moves") or []):
                mid = to_id(row[0])
                if mid in seen:
                    continue
                hp = mid.startswith("hiddenpower")
                mv = moves.get("hiddenpower" if hp else mid)
                if not mv or mv.get("category") == "Status":
                    continue
                typ = mv["type"]
                if hp and len(mid) > 11:
                    typ = mid[11:].capitalize()
                cat = mv["category"] if not hp else ("Special" if typ in ("Fire", "Water", "Grass", "Electric", "Ice", "Psychic", "Dragon", "Dark") else "Physical")
                seen.add(mid)
                out.append({"name": row[0] if not hp or " " in row[0] else f"Hidden Power {typ}", "type": typ, "cat": cat})
                if len(out) == 3:
                    return out
        return out

    def vr_view(self) -> dict:
        """The VR tab: every round, plus types (dex), ladder usage (the newest stats file in data/cache), how many pool teams carry
        each Pokemon, and the threats (with weights) the team builder now plans around."""
        import glob as _glob
        from . import vr as _vr
        rounds = _vr.cached(ROOT)
        from .usage3 import label as _ulabel, stats_path as _upath
        stats_files = [p for p in [_upath(ROOT)] if p]
        key = (tuple((r.n, len(r.entries)) for r in rounds), stats_files[-1:] and os.path.getmtime(stats_files[-1]),
               tuple(sorted(self.team_files())))
        if self._vr_view_cache and self._vr_view_cache[0] == key:
            return self._vr_view_cache[1]
        data = _vr.explorer_data(rounds)
        from .dex import Dex
        from .ids import to_id
        try:
            dex = Dex.load(os.path.join(ROOT, "data", "dex.json"))
        except Exception:
            dex = None
        usage, threats, stats_name = {}, {}, ""
        if stats_files:
            try:
                from .stats import UsageStats
                from .core_builder import pick_threats
                st = UsageStats.from_file(stats_files[-1])
                stats_name = _ulabel(stats_files[-1])
                usage = {to_id(e.name): e.usage for e in st.ranked()}
                if dex is not None:
                    tl = pick_threats(dex, st, 20, set())
                    tot = sum(t.usage for t in tl) or 1.0
                    threats = {to_id(t.name): {"pos": k, "w": t.usage / tot} for k, t in enumerate(tl, 1)}
            except Exception:
                pass
        pool = {}
        for t in self.teams():
            for sp in set(t["species"]):
                pool[to_id(sp)] = pool.get(to_id(sp), 0) + 1
        for m in data["mons"]:
            sid = m["id"]
            try:
                m["types"] = dex.get_species(sid)["types"] if dex else []
            except Exception:
                m["types"] = []
            m["usage"] = round(usage.get(sid, 0.0), 4)
            m["pool"] = pool.get(sid, 0)
            m["threat"] = threats.get(sid)
            m["roles"] = role_chips(sid)
        data["roles"] = role_table(dex)
        # base stats, and the averages the tab compares them with
        st_keys = ("hp", "atk", "def", "spa", "spd", "spe")
        if dex is not None:
            from .lab import UBERS, legal_species
            with open(os.path.join(ROOT, "data", "dex.json"), encoding="utf-8") as fh:
                allsp = json.load(fh).get("species", {})
            for m in data["mons"]:
                try:
                    m["stats"] = dict(dex.get_species(m["id"])["baseStats"])
                except Exception:
                    m["stats"] = None

            data["extra"] = {}
            have = {m["id"] for m in data["mons"]}
            for sid, sp in allsp.items():
                if sid in have or not sp.get("baseStats"):
                    continue
                data["extra"][sid] = {"id": sid, "name": sp.get("name", sid), "types": sp.get("types", []),
                                      "stats": dict(sp["baseStats"]), "roles": role_chips(sid), "rounds": {}}

            def avg(ids):
                rows = [allsp[k]["baseStats"] for k in ids if allsp.get(k, {}).get("baseStats")]
                if not rows:
                    return None
                out = {}
                for k in st_keys + ("bst",):
                    vals = [sum(r.values()) if k == "bst" else r.get(k, 0) for r in rows]
                    mu = sum(vals) / len(vals)
                    sd = (sum((v - mu) ** 2 for v in vals) / len(vals)) ** 0.5
                    out[k] = [round(mu, 1), round(sd, 1)]
                out["n"] = len(rows)
                return out
            data["avg_pool"] = avg([k for k in allsp if legal_species(dex, k)])
            data["avg_legal"] = avg([k for k in allsp if k not in UBERS])
        data["stats_file"] = stats_name
        data["pool_teams"] = len(self.team_files())
        self._vr_view_cache = (key, data)
        return data

    def team_text(self, name: str) -> str:
        return open(os.path.join(ROOT, _team_path(name)), encoding="utf-8").read()

    def team_add(self, name: str, text: str) -> dict:
        from .sets import clean_team_text, parse_team
        name = (name or "").strip()
        if not NAME_OK.match(name):
            raise ValueError("Give the team a short name (letters, numbers, spaces, - _ ( ) only).")
        sets = parse_team(text or "")
        if len(sets) < 1:
            raise ValueError("I could not read any Pokemon in that text. Paste it in Showdown export format.")
        clean, _ = clean_team_text(text)
        _write(os.path.join("teams", name + ".txt"), clean)
        return {"ok": True, "pokemon": len(sets)}

    def team_retire(self, name: str) -> dict:
        path = os.path.join(ROOT, _team_path(name))
        dest = os.path.join(ROOT, "teams_retired")
        os.makedirs(dest, exist_ok=True)
        shutil.move(path, os.path.join(dest, os.path.basename(path)))
        anchor = path[:-4] + ".anchor"
        if os.path.exists(anchor):
            shutil.move(anchor, os.path.join(dest, os.path.basename(anchor)))
        return {"ok": True}

    def report_to_pool(self, name: str) -> dict:
        """Copy reports\\<name>\\team.txt into teams\\ and remember which Pokemon is the anchor."""
        from .arena import write_anchor
        from .sets import parse_set
        if not re.match(r"^[a-z0-9]{1,40}$", name or ""):
            raise ValueError("Bad report name.")
        src = os.path.join(ROOT, "reports", name, "team.txt")
        if not os.path.isfile(src):
            raise ValueError("Build the team first.")
        dst = os.path.join(ROOT, "teams", name + ".txt")
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copyfile(src, dst)
        try:
            write_anchor(dst, parse_set(open(os.path.join(ROOT, "data", "anchors", name + ".txt"), encoding="utf-8").read()).species)
        except Exception:
            pass
        return {"ok": True, "name": name}

    # ---- results
    def results(self) -> dict:
        from .arena import load_games
        games = load_games(os.path.join(ROOT, "runs", "games.jsonl"))
        bots: Dict[str, List[int]] = {}
        teams: Dict[str, List[float]] = {}
        for g in games:
            draw = g.get("result") == "draw" or (g.get("result") is None and g.get("won") is None)
            won = bool(g.get("won")) and not draw
            b = bots.setdefault(g.get("persona") or "?", [0, 0, 0])
            b[2 if draw else (0 if won else 1)] += 1
            if g.get("team") and not g.get("mirror"):
                t = teams.setdefault(g["team"], [0.0, 0])
                t[0] += 0.5 if draw else (1.0 if won else 0.0)
                t[1] += 1
        bot_rows = []
        for n, (w, l, t) in bots.items():
            dec = w + l
            rate = w / dec if dec else 0.0
            se = (rate * (1 - rate) / dec) ** 0.5 if dec else 0.0
            bot_rows.append({"bot": n, "wins": w, "losses": l, "ties": t, "games": w + l + t, "rate": rate, "se": se})
        bot_rows.sort(key=lambda r: -r["rate"])
        team_rows = [{"team": n, "games": int(g), "rate": (s + 1) / (g + 2)} for n, (s, g) in teams.items()]
        team_rows.sort(key=lambda r: -r["rate"])
        return {"games": len(games), "bots": bot_rows, "teams": team_rows}

    # ---- readable files
    def report_files(self) -> List[dict]:
        out = []

        def add(label, rel):
            if os.path.isfile(os.path.join(ROOT, rel)):
                out.append({"label": label, "path": rel.replace("\\", "/")})
        add("Summary of all games (review-batch)", os.path.join("runs", "batch_review.md"))
        evo = os.path.join(ROOT, "runs", "evolve")
        if os.path.isdir(evo):
            for f in sorted(os.listdir(evo), reverse=True):
                if f.startswith("round-") and f.endswith(".md"):
                    add(f"Evolution {f[:-3].replace('-', ' ')}", os.path.join("runs", "evolve", f))
        labd = os.path.join(ROOT, "runs", "lab")
        if os.path.isdir(labd):
            for d in sorted(os.listdir(labd)):
                add(f"Viability lab: {d}", os.path.join("runs", "lab", d, "report.md"))
        try:                                                     # the players' Viability Rankings (data/vr), rebuilt when the files change
            from . import vr as _vr
            rounds = _vr.cached(ROOT)
            if rounds:
                rel = os.path.join("runs", "vr_report.md")
                text = _vr.report(rounds)
                path = os.path.join(ROOT, rel)
                old = open(path, encoding="utf-8").read() if os.path.isfile(path) else ""
                if old != text:
                    _write(rel, text)
                add(f"Viability Rankings (R{rounds[0].n}-R{rounds[-1].n})", rel)
        except Exception:
            pass
        add("Replay patterns", os.path.join("runs", "playbook", "patterns.md"))
        add("Drafted playbook rules", os.path.join("runs", "playbook", "playbook-draft.txt"))
        rep = os.path.join(ROOT, "reports")
        if os.path.isdir(rep):
            for d in sorted(os.listdir(rep)):
                add(f"Team report: {d}", os.path.join("reports", d, "report.md"))
        st = os.path.join(ROOT, "runs", "stats")
        if os.path.isdir(st):
            for f in sorted(os.listdir(st), reverse=True):
                if f.endswith(".txt"):
                    add(f"Local usage: {f}", os.path.join("runs", "stats", f))
        add("How to run (full guide)", "HOW_TO_RUN.txt")
        return out

    def read_file(self, rel: str) -> str:
        rel = (rel or "").replace("/", os.sep)
        full = os.path.realpath(os.path.join(ROOT, rel))
        allowed = [os.path.realpath(os.path.join(ROOT, d)) for d in ("runs", "reports", "teams", "data", "examples")]
        okfile = full == os.path.realpath(os.path.join(ROOT, "HOW_TO_RUN.txt"))
        if not (okfile or any(full.startswith(a + os.sep) for a in allowed)) or not full.endswith((".md", ".txt", ".csv")):
            raise ValueError("That file cannot be shown here.")
        with open(full, encoding="utf-8", errors="replace") as f:
            return f.read()

    # ---- the Cull button
    def cull(self, scope) -> dict:
        """Retire teams / bot variants whose record is below 50% (at least 10 games). If an evolution run is going, it does it
        itself (so its pool stays in step); otherwise the files are changed directly."""
        scope = scope if scope in ("teams", "bots", "both") else "both"
        if self.job.running and "evolution" in (self.job.label or "").lower():
            _write(os.path.join("runs", "evolve", "CULL"), scope + "\n")
            return {"queued": True, "scope": scope}
        from .liveevo import offline_cull
        res = offline_cull(os.path.join(ROOT, "teams"), os.path.join(ROOT, "runs"), scope)
        return {"queued": False, "scope": scope, "teams": res["teams"], "bots": res["bots"]}

    # ---- playbook editor
    PLAYBOOKS = {"playbook": ("playbook.txt", "playbook.txt")}

    def playbook_get(self, which: str) -> dict:
        from .playbook import parse_playbook
        fname, ex = self.PLAYBOOKS[which]
        data, example = os.path.join(ROOT, "data", fname), os.path.join(ROOT, "examples", ex)
        path = data if os.path.isfile(data) else example
        text = open(path, encoding="utf-8").read() if os.path.isfile(path) else ""
        return {"text": text, "source": "your edited copy (data)" if path == data else "the built-in example",
                "errors": parse_playbook(text).errors}

    def playbook_save(self, which: str, text: str) -> dict:
        from .playbook import parse_playbook
        fname, _ = self.PLAYBOOKS[which]
        pb = parse_playbook(text or "")
        _write(os.path.join("data", fname), text or "")
        return {"ok": True, "errors": pb.errors, "rules": len(pb.rules)}

    def quit(self):
        self.job.stop()
        self.server.stop()
        self.rogue.stop()


# ----------------------------------------------------------------------------- http

def make_handler(app: App):
    html_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web", "index.html")

    class H(BaseHTTPRequestHandler):
        server_version = "OUPanel"

        def log_message(self, *a):          # keep the black window quiet
            pass

        # -- helpers
        def _host_ok(self) -> bool:
            host = (self.headers.get("Host") or "").lower()
            return host in (f"127.0.0.1:{app.port}", f"localhost:{app.port}")

        def _send(self, code: int, body: bytes, ctype: str = "application/json"):
            self.send_response(code)
            self.send_header("Content-Type", ctype + "; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, obj, code: int = 200):
            self._send(code, json.dumps(obj).encode("utf-8"))

        def _body(self) -> dict:
            n = int(self.headers.get("Content-Length") or 0)
            if n > 2_000_000:
                raise ValueError("Too much data.")
            raw = self.rfile.read(n) if n else b"{}"
            return json.loads(raw.decode("utf-8") or "{}")

        def _guard(self) -> bool:
            if not self._host_ok():
                self._send(403, b"forbidden", "text/plain")
                return False
            if self.path.startswith("/api/") and self.headers.get("X-Token") != app.token:
                self._send(403, b"forbidden", "text/plain")
                return False
            return True

        def _sprite(self, name: str):
            """/sprites/<species id>.png: the Gen 3 party icon from ou_builder/web/sprites (files named by dex number, data/dexnum.json
            maps names to numbers); anything else is sent to Showdown's sprite (needs the internet)."""
            from .ids import to_id
            kind = ""
            if name.startswith(("front/", "back/")):
                kind, name = name.split("/", 1)
            sid = to_id(name)
            num = _dexnums().get(sid)
            body = _sprite_bytes(os.path.dirname(html_path), num, kind) if num else None
            if body:
                if True:
                    self.send_response(200)
                    self.send_header("Content-Type", "image/png")
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("Cache-Control", "max-age=86400")
                    self.end_headers()
                    self.wfile.write(body)
                    return
            self.send_response(302)
            self.send_header("Location", f"https://play.pokemonshowdown.com/sprites/{'gen3-back' if kind == 'back' else 'gen3'}/{sid}.png")
            self.end_headers()

        # -- routes
        def do_GET(self):
            if not self._guard():
                return
            u = urlparse(self.path)
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            try:
                if u.path in ("/", "/index.html"):
                    page = open(html_path, encoding="utf-8").read().replace("__TOKEN__", app.token)
                    return self._send(200, page.encode("utf-8"), "text/html")
                if u.path.startswith("/sprites/") and u.path.endswith(".png"):
                    return self._sprite(u.path[len("/sprites/"):-4])
                if u.path == "/watch":
                    return self._send(200, watch_page(app.token, q.get("mode", "once")), "text/html")
                if u.path == "/api/replay_latest":
                    return self._json(latest_replay(q.get("skip", "")) or {})
                if u.path == "/api/state":
                    return self._json(app.state())
                if u.path == "/api/log":
                    r = {"server": app.server, "rogue": app.rogue}.get(q.get("slot"), app.job)
                    lines, nxt = r.tail(int(q.get("since", 0) or 0))
                    return self._json({"lines": lines, "next": nxt, "running": r.running, "exit": r.exit_code,
                                       "label": r.label})
                if u.path == "/api/speed":
                    return self._json(app.speed_tiers())
                if u.path == "/api/spreads":
                    from .spreads import spreads as _spreads
                    return self._json(_spreads(ROOT, q.get("id", "")))
                if u.path == "/api/learnset":
                    return self._json(app.learnset(q.get("id", "")))
                if u.path == "/api/mon":
                    return self._json(app.mon_stats(q.get("id", ""), q.get("player", "")))
                if u.path == "/api/lab":
                    return self._json(app.lab())
                if u.path == "/api/players":
                    from . import monstats as _ms
                    return self._json({"players": _ms.players(ROOT)})
                if u.path == "/api/vr":
                    return self._json(app.vr_view())
                if u.path == "/api/teams":
                    return self._json(app.teams())
                if u.path == "/api/team":
                    return self._json({"text": app.team_text(q.get("name", ""))})
                if u.path == "/api/results":
                    return self._json(app.results())
                if u.path == "/api/ladder":
                    return self._json(app.ladder_get())
                if u.path == "/api/files":
                    return self._json(app.report_files())
                if u.path == "/api/file":
                    return self._json({"text": app.read_file(q.get("path", ""))})
                if u.path == "/api/playbook":
                    return self._json(app.playbook_get(q.get("which") if q.get("which") in App.PLAYBOOKS else "playbook"))
                self._send(404, b"not found", "text/plain")
            except ValueError as e:
                self._json({"error": str(e)}, 400)
            except Exception as e:
                self._json({"error": f"{type(e).__name__}: {e}"}, 500)

        def do_POST(self):
            if not self._guard():
                return
            u = urlparse(self.path)
            try:
                b = self._body()
                if u.path == "/api/run":
                    return self._json(app.run_action(b.get("action", ""), b.get("params") or {}))
                if u.path == "/api/stop":
                    (app.server if b.get("slot") == "server" else app.job).stop()
                    return self._json({"ok": True})
                if u.path == "/api/server":
                    return self._json(app.server_op(b.get("op", "start")))
                if u.path == "/api/evolve_stop":
                    if b.get("op") == "clear":
                        for n in ("STOP", "STOP_GAMES"):
                            try:
                                os.remove(os.path.join(ROOT, "runs", "evolve", n))
                            except OSError:
                                pass
                    elif b.get("op") == "games":                 # end now: games in progress finish, nobody starts a new one
                        _write(os.path.join("runs", "evolve", "STOP_GAMES"), "stop\n")
                    else:
                        _write(os.path.join("runs", "evolve", "STOP"), "stop\n")
                    return self._json({"ok": True})
                if u.path == "/api/formats":
                    return self._json(app.formats_op(b.get("op", "trim")))
                if u.path == "/api/rogue":
                    return self._json(app.rogue_op(b.get("op", "status")))
                if u.path == "/api/ladder_reset":
                    return self._json(app.ladder_reset(b.get("who"), bool(b.get("force"))))
                if u.path == "/api/cull":
                    return self._json(app.cull(b.get("scope")))
                if u.path == "/api/settings":
                    ps = _clean_path(b.get("ps_dir"))
                    app.settings["ps_dir"] = ps
                    save_settings(app.settings)
                    return self._json({"ok": True})
                if u.path == "/api/team_add":
                    return self._json(app.team_add(b.get("name"), b.get("text")))
                if u.path == "/api/team_retire":
                    return self._json(app.team_retire(b.get("name")))
                if u.path == "/api/report_to_pool":
                    return self._json(app.report_to_pool(b.get("name")))
                if u.path == "/api/playbook":
                    which = b.get("which") if b.get("which") in App.PLAYBOOKS else "playbook"
                    return self._json(app.playbook_save(which, b.get("text") or ""))
                if u.path == "/api/quit":
                    self._json({"ok": True})
                    app.quit()
                    threading.Thread(target=lambda: (time.sleep(0.4), os._exit(0)), daemon=True).start()
                    return
                self._send(404, b"not found", "text/plain")
            except ValueError as e:
                self._json({"error": str(e)}, 400)
            except RuntimeError as e:
                self._json({"error": str(e)}, 409)
            except Exception as e:
                self._json({"error": f"{type(e).__name__}: {e}"}, 500)

    return H


def open_in_firefox(url: str):
    """Firefox if we can find it, otherwise whatever browser is the default."""
    candidates = [shutil.which("firefox"), r"C:\Program Files\Mozilla Firefox\firefox.exe",
                  r"C:\Program Files (x86)\Mozilla Firefox\firefox.exe", "/usr/bin/firefox",
                  "/Applications/Firefox.app/Contents/MacOS/firefox"]
    for c in candidates:
        if c and os.path.isfile(c):
            try:
                subprocess.Popen([c, url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                return
            except OSError:
                pass
    webbrowser.open(url)


def serve(port: int = 8765, open_browser: bool = True):
    os.chdir(ROOT)
    app = App(port)

    def _smogon3():                                   # the Pokemon Info tab reads the last three months of Smogon stats, combined
        try:
            from .usage3 import ensure
            ensure(ROOT)
        except Exception:
            pass
    threading.Thread(target=_smogon3, daemon=True).start()
    httpd = None
    for p in range(port, port + 20):
        try:
            app.port = p
            httpd = ThreadingHTTPServer(("127.0.0.1", p), make_handler(app))
            break
        except OSError:
            continue
    if httpd is None:
        raise SystemExit("Could not open a port for the control page. Close other copies of it and try again.")
    url = f"http://127.0.0.1:{app.port}/"
    print("=" * 60)
    print(" OU Builder control page")
    print(f" Open this address in Firefox if it does not open by itself:\n   {url}")
    print(" Leave this black window open while you use the page.")
    print(" To quit: use the Quit button on the page, or press Ctrl+C here.")
    print("=" * 60)
    if open_browser:
        threading.Timer(0.8, lambda: open_in_firefox(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        app.quit()
