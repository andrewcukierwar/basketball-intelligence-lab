"""Full-denominator historical comparison, with temporal clusters (#729, #730)."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from statistics import NormalDist
from typing import Any

import numpy as np
from numpy.typing import NDArray

from bil.evaluation.m12_panels import paired_bootstrap
from bil.evaluation.sub13_baseline import SCOPES, Forecast, require_keys
from bil.evaluation.sub13_development import metrics, subset
from bil.evaluation.sub13_rotation import Game
from bil.evaluation.sub13_workload import Panel, heavy, supported

Vector = NDArray[np.float64]
WEEKS = NDArray[np.int64]
DRAWS = 10000
SEED = 535
PRIMARY = ("ten", "matched")


def absolute(y: Vector, pred: Vector, weeks: WEEKS) -> dict[str, Any]:
    """Percentile uncertainty for the absolute target, independent of the paired gate."""
    labels, idx, counts = np.unique(weeks, return_inverse=True, return_counts=True)
    if len(labels) < 2 or y.shape != weeks.shape or y.shape != pred.shape:
        raise ValueError("need complete clustered predictions")
    sq = np.bincount(idx, weights=(pred - y) ** 2)
    draw = np.random.default_rng(SEED).integers(0, len(labels), size=(DRAWS, len(labels)))
    sample = np.sqrt(sq[draw].sum(axis=1) / counts[draw].sum(axis=1))
    ci = np.percentile(sample, [2.5, 97.5]).tolist()
    return {
        "week_ci95": ci,
        "point_below_13": bool(math.sqrt(float(sq.sum()) / len(y)) < 13),
        "upper_below_13": bool(ci[1] < 13),
    }


def precision(y: Vector, pred: Vector, control: Vector, weeks: WEEKS) -> dict[str, Any]:
    """Planning approximation using the paired RMSE influence function by week.

    A trial of similar week composition is assumed. Scaling does not prove that
    gains, errors or dependence transfer across seasons. Each comparison is
    marginal, so this does not guarantee power for the combined decision.
    """
    labels, idx = np.unique(weeks, return_inverse=True)
    if (
        len(labels) < 2
        or y.shape != weeks.shape
        or y.shape != pred.shape
        or y.shape != control.shape
    ):
        raise ValueError("need repeated weeks")

    def influence(x: Vector) -> tuple[Vector, float]:
        err = (x - y) ** 2
        rmse = math.sqrt(float(err.mean()))
        if not math.isfinite(rmse) or rmse <= 0:
            raise ValueError("invalid RMSE")
        return (err - rmse**2) / (2 * rmse), rmse

    def se(x: Vector) -> float:
        sums = np.bincount(idx, weights=x)
        return math.sqrt(float(sums @ sums) * len(labels) / (len(labels) - 1)) / len(y)

    a, _ = influence(pred)
    b, r = influence(control)
    paired = se(a - b)
    raw = se(a)
    z = NormalDist().inv_cdf(0.975)
    power = NormalDist().inv_cdf(0.8)
    floor = max(0.05, 0.01 * r)

    def n(s: float, effect: float, threshold: float) -> int | None:
        if effect <= threshold or s <= 0:
            return None
        return math.ceil(
            len(y) * max((z + power) * s / effect, power * s / (effect - threshold)) ** 2
        )

    return {
        "weeks": len(labels),
        "games": len(y),
        "paired_se": paired,
        "absolute_se": raw,
        "practical_gain": floor,
        "paired_n80_by_true_gain": {str(e): n(paired, e, floor) for e in (0.15, 0.2, 0.35, 0.5)},
        "absolute_n80_by_true_rmse": {
            str(rmse): n(raw, 13 - rmse, 0) for rmse in (12.9, 12.8, 12.5)
        },
    }


def hurdles(
    cand: Mapping[str, float], ctrl: Mapping[str, float], upper: float, support: float
) -> dict[str, bool]:
    return {
        "support": support >= 0.95,
        "relative_gain": cand["margin_rmse"]
        <= ctrl["margin_rmse"] - max(0.05, 0.01 * ctrl["margin_rmse"]),
        "paired_week_interval": upper < 0,
        "log_loss": cand["win_log_loss"] <= ctrl["win_log_loss"] + 0.001,
        "bias": abs(cand["bias_pred_minus_actual"]) <= 1,
        "win_bias": abs(cand["win_bias"]) <= 0.02,
    }


def compare(
    games: Sequence[Game],
    forecasts: Mapping[str, Mapping[int, Forecast]],
    panel: Panel,
    *,
    eligible: bool,
) -> dict[str, Any]:
    for fc in forecasts.values():
        require_keys(games, fc)
    if {g.game_id for g in games} != panel.keys():
        raise ValueError("incomplete workload coverage")
    scopes: dict[str, Any] = {}
    passed = eligible
    for name, years in SCOPES.items():
        rows = [g for g in games if g.season in years]
        y = np.array([g.margin for g in rows])
        weeks = np.array([g.week_monday_ord for g in rows], dtype=np.int64)
        pred = {k: np.array([fc[g.game_id].margin for g in rows]) for k, fc in forecasts.items()}
        candidate = pred["candidate"]
        scores = {k: metrics(rows, subset(rows, fc)) for k, fc in forecasts.items()}
        support = sum(supported(panel[g.game_id]) for g in rows) / len(rows)
        contrasts: dict[str, Any] = {}
        for ctrl in (*PRIMARY, "b"):
            week = paired_bootstrap(y, candidate, pred[ctrl], weeks, draws=DRAWS, seed=SEED)
            record = {"week": week}
            if ctrl in PRIMARY:
                record["game"] = paired_bootstrap(
                    y, candidate, pred[ctrl], weeks, draws=DRAWS, seed=SEED, cluster="game"
                )
                record["hurdles"] = hurdles(
                    scores["candidate"], scores[ctrl], week["ci95"][1], support
                )
                record["precision"] = precision(y, candidate, pred[ctrl], weeks)
                if name in ("gold", "silver"):
                    passed = passed and all(record["hurdles"].values())
            contrasts[ctrl] = record
        slices: dict[str, Any] = {}
        for key, part in {
            "heavy": [g for g in rows if heavy(panel[g.game_id])],
            "unsupported": [g for g in rows if not supported(panel[g.game_id])],
            "neutral": [g for g in rows if g.neutral],
        }.items():
            slices[key] = (
                {
                    arm: metrics(part, subset(part, forecasts[arm]))["margin_rmse"]
                    for arm in ("candidate", "b", *PRIMARY)
                }
                if part
                else {}
            )
            slices[key]["n"] = len(part)
        scopes[name] = {
            "scores": scores,
            "support": support,
            "comparisons": contrasts,
            "slices": slices,
            "target": absolute(y, candidate, weeks),
        }
    return {
        "scopes": scopes,
        "screen_passed": eligible,
        "decision": "offline_advance" if passed else "retain",
        "prospective_claim": False,
    }
