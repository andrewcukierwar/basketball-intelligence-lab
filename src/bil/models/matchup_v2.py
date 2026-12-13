"""Box-prior-centered matchup correction heads for #486 (moved from the validator script)."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, cast

import numpy as np
import pandas as pd  # type: ignore[import-untyped]
from numpy.typing import NDArray
from sklearn.impute import SimpleImputer  # type: ignore[import-untyped]
from sklearn.linear_model import Ridge  # type: ignore[import-untyped]
from sklearn.model_selection import GroupKFold  # type: ignore[import-untyped]
from sklearn.pipeline import make_pipeline  # type: ignore[import-untyped]
from sklearn.preprocessing import StandardScaler  # type: ignore[import-untyped]

from bil.features.defensive_tracking_v2 import RATES, exposure_gate

PSEUDOS = (500, 1500, 2500)
ALPHAS = (30, 100, 300)
ARMS: dict[str, list[str]] = {
    "difficulty": [n for n in RATES if n.startswith("difficulty") or n == "star_share"],
    "roles_help": [
        "guard_share",
        "forward_share",
        "center_share",
        "versatility",
        "switch_rate",
        "help_fga_rate",
        "help_fg_pct",
        "help_blocks_rate",
    ],
    "shot_volume": ["two_fga_rate", "three_fga_rate"],
    "shooting_conversion": ["two_fg_pct", "three_fg_pct"],
    "shot_quality_luck_adjusted": ["two_fga_rate", "three_fga_rate", "expected_three_pct"],
    "playmaking": ["assist_rate", "potential_assist_rate", "fta_rate", "foul_rate", "tov_rate"],
}
ARMS["no_raw_conversion"] = ARMS["shot_quality_luck_adjusted"] + ARMS["playmaking"]
ARMS["full"] = list(dict.fromkeys(name for names in ARMS.values() for name in names))
ARMS["three_residual"] = ["three_residual_pct"]
ARMS["three_residual_plus_volume"] = [*ARMS["shot_volume"], *ARMS["three_residual"]]


def fit_correction(
    features: pd.DataFrame,
    residual: NDArray[np.float64],
    weight: NDArray[np.float64],
    exposure: NDArray[np.float64],
    pseudo: float,
    alpha: float,
) -> Any:
    """Fit one exposure-gated ridge correction; the gate is applied again at predict time."""
    gate = exposure_gate(exposure, pseudo)
    supported = gate > 0
    model = make_pipeline(
        SimpleImputer(keep_empty_features=True, add_indicator=True),
        StandardScaler(),
        Ridge(alpha=alpha),
    )
    model.fit(
        features.iloc[supported],
        residual[supported] / gate[supported],
        ridge__sample_weight=weight[supported] * gate[supported] ** 2,
    )
    return model


def correction_model(
    train: pd.DataFrame,
    y: NDArray[np.float64],
    weight: NDArray[np.float64],
    exposure: NDArray[np.float64],
    groups: NDArray[Any],
    names: Sequence[str],
) -> tuple[Any, int, int]:
    """Tune pseudo-exposure and ridge by player-grouped folds inside the training sample."""
    y, weight, exposure = map(np.asarray, (y, weight, exposure))
    folds = list(GroupKFold(n_splits=4).split(train, groups=groups))
    features = train[list(names)]

    def fit_rows(indices: NDArray[Any], pseudo: int, alpha: int) -> Any:
        return fit_correction(
            features.iloc[indices], y[indices], weight[indices], exposure[indices], pseudo, alpha
        )

    def error(pseudo: int, alpha: int) -> float:
        total = 0.0
        for fit, score in folds:
            model = fit_rows(np.asarray(fit), pseudo, alpha)
            delta = model.predict(features.iloc[score]) * exposure_gate(exposure[score], pseudo)
            total += float(np.sum(weight[score] * (y[score] - delta) ** 2))
        return total

    _, pseudo, alpha = min((error(p, a), p, a) for p in PSEUDOS for a in ALPHAS)
    return fit_rows(np.arange(len(train)), pseudo, alpha), pseudo, alpha


def opening_correction(
    history: Sequence[pd.DataFrame], requests: pd.DataFrame, names: Sequence[str]
) -> tuple[NDArray[np.float64], dict[str, Any]]:
    """Fit to opening-day errors, using expanding prior seasons to tune the head.

    ``history`` panels and ``requests`` carry ``names`` plus ``actual``, ``box``
    and ``exposure``. With fewer than two prior seasons, or when box-only wins
    expanding-season validation, the correction is exactly zero so a
    zero-exposure (or unvalidated) defender retains the exact box prior.
    """
    if len(history) < 2:
        return np.zeros(len(requests)), {"method": "box_only", "tuning_folds": 0}

    def fit(panel: pd.DataFrame, pseudo: int, alpha: int) -> Any:
        return fit_correction(
            panel[list(names)],
            (panel["actual"] - panel["box"]).to_numpy(dtype=float),
            np.ones(len(panel)),
            panel["exposure"].to_numpy(dtype=float),
            pseudo,
            alpha,
        )

    def predict(model: Any, panel: pd.DataFrame, pseudo: int) -> Any:
        return model.predict(panel[list(names)]) * exposure_gate(
            panel["exposure"].to_numpy(dtype=float), pseudo
        )

    splits = [(pd.concat(history[:i]), history[i]) for i in range(1, len(history))]
    baseline = sum(((score["actual"] - score["box"]) ** 2).sum() for _, score in splits)

    def error(pseudo: int, alpha: int) -> Any:
        return sum(
            (
                (score["actual"] - score["box"] - predict(fit(train, pseudo, alpha), score, pseudo))
                ** 2
            ).sum()
            for train, score in splits
        )

    best, neg_pseudo, neg_alpha = min((error(p, a), -p, -a) for p in PSEUDOS for a in ALPHAS)
    if best >= baseline:
        return np.zeros(len(requests)), {"method": "box_only", "tuning_folds": len(splits)}

    pseudo, alpha = -neg_pseudo, -neg_alpha
    model = fit(pd.concat(history), pseudo, alpha)
    return cast(NDArray[np.float64], predict(model, requests, pseudo)), {
        "method": "chronological",
        "tuning_folds": len(splits),
        "pseudo": pseudo,
        "alpha": alpha,
    }
