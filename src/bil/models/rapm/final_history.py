"""Sparse fit kernel for the experimental final RAPM history comparison (#215)."""

from __future__ import annotations

from datetime import date

from bil.models.expected_impact import Prepared
from bil.models.rapm.multiseason import TEMPORAL_BY_NAME, Analysis, PlayerFit, Temporal

WINDOWS = {
    "W2": TEMPORAL_BY_NAME["W2"],
    "W3": TEMPORAL_BY_NAME["W3"],
    "W5": TEMPORAL_BY_NAME["W5"],
    "W5-H365": TEMPORAL_BY_NAME["H365"],
    "W5-H730": TEMPORAL_BY_NAME["H730"],
    # The loader and scenario determine eligible career history. This bound is the
    # maximum possible age of a Python date, so the kernel adds no calendar truncation.
    "CAREER-H365": Temporal("CAREER-H365", date.max.toordinal(), 365.0),
    "CAREER-H730": Temporal("CAREER-H730", date.max.toordinal(), 730.0),
}


def fit_history(
    analysis: Analysis,
    prepared: Prepared,
    window: str,
    offense_ridge: float,
    defense_ridge: float,
    *,
    label: str,
) -> PlayerFit:
    """Fit deviations from the W2-prepared prior and context using a registered kernel.

    Prepare the incumbent and every candidate from the same analysis and cutoff.
    The context coefficients and signed priors stay fixed. Each fit estimates its
    own residual intercept, using the arm's unnormalized observation weights.
    """
    temporal = WINDOWS[window]
    index, _ = analysis.window(prepared.cutoff, temporal)
    offset = analysis.rows.context[index] @ prepared.gamma + prepared.offset[index]
    return analysis.fit(
        prepared.cutoff,
        temporal,
        offense_ridge,
        defense_ridge,
        offset=offset,
        label=label,
    )
