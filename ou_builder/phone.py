"""A copy of the Pokemon Info tab that works on its own (a phone, offline): one HTML file with every number baked in.

python -m ou_builder phone [--out runs/pokemon_info.html]

It runs the same code the control page runs (webui.App: the VR data, speed tiers, every Pokemon's stats from runs/monstats.json, its
learnable moves and spreads), puts the answers into the page as JSON, the party icons as images inside the page, and swaps the page's
server calls for lookups in that JSON. The copy is a snapshot: run this again after more games to refresh it.
runs/monstats.json is used as it is (open a Pokemon page in the control page first if it has never been built).
"""
from __future__ import annotations

import base64
import json
import os
import re
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
PLAYER_MIN_GAMES = 8            # players with fewer tournament games are left out of the phone copy's player filter
PLAYER_BUDGET = 6_000_000       # bytes of player data at most
LAB_MIN_GAMES = 3               # players with fewer games are left out of the phone copy's Players table

SHIM = r"""
const $=id=>document.getElementById(id), v=id=>$(id).value, c=id=>$(id).checked;
function toast(msg){const t=$("toast");t.textContent=msg;t.style.display="block";clearTimeout(toast.t);toast.t=setTimeout(()=>t.style.display="none",6000);}
function esc(s){return String(s).replace(/[&<>"]/g,m=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[m]));}
const pct=x=>(100*x).toFixed(1)+"%";
const SPR=id=>DATA.sprites[id]?("data:image/png;base64,"+DATA.sprites[id]):"data:image/gif;base64,R0lGODlhAQABAAAAACH5BAEKAAEALAAAAAABAAEAAAICTAEAOw==";
window.SPRB_OVERRIDE=(k,id)=>{const b=((DATA.battle||{})[k]||{})[id];return b?"data:image/png;base64,"+b:SPR(id);};
function learnRows(id){const L=DATA.learn[id];if(!L)return{file:"",rows:[]};const M=DATA.moves;
  const T=((DATA.mon[id]||{}).mon||{}).tour, tid=s=>String(s).toLowerCase().replace(/[^a-z0-9]/g,"");
  const tmap=T&&T.moves?Object.fromEntries(T.moves.map(([n,v])=>[tid(n),v])):null;
  return {file:DATA.learnFile,rows:L.map(([mid,g,use,tour,ai])=>{const x=M[mid];return {id:mid,name:x[0],type:x[1],cat:x[2],bp:x[3],acc:x[4],pp:x[5],desc:x[6],use,tour:tmap?(tmap[mid]??null):tour,ai,group:g};})};}
async function api(path){
  const m=path.match(/^\/api\/(\w+)(?:\?id=(.*))?$/), what=m&&m[1], id=m&&m[2]?decodeURIComponent(m[2]):"";
  const copy=x=>x==null?x:JSON.parse(JSON.stringify(x));
  if(what==="vr")return copy(DATA.vr);
  if(what==="speed")return DATA.speed;
  if(what==="players")return {players:DATA.playerList||[]};
  if(what==="lab")return DATA.lab&&DATA.lab.ready?DATA.lab:{ready:false,status:"not in this copy: run the replay lab on the PC first"};
  if(what==="mon"){const pm=path.match(/[?&]player=([^&]*)/), pl=pm?decodeURIComponent(pm[1]):"", key=pl.toLowerCase().replace(/[^a-z0-9]/g,"");
    const base=copy(DATA.mon[id.split("&")[0]]||{ready:true,building:false,sources:DATA.sources,built:DATA.built,mon:null});
    if(!pl)return base; const P=(DATA.players||{})[key];
    if(!P){toast("This player is not in the phone copy (only players with the most games are).");return base;}
    const e=P.mons[id.split("&")[0]]||{}; base.mon=base.mon||{}; base.mon.tour=copy(e.tour)||null; base.mon.beh=base.mon.beh||{}; base.mon.beh.tour=copy(e.beh)||null;
    base.sources=Object.assign({},base.sources,{tour:{games:P.games,player:pl}}); base.player=pl; return base;}
  if(what==="learnset")return learnRows(id);
  if(what==="spreads")return DATA.spreads[id]||{smogon:[],sets:[],teams:[],samples:[]};
  throw new Error("Not in this offline copy");
}
"""

MOBILE_CSS = """
body{padding:0 0 30px}
.ph-top{display:flex;align-items:center;gap:10px;padding-block:10px;padding-left:max(16px,env(safe-area-inset-left,0px));padding-right:max(16px,env(safe-area-inset-right,0px));border-bottom:1px solid var(--line);background:var(--panel);position:sticky;top:env(safe-area-inset-top,0px);z-index:20}
body::before{content:"";position:fixed;inset:0 0 auto;height:env(safe-area-inset-top,0px);z-index:21;background:var(--panel)}
.ph-top b{font-size:17px}.ph-top small{color:var(--muted);font-size:11.5px;flex:1}
.ph-top button{font:inherit;font-size:12.5px;border:1px solid var(--accent);background:transparent;color:var(--accent);border-radius:8px;padding:4px 10px}
main.ph{max-width:1500px;margin:0 auto;padding-block:12px;padding-left:max(16px,env(safe-area-inset-left,0px));padding-right:max(16px,env(safe-area-inset-right,0px))}
.mv-col{overflow-x:auto}
@media (max-width:760px){
  .vr-head h2{font-size:21px}.vr-head{gap:6px 12px}.vr-view{margin-left:0}
  .vr-bar{gap:8px}.vr-bar input[type=text]{width:100%;flex:1 1 100%}
  .vr-bar label{font-size:13px;flex-wrap:wrap;max-width:100%}
  .vr-bar select,.vr-bar input{max-width:100%}
  #spdChart .spd-row .bar{display:none}.spd-row{grid-template-columns:44px minmax(0,1fr) !important}
  .vr-head .sub{font-size:12.5px}
  .vr-facts{grid-template-columns:1fr !important}
  .mv-top{padding:10px;gap:10px}.mv-top .icon{width:64px;height:64px}.mv-top h2{font-size:26px}
  .mv-base{flex:1 1 100%;max-width:none;min-width:0}
  .mv-stats{margin-left:0;max-width:none;width:100%}
  .mv-roles{max-width:none}
  .mv-cols{grid-template-columns:1fr !important}
  .mv-tabs{flex-wrap:nowrap;overflow-x:auto;padding-bottom:4px;-webkit-overflow-scrolling:touch}
  .mv-tabs button{white-space:nowrap;flex:0 0 auto}
  .mv-learn td.ds{min-width:200px}
  .mv-row.mon{grid-template-columns:28px minmax(0,1fr) 70px 74px}
  .mv-row.mon.on{grid-template-columns:28px minmax(0,1fr) 60px 64px}
  .spd-row{grid-template-columns:42px 54px minmax(0,1fr);gap:6px}.spd-row .v{font-size:16px}
  .spd-mon{font-size:12px}
  .vr-roles .grp b{min-width:100%}
  .rv-grid{grid-template-columns:1fr 1fr}
  .rv-card{padding:6px}.rv-card img{width:36px;height:36px}
}
"""


def _sprites(root: str, ids, kind: str = "") -> dict:
    """{species id: base64 png}: party icons, or with kind "front" / "back" the battle sprites (web/battle_sprites.zip)."""
    zp = os.path.join(HERE, "web", "battle_sprites.zip" if kind else "sprites.zip")
    nums = {}
    try:
        with open(os.path.join(root, "data", "dexnum.json"), encoding="utf-8") as fh:
            nums = json.load(fh)
    except OSError:
        pass
    out = {}
    if not os.path.isfile(zp):
        return out
    with zipfile.ZipFile(zp) as z:
        names = set(z.namelist())
        for sid in ids:
            n = nums.get(sid)
            if not n:
                continue
            pre = kind + "/" if kind else ""
            for cand in (f"{pre}{int(n):04d}.png", f"{pre}{int(n):03d}.png", f"{pre}{n}.png"):
                if cand in names:
                    out[sid] = base64.b64encode(z.read(cand)).decode()
                    break
    return out


PY_MODULES = ("__init__.py", "ids.py", "dex.py", "monstats.py", "behavior.py", "replaylab.py", "elo.py", "usage3.py")


def _engine() -> str:
    with open(os.path.join(HERE, "web", "replays_engine.js"), encoding="utf-8") as fh:
        return fh.read()


def _strip_replays(data: dict, root: str):
    """The "your own replays" copy: no tournament numbers at all, plus what the in-browser analysis needs (the app's Python files,
    the dex, the move data, the Elo Project sheet, each Pokemon's most used moves)."""
    for r in data["mon"].values():
        mm = r.get("mon") or {}
        mm["tour"] = None
        if mm.get("beh"):
            mm["beh"]["tour"] = None
        r["sources"] = dict(r.get("sources") or {}, tour={"games": 0})
    data["sources"] = dict(data.get("sources") or {}, tour={"games": 0})
    for rows in data["learn"].values():
        for row in rows:
            row[3] = None
    data["players"], data["playerList"] = {}, []
    data["lab"] = {"ready": True, "building": False, "games": 0, "players": {}, "mons": {}}
    src = {}
    for n in PY_MODULES:
        with open(os.path.join(HERE, n), encoding="utf-8") as fh:
            src[n] = fh.read()
    with open(os.path.join(root, "data", "dex.json"), encoding="utf-8") as fh:
        dex = json.load(fh)
    dex = {"species": {k: {kk: v[kk] for kk in ("name", "types", "baseStats", "abilities") if kk in v} for k, v in dex["species"].items()},
           "moves": dex["moves"]}
    with open(os.path.join(root, "data", "movefx.json"), encoding="utf-8") as fh:
        movefx = json.load(fh)
    from .usage3 import stats_path
    top = {"info": {}, "data": {}}
    sp = stats_path(root)
    if sp:
        with open(sp, encoding="utf-8") as fh:
            st = json.load(fh).get("data") or {}
        for name, e in st.items():
            mv = sorted((e.get("Moves") or {}).items(), key=lambda kv: -kv[1])[:8]
            top["data"][name] = {"Moves": dict(mv)}
    elo_csv = ""
    ep = os.path.join(root, "data", "elo", "full_rankings.csv")
    if os.path.isfile(ep):
        with open(ep, encoding="utf-8-sig") as fh:
            elo_csv = fh.read()
    data["py"] = {"src": src, "dex": dex, "movefx": movefx, "top": top, "elo": elo_csv}


def _strip_private(data: dict):
    """Take out everything that comes from the bots or from the owner's own team pool."""
    for m in list(data["vr"].get("mons") or []) + list((data["vr"].get("extra") or {}).values()):
        m.pop("threat", None)
        m.pop("pool", None)
    for r in data["mon"].values():
        mm = r.get("mon") or {}
        mm.pop("ai", None)
        if mm.get("beh"):
            mm["beh"].pop("ai", None)
        if r.get("sources"):
            r["sources"].pop("ai", None)
    if data.get("sources"):
        data["sources"].pop("ai", None)
    for rows in data["learn"].values():
        for row in rows:
            row[4] = None                                   # the AI share column
    for sp in data["spreads"].values():
        sp.pop("teams", None)
    data["spreads"] = {k: v for k, v in data["spreads"].items() if any(v.values())}


def build(root: str = ".", out: str = os.path.join("runs", "pokemon_info.html"), progress=print, fragment: bool = False,
          public: bool = False, fragment_out: str = "", blank: bool = False) -> str:
    """public=True: the copy to share with friends: nothing from the bots (no AI games, AI columns, builder threats, pool teams,
    your teams' spreads); only Smogon, the VR, the tournament replays and the sample teams."""
    from . import webui
    from .ids import to_id
    from .spreads import spreads

    try:
        from .usage3 import ensure
        ensure(root, progress=progress)              # the last three months of Smogon stats, combined (downloads what is missing)
    except Exception as e:
        progress(f"Smogon 3-month stats: {e}")
    app = webui.App()
    store_path = os.path.join(root, "runs", "monstats.json")
    ms = {}
    if os.path.isfile(store_path):
        with open(store_path, encoding="utf-8") as fh:
            ms = json.load(fh)

    class _Store:                                       # the cached numbers as they are: no rebuild from here
        def mon(self, sid):
            return {"ready": bool(ms), "building": False, "status": "", "built": ms.get("built"), "sources": ms.get("sources"),
                    "mon": (ms.get("mons") or {}).get(to_id(sid))}
    app._monstore = _Store()
    progress("rankings...")
    vr = app.vr_view()
    ids = [m["id"] for m in vr["mons"]] + list((vr.get("extra") or {}).keys())
    progress(f"{len(ids)} Pokemon: stats, moves, spreads...")
    mon, learn, sprd, moves = {}, {}, {}, {}
    learn_file = ""
    for sid in ids:
        r = app.mon_stats(sid)
        if r.get("mon"):
            mon[sid] = r
        L = app.learnset(sid)
        learn_file = L.get("file") or learn_file
        rows = []
        for x in L.get("rows", []):
            moves.setdefault(x["id"], [x["name"], x["type"], x["cat"], x["bp"], x["acc"], x["pp"], x["desc"]])
            rows.append([x["id"], x["group"], x["use"], x["tour"], x["ai"]])
        if rows:
            learn[sid] = rows
        s = spreads(root, sid)
        if any(s.values()):
            sprd[sid] = s
    # the player filter: one player's side of the tournament replays, for the players with the most games (up to PLAYER_BUDGET bytes)
    from . import monstats
    plist, pdata, used = [], {}, 0
    if ms and not blank:
        for name, n in monstats.players(root):
            if n < PLAYER_MIN_GAMES or used > PLAYER_BUDGET:
                break
            pe = monstats.player_entries(root, name)
            per = {}
            for sid in pe["mons"]:
                r = app.mon_stats(sid, name)
                mm = r.get("mon") or {}
                per[sid] = {"tour": mm.get("tour"), "beh": (mm.get("beh") or {}).get("tour")}
            blob_p = json.dumps(per, separators=(",", ":"))
            used += len(blob_p)
            pdata[to_id(name)] = {"games": pe["games"], "mons": per}
            plist.append([name, n])
        if plist:
            progress(f"{len(plist)} players for the player filter ({used // 1024} KB)")
    lab = {}
    lp = os.path.join(root, "runs", "replaylab.json")
    if os.path.isfile(lp):
        with open(lp, encoding="utf-8") as fh:
            ld = json.load(fh)
        lab = {"ready": True, "building": False, "built": ld.get("built"), "games": ld.get("games"), "mons": ld.get("mons") or {},
               "players": {k: v for k, v in (ld.get("players") or {}).items() if v.get("games", 0) >= LAB_MIN_GAMES}}
        progress(f"replay lab: {len(lab['players'])} players, {len(lab['mons'])} Pokemon ratings")
    data = {"vr": vr, "speed": app.speed_tiers(), "mon": mon, "players": pdata, "playerList": plist, "lab": lab, "learn": learn, "moves": moves, "learnFile": learn_file,
            "spreads": sprd, "sprites": _sprites(root, ids),
            "battle": {"front": _sprites(root, ids, "front"), "back": _sprites(root, ids, "back")}, "sources": ms.get("sources"), "built": ms.get("built")}
    progress("page...")
    with open(os.path.join(HERE, "web", "index.html"), encoding="utf-8") as fh:
        page = fh.read()
    style = page[page.index("<style>") + 7:page.index("</style>")]
    sec = page[page.index('<section class="tab" id="t-vr">'):page.index('<div id="monBg" aria-hidden="true"></div>') +
               len('<div id="monBg" aria-hidden="true"></div>')]
    sec = sec.replace('<section class="tab" id="t-vr">', '<section class="tab on" id="t-vr">', 1)
    js = page[page.index("const IS_PUBLIC="):page.rindex("</script>")]
    js = re.sub(r"/sprites/\$\{([^}]+)\}\.png", r"${SPR(\1)}", js)
    sec = re.sub(r"/sprites/\$\{([^}]+)\}\.png", r"${SPR(\1)}", sec)
    stamp = data["built"] or ""
    when = __import__("time").strftime("%b %d")
    if public or blank:
        _strip_private(data)
    if blank:
        _strip_replays(data, root)
    blob = json.dumps(data, separators=(",", ":")).replace("</", "<\\/")
    html = f"""<!doctype html>
<html lang="en">
<script>try{{const t=localStorage.getItem('theme');if(t==='dark'||t==='light')document.documentElement.dataset.theme=t;}}catch(e){{}}</script>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="theme-color" content="#10151c">
<title>Pokemon Info</title>
<style>{style}{MOBILE_CSS}</style>
</head>
<body class="wide">
<div class="ph-top"><b>Pokemon Info</b><small title="games counted {stamp}">ADV OU · {when}</small>
<button id="themeBtn" onclick="cycleTheme()"></button></div>
<div id="toast"></div>
<main class="ph">
{sec}
</main>
{"<script>window.OU_PUBLIC=true;</script>" if (public or blank) else ""}
<script>const DATA={blob};</script>
<script>{SHIM}
{js}
{_engine() if blank else ""}
{"replaysInit().then(()=>{themeLabel(); loadVR();});" if blank else "themeLabel(); loadVR();"}
</script>
</body>
</html>
"""
    def as_fragment(html):                             # for a hosted page that supplies its own doctype / head / body
        html = (html.replace("<!doctype html>\n<html lang=\"en\">\n", "").replace("<head>\n", "").replace("</head>\n", "")
                .replace('<body class="wide">', '<meta name="claude:viewport-fit-sides" content="cover">\n<script>document.body.classList.add("wide")</script>', 1)
                .replace("</body>\n</html>\n", ""))
        html = html.replace('<meta charset="utf-8">\n<meta name="viewport" content="width=device-width, initial-scale=1">\n', "")
        html = html[html.index("<title>"):] if "<title>" in html else html
        html = html.replace("<title>Pokemon Info</title>\n", "<title>Pokemon Info</title>\n<script>try{const t=localStorage.getItem('theme');if(t==='dark'||t==='light')document.documentElement.dataset.theme=t;}catch(e){}</script>\n", 1)
        return html
    for path, text in ((out, as_fragment(html) if fragment else html), (fragment_out, as_fragment(html))):
        if not path:
            continue
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
        progress(f"wrote {path} ({os.path.getsize(path) // 1024} KB)")
    return out
