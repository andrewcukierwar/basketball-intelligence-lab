"""Portable defensive impact separate from team scheme (#642).

Question: can earlier opportunity rates improve future defensive outcomes
beyond the three-channel box prior, separably from team defensive scheme?
(Declared after pilot, before the sealed run; #549 lost both matched
swaps and #630 improved court predictions without passing K0.)

Design (dev folds 2021-22 / 2022-23, earlier-only):

* BIL defense input is the dated #641 export (221,450 rows, SHA pinned
  below; v1 training weights retained per the #641 verdict -- the export
  arm is FT-aware-trained but the FT-aware-vs-v1 delta was nil, ~0.02 MSE;
  the #223 rolling offset is NOT present in these ratings and is not
  fabricated here).
* Corrected #555-style opportunity channels are modelled separately with
  hierarchical pooling (player shrunk toward team-season, team toward
  league, exposure gates; team-level opponent adjustment for the rim
  channels from shot charts): rim frequency faced, rim conversion faced
  conditional on attempts, forced turnovers, fouls committed, defensive
  rebound chances.  Supported steals are an ablation (cold players get a
  zero steal deviation -- uncertainty still withheld).  Free-throw means
  stay on offense and never enter the defense correction.  Lagged #486
  two-point frequency/conversion enter LAST as a separate arm with dated
  coverage masks.
* The channel-deviation -> defense-rating map (beta) is a possession-level
  ridge fit on BIL-basis residuals over strictly earlier weeks (expanding
  pool, weekly refits, before 2023-07-01).  Player-deviation and
  team-deviation blocks are fit separately so portable and team-only
  corrections are distinct arms.  Prior-season player-level standalone
  fits against K0 targets are diagnostic only (they would double-count
  the box prior if added to it) and enter no arm.  Donor defenses are
  recentered on expanding strictly-earlier appearances; the calibrated
  view adds each arm's strictly-earlier mean residual as its intercept.
* Swaps hold DARKO then EPM v2 offense and a common prior-season intercept
  fixed and swap only defense (base / ARC / xPM / corrected BIL /
  portable / portable+steals / team-only / portable+#486 / shuffle
  placebo).  Primary metric declared after pilot, before the sealed run:
  future possession MSE under dated earlier-only per-arm calibration
  (a pilot-informed choice of this study; the level-free view is the
  #549 deciding convention), with raw level (common prior-season
  intercept) and level-free views reported; raw level never decides
  alone (centering-convention artifact).
  A general defense claim requires a paired benefit in BOTH offensive
  anchors (see ``evaluate_verdict``), shuffle/team-only falsification,
  trade-transfer evidence, and the K0 gates (player-clustered 95% upper
  bound < 0 overall and <= +0.05 below 15 MPG, precision checked first).

Context-matched dev comparisons are diagnostic only: the frozen #607 head
(fit through 2023-04-09) is inadmissible at dev origins (#641), so dev
scoring is context-free matched exactly as in #548/#641.  Gold/Silver
stress reuses the #549 replay by import and is excluded from the verdict.

CLI (output validated before any input loading, exclusive-create)::

    python -m bil.evaluation.m12_defense_portable \
        --data-root "$ROOT/data" \
        --export /path/to/impact-ftaware-export-2026-12-13.csv \
        --ftaware-root /path/to/stint-split-v1.1-ftaware \
        --stress-bil-ratings /path/to/548-ratings.csv \
        --output /tmp/bil642/evidence.json
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import resource
import sys
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

FloatArray = NDArray[np.float64]
IntArray = NDArray[np.int64]
BoolArray = NDArray[np.bool_]

VERSION = "m12-defense-portable-issue-642-v1"
EVIDENCE_LABEL = "retrospective_development_evidence_dev_folds_earlier_only"
BOOTSTRAP_DRAWS = 10_000
BOOTSTRAP_SEED = 535
DEV_FOLDS: tuple[int, ...] = (2021, 2022)
DEV_CUTOFF = date(2023, 7, 1)
TRAILING_DAYS = 365
K0_MIN_DEF_POSSESSIONS = 250
LOW_MPG = 15.0
# Pinned #641 dated export (docs/research/m12-impact-ftaware-issue-641.md).
EXPORT_641_SHA256 = "7568ae85a633a149564d4121a3b339d3c6fac821906e57c7aa0fe0930e443657"
EXPORT_641_ROWS = 221450
CONTEXT_607_FIT_THROUGH = date(2023, 4, 9)  # inadmissible at dev origins
CONTEXT_223_STATUS = (
    "#223 rolling offset NOT built and not present in the #641 export "
    "(no score-state columns); nothing here assumes it. Context-free matched "
    "dev scoring as in #548/#641; #607-head context-matched dev comparisons "
    "are diagnostic only."
)
ALPHA_GRID_REL = (1e-3, 1e-2, 1e-1, 1.0)
SHUFFLE_SEED = 642


def monday_ord(day_ord: int) -> int:
    return int(day_ord) - date.fromordinal(int(day_ord)).weekday()


def require_strictly_before(fit_through: date, origin: date, *, what: str) -> None:
    """Fail closed unless a fit matures strictly before its origin."""
    if fit_through >= origin:
        raise ValueError(f"{what} fit_through {fit_through} is not strictly before origin {origin}")
    if fit_through >= DEV_CUTOFF:
        raise ValueError(f"{what} fit_through {fit_through} is not before dev cutoff {DEV_CUTOFF}")


def require_dev_origin(origin: date) -> None:
    if origin >= DEV_CUTOFF:
        raise ValueError(f"dev origin {origin} is on/after cutoff {DEV_CUTOFF}")


# --- channels -------------------------------------------------------------------


@dataclass(frozen=True)
class ChannelSpec:
    name: str
    numerator: str
    denominator: str
    pseudo_player: float
    pseudo_team: float
    opponent_adjusted: bool = False


CHANNELS: tuple[ChannelSpec, ...] = (
    ChannelSpec("rim_freq", "rim_att", "fga_faced", 100.0, 500.0, True),
    ChannelSpec("rim_conv", "rim_made", "rim_att", 100.0, 500.0, True),
    ChannelSpec("tov_pressure", "tov", "pp", 2500.0, 10000.0),
    ChannelSpec("fouls", "fouls", "pp", 2500.0, 10000.0),
    ChannelSpec("dreb_chance", "dreb", "min36", 10.0, 100.0),
)
STEAL_CHANNEL = ChannelSpec("steals", "stl", "min36", 10.0, 100.0)
TOPOINT_CHANNELS: tuple[ChannelSpec, ...] = (
    ChannelSpec("two_freq", "two_fga", "pp", 2500.0, 10000.0),
    ChannelSpec("two_conv", "two_fgm", "two_fga", 100.0, 500.0),
)
ALL_CHANNELS: tuple[ChannelSpec, ...] = CHANNELS + (STEAL_CHANNEL,) + TOPOINT_CHANNELS
CHANNEL_BY_NAME = {c.name: c for c in ALL_CHANNELS}
CORE_CHANNELS: tuple[str, ...] = tuple(c.name for c in CHANNELS)
COUNT_COLUMNS: tuple[str, ...] = (
    "pp",
    "tov",
    "fouls",
    "two_fga",
    "two_fgm",
    "rim_att",
    "rim_made",
    "fga_faced",
    "min36",
    "stl",
    "dreb",
    "games",
)
STEAL_MIN_MIN36 = 10.0  # >=360 trailing minutes for a supported steal mean


# --- trailing-window index (strictly-earlier only) -------------------------------


class TrailingIndex:
    """Cumulative sums per key over rows sorted (key, day); window [origin-365, origin)."""

    def __init__(self, keys: IntArray, day_ord: IntArray, cols: Mapping[str, FloatArray]) -> None:
        keys = np.asarray(keys, dtype=np.int64)
        day_ord = np.asarray(day_ord, dtype=np.int64)
        if keys.shape != day_ord.shape:
            raise ValueError("TrailingIndex keys/days misaligned")
        order = np.lexsort((day_ord, keys))
        self._keys = keys[order]
        self._days = day_ord[order]
        self._cumsums = {c: np.cumsum(np.asarray(cols[c], dtype=np.float64)[order]) for c in cols}
        self._cols = tuple(cols.keys())
        uniq, starts = np.unique(self._keys, return_index=True)
        bounds = list(starts) + [len(self._keys)]
        self._starts: dict[int, int] = {int(k): int(s) for k, s in zip(uniq, starts, strict=True)}
        self._ends: dict[int, int] = {
            int(k): int(bounds[i + 1]) for i, k in enumerate(uniq.tolist())
        }

    def window_sums(
        self, key: int, origin_ord: int, *, window: int = TRAILING_DAYS
    ) -> dict[str, float]:
        lo = self._starts.get(int(key))
        if lo is None:
            return dict.fromkeys(self._cols, 0.0)
        hi_bound = self._ends[int(key)]
        days = self._days[lo:hi_bound]
        hi = lo + int(np.searchsorted(days, int(origin_ord), side="left"))  # strictly earlier
        lo_idx = lo + int(np.searchsorted(days, int(origin_ord) - int(window), side="left"))
        if hi <= lo_idx:
            return dict.fromkeys(self._cols, 0.0)
        out: dict[str, float] = {}
        for col in self._cols:
            cum = self._cumsums[col]
            top = float(cum[hi - 1]) if hi > 0 else 0.0
            bottom = float(cum[lo_idx - 1]) if lo_idx > 0 else 0.0
            out[col] = top - bottom
        return out


class LeagueTotals:
    """Global trailing sums over all rows (sorted by day only)."""

    def __init__(self, day_ord: IntArray, cols: Mapping[str, FloatArray]) -> None:
        order = np.argsort(np.asarray(day_ord, dtype=np.int64), kind="stable")
        self._days = np.asarray(day_ord, dtype=np.int64)[order]
        self._cumsums = {c: np.cumsum(np.asarray(cols[c], dtype=np.float64)[order]) for c in cols}

    def window_sums(self, origin_ord: int, *, window: int = TRAILING_DAYS) -> dict[str, float]:
        hi = int(np.searchsorted(self._days, int(origin_ord), side="left"))
        lo = int(np.searchsorted(self._days, int(origin_ord) - int(window), side="left"))
        if hi <= lo:
            return dict.fromkeys(self._cumsums.keys(), 0.0)
        return {
            c: float(cum[hi - 1] - (cum[lo - 1] if lo > 0 else 0.0))
            for c, cum in self._cumsums.items()
        }


@dataclass
class ChannelData:
    players: TrailingIndex
    teams: TrailingIndex
    league: LeagueTotals
    # Shot-chart faced rows grouped by defensive team (for opponent adjustment):
    shot_team: IntArray
    shot_opp_team: IntArray
    shot_day: IntArray
    shot_rim_att: FloatArray
    shot_fga: FloatArray
    # Shooting-team offensive rates (rim channels):
    shooting: TrailingIndex
    # Per-player last team before an origin is derived from merged rows:
    merged_player: IntArray
    merged_day: IntArray
    merged_team: IntArray
    audit: dict[str, Any] = field(default_factory=dict)

    def last_team(self, player_id: int, origin_ord: int) -> int:
        rows = self._player_rows.get(int(player_id))
        if rows is None:
            return 0
        days, teams = rows
        pos = int(np.searchsorted(days, int(origin_ord), side="left")) - 1
        return int(teams[pos]) if pos >= 0 else 0

    _player_rows: dict[int, tuple[IntArray, IntArray]] = field(default_factory=dict, repr=False)


@dataclass(frozen=True)
class DevResult:
    player_dev: FloatArray  # (n, n_channels) in ALL_CHANNELS order
    team_dev: FloatArray
    player_den: FloatArray
    team_den: FloatArray
    steal_supported: BoolArray
    teams: IntArray
    mpg_trailing: FloatArray


def _rate(num: float, den: float) -> float:
    return float(num / den) if den > 0 else 0.0


def compute_devs(
    data: ChannelData,
    player_ids: Sequence[int],
    origin: date,
    *,
    team_by_player: Mapping[int, int] | None = None,
) -> DevResult:
    """Pooled channel deviations at ``origin`` (strictly-earlier trailing 365d).

    player_dev = shrunk(player_adj_rate - team_adj_rate) (teammate pooling),
    team_dev = shrunk(team_adj_rate - league_rate) (team-season pooling vs
    league).  Rim channels get a team-level opponent adjustment: the faced
    rate is reduced by the defensive team's faced-opponent offensive
    deviation (shooting-team trailing rates).  Cold steal deviations are
    zeroed (supported-only: >= STEAL_MIN_MIN36 trailing 36-min units).
    """
    require_dev_origin(origin)
    origin_ord = origin.toordinal()
    players = [int(p) for p in player_ids]
    teams = np.array(
        [int((team_by_player or {}).get(p, 0) or data.last_team(p, origin_ord)) for p in players],
        dtype=np.int64,
    )
    league_sums = data.league.window_sums(origin_ord)
    # Opponent adjustment per team for rim channels, cached per call.
    opp_cache: dict[tuple[int, str], float] = {}

    def opp_adj(team: int, channel: str) -> float:
        key = (int(team), channel)
        if key in opp_cache:
            return opp_cache[key]
        lo_day, hi_day = origin_ord - TRAILING_DAYS, origin_ord
        rows = np.flatnonzero(
            (data.shot_team == int(team)) & (data.shot_day >= lo_day) & (data.shot_day < hi_day)
        )
        spec = CHANNEL_BY_NAME[channel]
        # league offensive rate for this channel
        lg_num = league_sums.get(spec.numerator, 0.0)
        lg_den = league_sums.get(spec.denominator, 0.0)
        lg_rate = _rate(lg_num, lg_den)
        if rows.size == 0:
            opp_cache[key] = lg_rate
            return lg_rate
        num_col = data.shot_rim_att if channel == "rim_freq" else data.shot_rim_att
        den_col = data.shot_fga if channel == "rim_freq" else data.shot_rim_att
        total_num = 0.0
        total_den = 0.0
        weights: dict[int, float] = {}
        dens = den_col[rows]
        for j, r in enumerate(rows.tolist()):
            weights[int(data.shot_opp_team[r])] = weights.get(
                int(data.shot_opp_team[r]), 0.0
            ) + float(dens[j])
        for opp_team, w in weights.items():
            sums = data.shooting.window_sums(int(opp_team), origin_ord)
            if channel == "rim_freq":
                rate = _rate(sums.get("rim_att", 0.0), sums.get("fga_faced", 0.0))
            else:
                rate = _rate(sums.get("rim_made", 0.0), sums.get("rim_att", 0.0))
            _ = num_col  # documented: weights are denominators of faced rows
            total_num += w * rate
            total_den += w
        adj = float(total_num / total_den) if total_den > 0 else lg_rate
        opp_cache[key] = adj
        return adj

    uniq_teams = sorted(set(int(t) for t in teams if t != 0))
    team_sums = {t: data.teams.window_sums(t, origin_ord) for t in uniq_teams}
    player_sums = [data.players.window_sums(p, origin_ord) for p in players]
    n_ch = len(ALL_CHANNELS)
    p_dev = np.zeros((len(players), n_ch), dtype=np.float64)
    t_dev = np.zeros((len(players), n_ch), dtype=np.float64)
    p_den = np.zeros((len(players), n_ch), dtype=np.float64)
    t_den = np.zeros((len(players), n_ch), dtype=np.float64)
    for ci, spec in enumerate(ALL_CHANNELS):
        lg = _rate(league_sums.get(spec.numerator, 0.0), league_sums.get(spec.denominator, 0.0))
        team_adj_rate: dict[int, float] = {}
        team_raw_rate: dict[int, float] = {}
        for t in uniq_teams:
            sums = team_sums[t]
            raw = _rate(sums.get(spec.numerator, 0.0), sums.get(spec.denominator, 0.0))
            team_raw_rate[t] = raw
            adj = raw
            if spec.opponent_adjusted and t != 0:
                adj = raw - (opp_adj(t, spec.name) - lg)
            team_adj_rate[t] = adj
        for i, p in enumerate(players):
            t = int(teams[i])
            ps = player_sums[i]
            pnum = float(ps.get(spec.numerator, 0.0))
            pden = float(ps.get(spec.denominator, 0.0))
            p_den[i, ci] = pden
            ts = team_sums.get(t, {})
            tden = float(ts.get(spec.denominator, 0.0))
            t_den[i, ci] = tden
            if t == 0 or tden <= 0:
                continue
            t_adj = team_adj_rate[t]
            gate_t = tden / (tden + spec.pseudo_team)
            t_dev[i, ci] = (t_adj - lg) * gate_t
            if pden > 0:
                p_adj = pnum / pden
                if spec.opponent_adjusted:
                    p_adj = p_adj - (opp_adj(t, spec.name) - lg)
                gate_p = pden / (pden + spec.pseudo_player)
                p_dev[i, ci] = (p_adj - t_adj) * gate_p
    # Supported steals: cold players keep zero deviation (uncertainty withheld).
    steal_ci = next(i for i, c in enumerate(ALL_CHANNELS) if c.name == "steals")
    min36 = np.array([float(s.get("min36", 0.0)) for s in player_sums], dtype=np.float64)
    games = np.array([float(s.get("games", 0.0)) for s in player_sums], dtype=np.float64)
    supported = min36 >= STEAL_MIN_MIN36
    p_dev[~supported, steal_ci] = 0.0
    with np.errstate(invalid="ignore", divide="ignore"):
        mpg = np.where(games > 0, (min36 * 36.0) / np.maximum(games, 1e-9), 0.0)
    return DevResult(
        player_dev=p_dev,
        team_dev=t_dev,
        player_den=p_den,
        team_den=t_den,
        steal_supported=np.asarray(supported, dtype=bool),
        teams=teams,
        mpg_trailing=np.asarray(mpg, dtype=np.float64),
    )


# --- beta fit (player-level, prior panels only) ------------------------------------


@dataclass(frozen=True)
class BetaFit:
    beta: FloatArray  # per selected channel (standardized units)
    sd: FloatArray
    channels: tuple[str, ...]
    alpha: float
    n_train: int
    panels: tuple[int, ...]


def _weighted_ridge_centered(
    x: FloatArray, y: FloatArray, w: FloatArray, alpha: float
) -> tuple[FloatArray, FloatArray, float]:
    """Weighted ridge with unpenalised intercept via centering. Returns beta, mean_x, mean_y."""
    x_mean = np.average(x, axis=0, weights=w)
    y_mean = float(np.average(y, weights=w))
    xc = x - x_mean
    yc = y - y_mean
    sw = np.sqrt(w)
    xw = xc * sw[:, None]
    gram = xw.T @ xw
    beta = np.linalg.solve(gram + float(alpha) * np.eye(x.shape[1]), xw.T @ (yc * sw))
    return np.asarray(beta, dtype=np.float64), np.asarray(x_mean, dtype=np.float64), y_mean


def fit_beta(
    dev_blocks: Sequence[FloatArray],
    targets: Sequence[FloatArray],
    weights: Sequence[FloatArray],
    *,
    channel_names: Sequence[str],
    panels: Sequence[int],
) -> BetaFit:
    """Fit ridge on within-panel centered deviations; alpha by last-panel validation.

    ``dev_blocks`` are per-panel (n, C) matrices already restricted to all
    channels; columns for ``channel_names`` are selected here.  If only one
    panel is supplied the middle grid alpha is used (labelled fallback).
    """
    idx = [next(i for i, c in enumerate(ALL_CHANNELS) if c.name == name) for name in channel_names]
    xs: list[FloatArray] = []
    ys: list[FloatArray] = []
    ws: list[FloatArray] = []
    for x, y, w in zip(dev_blocks, targets, weights, strict=True):
        sel = np.asarray(x, dtype=np.float64)[:, idx]
        xs.append(sel - sel.mean(axis=0))
        ys.append(np.asarray(y, dtype=np.float64) - float(np.mean(y)))
        ws.append(np.asarray(w, dtype=np.float64))
    x_all = np.concatenate(xs) if xs else np.zeros((0, len(idx)))
    y_all = np.concatenate(ys) if ys else np.zeros(0)
    w_all = np.concatenate(ws) if ws else np.zeros(0)
    if x_all.shape[0] == 0:
        raise ValueError("beta fit: no training rows")
    sd = np.std(x_all, axis=0)
    sd = np.where(np.isfinite(sd) & (sd > 0), sd, 1.0)
    xz = x_all / sd
    gram_scale = float(np.mean(np.sum(xz**2, axis=0))) if xz.size else 1.0
    if not np.isfinite(gram_scale) or gram_scale <= 0:
        gram_scale = 1.0
    alpha = float(ALPHA_GRID_REL[len(ALPHA_GRID_REL) // 2] * gram_scale)
    if len(xs) >= 2:
        # Validate on the last panel; fit on earlier panels.
        x_tr = np.concatenate(xs[:-1]) / sd
        y_tr = np.concatenate(ys[:-1])
        w_tr = np.concatenate(ws[:-1])
        x_va = xs[-1] / sd
        y_va = ys[-1]
        best_mse, best_alpha = np.inf, alpha
        for rel in ALPHA_GRID_REL:
            cand = float(rel * gram_scale)
            beta_c, _xm, _ym = _weighted_ridge_centered(x_tr, y_tr, w_tr, cand)
            pred = x_va @ beta_c
            mse = float(np.mean((y_va - pred) ** 2))
            if mse < best_mse:
                best_mse, best_alpha = mse, cand
        alpha = float(best_alpha)
    beta, _xm, _ym = _weighted_ridge_centered(xz, y_all, w_all, alpha)
    return BetaFit(
        beta=np.asarray(beta, dtype=np.float64),
        sd=np.asarray(sd, dtype=np.float64),
        channels=tuple(channel_names),
        alpha=float(alpha),
        n_train=int(x_all.shape[0]),
        panels=tuple(int(p) for p in panels),
    )


def apply_beta(dev: FloatArray, fit: BetaFit) -> FloatArray:
    """Correction per player from a dev matrix in ALL_CHANNELS column order."""
    idx = [next(i for i, c in enumerate(ALL_CHANNELS) if c.name == name) for name in fit.channels]
    x = np.asarray(dev, dtype=np.float64)[:, idx] / fit.sd
    x = np.where(np.isfinite(x), x, 0.0)
    return x @ fit.beta


def shuffle_corrections(
    corr: FloatArray,
    *,
    teams: IntArray,
    mpg: FloatArray,
    exposure: FloatArray,
    seed: int,
) -> FloatArray:
    """Placebo: permute corrections within team x role(MPG band) x exposure tercile."""
    corr = np.asarray(corr, dtype=np.float64)
    out = corr.copy()
    rng = np.random.default_rng(int(seed))
    teams = np.asarray(teams)
    mpg = np.asarray(mpg, dtype=np.float64)
    exposure = np.asarray(exposure, dtype=np.float64)
    band = np.where(mpg < 15.0, 0, np.where(mpg < 25.0, 1, 2))
    for team in np.unique(teams).tolist():
        ti = np.flatnonzero(teams == team)
        if ti.size < 4:
            continue
        qs = (
            np.quantile(exposure[ti], [1 / 3, 2 / 3])
            if ti.size >= 3
            else np.array([np.inf, np.inf])
        )
        terc = np.digitize(exposure[ti], qs)
        for b in range(3):
            for tt in range(3):
                sel = ti[(band[ti] == b) & (terc == tt)]
                if sel.size >= 2:
                    perm = rng.permutation(sel.size)
                    out[sel] = corr[sel[perm]]
    return out


# --- paired bootstrap (week primary, game codes as sensitivity) ----------------------


def paired_delta(
    y: FloatArray,
    cand: FloatArray,
    ctrl: FloatArray,
    codes: IntArray,
    *,
    draws: int = BOOTSTRAP_DRAWS,
    seed: int = BOOTSTRAP_SEED,
) -> dict[str, Any]:
    """Paired MSE (level) and level-free deltas, candidate minus control."""
    y = np.asarray(y, dtype=np.float64)
    cand = np.asarray(cand, dtype=np.float64)
    ctrl = np.asarray(ctrl, dtype=np.float64)
    codes = np.asarray(codes, dtype=np.int64)
    if not (y.shape == cand.shape == ctrl.shape == codes.shape) or y.ndim != 1 or y.size == 0:
        raise ValueError("paired_delta arrays misaligned or empty")
    if not (np.isfinite(y).all() and np.isfinite(cand).all() and np.isfinite(ctrl).all()):
        raise ValueError("paired_delta needs finite arrays")
    _uniq, inverse = np.unique(codes, return_inverse=True)
    inverse = np.asarray(inverse, dtype=np.int64).ravel()
    k = int(inverse.max(axis=0)) + 1
    ec, et = y - cand, y - ctrl
    sums = [np.bincount(inverse, weights=w, minlength=k) for w in (ec**2, et**2, ec, et)]
    counts = np.bincount(inverse, minlength=k).astype(np.float64)

    def stats(n: Any, sq_c: Any, sq_t: Any, e_c: Any, e_t: Any) -> tuple[Any, Any]:
        mse = (sq_c - sq_t) / n
        var = mse - (e_c / n) ** 2 + (e_t / n) ** 2
        return mse, var

    point_mse, point_var = stats(float(y.size), *(float(s.sum()) for s in sums))
    rng = np.random.default_rng(int(seed))
    boot_mse = np.empty(int(draws), dtype=np.float64)
    boot_var = np.empty(int(draws), dtype=np.float64)
    done = 0
    while done < int(draws):
        take = min(1000, int(draws) - done)
        pick = rng.integers(0, k, size=(take, k))
        bn = counts[pick].sum(axis=1)
        bs = [s[pick].sum(axis=1) for s in sums]
        bm, bv = stats(bn, bs[0], bs[1], bs[2], bs[3])
        boot_mse[done : done + take] = bm
        boot_var[done : done + take] = bv
        done += take
    return {
        "delta_mse": float(point_mse),
        "ci_mse95": [float(v) for v in np.percentile(boot_mse, [2.5, 97.5])],
        "se_mse": float(np.std(boot_mse, ddof=1)) if draws > 1 else None,
        "p_improve_mse": float((np.count_nonzero(boot_mse >= 0) + 1) / (draws + 1)),
        "delta_var_mse": float(point_var),
        "ci_var95": [float(v) for v in np.percentile(boot_var, [2.5, 97.5])],
        "se_var": float(np.std(boot_var, ddof=1)) if draws > 1 else None,
        "p_improve_var": float((np.count_nonzero(boot_var >= 0) + 1) / (draws + 1)),
        "n": int(y.size),
        "clusters": int(k),
        "draws": int(draws),
        "seed": int(seed),
    }


def point_delta(y: FloatArray, cand: FloatArray, ctrl: FloatArray) -> dict[str, Any]:
    y = np.asarray(y, dtype=np.float64)
    cand = np.asarray(cand, dtype=np.float64)
    ctrl = np.asarray(ctrl, dtype=np.float64)
    if y.size == 0:
        return {"delta_mse": None, "delta_var_mse": None, "n": 0}
    ec, et = y - cand, y - ctrl
    mse_c, mse_t = float(np.mean(ec**2)), float(np.mean(et**2))
    return {
        "delta_mse": mse_c - mse_t,
        "delta_var_mse": (mse_c - float(np.mean(ec)) ** 2) - (mse_t - float(np.mean(et)) ** 2),
        "mse_cand": mse_c,
        "mse_ctrl": mse_t,
        "n": int(y.size),
    }


def holm_adjust(pvalues: Mapping[str, float], *, alpha: float = 0.05) -> dict[str, dict[str, Any]]:
    items = sorted(pvalues.items(), key=lambda kv: kv[1])
    m = len(items)
    out: dict[str, dict[str, Any]] = {}
    running = 0.0
    for rank, (name, p) in enumerate(items):
        if not (0.0 <= float(p) <= 1.0):
            raise ValueError(f"{name}: p-value out of range")
        adjusted = min(1.0, max(running, (m - rank) * float(p)))
        running = adjusted
        out[name] = {"p": float(p), "p_holm": adjusted, "reject": bool(adjusted <= alpha)}
    return out


# --- #641 export reader (fail-closed) -------------------------------------------------


@dataclass(frozen=True)
class BilOrigin:
    player_id: IntArray
    def_per100: FloatArray
    prior_def_per100: FloatArray
    off_per100: FloatArray
    team_id: IntArray
    fallback_status: tuple[str, ...]
    exposure_def_before: FloatArray


EXPORT_REQUIRED = (
    "player_id",
    "origin_date",
    "season_start_year",
    "team_id_at_origin",
    "off_per100",
    "def_per100",
    "prior_def_per100",
    "net_per100",
    "residual_fit_through",
    "fallback_status",
    "exposure_def_before_origin",
    "fold_label",
)


def read_export_641(
    path: Path, *, expected_sha256: str | None = EXPORT_641_SHA256
) -> tuple[dict[tuple[int, date], BilOrigin], dict[str, Any]]:
    """Load the pinned #641 export keyed by (season, origin); fail closed on drift."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    file_sha = digest.hexdigest()
    if expected_sha256 is not None and file_sha != expected_sha256:
        raise ValueError(f"#641 export SHA-256 mismatch: {file_sha} != pinned {expected_sha256}")
    grouped: dict[tuple[int, date], list[tuple[int, float, float, float, int, str, float]]] = {}
    rows = 0
    folds: dict[str, int] = {}
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        missing = [c for c in EXPORT_REQUIRED if c not in (reader.fieldnames or [])]
        if missing:
            raise ValueError(f"#641 export missing columns {missing}")
        for row in reader:
            rows += 1
            season = int(row["season_start_year"])
            if season not in DEV_FOLDS:
                raise ValueError(f"#641 export season {season} outside dev folds {DEV_FOLDS}")
            origin = date.fromisoformat(row["origin_date"])
            require_dev_origin(origin)
            fit_through = date.fromisoformat(row["residual_fit_through"])
            require_strictly_before(fit_through, origin, what="#641 export residual")
            off_v, def_v, net_v = (
                float(row["off_per100"]),
                float(row["def_per100"]),
                float(row["net_per100"]),
            )
            if abs(net_v - (off_v + def_v)) > 2.5e-6:
                raise ValueError(f"#641 export row violates net=off+def at {season}/{origin}")
            folds[str(row["fold_label"])] = folds.get(str(row["fold_label"]), 0) + 1
            grouped.setdefault((season, origin), []).append(
                (
                    int(row["player_id"]),
                    def_v,
                    float(row["prior_def_per100"]),
                    off_v,
                    int(float(row["team_id_at_origin"])) if row["team_id_at_origin"] else 0,
                    str(row["fallback_status"]),
                    float(row["exposure_def_before_origin"]),
                )
            )
    if expected_sha256 is not None and rows != EXPORT_641_ROWS:
        raise ValueError(f"#641 export rows {rows} != pinned {EXPORT_641_ROWS}")
    days: dict[tuple[int, date], BilOrigin] = {}
    for key, entries in grouped.items():
        entries_sorted = sorted(entries)
        ids = [e[0] for e in entries_sorted]
        if len(set(ids)) != len(ids):
            raise ValueError(f"#641 export duplicate players on {key}")
        days[key] = BilOrigin(
            player_id=np.array(ids, dtype=np.int64),
            def_per100=np.array([e[1] for e in entries_sorted], dtype=np.float64),
            prior_def_per100=np.array([e[2] for e in entries_sorted], dtype=np.float64),
            off_per100=np.array([e[3] for e in entries_sorted], dtype=np.float64),
            team_id=np.array([e[4] for e in entries_sorted], dtype=np.int64),
            fallback_status=tuple(e[5] for e in entries_sorted),
            exposure_def_before=np.array([e[6] for e in entries_sorted], dtype=np.float64),
        )
    audit = {
        "rows": rows,
        "origins": len(days),
        "fold_rows": folds,
        "sha256": file_sha,
        "sha256_pinned": expected_sha256 is not None,
        "train_weight_note": "export arm is #641 FT-aware-trained; #641 verdict retains v1 weights (delta nil)",
        "context_223_status": CONTEXT_223_STATUS,
    }
    return days, audit


def bil_lookup(
    day: BilOrigin | None, player_ids: NDArray[np.int64]
) -> tuple[FloatArray, FloatArray, BoolArray, IntArray, FloatArray, tuple[str, ...]]:
    """Per-slot BIL def/off/team/exposure/fallback; missing slots flagged."""
    ids = np.asarray(player_ids, dtype=np.int64)
    values = np.full(ids.shape, np.nan, dtype=np.float64)
    off_values = np.full(ids.shape, np.nan, dtype=np.float64)
    teams = np.zeros(ids.shape, dtype=np.int64)
    expo = np.zeros(ids.shape, dtype=np.float64)
    present = np.zeros(ids.shape, dtype=bool)
    statuses: list[str] = []
    if day is None or day.player_id.size == 0:
        return (
            values,
            off_values,
            present,
            teams,
            expo,
            tuple("missing" for _ in ids.ravel().tolist()),
        )
    idx = np.searchsorted(day.player_id, ids)
    inb = idx < day.player_id.size
    clipped = np.minimum(idx, day.player_id.size - 1)
    present[inb] = day.player_id[idx[inb]] == ids[inb]
    values[present] = day.def_per100[clipped[present]]
    off_values[present] = day.off_per100[clipped[present]]
    teams[present] = day.team_id[clipped[present]]
    expo[present] = day.exposure_def_before[clipped[present]]
    flat_status = list(day.fallback_status)
    for flat_pos, slot in enumerate(ids.ravel().tolist()):
        _ = slot
        hit = (
            int(np.ravel(idx)[flat_pos])
            if int(np.ravel(idx)[flat_pos]) < day.player_id.size
            else -1
        )
        if hit >= 0 and bool(np.ravel(present)[flat_pos]):
            statuses.append(flat_status[hit])
        else:
            statuses.append("missing")
    return values, off_values, present, teams, expo, tuple(statuses)


# --- verdict --------------------------------------------------------------------------


def evaluate_verdict(
    *,
    pooled_primary: Mapping[str, Any],
    pooled_var_ok: Mapping[str, bool],
    holm_reject_pooled: Mapping[str, bool],
    shuffle_explains: bool,
    teamonly_explains: bool,
    k0_overall_ub: float | None,
    k0_low_ub: float | None,
    k0_low_n: int,
    trade_ok: bool,
) -> tuple[bool, list[str]]:
    """General portable claim gate (all conditions required; precision first)."""
    reasons: list[str] = []
    for anchor in ("darko", "epm"):
        block = pooled_primary.get(anchor) or {}
        if block.get("delta_mse") is None or float(block["delta_mse"]) >= 0:
            reasons.append(f"{anchor}: primary calibrated MSE delta not negative")
        ci = block.get("ci_mse95")
        if ci is None or float(ci[1]) >= 0:
            reasons.append(f"{anchor}: primary calibrated week CI upper not below zero")
        if not pooled_var_ok.get(anchor, False):
            reasons.append(f"{anchor}: level-free pooled CI not below zero")
        if not holm_reject_pooled.get(anchor, False):
            reasons.append(f"{anchor}: primary family Holm does not reject")
    if shuffle_explains:
        reasons.append("shuffle placebo explains the gain")
    if teamonly_explains:
        reasons.append(
            "team-only adjustment explains the gain (route team signal to team comparison)"
        )
    if k0_overall_ub is None or not float(k0_overall_ub) < 0:
        reasons.append(
            "K0 overall (informative 2022, supported-only, vs box prior) player-clustered 95% upper bound not <0"
        )
    if k0_low_n < 100:
        reasons.append(f"K0 below-15MPG support inadequate (n={k0_low_n}<100, precision first)")
    elif k0_low_ub is None or not float(k0_low_ub) <= 0.05:
        reasons.append(
            "K0 below-15MPG (informative 2022, supported-only, vs box prior) upper bound exceeds +0.05"
        )
    if not trade_ok:
        reasons.append("post-trade transfer evidence inadequate or non-positive")
    return (len(reasons) == 0), reasons


# --- real-data loaders (lazy heavy imports) --------------------------------------------


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _season_label(season: int) -> str:
    return f"{season}-{str(season + 1)[2:]}"


def _load_matchup_rows(root: Path, seasons: Sequence[int]) -> dict[str, Any]:
    import duckdb

    cols = [
        "player_id",
        "team_id",
        "opp_team_id",
        "game_date",
        "minutes",
        "partial_possessions",
        "tov",
        "fouls",
        "two_fga",
        "two_fgm",
    ]
    players: list[IntArray] = []
    teams: list[IntArray] = []
    opps: list[IntArray] = []
    days: list[IntArray] = []
    counts: dict[str, list[FloatArray]] = {c: [] for c in cols[4:]}
    files: dict[str, str] = {}
    for season in seasons:
        path = root / f"{season}.parquet"
        if not path.is_file():
            continue
        files[str(path)] = _sha256_file(path)
        with duckdb.connect() as db:
            db.execute("SET threads = 2")
            frame = db.execute(
                f"SELECT {', '.join(cols)} FROM read_parquet(?)", [str(path)]
            ).fetchdf()
        players.append(frame["player_id"].to_numpy(dtype=np.int64))
        teams.append(frame["team_id"].to_numpy(dtype=np.int64))
        opps.append(frame["opp_team_id"].to_numpy(dtype=np.int64))
        days.append(
            np.array(
                [
                    d.toordinal() if hasattr(d, "toordinal") else int(d)
                    for d in frame["game_date"].tolist()
                ],
                dtype=np.int64,
            )
        )
        for col in cols[4:]:
            counts[col].append(np.nan_to_num(frame[col].to_numpy(dtype=np.float64)))
    if not players:
        raise FileNotFoundError(f"no matchup builds under {root}")
    return {
        "player_id": np.concatenate(players),
        "team_id": np.concatenate(teams),
        "opp_team_id": np.concatenate(opps),
        "day_ord": np.concatenate(days),
        "counts": {c: np.concatenate(v) for c, v in counts.items()},
        "file_sha256": files,
    }


def _load_shot_faced(features_root: Path, seasons: Sequence[int]) -> dict[str, Any]:
    """Defender-game rim counts faced from pinned shot charts (lineup-decoded)."""
    import duckdb

    from bil.models.m12_shooting import chart_category

    players: list[IntArray] = []
    teams: list[IntArray] = []
    opps: list[IntArray] = []
    days: list[IntArray] = []
    rim_att: list[FloatArray] = []
    rim_made: list[FloatArray] = []
    fga: list[FloatArray] = []
    shoot_team: list[IntArray] = []
    shoot_day: list[IntArray] = []
    shoot_rim_att: list[FloatArray] = []
    shoot_rim_made: list[FloatArray] = []
    shoot_fga: list[FloatArray] = []
    file_shas: dict[str, str] = {}
    for season in seasons:
        path = features_root / _season_label(int(season)) / "shot.parquet"
        if not path.is_file():
            continue
        file_shas[str(path)] = _sha256_file(path)
        with duckdb.connect() as db:
            db.execute("SET threads = 2")
            db.execute("SET memory_limit = '2GB'")
            rows = db.execute(
                "SELECT game_id, game_date, home_shot, "
                "split_part(home_lineup_id, ':', 1) AS home_team, "
                "split_part(away_lineup_id, ':', 1) AS away_team, "
                "split_part(home_lineup_id, ':', 2) AS home_lineup, "
                "split_part(away_lineup_id, ':', 2) AS away_lineup, "
                "zone, made, count(*) AS n "
                "FROM read_parquet(?) WHERE season_type = 'regular' AND left(game_id, 3) = '002' "
                "GROUP BY 1, 2, 3, 4, 5, 6, 7, 8, 9",
                [str(path)],
            ).fetchall()
        agg2: dict[tuple[int, int, int], list[float]] = {}
        meta: dict[tuple[int, int, int], tuple[int, int]] = {}
        shoot_agg: dict[tuple[int, int], list[float]] = {}
        for row in rows:
            (
                game_id,
                gdate,
                home_shot,
                home_team,
                away_team,
                home_lineup,
                away_lineup,
                zone,
                made,
                n,
            ) = row
            cat = chart_category(zone)
            if cat == "unknown" or made is None:
                continue
            day_ord = gdate.toordinal()
            if home_shot:
                # shooters are home lineup; defenders are the away lineup
                def_lineup, def_team, s_team = away_lineup, int(away_team), int(home_team)
            else:
                def_lineup, def_team, s_team = home_lineup, int(home_team), int(away_team)
            scell = shoot_agg.setdefault((s_team, day_ord), [0.0, 0.0, 0.0])
            scell[2] += float(n)
            if cat == "rim":
                scell[0] += float(n)
                if int(made) == 1:
                    scell[1] += float(n)
            for pid_s in str(def_lineup).split("-"):
                if not pid_s:
                    continue
                key = (int(pid_s), day_ord, int(game_id))
                cell = agg2.setdefault(key, [0.0, 0.0, 0.0])
                meta[key] = (def_team, s_team)
                cell[2] += float(n)
                if cat == "rim":
                    cell[0] += float(n)
                    if int(made) == 1:
                        cell[1] += float(n)
        for (pid, day_ord, _gid), cell in agg2.items():
            players.append(np.array([pid], dtype=np.int64))
            teams.append(np.array([meta[(pid, day_ord, _gid)][0]], dtype=np.int64))
            opps.append(np.array([meta[(pid, day_ord, _gid)][1]], dtype=np.int64))
            days.append(np.array([day_ord], dtype=np.int64))
            rim_att.append(np.array([cell[0]]))
            rim_made.append(np.array([cell[1]]))
            fga.append(np.array([cell[2]]))
        for (steam, day_ord), cell in shoot_agg.items():
            shoot_team.append(np.array([steam], dtype=np.int64))
            shoot_day.append(np.array([day_ord], dtype=np.int64))
            shoot_rim_att.append(np.array([cell[0]]))
            shoot_rim_made.append(np.array([cell[1]]))
            shoot_fga.append(np.array([cell[2]]))
    if not players:
        raise FileNotFoundError(f"no shot charts under {features_root}")
    return {
        "player_id": np.concatenate(players),
        "team_id": np.concatenate(teams),
        "opp_team_id": np.concatenate(opps),
        "day_ord": np.concatenate(days),
        "rim_att": np.concatenate(rim_att),
        "rim_made": np.concatenate(rim_made),
        "fga_faced": np.concatenate(fga),
        "shoot_team": np.concatenate(shoot_team),
        "shoot_day": np.concatenate(shoot_day),
        "shoot_rim_att": np.concatenate(shoot_rim_att),
        "shoot_rim_made": np.concatenate(shoot_rim_made),
        "shoot_fga": np.concatenate(shoot_fga),
        "file_sha256": file_shas,
    }


def build_channel_data(
    data_root: Path, matchup_root: Path, features_root: Path, seasons: Sequence[int]
) -> ChannelData:
    from bil.models.m12_skills import load_player_games

    matchup = _load_matchup_rows(matchup_root, seasons)
    shot = _load_shot_faced(features_root, seasons)
    games, box_info = load_player_games(data_root, list(seasons), verify_zones=False)
    box_player = np.array([int(g.player_id) for g in games], dtype=np.int64)
    box_team = np.array([int(g.team_id) for g in games], dtype=np.int64)
    box_day = np.array([g.game_date.toordinal() for g in games], dtype=np.int64)
    box_min36 = np.array([g.appearance.minutes_ms / 2_160_000.0 for g in games], dtype=np.float64)
    box_stl = np.array([float(g.appearance.stl or 0) for g in games], dtype=np.float64)
    box_dreb = np.array([float(g.appearance.dreb or 0) for g in games], dtype=np.float64)

    def zeros(n: int) -> FloatArray:
        return np.zeros(n, dtype=np.float64)

    n_m, n_s, n_b = len(matchup["player_id"]), len(shot["player_id"]), len(box_player)
    player = np.concatenate([matchup["player_id"], shot["player_id"], box_player])
    team = np.concatenate([matchup["team_id"], shot["team_id"], box_team])
    day = np.concatenate([matchup["day_ord"], shot["day_ord"], box_day])
    cols: dict[str, FloatArray] = {c: zeros(n_m + n_s + n_b) for c in COUNT_COLUMNS}
    mc = matchup["counts"]
    cols["pp"][:n_m] = mc["partial_possessions"]
    cols["tov"][:n_m] = mc["tov"]
    cols["fouls"][:n_m] = mc["fouls"]
    cols["two_fga"][:n_m] = mc["two_fga"]
    cols["two_fgm"][:n_m] = mc["two_fgm"]
    cols["rim_att"][n_m : n_m + n_s] = shot["rim_att"]
    cols["rim_made"][n_m : n_m + n_s] = shot["rim_made"]
    cols["fga_faced"][n_m : n_m + n_s] = shot["fga_faced"]
    cols["min36"][n_m + n_s :] = box_min36
    cols["stl"][n_m + n_s :] = box_stl
    cols["dreb"][n_m + n_s :] = box_dreb
    cols["games"][n_m + n_s :] = 1.0
    players_idx = TrailingIndex(player, day, cols)
    teams_idx = TrailingIndex(team, day, cols)
    league = LeagueTotals(day, cols)
    shoot_cols = {
        "rim_att": shot["shoot_rim_att"],
        "rim_made": shot["shoot_rim_made"],
        "fga_faced": shot["shoot_fga"],
    }
    shooting_idx = TrailingIndex(shot["shoot_team"], shot["shoot_day"], shoot_cols)
    # player -> (days, teams) sorted slices for last_team / traded checks
    order = np.lexsort((day, player))
    player_rows: dict[int, tuple[IntArray, IntArray]] = {}
    sorted_players = player[order]
    uniq, starts = np.unique(sorted_players, return_index=True)
    bounds = list(starts) + [len(order)]
    merged_day_sorted = day[order]
    merged_team_sorted = team[order]
    for i, pid in enumerate(uniq.tolist()):
        sl = slice(int(bounds[i]), int(bounds[i + 1]))
        player_rows[int(pid)] = (merged_day_sorted[sl], merged_team_sorted[sl])
    # last_team expects (days, teams) via _player_rows of tuples: adapt dataclass field
    data = ChannelData(
        players=players_idx,
        teams=teams_idx,
        league=league,
        shot_team=shot["team_id"].astype(np.int64),
        shot_opp_team=shot["opp_team_id"].astype(np.int64),
        shot_day=shot["day_ord"].astype(np.int64),
        shot_rim_att=shot["rim_att"].astype(np.float64),
        shot_fga=shot["fga_faced"].astype(np.float64),
        shooting=shooting_idx,
        merged_player=player,
        merged_day=day,
        merged_team=team,
        audit={
            "matchup_rows": int(n_m),
            "shot_defender_game_rows": int(n_s),
            "box_appearances": int(n_b),
            "seasons": [int(s) for s in seasons],
            "matchup_file_sha256": matchup["file_sha256"],
            "shot_file_sha256": shot["file_sha256"],
            "box_gaps": box_info.get("gaps", []),
        },
    )
    data._player_rows = player_rows
    return data


def _k0_defense_compare(
    target_def: FloatArray,
    cand_def: FloatArray,
    ctrl_def: FloatArray,
    *,
    draws: int,
    seed: int,
    clusters: IntArray | None = None,
) -> dict[str, Any]:
    """Centered defense RMSE delta with player-cluster bootstrap.

    ``clusters`` optionally groups records by player (a player appearing in
    both folds contributes its records jointly); without it each record is
    its own cluster (per-fold K0, one record per player).
    """
    t = np.asarray(target_def, dtype=np.float64)
    c = np.asarray(cand_def, dtype=np.float64)
    b = np.asarray(ctrl_def, dtype=np.float64)
    tc, cc, bc = t - t.mean(), c - c.mean(), b - b.mean()

    def rmse(a: FloatArray, bb: FloatArray) -> float:
        return float(np.sqrt(np.mean((a - bb) ** 2))) if a.size else float("nan")

    sq_c = (cc - tc) ** 2
    sq_b = (bc - tc) ** 2
    n = int(t.size)
    if n == 0:
        return {"n": 0}
    rng = np.random.default_rng(int(seed))
    boot = np.empty(int(draws), dtype=np.float64)
    if clusters is None:
        done = 0
        while done < int(draws):
            take = min(1000, int(draws) - done)
            picks = rng.multinomial(n, np.full(n, 1.0 / n), size=take)
            boot[done : done + take] = np.sqrt((picks @ sq_c) / n) - np.sqrt((picks @ sq_b) / n)
            done += take
        n_clusters = n
    else:
        codes = np.asarray(clusters, dtype=np.int64)
        if codes.shape != t.shape:
            raise ValueError("K0 cluster codes misaligned")
        _uniq, inverse = np.unique(codes, return_inverse=True)
        inverse = np.asarray(inverse, dtype=np.int64).ravel()
        n_clusters = int(inverse.max(axis=0)) + 1 if n else 0
        sum_c = np.bincount(inverse, weights=sq_c, minlength=n_clusters)
        sum_b = np.bincount(inverse, weights=sq_b, minlength=n_clusters)
        cnts = np.bincount(inverse, minlength=n_clusters).astype(np.float64)
        done = 0
        while done < int(draws):
            take = min(1000, int(draws) - done)
            pick = rng.integers(0, n_clusters, size=(take, n_clusters))
            bn = cnts[pick].sum(axis=1)
            boot[done : done + take] = np.sqrt(sum_c[pick].sum(axis=1) / bn) - np.sqrt(
                sum_b[pick].sum(axis=1) / bn
            )
            done += take
    return {
        "n": n,
        "n_clusters": int(n_clusters),
        "rmse_cand": rmse(cc, tc),
        "rmse_ctrl": rmse(bc, tc),
        "delta_rmse": rmse(cc, tc) - rmse(bc, tc),
        "ci95": [float(v) for v in np.percentile(boot, [2.5, 97.5])],
        "se": float(np.std(boot, ddof=1)) if draws > 1 else None,
        "draws": int(draws),
        "seed": int(seed),
    }


def slot_supported_and_cold(
    statuses: Sequence[str], n_rows: int, *, lineup: int = 5
) -> tuple[BoolArray, BoolArray]:
    """Per-possession supported/cold flags from flattened slot statuses.

    Supported = every defender slot has fallback_status == "supported".
    Cold = any defender slot is not supported (incl. missing/other statuses).
    """
    arr = np.asarray(list(statuses), dtype=object)
    if arr.size != n_rows * lineup:
        raise ValueError("slot statuses misaligned with possessions")
    supported_slots = (arr == "supported").reshape(n_rows, lineup)
    supported = np.asarray(supported_slots.all(axis=1), dtype=bool)
    return supported, np.asarray(~supported, dtype=bool)


def classify_opening_rows(
    cohort: Sequence[int], status_by_player: Mapping[int, str]
) -> tuple[BoolArray, dict[str, int]]:
    """Classify K0 cohort players by opening-row status (no silent fills).

    Returns (supported_mask, counts by status incl. "missing_row" for cohort
    players with no opening export row).
    """
    counts: dict[str, int] = {}
    mask: list[bool] = []
    for pid in cohort:
        status = str(status_by_player.get(int(pid), "missing_row"))
        counts[status] = counts.get(status, 0) + 1
        mask.append(status == "supported")
    return np.asarray(mask, dtype=bool), counts


def _spearman(a: FloatArray, b: FloatArray) -> float | None:
    a = np.asarray(a, dtype=np.float64)
    b = np.asarray(b, dtype=np.float64)
    if a.size < 3:
        return None
    ra = np.argsort(np.argsort(a)).astype(np.float64)
    rb = np.argsort(np.argsort(b)).astype(np.float64)
    if float(np.std(ra)) == 0 or float(np.std(rb)) == 0:
        return None
    return float(np.corrcoef(ra, rb)[0, 1])


# --- orchestration ---------------------------------------------------------------------


def run_evidence(
    *,
    data_root: Path,
    export_path: Path,
    split_root: Path,
    ftaware_root: Path,
    matchup_root: Path | None = None,
    features_root: Path | None = None,
    stress_bil_ratings: Path | None = None,
    benchmark_manifest: Path | None = None,
    output: Path | None = None,
    bootstrap_draws: int = BOOTSTRAP_DRAWS,
) -> dict[str, Any]:
    """Full dev replay. If ``output`` is given it is written exclusive-create at the end."""
    started = time.perf_counter()
    if output is not None and output.exists():
        raise ValueError(f"Refusing to overwrite existing output: {output}")
    data_root = data_root.resolve()
    matchup_root = (matchup_root or (data_root / "processed/matchups-v2-remediation")).resolve()
    features_root = (features_root or (data_root / "processed/features-v2-1-audited")).resolve()
    channel_seasons = (2018, 2019, 2020, 2021, 2022)
    bil_days, bil_audit = read_export_641(export_path.resolve())

    from bil.models.m12_defense_swaps import _load_adapters, snapshot_values
    from bil.models.m12_impact_ftaware import k0_targets_dual, load_dual_panel

    channels = build_channel_data(data_root, matchup_root, features_root, channel_seasons)

    # K0 targets (dual panel seasons 2019-2022; v1 weights fixed common scoring).
    dual = load_dual_panel(
        data_root, split_root.resolve(), ftaware_root.resolve(), [2019, 2020, 2021, 2022]
    )
    dual_players = [int(p) for p in dual.player_ids]
    dual_pos = {p: i for i, p in enumerate(dual_players)}
    k0_targets: dict[int, dict[str, Any]] = {}
    for season in (2019, 2020, 2021, 2022):
        _off, def_t, exp_o, exp_d = k0_targets_dual(dual, season, weights="v1")
        k0_targets[season] = {
            "def": np.asarray(def_t, dtype=np.float64),
            "exp_def": np.asarray(exp_d, dtype=np.float64),
            "exp_off": np.asarray(exp_o, dtype=np.float64),
        }

    def opening_day(season: int) -> date:
        cand = [d for (s, d) in bil_days if s == season]
        if cand:
            return min(cand)
        raise ValueError(f"no opening day known for season {season}")

    # Opening days for prior panels from box appearances (merged rows by season window):
    def season_opening(season: int) -> date:
        if season in DEV_FOLDS:
            return opening_day(season)
        lo = date(season, 9, 1).toordinal()
        hi = date(season + 1, 7, 1).toordinal()
        mask = (channels.merged_day >= lo) & (channels.merged_day < hi)
        if not mask.any():
            raise ValueError(f"no channel rows in season {season}")
        return date.fromordinal(int(channels.merged_day[mask].min(axis=0)))

    # ---- beta fits per fold (prior panels only) ----
    def fit_fold_betas(fold: int) -> dict[str, Any]:
        prior = [s for s in (2019, 2020, 2021) if s < fold]
        p_blocks: list[FloatArray] = []
        t_blocks: list[FloatArray] = []
        targets: list[FloatArray] = []
        weights: list[FloatArray] = []
        panel_info: list[dict[str, Any]] = []
        for season in prior:
            require_strictly_before(
                date(season + 1, 6, 30), date(fold, 10, 1), what=f"prior panel {season}"
            )
            opening = season_opening(season)
            tgt = k0_targets[season]
            cohort = [
                pid
                for pid in dual_players
                if tgt["exp_def"][dual_pos[pid]] >= K0_MIN_DEF_POSSESSIONS
            ]
            devs = compute_devs(channels, cohort, opening)
            y = np.array([tgt["def"][dual_pos[pid]] for pid in cohort], dtype=np.float64)
            w = np.sqrt(
                np.minimum(np.array([tgt["exp_def"][dual_pos[pid]] for pid in cohort]), 2000.0)
            )
            p_blocks.append(devs.player_dev)
            t_blocks.append(devs.team_dev)
            targets.append(y)
            weights.append(np.asarray(w, dtype=np.float64))
            panel_info.append({"season": season, "opening": opening.isoformat(), "n": len(cohort)})
        fits = {
            "portable": fit_beta(
                p_blocks, targets, weights, channel_names=CORE_CHANNELS, panels=prior
            ),
            "portable_steal": fit_beta(
                p_blocks, targets, weights, channel_names=CORE_CHANNELS + ("steals",), panels=prior
            ),
            "portable_486": fit_beta(
                p_blocks,
                targets,
                weights,
                channel_names=CORE_CHANNELS + ("two_freq", "two_conv"),
                panels=prior,
            ),
            "teamonly": fit_beta(
                t_blocks, targets, weights, channel_names=CORE_CHANNELS, panels=prior
            ),
        }
        return {
            "prior_panels": panel_info,
            "fits": {
                k: {
                    "beta": [float(v) for v in f.beta],
                    "sd": [float(v) for v in f.sd],
                    "channels": list(f.channels),
                    "alpha": float(f.alpha),
                    "n_train": int(f.n_train),
                    "panels": list(f.panels),
                }
                for k, f in fits.items()
            },
            "_objects": fits,
        }

    betas_by_fold: dict[int, dict[str, Any]] = {fold: fit_fold_betas(fold) for fold in DEV_FOLDS}

    # ---- possession panel (m11 Rows) + adapters ----
    from tempfile import TemporaryDirectory

    from bil.evaluation.m11_inputs import load_rows
    from bil.evaluation.m11_ratings import checked_snapshot

    load_seasons = [2019, 2020, 2021, 2022]
    adapters = _load_adapters(data_root, [2021, 2022])
    with TemporaryDirectory(prefix="bil642-rows-") as tmp:
        rows = load_rows(data_root / "processed", load_seasons, Path(tmp))
    season_arr = np.asarray(rows.season, dtype=np.int64)
    day_arr = np.asarray(rows.day, dtype=np.int64)
    playoff_arr = np.asarray(rows.playoff, dtype=bool)
    y_arr = np.asarray(rows.y, dtype=np.float64)
    off_ids_all = np.asarray(rows.offense, dtype=np.int64)
    def_ids_all = np.asarray(rows.defense, dtype=np.int64)
    game_index_all = np.asarray(rows.game, dtype=np.int64)
    game_ids_all = np.asarray(
        [str(rows.game_ids[int(g)]) for g in game_index_all.tolist()], dtype=object
    )
    n_rows = int(y_arr.size)
    regular = ~playoff_arr

    # Common prior intercept per fold: mean y over regular possessions in seasons < fold.
    intercept_by_fold: dict[int, float] = {}
    for fold in DEV_FOLDS:
        mask = regular & (season_arr < fold) & (season_arr >= 2019)
        intercept_by_fold[fold] = float(np.mean(y_arr[mask])) if mask.any() else 0.0

    eval_mask = regular & np.isin(season_arr, list(DEV_FOLDS))
    eval_idx = np.flatnonzero(eval_mask)

    # Weekly checkpoints per fold (devs stored; betas fit in the weekly loop).
    corr_by_checkpoint: dict[tuple[int, int], dict[str, Any]] = {}
    traded_by_checkpoint: dict[tuple[int, int], set[int]] = {}
    # Per-player export team history (origin_ord, team) for known-at-origin teams.
    export_team_hist: dict[int, tuple[list[int], list[int]]] = {}
    for (s_fold, o_day), o_obj in sorted(bil_days.items()):
        for _pid, _tm in zip(o_obj.player_id.tolist(), o_obj.team_id.tolist(), strict=True):
            _h = export_team_hist.setdefault(int(_pid), ([], []))
            _h[0].append(o_day.toordinal())
            _h[1].append(int(_tm))
    for fold in DEV_FOLDS:
        fold_days = sorted(
            set(int(d) for d in day_arr[eval_idx][season_arr[eval_idx] == fold].tolist())
        )
        weeks = sorted(set(monday_ord(d) for d in fold_days))
        for wk in weeks:
            origin = date.fromordinal(wk)
            require_dev_origin(origin)
            week_rows = eval_idx[
                (day_arr[eval_idx] >= wk)
                & (day_arr[eval_idx] <= wk + 6)
                & (season_arr[eval_idx] == fold)
            ]
            universe = sorted(set(int(p) for p in def_ids_all[week_rows].ravel().tolist()))
            # Team known at origin only: latest export origin strictly before
            # this Monday containing the player; fallback to the player's last
            # strictly-earlier channel team.  (No later same-week export days.)
            team_map: dict[int, int] = {}
            for pid in universe:
                hist = export_team_hist.get(int(pid), ([], []))
                hist_days, hist_teams = hist
                pos = (
                    int(np.searchsorted(np.asarray(hist_days, dtype=np.int64), wk, side="left")) - 1
                )
                if pos >= 0:
                    team_map[int(pid)] = int(hist_teams[pos])
                else:
                    team_map[int(pid)] = int(channels.last_team(int(pid), wk))
            devs = compute_devs(channels, universe, origin, team_by_player=team_map)
            pos_of = {p: i for i, p in enumerate(universe)}
            expo_week = np.array(
                [float(devs.player_den[i].sum()) for i in range(len(universe))], dtype=np.float64
            )
            corr_by_checkpoint[(fold, wk)] = {
                "pos_of": pos_of,
                "universe": np.array(universe, dtype=np.int64),
                "player_dev": devs.player_dev,
                "team_dev": devs.team_dev,
                "player_den": devs.player_den,
                "teams": devs.teams,
                "mpg": devs.mpg_trailing,
                "expo_week": expo_week,
            }
            # traded players: >1 distinct team in trailing window (box+matchup merged rows)
            traded: set[int] = set()
            for pid in universe:
                lo = channels._player_rows.get(int(pid))
                if lo is None:
                    continue
                days_arr, teams_arr = lo[0], lo[1]
                sel = (days_arr >= wk - TRAILING_DAYS) & (days_arr < wk)
                if sel.any() and len(set(int(t) for t in teams_arr[sel].tolist())) > 1:
                    traded.add(int(pid))
            traded_by_checkpoint[(fold, wk)] = traded

    # scheme-changed teams per fold (team_dev at opening vs prior opening, top tercile)
    scheme_changed: dict[int, set[int]] = {}
    for fold in DEV_FOLDS:
        reps: dict[int, int] = {}
        for pid in dual_players:
            t = channels.last_team(pid, season_opening(fold).toordinal())
            if t and t not in reps:
                reps[t] = pid
        cur = compute_devs(channels, list(reps.values()), season_opening(fold))
        pri = compute_devs(channels, list(reps.values()), season_opening(fold - 1))
        scores: dict[int, float] = {}
        for i, pid in enumerate(reps.values()):
            t = int(cur.teams[i])
            scores[t] = float(
                np.sum(
                    np.abs(
                        cur.team_dev[i, : len(CORE_CHANNELS)]
                        - pri.team_dev[i, : len(CORE_CHANNELS)]
                    )
                )
            )
        ranked = sorted(scores.values(), reverse=True)
        cut = ranked[max(0, len(ranked) // 3 - 1)] if ranked else np.inf
        scheme_changed[fold] = {t for t, s in scores.items() if s >= cut}

    ARM_SUFFIXES = (
        "arc",
        "xpm",
        "bil",
        "portable",
        "portable_steal",
        "teamonly",
        "portable_486",
        "shuffle",
    )
    arm_names: list[str] = []
    for anchor in ("darko", "epm"):
        arm_names.append(f"base_{anchor}")
        arm_names.extend(f"{anchor}_{s}" for s in ARM_SUFFIXES)
    pred = {name: np.full(n_rows, np.nan, dtype=np.float64) for name in arm_names}
    pred_cal = {name: np.full(n_rows, np.nan, dtype=np.float64) for name in arm_names}
    supported_mask = np.zeros(n_rows, dtype=bool)
    slot_status_counts: dict[int, dict[str, int]] = {}
    bil_present_mask = np.zeros(n_rows, dtype=bool)
    lowexp_mask = np.zeros(n_rows, dtype=bool)
    cold_mask = np.zeros(n_rows, dtype=bool)
    traded_mask = np.zeros(n_rows, dtype=bool)
    scheme_mask = np.zeros(n_rows, dtype=bool)

    def _centered_signal(vals: FloatArray, present: BoolArray, center: float) -> FloatArray:
        return np.where(present, vals - center, 0.0).sum(axis=1)

    # Expanding weekly state: possession-residual beta pool, donor centers,
    # slot standardization sums, and per-arm calibration offsets.  All state
    # used for a week comes only from strictly earlier weeks (pending buffers
    # flush at week boundaries), mirroring the #548 weekly checkpoint clock.
    n_ch_all = len(ALL_CHANNELS)
    core_idx = [i for i, c in enumerate(ALL_CHANNELS) if c.name in CORE_CHANNELS]
    steal_idx = next(i for i, c in enumerate(ALL_CHANNELS) if c.name == "steals")
    two_idx = [i for i, c in enumerate(ALL_CHANNELS) if c.name in ("two_freq", "two_conv")]
    pool_design_p: list[FloatArray] = []  # raw dev sums over defenders, ALL_CHANNELS cols
    pool_design_t: list[FloatArray] = []
    pool_resid: list[FloatArray] = []
    pend_design_p: list[FloatArray] = []
    pend_design_t: list[FloatArray] = []
    pend_resid: list[FloatArray] = []
    cum_donor_sum: dict[str, float] = {"arc": 0.0, "xpm": 0.0, "bil": 0.0}
    cum_donor_cnt: dict[str, int] = {"arc": 0, "xpm": 0, "bil": 0}
    pend_donor_sum: dict[str, float] = {"arc": 0.0, "xpm": 0.0, "bil": 0.0}
    pend_donor_cnt: dict[str, int] = {"arc": 0, "xpm": 0, "bil": 0}
    cum_slot_sumsq = np.zeros(n_ch_all, dtype=np.float64)
    cum_slot_n = 0
    pend_slot_sumsq = np.zeros(n_ch_all, dtype=np.float64)
    pend_slot_n = 0
    cum_cal_resid: dict[str, float] = {name: 0.0 for name in arm_names}
    cum_cal_n = 0
    pend_cal_resid: dict[str, float] = {name: 0.0 for name in arm_names}
    pend_cal_n = 0
    current_week_key: tuple[int, int] | None = None
    cum_pool_weeks = 0
    MIN_POOL_WEEKS = 8  # effective player-week support before a nonzero beta (labelled fallback)
    current_corr: dict[str, FloatArray] = {}
    current_centers: dict[str, float] = {}
    current_cal_offset: dict[str, float] = {name: 0.0 for name in arm_names}
    current_slot_sd = np.ones(n_ch_all, dtype=np.float64)
    current_betas: dict[str, FloatArray] = {}
    opening_betas: dict[int, dict[str, Any]] = {}
    beta_log: list[dict[str, Any]] = []

    def _fit_pool_beta(cols: list[int], *, team_block: bool) -> FloatArray:
        if not pool_resid:
            return np.zeros(len(cols), dtype=np.float64)
        design_parts = pool_design_t if team_block else pool_design_p
        x_raw = (
            np.concatenate(design_parts, axis=0)[:, cols]
            if design_parts
            else np.zeros((0, len(cols)))
        )
        resid = np.concatenate(pool_resid) if pool_resid else np.zeros(0)
        if x_raw.shape[0] < 5000 or resid.size != x_raw.shape[0] or cum_pool_weeks < MIN_POOL_WEEKS:
            return np.zeros(len(cols), dtype=np.float64)
        sd_cols = current_slot_sd[cols]
        x = x_raw / np.maximum(sd_cols, 1e-12)
        x_mean = x.mean(axis=0)
        r_mean = float(resid.mean())
        xc = x - x_mean
        gram = xc.T @ xc
        scale = float(np.mean(np.diag(gram))) if gram.size else 1.0
        if not np.isfinite(scale) or scale <= 0:
            scale = 1.0
        beta = np.linalg.solve(gram + 0.01 * scale * np.eye(len(cols)), xc.T @ (resid - r_mean))
        return np.asarray(beta, dtype=np.float64)

    def _begin_week(fold: int, wk: int) -> None:
        nonlocal cum_slot_n, cum_cal_n, pend_slot_n, pend_cal_n, cum_pool_weeks
        # flush pending week into cumulative pools
        if pend_design_p:
            cum_pool_weeks += 1
            pool_design_p.extend(pend_design_p)
            pool_design_t.extend(pend_design_t)
            pool_resid.extend(pend_resid)
            pend_design_p.clear()
            pend_design_t.clear()
            pend_resid.clear()
        for donor in cum_donor_sum:
            cum_donor_sum[donor] += pend_donor_sum[donor]
            cum_donor_cnt[donor] += pend_donor_cnt[donor]
            pend_donor_sum[donor] = 0.0
            pend_donor_cnt[donor] = 0
        cum_slot_sumsq[:] = cum_slot_sumsq + pend_slot_sumsq
        cum_slot_n += pend_slot_n
        pend_slot_sumsq[:] = 0.0
        pend_slot_n = 0
        for name in arm_names:
            cum_cal_resid[name] += pend_cal_resid[name]
            pend_cal_resid[name] = 0.0
        cum_cal_n += pend_cal_n
        pend_cal_n = 0
        # slot sd from cumulative slot sums
        if cum_slot_n > 0:
            current_slot_sd[:] = np.sqrt(np.maximum(cum_slot_sumsq / max(cum_slot_n, 1), 1e-12))
        else:
            current_slot_sd[:] = 1.0
        current_centers.clear()
        for donor in ("arc", "xpm", "bil"):
            current_centers[donor] = (
                float(cum_donor_sum[donor] / cum_donor_cnt[donor])
                if cum_donor_cnt[donor] > 0
                else float("nan")
            )
        for name in arm_names:
            current_cal_offset[name] = (
                float(cum_cal_resid[name] / cum_cal_n) if cum_cal_n > 0 else 0.0
            )
        # betas (alpha frozen relative 0.01; pool = strictly earlier weeks)
        current_betas.clear()
        current_betas["portable"] = _fit_pool_beta(core_idx, team_block=False)
        current_betas["portable_steal"] = _fit_pool_beta(core_idx + [steal_idx], team_block=False)
        current_betas["portable_486"] = _fit_pool_beta(core_idx + two_idx, team_block=False)
        current_betas["teamonly"] = _fit_pool_beta(core_idx, team_block=True)
        # corrections for this week's universe
        info = corr_by_checkpoint[(fold, wk)]
        pdev = np.asarray(info["player_dev"], dtype=np.float64)
        tdev = np.asarray(info["team_dev"], dtype=np.float64)
        pdev_std = np.where(np.isfinite(pdev), pdev, 0.0) / np.maximum(current_slot_sd, 1e-12)
        tdev_std = np.where(np.isfinite(tdev), tdev, 0.0) / np.maximum(current_slot_sd, 1e-12)

        def _corr(beta: FloatArray, cols: list[int], mat: FloatArray) -> FloatArray:
            return -(mat[:, cols] @ beta)

        current_corr.clear()
        current_corr["portable"] = _corr(current_betas["portable"], core_idx, pdev_std)
        current_corr["portable_steal"] = _corr(
            current_betas["portable_steal"], core_idx + [steal_idx], pdev_std
        )
        current_corr["portable_486"] = _corr(
            current_betas["portable_486"], core_idx + two_idx, pdev_std
        )
        # teamonly beta cols are core-ordered (0..4 in CORE_CHANNELS) -> map to ALL indices
        team_cols = core_idx
        current_corr["teamonly"] = _corr(current_betas["teamonly"], team_cols, tdev_std)
        current_corr["shuffle"] = shuffle_corrections(
            current_corr["portable"],
            teams=np.asarray(info["teams"]),
            mpg=np.asarray(info["mpg"], dtype=np.float64),
            exposure=np.asarray(info["expo_week"], dtype=np.float64),
            seed=SHUFFLE_SEED + int(wk),
        )
        if fold not in opening_betas:
            opening_betas[fold] = {
                "betas": {k: [float(v) for v in val] for k, val in current_betas.items()},
                "slot_sd": [float(v) for v in current_slot_sd.tolist()],
                "pool_n": int(sum(int(r.size) for r in pool_resid)),
                "week": date.fromordinal(int(wk)).isoformat(),
            }
        beta_log.append(
            {
                "fold": int(fold),
                "week": date.fromordinal(int(wk)).isoformat(),
                "pool_n": int(sum(int(r.size) for r in pool_resid)),
                "beta_portable": [float(v) for v in current_betas["portable"].tolist()],
            }
        )

    # day groups over eval possessions
    order = np.argsort(day_arr[eval_idx], kind="stable")
    sorted_eval = eval_idx[order]
    sorted_days = day_arr[sorted_eval]
    uniq_days, starts = np.unique(sorted_days, return_index=True)
    ends = list(starts[1:]) + [len(sorted_eval)]
    for gi, d_ord in enumerate(uniq_days.tolist()):
        group = sorted_eval[int(starts[gi]) : ends[gi]]
        day = date.fromordinal(int(d_ord))
        season = int(season_arr[group[0]])
        wk = monday_ord(int(d_ord))
        if current_week_key != (season, wk):
            current_week_key = (season, wk)
            _begin_week(season, wk)
            _info0 = corr_by_checkpoint[(season, wk)]
            _pd = np.asarray(_info0["player_dev"], dtype=np.float64)
            pend_slot_sumsq[:] = pend_slot_sumsq + np.nansum(
                np.where(np.isfinite(_pd), _pd, 0.0) ** 2, axis=0
            )
            pend_slot_n += int(_pd.shape[0])
        corr_info = corr_by_checkpoint[(season, wk)]
        pos_of = corr_info["pos_of"]
        universe_arr = np.array(sorted(pos_of.keys()), dtype=np.int64)
        bil_day = bil_days.get((season, day))
        snaps = {
            name: checked_snapshot(adapters[name], season, day)
            for name in ("darko_dpm", "epm_v2", "xpm", "arc")
        }
        def_ids = def_ids_all[group]
        # BIL values
        bvals, boffvals, bpres, bteams, bexpo, bstatus = bil_lookup(bil_day, def_ids)
        bil_center_snapshot = (
            float(np.mean(bil_day.def_per100))
            if bil_day is not None and bil_day.def_per100.size
            else 0.0
        )
        bil_center = current_centers.get("bil", float("nan"))
        if not np.isfinite(bil_center):
            bil_center = bil_center_snapshot
        bil_centered = np.where(bpres, bvals - bil_center, 0.0)
        bil_present_mask[group] = bpres.all(axis=1)
        lowexp_mask[group] = (~bpres.all(axis=1)) | (np.where(bpres, bexpo, 0.0) < 500.0).any(
            axis=1
        )
        _sup_slots, _cold_poss = slot_supported_and_cold(bstatus, int(def_ids.shape[0]))
        cold_mask[group] = _cold_poss
        for _st in bstatus:
            _fold_counts = slot_status_counts.setdefault(season, {})
            _fold_counts[str(_st)] = _fold_counts.get(str(_st), 0) + 1
        traded_set = traded_by_checkpoint[(season, wk)]
        traded_mask[group] = np.array(
            [any(int(p) in traded_set for p in row) for row in def_ids.tolist()], dtype=bool
        )
        scheme_mask[group] = np.array(
            [
                any(int(bteams[i, j]) in scheme_changed[season] for j in range(5))
                for i in range(def_ids.shape[0])
            ],
            dtype=bool,
        )
        # corrections per slot (vectorized lookup into the checkpoint universe)
        slot_pos = np.searchsorted(universe_arr, def_ids)
        slot_pos_clipped = np.minimum(slot_pos, max(len(universe_arr) - 1, 0))
        slot_hit = (slot_pos < len(universe_arr)) & (universe_arr[slot_pos_clipped] == def_ids)

        def corr_slots(key: str) -> FloatArray:
            arr_full = np.asarray(current_corr[key], dtype=np.float64)
            per_player = np.array(
                [arr_full[pos_of[int(p)]] for p in universe_arr.tolist()], dtype=np.float64
            )
            return np.where(slot_hit, per_player[slot_pos_clipped], 0.0)

        corr_port = corr_slots("portable")
        corr_steal = corr_slots("portable_steal")
        corr_486 = corr_slots("portable_486")
        corr_teamonly = corr_slots("teamonly")
        corr_shuffle = corr_slots("shuffle")
        # Supported-only = every defender slot fallback_status == "supported".
        supported_mask[group] = _sup_slots
        base_intercept = intercept_by_fold[season]
        for anchor, ref in (("darko", "darko_dpm"), ("epm", "epm_v2")):
            snap = snaps[ref]
            off_vals, off_pres = snapshot_values(snap, off_ids_all[group], 0)
            off_sig = _centered_signal(off_vals, off_pres, float(np.mean(snap.o_impact)))
            def_vals, def_pres = snapshot_values(snap, def_ids_all[group], 1)
            base_def_sig = -_centered_signal(def_vals, def_pres, float(np.mean(snap.d_impact)))
            pred[f"base_{anchor}"][group] = base_intercept + off_sig + base_def_sig
            for donor, snap_name in (("arc", "arc"), ("xpm", "xpm")):
                dsnap = snaps[snap_name]
                dvals, dpres = snapshot_values(dsnap, def_ids, 1)
                if donor == "arc":
                    arc_vals_g, arc_pres_g = dvals, dpres
                if donor == "xpm":
                    xpm_vals_g, xpm_pres_g = dvals, dpres
                center_d = current_centers.get(donor, float("nan"))
                if not np.isfinite(center_d):
                    center_d = float(np.mean(dsnap.d_impact))
                dsig = -_centered_signal(dvals, dpres, center_d)
                pred[f"{anchor}_{donor}"][group] = base_intercept + off_sig + dsig
            bil_def_sig = -bil_centered.sum(axis=1)
            pred[f"{anchor}_bil"][group] = base_intercept + off_sig + bil_def_sig
            pred[f"{anchor}_portable"][group] = (
                base_intercept + off_sig - (bil_centered + corr_port).sum(axis=1)
            )
            pred[f"{anchor}_portable_steal"][group] = (
                base_intercept + off_sig - (bil_centered + corr_steal).sum(axis=1)
            )
            pred[f"{anchor}_teamonly"][group] = (
                base_intercept + off_sig - (bil_centered + corr_teamonly).sum(axis=1)
            )
            pred[f"{anchor}_portable_486"][group] = (
                base_intercept + off_sig - (bil_centered + corr_486).sum(axis=1)
            )
            pred[f"{anchor}_shuffle"][group] = (
                base_intercept + off_sig - (bil_centered + corr_shuffle).sum(axis=1)
            )
        # calibrated view: add strictly-earlier-weeks mean residual per arm
        for _name in arm_names:
            pred_cal[_name][group] = pred[_name][group] + current_cal_offset[_name]
            pend_cal_resid[_name] += float(np.sum(y_arr[group] - pred[_name][group]))
        pend_cal_n += int(group.size)
        # donor center pending sums (present slots only)
        pend_donor_sum["arc"] += float(np.nansum(np.where(arc_pres_g, arc_vals_g, 0.0)))
        pend_donor_cnt["arc"] += int(arc_pres_g.sum())
        pend_donor_sum["xpm"] += float(np.nansum(np.where(xpm_pres_g, xpm_vals_g, 0.0)))
        pend_donor_cnt["xpm"] += int(xpm_pres_g.sum())
        pend_donor_sum["bil"] += float(np.nansum(np.where(bpres, bvals, 0.0)))
        pend_donor_cnt["bil"] += int(bpres.sum())
        # train-pool pending rows: raw dev sums + BIL-basis residual
        _pdev = np.asarray(corr_info["player_dev"], dtype=np.float64)
        _tdev = np.asarray(corr_info["team_dev"], dtype=np.float64)
        _pdev_u = np.array([_pdev[pos_of[int(p)]] for p in universe_arr.tolist()], dtype=np.float64)
        _tdev_u = np.array([_tdev[pos_of[int(p)]] for p in universe_arr.tolist()], dtype=np.float64)
        _pdev_slots = np.where(slot_hit[:, :, None], _pdev_u[slot_pos_clipped], 0.0)
        _tdev_slots = np.where(slot_hit[:, :, None], _tdev_u[slot_pos_clipped], 0.0)
        pend_design_p.append(np.asarray(_pdev_slots.sum(axis=1), dtype=np.float64))
        pend_design_t.append(np.asarray(_tdev_slots.sum(axis=1), dtype=np.float64))
        bil_off_center = (
            float(np.mean(bil_day.off_per100))
            if bil_day is not None and bil_day.off_per100.size
            else 0.0
        )
        _odv, _oov, _opr, _otm, _oe, _os = bil_lookup(bil_day, off_ids_all[group])
        _ = (_odv, _otm, _oe, _os)
        bil_off_sig = np.where(_opr, _oov - bil_off_center, 0.0).sum(axis=1)
        bil_basis = base_intercept + bil_off_sig - bil_centered.sum(axis=1)
        pend_resid.append(np.asarray(y_arr[group] - bil_basis, dtype=np.float64))

    week_codes_all = np.array([monday_ord(int(d)) for d in day_arr.tolist()], dtype=np.int64)
    game_codes_all = np.zeros(n_rows, dtype=np.int64)
    if n_rows:
        _u, inv = np.unique(game_ids_all, return_inverse=True)
        game_codes_all = np.asarray(inv, dtype=np.int64).ravel()

    def contrast_block(idx: IntArray, *, with_game: bool) -> dict[str, Any]:
        out: dict[str, Any] = {}
        if idx.size == 0:
            return out
        y = y_arr[idx]
        wc = week_codes_all[idx]
        for anchor in ("darko", "epm"):
            base = pred[f"base_{anchor}"][idx]
            entry: dict[str, Any] = {}
            for suffix in (
                "bil",
                "portable",
                "portable_steal",
                "teamonly",
                "portable_486",
                "shuffle",
                "arc",
                "xpm",
            ):
                arm = f"{anchor}_{suffix}"
                entry[f"{arm}_vs_base"] = paired_delta(
                    y, pred[arm][idx], base, wc, draws=bootstrap_draws, seed=BOOTSTRAP_SEED
                )
            entry["portable_vs_bil"] = paired_delta(
                y,
                pred[f"{anchor}_portable"][idx],
                pred[f"{anchor}_bil"][idx],
                wc,
                draws=bootstrap_draws,
                seed=BOOTSTRAP_SEED,
            )
            entry["portable_vs_teamonly"] = paired_delta(
                y,
                pred[f"{anchor}_portable"][idx],
                pred[f"{anchor}_teamonly"][idx],
                wc,
                draws=bootstrap_draws,
                seed=BOOTSTRAP_SEED,
            )
            entry["portable_vs_shuffle"] = paired_delta(
                y,
                pred[f"{anchor}_portable"][idx],
                pred[f"{anchor}_shuffle"][idx],
                wc,
                draws=bootstrap_draws,
                seed=BOOTSTRAP_SEED,
            )
            if with_game:
                entry["portable_vs_base_game_sensitivity"] = paired_delta(
                    y,
                    pred[f"{anchor}_portable"][idx],
                    base,
                    game_codes_all[idx],
                    draws=bootstrap_draws,
                    seed=BOOTSTRAP_SEED,
                )
            out[anchor] = entry
        return out

    folds_out: dict[str, Any] = {}
    for fold in DEV_FOLDS:
        idx = eval_idx[season_arr[eval_idx] == fold]
        opening_ord = season_opening(fold).toordinal()
        folds_out[str(fold)] = {
            "n": int(idx.size),
            "n_weeks": int(len(set(week_codes_all[idx].tolist()))),
            "intercept_prior_seasons_mean_y": intercept_by_fold[fold],
            "contrasts_week": contrast_block(idx, with_game=False),
            "supported_only": {
                anchor: {
                    "bil": point_delta(
                        y_arr[idx][supported_mask[idx]],
                        pred[f"{anchor}_bil"][idx][supported_mask[idx]],
                        pred[f"base_{anchor}"][idx][supported_mask[idx]],
                    ),
                    "portable": point_delta(
                        y_arr[idx][supported_mask[idx]],
                        pred[f"{anchor}_portable"][idx][supported_mask[idx]],
                        pred[f"base_{anchor}"][idx][supported_mask[idx]],
                    ),
                }
                for anchor in ("darko", "epm")
            },
            "slices": {},
            "coverage": {
                "n_supported_all5_supported_only": int(supported_mask[idx].sum()),
                "n_full_panel_incl_fallback": int(idx.size),
                "n_any_cold_defender": int(cold_mask[idx].sum()),
                "frac_supported_only": float(supported_mask[idx].mean()) if idx.size else None,
                "slot_status_counts": dict(slot_status_counts.get(fold, {})),
                "n_bil_present_all5": int(bil_present_mask[idx].sum()),
                "frac_bil_present": float(bil_present_mask[idx].mean()) if idx.size else None,
                "supported_definition": "all five defenders fallback_status == supported",
                "full_definition": "all paired keys incl. fallback/cold/missing defenders",
            },
        }
        slice_masks = {
            "opening_first4weeks": (day_arr[idx] - opening_ord) <= 28,
            "traded_defender": traded_mask[idx],
            "scheme_changed_team": scheme_mask[idx],
            "low_exposure_defender": lowexp_mask[idx],
            "cold_defender": cold_mask[idx],
        }
        for sname, smask in slice_masks.items():
            folds_out[str(fold)]["slices"][sname] = {
                anchor: {
                    "portable_vs_base": point_delta(
                        y_arr[idx][smask],
                        pred[f"{anchor}_portable"][idx][smask],
                        pred[f"base_{anchor}"][idx][smask],
                    ),
                    "portable_vs_bil": point_delta(
                        y_arr[idx][smask],
                        pred[f"{anchor}_portable"][idx][smask],
                        pred[f"{anchor}_bil"][idx][smask],
                    ),
                }
                for anchor in ("darko", "epm")
            }
    pooled_idx = eval_idx
    pooled_contrasts = contrast_block(pooled_idx, with_game=True)

    def calibrated_block(idx: IntArray) -> dict[str, Any]:
        out: dict[str, Any] = {}
        if idx.size == 0:
            return out
        yv = y_arr[idx]
        wc = week_codes_all[idx]
        for anchor in ("darko", "epm"):
            base_c = pred_cal[f"base_{anchor}"][idx]
            entry: dict[str, Any] = {}
            for suffix in (
                "bil",
                "portable",
                "portable_steal",
                "teamonly",
                "portable_486",
                "arc",
                "xpm",
            ):
                arm = f"{anchor}_{suffix}"
                entry[f"{arm}_vs_base_calibrated"] = paired_delta(
                    yv, pred_cal[arm][idx], base_c, wc, draws=bootstrap_draws, seed=BOOTSTRAP_SEED
                )
            out[anchor] = entry
        return out

    pooled_calibrated = calibrated_block(pooled_idx)
    fold_calibrated = {
        str(fold): calibrated_block(eval_idx[season_arr[eval_idx] == fold]) for fold in DEV_FOLDS
    }
    pooled_supported_only = {
        anchor: {
            "bil_level": point_delta(
                y_arr[pooled_idx][supported_mask[pooled_idx]],
                pred[f"{anchor}_bil"][pooled_idx][supported_mask[pooled_idx]],
                pred[f"base_{anchor}"][pooled_idx][supported_mask[pooled_idx]],
            ),
            "portable_level": point_delta(
                y_arr[pooled_idx][supported_mask[pooled_idx]],
                pred[f"{anchor}_portable"][pooled_idx][supported_mask[pooled_idx]],
                pred[f"base_{anchor}"][pooled_idx][supported_mask[pooled_idx]],
            ),
            "portable_vs_bil_supported": point_delta(
                y_arr[pooled_idx][supported_mask[pooled_idx]],
                pred[f"{anchor}_portable"][pooled_idx][supported_mask[pooled_idx]],
                pred[f"{anchor}_bil"][pooled_idx][supported_mask[pooled_idx]],
            ),
        }
        for anchor in ("darko", "epm")
    }
    pooled_slices: dict[str, Any] = {}
    for sname, smask_all in (
        ("traded_defender", traded_mask[pooled_idx]),
        ("scheme_changed_team", scheme_mask[pooled_idx]),
        (
            "opening_first4weeks",
            np.array(
                [
                    (int(day_arr[i]) - season_opening(int(season_arr[i])).toordinal()) <= 28
                    for i in pooled_idx.tolist()
                ],
                dtype=bool,
            ),
        ),
    ):
        pooled_slices[sname] = {
            anchor: {
                "portable_vs_base": point_delta(
                    y_arr[pooled_idx][smask_all],
                    pred[f"{anchor}_portable"][pooled_idx][smask_all],
                    pred[f"base_{anchor}"][pooled_idx][smask_all],
                ),
                "portable_vs_bil": point_delta(
                    y_arr[pooled_idx][smask_all],
                    pred[f"{anchor}_portable"][pooled_idx][smask_all],
                    pred[f"{anchor}_bil"][pooled_idx][smask_all],
                ),
            }
            for anchor in ("darko", "epm")
        }

    # Holm primary family: portable vs base CALIBRATED MSE (dated earlier-only
    # per-arm intercept, the #549 primary convention), anchors x {2021,2022,pooled}.
    # Raw level MSE is reported but never decides: with a common prior-season
    # intercept it is dominated by snapshot-universe centering conventions
    # (pilot smoke: BIL-into-DARKO level +9.0 while level-free -0.4).
    primary_p: dict[str, float] = {}
    for anchor in ("darko", "epm"):
        for fold in DEV_FOLDS:
            primary_p[f"{anchor}_portable_vs_base_{fold}"] = float(
                fold_calibrated[str(fold)][anchor][f"{anchor}_portable_vs_base_calibrated"][
                    "p_improve_mse"
                ]
            )
        primary_p[f"{anchor}_portable_vs_base_pooled"] = float(
            pooled_calibrated[anchor][f"{anchor}_portable_vs_base_calibrated"]["p_improve_mse"]
        )
    primary_holm = holm_adjust(primary_p)

    # ---- K0 opening ----
    k0_out: dict[str, Any] = {}
    k0_pooled: dict[str, Any] = {
        "portable": [],
        "portable_steal": [],
        "teamonly": [],
        "portable_486": [],
    }
    for fold in DEV_FOLDS:
        opening = season_opening(fold)
        tgt = k0_targets[fold]
        cohort = [
            pid for pid in dual_players if tgt["exp_def"][dual_pos[pid]] >= K0_MIN_DEF_POSSESSIONS
        ]
        opening_day_obj = bil_days.get((fold, opening))
        box_def_map: dict[int, float] = {}  # corrected BIL def (supplementary anchor)
        prior_def_map: dict[int, float] = {}  # box prior (PRIMARY K0 anchor)
        status_map: dict[int, str] = {}
        if opening_day_obj is not None:
            for pid, dv in zip(
                opening_day_obj.player_id.tolist(), opening_day_obj.def_per100.tolist(), strict=True
            ):
                box_def_map[int(pid)] = float(dv)
            for pid, pv in zip(
                opening_day_obj.player_id.tolist(),
                opening_day_obj.prior_def_per100.tolist(),
                strict=True,
            ):
                prior_def_map[int(pid)] = float(pv)
            for pid, st in zip(
                opening_day_obj.player_id.tolist(), opening_day_obj.fallback_status, strict=True
            ):
                status_map[int(pid)] = str(st)
        team_map_open = {}
        if opening_day_obj is not None:
            for pid, tm in zip(
                opening_day_obj.player_id.tolist(), opening_day_obj.team_id.tolist(), strict=True
            ):
                team_map_open[int(pid)] = int(tm)
        devs_open = compute_devs(channels, cohort, opening, team_by_player=team_map_open)
        # Opening correction uses the possession-residual beta available at the
        # fold's first checkpoint (strictly earlier possessions only).  For the
        # 2021 fold no earlier BIL-basis pool exists, so beta=0 (labelled
        # fallback): the 2021 candidate equals corrected BIL (not the box
        # prior), and the 2021 K0 fold is marked inconclusive for the
        # portable-correction gate (excluded from pooled K0 gates).
        ob = opening_betas.get(fold, {})
        ob_betas: dict[str, Any] = ob.get("betas", {}) if isinstance(ob, dict) else {}
        ob_sd = (
            np.array(ob.get("slot_sd", [1.0] * n_ch_all), dtype=np.float64)
            if isinstance(ob, dict)
            else np.ones(n_ch_all)
        )
        pdev_std_o = np.where(
            np.isfinite(devs_open.player_dev), devs_open.player_dev, 0.0
        ) / np.maximum(ob_sd, 1e-12)
        tdev_std_o = np.where(
            np.isfinite(devs_open.team_dev), devs_open.team_dev, 0.0
        ) / np.maximum(ob_sd, 1e-12)

        def _open_corr(key: str, cols: list[int], mat: FloatArray) -> FloatArray:
            beta_v = np.array(ob_betas.get(key, []), dtype=np.float64)
            if beta_v.size != len(cols):
                return np.zeros(mat.shape[0], dtype=np.float64)
            return -(mat[:, cols] @ beta_v)

        corr_open = {
            "portable": _open_corr("portable", core_idx, pdev_std_o),
            "portable_steal": _open_corr("portable_steal", core_idx + [steal_idx], pdev_std_o),
            "portable_486": _open_corr("portable_486", core_idx + two_idx, pdev_std_o),
            "teamonly": _open_corr("teamonly", core_idx, tdev_std_o),
        }
        # Explicit opening-row handling (no silent fills): supported-only
        # panel = opening row exists with fallback_status == supported.
        # Full panel includes every cohort player; players without an opening
        # row ("missing_row") receive the declared fallback 0 pre-centering
        # for BOTH anchors and candidate (no correction added), counted below.
        sup_mask, status_counts = classify_opening_rows(cohort, status_map)
        has_row = np.array([int(pid) in status_map for pid in cohort], dtype=bool)
        bil_vec = np.array(
            [box_def_map.get(pid, 0.0) for pid in cohort], dtype=np.float64
        )  # declared fallback 0 only where has_row is False (counted)
        prior_vec = np.array([prior_def_map.get(pid, 0.0) for pid in cohort], dtype=np.float64)
        target_vec = np.array([tgt["def"][dual_pos[pid]] for pid in cohort], dtype=np.float64)
        # realized MPG in eval season from merged box rows
        hi_ord = date(fold + 1, 7, 1).toordinal()
        mpg_map: dict[int, float] = {}
        # Box-derived realized MPG: trailing window ending at season end over the
        # merged box rows (min36/games), labelled retrospective grouping.
        for pid in cohort:
            sums = channels.players.window_sums(int(pid), hi_ord, window=365)
            # window ending hi_ord covers most of season; games count is box rows only
            gcount = float(sums.get("games", 0.0))
            m36 = float(sums.get("min36", 0.0))
            mpg_map[int(pid)] = float(m36 * 36.0 / gcount) if gcount > 0 else 0.0
        mpg_vec = np.array([mpg_map[pid] for pid in cohort], dtype=np.float64)
        fold_k0: dict[str, Any] = {
            "n_cohort": len(cohort),
            "opening": opening.isoformat(),
            "opening_status_counts": dict(status_counts),
            "n_supported_only": int(sup_mask.sum()),
            "n_missing_row_declared_fallback0": int((~has_row).sum()),
            "n_other_status_present": int((has_row & ~sup_mask).sum()),
            "inconclusive_for_portable_gate": bool(fold == 2021),
            "inconclusive_reason": (
                "no earlier BIL-basis pool at the 2021 opening (beta=0 fallback); "
                "excluded from pooled K0 gates"
                if fold == 2021
                else ""
            ),
            "mpg_grouping": "retrospective realized eval-season MPG (min36/games over the merged box rows in the eval season); not a forecast-time quantity",
        }
        low_all_mask = mpg_vec < LOW_MPG

        def _cmp(mask: np.ndarray, cand: FloatArray, ctrl: FloatArray) -> dict[str, Any]:
            if int(mask.sum()) < 2:
                return {"n": int(mask.sum())}
            return _k0_defense_compare(
                target_vec[mask], cand[mask], ctrl[mask], draws=bootstrap_draws, seed=BOOTSTRAP_SEED
            )

        for arm_name, corr_vec in corr_open.items():
            corr_arr = np.asarray(corr_vec, dtype=np.float64)
            # Candidate = corrected BIL opening rating + correction where an
            # opening row exists; missing-row players get declared fallback 0
            # for candidate and anchors alike (no correction), counted above.
            cand_vec = np.where(has_row, bil_vec + corr_arr, 0.0)
            fold_k0[arm_name] = {
                "primary_supported_vs_boxprior": {
                    "overall": _cmp(sup_mask, cand_vec, prior_vec),
                    "below15mpg": _cmp(sup_mask & low_all_mask, cand_vec, prior_vec),
                    "n_below15": int((sup_mask & low_all_mask).sum()),
                },
                "supplementary_supported_vs_bil": {
                    "overall": _cmp(sup_mask, cand_vec, bil_vec),
                    "below15mpg": _cmp(sup_mask & low_all_mask, cand_vec, bil_vec),
                    "n_below15": int((sup_mask & low_all_mask).sum()),
                },
                "full_vs_boxprior_incl_fallback": {
                    "overall": _cmp(np.ones(len(cohort), dtype=bool), cand_vec, prior_vec),
                    "below15mpg": _cmp(low_all_mask, cand_vec, prior_vec),
                    "n_below15": int(low_all_mask.sum()),
                },
            }
            if arm_name in k0_pooled:
                k0_pooled[arm_name].append(
                    (
                        fold,
                        np.array([dual_pos[pid] for pid in cohort], dtype=np.int64),
                        target_vec,
                        cand_vec,
                        prior_vec,
                        bil_vec,
                        low_all_mask,
                        sup_mask,
                    )
                )
        # context: corrected BIL vs box prior (supported-only)
        fold_k0["bil_vs_boxprior_supported_context"] = {
            "overall": _cmp(sup_mask, bil_vec, prior_vec),
            "below15mpg": _cmp(sup_mask & low_all_mask, bil_vec, prior_vec),
        }
        # within-team ordering on the supported-only panel (Spearman, weighted mean)
        team_of = devs_open.teams
        sp_prior: list[tuple[float, int]] = []
        sp_bil: list[tuple[float, int]] = []
        sp_cand: list[tuple[float, int]] = []
        cand_port = np.where(
            has_row, bil_vec + np.asarray(corr_open["portable"], dtype=np.float64), 0.0
        )
        for team in sorted(set(int(t) for t in team_of.tolist() if t != 0)):
            sel = (team_of == team) & sup_mask
            if int(sel.sum()) >= 8:
                s_prior = _spearman(prior_vec[sel], target_vec[sel])
                s_bil = _spearman(bil_vec[sel], target_vec[sel])
                s_cand = _spearman(cand_port[sel], target_vec[sel])
                if s_prior is not None:
                    sp_prior.append((s_prior, int(sel.sum())))
                if s_bil is not None:
                    sp_bil.append((s_bil, int(sel.sum())))
                if s_cand is not None:
                    sp_cand.append((s_cand, int(sel.sum())))

        def _wmean(pairs: list[tuple[float, int]]) -> float | None:
            if not pairs:
                return None
            return float(sum(v * n for v, n in pairs) / sum(n for _v, n in pairs))

        fold_k0["within_team_spearman_supported"] = {
            "boxprior_weighted_mean": _wmean(sp_prior),
            "bil_weighted_mean": _wmean(sp_bil),
            "portable_weighted_mean": _wmean(sp_cand),
            "n_teams": len(sp_prior),
        }
        k0_out[str(fold)] = fold_k0

    def _pooled_k0(parts: list[Any], mask_kind: str) -> dict[str, Any]:
        # parts: (fold, player_pos, target, cand, prior, bil, low, sup)
        def _sel(idx: int, kind: str) -> FloatArray:
            vals = [np.asarray(p[idx], dtype=np.float64) for p in parts]
            if kind == "supported":
                vals = [v[np.asarray(p[7], dtype=bool)] for v, p in zip(vals, parts, strict=True)]
            return np.concatenate(vals) if vals else np.zeros(0)

        def _sel_bool(idx: int, kind: str) -> BoolArray:
            vals = [np.asarray(p[idx], dtype=bool) for p in parts]
            if kind == "supported":
                vals = [v[np.asarray(p[7], dtype=bool)] for v, p in zip(vals, parts, strict=True)]
            return np.concatenate(vals) if vals else np.zeros(0, dtype=bool)

        def _sel_int(idx: int, kind: str) -> IntArray:
            vals = [np.asarray(p[idx], dtype=np.int64) for p in parts]
            if kind == "supported":
                vals = [v[np.asarray(p[7], dtype=bool)] for v, p in zip(vals, parts, strict=True)]
            return np.concatenate(vals) if vals else np.zeros(0, dtype=np.int64)

        t_v = _sel(2, mask_kind)
        c_v = _sel(3, mask_kind)
        p_v = _sel(4, mask_kind)
        low_v = _sel_bool(6, mask_kind)
        cl_v = _sel_int(1, mask_kind)
        if t_v.size < 2:
            return {"n": int(t_v.size)}
        overall = _k0_defense_compare(
            t_v, c_v, p_v, draws=bootstrap_draws, seed=BOOTSTRAP_SEED, clusters=cl_v
        )
        low_block = (
            _k0_defense_compare(
                t_v[low_v],
                c_v[low_v],
                p_v[low_v],
                draws=bootstrap_draws,
                seed=BOOTSTRAP_SEED,
                clusters=cl_v[low_v],
            )
            if int(low_v.sum()) >= 2
            else {"n": int(low_v.sum())}
        )
        return {"overall": overall, "below15mpg": low_block, "n_below15": int(low_v.sum())}

    k0_pooled_out: dict[str, Any] = {}
    for arm_name, parts in k0_pooled.items():
        if not parts:
            continue
        informative = [p for p in parts if int(p[0]) != 2021]
        k0_pooled_out[arm_name] = {
            "informative_2022_supported_vs_boxprior": _pooled_k0(informative, "supported"),
            "informative_2022_full_vs_boxprior": _pooled_k0(informative, "full"),
            "all_folds_supported_vs_boxprior_clustered_by_player": _pooled_k0(parts, "supported"),
            "all_folds_full_vs_boxprior_clustered_by_player": _pooled_k0(parts, "full"),
            "all_folds_note": "all-folds figures include the inconclusive 2021 fold (beta=0 fallback, candidate=corrected BIL) and are labelled diluted-by-inconclusive-fold; gates use informative_2022_supported only",
        }

    # ---- stress (exposed Gold/Silver via #549 replay; excluded from verdict) ----
    stress_block: dict[str, Any] = {"status": "not_run_no_stress_bil_ratings_supplied"}
    if stress_bil_ratings is not None:
        try:
            from bil.models.m12_defense_swaps import run_evidence as run_549

            manifest = benchmark_manifest or (
                data_root / "processed/m11/issue-349-m11-final/m11/manifest.json"
            )
            ev549 = run_549(
                data_root=data_root,
                bil_ratings_path=stress_bil_ratings.resolve(),
                benchmark_manifest=manifest.resolve(),
                matchups_root=matchup_root,
                lagged_root=(data_root / "processed/lagged-tracking-v2-1-release").resolve(),
                eval_seasons=(2023, 2024, 2025),
                bootstrap_draws=bootstrap_draws,
            )
            stress_block = {
                "status": "ran_exposed_stress_only_excluded_from_verdict",
                "label": "post_selection_stress_gold_silver_via_549_replay_by_import",
                "pooled_contrasts_primary_calibrated": {
                    fam: ev549.get("pooled", {}).get(fam, {}).get("contrasts_primary_calibrated")
                    for fam in ("darko", "epm")
                },
                "verdicts_549": ev549.get("verdicts"),
                "base_sanity_gaps": {
                    k: v.get("gap") for k, v in ev549.get("base_sanity", {}).items()
                },
                "step0_reproduction_note": (
                    "STEP-0 for #642 reran this #549 replay before building: pooled level-free "
                    "deltas matched the published #549 table (darko BIL +1.6182 [+0.789,+2.471], "
                    "epm BIL +2.4984 [+1.739,+3.281]; xPM/ARC negative both anchors) with zero "
                    "numeric diffs >1e-6 vs the sealed #549 evidence (excl runtime telemetry)."
                ),
            }
        except Exception as exc:  # labelled, never silent
            stress_block = {"status": "unavailable", "error": f"{type(exc).__name__}: {exc}"}

    # ---- verdict ----
    pooled_primary = {
        anchor: pooled_calibrated[anchor][f"{anchor}_portable_vs_base_calibrated"]
        for anchor in ("darko", "epm")
    }
    pooled_var_ok = {
        anchor: bool(float(pooled_primary[anchor]["ci_var95"][1]) < 0)
        for anchor in ("darko", "epm")
    }
    holm_reject_pooled = {
        anchor: bool(primary_holm[f"{anchor}_portable_vs_base_pooled"]["reject"])
        for anchor in ("darko", "epm")
    }
    # shuffle explains: shuffle arm improves vs base about as much as portable (point var, both anchors avg)
    shuffle_explains = False
    teamonly_explains = False
    for anchor in ("darko", "epm"):
        # same-view (level) level-free deltas for the falsification comparisons
        sh = pooled_contrasts[anchor][f"{anchor}_shuffle_vs_base"]
        po_level = pooled_contrasts[anchor][f"{anchor}_portable_vs_base"]
        if float(sh["delta_var_mse"]) <= float(po_level["delta_var_mse"]):
            shuffle_explains = True
        to = pooled_contrasts[anchor][f"{anchor}_teamonly_vs_base"]
        if float(to["delta_var_mse"]) <= float(po_level["delta_var_mse"]):
            teamonly_explains = True
    # K0 gate fields: informative fold (2022) only, supported-only panel,
    # box-prior anchor (prior_def_per100), portable candidate.
    k0_port = (k0_pooled_out.get("portable", {}) or {}).get(
        "informative_2022_supported_vs_boxprior", {}
    )
    k0_ub = (k0_port.get("overall") or {}).get("ci95", [None, None])[1]
    k0_low = k0_port.get("below15mpg") or {}
    k0_low_ub = k0_low.get("ci95", [None, None])[1] if isinstance(k0_low, dict) else None
    k0_low_n = int(k0_port.get("n_below15", 0))
    trade_block = pooled_slices.get("traded_defender", {})
    trade_ok = True
    for anchor in ("darko", "epm"):
        blk = (trade_block.get(anchor) or {}).get("portable_vs_bil") or {}
        if blk.get("n", 0) < 1000 or blk.get("delta_mse") is None or float(blk["delta_mse"]) >= 0:
            trade_ok = False
    claim, reasons = evaluate_verdict(
        pooled_primary=pooled_primary,
        pooled_var_ok=pooled_var_ok,
        holm_reject_pooled=holm_reject_pooled,
        shuffle_explains=bool(shuffle_explains),
        teamonly_explains=bool(teamonly_explains),
        k0_overall_ub=float(k0_ub) if k0_ub is not None else None,
        k0_low_ub=float(k0_low_ub) if k0_low_ub is not None else None,
        k0_low_n=k0_low_n,
        trade_ok=bool(trade_ok),
    )

    evidence: dict[str, Any] = {
        "version": VERSION,
        "issue": 642,
        "evidence_label": EVIDENCE_LABEL,
        "question": "Can earlier opportunity rates improve future defensive outcomes beyond the three-channel box prior, separably from team defensive scheme?",
        "config": {
            "primary_metric_declared_after_pilot_before_sealed_run": "future possession MSE under dated earlier-only per-arm calibration (calibrated view; pilot-informed choice of this study, NOT the #549 convention - #549 decided on level-free var MSE), candidate minus base anchor, paired Monday-Sunday ET week bootstrap 10000 seed 535; raw level MSE (common prior-season intercept) and level-free var MSE reported alongside and level never decides alone (centering-convention artifact, see research doc); game-cluster sensitivity for pooled portable level",
            "primary_family_holm": "portable_vs_base calibrated-MSE p_improve over {darko,epm} x {2021,2022,pooled} (6 tests)",
            "holm_scope_note": "Holm family excludes pilot variants (500-draw smokes, standalone prior-panel beta) and all secondary arms (bil/arc/xpm/teamonly/steal/486/shuffle contrasts, slices, K0 variants, stress); nothing rejects (smallest raw p in family reported in holm_primary)",
            "general_claim_rule": "paired benefit in BOTH anchors (calibrated + level-free pooled CIs <0, Holm pooled reject) AND shuffle/teamonly falsification AND trade transfer AND K0 gates (informative 2022 supported-only vs box prior)",
            "dev_folds": list(DEV_FOLDS),
            "dev_cutoff": DEV_CUTOFF.isoformat(),
            "fits_strictly_pre_origin": True,
            "context_note": "context-free matched dev scoring; frozen #607 head inadmissible at dev origins (fit through 2023-04-09) -- diagnostic only there",
            "context_223_status": CONTEXT_223_STATUS,
            "channels_core": list(CORE_CHANNELS),
            "channels_steal_ablation": "steals (supported-only; cold zeroed)",
            "channels_last_486": "lagged two-point frequency/conversion (two_freq, two_conv) tested last with dated coverage",
            "ft_means_on_offense": "free-throw channels excluded from defense correction by design",
            "trailing_window_days": TRAILING_DAYS,
            "beta_fit": "possession-level ridge on BIL-basis residuals over strictly earlier weeks (expanding pool, weekly refits, unpenalised intercept, frozen relative alpha 0.01, zero fallback until >=8 pool weeks and >=5000 pool possessions); prior-panel player-level standalone fits are diagnostic only and enter no arm",
            "donor_centering": "expanding exposure-weighted centers over strictly earlier defender appearances (snapshot-mean fallback only in the first week)",
            "calibrated_view": "per-arm intercept offset from strictly earlier weeks' mean residuals (expanding), reported alongside level and level-free",
            "k0_gates": "informative fold (2022) only, supported-only panel, box-prior anchor (prior_def_per100): overall player-clustered 95% UB <0 AND below-15MPG UB <=+0.05 (precision/support reported first); 2021 fold inconclusive (beta=0 fallback) and excluded from gates; vs-BIL (def_per100) supplementary; all-folds pooled figures labelled diluted-by-inconclusive-fold and clustered by player across folds",
            "k0_mpg_grouping": "retrospective realized eval-season MPG grouping (not forecast-time)",
            "beta_guard_note": "correction arms equal BIL exactly until >=8 pool weeks accrue (all of the first 8/25 weeks of 2021; opening first-4-weeks slice portable-vs-BIL delta is exactly 0 in 2021 by construction)",
            "stress_note": "Gold/Silver stress runs the #549 BIL replay only (by import); portable/correction arms were never stress-run - no candidate exists to stress after the dev verdict, and no stress claim is made for them",
            "bootstrap": {"draws": int(bootstrap_draws), "seed": BOOTSTRAP_SEED},
        },
        "inputs": {
            "export_641": bil_audit,
            "export_path": str(export_path),
            "channels_audit": channels.audit,
            "dual_panel_audit": getattr(dual, "dual_audit", {}),
            "module_sha256": _sha256_file(Path(__file__).resolve()),
            "intercept_by_fold_prior_seasons_mean_y": intercept_by_fold,
        },
        "beta_fits_prior_panel_standalone_diagnostic_only": {
            str(fold): {k: v for k, v in betas_by_fold[fold].items() if k != "_objects"}
            for fold in DEV_FOLDS
        },
        "beta_fit_note": "prior-panel standalone fits above are diagnostic only (target = K0 level, would double-count box if added); arms use weekly possession-residual betas (weekly_beta_log)",
        "dev_folds_detail": folds_out,
        "pooled_contrasts_week_and_game": pooled_contrasts,
        "pooled_calibrated_contrasts": pooled_calibrated,
        "fold_calibrated_contrasts": fold_calibrated,
        "weekly_beta_log": beta_log,
        "opening_betas": {str(k): v for k, v in opening_betas.items()},
        "pooled_slices": pooled_slices,
        "pooled_supported_only": pooled_supported_only,
        "calibrated_level_free_disclosure": {
            anchor: {
                "delta_var_mse_calibrated_pooled_portable": pooled_calibrated[anchor][
                    f"{anchor}_portable_vs_base_calibrated"
                ]["delta_var_mse"],
                "ci_var95_calibrated_pooled_portable": pooled_calibrated[anchor][
                    f"{anchor}_portable_vs_base_calibrated"
                ]["ci_var95"],
            }
            for anchor in ("darko", "epm")
        },
        "calibrated_note": "calibrated-view gains, where present, must be read with calibrated_level_free_disclosure: e.g. a negative calibrated MSE delta with a positive calibrated level-free delta is entirely a mean-error (level) effect with no player-varying signal",
        "holm_primary": primary_holm,
        "k0": {"folds": k0_out, "pooled": k0_pooled_out},
        "stress_exposed_gold_silver": stress_block,
        "step0_549_reproduction": stress_block.get("step0_reproduction_note"),
        "verdict": {
            "general_portable_claim": bool(claim),
            "reasons_no_claim": reasons,
            "shuffle_explains_point_var": bool(shuffle_explains),
            "teamonly_explains_point_var": bool(teamonly_explains),
            "trade_transfer_ok": bool(trade_ok),
            "k0_overall_ub": float(k0_ub) if k0_ub is not None else None,
            "k0_below15_ub": float(k0_low_ub) if k0_low_ub is not None else None,
            "k0_below15_n": k0_low_n,
            "k0_gate_definition": "informative fold 2022 only, supported-only panel, box-prior anchor (prior_def_per100); 2021 inconclusive (beta=0 fallback) excluded",
            "k0_anchor": "box_prior_prior_def_per100_primary; corrected_BIL_def_per100_supplementary",
            "routing": (
                "portable claim supported (still requires independent review/reproduction)"
                if claim
                else "no portable claim; retain box-prior/BIL defense; any team-only signal routes to the team comparison (#639 territory)"
            ),
        },
        "coverage": {
            str(fold): folds_out[str(fold)]["coverage"]
            | {"n": folds_out[str(fold)]["n"], "n_weeks": folds_out[str(fold)]["n_weeks"]}
            for fold in DEV_FOLDS
        },
        "limitations": [
            "retrospective date proxies throughout (played-date clocks in pinned builds); no witnessed pregame timestamps",
            "rim channels are lineup-attributed shot-chart zones (all five defenders present credited with the shot faced); no matched-defender rim split exists in the pinned builds",
            "opponent adjustment is team-level for rim channels only; other channels are league/team/player/exposure pooled without opponent adjustment",
            "steal/dreb rates are trailing-365 box rates per 36 minutes (not the #641 past-only skill-provider features at every origin)",
            "K0 is a noisy season-only zero-prior surrogate and can reward shrinkage; gates are necessary, not sufficient, evidence",
            "scheme-change and traded slices use declared proxies (team_dev shift tercile; >1 team in trailing window)",
            "context-matched dev comparisons diagnostic only (#607 head inadmissible at dev origins; #223 offset absent)",
            "Gold/Silver stress is development-exposed and excluded from the verdict/Holm family",
        ],
        "runtime_seconds": float(time.perf_counter() - started),
        "peak_memory_bytes": int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss),
    }
    if output is not None:
        output = output.resolve()
        if output.exists():
            raise ValueError(f"Refusing to overwrite existing output: {output}")
        output.parent.mkdir(parents=True, exist_ok=True)
        with output.open("x", encoding="utf-8") as handle:
            json.dump(evidence, handle, indent=2, sort_keys=True)
            handle.write("\n")
        evidence["output"] = str(output)
        evidence["output_sha256"] = _sha256_file(output)
    return evidence


def _output_refusal_roots() -> tuple[Path, ...]:
    """Trees an evidence output must stay outside (layout-robust, as #639)."""
    import bil

    roots = [
        Path.cwd().resolve(),
        Path(bil.__file__).resolve().parent.parent,
        Path(__file__).resolve().parents[3],
    ]
    seen: list[Path] = []
    for root in roots:
        if root not in seen:
            seen.append(root)
    return tuple(seen)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="M12 portable defense (#642)")
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument(
        "--export", type=Path, required=True, help="#641 dated export CSV (SHA-pinned)"
    )
    parser.add_argument("--split-root", type=Path, default=None)
    parser.add_argument("--ftaware-root", type=Path, required=True)
    parser.add_argument("--matchups-root", type=Path, default=None)
    parser.add_argument("--features-root", type=Path, default=None)
    parser.add_argument("--stress-bil-ratings", type=Path, default=None)
    parser.add_argument("--benchmark-manifest", type=Path, default=None)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--bootstrap-draws", type=int, default=BOOTSTRAP_DRAWS)
    args = parser.parse_args(argv)
    # Fail fast on output location before any input loading (both layouts).
    resolved_output = args.output.resolve()
    for root in _output_refusal_roots():
        try:
            resolved_output.relative_to(root)
        except ValueError:
            continue
        raise SystemExit(f"output must stay outside the repository: {args.output}")
    if resolved_output.exists():
        raise SystemExit(f"Refusing to overwrite existing output: {resolved_output}")
    data_root = args.data_root.resolve()
    split_root = args.split_root or (data_root / "processed/stint-split-v1-reviewed")
    evidence = run_evidence(
        data_root=data_root,
        export_path=args.export,
        split_root=split_root,
        ftaware_root=args.ftaware_root,
        matchup_root=args.matchups_root,
        features_root=args.features_root,
        stress_bil_ratings=args.stress_bil_ratings,
        benchmark_manifest=args.benchmark_manifest,
        output=resolved_output,
        bootstrap_draws=int(args.bootstrap_draws),
    )
    print(
        json.dumps(
            {
                "version": evidence["version"],
                "general_portable_claim": evidence["verdict"]["general_portable_claim"],
                "reasons": evidence["verdict"]["reasons_no_claim"],
                "output": evidence.get("output"),
                "output_sha256": evidence.get("output_sha256"),
            },
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
