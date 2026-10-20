"""Learned position value: how likely is the side to win from this board? (replaces the hand-set weights in the search's leaf score)

The search (search.py) looks a few turns ahead and then has to judge the position it ends in. Until now that judgement used numbers I
chose by hand (a living Pokemon is worth this much, paralysis costs that much ...). Here the numbers are FIT to real games instead.

Training data: every saved replay (runs\\replays from the bots' own games, and replays_pro if you have it). At the start of each turn
the board is reduced to ten numbers per side and the DIFFERENCE (us minus them) becomes one row; the label is who won that game:

    alive Pokemon (unseen ones count as alive)    total HP of the living        HP of the active Pokemon
    statused living Pokemon                       sleeping living Pokemon       attack/sp.atk/speed boosts of the active one
    defence/sp.def boosts of the active one       Spikes x Pokemon waiting      active asleep or frozen
    active paralysed

A logistic regression with no intercept (so an equal board is exactly 50/50) is fit by Newton's method with a small L2 penalty. It is
scored on games it did not train on (20% held out, split by game) against a plain "material" baseline and is only switched on if it
is clearly better and its weights make sense (more Pokemon / more HP must be good, a status condition must be bad). The result is
turned back into the search's own units, where a healthy Pokemon is worth 1.0, and blended 50/50 with the hand-set score.

Files (in the evolve output folder): value_data.npz (all rows), value_model.json (weights, held-out accuracy, whether it is on),
value_model.txt (the weights in words).
Needs numpy (installed with poke-env). Only bots that search use it (today: lookahead)."""
from __future__ import annotations

import glob
import json
import os
import random
import threading
import time
from typing import Dict, List, Optional, Tuple

from .ids import to_id

FEATURES = ("alive", "hp_total", "active_hp", "statused", "asleep", "boosts_offence", "boosts_defence", "spikes_x_bench",
            "active_sleep_freeze", "active_paralysed")
NF = len(FEATURES)
BLEND = 0.5                  # share of the learned score in the leaf value
MIN_ROWS = 4000              # rows (about 150 games) before a fit is tried
MIN_GAIN = 0.01              # held-out log-loss must beat the material baseline by this much
MAX_ROWS = 600_000
BASELINE_W = (0.12, 0.88)    # the hand-set material weights: alive and HP


def _cl(x, lim=3):
    return -lim if x < -lim else lim if x > lim else x


def side_vec(entries, spikes: int, unseen: int) -> List[float]:
    """entries: iterable of (hp 0..1, status str, is_active, boosts dict). One side's ten numbers."""
    alive = hps = ahp = stat = slp = off = dfn = par = bad = 0
    for hp, status, active, boosts in entries:
        if hp <= 0:
            continue
        alive += 1
        hps += hp
        if status == "slp":
            slp += 1
        elif status:
            stat += 1
        if active:
            ahp = hp
            if boosts:
                off = _cl(boosts.get("atk", 0)) + _cl(boosts.get("spa", 0)) + _cl(boosts.get("spe", 0))
                dfn = _cl(boosts.get("def", 0)) + _cl(boosts.get("spd", 0))
            par = 1 if status == "par" else 0
            bad = 1 if status in ("slp", "frz") else 0
    alive += unseen
    hps += unseen
    return [alive, hps, ahp, stat, slp, off, dfn, spikes * max(0, alive - 1), bad, par]


def diff(a: List[float], b: List[float]) -> List[float]:
    return [x - y for x, y in zip(a, b)]


def state_vec(st) -> List[float]:
    """The ten differences for a search State (st.me minus st.foe)."""
    def one(sd):
        return side_vec(((m.hp, m.status, k == sd.act, m.boosts) for k, m in enumerate(sd.mons)), sd.spikes, sd.unseen)
    return diff(one(st.me), one(st.foe))


# ----------------------------------------------------------------------------- replays -> rows

def rows_from_log(log: str) -> Tuple[List[List[float]], Optional[int]]:
    """([difference row at the start of every turn from turn 2 on], 1 if p1 won / 0 if p2 won / None)."""
    names: Dict[str, str] = {}
    mons = {"p1": {}, "p2": {}}          # species -> [hp, status, boosts]
    active = {"p1": None, "p2": None}
    spikes = {"p1": 0, "p2": 0}
    rows: List[List[float]] = []
    winner = None
    inactive_loss = False

    def snap():
        v = []
        for side in ("p1", "p2"):
            ents = [(m[0], m[1], sp == active[side], m[2]) for sp, m in mons[side].items()]
            v.append(side_vec(ents, spikes[side], max(0, 6 - len(mons[side]))))
        return diff(v[0], v[1])

    def parse_hp(txt: str):
        parts = txt.split(" ")
        status = parts[1] if len(parts) > 1 and parts[1] != "fnt" else ""
        if "fnt" in parts[1:] or parts[0] == "0":
            return 0.0, ""
        try:
            a, b = parts[0].split("/")
            return max(0.0, min(1.0, float(a) / float(b))), status
        except (ValueError, ZeroDivisionError):
            return None, status

    def cur(side_tag):
        side = side_tag[:2]
        sp = active.get(side)
        return side, (mons[side].get(sp) if sp else None)

    for raw in log.splitlines():
        if not raw.startswith("|"):
            continue
        p = raw.split("|")
        if len(p) < 2:
            continue
        tag = p[1]
        if tag == "player" and len(p) > 3 and p[3]:           # a later "|player|p1|" with no name = the player left
            names[p[2]] = p[3]
        elif tag == "turn":
            if len(p) > 2 and p[2].isdigit() and int(p[2]) >= 2 and all(active.values()):
                rows.append(snap())
        elif tag in ("switch", "drag") and len(p) > 4:
            side = p[2][:2]
            sp = to_id(p[3].split(",")[0])
            hp, status = parse_hp(p[4])
            m = mons[side].setdefault(sp, [1.0, "", {}])
            if hp is not None:
                m[0] = hp
            m[1] = status
            prev = mons[side].get(active.get(side))
            m[2] = dict(prev[2]) if prev is not None and any("Baton Pass" in x for x in p[5:]) else {}    # Baton Pass keeps boosts, any other switch resets them
            active[side] = sp
        elif tag in ("-damage", "-heal") and len(p) > 3:
            side, m = cur(p[2])
            if m is not None:
                hp, status = parse_hp(p[3])
                if hp is not None:
                    m[0] = hp
                    if hp <= 0:
                        m[1] = ""
                    elif status:
                        m[1] = status
        elif tag == "-status" and len(p) > 3:
            side, m = cur(p[2])
            if m is not None:
                m[1] = p[3].strip()
        elif tag == "-curestatus" and len(p) > 2:
            side, m = cur(p[2])
            if m is not None:
                m[1] = ""
        elif tag == "-cureteam" and len(p) > 2:
            for m in mons[p[2][:2]].values():
                m[1] = ""
        elif tag in ("-boost", "-unboost") and len(p) > 4:
            side, m = cur(p[2])
            if m is not None:
                try:
                    n = int(p[4]) * (1 if tag == "-boost" else -1)
                except ValueError:
                    n = 0
                m[2][p[3]] = max(-6, min(6, m[2].get(p[3], 0) + n))
        elif tag == "-setboost" and len(p) > 4:
            side, m = cur(p[2])
            if m is not None:
                try:
                    m[2][p[3]] = int(p[4])
                except ValueError:
                    pass
        elif tag == "-clearboost" and len(p) > 2:
            side, m = cur(p[2])
            if m is not None:
                m[2] = {}
        elif tag == "-clearallboost":
            for s in ("p1", "p2"):
                for m in mons[s].values():
                    m[2] = {}
        elif tag == "faint" and len(p) > 2:
            side, m = cur(p[2])
            if m is not None:
                m[0], m[1] = 0.0, ""
        elif tag == "-sidestart" and len(p) > 3 and "spikes" in to_id(p[3]):
            spikes[p[2][:2]] = min(3, spikes[p[2][:2]] + 1)
        elif tag == "-sideend" and len(p) > 3 and "spikes" in to_id(p[3]):
            spikes[p[2][:2]] = 0
        elif tag == "-message" and "lost due to inactivity" in raw:
            inactive_loss = True
        elif tag == "win" and len(p) > 2:
            winner = p[2]
    if winner is None or not rows or inactive_loss:
        return [], None
    side = next((s for s, n in names.items() if n == winner), None)
    return rows, (1 if side == "p1" else 0 if side == "p2" else None)


# ----------------------------------------------------------------------------- fitting

def _fit_irls(X, y, l2: float = 1.0, iters: int = 30):
    import numpy as np
    n, k = X.shape
    scale = X.std(axis=0) + 1e-9                         # no centring: the model has no intercept
    Z = X / scale
    w = np.zeros(k)
    for _ in range(iters):
        z = np.clip(Z @ w, -30, 30)
        p = 1.0 / (1.0 + np.exp(-z))
        g = Z.T @ (p - y) + l2 * w
        H = (Z * (p * (1 - p))[:, None]).T @ Z + l2 * np.eye(k)
        step = np.linalg.solve(H, g)
        w -= step
        if np.abs(step).max() < 1e-6:
            break
    return w / scale


def _logloss(X, y, w) -> float:
    import numpy as np
    z = np.clip(X @ w, -30, 30)
    p = 1.0 / (1.0 + np.exp(-z))
    p = np.clip(p, 1e-9, 1 - 1e-9)
    return float(-(y * np.log(p) + (1 - y) * np.log(1 - p)).mean())


def sane(w) -> List[str]:
    """Reasons the weights make no sense (empty = fine)."""
    bad = []
    i = {n: k for k, n in enumerate(FEATURES)}
    if w[i["alive"]] + w[i["hp_total"]] <= 0:
        bad.append("a healthy Pokemon is not worth more than nothing")
    if w[i["hp_total"]] <= 0:
        bad.append("more HP is not better")
    for n in ("statused", "asleep", "active_sleep_freeze", "active_paralysed", "spikes_x_bench"):
        if w[i[n]] > 0.02:
            bad.append(f"{n} counted as good")
    return bad


def fit(X, y, groups, seed: int = 1) -> dict:
    """X: n x NF array of differences, y: 0/1, groups: game ids. Returns the report dict (with 'w' and 'unit' when usable)."""
    import numpy as np
    rng = random.Random(seed)
    games = sorted(set(groups.tolist()))
    rng.shuffle(games)
    hold = set(games[: max(1, len(games) // 5)])
    mask = np.array([g in hold for g in groups.tolist()])
    Xt, yt, Xv, yv = X[~mask], y[~mask], X[mask], y[mask]
    out = {"rows": int(len(y)), "games": len(games), "on": False}
    if len(yt) < 500 or len(yv) < 200:
        out["why"] = "not enough rows yet"
        return out
    w = _fit_irls(Xt, yt)
    base = np.zeros(NF)
    base[0], base[1] = BASELINE_W
    wb = _fit_irls(Xt[:, :2], yt)                         # material-only model: the baseline to beat (its two weights are re-fit)
    base[:2] = wb
    ll, llb = _logloss(Xv, yv, w), _logloss(Xv, yv, base)
    acc = float(((Xv @ w > 0) == (yv > 0.5)).mean())
    accb = float(((Xv @ base > 0) == (yv > 0.5)).mean())
    out.update({"logloss": round(ll, 4), "baseline_logloss": round(llb, 4), "accuracy": round(acc, 4),
                "baseline_accuracy": round(accb, 4), "weights": {n: round(float(v), 4) for n, v in zip(FEATURES, w)}})
    problems = sane(w)
    if llb - ll < MIN_GAIN:
        out["why"] = f"not clearly better than material alone (held-out log-loss {ll:.3f} vs {llb:.3f})"
    elif problems:
        out["why"] = "weights do not make sense: " + "; ".join(problems)
    else:
        out["w"] = [float(v) for v in w]
        out["unit"] = float(w[0] + w[1])                  # one healthy living Pokemon = 1.0 in the search's units
        out["on"] = True
    return out


# ----------------------------------------------------------------------------- the stored model

class ValueModel:
    def __init__(self, folder: Optional[str] = None):
        self.folder = folder
        self.lock = threading.RLock()
        self.w: Optional[List[float]] = None
        self.unit = 1.0
        self.info: dict = {}
        self.seen: set = set()
        self.scanning = False
        if folder:
            self._load()

    @property
    def on(self) -> bool:
        return self.w is not None

    def value(self, vec: List[float]) -> float:
        w = self.w
        return sum(a * b for a, b in zip(w, vec)) / self.unit

    # -------------------------------------------------- files
    def _p(self, name):
        return os.path.join(self.folder, name)

    def _load(self):
        try:
            d = json.load(open(self._p("value_model.json"), encoding="utf-8"))
            self.info, self.seen = d.get("info", {}), set(d.get("seen", []))
            if d.get("info", {}).get("on") and d.get("w"):
                self.w, self.unit = d["w"], float(d["unit"])
        except (OSError, ValueError):
            pass

    def _load_rows(self):
        import numpy as np
        try:
            z = np.load(self._p("value_data.npz"))
            return z["X"], z["y"], z["g"]
        except (OSError, ValueError, KeyError):
            return np.zeros((0, NF)), np.zeros(0), np.zeros(0, dtype=np.int64)

    # -------------------------------------------------- training
    def scan(self, folders: List[str], progress=None, quiet_secs: float = 5.0) -> int:
        """Read replays not read before, append their rows, refit if there is enough data. Returns new games used."""
        import numpy as np
        from .playbook_mine import _read
        X, y, g = self._load_rows()
        nx, ny, ng = [], [], []
        gid = int(g.max()) + 1 if len(g) else 0
        used, now = 0, time.time()
        for folder in folders:
            files = []
            for ext in ("*.html", "*.log", "*.txt", "*.json"):
                files += glob.glob(os.path.join(folder, "**", ext), recursive=True)
            for i, f in enumerate(sorted(set(files)), 1):
                try:
                    st = os.stat(f)
                    key = f"{os.path.abspath(f)}:{st.st_size}"
                    if key in self.seen or now - st.st_mtime < quiet_secs:
                        continue
                    rows, won = rows_from_log(_read(f))
                    self.seen.add(key)
                    if won is None or not rows:
                        continue
                    nx += rows
                    ny += [float(won)] * len(rows)
                    ng += [gid] * len(rows)
                    gid += 1
                    used += 1
                except Exception:
                    continue
                if progress and i % 500 == 0:
                    progress(f"  value model: read {i}/{len(files)} replay files")
        if nx:
            X = np.vstack([X, np.array(nx, dtype=np.float32)]) if len(X) else np.array(nx, dtype=np.float32)
            y = np.concatenate([y, np.array(ny)])
            g = np.concatenate([g, np.array(ng, dtype=np.int64)])
            if len(y) > MAX_ROWS:                           # keep the newest rows
                X, y, g = X[-MAX_ROWS:], y[-MAX_ROWS:], g[-MAX_ROWS:]
        if len(y) >= MIN_ROWS and (nx or not self.info):
            res = fit(X.astype("float64"), y, g)
            with self.lock:
                self.info = {k: v for k, v in res.items() if k not in ("w", "unit")}
                if res.get("on"):
                    self.w, self.unit = res["w"], res["unit"]
                else:
                    self.w = None                           # a later, worse fit switches it off again
        else:
            self.info.setdefault("why", f"collecting data ({len(y)} rows so far, {MIN_ROWS} needed)")
            self.info.update({"rows": int(len(y)), "on": False})
        self.info["on"] = self.on
        self.save(X, y, g)
        return used

    def scan_async(self, folders: List[str]):
        if self.scanning:
            return
        self.scanning = True

        def run():
            try:
                self.scan(folders)
            except Exception:
                pass
            finally:
                self.scanning = False
        threading.Thread(target=run, daemon=True).start()

    def save(self, X=None, y=None, g=None):
        if not self.folder:
            return
        try:
            import numpy as np
            os.makedirs(self.folder, exist_ok=True)
            if X is not None:
                np.savez_compressed(self._p("value_data.npz"), X=X.astype("float32"), y=y, g=g)
            with open(self._p("value_model.json"), "w", encoding="utf-8") as fh:
                json.dump({"info": self.info, "w": self.w, "unit": self.unit, "seen": sorted(self.seen)}, fh)
            with open(self._p("value_model.txt"), "w", encoding="utf-8") as fh:
                fh.write(self.report())
        except OSError:
            pass

    def report(self) -> str:
        i = self.info
        out = ["# Learned position value", ""]
        if not i:
            return "\n".join(out + ["No data yet."]) + "\n"
        state = "ON (blended 50/50 with the hand-set score in the search)" if self.on else "OFF - " + str(i.get("why", ""))
        out.append(f"{i.get('rows', 0)} turns from {i.get('games', 0)} games. Status: {state}")
        if "logloss" in i:
            out.append(f"Held-out games: accuracy {i['accuracy'] * 100:.1f}% (material only: {i['baseline_accuracy'] * 100:.1f}%), "
                       f"log-loss {i['logloss']} (material only: {i['baseline_logloss']}).")
            out += ["", "Weights (log-odds per unit; the search divides by the value of one healthy Pokemon):"]
            for n, v in i.get("weights", {}).items():
                out.append(f"  {n:<22} {v:+.3f}")
        return "\n".join(out) + "\n"


ACTIVE: Optional[ValueModel] = None


def activate(folder: Optional[str]) -> ValueModel:
    global ACTIVE
    ACTIVE = ValueModel(folder)
    return ACTIVE


def deactivate():
    global ACTIVE
    ACTIVE = None


def learned_leaf(st) -> Optional[float]:
    """The learned score for a search State in the search's units, or None when no model is switched on."""
    m = ACTIVE
    if m is None or m.w is None:
        return None
    try:
        return m.value(state_vec(st))
    except Exception:
        return None
