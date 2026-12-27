"""APEX: Multi-target daily Kalman, Four-Factor, matchup, and 1946-2026 historical modeling package.

Strictly market-free: no module in this package may import or reference any market line store.
Strictly season-bounded: hard ceiling ``MAX_SEASON_END = 2026`` (zero 2026-27 data admitted).
"""

from bil.models.apex.config import (
    APEX_VERSION,
    DIAG_RIDGE,
    ENSEMBLE_RS_WEIGHTS,
    FOUR_FACTOR_NAMES,
    FOUR_FACTOR_RULES,
    MAX_SEASON_END,
    PRIOR_PENALTIES,
    RS_LOGIT_SHIFT,
    TOTALS_WEIGHTS,
    FourFactorRules,
    require_admissible_game_id,
    require_admissible_season,
)
from bil.models.apex.head import (
    combine_totals,
    combine_two_arm_rs,
    diagonal_matchup_layer,
    fit_h2_head,
    fit_h4_totals,
    verify_ledger_closure,
)
from bil.models.apex.ratings import (
    PriorStage,
    ScalarKalman,
    reconcile_four_factors,
    step_state_clock,
)

__all__ = [
    "APEX_VERSION",
    "DIAG_RIDGE",
    "ENSEMBLE_RS_WEIGHTS",
    "FOUR_FACTOR_NAMES",
    "FOUR_FACTOR_RULES",
    "FourFactorRules",
    "MAX_SEASON_END",
    "PRIOR_PENALTIES",
    "RS_LOGIT_SHIFT",
    "TOTALS_WEIGHTS",
    "PriorStage",
    "ScalarKalman",
    "combine_totals",
    "combine_two_arm_rs",
    "diagonal_matchup_layer",
    "fit_h2_head",
    "fit_h4_totals",
    "reconcile_four_factors",
    "require_admissible_game_id",
    "require_admissible_season",
    "step_state_clock",
    "verify_ledger_closure",
]
