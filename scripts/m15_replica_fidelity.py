"""The replica rebuilt for likeness to EPM, up to this season's mornings (#1047).

    python scripts/m15_replica_fidelity.py {skills,sums,carry,search,agree} UPSTREAM SKILLS LABELS EXPORTS OUT

SKILLS holds the present skills to 2026-27. ``skills`` adds three-point % in EPM's form and writes the
features, ``sums`` adds them up by season, ``carry`` takes every feature through the daily RAPM on the
mornings of the export files. ``search`` picks the structure (label seasons, pulls, inputs, targets)
that comes closest to EPM on the 2023-24 files (ADR-0148). Every weight is fitted on our own outcomes
of 2003-04 to 2022-23, the seasons EPM documents. ``agree`` then reads the 2026-27 files, which chose
nothing. No market data is read, and no margin of 2024-26. Prints aggregates only.
"""

from __future__ import annotations

import argparse
import json
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict, dataclass, replace
from functools import lru_cache
from pathlib import Path
from typing import Any

import m15_epm_implied as implied
import m15_replica_prior as rp
import m15_stage2 as first
import m15_stage2_spm as second
import numpy as np
import pandas as pd
from scipy.linalg import solve_triangular  # type: ignore[import-untyped]

from bil.models import skills_1031 as sk
from bil.models import slice_1038 as sl
from bil.models import spm_1038 as sp
from bil.models import stage2_1038 as s2

SPM_SEASONS, TRACK_SEASONS = range(2004, 2024), range(2018, 2024)  # as EPM documents them
FT_LIFE, FT_PULL = 24_000.0, 200.0  # possessions and attempts behind three-point %
NAMES = ("two-point points", "three-point points", "free-throw points", *sl.COUNTS, "minutes",
         *(k if isinstance(k, str) else k[1] for k in (*s2.OFFENSE, *s2.DEFENSE)),
         "height", "weight", "age", "age squared",
         "two-point %", "three-point %", "free-throw %", "usage", "points",
         "rim shots", "rim points", "other twos", "points of other twos")  # fmt: skip
BOX, BODY = tuple(range(s2.BOX)), tuple(range(s2.BOX + 16, s2.BOX + 20))
PLAIN, SHOTS = tuple(range(s2.BOX + 20, s2.BOX + 25)), tuple(range(s2.BOX + 25, len(NAMES)))
MOVES = tuple(range(s2.BOX, s2.BOX + len(s2.OFFENSE)))
GUARDS = tuple(range(s2.BOX + len(s2.OFFENSE), s2.BOX + 16))
#: Memory in days and in possessions, pull in opportunities, and level and slope of what a player is
#: pulled to. Read off EPM's 2023-24 files (ADR-0148); what players like him do is our own fit
CLOCKS = {
    "two_rate": (540, 1055, 8.6, -0.12, 0.52),
    "three_rate": (1.82e+04, 945.4, 3.3, -0.09, 0.18),
    "ft_rate": (1.47e+03, 2154, 9.4, -0.20, 0.26),
    "oreb_rate": (5.29e+03, 3087, 3.9, 0.42, 0.45),
    "dreb_rate": (2.25e+03, 2332, 16.5, 0.01, 0.53),
    "assists": (252, 2142, 8, -0.55, 0.63),
    "turnovers": (1.97e+03, 3425, 9.6, -0.11, 0.74),
    "steals": (1.51e+04, 6740, 10.4, -0.13, 0.53),
    "blocks": (2.69e+03, 3136, 1.8, 0.31, 0.47),
    "two_pct": (714, 1.623e+04, 50.6, 0.01, 1.26),
    "ft_pct": (839, 1.724e+04, 15.7, -0.01, 0.79),
    "points": (328, 2082, 61.2, -0.33, -0.03),
}  # fmt: skip
RAPMS = ((300.0, 4000.0, 0.0), (300.0, 8000.0, 0.0), (300.0, 8000.0, 4.0), (300.0, 16_000.0, 4.0),
         (400.0, 4000.0, 0.0), (400.0, 8000.0, 0.0), (400.0, 8000.0, 4.0), (400.0, 16_000.0, 4.0))  # fmt: skip
TARGET = {"offense": "actual", "defense": "both"}
EPOCH = pd.Timestamp("1990-01-01")


# --- Skills ------------------------------------------------------------------------------------------


def three_pct(
    skills: Path, near: dict[str, dict[str, np.ndarray]]
) -> tuple[np.ndarray, np.ndarray]:
    """Three-point % pulled to what his free-throw % and three-point volume suggest.

    The form, memory and pull were read off EPM's 2023-24 files; the weights are fitted on next games
    up to 2022-23, with players of few attempts counting for more than their attempts.
    """
    r = np.load(skills / "rows.npz")
    g = sk.Games(*(r[k] for k in ("player", "day", "season", "playoffs", "opponent", "poss", "age", "traits")))  # fmt: skip
    s = sk.Stat(r["n_three_pct"], r["d_three_pct"], True)
    z = {
        k: {"rate": near["rate"][k], "league": near["league"][k]} for k in ("three_rate", "ft_pct")
    }
    lg = near["league"]["three_pct"]
    n, e = (np.nan_to_num(v) for v in sk.expected(s, lg, np.zeros(len(lg))))
    m = sk.Matrix(g, np.ones(len(lg), dtype=bool))
    top, base = m.sums((n, e), 1e4, FT_LIFE)
    volume = np.exp(first_against(z["three_rate"], False))
    form = np.nan_to_num(np.column_stack([np.ones(len(lg)), first_against(z["ft_pct"], True), volume]))  # fmt: skip
    pull = FT_PULL / (base + FT_PULL)
    own = top / (base + FT_PULL)
    at = np.flatnonzero(s.held & ~np.isnan(lg) & (g.season >= SPM_SEASONS[0]) & (g.season < SPM_SEASONS[-1] + 1))  # fmt: skip
    weight = s.d[at] / (1 + base[at] / FT_PULL)
    x = pull[at, None] * form[at]
    heavy = (x * weight[:, None]).T
    beta = np.linalg.solve(heavy @ x + np.eye(3), heavy @ (s.n[at] / s.d[at] - lg[at] - own[at]))
    return lg + own + pull * (form @ beta), lg


def first_against(z: dict[str, np.ndarray], share: bool) -> np.ndarray:
    a, b = z["rate"], z["league"]
    if share:
        return np.asarray(np.nan_to_num(a - b))
    return np.asarray(np.nan_to_num(np.clip(np.log(np.maximum(a, 1e-6) / np.maximum(b, 1e-6)), -3, 3)))  # fmt: skip


def clocked(job: tuple[str, Path]) -> tuple[np.ndarray, np.ndarray]:
    """A skill with EPM's memory and pull, before each game, and the league's level.

    Games are measured against the league of their day. The pull goes to a weakened version of what
    players of his size, position and experience did up to 2022-23. Only shares move with age.
    """
    stat, skills = job
    r = np.load(skills / "rows.npz")
    g = sk.Games(*(r[k] for k in ("player", "day", "season", "playoffs", "opponent", "poss", "age", "traits")))  # fmt: skip
    share = stat.endswith("pct")
    if stat == "points":
        n, d = 2 * r["n_two_pct"] + 3 * r["n_three_pct"] + r["n_ft_pct"], r["d_two_rate"]
        s = sk.Stat(np.where(np.nan_to_num(d) > 0, np.nan_to_num(n), np.nan), d, False)
    else:
        s = sk.Stat(r[f"n_{stat}"], r[f"d_{stat}"], share)
    lg = sk.league(g, s)
    usual = np.zeros(len(lg)) if share else np.ones(len(lg))
    days, played, pull, level, slope = CLOCKS[stat]
    p = sk.prepare(g, s, lg, usual, SPM_SEASONS[-1] + 1)
    if share:
        (n, e), now, mean = (p.n, p.e), p.now, level + slope * p.mean
    else:
        n, e = sk.expected(s, lg, usual)
        now, mean = np.nan_to_num(lg), np.exp(level) * np.maximum(p.mean, 1e-6) ** slope
    m = sk.Matrix(g, np.ones(len(lg), dtype=bool))
    top, base = m.sums((np.nan_to_num(n), np.nan_to_num(e)), days, played)
    return sk.forecast(top, base, pull, mean, now, share), lg


def features(skills: Path, out: Path) -> None:
    kinds: dict[str, dict[str, np.ndarray]] = {"rate": {}, "league": {}}
    for s in first.ALL:
        with np.load(skills / f"skill-{s}.npz") as z:
            kinds["rate"][s], kinds["league"][s] = z["rate"], z["league"]
    none = np.isnan(kinds["rate"]["two_rate"])
    with ProcessPoolExecutor(6) as pool:
        for s, made in zip(CLOCKS, pool.map(clocked, [(s, skills) for s in CLOCKS]), strict=True):
            if np.isnan(made[0][~none]).any():
                raise ValueError(f"{s} is empty where a player has a history")
            kinds["rate"][s], kinds["league"][s] = made
    kinds["rate"]["three_pct"], _ = three_pct(skills, kinds)
    r = np.load(skills / "rows.npz")
    x = s2.features(kinds["rate"], kinds["league"], s2.playing_time(r["player"], r["m"]))
    age = (r["age"] - 27) / 5
    # A linear model in the skills EPM shows: shares by themselves, usage and points
    a, b = kinds["rate"], kinds["league"]
    shares = [100 * (a[k] - b[k]) for k in ("two_pct", "three_pct", "ft_pct")]
    use = [100 * (v["two_rate"] + v["three_rate"] + 0.44 * v["ft_rate"] + v["turnovers"]) for v in (a, b)]  # fmt: skip
    x = np.column_stack([x, r["traits"][:, 0], r["traits"][:, 2], age, age**2, *shares, use[0] - use[1], 100 * (a["points"] - b["points"])])  # fmt: skip
    where = {}
    for s in ("rim_rate", "rim_pct", "mid_rate", "mid_pct"):
        with np.load(skills / f"skill-{s}.npz") as z:
            where[s] = z["rate"], z["league"]
    for k in ("rim", "mid"):
        (n, usual), (p, level) = where[f"{k}_rate"], where[f"{k}_pct"]
        x = np.column_stack([x, 100 * (n - usual), 200 * n * (p - level)])
    x[none] = 0
    late = (r["season"] >= TRACK_SEASONS[0]) & ~none
    if np.isnan(x[late]).any() or (x[late].std(0) < 1e-9).any():
        raise ValueError("a feature is empty")
    out.mkdir(parents=True, exist_ok=True)
    np.savez(out / "three.npz", rate=kinds["rate"]["three_pct"])
    np.save(out / "x.npy", np.nan_to_num(x))
    (out / "rows.npz").unlink(missing_ok=True)
    (out / "rows.npz").symlink_to(skills / "rows.npz")


def sums(out: Path) -> None:
    """Each player's features of a season, weighted by possessions."""
    r, x = np.load(out / "rows.npz"), np.load(out / "x.npy", mmap_mode="r")
    save = {}
    for season in SPM_SEASONS:
        at = np.flatnonzero((r["season"] == season) & (r["m"] > 0))
        ids, who = np.unique(r["player"][at], return_inverse=True)
        poss = r["poss"][at]
        save[f"ids {season}"], save[f"base {season}"] = ids, np.bincount(who, poss)
        save[f"top {season}"] = np.column_stack([np.bincount(who, v) for v in (np.asarray(x[at]) * poss[:, None]).T])  # fmt: skip
    np.savez(out / "seasons.npz", **save)


# --- SPM ---------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Form:
    """How one side's prior is made."""

    use: str = "box"
    window: int = 0  # seasons in a label; 0 for all
    pull: float = 4000.0
    lucky: float = 0.0  # share of shooting luck taken out of the labels
    box: float = 0.03
    track: float = 0.03
    blend: float = 0.5  # weight of the tracking model
    size: float = 1.0  # the prior's scale
    even: float = 1.0  # power of a player's possessions in the regression
    guards: str = "all"  # which tracking the second model of defense has
    fresh: bool = False  # that model starts from nothing, not from the box model
    late_window: int = 0
    late_pull: float = 4000.0
    late_lucky: float = 0.0


POINTS = (NAMES.index("points"),)
USES = {"box": BOX, "box and points": BOX + POINTS, "box, points and movement": BOX + POINTS + MOVES, "box, points and shots": BOX + POINTS + SHOTS, "box and body": BOX + BODY, "box and movement": BOX + MOVES, "box and shots": BOX + SHOTS,
        "box, movement and body": BOX + MOVES + BODY, "box, shots and body": BOX + SHOTS + BODY,
        "plain and body": BOX[3:] + PLAIN + BODY, "box, shots and movement": BOX + SHOTS + MOVES,
        "all but plain": BOX + SHOTS + MOVES + BODY, "all": BOX + MOVES + BODY + PLAIN + SHOTS}  # fmt: skip


WATCH = {"all": GUARDS, "without matchups": GUARDS[:-3], "rim and hustle": GUARDS[:5], "rim": GUARDS[:2],
         "rim and matchups": GUARDS[:2] + GUARDS[-3:]}  # fmt: skip


class Bench:
    def __init__(self, labels: Path, out: Path) -> None:
        self.whole = {}
        for s in SPM_SEASONS:
            with np.load(labels / f"season-{s}.npz") as z:
                self.whole[s] = sp.Season(z["players"], z["gram"], z["right"])
        self.z = dict(np.load(out / "seasons.npz"))
        self.label = lru_cache(None)(lambda a, b, pull: sp.label([self.whole[s] for s in range(a, b + 1)], pull))  # fmt: skip
        self.rows = lru_cache(None)(self._rows)

    def _rows(self, a: int, b: int, pull: float, side: int, even: float) -> sp.Rows:
        players, value, mass = self.label(a, b, pull)
        span = range(a, b + 1)
        ids, who = np.unique(np.concatenate([self.z[f"ids {s}"] for s in span]), return_inverse=True)  # fmt: skip
        top = np.concatenate([self.z[f"top {s}"] for s in span])
        base = np.bincount(who, np.concatenate([self.z[f"base {s}"] for s in span]))
        x = np.column_stack([np.bincount(who, v) for v in top.T]) / np.maximum(base, 1e-9)[:, None]
        _, i, j = np.intersect1d(players, ids, return_indices=True)
        return sp.rows(x[j], value[side, i], mass[side, i] ** even)

    def fit(self, c: Form, side: int) -> np.ndarray:
        """What each feature is worth on one side."""

        def part(seasons: range, use: tuple[int, ...], ridge: float, start: np.ndarray | None,
                 window: int, pull: float, lucky: float) -> np.ndarray:  # fmt: skip
            a, b = seasons[0], seasons[-1]
            spans = [(a, b)] if window == 0 else [(max(a, e - window + 1), e) for e in range(min(a + window - 1, b), b + 1)]  # fmt: skip
            some, at = [], np.array(use)
            mix = np.array([1 - lucky, lucky, 0.0])
            for span in spans:
                p = self.rows(*span, pull, side, c.even)
                some.append(sp.Rows(p.weight, p.mean[at], p.gram[np.ix_(at, at)], p.right[at] @ mix[:, None]))  # fmt: skip
            out = np.zeros(len(NAMES))
            out[at] = sp.spm(some, ridge, None if start is None else start[at, None])[:, 0]
            return out

        box = part(SPM_SEASONS, USES[c.use], c.box, None, c.window, c.pull, c.lucky)
        if side == 0 or c.blend == 0:
            return c.size * box
        late = part(TRACK_SEASONS, USES[c.use] + WATCH[c.guards], c.track, None if c.fresh else box,
                    c.late_window, c.late_pull, c.late_lucky)  # fmt: skip
        return c.size * ((1 - c.blend) * box + c.blend * late)


# --- Mornings ----------------------------------------------------------------------------------------


def boards(exports: Path) -> dict[int, tuple[str, pd.DataFrame]]:
    out = {}
    for folder in ("structure", "live-version"):
        for f in sorted((exports / folder).glob("*.csv")):
            d = pd.Timestamp(f.stem[-10:])
            if pd.Timestamp("2023-10-25") <= d <= pd.Timestamp("2024-06-18") or d.year == 2026:
                e = pd.read_csv(f, usecols=["nba_id", "p_mpg", "oepm", "depm"]).dropna()
                out[(d - EPOCH).days] = folder, e.set_index("nba_id")
    return out


def carry(job: tuple[Path, Path, Path, float]) -> None:
    """For every file: each feature carried through the RAPM, and what possessions alone say."""
    upstream, exports, out, life = job
    sp.targets = implied.lucky  # the replay reads its targets through this name
    k = len(NAMES)
    play = rp.Replay(upstream, out, {}, life, 2027)
    files = boards(exports)
    todo, rows = sorted(files), {}
    for _, day, *_ in play.days():
        while todo and day >= todo[0]:
            when = todo.pop(0)
            folder, e = files[when]
            if day - when > 9:
                continue  # the file after the 2024 finals: the next game is in October
            n, c = play.rapm.n, sp.CONTEXT
            spot = np.searchsorted(play.key, play.ids * 100_000 + day, side="right") - 1
            known = (spot >= 0) & (play.r["player"][spot] == play.ids)
            x = np.zeros((n, k))
            x[:-1] = np.asarray(play.x[spot]) * known[:, None]
            mu = np.zeros((2 * n, 2 * k))
            mu[:n, :k], mu[n:, k:] = x, x
            at = np.searchsorted(play.ids, e.index.to_numpy())
            ok = play.ids[np.minimum(at, len(play.ids) - 1)] == e.index.to_numpy()
            at, e = at[ok], e[ok]
            gram = play.rapm.gram
            mass = np.diag(gram)
            seen = np.flatnonzero(mass > 1e-6)
            right = np.column_stack([play.rapm.right, -gram[:, c:] @ mu])[seen]
            for _, pull, thin in (v for v in RAPMS if v[0] == life):
                soft = 1 / (1 + thin * sp.THIN / (mass[c:].reshape(2, n).mean(0) + sp.THIN))
                part = gram[np.ix_(seen, seen)]
                part[np.diag_indices(len(seen))] += np.r_[np.full(c, 1e-6), pull * soft, pull * soft][seen]  # fmt: skip
                lower = np.linalg.cholesky(part)
                found = solve_triangular(lower, solve_triangular(lower, right, lower=True), lower=True, trans="T")  # fmt: skip
                if not np.allclose(part @ found, right, rtol=1e-6, atol=1e-6 * np.abs(right).max()):
                    raise ArithmeticError("the solution does not satisfy its equations")
                beta = np.zeros((len(mass), right.shape[1]))
                beta[seen] = found
                beta = beta[c:]
                beta[:, 3:] += mu
                about = np.column_stack([np.full(len(at), when), e.index, e.p_mpg, e.oepm, e.depm])
                rows.setdefault((folder, pull, thin), []).append(np.column_stack([about, beta[at], beta[n + at]]))  # fmt: skip
        if not todo:
            break
    np.savez(out / f"carried-{life:g}.npz", **{f"{f} {p:g} {t:g}": np.concatenate(v).astype(np.float32) for (f, p, t), v in rows.items()})  # fmt: skip


def rated(z: np.ndarray, side: int, attack: np.ndarray, defend: np.ndarray) -> np.ndarray:
    """One side's ratings of the players in ``z`` from both sides' weights."""
    k = len(NAMES)
    m = 3 + 2 * k
    b = z[:, 5 + side * m : 5 + (side + 1) * m]
    out: np.ndarray = b[:, :3] @ np.array(implied.TARGETS[TARGET["defense" if side else "offense"]]) + b[:, 3:] @ np.r_[attack, defend]  # fmt: skip
    return out


def agreement(a: np.ndarray, b: np.ndarray, w: np.ndarray) -> dict[str, float]:
    c = np.cov(np.vstack([a, b]), aweights=w)
    gap = np.average(a - b, weights=w)
    return {"r": float(c[0, 1] / np.sqrt(c[0, 0] * c[1, 1])), "spread": float(np.sqrt(c[0, 0] / c[1, 1])),
            "mean": float(gap), "miss": float(np.sqrt(np.average((a - b - gap) ** 2, weights=w)))}  # fmt: skip


def loaded(out: Path, folder: str) -> dict[tuple[float, float, float], np.ndarray]:
    made = {}
    for life in sorted({v[0] for v in RAPMS}):
        with np.load(out / f"carried-{life:g}.npz") as f:
            for v in RAPMS:
                if v[0] == life:
                    made[v] = f[f"{folder} {v[1]:g} {v[2]:g}"].astype(float)
    return made


PULLS = (500.0, 1000.0, 2000.0, 4000.0, 8000.0, 16_000.0, 32_000.0)
RIDGES = (0.0003, 0.001, 0.003, 0.01, 0.03, 0.1, 0.3, 1.0)
GRIDS: dict[str, tuple[Any, ...]] = {
    "use": tuple(USES), "window": (0, 3, 5, 8), "pull": PULLS, "lucky": (0.0, 0.5, 1.0), "box": RIDGES,
    "size": (0.7, 0.8, 0.9, 1.0, 1.1, 1.2, 1.35, 1.5), "even": (0.0, 0.25, 0.5, 0.75, 1.0),
}  # fmt: skip
MORE: dict[str, tuple[Any, ...]] = {
    "blend": (0.0, 0.25, 0.5, 0.75, 1.0), "track": RIDGES, "guards": tuple(WATCH), "fresh": (False, True),
    "late_window": (0, 1, 2, 3), "late_pull": PULLS, "late_lucky": (0.0, 0.5, 1.0),
}  # fmt: skip
STARTS = 8


def descend(job: tuple[Path, Path, str, int, Form | None]) -> tuple[float, Form, tuple[float, float, float]]:  # fmt: skip
    """From a random start, one setting after the other; offense is given when defense is searched."""
    labels, out, side, seed, offense = job
    bench, z = Bench(labels, out), loaded(out, "structure")
    i, grids = int(side == "defense"), GRIDS | (MORE if side == "defense" else {})
    rng = np.random.default_rng([1047, i, seed])
    form = Form(**{k: v[rng.integers(len(v))] for k, v in grids.items()} | ({} if i else {"blend": 0.0}))  # fmt: skip
    fit = lru_cache(None)(bench.fit)
    other = fit(offense, 0) if offense else np.zeros(len(NAMES))

    @lru_cache(None)
    def miss(f: Form, v: tuple[float, float, float]) -> float:
        t, w = z[v], fit(f, i)
        made = rated(t, i, other if i else w, w if i else other)
        return agreement(made, t[:, 3 + i], t[:, 2])["miss"]

    rapm = RAPMS[rng.integers(len(RAPMS))]
    while True:
        before = miss(form, rapm)
        for name, values in grids.items():
            form = min((form, *(replace(form, **{name: q}) for q in values)), key=lambda f: miss(f, rapm))  # noqa: B023  # fmt: skip
        rapm = min((rapm, *(v for v in RAPMS if v[0] == 300.0)), key=lambda v: miss(form, v))  # noqa: B023
        if miss(form, rapm) > before - 1e-4:
            return miss(form, rapm), form, rapm


def search(labels: Path, out: Path) -> dict[str, Any]:
    """The structure closest to EPM on the 2023-24 files, by the distance left after the mean."""
    said: dict[str, Any] = {}
    offense = None
    with ProcessPoolExecutor(4) as pool:
        for side in ("offense", "defense"):
            tried = sorted(pool.map(descend, [(labels, out, side, k, offense) for k in range(STARTS)]), key=lambda t: t[0])  # fmt: skip
            miss, form, rapm = tried[0]
            offense = form
            said[side] = {"form": asdict(form), "rapm": rapm, "miss": miss, "all starts": [t[0] for t in tried]}  # fmt: skip
    (out / "search.json").write_text(json.dumps(said, indent=1))
    return said


def chosen(labels: Path, out: Path) -> tuple[np.ndarray, np.ndarray, dict[str, tuple[float, float, float]]]:  # fmt: skip
    said, bench = json.loads((out / "search.json").read_text()), Bench(labels, out)
    a, d = (bench.fit(Form(**said[s]["form"]), i) for i, s in enumerate(("offense", "defense")))
    return a, d, {s: tuple(said[s]["rapm"]) for s in said}  # type: ignore[misc]


def agree(labels: Path, out: Path) -> dict[str, Any]:
    a, d, rapm = chosen(labels, out)
    said: dict[str, Any] = {}
    for folder in ("structure", "live-version"):
        z = loaded(out, folder)
        made, w = [], z[RAPMS[0]][:, 2]
        for i, side in enumerate(("offense", "defense")):
            t = z[rapm[side]]
            made.append((rated(t, i, a, d), t[:, 3 + i]))
            said[f"{folder}, {side}"] = agreement(*made[-1], w)
        said[f"{folder}, total"] = agreement(made[0][0] + made[1][0], made[0][1] + made[1][1], w)
        said[f"{folder}, players and dates"] = len(w)
    (out / "agree.json").write_text(json.dumps(said, indent=1))
    return said


def solved(job: tuple[Path, Path, Path, int]) -> int:
    """Every listed player's offense and defense on every game day of a season."""
    upstream, labels, out, season = job
    sp.targets = implied.lucky
    a, d, rapm = chosen(labels, out)
    (life, *one), (other, *two) = rapm["offense"], rapm["defense"]
    if life != other:
        raise ValueError("both sides need one memory")
    play = rp.Replay(upstream, out, {}, life, season)
    r = play.r
    made = np.full((len(r["player"]), 2), np.nan)
    order = np.argsort(r["day"], kind="stable")
    day_of = r["day"][order]
    for now, day, *_ in play.days():
        if now != season:
            continue
        spot = np.searchsorted(play.key, play.ids * 100_000 + day, side="right") - 1
        known = (spot >= 0) & (r["player"][spot] == play.ids)
        x = np.asarray(play.x[spot]) * known[:, None]
        mu = np.zeros((2, play.rapm.n))
        mu[:, :-1] = x @ a, x @ d
        o = play.rapm.solve(mu.ravel(), one[0], one[0], one[1], [implied.TARGETS[TARGET["offense"]]])  # fmt: skip
        e = play.rapm.solve(mu.ravel(), two[0], two[0], two[1], [implied.TARGETS[TARGET["defense"]]])  # fmt: skip
        at = order[np.searchsorted(day_of, day) : np.searchsorted(day_of, day, side="right")]
        who = play.number[at]
        c = sp.CONTEXT
        made[at] = np.column_stack([o[c:, 0].reshape(2, -1)[0, who], e[c:, 0].reshape(2, -1)[1, who]])  # fmt: skip
    np.save(out / f"daily-{season}.npy", made[r["season"] == season])
    return season


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--seasons", type=int, nargs="+", default=[2022, 2023, 2024, 2027])
    parser.add_argument("mode", choices=("skills", "sums", "carry", "search", "agree", "daily"))
    for name in ("upstream", "skills", "labels", "exports", "out"):
        parser.add_argument(name, type=Path)
    a = parser.parse_args()
    if a.mode == "skills":
        features(a.skills, a.out)
    elif a.mode == "sums":
        sums(a.out)
    elif a.mode == "carry":
        with ProcessPoolExecutor(2) as pool:
            list(pool.map(carry, [(a.upstream, a.exports, a.out, v) for v in sorted({r[0] for r in RAPMS})]))  # fmt: skip
    elif a.mode == "daily":
        with ProcessPoolExecutor(4) as pool:
            for s in pool.map(solved, [(a.upstream, a.labels, a.out, s) for s in a.seasons]):
                print(s, flush=True)
    else:
        said = search(a.labels, a.out) if a.mode == "search" else agree(a.labels, a.out)
        for k, v in said.items():
            print(k, {i: round(j, 4) if isinstance(j, float) else j for i, j in v.items()} if isinstance(v, dict) else v)  # fmt: skip


if __name__ == "__main__":
    main()
