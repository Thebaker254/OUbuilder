"""Team dump: a big text file of Showdown team exports ("=== [gen3ou] Team name" headers) to pick teams from.

Used by evolve: between rounds a few teams from the dump are added to the pool. The dump itself is never changed;
which teams were already used is remembered in <out_dir>/dump_used.json so each round brings in new ones."""
from __future__ import annotations

import hashlib
import json
import os
import re
from typing import Dict, List, Optional, Tuple

from .ids import to_id
from .sets import format_team, parse_team

HEADER = re.compile(r"^===\s*(?:\[([^\]]*)\]\s*)?(.*?)\s*(?:===)?\s*$")
DEFAULT_PATHS = (os.path.join("data", "teamdump.txt"), os.path.join("examples", "teamdump.txt"))


def find_dump(root: str = ".", path: Optional[str] = None) -> Optional[str]:
    """The dump file to use: the given path, else data/teamdump.txt (your own), else examples/teamdump.txt."""
    cands = [path] if path else [os.path.join(root, p) for p in DEFAULT_PATHS]
    for c in cands:
        if c and os.path.isfile(c):
            return c
    return None


SAMPLE_DIRS = (os.path.join("data", "SampleTeams"), "SampleTeams")
SAMPLE_AUTHOR = "Samples"


def find_samples(root: str = ".") -> Optional[str]:
    """The folder of single-team .txt files (data\\SampleTeams, else SampleTeams), if it exists."""
    for d in SAMPLE_DIRS:
        p = os.path.join(root, d)
        if os.path.isdir(p):
            return p
    return None


def load_samples(folder: str, known: Optional[set] = None) -> List[Tuple[str, str]]:
    """[(title, cleaned team text)] for each complete 6-Pokemon .txt in `folder`; titles get 'by @SampleTeams' so the folder is
    drawn as one more author. Teams whose six Pokemon and moves are already in `known` (signatures) are left out."""
    import glob
    out, seen = [], set(known or ())
    for f in sorted(glob.glob(os.path.join(folder, "*.txt"))):
        try:
            mons = [s for s in parse_team(open(f, encoding="utf-8", errors="replace").read()) if s.species and s.moves]
        except Exception:
            continue
        if len(mons) != 6:
            continue
        txt = format_team(mons)
        sig = _sig(txt)
        if sig in seen:
            continue
        seen.add(sig)
        out.append((with_sources(f"{os.path.splitext(os.path.basename(f))[0]} by @{SAMPLE_AUTHOR}", [SAMPLE_AUTHOR]), txt))
    return out


def split_dump(text: str, battle_format: str = "gen3ou", any_format: bool = False) -> List[Tuple[str, str]]:
    """[(team name, cleaned team text)] for every complete 6-Pokemon team in the dump whose header format matches.
    Leftover junk before the first Pokemon (such as an 'Ability: No Ability' line) is dropped.
    `any_format` ignores the format tag (the Samples file has a couple of teams mislabelled [gen9])."""
    out, seen = [], set()
    for chunk in re.split(r"(?m)^(?==== )", text):
        if not chunk.strip():
            continue
        first, _, body = chunk.partition("\n")
        m = HEADER.match(first.strip())
        if not m:
            continue
        fmt, name = (m.group(1) or "").strip().lower(), m.group(2).strip()
        if fmt and fmt != battle_format and not any_format:
            continue
        try:
            mons = [s for s in parse_team(body) if s.species and not re.match(r"(?i)^(ability|ivs?|evs?|level)\s*:", s.species)
                    and s.moves]
        except Exception:
            continue
        if len(mons) != 6:
            continue
        txt = format_team(mons)
        key = tuple(sorted(to_id(s.species) for s in mons))
        sig = (key, tuple(sorted(tuple(sorted(to_id(x) for x in s.moves)) for s in mons)))
        if sig in seen:
            continue
        seen.add(sig)
        out.append((name or "team", txt))
    return out


def team_hash(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:12]


def _used_path(out_dir: str) -> str:
    return os.path.join(out_dir, "dump_used.json")


def load_used(out_dir: str) -> set:
    try:
        return set(json.load(open(_used_path(out_dir), encoding="utf-8")))
    except (OSError, ValueError):
        return set()


def save_used(out_dir: str, used: set):
    os.makedirs(out_dir, exist_ok=True)
    json.dump(sorted(used), open(_used_path(out_dir), "w", encoding="utf-8"))


SRC_TAG = re.compile(r"\s*\{src:\s*([^}]*)\}\s*$")
_CREDIT = re.compile(r"\bby\s+@?(.+?)(?=\s*(?:$|[()\[\]]|[\u2013\u2014]|\bedited\b|\binspired\b|\bbased\b|\bby\b|\bvs\b))", re.I)


def split_title(name: str) -> Tuple[str, List[str]]:
    """('clean title', [dump files it came from]); build_dump adds the '{src: a, b}' tag at the end of every title."""
    m = SRC_TAG.search(name)
    if not m:
        return name.strip(), []
    return name[:m.start()].strip(), [x.strip() for x in m.group(1).split(",") if x.strip()]


def with_sources(title: str, sources) -> str:
    return f"{title} {{src: {', '.join(sources)}}}" if sources else title


def author_of(name: str) -> str:
    """The author in a dump title ('... by @mayo' -> 'mayo'); '' when the title has none."""
    m = re.search(r"by @(.+?)\s*$", split_title(name)[0], re.I)
    return m.group(1).strip().lower() if m else ""


def source_of(name: str) -> str:
    """The dump a team belongs to (for the fair author draw): its first source file, else the 'by @author' in the title."""
    srcs = split_title(name)[1]
    return to_id(srcs[0]) if srcs else to_id(author_of(name))


def credited(name: str, known) -> set:
    """Known authors credited in the title with 'by NAME' / 'by @NAME' ('... by M Dragon' -> {'mdragon'}); `known` is a set of
    author ids (to_id form). Only authors in `known` count."""
    out = set()
    for m in _CREDIT.finditer(split_title(name)[0]):
        i = to_id(m.group(1))
        if i in known:
            out.add(i)
    return out


def owners_of(name: str, known) -> set:
    """Every known author who may play this team: the dump(s) it came from plus anyone credited as its creator in the title."""
    srcs = {to_id(x) for x in split_title(name)[1]} or {source_of(name)}
    return {x for x in srcs if x in known} | credited(name, known)


def load_all(root: str = ".", dump_path: Optional[str] = None) -> List[Tuple[str, str]]:
    """Every team of the dump plus the SampleTeams folder (the way evolve reads them)."""
    path, folder = find_dump(root, dump_path), find_samples(root)
    teams = split_dump(open(path, encoding="utf-8", errors="replace").read()) if path else []
    if folder:
        teams += load_samples(folder, {_sig(t) for _, t in teams})
    return teams


def roster_for(author: str, teams: List[Tuple[str, str]], known) -> List[Tuple[str, str]]:
    """[(clean title, text)] of the teams `author` may play (see owners_of)."""
    aid = to_id(author)
    return [(split_title(n)[0], t) for n, t in teams if aid in owners_of(n, known)]


def pick_from_dump(teams: List[Tuple[str, str]], n: int, pool_species: Dict[str, int], used: set, seen_keys: set,
                   key_fn, rng, validate=None, dex=None, progress=print) -> List[Tuple[str, str, int]]:
    """Choose up to n (name, text, new_species_count) teams.

    Every pick first chooses an AUTHOR at random (all authors equally likely, so a 2-team author is as likely to be drawn from as a
    48-team one), then a team of that author: the one bringing the most Pokemon that no pool team has, ties random. Teams already
    used or already in the pool are skipped, as are teams the game data cannot make sense of or that fail the legality check.
    Authors with nothing left are dropped from the draw."""
    by_author: Dict[str, list] = {}
    for name, txt in teams:
        h = team_hash(txt)
        if h in used or key_fn(txt) in seen_keys:
            continue
        mons = parse_team(txt)
        new = sum(1 for s in mons if to_id(s.species) not in pool_species)
        by_author.setdefault(source_of(name), []).append((new, rng.random(), split_title(name)[0], txt, h))
    for lst in by_author.values():
        lst.sort(key=lambda c: (-c[0], c[1]))
    picked = []
    while len(picked) < n and by_author:
        au = rng.choice(sorted(by_author))
        lst = by_author[au]
        new, _r, name, txt, h = lst.pop(0)
        if not lst:
            del by_author[au]
        if dex is not None:
            try:
                if not all(dex.has_species(s.species) for s in parse_team(txt)):
                    used.add(h)
                    continue
            except Exception:
                pass
        if validate is not None:
            ok, why = validate(txt)
            if ok is False:
                used.add(h)                                  # never offer a team the server rejects again
                progress(f"    dump team '{name}' is not legal here, skipped.")
                continue
        used.add(h)
        picked.append((name, txt, new))
    return picked


def _safe_name(name: str, limit: int = 110) -> str:
    s = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "-", name).strip(" .-")
    s = re.sub(r"\s+", " ", s)
    return (s[:limit].rstrip(" .-") or "team")


def _sig(txt: str):
    mons = parse_team(txt)
    return (tuple(sorted(to_id(s.species) for s in mons)),
            tuple(sorted(tuple(sorted(to_id(x) for x in s.moves)) for s in mons)))


def build_dump(dump_files: List[str], samples_dir: Optional[str], out_path: str, battle_format: str = "gen3ou") -> Dict[str, int]:
    """Rebuild the team dump from a folder of per-author dump files.

    Every complete team is cleaned (nicknames, Shiny and gender flags removed) and duplicates across ALL the files are merged
    (same six Pokemon with the same moves: one team that remembers every file it appeared in). Each title ends with a '{src: file}' tag so the team always knows which dump it came from (a
    'misc authors' file holds teams by many people, but they all belong to that file). The result is written as `out_path`
    (one big dump file) and, if `samples_dir` is given, one `<team title>.txt` per team there.
    The Samples file is read whatever format its headers claim (a couple say gen9).
    Returns {"files", "headers", "found", "kept", "duplicates", "skipped"}. `skipped` counts entries that were not a
    complete, legal-looking 6-Pokemon team of this format or that repeated an earlier team in the same file."""
    kept, found, names, raw = {}, 0, set(), 0                  # sig -> [title, text, [sources]]
    folders = set()
    for f in dump_files:
        author = re.sub(r"^[0-9a-f]{8}-", "", os.path.splitext(os.path.basename(f))[0])        # upload prefixes like 48fd1829-mayo
        folders.add(to_id(author)); folders.add(to_id(author + "teamdump"))
    folders |= {"sampleteams", "miscauthors", "teamdump"}
    for f in dump_files:
        author = os.path.splitext(os.path.basename(f))[0]
        author = re.sub(r"^[0-9a-f]{8}-", "", author)
        text = open(f, encoding="utf-8", errors="replace").read()
        raw += len(re.findall(r"(?m)^=== ", text))
        for name, txt in split_dump(text, battle_format, any_format=to_id(author) in ("samples", "sampleteams")):
            found += 1
            m = re.match(r"^([^/]{1,40})/(.+)$", name)                # 'misc authors/Team' -> 'Team' (a folder name in front of the title)
            if m and to_id(m.group(1)) in folders:
                name = m.group(2)
            name = name.strip()
            sig = _sig(txt)
            if sig in kept:
                if author not in kept[sig][2]:
                    kept[sig][2].append(author)
                continue
            base, k = _safe_name(name), 1
            title = base
            while title.lower() in names:
                k += 1
                title = f"{base} ({k})"
            names.add(title.lower())
            kept[sig] = [title, txt, [author]]
    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    with open(out_path, "w", encoding="utf-8", newline="\n") as fh:
        for title, txt, srcs in kept.values():
            fh.write(f"=== [{battle_format}] {with_sources(title, srcs)} ===\n\n{txt.strip()}\n\n")
    if samples_dir:
        os.makedirs(samples_dir, exist_ok=True)
        for title, txt, _s in kept.values():
            with open(os.path.join(samples_dir, title + ".txt"), "w", encoding="utf-8", newline="\n") as fh:
                fh.write(txt.strip() + "\n")
    return {"files": len(dump_files), "found": found, "kept": len(kept), "duplicates": found - len(kept), "headers": raw,
            "skipped": raw - found}
