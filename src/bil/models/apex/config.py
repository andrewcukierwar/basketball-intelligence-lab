"""Frozen configuration, predetermined Four-Factor rules, and strict admissibility guards for APEX.

Locked prior to evaluating 2024-25 and 2025-26 holdout seasons (strictly zero 2026-27 data).
"""

from __future__ import annotations

from dataclasses import dataclass

APEX_VERSION = "apex-m16-v1"
MAX_SEASON_END = 2026  # Hard upper ceiling: 2025-26 is the last admissible season (zero 2026-27).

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

# Frozen game-head and ensemble constants (locked on DEV <= 2023-24 with Astra 6.3).
SPREAD_MULTIPLIER = 1.4
DIAG_RIDGE = 30_000.0
DIAG_CLIP_Z = 3.0
ENSEMBLE_RS_WEIGHTS: tuple[float, float] = (0.50, 0.50)  # (APEX Daily H2, JALEN v2)
TOTALS_WEIGHTS: tuple[float, float] = (0.75, 0.25)  # (H4 Physics Totals, H2 Totals)
TOTALS_HL_DAYS = 600.0
TOTALS_PO_WEIGHT = 1.8
RS_LOGIT_SHIFT = 0.12
PLAYOFF_WIN_LOGIT_SCALE = 1.61


def require_admissible_season(season_end: int, max_season_end: int = MAX_SEASON_END) -> None:
    """Enforce hard upper season ceiling (never allow 2026-27 or later into APEX)."""
    if max_season_end > MAX_SEASON_END:
        raise ValueError(f"max_season_end={max_season_end} exceeds hard ceiling {MAX_SEASON_END}")
    if season_end > max_season_end:
        raise ValueError(
            f"Inadmissible season_end={season_end} exceeds allowed ceiling {max_season_end}"
        )


def require_admissible_game_id(game_id: str | int, max_season_end: int = MAX_SEASON_END) -> None:
    """Reject any NBA game_id whose encoded season_end exceeds max_season_end."""
    if max_season_end > MAX_SEASON_END:
        raise ValueError(f"max_season_end={max_season_end} exceeds hard ceiling {MAX_SEASON_END}")
    g_str = str(game_id).zfill(10)
    if len(g_str) == 10 and g_str[:3] in ("001", "002", "004", "005"):
        yy = int(g_str[3:5])
        start_year = 1900 + yy if yy >= 46 else 2000 + yy
        season_end = start_year + 1
        if season_end > max_season_end:
            raise ValueError(
                f"Inadmissible game_id={g_str} (season_end={season_end} > {max_season_end})"
            )
