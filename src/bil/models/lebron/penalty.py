"""Experimental: sample-size-independent ridge penalty and decoupled level (#381).

#317 follows S8's α = λ·n/2, where n is the window's (weighted) possessions. In a
growing as-of window the penalty therefore grows with n: early-season fits barely
shrink toward the box prior, and late-season fits shrink more than the selection
supports. A Bayesian (MAP) ridge instead fixes α, the prior precision relative to the
noise, independent of n. #381 asks whether a fixed α forecasts development
possessions better, including the first two weeks of each season, and whether the
possession level should come from recent scoring instead of the 10-year window.

Everything here uses development rows (before 2023-07-01) only. Values are chosen on
earlier development seasons and compared on later ones. The #317 reference (α = λ·n/2)
is unchanged (project plan rule 3).

The fits are exact ridge solves on the window's active columns: the intercept is
eliminated by weighted centering and one Cholesky factorization per α serves both
targets. `test_lebron_penalty.py` checks them against `rapm.fit_window`.
"""

from __future__ import annotations

import argparse
import json
import time
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import scipy.linalg  # type: ignore[import-untyped]
from numpy.typing import NDArray

from bil.models.lebron import rapm
from bil.models.lebron.validation import load_keyed_rows
from bil.models.rapm.multiseason import paired_delta, verdict

FloatArray = NDArray[np.float64]
IntArray = NDArray[np.int64]

VERSION = "lebron-penalty-issue-381-v1"
FIXED_ALPHAS = (30.0, 100.0, 300.0, 1000.0, 3000.0, 10000.0, 30000.0, 100000.0)
SCALED_LAMBDAS = rapm.LAMBDAS
EARLY_DAYS = (0, 1, 3, 7, 14)  # cutoffs this many days after the season's first game day
STEP_DAYS = 14
LEVELS = ("window", "recent:30", "recent:90", "recent:365")
HALF_LIVES = rapm.HALF_LIVES
FROZEN = {"classic": 0.1, "2026": 0.025}  # #317's λ (identical for every target)
SELECT = {
    "classic": (2005, 2006, 2007, 2008, 2009, 2010, 2012, 2014, 2015, 2016, 2018, 2019),
    "2026": (2014, 2015, 2016, 2018, 2019),
}
TEST = (2020, 2021, 2022)
VARIANT = rapm.VARIANTS["A"]  # offense from the shooter fit, defense from the team fit


# --- Exact ridge solves -----------------------------------------------------------------------


@dataclass
class Window:
    """Weighted, intercept-centered normal equations of one window's active columns."""

    cols: IntArray  # active columns of the 2m player block
    gram: FloatArray
    xbar: FloatArray
    sumw: float
    matrix: Any  # active-column CSR rows of the window
    weights: FloatArray


def window(rows: rapm.Rows, index: IntArray, weights: FloatArray) -> Window:
    x = rows.design.players[index]
    used = np.flatnonzero(np.bincount(x.indices, minlength=x.shape[1]) > 0).astype(np.int64)
    xa = x[:, used].tocsc()
    weighted = xa.multiply(weights[:, None]).tocsc()
    gram = np.asarray((xa.T @ weighted).toarray(), dtype=np.float64)
    s = np.asarray(xa.T @ weights, dtype=np.float64).ravel()
    sumw = float(weights.sum())
    gram -= np.outer(s, s) / sumw
    return Window(used, gram, s / sumw, sumw, xa.tocsr(), weights)


def solve(
    win: Window, responses: Mapping[str, FloatArray], alphas: Sequence[float]
) -> dict[float, dict[str, tuple[FloatArray, float]]]:
    """Ridge effects on the active columns and the intercept, per α and response."""
    rhs, means = [], []
    for r in responses.values():
        mean = float(win.weights @ r) / win.sumw
        rhs.append(np.asarray(win.matrix.T @ (win.weights * (r - mean)), dtype=np.float64))
        means.append(mean)
    b = np.column_stack(rhs)
    out: dict[float, dict[str, tuple[FloatArray, float]]] = {}
    eye = np.eye(len(win.cols))
    for alpha in alphas:
        factor = scipy.linalg.cho_factor(win.gram + alpha * eye, check_finite=False)
        beta = scipy.linalg.cho_solve(factor, b, check_finite=False)
        out[alpha] = {
            name: (beta[:, j], means[j] - float(win.xbar @ beta[:, j]))
            for j, name in enumerate(responses)
        }
    return out


def ratings(
    rows: rapm.Rows,
    index: IntArray,
    weights: FloatArray,
    po: FloatArray,
    pd: FloatArray,
    alphas: Sequence[float],
    clock: str = "asof",
) -> Iterator[tuple[float, FloatArray, FloatArray]]:
    """Variant A ratings per α, centered on window exposure as #318's `Rater` does."""
    m = rows.design.size
    prior = np.concatenate([po, pd])
    off_t, def_t = VARIANT
    if index.size == 0:
        for alpha in alphas:
            yield alpha, po.copy(), pd.copy()
        return
    win = window(rows, index, weights)
    offset = np.asarray(rows.design.players[index] @ prior, dtype=np.float64)
    responses = {t: rows.y[f"{t}:{clock}"][index] - offset for t in (off_t, def_t)}
    exposure = np.asarray(weights @ rows.design.on_court[index], dtype=np.float64).ravel()
    for alpha, fits in solve(win, responses, alphas).items():
        effects = {}
        for t, (beta, _) in fits.items():
            full = np.zeros(2 * m)
            full[win.cols] = beta
            effects[t] = prior + full
        o = rapm.centered(effects[off_t][:m], exposure[:m])
        d = rapm.centered(effects[def_t][m:], exposure[m:])
        yield alpha, o, d


# --- Development forecasts --------------------------------------------------------------------


def cutoffs(rows: rapm.Rows, season: int) -> list[int]:
    """Early-season cutoffs, then every two weeks, all before 2023-07-01."""
    days = rows.day[rows.season == season]
    if days.size == 0:
        return []
    first, last = int(days.min()), int(days.max())
    out = [first + k for k in EARLY_DAYS]
    nxt = first + EARLY_DAYS[-1] + STEP_DAYS
    while nxt <= last:
        out.append(nxt)
        nxt += STEP_DAYS
    end = rapm.DEV_END.toordinal()
    return [c for c in out if c <= last and c < end]


def holdouts(
    rows: rapm.Rows, playoff: NDArray[np.bool_], season: int
) -> list[tuple[int, IntArray]]:
    """Each cutoff with its regular-season rows up to the next cutoff: every
    regular-season development possession is scored exactly once."""
    cuts = cutoffs(rows, season)
    end = rapm.DEV_END.toordinal()
    out = []
    for i, c in enumerate(cuts):
        nxt = cuts[i + 1] if i + 1 < len(cuts) else end
        mask = (rows.season == season) & (rows.day >= c) & (rows.day < min(nxt, end)) & ~playoff
        hold = np.flatnonzero(mask).astype(np.int64)
        if hold.size:
            out.append((c, hold))
    return out


def level(rows: rapm.Rows, kind: str, index: IntArray, weights: FloatArray, cutoff: int) -> float:
    """`window`: #318's level (the fit window's weighted mean; decayed 365-day fallback).
    `recent:h`: a decayed mean of all earlier rows with half-life h days, any season."""
    if kind == "window" and index.size:
        return float(np.average(rows.y["none:asof"][index], weights=weights))
    h = 365.0 if kind == "window" else float(kind.split(":")[1])
    back, w = rapm.decay(rows, cutoff, h)
    return float(np.average(rows.y["none:asof"][back], weights=w)) if back.size else float("nan")


@dataclass
class Scored:
    """Held-out truth, level-free predictions per arm and each level, row-aligned."""

    y: list[FloatArray]
    game: list[NDArray[np.str_]]
    day: list[IntArray]  # days since the season's first game
    base: dict[str, list[FloatArray]]
    levels: dict[str, list[FloatArray]]


class Preds(Mapping[str, FloatArray]):
    """`<arm>|<level>` predictions, built on demand from bases and levels."""

    def __init__(self, base: dict[str, FloatArray], levels: dict[str, FloatArray]) -> None:
        self.base, self.levels = base, levels

    def __getitem__(self, key: str) -> FloatArray:
        arm, kind = key.split("|")
        return self.base[arm] + self.levels[kind]

    def __iter__(self) -> Iterator[str]:
        return (f"{a}|{k}" for a in self.base for k in self.levels)

    def __len__(self) -> int:
        return len(self.base) * len(self.levels)

    def subset(self, mask: NDArray[np.bool_]) -> Preds:
        return Preds(
            {k: v[mask] for k, v in self.base.items()}, {k: v[mask] for k, v in self.levels.items()}
        )


def arrays(scored: Scored) -> tuple[FloatArray, IntArray, IntArray, Preds]:
    game = np.unique(np.concatenate(scored.game), return_inverse=True)[1].astype(np.int64)
    preds = Preds(
        {k: np.concatenate(v) for k, v in scored.base.items()},
        {k: np.concatenate(v) for k, v in scored.levels.items()},
    )
    return np.concatenate(scored.y), game, np.concatenate(scored.day), preds


def forecast(
    rows: rapm.Rows,
    game_id: NDArray[np.str_],
    playoff: NDArray[np.bool_],
    priors: rapm.PriorTable,
    config: str,
    seasons: Sequence[int],
    half_life: float,
    levels: Sequence[str] = LEVELS,
    log: bool = True,
    fixed_alphas: Sequence[float] = FIXED_ALPHAS,
    scaled_lambdas: Sequence[float] = SCALED_LAMBDAS,
) -> Scored:
    """Predictions for every arm on every held-out regular-season possession.

    Arms: `prior` (box prior only), `fixed:<α>` for α in ``fixed_alphas`` and `scaled:<λ>`
    (α = λ·Σw/2) for λ in ``scaled_lambdas``, each with every level in `levels` as
    `<arm>|<level>`."""
    tracker = rapm.AsofPriors(priors, rows.design, config)
    out = Scored([], [], [], {}, {})
    for season in seasons:
        started = time.perf_counter()
        first = int(rows.day[rows.season == season].min())
        for cutoff, hold in holdouts(rows, playoff, season):
            po, pd = tracker.at(cutoff, season)
            if config == "classic":
                index = rapm.season_window(rows, season, cutoff)
                weights = np.ones(index.size)
            else:
                index, weights = rapm.decay(rows, cutoff, half_life)
            lv = {k: level(rows, k, index, weights, cutoff) for k in levels}
            arms: dict[str, tuple[FloatArray, FloatArray]] = {"prior": (po, pd)}
            sumw = float(weights.sum())
            scaled = {lam * sumw / 2: lam for lam in scaled_lambdas}
            for alpha, o, d in ratings(rows, index, weights, po, pd, [*fixed_alphas, *scaled]):
                if alpha in fixed_alphas:
                    arms[f"fixed:{alpha:g}"] = (o, d)
                if alpha in scaled:
                    arms[f"scaled:{scaled[alpha]:g}"] = (o, d)
            if index.size == 0:  # no fit: every arm is the prior, as in #318
                for alpha in fixed_alphas:
                    arms[f"fixed:{alpha:g}"] = (po, pd)
                for lam in scaled_lambdas:
                    arms[f"scaled:{lam:g}"] = (po, pd)
            out.y.append(rows.y["none:asof"][hold])
            out.game.append(game_id[hold])
            out.day.append((rows.day[hold] - first).astype(np.int64))
            for name, (o, d) in arms.items():
                out.base.setdefault(name, []).append(rapm.predict_rows(rows, hold, o, d, 0.0))
            for k in levels:
                out.levels.setdefault(k, []).append(np.full(hold.size, lv[k]))
        if log:
            print(f"{config} {season}: {time.perf_counter() - started:.0f}s", flush=True)
    return out


def mse_table(
    y: FloatArray, pred: Mapping[str, FloatArray], mask: NDArray[np.bool_]
) -> dict[str, float]:
    return {k: round(float(np.mean((y[mask] - pred[k][mask]) ** 2)), 3) for k in pred}


def choose(table: Mapping[str, float], family: str, level_kind: str) -> str:
    names = [k for k in table if k.startswith(family + ":") and k.endswith("|" + level_kind)]
    return min(names, key=lambda k: table[k])


def compare(
    y: FloatArray, game: IntArray, pred: Mapping[str, FloatArray], a: str, b: str
) -> dict[str, Any]:
    out = paired_delta(y, pred[a], pred[b], {"game": game})
    out["verdict"] = verdict(out)
    return {k: (round(v, 4) if isinstance(v, float) else v) for k, v in out.items()} | {
        "ci95_game": [round(x, 4) for x in out["ci95_game"]]
    }


def evaluate(selected: Scored, tested: Scored, config: str) -> dict[str, Any]:
    """Choose on the selection seasons, compare on the test seasons."""
    ys, _, ds, ps = arrays(selected)
    table = mse_table(ys, ps, np.ones(ys.size, dtype=bool))
    pick = {
        "fixed": choose(table, "fixed", "window"),
        "scaled": choose(table, "scaled", "window"),
    }
    best_level = min(LEVELS, key=lambda k: table[pick["fixed"].split("|")[0] + "|" + k])
    yt, gt, dt, pt = arrays(tested)
    early = dt <= EARLY_DAYS[-1]
    frozen = f"scaled:{FROZEN[config]:g}|window"
    fixed_level = pick["fixed"].split("|")[0] + "|" + best_level
    contrasts = {
        "fixed_minus_frozen": compare(yt, gt, pt, pick["fixed"], frozen),
        "fixed_minus_reselected_scaled": compare(yt, gt, pt, pick["fixed"], pick["scaled"]),
        "reselected_scaled_minus_frozen": compare(yt, gt, pt, pick["scaled"], frozen),
        "frozen_minus_prior": compare(yt, gt, pt, frozen, "prior|window"),
        "level_change_for_fixed": compare(yt, gt, pt, fixed_level, pick["fixed"]),
    }
    early_contrasts = {
        "fixed_minus_frozen_days_0_14": compare(
            yt[early], gt[early], pt.subset(early), pick["fixed"], frozen
        ),
    }
    return {
        "selection": {
            "seasons": list(SELECT[config]),
            "possessions": int(ys.size),
            "mse": table,
            "mse_days_0_14": mse_table(ys, ps, ds <= EARLY_DAYS[-1]),
            "picks": pick,
            "level_for_fixed": best_level,
        },
        "test": {
            "seasons": list(TEST),
            "possessions": int(yt.size),
            "early_possessions": int(early.sum()),
            "mse": {k: v for k, v in mse_table(yt, pt, np.ones(yt.size, dtype=bool)).items()
                    if k in {frozen, pick["fixed"], pick["scaled"], fixed_level, "prior|window"}},
            "mse_days_0_14": {k: v for k, v in mse_table(yt, pt, early).items()
                              if k in {frozen, pick["fixed"], pick["scaled"], "prior|window"}},
            "contrasts": contrasts,
            "contrasts_days_0_14": early_contrasts,
        },
    }  # fmt: skip


def deviation(
    rows: rapm.Rows, priors: rapm.PriorTable, season: int, day: int, alpha_fixed: float
) -> dict[str, Any]:
    """Max and RMS movement from the box prior for `classic` on a season's `day`, for the
    frozen λ·n/2 and the chosen fixed α (players with possessions in the window)."""
    first = int(rows.day[rows.season == season].min())
    cutoff = first + day
    po, pd = rapm.AsofPriors(priors, rows.design, "classic").at(cutoff, season)
    index = rapm.season_window(rows, season, cutoff)
    weights = np.ones(index.size)
    m = rows.design.size
    exposure = np.asarray(weights @ rows.design.on_court[index], dtype=np.float64).ravel()
    active = (exposure[:m] + exposure[m:]) > 0
    scaled = FROZEN["classic"] * float(weights.sum()) / 2
    out: dict[str, Any] = {"season": season, "day": day, "players": int(active.sum())}
    prior_total = rapm.centered(po, exposure[:m]) + rapm.centered(pd, exposure[m:])
    for name, alpha in (("frozen_scaled", scaled), ("fixed", alpha_fixed)):
        for a, o, d in ratings(rows, index, weights, po, pd, [alpha]):
            move = (o + d - prior_total)[active]
            out[name] = {
                "alpha": round(a, 1),
                "max_abs": round(float(np.abs(move).max()), 3),
                "rms": round(float(np.sqrt(np.mean(move**2))), 3),
            }
    return out


def run(data_root: Path, summary: Path, half_life_check: bool) -> dict[str, Any]:
    started = time.perf_counter()
    digests: dict[str, str] = {}
    keyed = load_keyed_rows(data_root, digests)
    rows = keyed.rows
    priors = rapm.PriorTable(data_root, digests)
    if int(np.max(rows.day[np.isin(rows.season, TEST)])) >= rapm.DEV_END.toordinal():
        raise RuntimeError("test seasons reach past the development cutoff")
    out: dict[str, Any] = {
        "version": VERSION,
        "provenance": "Development only (rows before 2023-07-01). Experimental (#381); the "
        "#317 reference keeps α = λ·n/2 (project plan rule 3).",
        "fixed_alphas": list(FIXED_ALPHAS),
        "scaled_lambdas": list(SCALED_LAMBDAS),
        "early_days": list(EARLY_DAYS),
        "step_days": STEP_DAYS,
        "inputs_sha256": dict(sorted(digests.items())),
        "configs": {},
    }
    half = 365.0
    for config in ("classic", "2026"):
        sel = forecast(rows, keyed.game_id, keyed.playoff, priors, config, SELECT[config], half)
        tst = forecast(rows, keyed.game_id, keyed.playoff, priors, config, TEST, half)
        out["configs"][config] = evaluate(sel, tst, config)
    alpha = float(out["configs"]["classic"]["selection"]["picks"]["fixed"].split("|")[0][6:])
    out["day_deviation_classic"] = [
        deviation(rows, priors, s, d, alpha) for s in TEST for d in (1, 3, 7, 14, 60, 150)
    ]
    if half_life_check:
        # Joint (α, half-life) check for 2026 on the selection seasons, with each level.
        grid: dict[str, Any] = {}
        for h in HALF_LIVES:
            sel = forecast(rows, keyed.game_id, keyed.playoff, priors, "2026", SELECT["2026"], h)
            ys, _, _, ps = arrays(sel)
            table = mse_table(ys, ps, np.ones(ys.size, dtype=bool))
            grid[f"{h:g}"] = {
                "best_fixed": {k: choose(table, "fixed", k) for k in LEVELS},
                "best_fixed_mse": {k: table[choose(table, "fixed", k)] for k in LEVELS},
                "frozen_mse": table[f"scaled:{FROZEN['2026']:g}|window"],
            }
        out["half_life_check_2026"] = grid
    out["runtime_seconds"] = round(time.perf_counter() - started, 1)
    summary.write_text(json.dumps(out, indent=1, allow_nan=False) + "\n")
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, default=Path("data"))
    parser.add_argument(
        "--summary", type=Path, default=Path("docs/research/lebron-penalty-v1.json")
    )
    parser.add_argument("--half-life-check", action="store_true")
    args = parser.parse_args()
    run(args.data_root, args.summary, args.half_life_check)


if __name__ == "__main__":
    main()
