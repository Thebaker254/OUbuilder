"""Every Smogon RS (Gen 3) dex set for OU, UU (UUBL Pokemon included) and RU, added to the Common Spreads library, and the Pokemon that
were new to the library given their jobs in the roles compendium.

Source: the Smogon strategy dex (www.smogon.com/dex/rs/pokemon/...), as mirrored in machine-readable form by pkmn/smogon
(https://pkmn.github.io/smogon/data/sets/gen3ou.json, gen3uu.json, gen3ru.json). The dex files UUBL Pokemon's analyses under OU or UU, so
these three formats cover OU, UUBL, UU and RU. (Chansey and Kadabra, both UUBL, have no Smogon RS sets.)

A Smogon set often lists options in one slot ("Shadow Ball / Substitute"); they are all kept, Smogon-style ("- Shadow Ball / Substitute",
"@ Leftovers / Salac Berry", "Adamant / Jolly Nature"), and the team builder picks the option that suits the team it is building
(setopts.py). Where nothing else is known the first option is used. EVs and abilities keep the first option. Each set is named after its Smogon name and tier, e.g. "Swords Dance + Baton Pass UU (Absol)".
The shipped copy is examples/smogon_rs_sets.txt; `python -m ou_builder smogon-sets` merges it into data/gen3ou_sets.txt (only sets that
are not there already: same Pokemon and same four moves) and `--download` refreshes it from the source first. fetch-sets re-adds them
after it downloads the Common Spreads again, so they are never lost.
"""
from __future__ import annotations

import json
import os
import re
from typing import Dict, List, Optional, Tuple

from .dex import effectiveness
from .ids import to_id
from .sets import PokemonSet, STATS, fix_hidden_power_ivs, parse_team

FORMATS = ("ou", "uu", "ru")
URL = "https://pkmn.github.io/smogon/data/sets/gen3{fmt}.json"
SHIPPED = os.path.join("examples", "smogon_rs_sets.txt")
HEADER = "=== Smogon RS dex sets (OU / UUBL / UU / RU), added by smogon-sets ==="
GEN3_OU = {"aerodactyl", "blissey", "celebi", "charizard", "claydol", "cloyster", "dugtrio", "flygon", "forretress", "gengar", "gyarados",
           "heracross", "jirachi", "jolteon", "magneton", "medicham", "metagross", "milotic", "moltres", "raikou", "salamence", "skarmory",
           "snorlax", "starmie", "suicune", "swampert", "tyranitar", "zapdos", "registeel", "breloom"}


def _first(x):
    return x[0] if isinstance(x, list) and x else x


def _clean_name(n: str) -> str:
    return re.sub(r"[()\[\]@]", "", n).strip()


def convert(data: Dict[str, dict], fmt: str, dex=None) -> List[PokemonSet]:
    """Smogon dex sets of one format -> PokemonSet list (first option of every slot)."""
    out = []
    for species, sets in sorted(data.items()):
        if dex is not None and not dex.has_species(species):
            continue
        name = dex.get_species(species)["name"] if dex is not None else species
        for set_name, s in sets.items():
            hp = lambda m: re.sub(r"^Hidden Power (\w+)$", r"Hidden Power [\1]", m)
            moves, move_opts = [], []
            for slot in s.get("moves", []):
                opts = [hp(m) for m in (slot if isinstance(slot, list) else [slot])]
                opts = [m for m in dict.fromkeys(opts) if m not in moves]       # an option another slot already took is dropped
                if opts:
                    moves.append(opts[0])
                    move_opts.append(opts)
            if not moves:
                continue
            items = [x for x in (s.get("item") if isinstance(s.get("item"), list) else [s.get("item")]) if x]
            natures = [x for x in (s.get("nature") if isinstance(s.get("nature"), list) else [s.get("nature")]) if x]
            evs = _first(s.get("evs")) or {}
            ivs = _first(s.get("ivs")) or {}
            ability = _first(s.get("ability")) or ""
            if not ability and dex is not None:
                ab = dex.get_species(species).get("abilities") or []
                ability = ab[0] if ab else ""
            ps = PokemonSet(species=name, nickname=f"{_clean_name(set_name)} {fmt.upper()}", item=_first(s.get("item")) or "",
                            ability=ability, nature=_first(s.get("nature")) or "Serious",
                            evs={k: int(evs.get(k, 0)) for k in STATS}, ivs={k: int(ivs.get(k, 31)) for k in STATS}, moves=moves,
                            move_options=move_opts if any(len(o) > 1 for o in move_opts) else [],
                            item_options=items if len(items) > 1 else [], nature_options=natures if len(natures) > 1 else [])
            if not ivs:
                fix_hidden_power_ivs(ps)
            out.append(ps)
    return out


def build_text(by_fmt: Dict[str, dict], dex=None) -> str:
    parts = []
    for fmt in FORMATS:
        if fmt in by_fmt:
            sets = convert(by_fmt[fmt], fmt, dex)
            parts.append(f"=== Smogon RS dex: {fmt.upper()} ({len(sets)} sets) ===\n\n" + "\n\n".join(s.to_options_text() for s in sets))
    return "\n\n".join(parts) + "\n"


def download(dex=None) -> str:
    from .stats import _download
    by = {}
    for fmt in FORMATS:
        by[fmt] = json.loads(_download(URL.format(fmt=fmt)).decode("utf-8"))
    return build_text(by, dex)


def _key(s: PokemonSet) -> Tuple[str, tuple]:
    return to_id(s.species), tuple(sorted(to_id(m) for m in s.moves))


def _read_sets(text: str) -> List[PokemonSet]:
    blocks = re.split(r"\n\s*\n", "\n".join(l for l in text.splitlines() if not l.strip().startswith("===")))
    out = []
    for b in blocks:
        if b.strip():
            try:
                out.extend(parse_team(b))
            except Exception:
                pass
    return [s for s in out if s.moves]


def merge(lib_path: str, smogon_text: str) -> Tuple[List[PokemonSet], List[str]]:
    """Append the Smogon sets that the library does not have yet (same Pokemon + same moves). Returns (added sets, species that had no
    set in the library before)."""
    old = open(lib_path, encoding="utf-8", errors="replace").read() if os.path.exists(lib_path) else ""
    if HEADER in old:                                    # our own section from an earlier run is written again (it may have changed)
        old = old.split(HEADER)[0].rstrip() + "\n"
    have = {_key(s) for s in _read_sets(old)}
    had_species = {k[0] for k in have}
    new = []
    for s in _read_sets(smogon_text):
        k = _key(s)
        if k in have:
            continue
        have.add(k)
        new.append(s)
    os.makedirs(os.path.dirname(lib_path) or ".", exist_ok=True)
    with open(lib_path, "w", encoding="utf-8") as f:
        f.write(old + (("\n" + HEADER + "\n\n" + "\n\n".join(s.to_options_text() for s in new) + "\n") if new else ""))
    new_species = sorted({to_id(s.species) for s in new} - had_species)
    return new, new_species


# ----------------------------------------------------------------------------- roles for the new Pokemon
PHYS_TYPES = {"Normal", "Fighting", "Flying", "Poison", "Ground", "Rock", "Bug", "Ghost", "Steel"}
SLEEP = {"spore", "sleeppowder", "hypnosis", "lovelykiss", "sing", "grasswhistle"}
PARA = {"thunderwave", "stunspore", "glare", "zapcannon"}
PINCH = {"salacberry", "liechiberry", "petayaberry", "ganlonberry", "apicotberry"}


def _cat(dex, m: str) -> str:
    try:
        mv = dex.get_move(m)
    except KeyError:
        return ""
    if mv.get("category") == "Status":
        return "status"
    t = mv.get("type", "")
    if to_id(m).startswith("hiddenpower"):
        t = (m.split("[")[-1].rstrip("]") if "[" in m else m.split()[-1]).strip().capitalize()
    return "phys" if t in PHYS_TYPES else "spec"


def roles_for(species: str, sets: List[PokemonSet], dex) -> Dict[str, str]:
    """{compendium role key: note} that the Pokemon's Smogon sets show it can do."""
    sp = dex.get_species(species)
    types = set(sp.get("types") or [])
    abilities = {to_id(a) for a in sp.get("abilities") or []}
    r: Dict[str, str] = {}
    for s in sets:
        all_moves = [m for opts in (s.move_options or [[m] for m in s.moves]) for m in opts]   # every option counts for a job
        mv = {to_id(m) for m in all_moves}
        cats = [_cat(dex, m) for m in s.moves]
        ph, spc = cats.count("phys"), cats.count("spec")
        ev = s.evs
        item, ab = to_id(s.item), to_id(s.ability)
        items = {to_id(x) for x in (s.item_options or [s.item])}
        if "spikes" in mv:
            r["Spikes / Spikers"] = ""
        if "rapidspin" in mv:
            r["Spikes / Spinners"] = ""
        if ph >= 2 and ev.get("atk", 0) >= 160:
            r["Teambuilding Core Pokemon / Physical attackers"] = ""
        if spc >= 2 and ev.get("spa", 0) >= 160:
            r["Teambuilding Core Pokemon / Special attackers"] = ""
        if ph >= 1 and spc >= 1 and ev.get("atk", 0) >= 60 and ev.get("spa", 0) >= 60:
            r["Teambuilding Core Pokemon / Mixed attackers"] = ""
        if "choiceband" in items:
            r["Teambuilding Core Pokemon / Choice Band"] = ""
        bulky = ev.get("hp", 0) >= 160
        if bulky and ev.get("def", 0) >= 160:
            r["Teambuilding Core Pokemon / Physical walls"] = ""
        if bulky and ev.get("spd", 0) >= 160:
            r["Teambuilding Core Pokemon / Special walls"] = ""
        if bulky and ev.get("def", 0) >= 60 and ev.get("spd", 0) >= 60:
            r["Teambuilding Core Pokemon / Mixed walls"] = ""
        if "Water" in types and bulky and (ev.get("def", 0) + ev.get("spd", 0)) >= 160:
            r["Teambuilding Core Pokemon / Bulky Water"] = ""
        if "rest" in mv:
            r["Teambuilding Core Pokemon / Common Rest Users"] = ""
        for m, key in (("swordsdance", "Setup Sweepers / Swords Dance"), ("dragondance", "Setup Sweepers / Dragon Dance"),
                       ("calmmind", "Setup Sweepers / Calm Mind"), ("agility", "Setup Sweepers / Agility"),
                       ("batonpass", "Baton Pass / Baton Passers"), ("willowisp", "Status / Will-o-Wisp"), ("toxic", "Status / Toxic"),
                       ("wish", "Supporters / Wish"), ("taunt", "Supporters / Taunt Users"), ("leechseed", "Supporters / Leech Seed"),
                       ("endeavor", "Supporters / Endeavor")):
            if m in mv:
                r[key] = ""
        if "curse" in mv and "Ghost" not in types:
            r["Setup Sweepers / Curse"] = ""
        if items & PINCH:
            r["Setup Sweepers / Berry sweeper"] = next(x for x in (s.item_options or [s.item]) if to_id(x) in PINCH).lower()
        if (ab == "swiftswim" or "swiftswim" in abilities) and ("raindance" in mv or "Water" in types):
            r["Setup Sweepers / Rain Sweeper"] = ""
        if mv & PARA:
            r["Status / Thunder Wave/Paralysis"] = next(m for m in all_moves if to_id(m) in PARA).lower()
        if mv & SLEEP:
            r["Status / Sleep"] = next(m for m in all_moves if to_id(m) in SLEEP).lower()
        if mv & {"healbell", "aromatherapy"}:
            r["Supporters / Heal bell/Aromatherapy"] = ""
        phz = [m for m in all_moves if to_id(m) in ("roar", "whirlwind", "haze", "perishsong")]
        if phz:
            r["Supporters / Phazers"] = phz[0].lower()
        rem = [m for m in all_moves if to_id(m) in ("knockoff", "thief", "covet", "trick")]
        if rem:
            r["Supporters / Item Removal"] = rem[0].lower()
        scr = [m for m in all_moves if to_id(m) in ("reflect", "lightscreen")]
        if scr:
            r["Supporters / Defensive Support"] = scr[0].lower()
        wth = [m for m in all_moves if to_id(m) in ("raindance", "sunnyday", "sandstorm", "hail")]
        if wth:
            r["Supporters / Weather"] = wth[0].lower()
        trap = [m for m in all_moves if to_id(m) in ("meanlook", "spiderweb", "block", "pursuit")]
        if trap:
            r["Supporters / Trappers"] = trap[0].lower()
        if mv & {"explosion", "selfdestruct"}:
            r["Supporters / Explosion/Self-Destruct"] = ""
    if "Ghost" in types:
        r["Spikes / Spin-blockers"] = "ghost typing"
    if effectiveness("Rock", list(types)) < 1:
        r["Teambuilding Core Pokemon / Rock Resists"] = ""
    for a, note in (("drizzle", "drizzle"), ("drought", "drought"), ("sandstream", "sand stream")):
        if a in abilities:
            r["Supporters / Weather"] = note
    for a in ("arenatrap", "shadowtag", "magnetpull"):
        if a in abilities:
            r["Supporters / Trappers"] = a
    # status absorbers
    if "Fire" in types or "flashfire" in abilities or "naturalcure" in abilities or "guts" in abilities:
        r["Status Absorbers / Will-O-Wisp"] = "fire typing" if "Fire" in types else next(a for a in ("flashfire", "naturalcure", "guts") if a in abilities)
    if "Ground" in types or "naturalcure" in abilities or "limber" in abilities:
        r["Status Absorbers / Thunder Wave"] = "ground typing" if "Ground" in types else next(a for a in ("naturalcure", "limber") if a in abilities)
    if types & {"Poison", "Steel"} or abilities & {"immunity", "naturalcure", "guts"}:
        r["Status Absorbers / Toxic"] = (next(t for t in ("Poison", "Steel") if t in types).lower() + " typing") if types & {"Poison", "Steel"} \
            else next(a for a in ("immunity", "naturalcure", "guts") if a in abilities)
    if any("refresh" in {to_id(m) for opts in (s.move_options or [[m] for m in s.moves]) for m in opts} for s in sets):
        for k in ("Status Absorbers / Will-O-Wisp", "Status Absorbers / Thunder Wave", "Status Absorbers / Toxic"):
            r.setdefault(k, "refresh")
    return r


def add_to_compendium(path: str, new_species: List[str], sets_by_species: Dict[str, List[PokemonSet]], dex) -> Dict[str, List[str]]:
    """Add each new Pokemon to every compendium role its sets show (OU-tier Pokemon on the [OU] line, the rest on [Non-OU]; a role with no
    [Non-OU] line gets one). Pokemon already listed for a role are left alone. Returns {species: [role keys added]}. A copy of the file
    as it was is kept next to it (..._before_smogon_sets.txt) the first time."""
    from .roles import parse_compendium
    with open(path, encoding="utf-8", newline="") as fh:
        raw = fh.read()
    eol = "\r\n" if "\r\n" in raw else "\n"
    text = raw.replace("\r\n", "\n")
    roles = parse_compendium(text)
    lines = text.split("\n")
    added: Dict[str, List[str]] = {}
    # where each role's [OU] / [Non-OU] lines are
    loc: Dict[str, Dict[str, int]] = {}
    category, role = "", ""
    clean = [l.replace("​", "").rstrip() for l in lines]
    for i, line in enumerate(clean):
        s = line.strip()
        if not s:
            continue
        if s.startswith("[OU]") or s.startswith("[Non-OU]"):
            key = f"{category} / {role}" if category and role else (role or category)
            loc.setdefault(key, {})["OU" if s.startswith("[OU]") else "Non-OU"] = i
            continue
        if s.endswith(":") and not re.search(r":[A-Za-z0-9_/\-]+:", s):
            nxt = next((l.strip() for l in clean[i + 1:] if l.strip()), "")
            if nxt.startswith("[OU]") or nxt.startswith("[Non-OU]"):
                role = s[:-1].strip()
            else:
                category, role = s[:-1].strip(), ""
    extra_lines: Dict[int, Dict[str, str]] = {}     # insert after line index -> {tier: new line}
    for sid in new_species:
        if not dex.has_species(sid):
            continue
        name = dex.get_species(sid)["name"]
        tier = "OU" if sid in GEN3_OU else "Non-OU"
        for key, note in roles_for(name, sets_by_species.get(sid, []), dex).items():
            if key not in loc:
                continue
            if any(to_id(e.species) == sid for e in roles.members(key)):
                continue
            token = f":{sid}:" + (f"({note})" if note else "")
            if tier in loc[key]:
                i = loc[key][tier]
                lines[i] = lines[i].rstrip() + token
            else:                                        # no line for this tier yet: a new one goes right after the role's other line
                i = loc[key].get("OU", loc[key].get("Non-OU"))
                extra_lines.setdefault(i, {}).setdefault(tier, f"[{tier}] ")
                extra_lines[i][tier] += token
            added.setdefault(name, []).append(key.split(" / ")[-1])
    # place the new lines
    out = []
    for i, l in enumerate(lines):
        out.append(l)
        if i in extra_lines:
            out.extend(extra_lines[i].values())
    if added:
        backup = os.path.splitext(path)[0] + "_before_smogon_sets.txt"
        if not os.path.exists(backup):
            with open(backup, "w", encoding="utf-8", newline="") as fh:
                fh.write(raw)
        with open(path, "w", encoding="utf-8", newline="") as fh:
            fh.write(eol.join(out))
    return added


def run(lib_path: str, compendium_path: Optional[str], dex, download_first: bool = False, progress=print) -> Tuple[int, Dict[str, List[str]]]:
    if download_first:
        progress("Downloading the Smogon RS dex sets (OU, UU, RU)...")
        text = download(dex)
        os.makedirs(os.path.dirname(SHIPPED), exist_ok=True)
        open(SHIPPED, "w", encoding="utf-8").write(text)
    if not os.path.exists(SHIPPED):
        raise SystemExit(f"{SHIPPED} not found; run with --download.")
    text = open(SHIPPED, encoding="utf-8").read()
    new, new_species = merge(lib_path, text)
    progress(f"{len(new)} Smogon sets are in {lib_path} (not counting ones the file already had; {len(new_species)} Pokemon only Smogon has sets for).")
    added = {}
    if compendium_path and os.path.exists(compendium_path) and new_species:
        by: Dict[str, List[PokemonSet]] = {}
        for s in _read_sets(text):
            by.setdefault(to_id(s.species), []).append(s)
        added = add_to_compendium(compendium_path, new_species, by, dex)
        progress(f"Roles compendium ({compendium_path}): {len(added)} new Pokemon given roles.")
        for sp, keys in sorted(added.items()):
            progress(f"  {sp}: {', '.join(keys)}")
    return len(new), added
