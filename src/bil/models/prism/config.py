"""Configuration and holdout season guards for PRISM (#1067)."""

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
    """Hyperparameters for the PRISM single-stage joint daily piRAPM model."""

    # Evaluation phase enforces a hard upper bound on admissible seasons in __post_init__
    phase: EvalPhase = "dev"

    # Season bounds (inclusive season_end, e.g., 1997 = 1996-97)
    first_season_end: int = 1997
    max_season_end: int = MAX_DEV_SEASON_END

    # Time decay for daily possession normal equations (selected strictly on 2021-24 DEV)
    half_life_days: float = 900.0
    summer_fade_days: float = 0.0
    active_window_seasons: int = 10

    # Possession-share penalty scales (multiplied by total decayed possession mass)
    # Selected strictly on 2021-24 DEV; separate O/D penalties keep defensive scale calibrated.
    pull_u_off_share: float = 0.005
    pull_u_def_share: float = 0.0065
    pull_b_skills_off_share: float = 0.25
    pull_b_skills_def_share: float = 0.35
    pull_b_enrich_off_share: float = 1.5
    pull_b_enrich_def_share: float = 1.875
    pull_b_rookie_off_share: float = 6.0
    pull_b_rookie_def_share: float = 8.0
    pull_team_hca_share: float = 0.150
    pull_ctx_share: float = 0.001

    # Feature block toggles for clean DEV ablations
    use_enrich: bool = True
    use_rookie: bool = True
    use_interactions: bool = True
    use_team_hca: bool = True
    use_playoffs_ctx: bool = True
    use_margin_ctx: bool = False
    use_asymmetric_targets: bool = True
    # Panel Y column for offense (0=actual, 1=luck-adj, 2=50/50 blend) and defense (1=luck-adj)
    offense_target_col: int = 0
    defense_target_col: int = 1

    # Minimum effective decayed possession mass before emitting ratings (early 1996-97)
    min_total_poss: float = 5_000.0

    # Feature clipping (z-score units) for numerical stability
    feature_clip: float = 5.0

    # Rookie decay half-life in career NBA minutes (matches APEX 1 / (1 + career_min / 2500))
    rookie_decay_min: float = 2500.0

    def __post_init__(self) -> None:
        require_admissible_season(self.max_season_end, phase=self.phase)
        if self.first_season_end > self.max_season_end:
            raise ValueError(
                f"first_season_end ({self.first_season_end}) > max_season_end ({self.max_season_end})"
            )
