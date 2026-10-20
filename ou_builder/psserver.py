"""Housekeeping for the local Pokemon Showdown server: show only Gen 3 OU in its format list, read the Gen 3 OU ladder,
and reset the bots' ladder rows. Plain files only; nothing here talks to the server.

formats:  <showdown>/config/formats.ts (older versions: formats.js) lists every format the server offers, which is why the
          ladder page is a long list. trim_formats_text() keeps ONE section and the Gen 3 OU entry. The original is saved as
          formats.ts.original-backup the first time, and restore_formats() puts it back.
ladder:   <showdown>/config/ladders/gen3ou.tsv, one row per player: Elo, name, wins, losses, ties, last update.
          The running server keeps the ladder in memory and rewrites the file, so it must be stopped before it is edited.
"""
from __future__ import annotations

import os
import re
import shutil
from typing import List, Optional, Tuple

KEEP = r"""name:\s*["']\[Gen 3\] OU["']"""
CUSTOM = r"""name:\s*["']\[Gen 3\] Custom Game["']"""
# the roguelike plays on this format: Gen 3 rules, no legality checks, level 100 (the same entry Showdown ships)
CUSTOM_ENTRY = """{
\t\tname: "[Gen 3] Custom Game",
\t\tmod: 'gen3',
\t\tsearchShow: false,
\t\tdebug: true,
\t\tbattle: {trunc: Math.trunc},
\t\truleset: ['Team Preview', 'Cancel Mod', 'Max Team Size = 24', 'Max Move Count = 24', 'Max Level = 9999', 'Default Level = 100'],
\t}"""
SECTION = '{\n\t\tsection: "Gen 3",\n\t\tcolumn: 1,\n\t}'


def formats_path(ps_dir: str) -> Optional[str]:
    for n in ("formats.ts", "formats.js"):
        p = os.path.join(ps_dir, "config", n)
        if os.path.isfile(p):
            return p
    return None


def _scan_array(text: str, start: int) -> Tuple[List[Tuple[int, int]], int]:
    """text[start] is '['. Returns ([(begin, end) of each top-level element], index of the matching ']')."""
    elems, depth, i, n = [], 0, start + 1, len(text)
    begin = None
    while i < n:
        c = text[i]
        if c in "\"'`":
            q = c
            i += 1
            while i < n and text[i] != q:
                i += 2 if text[i] == "\\" else 1
            i += 1
            continue
        if text.startswith("//", i):
            i = text.find("\n", i)
            i = n if i < 0 else i
            continue
        if text.startswith("/*", i):
            j = text.find("*/", i + 2)
            i = n if j < 0 else j + 2
            continue
        if c in "{[(":
            if depth == 0 and c == "{" and begin is None:
                begin = i
            depth += 1
        elif c in "}])":
            if depth == 0 and c == "]":
                return elems, i
            depth -= 1
            if depth == 0 and begin is not None:
                elems.append((begin, i + 1))
                begin = None
        i += 1
    raise ValueError("could not find the end of the formats list")


def trim_formats_text(text: str) -> str:
    """The same file with only the Gen 3 OU format (under one 'Gen 3' section) left in the list."""
    m = re.search(r"export\s+const\s+Formats[^=]*=\s*\[|(?:exports\.Formats|Formats)\s*=\s*\[", text)
    if not m:
        raise ValueError("this does not look like Showdown's formats file")
    open_i = m.end() - 1
    elems, close_i = _scan_array(text, open_i)
    keep = [text[a:b] for a, b in elems if re.search(KEEP, text[a:b]) and "section:" not in text[a:b][:40]]
    if not keep:
        raise ValueError("I could not find '[Gen 3] OU' in the formats file, so I did not change it")
    custom = [text[a:b] for a, b in elems if re.search(CUSTOM, text[a:b]) and "section:" not in text[a:b][:40]]
    custom_text = custom[0].strip() if custom else CUSTOM_ENTRY
    return text[:open_i + 1] + "\n\t" + SECTION + ",\n\t" + keep[0].strip() + ",\n\t" + custom_text + ",\n" + text[close_i:]


def add_custom_game_text(text: str) -> str:
    """The formats file with a '[Gen 3] Custom Game' entry added if it is missing (the roguelike needs it). Unchanged if present."""
    if re.search(CUSTOM, text):
        return text
    m = re.search(r"export\s+const\s+Formats[^=]*=\s*\[|(?:exports\.Formats|Formats)\s*=\s*\[", text)
    if not m:
        raise ValueError("this does not look like Showdown's formats file")
    _, close_i = _scan_array(text, m.end() - 1)
    return text[:close_i] + "\t" + CUSTOM_ENTRY + ",\n" + text[close_i:]


def has_custom_game(ps_dir: str) -> bool:
    p = formats_path(ps_dir)
    return bool(p and re.search(CUSTOM, open(p, encoding="utf-8").read()))


def add_custom_game(ps_dir: str) -> bool:
    """Make sure the server offers gen3customgame. Returns True if the file was changed (restart the server then)."""
    p = formats_path(ps_dir)
    if not p:
        raise ValueError("I cannot find config/formats.ts in the Showdown folder.")
    text = open(p, encoding="utf-8").read()
    new = add_custom_game_text(text)
    if new == text:
        return False
    backup = p + ".original-backup"
    if not os.path.exists(backup):
        shutil.copy2(p, backup)
    open(p, "w", encoding="utf-8").write(new)
    return True


def trim_formats(ps_dir: str) -> str:
    p = formats_path(ps_dir)
    if not p:
        raise ValueError("I cannot find config/formats.ts in the Showdown folder.")
    text = open(p, encoding="utf-8").read()
    new = trim_formats_text(text)
    backup = p + ".original-backup"
    if not os.path.exists(backup):
        shutil.copy2(p, backup)
    open(p, "w", encoding="utf-8").write(new)
    return p


def restore_formats(ps_dir: str) -> bool:
    p = formats_path(ps_dir)
    if not p or not os.path.exists(p + ".original-backup"):
        return False
    shutil.copy2(p + ".original-backup", p)
    return True


# ----------------------------------------------------------------------------- ladder

def ladder_path(ps_dir: str, fmt: str = "gen3ou") -> str:
    return os.path.join(ps_dir, "config", "ladders", fmt + ".tsv")


def read_ladder(ps_dir: str, fmt: str = "gen3ou") -> List[dict]:
    p = ladder_path(ps_dir, fmt)
    if not os.path.isfile(p):
        return []
    rows = []
    for line in open(p, encoding="utf-8", errors="replace").read().splitlines():
        cells = line.split("\t")
        if len(cells) < 2:
            continue
        try:
            elo = float(cells[0])
        except ValueError:
            continue                                         # header row
        nums = []
        for c in cells[2:5]:
            try:
                nums.append(int(float(c)))
            except ValueError:
                nums.append(0)
        nums += [0] * (3 - len(nums))
        rows.append({"elo": round(elo), "name": cells[1], "wins": nums[0], "losses": nums[1], "ties": nums[2],
                     "updated": cells[5] if len(cells) > 5 else "", "bot": cells[1].lower().startswith("bot")})
    rows.sort(key=lambda r: -r["elo"])
    return rows


def reset_ladder(ps_dir: str, fmt: str = "gen3ou", who: str = "bots") -> int:
    """Delete the ladder rows of the bots (names starting with 'Bot') or of everyone; they start again at the default rating.
    Returns how many rows were removed. The server must not be running."""
    p = ladder_path(ps_dir, fmt)
    if not os.path.isfile(p):
        return 0
    raw = open(p, encoding="utf-8", errors="replace", newline="").read()
    nl = "\r\n" if "\r\n" in raw else "\n"
    out, removed = [], 0
    for line in raw.splitlines():
        cells = line.split("\t")
        is_row = len(cells) >= 2 and re.match(r"^-?\d+(\.\d+)?$", cells[0] or "")
        if is_row and (who == "all" or cells[1].lower().startswith("bot")):
            removed += 1
            continue
        out.append(line)
    open(p, "w", encoding="utf-8", newline="").write(nl.join(out) + (nl if out else ""))
    return removed
