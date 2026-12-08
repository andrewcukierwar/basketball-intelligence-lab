"""xPM zero-centering, team-game forecast layer and overlap/back-to-back arithmetic (#354).

Spec §3.7 and §3.8. Everything here is a pure function of arrays so the arithmetic can be
tested exactly:

- ``center`` shifts each component per side so its possession-weighted mean over the universe
  is 0. Centering is linear, so centering the components is identical to centering oXPM and
  dXPM after the stack, for any weights.
- ``team_sums`` aggregates (minutes/48) * component over a projected roster, and sends the
  projected minutes of players without a rating to the replacement value (-2 per 100).
- ``team_rating`` = core - gamma * unit_penalty + b * B2B.
- ``load_excess`` (``overlap-load``) and ``cos_overlap`` (``overlap-cos``) are the two
  preregistered overlap penalties; ``overlap-off`` is gamma = 0.

Expected minutes come from ``bil.models.team_outcomes.project_minutes`` (#39). No realized
minute enters any function here.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np
from numpy.typing import NDArray

from bil.models.xpm.features import COL, X_POSS

FloatArray = NDArray[np.float64]
IntArray = NDArray[np.int64]

REPLACEMENT = -2.0  # X1: replacement level, points per 100 (also BIL's fill for unrated minutes)
B2B_X2 = -1.70  # X2: back-to-back coefficient, points per 100 (forecast layer of `xpm` only)
FROZEN_PACE = 99.92825203252032  # #39's frozen pace (mean poss per team-game, 2021-22 and 2022-23)
TEAM_MINUTES = 240.0
LOAD_DIMS = ("usage", "ast", "oreb", "dreb")


# --- Zero-centering -------------------------------------------------------------------------


def centering_weights(current: FloatArray, previous: FloatArray | None = None) -> FloatArray:
    """(n, 2) possession weights (offense, defense) per player.

    Spec §3.7: this season's possessions before the cutoff. When a side has none (an opening
    day) use the previous season's possessions, and equal weights if none played then either."""
    out = np.asarray(current, dtype=np.float64).copy()
    for side in range(2):
        if out[:, side].sum() <= 0.0 and previous is not None:
            out[:, side] = previous[:, side]
        if out[:, side].sum() <= 0.0:
            out[:, side] = 1.0
    return out


def center(comps: FloatArray, omega: FloatArray) -> FloatArray:
    """Subtract the omega-weighted mean of each (component, side). ``comps`` is (n, C, 2)."""
    total = omega.sum(axis=0)
    mean = np.einsum("ik,ick->ck", omega, comps) / total
    return np.asarray(comps - mean[None, :, :], dtype=np.float64)


def weights_matrix(vec: FloatArray, n_components: int) -> FloatArray:
    """Stack weight vector (O weights then D weights) as a (C, 2) matrix."""
    return np.column_stack([vec[:n_components], vec[n_components:]])


def ratings(comps: FloatArray, vec: FloatArray) -> tuple[FloatArray, FloatArray]:
    """(oXPM, dXPM) per player from centered components (n, C, 2) and the stack weights."""
    w = weights_matrix(vec, comps.shape[1])
    return comps[:, :, 0] @ w[:, 0], comps[:, :, 1] @ w[:, 1]


# --- Snapshots and team sums ----------------------------------------------------------------


@dataclass
class Snapshot:
    """Centered components for one cutoff: ids sorted, ``comps`` (n, C, 2), ``as_of`` the first
    day each row may be read (a rookie's season-ahead row is dated at his debut)."""

    cutoff: int
    ids: IntArray
    comps: FloatArray
    as_of: IntArray

    def lookup(self, players: IntArray, day: int) -> tuple[NDArray[np.bool_], FloatArray]:
        """Rows readable on ``day`` (``as_of <= day``) for ``players``; others are unrated."""
        if len(self.ids) == 0:
            return np.zeros(len(players), dtype=bool), np.zeros(
                (len(players),) + self.comps.shape[1:]
            )
        at = np.minimum(np.searchsorted(self.ids, players), len(self.ids) - 1)
        found = (self.ids[at] == players) & (self.as_of[at] <= day)
        comps = np.zeros((len(players),) + self.comps.shape[1:])
        if found.any():
            comps[found] = self.comps[at[found]]
        return found, comps


def team_sums(
    snap: Snapshot, players: IntArray, minutes: FloatArray, day: int
) -> tuple[FloatArray, float]:
    """S[c, side] = sum over rated players of (m/48) * component, and U = sum over unrated
    players of m/48. Unrated minutes are valued at ``REPLACEMENT`` by ``core_rating``."""
    found, comps = snap.lookup(players, day)
    share = minutes / 48.0
    s = np.einsum("i,ick->ck", share * found, comps)
    return s, float(share[~found].sum())


def core_rating(s: FloatArray, unrated: float, vec: FloatArray) -> float:
    """Sum_i XPM_i * m_i/48 for rated players plus the replacement value for the rest."""
    w = weights_matrix(vec, s.shape[0])
    return float((s * w).sum() + REPLACEMENT * unrated)


def team_rating(core: float, unit_penalty: float, gamma: float, b: float, b2b: int) -> float:
    """T = core - gamma * penalty + b * B2B (points per 100)."""
    return core - gamma * unit_penalty + b * b2b


def game_signal(t_home: float, t_away: float, pace: float = FROZEN_PACE) -> float:
    """The predicted home margin before the home edge: (pace/100) * (T_home - T_away)."""
    return pace / 100.0 * (t_home - t_away)


# --- Overlap penalties ----------------------------------------------------------------------


def role_rates(sums: FloatArray, league: FloatArray) -> FloatArray:
    """Per-100-possession (usage, assists, offensive rebounds, defensive rebounds), padded toward
    the league rate with S7's constants in possessions (spec §3.8). ``usage`` is fga + 0.44 fta
    + tov with each part padded on its own, as ``usage_per_36`` is in §3.4."""
    poss = sums[:, COL["poss"]]
    lg_poss = float(league[COL["poss"]])

    def pad(count: FloatArray, league_count: float, x: float) -> FloatArray:
        mu = league_count / lg_poss if lg_poss > 0 else 0.0
        return np.asarray(100.0 * (count + x * mu) / (poss + x), dtype=np.float64)

    fga = sums[:, COL["fg2a"]] + sums[:, COL["fg3a"]]
    lg_fga = float(league[COL["fg2a"]] + league[COL["fg3a"]])
    usage = (
        pad(fga, lg_fga, X_POSS["fga"])
        + 0.44 * pad(sums[:, COL["fta"]], float(league[COL["fta"]]), X_POSS["fta"])
        + pad(sums[:, COL["tov"]], float(league[COL["tov"]]), X_POSS["tov"])
    )
    return np.column_stack(
        [
            usage,
            pad(sums[:, COL["ast"]], float(league[COL["ast"]]), X_POSS["ast"]),
            pad(sums[:, COL["oreb"]], float(league[COL["oreb"]]), X_POSS["oreb"]),
            pad(sums[:, COL["dreb"]], float(league[COL["dreb"]]), X_POSS["dreb"]),
        ]
    )


def load_excess(minutes: FloatArray, rates: FloatArray, mu: FloatArray) -> tuple[FloatArray, float]:
    """``overlap-load``: rho_k = sum_i (m_i/240) r_ik / mu_k and the unit penalty
    sum_k max(0, rho_k - 1). A shortfall is never rewarded."""
    rho = (minutes / TEAM_MINUTES) @ rates / mu
    return np.asarray(rho, dtype=np.float64), float(np.maximum(0.0, rho - 1.0).sum())


def cos_overlap(minutes: FloatArray, z: FloatArray) -> float:
    """S = sum_{i<j} (m_i m_j / 240^2) cos(z_i, z_j); a zero vector has cosine 0 with everyone."""
    norm = np.linalg.norm(z, axis=1)
    unit = np.divide(z, norm[:, None], out=np.zeros_like(z), where=norm[:, None] > 1e-12)
    gram = unit @ unit.T
    w = minutes / TEAM_MINUTES
    full = float(w @ gram @ w)
    diagonal = float((w * w * np.einsum("ij,ij->i", unit, unit)).sum())
    return (full - diagonal) / 2.0


def fit_gamma(
    residual: FloatArray,
    npos: FloatArray,
    unit_home: FloatArray,
    unit_away: FloatArray,
    constrained: bool = True,
) -> float:
    """Constrained least squares: gamma >= 0 minimizing sum (resid + gamma * npos/100 *
    (U_home - U_away))^2, where resid = margin - npos/100 * (h + b dB2B + stack signal)."""
    z = -(npos / 100.0) * (unit_home - unit_away)
    denominator = float(z @ z)
    value = float(z @ residual) / denominator if denominator > 0 else 0.0
    return max(0.0, value) if constrained else value


def forecast_variants(
    core_home: float,
    core_away: float,
    load: tuple[float, float],
    cos: tuple[float, float],
    b2b: tuple[int, int],
    gamma: float,
    gamma_cos: float,
    b_hat: float,
    pace: float = FROZEN_PACE,
) -> dict[str, Any]:
    """The primary game signal and the four registered game-layer variants of one team-game.

    ``xpm``: overlap-load gamma and X2's -1.70. ``overlap-off``: gamma = 0. ``overlap-cos``:
    gamma' on the cosine penalty. ``b2b-refit``: b-hat. ``b2b-off``: 0. Nothing is retuned."""

    def signal(unit: tuple[float, float], g: float, b: float) -> float:
        t_home = team_rating(core_home, unit[0], g, b, b2b[0])
        t_away = team_rating(core_away, unit[1], g, b, b2b[1])
        return game_signal(t_home, t_away, pace)

    return {
        "xpm": signal(load, gamma, B2B_X2),
        "overlap-off": signal(load, 0.0, B2B_X2),
        "overlap-cos": signal(cos, gamma_cos, B2B_X2),
        "b2b-refit": signal(load, gamma, b_hat),
        "b2b-off": signal(load, gamma, 0.0),
    }


def minute_weighted_mean(values: FloatArray, minutes: FloatArray) -> FloatArray:
    """Minute-weighted column means over the rows with positive minutes (league mu)."""
    live = minutes > 0
    if not live.any():
        return np.zeros(values.shape[1])
    return np.asarray(
        (values[live] * minutes[live, None]).sum(axis=0) / minutes[live].sum(), dtype=np.float64
    )
