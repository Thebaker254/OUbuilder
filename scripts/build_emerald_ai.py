"""Compile the Pokemon Emerald trainer AI (pret/pokeemerald) into ou_builder/emerald_ai.json.

Usage:  python scripts/build_emerald_ai.py PATH_TO_POKEEMERALD_CHECKOUT

Reads
  data/battle_ai_scripts.s         the AI scripts themselves (every script, every move's rules)
  src/data/battle_moves.h          effect / power / type / accuracy / priority of every move
  src/battle_main.c                the type chart (gTypeEffectiveness), including its entry ORDER (the AI's immunity glitch depends on it)
  include/**/*.h                   the #define constants the scripts use (EFFECT_*, MOVE_*, ABILITY_*, STATUS*_*, ...)
and writes one JSON file the bot runs with emerald_ai.py (a small interpreter for the script commands). Nothing else is needed at
run time, so the checkout can be deleted afterwards.
"""
import ast
import glob
import json
import os
import re
import sys

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "ou_builder", "emerald_ai.json")


def read(p):
    with open(p, encoding="utf-8", errors="replace") as fh:
        return fh.read()


def strip_comments(s):
    s = re.sub(r"/\*.*?\*/", "", s, flags=re.S)
    return re.sub(r"//[^\n]*", "", s)


def load_defines(root):
    raw = {}
    files = glob.glob(os.path.join(root, "include", "**", "*.h"), recursive=True)
    for f in files:
        txt = strip_comments(read(f)).replace("\\\n", " ")
        for m in re.finditer(r"^[ \t]*#define[ \t]+([A-Za-z_][A-Za-z0-9_]*)[ \t]+(.+?)[ \t]*$", txt, flags=re.M):
            raw.setdefault(m.group(1), m.group(2))
    enums = {}
    for f in files:
        txt = strip_comments(read(f))
        for em in re.finditer(r"enum\s*\w*\s*\{(.*?)\}", txt, flags=re.S):
            nxt = 0
            for item in em.group(1).split(","):
                item = item.strip()
                if not item or item.startswith("#"):
                    continue
                if "=" in item:
                    nm, ex = [x.strip() for x in item.split("=", 1)]
                    try:
                        nxt = int(eval(ex, {"__builtins__": {}}, {}))
                    except Exception:
                        raw.setdefault(nm, ex)
                        enums[nm] = None
                        continue
                else:
                    nm = item
                if re.match(r"^[A-Za-z_]\w*$", nm):
                    enums.setdefault(nm, nxt)
                nxt += 1
    cache = dict((k, v) for k, v in enums.items() if v is not None)

    def ev(name, depth=0):
        if name in cache:
            return cache[name]
        expr = raw.get(name)
        if expr is None or depth > 40:
            return None
        e = expr
        for tok in sorted(set(re.findall(r"(?<![0-9A-Za-z_])[A-Za-z_][A-Za-z0-9_]*", e)), key=len, reverse=True):
            if tok in ("u8", "u16", "u32", "s8", "s16", "s32"):
                continue
            v = ev(tok, depth + 1)
            if v is None:
                cache[name] = None
                return None
            e = re.sub(r"\b%s\b" % tok, str(v), e)
        e = re.sub(r"\((u8|u16|u32|s8|s16|s32)\)", "", e)
        e = re.sub(r"(0x[0-9A-Fa-f]+|\d+)[uUlL]+\b", r"\1", e)
        try:
            val = eval(e, {"__builtins__": {}}, {})
        except Exception:
            val = None
        cache[name] = val if isinstance(val, int) else None
        return cache[name]
    consts = dict((k, v) for k, v in enums.items() if v is not None)
    for n in raw:
        v = ev(n)
        if isinstance(v, int):
            consts[n] = v
    return consts


def val(tok, consts):
    tok = tok.strip()
    if not tok:
        return None
    e = tok
    for t in sorted(set(re.findall(r"(?<![0-9A-Za-z_])[A-Za-z_][A-Za-z0-9_]*", e)), key=len, reverse=True):
        if t in consts:
            e = re.sub(r"\b%s\b" % t, str(consts[t]), e)
        else:
            return None
    try:
        return int(eval(e, {"__builtins__": {}}, {}))
    except Exception:
        return None


# which argument is the branch label, per command (index into args); others are numbers
LABEL_ARG = {
    "goto": 0, "call": 0,
    "if_random_less_than": 1, "if_random_greater_than": 1, "if_random_equal": 1, "if_random_not_equal": 1,
    "if_hp_less_than": 2, "if_hp_more_than": 2, "if_hp_equal": 2, "if_hp_not_equal": 2,
    "if_status": 2, "if_not_status": 2, "if_status2": 2, "if_not_status2": 2, "if_status3": 2, "if_not_status3": 2,
    "if_side_affecting": 2, "if_not_side_affecting": 2,
    "if_less_than": 1, "if_more_than": 1, "if_equal": 1, "if_not_equal": 1, "if_equal_": 1, "if_not_equal_": 1,
    "if_move": 1, "if_not_move": 1, "if_in_bytes": 1, "if_not_in_bytes": 1, "if_in_hwords": 1, "if_not_in_hwords": 1,
    "if_user_has_attacking_move": 0, "if_user_has_no_attacking_moves": 0,
    "if_user_goes": 1, "if_user_doesnt_go": 1,
    "if_type_effectiveness": 1, "if_status_in_party": 2, "if_status_not_in_party": 2,
    "if_effect": 1, "if_not_effect": 1,
    "if_stat_level_less_than": 3, "if_stat_level_more_than": 3, "if_stat_level_equal": 3, "if_stat_level_not_equal": 3,
    "if_can_faint": 0, "if_cant_faint": 0,
    "if_has_move": 2, "if_doesnt_have_move": 2, "if_has_move_with_effect": 2, "if_doesnt_have_move_with_effect": 2,
    "if_any_move_disabled": 1, "if_curr_move_disabled": 1, "if_any_move_encored": 1,
    "if_random_safari_flee": 0, "if_level_cond": 1, "if_target_taunted": 0, "if_target_not_taunted": 0,
    "if_target_is_ally": 0, "if_flash_fired": 1, "if_holds_item": 2, "if_ability": 2, "if_no_ability": 2,
    "if_type": 2, "if_no_type": 2, "if_target_faster": 0, "if_user_faster": 0, "if_not_double_battle": 0,
}
TABLE_ARG = {"if_in_bytes": 0, "if_not_in_bytes": 0, "if_in_hwords": 0, "if_not_in_hwords": 0}


def parse_ai_macros(root):
    """The asm macros expand some friendly commands into the base commands (if_target_faster ...). Read their names so unknown ones show up."""
    p = os.path.join(root, "asm", "macros", "battle_ai_script.inc")
    return re.findall(r"^\s*\.macro\s+(\w+)", read(p), flags=re.M) if os.path.exists(p) else []


def build_scripts(root, consts):
    src = read(os.path.join(root, "data", "battle_ai_scripts.s"))
    src = re.sub(r"@[^\n]*", "", src)
    src = re.sub(r"//[^\n]*", "", src)
    labels, prog, tables = {}, [], {}
    cur_table = None
    for raw in src.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or line.startswith(".include") or line.startswith(".section") or line.startswith(".align"):
            continue
        m = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)::?$", line)
        if m:
            name = m.group(1)
            labels[name] = len(prog)
            tables[name] = []
            cur_table = name
            continue
        if line.startswith(".byte") or line.startswith(".2byte"):
            v = val(line.split(None, 1)[1], consts) if len(line.split(None, 1)) > 1 else None
            if v is None:
                raise SystemExit(f"cannot resolve data line: {line}")
            if cur_table is not None:
                tables[cur_table].append(v)
            continue
        if line.startswith(".4byte"):
            continue
        if line.startswith("."):
            continue
        parts = line.split(None, 1)
        op = parts[0]
        args = [a.strip() for a in parts[1].split(",")] if len(parts) > 1 else []
        cur_table = None
        prog.append((op, args))
    # second pass: resolve
    out_prog = []
    for op, args in prog:
        lab = LABEL_ARG.get(op)
        res = []
        for i, a in enumerate(args):
            if lab == i or TABLE_ARG.get(op) == i:
                if a not in labels:
                    raise SystemExit(f"unknown label {a} in {op}")
                res.append(("L", labels[a]) if lab == i else ("T", a))
            else:
                v = val(a, consts)
                if v is None:
                    raise SystemExit(f"cannot resolve {a} in '{op} {', '.join(args)}'")
                res.append(("N", v))
        out_prog.append([op, [[k, v] for k, v in res]])
    ops = sorted({op for op, _ in prog})
    return {"prog": out_prog, "labels": labels,
            "tables": {k: v for k, v in tables.items() if v}, "ops": ops}


def build_moves(root, consts):
    txt = strip_comments(read(os.path.join(root, "src", "data", "battle_moves.h")))
    moves = {}
    for m in re.finditer(r"\[(MOVE_[A-Z0-9_]+)\]\s*=\s*\{(.*?)\}", txt, flags=re.S):
        name, body = m.group(1), m.group(2)
        d = {}
        for f in ("effect", "power", "type", "accuracy", "pp", "secondaryEffectChance", "priority"):
            mm = re.search(r"\.%s\s*=\s*([^,]+)," % f, body)
            if mm:
                v = val(mm.group(1), consts)
                if v is not None:
                    d[f] = v
        moves[consts[name]] = d
    return moves


def build_type_chart(root, consts):
    txt = strip_comments(read(os.path.join(root, "src", "battle_main.c")))
    m = re.search(r"gTypeEffectiveness\[\d+\]\s*=\s*\{(.*?)\};", txt, flags=re.S)
    toks = [t.strip() for t in m.group(1).replace("\n", " ").split(",") if t.strip()]
    vals = []
    for t in toks:
        v = val(t, consts)
        if v is None:
            raise SystemExit("type chart token " + t)
        vals.append(v)
    return vals


def main():
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    root = sys.argv[1]
    consts = load_defines(root)
    sc = build_scripts(root, consts)
    wanted = {k: v for k, v in consts.items() if re.match(r"(MOVE|EFFECT|ABILITY|TYPE|STATUS1|STATUS2|STATUS3|SIDE_STATUS|HOLD_EFFECT|ITEM|STAT|MON|AI|MOVE_POWER|TYPE_MUL)_", k)
              or k in ("DEFAULT_STAT_STAGE", "MIN_STAT_STAGE", "MAX_STAT_STAGE")}
    data = {"source": "pret/pokeemerald data/battle_ai_scripts.s, src/data/battle_moves.h, src/battle_main.c",
            "scripts": sc, "moves": build_moves(root, consts), "type_chart": build_type_chart(root, consts),
            "const": {k: v for k, v in wanted.items() if k.startswith(("MOVE_", "EFFECT_", "ABILITY_", "TYPE_", "AI_", "ITEM_PERSIM", "STAT_", "HOLD_EFFECT_", "STATUS", "SIDE_STATUS", "MON_"))
                      or k in ("DEFAULT_STAT_STAGE",)},
            "macros": parse_ai_macros(root)}
    # names for lookups by Showdown id
    names = {}
    for k, v in consts.items():
        if k.startswith("MOVE_") and k not in ("MOVE_NONE", "MOVE_UNAVAILABLE") and v < 1000 and not k.startswith(("MOVE_TARGET", "MOVE_POWER", "MOVE_RESULT", "MOVE_NOT", "MOVE_MOST")):
            names[re.sub(r"[^a-z0-9]", "", k[5:].lower())] = v
    data["move_ids"] = names
    with open(OUT, "w", encoding="utf-8") as fh:
        json.dump(data, fh, separators=(",", ":"))
    print("wrote", os.path.abspath(OUT), "instructions:", len(sc["prog"]), "moves:", len(data["moves"]), "ops:", len(sc["ops"]))
    print("script commands used:", " ".join(sc["ops"]))


if __name__ == "__main__":
    main()
