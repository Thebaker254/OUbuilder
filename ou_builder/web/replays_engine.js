// Pokemon Info, "your own replays" copy: a replay database in this browser (IndexedDB) and the same analysis the PC app runs,
// done in the browser by the app's own Python code (Pyodide, loaded once from the jsDelivr CDN).
// Replays come in by Showdown replay link, by a player's name (Showdown's replay search), by file (a replay's .html / .json, or a
// database file saved from here) or pasted. "Save the database" writes every replay to one .json file to keep or pass on.
(function(){
document.documentElement.classList.add("blank");
const PYODIDE="https://cdn.jsdelivr.net/pyodide/v0.26.4/full/pyodide.js";
const ENG={db:null,py:null,busy:false,count:0,mem:new Map(),kvmem:{},status:"",log:[]};
const toId=s=>String(s||"").toLowerCase().replace(/[^a-z0-9]/g,"");

// ---------- storage: IndexedDB, or memory when the browser refuses it ----------
function idb(){return new Promise(res=>{try{const r=indexedDB.open("ou-pokemon-info",1);
  r.onupgradeneeded=()=>{const d=r.result;if(!d.objectStoreNames.contains("replays"))d.createObjectStore("replays",{keyPath:"id"});if(!d.objectStoreNames.contains("kv"))d.createObjectStore("kv");};
  r.onsuccess=()=>res(r.result);r.onerror=()=>res(null);}catch(e){res(null);}});}
function tx(store,mode,fn){return new Promise((res,rej)=>{const t=ENG.db.transaction(store,mode),s=t.objectStore(store);let out;try{out=fn(s);}catch(e){rej(e);return;}
  t.oncomplete=()=>res(out instanceof IDBRequest?out.result:out);t.onerror=()=>rej(t.error);});}
async function dbAll(){if(!ENG.db)return [...ENG.mem.values()];return tx("replays","readonly",s=>s.getAll());}
async function dbPut(rows){if(!ENG.db){rows.forEach(r=>ENG.mem.set(r.id,r));return;}await tx("replays","readwrite",s=>{rows.forEach(r=>s.put(r));});}
async function dbDel(id){if(!ENG.db){ENG.mem.delete(id);return;}await tx("replays","readwrite",s=>s.delete(id));}
async function dbClear(){if(!ENG.db){ENG.mem.clear();return;}await tx("replays","readwrite",s=>s.clear());}
async function dbCount(){if(!ENG.db)return ENG.mem.size;return tx("replays","readonly",s=>s.count());}
async function kvGet(k){if(!ENG.db)return ENG.kvmem[k];return tx("kv","readonly",s=>s.get(k));}
async function kvSet(k,v){if(!ENG.db){ENG.kvmem[k]=v;return;}await tx("kv","readwrite",s=>s.put(v,k));}

// ---------- getting replays ----------
function replayId(s){s=(s||"").trim();if(!s)return null;
  const m=s.match(/(?:replay\.pokemonshowdown\.com\/)?((?:[a-z0-9]+-)?gen\d[a-z0-9]*-\d+(?:-[a-z0-9]+pw)?)/i);return m?m[1].toLowerCase():null;}
async function fetchReplay(id){
  const r=await fetch(`https://replay.pokemonshowdown.com/${id}.json`);
  if(!r.ok)throw new Error(r.status===404?"not found (private, or a typo)":"Showdown answered "+r.status);
  const j=await r.json();return norm(j,id);}
function norm(j,id){return {id:(j.id||id||"").toLowerCase(),format:toId(j.formatid||j.format||""),players:j.players||[j.p1,j.p2].filter(Boolean),
  uploadtime:j.uploadtime||Math.floor(Date.now()/1000),log:j.log||j.inputlog||""};}
async function searchPlayer(user,max){
  const ids=[];let before="";
  for(let page=0;page<40&&ids.length<max;page++){
    const r=await fetch(`https://replay.pokemonshowdown.com/search.json?user=${encodeURIComponent(toId(user))}&format=gen3ou${before?`&before=${before}`:""}`);
    if(!r.ok)throw new Error("Showdown's replay search answered "+r.status);
    const a=await r.json();if(!Array.isArray(a)||!a.length)break;
    a.slice(0,50).forEach(x=>ids.push(x.id));if(a.length<51)break;before=a[Math.min(a.length,50)-1].uploadtime;}
  return ids.slice(0,max);}
function fromHtml(text,name){
  const m=text.match(/<script[^>]*class="battle-log-data"[^>]*>([\s\S]*?)<\/script>/);if(!m)return null;
  const tmp=document.createElement("textarea");tmp.innerHTML=m[1];const log=tmp.value;
  const idm=text.match(/name="replayid"\s+value="([^"]+)"/)||text.match(/(gen3ou-\d+(?:-[a-z0-9]+pw)?)/i);
  const id=(idm?idm[1]:("file-"+toId(name))).toLowerCase();
  const pl=[...log.matchAll(/^\|player\|p[12]\|([^|\n]+)/gm)].map(x=>x[1]);
  return {id,format:"gen3ou",players:pl,uploadtime:Math.floor(Date.now()/1000),log};}
function fromPaste(text){
  if(!/\|player\|p1\|/.test(text))return null;
  let h=0;for(let i=0;i<text.length;i++)h=(h*31+text.charCodeAt(i))|0;
  const pl=[...text.matchAll(/^\|player\|p[12]\|([^|\n]+)/gm)].map(x=>x[1]);
  return {id:"pasted-"+(h>>>0).toString(36),format:"gen3ou",players:pl,uploadtime:Math.floor(Date.now()/1000),log:text};}

// ---------- the analysis (the app's own Python, in the browser) ----------
function loadScript(src){return new Promise((res,rej)=>{const s=document.createElement("script");s.src=src;s.onload=res;s.onerror=()=>rej(new Error("could not load "+src+" (no internet?)"));document.head.appendChild(s);});}
async function pyReady(){
  if(ENG.py)return ENG.py;
  say("Loading the analysis engine (about 15 MB, only the first time; needs the internet)...");
  if(!window.loadPyodide)await loadScript(PYODIDE);
  const py=await loadPyodide();
  say("Loading numpy...");
  await py.loadPackage("numpy");
  const P=DATA.py;
  py.FS.mkdirTree("/w/ou_builder");py.FS.mkdirTree("/w/data/cache");py.FS.mkdirTree("/w/data/elo");
  for(const [n,src] of Object.entries(P.src))py.FS.writeFile("/w/ou_builder/"+n,src);
  py.FS.writeFile("/w/data/dex.json",JSON.stringify(P.dex));
  py.FS.writeFile("/w/data/movefx.json",JSON.stringify(P.movefx));
  py.FS.writeFile("/w/data/cache/top_gen3ou-moves.json",JSON.stringify(P.top));
  if(P.elo)py.FS.writeFile("/w/data/elo/full_rankings.csv",P.elo);
  py.runPython("import sys\nif '/w' not in sys.path: sys.path.insert(0,'/w')");
  ENG.py=py;return py;}
const ANALYSE=`
import json, os, shutil
from ou_builder import monstats, replaylab
root = '/w'
tr = monstats.tournaments(root)
acc, beh = tr['acc'], tr['beh']
mons = {}
for sp in set(acc.games) | set(beh.games):
    mons[sp] = {'tour': acc.entry(sp), 'beh': beh.entry(sp)}
lab = replaylab.build(root)
plist = monstats.players(root)
players = {}
for name, n in plist[:150]:
    if n < 3:
        break
    pe = monstats.player_entries(root, name)
    players[name] = pe
json.dumps({'games': tr['games'], 'mons': mons, 'lab': {'games': lab['games'], 'built': lab['built'], 'players': lab['players'], 'mons': lab['mons']},
            'playerList': plist, 'players': players})
`;
async function analyse(){
  const reps=await dbAll();
  if(!reps.length){await kvSet("results",null);applyResults(null);say("");return;}
  const py=await pyReady();
  say(`Counting ${reps.length.toLocaleString()} replays...`);await new Promise(r=>setTimeout(r,50));
  py.runPython("import shutil, os\nshutil.rmtree('/w/replays_pro', ignore_errors=True)\nshutil.rmtree('/w/runs', ignore_errors=True)\nos.makedirs('/w/replays_pro')\nfrom ou_builder import monstats\nmonstats._GAMES.clear(); monstats._PLAYER_CACHE.clear()");
  for(const r of reps)py.FS.writeFile(`/w/replays_pro/${r.id.replace(/[^a-z0-9-]/g,"")}.json`,JSON.stringify({id:r.id,formatid:r.format||"gen3ou",log:r.log,uploadtime:r.uploadtime,players:r.players}));
  const R=JSON.parse(py.runPython(ANALYSE));
  R.when=new Date().toLocaleString();R.n=reps.length;
  await kvSet("results",R);applyResults(R);
  say(`Done: ${R.games.toLocaleString()} ADV OU games counted (${reps.length-R.games} skipped: not ADV OU, unfinished or forfeited by inactivity).`);}

// ---------- results into the page ----------
let NAMES=null;
function nameOf(id){if(!NAMES){NAMES={};for(const m of DATA.vr.mons||[])NAMES[m.id]=m.name;for(const [k,m] of Object.entries(DATA.vr.extra||{}))NAMES[k]=m.name;}return NAMES[id]||id;}
function withNames(e){if(!e)return null;e=JSON.parse(JSON.stringify(e));
  for(const k of ["teammates","vs","counters"])(e[k]||[]).forEach(r=>r.splice(1,0,nameOf(r[0])));return e;}
function behNames(b){if(!b)return null;b=JSON.parse(JSON.stringify(b));
  for(const k of ["vs_lead","on","out_to","out_vs"])(b[k]||[]).forEach(r=>r.splice(1,0,nameOf(r[0])));return b;}
function applyResults(R){
  const games=R?R.games:0;
  DATA.sources=Object.assign({},DATA.sources||{},{tour:{games}});
  const ids=new Set([...Object.keys(DATA.mon),...(R?Object.keys(R.mons):[])]);
  for(const id of ids){
    const m=DATA.mon[id]||(DATA.mon[id]={ready:true,building:false,mon:{}});
    m.sources=DATA.sources;m.mon=m.mon||{};
    const e=R&&R.mons[id];
    m.mon.tour=e?withNames(e.tour):null;m.mon.beh=Object.assign({},m.mon.beh||{},{tour:e?behNames(e.beh):null});}
  DATA.lab=R?{ready:true,building:false,built:R.lab.built,games:R.lab.games,players:R.lab.players,mons:R.lab.mons}:{ready:true,building:false,games:0,players:{},mons:{}};
  DATA.playerList=R?R.playerList.filter(x=>x[1]>=3):[];
  DATA.players={};
  if(R)for(const [name,pe] of Object.entries(R.players)){const per={};
    for(const [sid,v] of Object.entries(pe.mons))per[sid]={tour:withNames(v.tour),beh:behNames(v.beh)};
    DATA.players[toId(name)]={games:pe.games,mons:per};}
  ENG.R=R;
  if(window.LAB){LAB.data=null;}VR.ms=null;VR.players=null;
  if(VR.sel)vrOpen(VR.sel);else if(VR.data)vrRender();}

// ---------- the Replays view ----------
function say(t){ENG.status=t;const el=document.getElementById("rpStatus");if(el)el.textContent=t;}
function esc2(s){return esc(String(s==null?"":s));}
async function addReplays(list,how){
  if(ENG.busy){toast("Still working on the last batch.");return;}
  ENG.busy=true;let ok=0,bad=[];const have=new Set((await dbAll()).map(r=>r.id));
  try{
    const todo=list.filter(x=>x&&!have.has(x.id||x));
    for(let i=0;i<todo.length;i++){const x=todo[i];
      say(`${how}: ${i+1} of ${todo.length}...`);
      try{const r=typeof x==="string"?await fetchReplay(x):x;
        if(!r.log||!/\|player\|/.test(r.log))throw new Error("no battle log in it");
        if(r.format&&!/gen3ou/.test(r.format))throw new Error(`${r.format}, not ADV OU`);
        await dbPut([r]);ok++;}
      catch(e){bad.push(`${typeof x==="string"?x:x.id}: ${e.message==="Failed to fetch"?"the browser blocked the download (open the replay, use Download, and add the file instead)":e.message}`);}
      if(typeof x==="string")await new Promise(r=>setTimeout(r,120));}
    const skipped=list.length-todo.length;
    ENG.log=[`Added ${ok}${skipped?`, ${skipped} already in the database`:""}${bad.length?`, ${bad.length} failed`:""}.`].concat(bad.slice(0,30));
    if(ok){await analyse();}else say("");}
  catch(e){say("Stopped: "+e.message);}
  finally{ENG.busy=false;replaysRender();}}
async function readFiles(files){
  const rows=[];let dbs=0;
  for(const f of files){const t=await f.text();
    if(/\.html?$/i.test(f.name)){const r=fromHtml(t,f.name);if(r)rows.push(r);continue;}
    try{const j=JSON.parse(t);
      if(Array.isArray(j.replays)){dbs++;j.replays.forEach(r=>rows.push(norm(r,r.id)));}
      else if(Array.isArray(j)){j.forEach(r=>rows.push(norm(r,r.id)));}
      else if(j.log)rows.push(norm(j,toId(f.name.replace(/\.json$/i,""))));}
    catch(e){const r=fromPaste(t);if(r)rows.push(r);}}
  if(!rows.length){toast("No replays found in those files.");return;}
  await addReplays(rows,dbs?"Importing the database":"Adding files");}
async function saveDb(){
  const reps=await dbAll();
  const blob=new Blob([JSON.stringify({kind:"ou-pokemon-info-replays",version:1,saved:new Date().toISOString(),replays:reps})],{type:"application/json"});
  const a=document.createElement("a");a.href=URL.createObjectURL(blob);a.download=`adv-ou-replays-${reps.length}.json`;document.body.appendChild(a);a.click();
  setTimeout(()=>{URL.revokeObjectURL(a.href);a.remove();},2000);}
window.replaysRender=async function(){
  const box=document.getElementById("vrReplaysView");if(!box)return;
  $("vrTitle").textContent="Pokemon Info: Replays";
  const reps=(await dbAll()).sort((a,b)=>(b.uploadtime||0)-(a.uploadtime||0));
  $("vrSub").textContent=`${reps.length.toLocaleString()} replays in this browser's database`+(ENG.R?` · stats from ${ENG.R.games.toLocaleString()} games, counted ${ENG.R.when}`:"");
  box.innerHTML=`<div class="rp-grid">
   <div class="rp-card"><h3>Add replays by link</h3><p class="hint">Paste Showdown replay links or IDs, one per line (e.g. https://replay.pokemonshowdown.com/gen3ou-2250199581).</p>
     <textarea id="rpUrls" rows="5" placeholder="https://replay.pokemonshowdown.com/gen3ou-..."></textarea>
     <div class="btns"><button class="btn" id="rpAdd">Add these replays</button></div></div>
   <div class="rp-card"><h3>Add a player's ADV OU replays</h3><p class="hint">Uses Showdown's replay search: their public ADV OU replays, newest first.</p>
     <div class="row"><input type="text" id="rpUser" placeholder="Showdown name"><label>at most <input type="number" id="rpMax" value="100" min="1" max="2000" style="width:80px"></label></div>
     <div class="btns"><button class="btn" id="rpUserGo">Find and add</button></div></div>
   <div class="rp-card"><h3>Files</h3><p class="hint">Add saved replays (the .html from a replay's Download button, or .json), a database saved from here, or paste a battle log below.</p>
     <input type="file" id="rpFiles" multiple accept=".json,.html,.htm,.txt">
     <textarea id="rpPaste" rows="3" placeholder="...or paste a whole battle log (|player|p1|... lines)"></textarea>
     <div class="btns"><button class="btn alt" id="rpPasteGo">Add the pasted log</button><button class="btn alt" id="rpSave">Save the database (.json)</button>
     <button class="btn alt" id="rpRecount">Recount the stats</button><button class="btn alt" id="rpClear">Remove every replay</button></div></div></div>
   <p class="rp-status" id="rpStatus">${esc2(ENG.status)}</p>
   ${ENG.log.length?`<div class="rp-log">${ENG.log.map(l=>`<div>${esc2(l)}</div>`).join("")}</div>`:""}
   <div class="vr-wrap"><table class="vr"><thead><tr><th>Date</th><th>Players</th><th>Replay</th><th></th></tr></thead><tbody>
   ${reps.slice(0,300).map(r=>`<tr><td class="n">${r.uploadtime?new Date(r.uploadtime*1000).toLocaleDateString():""}</td><td>${esc2((r.players||[]).join(" vs "))}</td>
     <td>${/^gen\d/.test(r.id)?`<a href="https://replay.pokemonshowdown.com/${esc2(r.id)}" target="_blank" rel="noopener">${esc2(r.id)}</a>`:esc2(r.id)}</td>
     <td><button class="rp-x" data-id="${esc2(r.id)}" title="Remove this replay">✕</button></td></tr>`).join("")||`<tr><td class="vr-empty" colspan="4">No replays yet. Add some above: the Tournaments numbers, In battle, Pokemon Elo and Players all come from them.</td></tr>`}
   </tbody></table></div>${reps.length>300?`<p class="hint">Showing the newest 300.</p>`:""}
   <p class="hint">The replays are kept in this browser only (not on any server). Save the database to keep a copy or pass it to a friend, who adds the file here.
   Counting runs the same analysis as the PC app, in the browser: the first time it downloads the engine (about 15 MB). If adding by link fails, the browser
   or Showdown blocked the download: open the replay, press Download, and add that file.</p>`;
  $("rpAdd").onclick=()=>{const ids=$("rpUrls").value.split(/[\s,]+/).map(replayId).filter(Boolean);if(!ids.length){toast("No replay links found.");return;}addReplays([...new Set(ids)],"Downloading");};
  $("rpUserGo").onclick=async()=>{const u=$("rpUser").value.trim();if(!u)return;say(`Searching ${u}'s replays...`);
    try{const ids=await searchPlayer(u,+$("rpMax").value||100);if(!ids.length){say(`No public ADV OU replays found for ${u}.`);return;}addReplays(ids,`${u}'s replays`);}
    catch(e){say((e.message==="Failed to fetch"?"The browser blocked Showdown's replay search":e.message)+". Add links or files instead.");}};
  $("rpFiles").onchange=e=>readFiles([...e.target.files]);
  $("rpPasteGo").onclick=()=>{const r=fromPaste($("rpPaste").value);if(!r){toast("That does not look like a battle log.");return;}addReplays([r],"Adding the pasted log");};
  $("rpSave").onclick=saveDb;
  $("rpRecount").onclick=async()=>{if(ENG.busy)return;ENG.busy=true;try{await analyse();}catch(e){say("Stopped: "+e.message);}finally{ENG.busy=false;replaysRender();}};
  $("rpClear").onclick=async e=>{if(e.target.dataset.sure){await dbClear();ENG.log=[];await analyse();replaysRender();}else{e.target.dataset.sure="1";e.target.textContent="Click again to remove them all";}};
  box.querySelectorAll(".rp-x").forEach(b=>b.onclick=async()=>{await dbDel(b.dataset.id);replaysRender();clearTimeout(ENG.t);ENG.t=setTimeout(async()=>{if(!ENG.busy){ENG.busy=true;try{await analyse();}finally{ENG.busy=false;}}},1500);});
};
window.replaysInit=async function(){
  ENG.db=await idb();
  let R=null;try{R=await kvGet("results");}catch(e){}
  applyResults(R&&R.mons?R:null);};
})();
