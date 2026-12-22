"""Calibrated player stat lines from saved pregame rows (#792).

Rules: docs/research/m12-player-lines-v2-protocol.md. Means, spreads and percentile corrections
are refit weekly on games finished before the week's first game day. No market input.
"""

from __future__ import annotations

import argparse
import csv
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray
from scipy.special import gammaln  # type: ignore[import-untyped]

from bil.evaluation.m12_totals import mean_difference
from bil.evaluation.sub13_baseline import DEV, STRESS
from bil.evaluation.sub13_development import digest, write

FloatArray = NDArray[np.float64]
Rows = Mapping[str, NDArray[Any]]

STATS = ("pts", "reb", "ast", "fg3m", "stl", "blk", "tov", "pf")
TOP = {"pts": 90, "reb": 45, "ast": 35, "fg3m": 20, "stl": 14, "blk": 16, "tov": 18, "pf": 10}
PENALTIES = (30.0, 300.0, 3000.0)
HALF_LIFE_DAYS = 365.0
MIN_TRAIN = 5000
VACATED_SLATE = 20.0
TYPICAL_SCORING = 15.0  # points per 36 minutes; a round number, not an estimate
QUANTILES = (0.10, 0.25, 0.50, 0.75, 0.90)
MEANS = ("recent", "kalman", "environment", "redistribution")
SHAPES = ("poisson", "negbin", "recalibrated")
PIT_BINS = 20


def weeks_of(rows: Rows) -> list[NDArray[np.int64]]:
    """Row positions by season and Monday week, in date order."""
    key = rows["season"].astype(np.int64) * 10**7 + rows["week"]
    if (np.diff(key) < 0).any():
        raise ValueError("rows are out of date order")
    return np.split(np.arange(key.size), np.flatnonzero(np.diff(key)) + 1)


def trailing_level(rows: Rows, value: FloatArray) -> FloatArray:
    """Each week's mean of ``value`` over the previous 365 days of forecasts (NaN if none)."""
    out = np.full(value.size, np.nan)
    ok = np.isfinite(value)
    for idx in weeks_of(rows):
        first = rows["day"][idx[0]]
        past = ok & (rows["known"] < first) & (rows["day"] >= first - 365)
        if past.any():
            out[idx] = value[past].mean()
    return out


def adjustment_inputs(rows: Rows, stat: int) -> dict[str, FloatArray]:
    """Adjustment inputs per arm. Missing game forecasts count as average, so they add nothing."""
    m = rows["minutes"].astype(np.float64)
    basic = [np.ones(m.size), rows["uncertain"].astype(np.float64), (m - 24) / 12]
    pace, home, away, blow = rows["environment"].T
    own, other = np.where(rows["home"], home, away), np.where(rows["home"], away, home)

    def relative(v: FloatArray) -> FloatArray:
        return np.nan_to_num(v / trailing_level(rows, v) - 1.0) * 10.0

    swing = np.nan_to_num(blow - trailing_level(rows, blow)) * 10.0
    env = [relative(pace), relative(own), relative(other), swing * (m > 28)]
    scoring = rows["kalman"][:, STATS.index("pts")]
    vacated = rows["vacated"][:, stat] * 10.0
    freed = [vacated, vacated * (scoring / TYPICAL_SCORING - 1.0)]
    simple = np.column_stack(basic)
    full = np.column_stack([*basic, *env])
    return {
        "recent": simple, "kalman": simple, "environment": full,
        "redistribution": np.column_stack([full, *freed]),
    }  # fmt: skip


def adjusted(rows: Rows, stat: int, rate: FloatArray, x: FloatArray) -> FloatArray:
    """rate x minutes x (1 + x·b), with b from a weekly decayed ridge on earlier played rows."""
    base = np.maximum(rate * rows["minutes"] / 36.0, 0.005)
    y = rows["actual"][:, stat].astype(np.float64)
    played, known = rows["played"], rows["known"]
    weight = 1.0 / (base + 0.25)
    z = x * base[:, None]
    paths = np.repeat(base[None], len(PENALTIES), axis=0)
    out = base.copy()
    guard = np.r_[1e-6, np.ones(x.shape[1] - 1)]
    for idx in weeks_of(rows):
        first = rows["day"][idx[0]]
        train = np.flatnonzero(played & (known < first))
        if train.size < MIN_TRAIN:
            continue
        w = weight[train] * 0.5 ** ((first - known[train]) / HALF_LIFE_DAYS)
        zt, gap = z[train], (y - base)[train]
        gram, moment = (zt.T * w) @ zt, (zt.T * w) @ gap
        for j, penalty in enumerate(PENALTIES):
            b = np.linalg.solve(gram + penalty * np.diag(guard), moment)
            paths[j, idx] = np.maximum(base[idx] + z[idx] @ b, 0.005)
        error = ((paths[:, train] - y[train]) ** 2 * weight[train]).sum(1)
        out[idx] = paths[int(np.argmin(error)), idx]
    return out


def groups(minutes: FloatArray) -> NDArray[np.int64]:
    return np.digitize(minutes, [18.0, np.nextafter(28.0, 29.0)])


def extra_variance(rows: Rows, stat: int, mean: FloatArray) -> FloatArray:
    """Weekly negative binomial excess a, where variance = mean + a·mean², by minutes group."""
    y = rows["actual"][:, stat].astype(np.float64)
    group = groups(rows["minutes"])
    out = np.full(mean.size, 1e-6)
    for idx in weeks_of(rows):
        first = rows["day"][idx[0]]
        past = rows["played"] & (rows["known"] < first) & (rows["season"] > rows["season"][idx[0]] - 3)  # noqa: E501  # fmt: skip
        for g in range(3):
            at = past & (group == g)
            if int(at.sum()) >= 500:
                m, e = mean[at], y[at] - mean[at]
                out[idx[group[idx] == g]] = max(float((e**2 - m).sum() / (m**2).sum()), 1e-6)
    return out


def pmf(mean: FloatArray, excess: FloatArray | None, top: int) -> FloatArray:
    """Count probabilities of 0..top; the last cell holds the rest of the tail.

    Poisson without ``excess``, else negative binomial with variance mean + excess·mean².
    """
    k = np.arange(top + 1)
    m = mean[:, None]
    if excess is None:
        p = np.exp(k * np.log(m) - m - gammaln(k + 1))
        p[:, -1] += np.maximum(1.0 - p.sum(1), 0.0)
        return np.asarray(p, dtype=np.float64)
    r = 1.0 / excess[:, None]
    logs = gammaln(k + r) - gammaln(r) - gammaln(k + 1) + r * np.log(r / (r + m)) + k * np.log(m / (r + m))  # noqa: E501  # fmt: skip
    p = np.exp(logs)
    p[:, -1] += np.maximum(1.0 - p.sum(1), 0.0)
    return np.asarray(p / p.sum(1, keepdims=True), dtype=np.float64)


def recalibrate(
    rows: Rows, cdf: FloatArray, lower: FloatArray, upper: FloatArray
) -> tuple[FloatArray, FloatArray, FloatArray]:
    """Push each week's CDF through where earlier results fell in it, by minutes group.

    A count spreads evenly over its step, so the map is the average share of past steps that
    lie below each percentile. ``lower``/``upper`` are the CDF just below and at the result.
    """
    grid = np.linspace(0.0, 1.0, PIT_BINS + 1)
    group = groups(rows["minutes"])
    out, low, high = cdf.copy(), lower.copy(), upper.copy()
    step = np.maximum(upper - lower, 1e-12)
    share = np.clip((grid[None] - lower[:, None]) / step[:, None], 0.0, 1.0)
    for idx in weeks_of(rows):
        first = rows["day"][idx[0]]
        past = rows["played"] & (rows["known"] < first) & (rows["season"] > rows["season"][idx[0]] - 3)  # noqa: E501  # fmt: skip
        for g in range(3):
            at, now = past & (group == g), idx[group[idx] == g]
            if int(at.sum()) < 2000 or not now.size:
                continue
            curve = share[at].mean(0)
            curve[0], curve[-1] = 0.0, 1.0
            out[now] = np.interp(cdf[now], grid, curve)
            low[now] = np.interp(lower[now], grid, curve)
            high[now] = np.interp(upper[now], grid, curve)
    return out, low, high


def count_scores(cdf: FloatArray, low: FloatArray, high: FloatArray, y: FloatArray, exact: FloatArray) -> dict[str, FloatArray]:  # noqa: E501  # fmt: skip
    """Per-row scores. ``exact`` is the probability of the result, free of CDF rounding."""
    k = np.arange(cdf.shape[1])
    crps = ((cdf - (k[None] >= y[:, None])) ** 2).sum(1)
    q = np.stack([(cdf >= t - 1e-12).argmax(1) for t in QUANTILES], axis=1).astype(np.float64)
    t = np.array(QUANTILES)
    miss = y[:, None] - q
    return {
        "crps": crps,
        "log_score": np.log(np.maximum(exact, 1e-300)),
        "pit": (low + high) / 2,
        "quantiles": q,
        "pinball": np.maximum(t * miss, (t - 1) * miss),
    }


def score_shape(
    rows: Rows, stat: int, mean: FloatArray, shapes: Sequence[str] = SHAPES
) -> dict[str, dict[str, FloatArray]]:
    """Every shape's per-row scores and CDF for one mean."""
    y = rows["actual"][:, stat].astype(np.float64)
    top = TOP[STATS[stat]]
    out = {}
    capped = np.minimum(y, top).astype(np.int64)
    at = np.arange(y.size)
    for shape in ("poisson", "negbin"):
        if shape not in shapes and not (shape == "negbin" and "recalibrated" in shapes):
            continue
        excess = None if shape == "poisson" else extra_variance(rows, stat, mean)
        p = pmf(mean, excess, top)
        cdf = np.minimum(np.cumsum(p, axis=1), 1.0)
        cdf[:, -1] = 1.0
        high = cdf[at, capped]
        low = np.where(capped > 0, cdf[at, np.maximum(capped - 1, 0)], 0.0)
        out[shape] = {**count_scores(cdf, low, high, y, p[at, capped]), "cdf": cdf}
        if shape == "negbin" and "recalibrated" in shapes:
            c, lo, hi = recalibrate(rows, cdf, low, high)
            # A map with a flat stretch could give a result no chance; keep a thousandth of the
            # original so that every count stays possible. The score then matches the forecast.
            c, lo, hi = (0.999 * a + 0.001 * b for a, b in ((c, cdf), (lo, low), (hi, high)))
            exact = np.maximum(hi - lo, 0.001 * p[at, capped])
            out["recalibrated"] = {**count_scores(c, lo, hi, y, exact), "cdf": c}
    return {s: out[s] for s in shapes}


def rmse(y: FloatArray, p: FloatArray) -> float:
    return float(np.sqrt(np.mean((y - p) ** 2)))


def rmse_difference(y: FloatArray, a: FloatArray, b: FloatArray, weeks: NDArray[np.int64]) -> dict[str, Any]:  # noqa: E501  # fmt: skip
    """RMSE(a) - RMSE(b) with a week-clustered interval."""
    _, at = np.unique(weeks, return_inverse=True)
    n = np.bincount(at)
    sa, sb = np.bincount(at, (y - a) ** 2), np.bincount(at, (y - b) ** 2)
    pick = np.random.default_rng(535).integers(0, n.size, (10000, n.size))
    count = n[pick].sum(1)
    draws = np.sqrt(sa[pick].sum(1) / count) - np.sqrt(sb[pick].sum(1) / count)
    return {"delta": rmse(y, a) - rmse(y, b), "ci95": np.quantile(draws, [0.025, 0.975]).tolist()}


def one_stat(rows: Rows, stat: int) -> dict[str, Any]:
    """Score every arm for one stat, choose on development, and report later seasons."""
    y = rows["actual"][:, stat].astype(np.float64)
    inputs = adjustment_inputs(rows, stat)
    source = {"recent": rows["recent"][:, stat]}
    mean = {n: adjusted(rows, stat, source.get(n, rows["kalman"][:, stat]), inputs[n]) for n in MEANS}  # noqa: E501  # fmt: skip
    nb = {n: score_shape(rows, stat, mean[n], ("negbin",))["negbin"] for n in MEANS}
    played, season, week = rows["played"], rows["season"], rows["week"]
    dev = played & np.isin(season, DEV)
    slate = rows["vacated_minutes"] >= VACATED_SLATE

    def better(a: str, b: str, at: NDArray[np.bool_]) -> bool:
        return bool(
            rmse(y[at], mean[a][at]) < rmse(y[at], mean[b][at])
            and nb[a]["crps"][at].mean() <= nb[b]["crps"][at].mean()
        )

    chosen = "recent"
    if better("kalman", chosen, dev):
        chosen = "kalman"
        if better("environment", chosen, dev):
            chosen = "environment"
    test = rmse_difference(y[dev & slate], mean["redistribution"][dev & slate], mean["environment"][dev & slate], week[dev & slate])  # noqa: E501  # fmt: skip
    passed = better("redistribution", "environment", dev & slate) and test["ci95"][1] < 0
    if chosen == "environment" and passed:
        chosen = "redistribution"
    shapes = score_shape(rows, stat, mean[chosen])
    able = [
        s for s in SHAPES
        if shapes[s]["log_score"][dev].mean() >= shapes["poisson"]["log_score"][dev].mean()
    ]  # fmt: skip
    shape = min(able, key=lambda s: float(shapes[s]["crps"][dev].mean()))

    base = score_shape(rows, stat, mean["recent"], ("poisson",))["poisson"]
    line = np.floor(mean["recent"]).astype(np.int64)
    over = (y > line).astype(np.float64)
    at_line = np.arange(y.size), np.minimum(line, TOP[STATS[stat]])
    chance = {"baseline": 1 - base["cdf"][at_line], "chosen": 1 - shapes[shape]["cdf"][at_line]}

    periods: dict[str, Any] = {}
    for label, years in (("dev", DEV), ("gold", (2023, 2024)), ("silver", (2025,)), ("stress", STRESS)):  # noqa: E501  # fmt: skip
        at = played & np.isin(season, years)
        every = np.isin(season, years)
        w, final = week[at], shapes[shape]
        q = final["quantiles"][at]
        gone = at & slate
        periods[label] = {
            "played_rows": int(at.sum()),
            "projected_rows": int(every.sum()),
            "vacated_rows": int(gone.sum()),
            "means": {
                n: {
                    "rmse": rmse(y[at], mean[n][at]),
                    "mae": float(np.abs(y[at] - mean[n][at]).mean()),
                    "bias": float((mean[n][at] - y[at]).mean()),
                    "crps_negbin": float(nb[n]["crps"][at].mean()),
                    "rmse_all_projected": rmse(y[every], mean[n][every]),
                    "rmse_vacated": rmse(y[gone], mean[n][gone]),
                    "bias_vacated": float((mean[n][gone] - y[gone]).mean()),
                }
                for n in MEANS
            },
            "paired_rmse": {
                f"{a}_minus_{b}": rmse_difference(y[at], mean[a][at], mean[b][at], w)
                for a, b in (("kalman", "recent"), ("environment", "kalman"),
                             ("redistribution", "environment"), (chosen, "recent"))
                if a != b
            },
            "paired_rmse_vacated": rmse_difference(
                y[gone], mean["redistribution"][gone], mean["environment"][gone], week[gone]
            ),
            "shapes": {
                s: {
                    "crps": float(v["crps"][at].mean()),
                    "log_score": float(v["log_score"][at].mean()),
                    "pinball": v["pinball"][at].mean(0).tolist(),
                    "coverage_50": float(np.mean((y[at] >= v["quantiles"][at][:, 1]) & (y[at] <= v["quantiles"][at][:, 3]))),  # noqa: E501  # fmt: skip
                    "coverage_80": float(np.mean((y[at] >= v["quantiles"][at][:, 0]) & (y[at] <= v["quantiles"][at][:, 4]))),  # noqa: E501  # fmt: skip
                    "nominal_50": float(np.mean(_inside(v["cdf"][at], v["quantiles"][at][:, 1], v["quantiles"][at][:, 3]))),  # noqa: E501  # fmt: skip
                    "nominal_80": float(np.mean(_inside(v["cdf"][at], v["quantiles"][at][:, 0], v["quantiles"][at][:, 4]))),  # noqa: E501  # fmt: skip
                    "mean_pit": float(v["pit"][at].mean()),
                }
                for s, v in shapes.items()
            },
            "crps_minus_baseline": mean_difference(final["crps"][at] - base["crps"][at], w),
            "over": {
                "rate": float(over[at].mean()),
                "forecast": float(chance["chosen"][at].mean()),
                "brier": float(np.mean((chance["chosen"][at] - over[at]) ** 2)),
                "brier_baseline": float(np.mean((chance["baseline"][at] - over[at]) ** 2)),
                "difference": mean_difference(
                    (chance["chosen"][at] - over[at]) ** 2
                    - (chance["baseline"][at] - over[at]) ** 2, w
                ),
            },
            "mean_width_80": float((q[:, 4] - q[:, 0]).mean()),
        }  # fmt: skip
    return {
        "stat": STATS[stat], "mean": chosen, "shape": shape, "redistribution_test_dev": test,
        "redistribution_passed": bool(passed), "periods": periods,
        "_export": (mean[chosen], shapes[shape]["quantiles"]),
    }  # fmt: skip


def _inside(cdf: FloatArray, low: FloatArray, high: FloatArray) -> FloatArray:
    """Probability the forecast itself puts on a whole-number range, ends included."""
    at = np.arange(cdf.shape[0])
    below = np.where(low > 0, cdf[at, np.maximum(low.astype(int) - 1, 0)], 0.0)
    return np.asarray(cdf[at, high.astype(int)] - below)


def run(rows_path: Path, output: Path) -> dict[str, Any]:
    from concurrent.futures import ProcessPoolExecutor

    if output.exists():
        raise FileExistsError(output)
    with ProcessPoolExecutor(3) as pool:
        found = list(pool.map(_worker, [rows_path] * len(STATS), range(len(STATS))))
    rows = load_rows(rows_path)
    exports = {r["stat"]: r.pop("_export") for r in found}
    output.mkdir(parents=True)
    keep = np.flatnonzero(np.isin(rows["season"], (*DEV, *STRESS)))
    labels = [f"p{round(q * 100)}" for q in QUANTILES]
    with (output / "lines.csv").open("x", newline="") as stream:
        out = csv.writer(stream)
        out.writerow(
            ["game_id", "season", "team_id", "player_id", "forecast_clock", "minutes",
             *(f"{s}_{c}" for s in STATS for c in ("mean", *labels))]
        )  # fmt: skip
        for i in keep:
            numbers = [f"{v:.4g}" for s in STATS for v in (exports[s][0][i], *exports[s][1][i])]
            out.writerow(
                [f"{rows['game_id'][i]:010d}", rows["season"][i], rows["team"][i],
                 rows["player_id"][i], "T-30", f"{rows['minutes'][i]:.3f}", *numbers]
            )  # fmt: skip
    record = {
        "issue": 792, "tier": "retrospective_exposed", "prospective_claim": False,
        "promoted": False, "market_input": False, "rows_sha256": digest(rows_path),
        "lines_sha256": digest(output / "lines.csv"),
        "played_without_projection": {str(s): int(n) for s, n in rows["unprojected"]}, "stats": {r["stat"]: r for r in found},
    }  # fmt: skip
    write(output / "results.json", record)
    return record


def load_rows(path: Path) -> dict[str, NDArray[Any]]:
    with np.load(path, allow_pickle=False) as saved:
        return {k: saved[k] for k in saved.files if k != "totals_sha256"}


def _worker(path: Path, stat: int) -> dict[str, Any]:
    return one_stat(load_rows(path), stat)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("rows", "output"):
        parser.add_argument(f"--{flag}", type=Path, required=True)
    a = parser.parse_args(argv)
    record = run(a.rows, a.output)
    for name, r in record["stats"].items():
        print(name, "->", r["mean"], r["shape"], "| redistribution test", r["redistribution_test_dev"])  # noqa: E501  # fmt: skip
        for label in ("dev", "stress"):
            p = r["periods"][label]
            print("  ", label, p["played_rows"], {n: round(v["rmse"], 4) for n, v in p["means"].items()},  # noqa: E501  # fmt: skip
                  {s: (round(v["crps"], 4), round(v["log_score"], 4), round(v["coverage_80"], 3), round(v["nominal_80"], 3)) for s, v in p["shapes"].items()})  # noqa: E501  # fmt: skip
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
