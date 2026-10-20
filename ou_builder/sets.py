"""Parse / format Pokemon Showdown team-export text. Works for any set."""
from __future__ import annotations

import dataclasses

import re
from dataclasses import dataclass, field
from typing import Optional

from .ids import to_id

STATS = ["hp", "atk", "def", "spa", "spd", "spe"]
STAT_LABELS = {"hp": "HP", "atk": "Atk", "def": "Def", "spa": "SpA", "spd": "SpD", "spe": "Spe"}
_LABEL_TO_KEY = {v.lower(): k for k, v in STAT_LABELS.items()}
_LABEL_TO_KEY.update({"satk": "spa", "sdef": "spd", "spc": "spa"})

# Gen 3 Hidden Power: type comes from the parity of each IV.
HP_TYPES = ["Fighting", "Flying", "Poison", "Ground", "Rock", "Bug", "Ghost", "Steel",
            "Fire", "Water", "Grass", "Electric", "Psychic", "Ice", "Dragon", "Dark"]


def hp_type_from_ivs(ivs: dict) -> str:
    a, b, c = ivs["hp"] % 2, ivs["atk"] % 2, ivs["def"] % 2
    d, e, f = ivs["spe"] % 2, ivs["spa"] % 2, ivs["spd"] % 2
    return HP_TYPES[((a + 2 * b + 4 * c + 8 * d + 16 * e + 32 * f) * 15) // 63]


def hp_ivs_for(hp_type: str) -> dict:
    """IVs of 30/31 only (max-power 70 BP) that give the requested Hidden Power type."""
    want = hp_type.capitalize()
    best = None
    for mask in range(64):
        ivs = {s: (31 if (mask >> i) & 1 else 30) for i, s in enumerate(STATS)}
        if hp_type_from_ivs(ivs) != want:
            continue
        lowered = sum(1 for v in ivs.values() if v == 30)
        if best is None or lowered < best[0]:
            best = (lowered, ivs)
    if best is None:
        raise ValueError(f"No Hidden Power IV spread for {hp_type!r}")
    return best[1]


@dataclass
class PokemonSet:
    species: str
    nickname: Optional[str] = None
    item: str = ""
    ability: str = ""
    level: int = 100
    nature: str = "Serious"
    gender: str = ""
    evs: dict = field(default_factory=lambda: {s: 0 for s in STATS})
    ivs: dict = field(default_factory=lambda: {s: 31 for s in STATS})
    moves: list = field(default_factory=list)
    # Library sets from the Smogon dex can list options ("- Shadow Ball / Substitute", "@ Leftovers / Salac Berry", "Adamant / Jolly Nature").
    # moves / item / nature hold the FIRST option (so the set is always a complete, legal set); these keep every option, and the team
    # builder picks the best one for the team it is building (setopts.py). Empty = no options.
    move_options: list = field(default_factory=list)     # one list per move slot (the slot's options, first = moves[i])
    item_options: list = field(default_factory=list)
    nature_options: list = field(default_factory=list)

    @property
    def has_options(self) -> bool:
        return any(len(o) > 1 for o in self.move_options) or len(self.item_options) > 1 or len(self.nature_options) > 1

    def to_options_text(self) -> str:
        """Like to_text, but with every option written out Smogon-style (for the set library)."""
        lines = self.to_text().splitlines()
        if len(self.item_options) > 1 and " @ " in lines[0]:
            lines[0] = lines[0].split(" @ ")[0] + " @ " + " / ".join(self.item_options)
        if len(self.nature_options) > 1:
            lines = [(" / ".join(self.nature_options) + " Nature") if l == f"{self.nature} Nature" else l for l in lines]
        if self.move_options:
            k = 0
            for j, l in enumerate(lines):
                if l.startswith("- ") and k < len(self.move_options):
                    opts = self.move_options[k]
                    if len(opts) > 1:
                        lines[j] = "- " + " / ".join(opts)
                    k += 1
        return "\n".join(lines)

    @property
    def species_id(self) -> str:
        return to_id(self.species)

    def to_text(self) -> str:
        head = f"{self.nickname} ({self.species})" if self.nickname else self.species
        if self.gender:
            head += f" ({self.gender})"
        if self.item:
            head += f" @ {self.item}"
        lines = [head]
        if self.ability:
            lines.append(f"Ability: {self.ability}")
        if self.level != 100:
            lines.append(f"Level: {self.level}")
        evs = [f"{v} {STAT_LABELS[k]}" for k, v in self.evs.items() if v]
        if evs:
            lines.append("EVs: " + " / ".join(evs))
        if self.nature:
            lines.append(f"{self.nature} Nature")
        ivs = [f"{v} {STAT_LABELS[k]}" for k, v in self.ivs.items() if v != 31]
        if ivs:
            lines.append("IVs: " + " / ".join(ivs))
        lines += [f"- {m}" for m in self.moves]
        return "\n".join(lines)

    def hidden_power_warning(self) -> Optional[str]:
        for m in self.moves:
            mid = to_id(m)
            if mid.startswith("hiddenpower") and len(mid) > 11:
                want = mid[11:].capitalize()
                have = hp_type_from_ivs(self.ivs)
                if want != have:
                    return (f"{self.species}: Hidden Power {want} needs different IVs "
                            f"(current IVs give {have}).")
        return None


def _parse_header(line: str):
    item = ""
    if " @ " in line:
        line, item = line.split(" @ ", 1)
    line = line.strip()
    gender = ""
    m = re.search(r"\s\((M|F)\)$", line)
    if m:
        gender = m.group(1)
        line = line[: m.start()].strip()
    nickname = None
    species = line
    m = re.match(r"^(.*)\s\(([^()]+)\)$", line)
    if m:
        nickname, species = m.group(1).strip(), m.group(2).strip()
    return nickname, species, gender, item.strip()


def _parse_stat_line(rest: str) -> dict:
    out = {}
    for amt, label in re.findall(r"(\d+)\s*([A-Za-z]+)", rest):
        key = _LABEL_TO_KEY.get(label.lower())
        if key:
            out[key] = int(amt)
    return out


def parse_set(text: str) -> PokemonSet:
    lines = [l.strip() for l in text.strip().splitlines() if l.strip()]
    lines = [l for l in lines if not l.startswith("===")]
    if not lines:
        raise ValueError("Empty set")
    nick, species, gender, item = _parse_header(lines[0])
    items = [x.strip() for x in item.split(" / ")] if " / " in item else []
    s = PokemonSet(species=species, nickname=nick, gender=gender, item=items[0] if items else item, item_options=items)
    for line in lines[1:]:
        low = line.lower()
        if line.startswith("-"):
            opts = [re.sub(r"[\[\]]", "", x).strip() for x in line.lstrip("-").strip().split(" / ")]
            s.moves.append(opts[0])
            s.move_options.append(opts)
        elif low.startswith("ability:"):
            s.ability = line.split(":", 1)[1].strip()
        elif low.startswith("level:"):
            s.level = int(line.split(":", 1)[1].strip())
        elif low.startswith("evs:"):
            s.evs.update(_parse_stat_line(line.split(":", 1)[1]))
        elif low.startswith("ivs:"):
            s.ivs.update(_parse_stat_line(line.split(":", 1)[1]))
        elif low.endswith(" nature"):
            nats = [x.strip().capitalize() for x in line[: -len(" nature")].split(" / ")]
            s.nature = nats[0]
            if len(nats) > 1:
                s.nature_options = nats
    if not any(len(o) > 1 for o in s.move_options):
        s.move_options = []
    return s


def parse_team(text: str) -> list:
    blocks, cur = [], []
    for raw in text.splitlines():
        if raw.strip().startswith("==="):
            continue
        if raw.strip():
            cur.append(raw)
        elif cur:
            blocks.append("\n".join(cur))
            cur = []
    if cur:
        blocks.append("\n".join(cur))
    return [parse_set(b) for b in blocks]


def fix_hidden_power_ivs(s) -> bool:
    """Make a set's IVs agree with its typed Hidden Power move (Showdown rejects mismatches).
    Returns True if it changed anything."""
    for m in s.moves:
        mid = to_id(m)
        if mid.startswith("hiddenpower") and len(mid) > 11:
            want = mid[11:].capitalize()
            if hp_type_from_ivs(s.ivs) == want:
                return False
            old_atk = s.ivs.get("atk", 31)
            new = hp_ivs_for(want)
            if old_atk == 0 and new["atk"] % 2 == 0:
                new["atk"] = 0                       # keep a zero-Attack special attacker
            s.ivs = new
            return True
    return False


def format_team(sets: list) -> str:
    for s in sets:
        fix_hidden_power_ivs(s)
    # Teams are always written without nicknames (copies, so library labels on the originals survive).
    return "\n\n".join(dataclasses.replace(s, nickname=None).to_text() for s in sets) + "\n"


def clean_team_text(text: str) -> tuple:
    """Return (clean_text, changes). Removes nicknames and Shiny flags (and normalizes the format).
    `changes` lists what was removed, e.g. ["nickname 'Sparky' on Pikachu", "shiny on Gengar"]."""
    changes = []
    for block in re.split(r"\n\s*\n", text.replace("\r\n", "\n")):
        lines = [l for l in block.splitlines() if l.strip() and not l.strip().startswith("===")]
        if not lines:
            continue
        for l in lines[1:]:
            if re.match(r"\s*shiny\s*:\s*yes", l, re.I):
                changes.append(f"shiny on {_parse_header(lines[0].strip())[1]}")
        nick, species, _, _ = _parse_header(lines[0].strip())
        if nick:
            changes.append(f"nickname '{nick}' on {species}")
    sets = parse_team(text)
    return (format_team(sets) if sets else text), changes


def clean_team_file(path: str) -> list:
    """Rewrite a team file in place if it has nicknames or shiny flags. Returns the list of changes."""
    try:
        text = open(path, encoding="utf-8").read()
    except OSError:
        return []
    new, changes = clean_team_text(text)
    if changes:
        open(path, "w", encoding="utf-8").write(new)
    return changes
