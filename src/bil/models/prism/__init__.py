"""PRISM: Possession-level Regularized Impact & Skill Model (#1067).

Clean-slate, 100% outcome-trained (zero EPM labels, market-free per ADR-0084 / ADR-0148)
hybrid architecture combining:
- Multi-scale causal Expected Skills & era-aware enrichment (tracking, hustle, Synergy,
  Pre-NBA rookies, draft combine, causal company-kept).
- Exact incremental daily single-stage joint piRAPM (simultaneous z*b + u solve with
  asymmetric raw-offense / luck-adjusted-defense targets, possession-share penalty scaling,
  nonlinear aging, and team HCA random effects).
- Lean walk-forward game margin head (minutes_v3 + epm_game_engine + JALEN pressure).
"""

from __future__ import annotations

from .config import (
    AUTHORIZED_FINAL_SEASON_END,
    MAX_DEV_SEASON_END,
    MAX_PREFINAL_SEASON_END,
    PrismConfig,
    require_admissible_season,
)
from .v3_eval import PrismV3EvalContext, prepare_eval_context, score_ratings_on_engine
from .v3_inputs import PrismV3Config, PrismV3Sources, PrismV3Store, causal_unit_scale
from .v3_skills import PrismV3SkillModel
from .v3_solver import PrismV3PipelineResult, run_prism_v3
from .v4_model import PrismV4Config, PrismV4PipelineResult, PrismV4SkillModel, run_prism_v4

__all__ = [
    "AUTHORIZED_FINAL_SEASON_END",
    "MAX_DEV_SEASON_END",
    "MAX_PREFINAL_SEASON_END",
    "PrismConfig",
    "PrismV3Config",
    "PrismV3EvalContext",
    "PrismV3PipelineResult",
    "PrismV3SkillModel",
    "PrismV3Sources",
    "PrismV3Store",
    "PrismV4Config",
    "PrismV4PipelineResult",
    "PrismV4SkillModel",
    "causal_unit_scale",
    "prepare_eval_context",
    "require_admissible_season",
    "run_prism_v3",
    "run_prism_v4",
    "score_ratings_on_engine",
]
