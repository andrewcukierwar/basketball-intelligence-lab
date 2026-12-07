"""BPM 2.0 constants, arms and pure helpers (spec docs/research/bpm-methodology.md, #336).

Every number below is a Documented constant from S8 (Myers, "About Box Plus/Minus (BPM)",
Version 2.0) unless a comment says Original or Inferred. Nothing is fit or tuned here.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import numpy.typing as npt

# Position regression, S8 "Current" column (spec 3.2). Order: const, TRB, STL, PF, AST, BLK.
POS_REG = (2.130, 8.668, -2.486, 0.992, -3.536, 1.667)
# Role regression (spec 3.3): const, AST, ThreshPts.
ROLE_REG = (6.00, -6.642, -8.544)
THRESH_OFFSET = 0.33  # points per true shot attempt below the team average
SHRINK_MINUTES = 50.0
ROLE_PRIOR = 4.0
TEAM_MEAN = 3.0
FTA_WEIGHT = 0.44  # TSA = FGA + 0.44 * FTA (Inferred, spec 3.1)
TOL = 1e-9

# Spec 3.4. variable -> (value at 1, value at 5) for BPM and OBPM.
POSITION_COEF: dict[str, dict[str, tuple[float, float]]] = {
    "bpm": {
        "adj_pts": (0.860, 0.860),
        "fg3m": (0.389, 0.389),
        "ast": (0.580, 1.034),
        "tov": (-0.964, -0.964),
        "oreb": (0.613, 0.181),
        "dreb": (0.116, 0.181),
        "stl": (1.369, 1.008),
        "blk": (1.327, 0.703),
        "pf": (-0.367, -0.367),
    },
    "obpm": {
        "adj_pts": (0.605, 0.605),
        "fg3m": (0.477, 0.477),
        "ast": (0.476, 0.476),
        "tov": (-0.579, -0.882),
        "oreb": (0.606, 0.422),
        "dreb": (-0.112, 0.103),
        "stl": (0.177, 0.294),
        "blk": (0.725, 0.097),
        "pf": (-0.439, -0.439),
    },
}
ROLE_COEF: dict[str, dict[str, tuple[float, float]]] = {
    "bpm": {"fga": (-0.560, -0.780), "fta": (-0.246, -0.343)},
    "obpm": {"fga": (-0.330, -0.472), "fta": (-0.145, -0.208)},
}
POSITION_CONST = {"bpm": 0.818, "obpm": 1.698}  # at position 1, zero from position 3
ROLE_CONST = {"bpm": 2.774, "obpm": 0.860}  # at role 5, linear through 0 at role 3 (Inferred shape)

LEAD_BPM = 0.175  # points per 100 per point of average lead (spec 3.6)
LEAD_OBPM = 0.0875  # offensive half (Original, spec 3.6)
X_TEAM = 1007.21  # S7 pm_100 possessions, T-pad (spec 3.6)
FIT_SEASONS = range(2003, 2016)  # B: 2003-04 to 2015-16 (spec 3.5)

# Low-minute regression (spec 3.8).
EST_INTERCEPT = -4.75
EST_SLOPE = 0.175
EST_GAMES_OFFSET = 4.0
FULL_MINUTES = 450.0
OBPM_SPLIT = 1.7 / 2.0
VORP_REPLACEMENT = 2.0
SEASON_GAMES = 82.0

LISTED = {"G": 1.5, "G-F": 2.5, "F-G": 2.5, "F": 3.5, "F-C": 4.5, "C-F": 4.5, "C": 5.0}
LISTED_MISSING = 3.0


@dataclass(frozen=True)
class Arm:
    """One preregistered configuration (spec 7). Every arm is a full pipeline."""

    name: str
    pts: str = "fit"  # fit | season | off
    team: str = "sos"  # sos | raw | off | pad
    lead: bool = True
    pos3: bool = False
    carry: bool = True


ARMS = (
    Arm("bpm2"),
    Arm("t_off", team="off"),
    Arm("t_raw", team="raw"),
    Arm("lead_off", lead=False),
    Arm("t_pad", team="pad"),
    Arm("pos3", pos3=True),
    Arm("pts_season", pts="season"),
    Arm("pts_off", pts="off"),
    Arm("carry_none", carry=False),
)


def interp(pair: tuple[float, float], x: float) -> float:
    """Linear interpolation between the value at 1 and the value at 5."""
    return pair[0] + (pair[1] - pair[0]) * (x - 1.0) / 4.0


def position_constant(kind: str, position: float) -> float:
    return -POSITION_CONST[kind] * max(3.0 - position, 0.0) / 2.0


def role_constant(kind: str, role: float) -> float:
    return ROLE_CONST[kind] * (role - 3.0) / 2.0


def raw_rating(kind: str, per100: dict[str, float], position: float, role: float) -> float:
    """Raw BPM or OBPM from per-100 inputs (adj_pts already adjusted), spec 3.4."""
    total = position_constant(kind, position) + role_constant(kind, role)
    for name, pair in POSITION_COEF[kind].items():
        total += interp(pair, position) * per100[name]
    for name, pair in ROLE_COEF[kind].items():
        total += interp(pair, role) * per100[name]
    return total


def normalize_shift(
    values: npt.NDArray[np.float64],
    weights: npt.NDArray[np.float64],
    groups: npt.NDArray[np.int64],
    n_groups: int,
) -> npt.NDArray[np.float64]:
    """Per-group constant k with the weighted mean of clip(values + k, 1, 5) equal to 3.0.

    Original: S8's repeated clip-and-recenter taken to convergence by bisection (the clipped
    mean is nondecreasing in k), to |mean - 3| < 1e-9.
    """
    if n_groups == 0:
        return np.zeros(0)
    total = np.bincount(groups, weights=weights, minlength=n_groups)
    lo = np.full(n_groups, 1.0 - float(np.max(values)) - 1.0)
    hi = np.full(n_groups, 5.0 - float(np.min(values)) + 1.0)
    for _ in range(200):
        mid = (lo + hi) / 2
        clipped = np.clip(values + mid[groups], 1.0, 5.0)
        mean = np.bincount(groups, weights=weights * clipped, minlength=n_groups) / total
        below = mean < TEAM_MEAN
        lo = np.where(below, mid, lo)
        hi = np.where(below, hi, mid)
        if float((hi - lo).max()) < 1e-13:
            break
    return np.asarray((lo + hi) / 2, dtype=np.float64)
