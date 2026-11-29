"""Fixed-W2 prior-informed context fits for the #223 experiment."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Literal

import numpy as np
from numpy.typing import NDArray

from bil.models.rapm.multiseason import (
    CONTEXT_COLUMNS,
    TEMPORAL_BY_NAME,
    Analysis,
    PlayerFit,
    fit_context,
    fit_players,
    predict,
)
from bil.models.rapm.targets import fit_joint

Treatment = Literal["no_context", "rolling_offset", "frozen_offset", "joint_context"]
Regime = Literal["canonical", "exclude_no_action", "exclude_garbage_time"]
Omission = Literal["offense_home", "margin_clipped"]
FloatArray = NDArray[np.float64]
Index = NDArray[np.int64]
Mask = NDArray[np.bool_]

WINDOW = TEMPORAL_BY_NAME["W2"]
OPENING_CUTOFF = date(2023, 10, 1)
PENALTIES = (8_000.0, 8_000.0)


@dataclass(frozen=True, slots=True)
class OpeningOffset:
    cutoff: date
    regime: Regime
    slopes: tuple[float, ...]


@dataclass(frozen=True, slots=True)
class ContextArmFit:
    cutoff: date
    treatment: Treatment
    regime: Regime
    training_index: Index
    players: PlayerFit
    slopes: FloatArray
    unsupported_columns: tuple[str, ...]
    omitted_context: Omission | None


def _training(
    analysis: Analysis, cutoff: date, regime: Regime, excluded: Mask | None
) -> tuple[Index, FloatArray, FloatArray, FloatArray]:
    index, weights = analysis.window(cutoff, WINDOW)
    if (excluded is None) != (regime == "canonical"):
        raise ValueError("only a training sensitivity requires an exclusion mask")
    if excluded is not None:
        if excluded.shape != (len(analysis.rows),) or excluded.dtype != np.dtype(bool):
            raise ValueError("training exclusion mask must be boolean and aligned to rows")
        keep = ~excluded[index]
        index, weights = index[keep], weights[keep]
    if not index.size:
        raise ValueError("no eligible W2 training rows")
    context, response = analysis.rows.context[index], analysis.rows.y[index]
    if context.shape != (index.size, len(CONTEXT_COLUMNS)):
        raise ValueError("context must contain the registered home, score and time columns")
    if not np.isfinite(context).all() or not np.isfinite(response).all():
        raise ValueError("W2 training context and outcomes must be finite")
    return index, weights, context, response


def _require_context_support(context: FloatArray) -> None:
    if np.count_nonzero(np.any(context != 0, axis=0)) + 1 > context.shape[0]:
        raise ValueError("not enough training rows for the unpenalized context and intercept")


def freeze_opening_offset(
    analysis: Analysis,
    opening: date,
    *,
    regime: Regime = "canonical",
    excluded: Mask | None = None,
) -> OpeningOffset:
    """Freeze context-only slopes on the opening W2 raw outcomes for one training regime."""
    if opening != OPENING_CUTOFF:
        raise ValueError("opening offset requires the registered 2023-10-01 cutoff")
    _, weights, context, response = _training(analysis, opening, regime, excluded)
    _require_context_support(context)
    _, slopes = fit_context(context, response, weights)
    if not np.isfinite(slopes).all():
        raise RuntimeError("opening context offset is nonfinite")
    return OpeningOffset(opening, regime, tuple(float(slope) for slope in slopes))


def fit_context_arm(
    analysis: Analysis,
    cutoff: date,
    prior_offset: FloatArray,
    treatment: Treatment,
    *,
    regime: Regime = "canonical",
    excluded: Mask | None = None,
    opening_offset: OpeningOffset | None = None,
    omit_context: Omission | None = None,
) -> ContextArmFit:
    """Fit one arm with signed, cutoff-eligible lineup prior sums aligned to the rows.

    A sensitivity mask removes rows from training only. The matched row eligibility and
    forecast pool come from the unchanged analysis scenario.
    """
    if prior_offset.shape != (len(analysis.rows),):
        raise ValueError("lineup prior offset must align with rows")
    if (opening_offset is not None) != (treatment == "frozen_offset"):
        raise ValueError("only the frozen treatment requires an opening offset")
    if opening_offset is not None:
        if opening_offset.cutoff != OPENING_CUTOFF:
            raise ValueError("opening offset requires the registered 2023-10-01 cutoff")
        if opening_offset.cutoff > cutoff or opening_offset.regime != regime:
            raise ValueError("opening offset must come from this regime at or before cutoff")
    if omit_context is not None and (treatment != "joint_context" or regime != "canonical"):
        raise ValueError("context omissions are only registered for the canonical joint fit")

    index, weights, context, raw_response = _training(analysis, cutoff, regime, excluded)
    response = raw_response - prior_offset[index]
    if not np.isfinite(response).all():
        raise ValueError("prior-adjusted W2 training outcomes must be finite")
    unsupported = tuple(
        name
        for name, active in zip(CONTEXT_COLUMNS, np.any(context != 0, axis=0), strict=True)
        if not active
    )

    if treatment == "joint_context":
        if omit_context is not None:
            context[:, CONTEXT_COLUMNS.index(omit_context)] = 0.0
        _require_context_support(context)
        players, slopes = fit_joint(analysis.design, index, response, weights, context, *PENALTIES)
        if players.info["converged"] != 1.0:
            raise RuntimeError("joint context fit did not converge")
    else:
        if treatment == "no_context":
            slopes = np.zeros(len(CONTEXT_COLUMNS), dtype=np.float64)
        elif treatment == "rolling_offset":
            _require_context_support(context)
            _, slopes = fit_context(context, raw_response, weights)
        elif opening_offset is not None:
            slopes = np.asarray(opening_offset.slopes, dtype=np.float64)
            if slopes.shape != (len(CONTEXT_COLUMNS),) or not np.isfinite(slopes).all():
                raise ValueError("opening offset must contain one finite slope per context column")
        else:
            raise ValueError(f"unregistered context treatment: {treatment}")
        players = fit_players(
            analysis.design, index, response - context @ slopes, weights, *PENALTIES
        )

    if not (
        np.isfinite(players.intercept)
        and np.isfinite(players.effects).all()
        and np.isfinite(slopes).all()
    ):
        raise RuntimeError("context arm returned a nonfinite fit")
    return ContextArmFit(
        cutoff, treatment, regime, index, players, slopes, unsupported, omit_context
    )


def predict_context_arm(
    analysis: Analysis, fit: ContextArmFit, prior_offset: FloatArray, scored: Index
) -> FloatArray:
    """Predict common held-out possessions from their pre-possession covariates and lineups."""
    rows = analysis.rows
    if prior_offset.shape != (len(rows),):
        raise ValueError("lineup prior offset must align with rows")
    if (
        scored.ndim != 1
        or not np.issubdtype(scored.dtype, np.integer)
        or np.any((scored < 0) | (scored >= len(rows)))
    ):
        raise ValueError("scored rows must be valid positions in the common pool")
    if np.unique(scored).size != scored.size or not analysis.scenario.available[scored].all():
        raise ValueError("scored rows must be unique and eligible in the common pool")
    if np.any(rows.day[scored] < fit.cutoff.toordinal()):
        raise ValueError("cannot score possessions played before the fit cutoff")
    if np.intersect1d(rows.game[fit.training_index], rows.game[scored]).size:
        raise ValueError("a scored game was in the training window")
    baseline = predict(fit.players, analysis.design, scored)
    result = baseline + rows.context[scored] @ fit.slopes + prior_offset[scored]
    if not np.isfinite(result).all():
        raise ValueError("context arm returned a nonfinite prediction")
    return result
