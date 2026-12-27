"""APEX: Multi-target daily Kalman, Four-Factor, matchup, Totals, and 1946-2026 historical package.

Strictly market-free: no module in this package may import or reference any market line store.
Strictly season-bounded: default ceiling ``MAX_SEASON_END = 2026`` across all guarded entry points;
explicitly maintainer-authorized 2026-27 evaluation requires ``allow_authorized_2027=True``.
"""

from bil.models.apex.config import (
    APEX_VERSION,
    AUTHORIZED_LIVE_SEASON_END,
    DIAG_RIDGE,
    ENSEMBLE_RS_WEIGHTS,
    FOUR_FACTOR_NAMES,
    FOUR_FACTOR_RULES,
    H4_PENALTIES,
    H4_PLAYER_RATE_NAMES,
    H4_RECURSION,
    MAX_SEASON_END,
    PRIOR_PENALTIES,
    RS_LOGIT_SHIFT,
    TOTALS_WEIGHTS,
    FourFactorRules,
    H4RecursionConfig,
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
    extract_snapshot,
    fast_block,
    reconcile_four_factors,
    step_state_clock,
)
from bil.models.apex.totals import BoxSummary, build_h4_totals_features

__all__ = [
    "APEX_VERSION",
    "AUTHORIZED_LIVE_SEASON_END",
    "DIAG_RIDGE",
    "ENSEMBLE_RS_WEIGHTS",
    "FOUR_FACTOR_NAMES",
    "FOUR_FACTOR_RULES",
    "H4_PENALTIES",
    "H4_PLAYER_RATE_NAMES",
    "H4_RECURSION",
    "MAX_SEASON_END",
    "PRIOR_PENALTIES",
    "RS_LOGIT_SHIFT",
    "TOTALS_WEIGHTS",
    "BoxSummary",
    "FourFactorRules",
    "H4RecursionConfig",
    "PriorStage",
    "ScalarKalman",
    "build_h4_totals_features",
    "combine_totals",
    "combine_two_arm_rs",
    "diagonal_matchup_layer",
    "extract_snapshot",
    "fast_block",
    "fit_h2_head",
    "fit_h4_totals",
    "reconcile_four_factors",
    "require_admissible_game_id",
    "require_admissible_season",
    "step_state_clock",
    "verify_ledger_closure",
]
