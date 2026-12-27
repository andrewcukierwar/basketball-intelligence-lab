"""Frozen configuration, predetermined Four-Factor rules, H4 recursion config, and season guards.

Hardened under Issue #996 (`apex-m16-v2`):
  - Default upper season ceiling remains ``MAX_SEASON_END = 2026`` across every guarded entry point.
  - Explicitly maintainer-authorized 2026-27 evaluation requires passing
    ``max_season_end=2027, allow_authorized_2027=True``; seasons >= 2028 are always rejected.
  - H4 opponent-adjusted online recursion constants and penalties are tracked and frozen here.
"""

from __future__ import annotations

from dataclasses import dataclass

APEX_VERSION = "apex-m16-v3"
MAX_SEASON_END = 2026  # Default ceiling: 2025-26 is the last admissible season.
AUTHORIZED_LIVE_SEASON_END = (
    2027  # Maximum permitted only with explicit allow_authorized_2027=True.
)

# Predetermined Dean Oliver Four-Factor reconciliation weights (domain-theory variance shares,
# NOT fitted on any holdout season). Scales are strictly 1.0; shares sum exactly to 1.0 on each side.
FOUR_FACTOR_NAMES: tuple[str, ...] = ("shooting", "turnovers", "rebounding", "free_throws")


@dataclass(frozen=True)
class FourFactorRules:
    """Predetermined scale and residual-sharing weights for closing Four-Factor attribution."""

    size: tuple[tuple[float, float, float, float], tuple[float, float, float, float]] = (
        (1.0, 1.0, 1.0, 1.0),
        (1.0, 1.0, 1.0, 1.0),
    )
    share: tuple[tuple[float, float, float, float], tuple[float, float, float, float]] = (
        (0.55, 0.20, 0.15, 0.10),  # Offense residual allocation (Shooting > TOV > REB > FT)
        (0.45, 0.10, 0.35, 0.10),  # Defense residual allocation (Shooting > REB > TOV = FT)
    )

    def __post_init__(self) -> None:
        for side_idx, sh in enumerate(self.share):
            if abs(sum(sh) - 1.0) > 1e-12:
                raise ValueError(f"FourFactorRules.share[{side_idx}] must sum to 1.0")


FOUR_FACTOR_RULES = FourFactorRules()


@dataclass(frozen=True)
class H4RecursionConfig:
    """Tracked H4 opponent-adjusted Kalman recursion constants (DEV-calibrated <= 2024).

    Restores the original DEV-checked (<= 2024) opponent-adjusted recursion equations with
    ``game-context-v4`` coaches active; ``env_halflife_games = 30.0`` is the smooth DEV
    U-curve global optimum on 2019–24 RS Totals (18.5319 H4 / 18.4873 combined).
    """

    # Initial league levels
    init_pace_lv: float = 97.5
    init_ortg_lv: float = 108.5
    init_ftr_lv: float = 23.0
    init_r3_lv: float = 28.0
    init_hca_rs: float = 2.6
    init_hca_po: float = 3.8
    init_po_pace_shift: float = -3.2
    init_po_ortg_shift: float = -1.5
    # Offseason mean-reversion multipliers
    decay_pace: float = 0.55
    decay_ortg: float = 0.55
    decay_drtg: float = 0.55
    decay_ftr: float = 0.50
    decay_r3: float = 0.60
    # Regular-season update rates
    lr_pace_lv: float = 0.008
    lr_pace_team: float = 0.065
    lr_ortg_lv: float = 0.004
    lr_ortg_team: float = 0.045
    lr_hca_rs: float = 0.003
    lr_ftr_lv: float = 0.005
    lr_ftr_team: float = 0.040
    lr_r3_lv: float = 0.008
    lr_r3_off: float = 0.060
    lr_r3_def: float = 0.040
    # Playoff update rates
    lr_po_pace_shift: float = 0.020
    lr_po_pace_team: float = 0.050
    lr_po_ortg_shift: float = 0.010
    lr_po_ortg_team: float = 0.050
    lr_hca_po: float = 0.008
    # Outlier error clipping
    clip_pace_err: float = 18.0
    clip_ortg_err: float = 30.0
    clip_ftr_err: float = 20.0
    clip_r3_err: float = 20.0
    # Rolling league scoring environment (exact DEV U-curve optimum on 2019-24 RS: hl=30 games)
    env_init_total: float = 208.0
    env_init_weight: float = 100.0
    env_halflife_games: float = 30.0
    po_drop_init: float = -5.5
    po_drop_weight: float = 80.0
    po_drop_decay: float = 0.992
    coach_prior_games: float = 40.0


H4_RECURSION = H4RecursionConfig()

H4_PLAYER_RATE_NAMES: tuple[str, ...] = (
    "pl_poss36",
    "pl_pts36",
    "pl_fta36",
    "pl_3pa36",
    "pl_tov36",
    "pl_orb36",
    "pl_pf36",
)

H4_PENALTIES: tuple[float, ...] = (
    60.0,
    150.0,
    150.0,
    300.0,
    300.0,
    100.0,
    200.0,
    400.0,
    150.0,
    300.0,
    120.0,
    250.0,
    200.0,
    350.0,
    300.0,
    350.0,
    350.0,
    400.0,
)

# Frozen 5-stage online prior ridge penalties (possessions equivalent).
PRIOR_PENALTIES: dict[str, tuple[float, float]] = {
    "box44": (15_000.0, 35_000.0),
    "signals11": (400_000.0, 400_000.0),
    "role982_51": (650_000.0, 650_000.0),
    "rookie_gated14": (900_000.0, 900_000.0),
    "tracking14": (2_200_000.0, 2_200_000.0),
    "four_factors_box44": (20_000.0, 40_000.0),
}

# Curated enrichment feature lists (strictly sourced from nba-enrich-v2 & lagged tracking/hustle).
ROOKIE_GATED_COLS: tuple[str, ...] = (
    "college_pts",
    "college_creation",
    "college_stocks",
    "college_3",
    "eu_pts",
    "eu_creation",
    "eu_stocks",
    "gl_pts",
    "gl_creation",
    "gl_stocks",
    "height_delta",
    "span_delta",
    "reach_delta",
    "draft_strength",
)

TRACKING_CURATED_COLS: tuple[str, ...] = (
    "overall_d",
    "rim_d",
    "perim_3pt_d",
    "drives_creation",
    "catch_shoot",
    "pull_up",
    "passing_gravity",
    "paint_scoring",
    "corner_3",
    "rim_making",
    "deflections",
    "shot_pressure_screens",
    "contests36",
    "box_out36",
)

# Frozen game-head and ensemble constants (locked on DEV <= 2023-24).
SPREAD_MULTIPLIER = 1.4
DIAG_RIDGE = 30_000.0
DIAG_CLIP_Z = 3.0
ENSEMBLE_RS_WEIGHTS: tuple[float, float] = (0.50, 0.50)  # (APEX Daily H2, second RS arm)
ENSEMBLE_PO_WEIGHTS: tuple[float, float] = (0.75, 0.25)  # (APEX Daily H2, Playoff 3yr PBP RAPM)
TOTALS_WEIGHTS: tuple[float, float] = (0.75, 0.25)  # (H4 Physics Totals, H2 Totals)
TOTALS_HL_DAYS = 600.0
TOTALS_PO_WEIGHT = 1.8
RS_LOGIT_SHIFT = 0.12
PLAYOFF_WIN_LOGIT_SCALE = 1.61


@dataclass(frozen=True)
class PlayoffRapmConfig:
    """Frozen orthogonal pure-PBP 3-year Ridge RAPM Playoff second arm (selected on DEV <= 2024)."""

    ridge_lambda: float = 3500.0
    season_decay: float = 0.65
    lookback_seasons: int = 3
    po_poss_weight: float = 2.0
    unknown_player_net: float = -1.0
    hca_prior: float = 3.2
    rapm_slope_prior: float = 1.25
    rest_prior: float = 0.25
    altitude_prior: float = 0.40
    prior_penalties: tuple[float, float, float, float] = (25.0, 30.0, 50.0, 50.0)


PLAYOFF_RAPM_CONFIG = PlayoffRapmConfig()


def _hard_ceiling(allow_authorized_2027: bool) -> int:
    return AUTHORIZED_LIVE_SEASON_END if allow_authorized_2027 else MAX_SEASON_END


def require_admissible_season(
    season_end: int,
    max_season_end: int = MAX_SEASON_END,
    *,
    allow_authorized_2027: bool = False,
) -> None:
    """Enforce upper season ceiling (default 2026; 2027 requires explicit authorization flag)."""
    ceiling = _hard_ceiling(allow_authorized_2027)
    if max_season_end > ceiling:
        raise ValueError(f"max_season_end={max_season_end} exceeds hard ceiling {ceiling}")
    if season_end > max_season_end:
        raise ValueError(
            f"Inadmissible season_end={season_end} exceeds allowed ceiling {max_season_end}"
        )


def require_admissible_game_id(
    game_id: str | int,
    max_season_end: int = MAX_SEASON_END,
    *,
    allow_authorized_2027: bool = False,
) -> None:
    """Reject any NBA game_id whose encoded season_end exceeds max_season_end."""
    ceiling = _hard_ceiling(allow_authorized_2027)
    if max_season_end > ceiling:
        raise ValueError(f"max_season_end={max_season_end} exceeds hard ceiling {ceiling}")
    g_str = str(game_id).zfill(10)
    if len(g_str) == 10 and g_str[:3] in ("001", "002", "003", "004", "005", "006"):
        yy = int(g_str[3:5])
        start_year = 1900 + yy if yy >= 46 else 2000 + yy
        season_end = start_year + 1
        if season_end > max_season_end:
            raise ValueError(
                f"Inadmissible game_id={g_str} (season_end={season_end} > {max_season_end})"
            )
