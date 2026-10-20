"""Markdown + CSV rendering for build / analysis results."""
from __future__ import annotations

import csv
import io

from .analysis import compute_cell_threat, type_table
from .dex import TYPES
from .sets import format_team


def md_table(headers, rows) -> str:
    out = ["| " + " | ".join(headers) + " |", "|" + "|".join("---" for _ in headers) + "|"]
    out += ["| " + " | ".join(str(c) for c in r) + " |" for r in rows]
    return "\n".join(out)


def matrix_table(rows) -> str:
    body = []
    for r in rows:
        answers = sorted(((c.value, n, c.role) for n, c in r["cells"].items() if c.role), reverse=True)
        who = ", ".join(f"{n} ({role})" for _, n, role in answers) or "-"
        wn, wp, wm = r["worst_hit"]
        lab = f" [{r['worst_label']}]" if r.get("worst_label") else ""
        body.append([r["threat"], f"{r['usage'] * 100:.1f}%", r["status"], who, f"{wn} {wp:.0f}% ({wm}){lab}"])
    return md_table(["Threat", "Usage", "Status", "Answers", "Worst hit on team"], body)


def matrix_csv(rows) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["threat", "usage", "member", "t2m_move", "t2m_min", "t2m_max",
                "m2t_move", "m2t_min", "m2t_max", "faster", "role"])
    for r in rows:
        for n, c in r["cells"].items():
            w.writerow([r["threat"], f"{r['usage']:.4f}", n, c.t2m_move, f"{c.t2m_min:.1f}", f"{c.t2m_max:.1f}",
                        c.m2t_move, f"{c.m2t_min:.1f}", f"{c.m2t_max:.1f}", c.faster, c.role])
    return buf.getvalue()


def type_report(members) -> str:
    tt = type_table(members)
    rows = []
    for m in members:
        weak = [f"{t}{' (x4)' if mult >= 4 else ''}" for t in TYPES
                for n, mult in tt[t] if n == m.name and mult >= 2]
        res = [t for t in TYPES for n, mult in tt[t] if n == m.name and 0 < mult <= 0.5]
        imm = [t for t in TYPES for n, mult in tt[t] if n == m.name and mult == 0]
        rows.append([m.name, "/".join(m.comb.types), ", ".join(weak) or "-", ", ".join(res) or "-",
                     ", ".join(imm) or "-"])
    return md_table(["Member", "Types", "Weak to", "Resists", "Immune"], rows)


def anchor_profile(result, dex) -> str:
    a = result.anchor
    s = a.comb.stats
    lines = [f"**{a.name}** ({'/'.join(a.comb.types)}), {a.comb.ability or '?'} @ {a.comb.item or '-'}",
             f"Stats: HP {s['hp']} / Atk {s['atk']} / Def {s['def']} / SpA {s['spa']} / SpD {s['spd']} / Spe {s['spe']}",
             f"Moves: {', '.join(a.pset.moves)}", ""]
    rows = []
    for t in result.threats:
        c = compute_cell_threat(a.comb, t, dex)
        spd = {1: "faster", 0: "tie", -1: "slower"}[c.faster]
        rows.append([t.name, f"{t.usage * 100:.1f}%", f"{c.t2m_min:.0f}-{c.t2m_max:.0f}% ({c.t2m_move})",
                     f"{c.m2t_min:.0f}-{c.m2t_max:.0f}% ({c.m2t_move})", spd, c.role or "-", c.worst or "-"])
    return "\n".join(lines) + md_table(["Threat", "Usage", "Takes (worst set)", "Deals", "Speed", "Role", "Worst set"], rows)


def speed_report(result) -> str:
    """Where each team member sits against the top threats' common sets (no boosts, Scarf or paralysis)."""
    rows = []
    for m in sorted(result.team, key=lambda x: -x.comb.stats["spe"]):
        sp = m.comb.stats["spe"]
        out, some, slower = [], [], []
        for t in result.threats:
            speeds = [c.stats["spe"] for _, c in t.variants] or [t.comb.stats["spe"]]
            if all(sp > x for x in speeds):
                out.append(t.name)
            elif any(sp > x for x in speeds):
                some.append(t.name)
            else:
                slower.append(t.name)
        rows.append([m.name, sp, ", ".join(out) or "-", ", ".join(some) or "-", ", ".join(slower) or "-"])
    return md_table(["Member", "Speed", "Outspeeds (all sets)", "Outspeeds some sets", "Slower / tied"], rows)


def render_build(result, dex) -> str:
    meta = result.meta or {}
    src = (f"{meta.get('format', '?')}-{meta.get('cutoff', '?')} / {meta.get('month', meta.get('source', '?'))}"
           f" ({meta.get('battles') or '?'} battles)")
    out = [f"# Team build around {result.anchor.name}", "", f"_Usage data: {src}_",
           f"_Set library: {result.lib_info or 'none loaded (threats modelled as one averaged set each)'}_", ""]
    if result.notes:
        out += ["## Notes"] + [f"- {n}" for n in result.notes] + [""]
    out += ["## Anchor profile", anchor_profile(result, dex), ""]

    out += ["## Anchor's checks", md_table(["Check", "Source", "Detail"],
                                           [[c.name, c.source, c.detail] for c in result.checks]), ""]
    out += ["## Check-the-check links",
            "_Candidates that wall the check (takes <= 35% from its best move) and/or are listed as a "
            "check to it in the usage stats._", ""]
    for k, rows in result.links.items():
        if not rows:
            out.append(f"**{k}**: no candidate in the pool answers it.\n")
            continue
        out.append(f"**{k}**")
        out.append(md_table(["Candidate", "Stat score", "Calc role", "Takes from check", "Deals to check"],
                            [[r["candidate"], "-" if r["stat_score"] is None else f"{r['stat_score'] * 100:.0f}%",
                              r["calc_role"], f"{r['takes']:.0f}%", f"{r['deals']:.0f}%"] for r in rows[:5]]))
        out.append("")

    def rank_table(rank):
        return md_table(["Core", "Score", "Coverage", "Checks", "Synergy", "Anchor-weakness cover", "Stacking pen."],
                        [[" + ".join(n), f"{sc[0]:.3f}", f"{sc[1]['coverage']:.2f}", f"{sc[1]['checks']:.2f}",
                          f"{sc[1]['synergy']:.2f}", f"{sc[1]['defense']:.2f}", f"{sc[1]['stacking_penalty']:.2f}"]
                         for sc, n in rank])
    out += ["## Top cores (3 mons)", rank_table(result.core_rank), "",
            "## Top pairs", rank_table(result.pair_rank), ""]

    roles = meta.get("roles")
    if roles is not None:
        from .roles import role_summary
        out += ["## Roles (from the teambuilding compendium)",
                md_table(["Pokemon", "Roles"], [[m.name, role_summary(m.name, roles) or "(not listed)"]
                                                for m in result.team]), ""]
    out += ["## Proposed team", "```", format_team([m.pset for m in result.team]).strip(), "```",
            "_Slot 1 is the lead (see the Lead note above; it is not always the anchor). The anchor set itself is untouched. Other slots are the most common spread/item/ability/moves "
            "from the usage stats: sound starting points, not tuned sets._", ""]
    if result.alternatives:
        out += ["## Alternative sets for your anchor (from the set library)",
                "_Each is swapped in for the anchor with the rest of the team unchanged. Coverage is the "
                "usage-weighted threat score; use it to shortlist sets to try, not to decide._", "",
                md_table(["Set", "Coverage", "vs. current", "Unanswered threats"],
                         [[r["label"] + (" (= yours)" if r["same_as_current"] else ""), f"{r['coverage']:.2f}",
                           f"{r['delta']:+.2f}", ", ".join(r["unanswered"]) or "-"] for r in result.alternatives[:10]]),
                ""]
    out += ["## Typing", type_report(result.team), "",
            "## Speed tiers", speed_report(result), "",
            f"## Threat matrix (top {len(result.threats)} by usage)",
            f"Usage-weighted coverage score: **{result.coverage:.2f}** (1.0 = every threat has a full check)", "",
            matrix_table(result.rows), "",
            "## Gap audit"]
    out += [f"- **{f.level.upper()}**: {f.text}" for f in result.findings]
    out.append("")
    return "\n".join(out)
