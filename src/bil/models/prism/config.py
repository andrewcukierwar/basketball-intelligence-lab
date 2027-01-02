"""Configuration and holdout season guards for PRISM v2 (#1067)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

MAX_DEV_SEASON_END = 2024
MAX_PREFINAL_SEASON_END = 2026
AUTHORIZED_FINAL_SEASON_END = 2027

EvalPhase = Literal["dev", "prefinal", "final"]

PHASE_MAX_SEASON: dict[EvalPhase, int] = {
    "dev": MAX_DEV_SEASON_END,
    "prefinal": MAX_PREFINAL_SEASON_END,
    "final": AUTHORIZED_FINAL_SEASON_END,
}


def require_admissible_season(
    season_end: int,
    *,
    phase: EvalPhase = "dev",
    max_season_end: int | None = None,
) -> None:
    """Hard guard preventing accidental inspection of held-out seasons (e.g., 2026-27)."""
    ceiling = PHASE_MAX_SEASON[phase]
    if max_season_end is not None:
        ceiling = min(ceiling, max_season_end)
    if season_end > ceiling:
        raise ValueError(
            f"Season end {season_end} exceeds admissible ceiling {ceiling} for phase={phase!r} "
            "(2026-27 is strictly held out until final authorization)."
        )


@dataclass(frozen=True)
class PrismConfig:
    """Hyperparameters for PRISM v2 Two-Horizon Joint Daily piRAPM.

    Architecture:
    - Stage A (Structural Prior Weights ``b``): Multi-season joint piRAPM solve
      (``half_life_slow_days``, default 900d) solving ``z*b + u_slow``
      simultaneously on millions of possessions (VORP.app insight: zero two-stage
      intermediate RAPM label noise, high SNR for rich tracking/matchup/role features).
    - Stage B (Fast Daily Pulled-Prior RAPM ``theta``): Fast daily possession ridge
      (``half_life_fast_days``, default 300d) solving
      ``(G_fast + Lambda) theta = rhs_fast + Lambda @ p(d)`` where ``p(d) = Z(d) @ b(d)``
      and blending slow/fast horizons via ``dual_horizon_weight_fast`` (default 0.50).
    """

    phase: EvalPhase = "dev"
    first_season_end: int = 1997
    max_season_end: int = MAX_DEV_SEASON_END

    # Two-horizon decay clocks (selected strictly on 2021-24 DEV)
    two_horizon: bool = True
    half_life_slow_days: float = 900.0
    half_life_fast_days: float = 300.0
    summer_fade_days: float = 0.0
    slow_stride_days: int = 7
    # Blend weight on fast pulled-prior horizon vs. slow joint horizon (0.5 = unified Dual-Horizon)
    dual_horizon_weight_fast: float = 0.50
    active_window_seasons: int = 10

    # Stage A (slow joint solve) possession-share penalties
    pull_u_slow_off_share: float = 0.005
    pull_u_slow_def_share: float = 0.0065
    pull_b_skills_off_share: float = 0.15
    pull_b_skills_def_share: float = 0.25
    pull_b_enrich_off_share: float = 1.50
    pull_b_enrich_def_share: float = 2.00
    pull_b_matchup_off_share: float = 5.00
    pull_b_matchup_def_share: float = 0.80
    pull_b_rookie_off_share: float = 4.00
    pull_b_rookie_def_share: float = 5.00
    pull_b_company_off_share: float = 0.40
    pull_b_company_def_share: float = 0.40
    pull_team_hca_share: float = 0.150
    pull_ctx_share: float = 0.001

    # Stage B (fast daily pulled-prior RAPM) possession-share penalties (calibrated on 2021-24 DEV)
    pull_u_fast_off_share: float = 0.065
    pull_u_fast_def_share: float = 0.016
    # Damping on Stage-B defensive prior keeps fast O/D prior-vs-RAPM balance calibrated
    prior_scale_off: float = 1.0
    prior_scale_def: float = 0.80
    # Active-player threshold (fast decayed possessions) for daily league centering
    center_min_fast_poss: float = 50.0

    # Feature block toggles for clean DEV ablations
    use_enrich: bool = True
    use_game_tracking: bool = True
    use_matchups: bool = True
    use_rookie: bool = True
    use_role_minutes: bool = True
    use_curves: bool = True
    use_interactions: bool = True
    use_team_hca: bool = True
    use_playoffs_ctx: bool = True
    use_margin_ctx: bool = False
    use_leverage: bool = True
    use_asymmetric_targets: bool = True
    offense_target_col: int = 0
    defense_target_col: int = 1
    # Y[:, 2] is already 50% actual + 50% shot-quality xPts; defense_xpts_blend=0.50 mixes
    # 50% luck-adjusted (Y[:, 1]) + 25% actual + 25% xPts; offense stays 100% raw actual points.
    defense_xpts_blend: float = 0.50
    offense_xpts_blend: float = 0.0

    min_total_poss: float = 5_000.0
    feature_clip: float = 5.0
    rookie_decay_min: float = 2500.0

    # Backwards-compatible aliases used by existing tests
    @property
    def half_life_days(self) -> float:
        return self.half_life_fast_days if self.two_horizon else self.half_life_slow_days

    def __post_init__(self) -> None:
        require_admissible_season(self.max_season_end, phase=self.phase)
        if self.first_season_end > self.max_season_end:
            raise ValueError(
                f"first_season_end ({self.first_season_end}) > max_season_end ({self.max_season_end})"
            )
