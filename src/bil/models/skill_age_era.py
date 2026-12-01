"""Fixed-offset next-game age and league-era correction models for #243."""

from __future__ import annotations

from typing import Literal

import numpy as np
from numpy.typing import NDArray
from scipy.optimize import minimize  # type: ignore[import-untyped]
from scipy.special import expit  # type: ignore[import-untyped]

from bil.features.skill_history import LOSS_EPSILON

FloatArray = NDArray[np.float64]
Arm = Literal["age", "era", "additive", "interaction"]
COLUMNS: dict[Arm, tuple[int, ...]] = {
    "age": (0, 1, 2),
    "era": (3,),
    "additive": (0, 1, 2, 3),
    "interaction": (0, 1, 2, 3, 4),
}
RIDGE = 0.01


def _link(rate: FloatArray, fraction: bool) -> FloatArray:
    if fraction:
        p = np.clip(rate, LOSS_EPSILON, 1 - LOSS_EPSILON)
        return np.asarray(np.log(p) - np.log1p(-p))
    return np.asarray(np.log(np.maximum(rate, LOSS_EPSILON)))


def design(
    age: FloatArray,
    current_rate: FloatArray,
    history_rate: FloatArray,
    current_exposure: FloatArray,
    *,
    fraction: bool,
) -> FloatArray:
    """Construct fixed terms from an already verified as-of panel."""
    if age.ndim != 1 or any(
        values.shape != age.shape for values in (current_rate, history_rate, current_exposure)
    ):
        raise ValueError("age and era inputs must share common row keys")
    z = np.where(np.isfinite(age), np.clip((age - 27) / 10, -1, 1), 0)
    available = (
        np.isfinite(current_rate)
        & np.isfinite(history_rate)
        & np.isfinite(current_exposure)
        & (current_exposure > 0)
    )
    era = np.zeros(age.shape)
    n = current_exposure[available]
    era[available] = np.clip(
        _link(current_rate[available], fraction) - _link(history_rate[available], fraction), -1, 1
    ) * (n / (n + 1000))
    return np.column_stack((z, z**2, z**3, era, z * era))


def fit_correction(
    baseline: FloatArray,
    terms: FloatArray,
    numerator: FloatArray,
    exposure: FloatArray,
    arm: Arm,
    *,
    fraction: bool,
) -> FloatArray:
    """Fit once on eligible inner regular-season rows with the frozen ridge and bounds."""
    if (
        baseline.ndim != 1
        or terms.shape != (baseline.size, 5)
        or numerator.shape != baseline.shape
        or exposure.shape != baseline.shape
        or not baseline.size
        or not all(np.isfinite(x).all() for x in (baseline, terms, numerator, exposure))
        or np.any(exposure <= 0)
        or np.any(numerator < 0)
        or (fraction and np.any(numerator > exposure))
    ):
        raise ValueError("invalid common correction fit population")
    x = terms[:, COLUMNS[arm]]
    base = _link(baseline, fraction)
    total = float(exposure.sum())

    def objective(beta: FloatArray) -> tuple[float, FloatArray]:
        eta = base + x @ beta
        mean = expit(eta) if fraction else np.exp(eta)
        cumulant = np.logaddexp(0, eta) if fraction else mean
        value = float((exposure @ cumulant - numerator @ eta) / total + RIDGE * (beta @ beta))
        gradient = np.asarray(x.T @ (exposure * mean - numerator) / total + 2 * RIDGE * beta)
        return value, gradient

    result = minimize(
        objective,
        np.zeros(x.shape[1]),
        jac=True,
        method="L-BFGS-B",
        bounds=[(-1.0, 1.0)] * x.shape[1],
        options={"ftol": 1e-12},
    )
    if not result.success or not np.isfinite(result.x).all():
        raise RuntimeError(f"age and era optimizer did not converge: {result.message}")
    return np.asarray(result.x)


def forecast(
    baseline: FloatArray, terms: FloatArray, beta: FloatArray, arm: Arm, *, fraction: bool
) -> FloatArray:
    if (
        baseline.ndim != 1
        or terms.shape != (baseline.size, 5)
        or beta.shape != (len(COLUMNS[arm]),)
    ):
        raise ValueError("correction predictions must align with the common forecast keys")
    shift = terms[:, COLUMNS[arm]] @ beta
    natural = _link(baseline, fraction) + shift
    corrected = expit(natural) if fraction else np.exp(natural)
    return np.asarray(np.where((shift == 0) | ~np.isfinite(baseline), baseline, corrected))
