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

__all__ = [
    "AUTHORIZED_FINAL_SEASON_END",
    "MAX_DEV_SEASON_END",
    "MAX_PREFINAL_SEASON_END",
    "PrismConfig",
    "require_admissible_season",
]
