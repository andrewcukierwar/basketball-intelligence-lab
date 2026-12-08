"""Matched possession and game evaluation for independently frozen rating models."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from itertools import combinations
from typing import Any, Literal

import numpy as np
from numpy.typing import NDArray

from bil.evaluation.m11_ratings import (
    FloatArray,
    IntArray,
    RatingAdapter,
    checked_snapshot,
)
from bil.models.rapm.multiseason import (
    CONTEXT_COLUMNS,
    Rows,
    fit_context,
    paired_delta,
    week_clusters,
)
from bil.models.team_outcomes import (
    BoxIndex,
    Game,
    fit_calibration,
    metrics,
    normal_cdf,
    oracle_minutes,
    paired,
    project_minutes,
    team_net,
)

DEV_END = date(2023, 7, 1)
MinutesView = Literal["projected", "actual"]


def align(keys: Sequence[Any], candidate: Sequence[Any]) -> IntArray:
    """Return positions in candidate, requiring exactly the registered unique keys."""
    lookup = {key: i for i, key in enumerate(candidate)}
    if len(lookup) != len(candidate) or len(set(keys)) != len(keys):
        raise ValueError("Duplicate benchmark keys")
    if lookup.keys() != set(keys):
        raise ValueError("Candidate and registered cohort keys differ")
    return np.array([lookup[key] for key in keys], dtype=np.int64)


@dataclass(frozen=True)
class ContextHead:
    level: float
    gamma: FloatArray
    fit_through: date

    def offset(self, rows: Rows, selected: IntArray) -> FloatArray:
        if (
            self.fit_through >= DEV_END
            or np.any(rows.day[selected] <= self.fit_through.toordinal())
            or self.gamma.shape != (len(CONTEXT_COLUMNS),)
            or not np.isfinite(self.gamma).all()
            or not np.isfinite(self.level)
        ):
            raise ValueError("Invalid or overlapping pre-cutoff context fit")
        return rows.context[selected] @ self.gamma


def fit_shared_context(rows: Rows, cutoff: date) -> ContextHead:
    if cutoff > DEV_END:
        raise ValueError("Shared context must freeze by 2023-07-01")
    eligible = (rows.day < cutoff.toordinal()) & ~rows.playoff
    if not eligible.any():
        raise ValueError("No eligible context training possessions")
    level, gamma = fit_context(rows.context[eligible], rows.y[eligible], np.ones(eligible.sum()))
    return ContextHead(level, gamma, date.fromordinal(int(np.max(rows.day[eligible]))))


def _days(season: IntArray, days: IntArray) -> dict[tuple[int, date], IntArray]:
    groups: dict[tuple[int, date], list[int]] = defaultdict(list)
    for i, (year, day) in enumerate(zip(season.tolist(), days.tolist(), strict=True)):
        groups[year, date.fromordinal(day)].append(i)
    return {key: np.asarray(positions, dtype=np.int64) for key, positions in groups.items()}


@dataclass(frozen=True)
class PossessionRatings:
    offense_signal: FloatArray
    defense_signal: FloatArray
    native: FloatArray | None
    native_offset: FloatArray | None
    fallback_offense: NDArray[np.bool_]
    fallback_defense: NDArray[np.bool_]

    @property
    def signal(self) -> FloatArray:
        return self.offense_signal + self.defense_signal


def possession_ratings(
    rows: Rows,
    selected: IntArray,
    adapter: RatingAdapter,
) -> PossessionRatings:
    offense_signal = np.empty(selected.size)
    defense_signal = np.empty(selected.size)
    native = np.full(selected.size, np.nan)
    native_offset = np.full(selected.size, np.nan)
    missing_o = np.zeros((selected.size, rows.offense.shape[1]), dtype=bool)
    missing_d = missing_o.copy()
    for (season, day), positions in _days(rows.season[selected], rows.day[selected]).items():
        snapshot = checked_snapshot(adapter, season, day)
        at = selected[positions]
        off_ids, def_ids = rows.offense[at], rows.defense[at]
        off, _ = snapshot.component(off_ids, 0, native=False)
        defense, _ = snapshot.component(def_ids, 1, native=False)
        offense_signal[positions] = off.sum(axis=1)
        defense_signal[positions] = -defense.sum(axis=1)
        missing_o[positions] = ~np.isin(off_ids, snapshot.player_id)
        missing_d[positions] = ~np.isin(def_ids, snapshot.player_id)
        if snapshot.native_level is not None:
            off, _ = snapshot.component(off_ids, 0, native=True)
            defense, _ = snapshot.component(def_ids, 1, native=True)
            native[positions] = snapshot.native_level + off.sum(axis=1) - defense.sum(axis=1)
            native_offset[positions] = (
                0.0 if snapshot.native_gamma is None else rows.context[at] @ snapshot.native_gamma
            )
            native[positions] += native_offset[positions]
    if np.isfinite(native).any() and not np.isfinite(native).all():
        raise ValueError(f"{adapter.model_id}: incomplete native head")
    return PossessionRatings(
        offense_signal,
        defense_signal,
        native if np.isfinite(native).all() else None,
        native_offset if np.isfinite(native_offset).all() else None,
        missing_o,
        missing_d,
    )


def mse_decomposition(y: FloatArray, prediction: FloatArray) -> dict[str, float]:
    """``MSE = bias² + var_mse`` with ``mean_error = mean(y - prediction)`` (#403)."""
    error = y - prediction
    mean_error = float(np.mean(error))
    mse = float(np.mean(error**2))
    return {"mean_error": mean_error, "bias_sq": mean_error**2, "var_mse": mse - mean_error**2}


def development_possessions(rows: Rows) -> IntArray:
    """Regular-season possessions before ``DEV_END``: the shared context head's fit set."""
    return np.flatnonzero(~rows.playoff & (rows.day < DEV_END.toordinal()))


def development_intercepts(
    rows: Rows, selected: IntArray, head: ContextHead, signals: Mapping[str, FloatArray]
) -> dict[str, float]:
    """Per-arm level correction for the calibrated matched view (#403, Option A).

    The intercept is the arm's mean residual under the shared context head on the development
    possessions it was fit on, so it absorbs any constant the arm's unweighted snapshot
    centering adds. ``selected`` must lie strictly before ``DEV_END``. An arm with zero signal
    gets exactly zero, because the OLS head already fits the level there.
    """
    if not selected.size or np.any(rows.day[selected] >= DEV_END.toordinal()):
        raise ValueError("Development intercepts must use possessions before 2023-07-01")
    if np.any(rows.playoff[selected]):
        raise ValueError("Development intercepts use regular-season possessions only")
    if head.fit_through >= DEV_END:
        raise ValueError("The context head must be fit before 2023-07-01")
    base = head.level + rows.context[selected] @ head.gamma
    out = {}
    for name, signal in signals.items():
        if signal.shape != selected.shape or not np.isfinite(signal).all():
            raise ValueError(f"{name}: incomplete development signal")
        out[name] = float(np.mean(rows.y[selected] - base - signal))
    return out


def possession_scores(
    y: FloatArray,
    clusters: IntArray,
    predictions: Mapping[str, FloatArray],
    references: Sequence[str],
) -> dict[str, Any]:
    if not y.size or y.shape != clusters.shape or not np.isfinite(y).all():
        raise ValueError("Invalid possession outcomes or clusters")
    for prediction in predictions.values():
        if prediction.shape != y.shape or not np.isfinite(prediction).all():
            raise ValueError("Incomplete possession predictions")
    return {
        "possessions": int(y.size),
        "games": int(np.unique(clusters).size),
        "mse": {
            name: float(np.mean((y - prediction) ** 2)) for name, prediction in predictions.items()
        },
        "decomposition": {
            name: mse_decomposition(y, prediction) for name, prediction in predictions.items()
        },
        "paired": {
            f"{name}_minus_{ref}": paired_delta(y, prediction, predictions[ref], {"game": clusters})
            for name, prediction in predictions.items()
            for ref in references
            if name != ref
        },
    }


def game_raw(
    games: Sequence[Game],
    index: BoxIndex,
    adapter: RatingAdapter,
    pace: float,
    *,
    view: MinutesView,
    established: bool = False,
) -> tuple[FloatArray, list[float]]:
    if view not in ("actual", "projected") or not np.isfinite(pace) or pace <= 0:
        raise ValueError("Invalid game projection view or pace")
    raw, fallback = [], []
    cached = {}
    for game in games:
        if game.home is None or game.away is None:
            raise ValueError(f"Game {game.game_id} lacks a home/away assignment")
        key = (game.season, game.day)
        if key not in cached:
            cached[key] = checked_snapshot(adapter, *key).team()
        totals = []
        for team in (game.home, game.away):
            if view == "projected":
                minutes = project_minutes(index, game.season, team, game.day).minutes
            else:
                minutes = oracle_minutes(index, game.game_id, team)
            if established:
                minutes = {
                    p: m
                    for p, m in minutes.items()
                    if index.player_days[p][0] < date(game.season, 7, 1)
                }
                scale = sum(minutes.values())
                minutes = {p: m * 240 / scale for p, m in minutes.items()}
            total, cold = team_net(minutes, cached[key])
            totals.append(total)
            fallback.append(cold if minutes else 1.0)
        raw.append((totals[0] - totals[1]) * pace / 100.0)
    return np.asarray(raw), fallback


def daily_head(games: Sequence[Game], raw: FloatArray, cutoff: date = DEV_END) -> dict[str, float]:
    if cutoff > DEV_END or len(games) != raw.size or len(games) < 3:
        raise ValueError("Invalid daily calibration cohort")
    if any(g.day >= cutoff or g.margin is None or g.playoff for g in games):
        raise ValueError("Calibration games must be regular-season games before the cutoff")
    return fit_calibration(raw, np.asarray([g.margin for g in games], dtype=np.float64))


def calibrate(raw: FloatArray, head: Mapping[str, float]) -> tuple[FloatArray, FloatArray]:
    a, b, sigma = (float(head[k]) for k in ("a", "b", "sigma"))
    if not np.isfinite([a, b, sigma]).all() or sigma <= 0:
        raise ValueError("Invalid frozen margin head")
    margin = a + b * raw
    return margin, np.clip(normal_cdf(margin / sigma), 1e-15, 1 - 1e-15)


def game_scores(
    games: Sequence[Game],
    predictions: Mapping[str, tuple[FloatArray, FloatArray]],
    references: Sequence[str],
) -> dict[str, Any]:
    if not games or len({g.game_id for g in games}) != len(games):
        raise ValueError("Empty or duplicated game cohort")
    actual = np.asarray([g.margin for g in games], dtype=np.float64)
    if not np.isfinite(actual).all() or any(
        m.shape != actual.shape
        or p.shape != actual.shape
        or not np.isfinite(m).all()
        or not np.all((p > 0) & (p < 1))
        for m, p in predictions.values()
    ):
        raise ValueError("Incomplete game predictions or outcomes")
    weeks = week_clusters(np.asarray([g.day.toordinal() for g in games], dtype=np.int64))
    clusters = {"game": np.arange(len(games), dtype=np.int64), "week": weeks}
    return {
        "games": len(games),
        "arms": {model: metrics(actual, *prediction) for model, prediction in predictions.items()},
        "paired": {
            f"{model}_minus_{ref}": paired(actual, prediction, predictions[ref], clusters)
            for model, prediction in predictions.items()
            for ref in references
            if model != ref
        },
    }


def player_diagnostics(
    ratings: Mapping[str, Mapping[int, Sequence[float]]],
) -> dict[str, Any]:
    """O/D/total comparisons on one intersection across every supplied player table.

    Tables may be same-date model snapshots, consecutive season snapshots, or ratings
    versus independent next-season RAPM. Keys are stable player IDs.
    """
    names = sorted(ratings)
    if len(names) < 2:
        raise ValueError("Player diagnostics need two or more tables")
    ids = sorted(set.intersection(*(set(ratings[name]) for name in names)))
    if not ids:
        return {"players": 0, "pairs": {}}
    arrays = {name: np.asarray([ratings[name][p] for p in ids], dtype=float) for name in names}
    if any(a.shape != (len(ids), 3) or not np.isfinite(a).all() for a in arrays.values()):
        raise ValueError("Invalid O/D/total diagnostic table")
    output = {}
    for first, second in combinations(names, 2):
        pair = {}
        for col, role in enumerate(("offense", "defense", "total")):
            a, b = arrays[first][:, col], arrays[second][:, col]
            pair[role] = {
                "pearson": float(np.corrcoef(a, b)[0, 1]) if a.std() and b.std() else None,
                "rmse": float(np.sqrt(np.mean((a - b) ** 2))),
                "mean_difference": float(np.mean(a - b)),
            }
        output[f"{first}__{second}"] = pair
    return {"players": len(ids), "pairs": output}
