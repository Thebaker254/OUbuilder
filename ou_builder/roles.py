"""Role table from the ADV OU Teambuilding Compendium: which Pokemon do which job.

The compendium .txt is parsed at run time (examples/ADV_OU_TEAMBUILDING_COMPENDIUM.txt or data/compendium.txt), so
updating the table is just replacing that file. It is a LIST of who can do a job, not a ranking; the ranking of
candidates comes from the damage calculations (suggest_for_role)."""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import Dict, List, Optional

from .ids import to_id

DEFAULT_PATHS = [os.path.join("data", "compendium.txt"),
                 os.path.join("examples", "ADV_OU_TEAMBUILDING_COMPENDIUM.txt")]
TOKEN = re.compile(r":([A-Za-z0-9_/\-]+):")


@dataclass
class RoleEntry:
    species: str          # display-ish name from the emoji code (matched against the dex by id)
    tier: str             # "OU" | "Non-OU"
    note: str = ""        # e.g. "natural cure", "sunny day", "body slam"
    situational: bool = False   # marked with * in the compendium


class Roles:
    def __init__(self):
        self.table: Dict[str, Dict[str, List[RoleEntry]]] = {}    # "Category / Role" -> {"OU": [...], "Non-OU": [...]}

    def keys(self) -> List[str]:
        return list(self.table)

    def members(self, key: str, include_non_ou: bool = True) -> List[RoleEntry]:
        d = self.table.get(key, {})
        return list(d.get("OU", [])) + (list(d.get("Non-OU", [])) if include_non_ou else [])

    def roles_of(self, species: str) -> List[tuple]:
        """[(role key, RoleEntry), ...] for one species."""
        sid = to_id(species)
        return [(k, e) for k, d in self.table.items() for tier in d.values() for e in tier if to_id(e.species) == sid]

    def role_index(self) -> tuple:
        """(species id -> set of role ids, role id -> readable label). A role id is the short role name in lower
        case without spaces ('rockresists'); if two categories share a short name it becomes 'category.short'
        ('statusabsorbers.toxic'). Used by the playbook as role=<id>."""
        if getattr(self, "_idx", None) is not None:
            return self._idx
        short = lambda k: k.split(" / ")[-1]
        counts = {}
        for k in self.table:
            counts[to_id(short(k))] = counts.get(to_id(short(k)), 0) + 1
        by_species, labels = {}, {}
        for k, d in self.table.items():
            rid = to_id(short(k)) if counts[to_id(short(k))] == 1 else f"{to_id(k.split(' / ')[0])}.{to_id(short(k))}"
            labels[rid] = k
            for tier in d.values():
                for e in tier:
                    by_species.setdefault(to_id(e.species), set()).add(rid)
        self._idx = (by_species, labels)
        return self._idx

    def role_ids(self, species: str) -> set:
        return self.role_index()[0].get(to_id(species), set())

    def find_key(self, text: str) -> Optional[str]:
        """Loose lookup: 'rock resists' -> 'Teambuilding Core Pokemon / Rock Resists'."""
        t = to_id(text)
        exact = [k for k in self.table if to_id(k) == t or to_id(k.split(" / ")[-1]) == t]
        if exact:
            return exact[0]
        part = [k for k in self.table if t in to_id(k)]
        return part[0] if len(part) == 1 else None


def parse_compendium(text: str) -> Roles:
    roles = Roles()
    lines = [l.replace("​", "").rstrip() for l in text.splitlines()]
    category, role = "", ""
    for i, line in enumerate(lines):
        s = line.strip()
        if not s:
            continue
        if s.startswith("[OU]") or s.startswith("[Non-OU]"):
            tier = "OU" if s.startswith("[OU]") else "Non-OU"
            body = s.split("]", 1)[1]
            key = f"{category} / {role}" if category and role else (role or category)
            roles.table.setdefault(key, {"OU": [], "Non-OU": []})[tier].extend(_entries(body, tier))
            continue
        if s.endswith(":") and not TOKEN.search(s):
            nxt = next((l.strip() for l in lines[i + 1:] if l.strip()), "")
            if nxt.startswith("[OU]") or nxt.startswith("[Non-OU]"):
                role = s[:-1].strip()
            else:
                category, role = s[:-1].strip(), ""
    return roles


def _entries(body: str, tier: str) -> List[RoleEntry]:
    out = []
    toks = list(TOKEN.finditer(body))
    for n, m in enumerate(toks):
        end = toks[n + 1].start() if n + 1 < len(toks) else len(body)
        gap = body[m.end():end]
        star = "*" in gap[:3] or (n == 0 and "*" in body[:m.start()][-1:])
        note = re.sub(r"[()*:]", " ", gap).strip()
        note = re.sub(r"\s+", " ", note)
        name = m.group(1).split("/")[-1]
        out.append(RoleEntry(name.capitalize(), tier, note, star))
    return out


def load_roles(path: Optional[str] = None) -> Optional[Roles]:
    for p in ([path] if path else DEFAULT_PATHS):
        if p and os.path.exists(p):
            r = parse_compendium(open(p, encoding="utf-8").read())
            r.source = p
            return r
    return None


# ----------------------------------------------------------------------------- team checks

# role key (substring match on the table key) -> (level when nobody on the team does it, advice)
REQUIRED = [
    ("Status Absorbers / Will-O-Wisp", "warn", "Nothing on the team shrugs off Will-O-Wisp"),
    ("Status Absorbers / Thunder Wave", "warn", "Nothing on the team shrugs off Thunder Wave"),
    ("Status Absorbers / Toxic", "warn", "Nothing on the team shrugs off Toxic"),
    ("Physical walls", "info", "No dedicated physical wall"),
    ("Special walls", "info", "No dedicated special wall"),
    ("Phazers", "info", "No phazer (Roar/Whirlwind/Haze)"),
    ("Spin-blockers", "info", "No spin-blocker (Ghost) to stop the opposing spinner"),
]


def team_roles(species_list: List[str], roles: Roles) -> Dict[str, List[str]]:
    """{role key: [team species that appear in that role]}"""
    out = {}
    ids = {to_id(s): s for s in species_list}
    for key, d in roles.table.items():
        hit = [ids[to_id(e.species)] for tier in d.values() for e in tier if to_id(e.species) in ids]
        out[key] = sorted(set(hit))
    return out


def missing_roles(species_list: List[str], roles: Roles) -> List[tuple]:
    """[(role key, level, message)] for the required roles nobody on the team fills."""
    cover = team_roles(species_list, roles)
    out = []
    for frag, level, msg in REQUIRED:
        key = next((k for k in roles.table if k.lower() == frag.lower()), None) or \
            next((k for k in roles.table if frag.lower() in k.lower()), None)
        if key and not cover.get(key):
            out.append((key, level, msg))
    return out


def role_summary(species: str, roles: Roles) -> str:
    """'Jirachi: Physical walls, Special walls, Rock Resists, Wish ...' (short role names)."""
    items = []
    for key, e in roles.roles_of(species):
        short = key.split(" / ")[-1] if " / " in key else key
        cat = key.split(" / ")[0]
        label = short if cat in ("Teambuilding Core Pokemon", "Supporters") else f"{short} ({cat})"
        if e.note:
            label += f" [{e.note}]"
        items.append(label)
    return ", ".join(items)


def candidates_for(key: str, roles: Roles, dex, exclude=()) -> List[RoleEntry]:
    ex = {to_id(x) for x in exclude}
    seen, out = set(), []
    for e in roles.members(key):
        sid = to_id(e.species)
        if sid in ex or sid in seen or not dex.has_species(e.species):
            continue
        seen.add(sid)
        out.append(e)
    return out
