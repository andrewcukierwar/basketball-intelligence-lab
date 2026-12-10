"""Cross-fitted four-model box prior (specification §3.3).

For each parent t, side and fold f in 0..4, Ridge, LightGBM, XGBoost and CatBoost are fit on
the training rows of players whose group g(i) != f. A player's prior comes from the fold
f = g(i) models, so no model that rates him ever saw his rows. The `prior-nocf` ablation fits
one model per parent on every training row.

GBDT libraries are imported through ``importlib``, so ``mypy --strict`` needs no stubs, and the
build fails closed when one of them is missing (spec §3.9). Sample weights are rescaled to mean
1 before fitting (Original). That makes XGBoost's ``min_child_weight = 50`` mean about 50
average rows. For the ridge, rescaling weights by c is equivalent to dividing alpha by c, so the
alpha grid applies to mean-1 weights; LightGBM's ``min_child_samples`` counts rows and is
unaffected.
"""

from __future__ import annotations

import importlib
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from hashlib import sha256
from typing import Any, Protocol

import numpy as np
from numpy.typing import NDArray

FloatArray = NDArray[np.float64]
IntArray = NDArray[np.int64]

FOLDS = 5
SEED = 2023
RIDGE_ALPHAS = (0.1, 1.0, 10.0, 100.0, 1000.0, 10_000.0, 100_000.0)  # widened at #475
STACK = {"ridge": 0.4, "lgbm": 0.2, "xgb": 0.2, "cat": 0.2}  # Documented (C1)
MODELS = tuple(STACK)
ZONE_SLICE = slice(14, 19)  # the five shot-zone columns of features.COLUMNS


def player_group(player: int) -> int:
    """g(i) = int(SHA-256(decimal player id), 16) mod 5 (spec §3.3, Original)."""
    return int(sha256(str(player).encode()).hexdigest(), 16) % FOLDS


def inner_group(player: int) -> int:
    """A second, independent player grouping for the ridge's inner alpha CV."""
    return (int(sha256(str(player).encode()).hexdigest(), 16) // FOLDS) % FOLDS


class Regressor(Protocol):
    def predict(self, x: FloatArray) -> FloatArray: ...


@dataclass(frozen=True, slots=True)
class RidgeModel:
    mean: FloatArray
    scale: FloatArray
    fill: FloatArray
    coef: FloatArray
    intercept: float
    alpha: float

    def predict(self, x: FloatArray) -> FloatArray:
        return (
            float(self.intercept) + _ridge_design(x, self.fill, self.mean, self.scale) @ self.coef
        )


def _ridge_design(
    x: FloatArray, fill: FloatArray, mean: FloatArray, scale: FloatArray
) -> FloatArray:
    missing = np.isnan(x[:, ZONE_SLICE]).any(axis=1).astype(np.float64)
    filled = np.where(np.isnan(x), fill[None, :], x)
    z = (filled - mean[None, :]) / scale[None, :]
    return np.column_stack([z, missing])


def _ridge_fit(x: FloatArray, y: FloatArray, w: FloatArray, alpha: float) -> RidgeModel:
    fill = np.array(
        [np.average(c[np.isfinite(c)], weights=w[np.isfinite(c)]) if np.isfinite(c).any() else 0.0
         for c in x.T]
    )  # fmt: skip
    filled = np.where(np.isnan(x), fill[None, :], x)
    mean = np.average(filled, axis=0, weights=w)
    scale = np.sqrt(np.average((filled - mean) ** 2, axis=0, weights=w))
    scale = np.where(scale > 1e-12, scale, 1.0)
    z = _ridge_design(x, fill, mean, scale)
    zm = np.average(z, axis=0, weights=w)
    ym = float(np.average(y, weights=w))
    zc = z - zm
    a = zc.T @ (zc * w[:, None]) + alpha * np.eye(z.shape[1])
    coef = np.linalg.solve(a, zc.T @ (w * (y - ym)))
    return RidgeModel(mean, scale, fill, coef, ym - float(zm @ coef), alpha)


def fit_ridge(x: FloatArray, y: FloatArray, w: FloatArray, players: IntArray) -> RidgeModel:
    """Alpha from RIDGE_ALPHAS by player-grouped 5-fold CV inside the training rows."""
    groups = np.array([inner_group(int(p)) for p in players])
    best = (np.inf, RIDGE_ALPHAS[0])
    for alpha in RIDGE_ALPHAS:
        err = 0.0
        for f in range(FOLDS):
            test = groups == f
            if not test.any() or test.all():
                continue
            model = _ridge_fit(x[~test], y[~test], w[~test], alpha)
            err += float(np.sum(w[test] * (y[test] - model.predict(x[test])) ** 2))
        if err < best[0]:
            best = (err, alpha)
    return _ridge_fit(x, y, w, best[1])


def _module(name: str) -> Any:
    try:
        return importlib.import_module(name)
    except ImportError as exc:  # spec §3.9: fail closed, no silent reweighting
        raise RuntimeError(f"the PULSE prior needs {name}; install the `pulse` extra") from exc


def fit_lgbm(x: FloatArray, y: FloatArray, w: FloatArray) -> Regressor:
    lgb = _module("lightgbm")
    model = lgb.LGBMRegressor(
        n_estimators=500, learning_rate=0.03, num_leaves=15, min_child_samples=50,
        colsample_bytree=0.8, subsample=0.8, subsample_freq=1, reg_lambda=1.0,
        deterministic=True, force_row_wise=True, n_jobs=1, random_state=SEED, verbose=-1,
    )  # fmt: skip
    model.fit(x, y, sample_weight=w)
    return _Wrapped(model.predict)


def fit_xgb(x: FloatArray, y: FloatArray, w: FloatArray) -> Regressor:
    xgb = _module("xgboost")
    model = xgb.XGBRegressor(
        n_estimators=500, learning_rate=0.03, max_depth=4, min_child_weight=50, subsample=0.8,
        colsample_bytree=0.8, reg_lambda=1.0, tree_method="hist", n_jobs=1, random_state=SEED,
    )  # fmt: skip
    model.fit(x, y, sample_weight=w)
    return _Wrapped(model.predict)


def fit_cat(x: FloatArray, y: FloatArray, w: FloatArray) -> Regressor:
    cat = _module("catboost")
    model = cat.CatBoostRegressor(
        iterations=500, learning_rate=0.03, depth=4, l2_leaf_reg=3.0, random_seed=SEED,
        thread_count=1, verbose=False, allow_writing_files=False,
    )  # fmt: skip
    model.fit(x, y, sample_weight=w)
    return _Wrapped(model.predict)


@dataclass(frozen=True, slots=True)
class _Wrapped:
    fn: Callable[[FloatArray], Any]

    def predict(self, x: FloatArray) -> FloatArray:
        return np.asarray(self.fn(x), dtype=np.float64)


def fit_models(
    x: FloatArray, y: FloatArray, w: FloatArray, players: IntArray, which: tuple[str, ...] = MODELS
) -> dict[str, Regressor]:
    w = w / w.mean()
    out: dict[str, Regressor] = {}
    for name in which:
        if name == "ridge":
            out[name] = fit_ridge(x, y, w, players)
        elif name == "lgbm":
            out[name] = fit_lgbm(x, y, w)
        elif name == "xgb":
            out[name] = fit_xgb(x, y, w)
        elif name == "cat":
            out[name] = fit_cat(x, y, w)
        else:
            raise ValueError(name)
    return out


@dataclass(frozen=True, slots=True)
class Training:
    """Training rows of one parent: features, players, weights and (o, d) targets."""

    x: FloatArray
    players: IntArray
    seasons: IntArray
    weight: FloatArray
    target: FloatArray  # (n, 2): long-run R_O, R_D


@dataclass(slots=True)
class ParentModels:
    """Fold models per side: folds[side][f][model] and the no-cross-fit models nocf[side]."""

    folds: dict[str, list[dict[str, Regressor]]]
    nocf: dict[str, dict[str, Regressor]]
    alphas: dict[str, list[float]]


def fit_parent(training: Training, which: tuple[str, ...] = MODELS) -> ParentModels:
    groups = np.array([player_group(int(p)) for p in training.players])
    folds: dict[str, list[dict[str, Regressor]]] = {}
    nocf: dict[str, dict[str, Regressor]] = {}
    alphas: dict[str, list[float]] = {}
    for s, side in enumerate(("o", "d")):
        y = training.target[:, s]
        folds[side] = []
        alphas[side] = []
        for f in range(FOLDS):
            keep = groups != f
            models = fit_models(
                training.x[keep], y[keep], training.weight[keep], training.players[keep], which
            )
            folds[side].append(models)
            ridge = models.get("ridge")
            alphas[side].append(ridge.alpha if isinstance(ridge, RidgeModel) else float("nan"))
        nocf[side] = fit_models(training.x, y, training.weight, training.players, which)
    return ParentModels(folds, nocf, alphas)


def predict_components(
    models: ParentModels, x: FloatArray, players: IntArray
) -> dict[str, dict[str, FloatArray]]:
    """Per side and model, each player's cross-fitted prediction, plus ``nocf_*`` versions."""
    groups = np.array([player_group(int(p)) for p in players])
    out: dict[str, dict[str, FloatArray]] = {}
    for side in ("o", "d"):
        cols: dict[str, FloatArray] = {}
        for name in models.folds[side][0]:
            pred = np.zeros(players.size)
            for f in range(FOLDS):
                rows = groups == f
                if rows.any():
                    pred[rows] = models.folds[side][f][name].predict(x[rows])
            cols[name] = pred
            cols[f"nocf_{name}"] = models.nocf[side][name].predict(x)
        out[side] = cols
    return out


def combine(components: Mapping[str, FloatArray], weights: Mapping[str, float]) -> FloatArray:
    total = sum(weights.values())
    return sum((w / total) * components[k] for k, w in weights.items())  # type: ignore[return-value]
