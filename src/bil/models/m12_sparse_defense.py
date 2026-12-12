"""Sparse defensive-event player lines: steals, blocks, personal fouls (#560, M12.5.4).

Retrospective development evidence under ``docs/research/m12-contract.md``.
Sibling to ``m12_player_lines`` (#557); that frozen module and
``m12_events`` (#555) are imported, never edited. Recorded events are kept
distinct from defensive impact: these outputs cannot establish off-ball
defensive value (see Limitations in the research note).

Design (all rules frozen here, none tuned on scored outcomes):

* **Pool, minutes, pace and samples** are exactly #557's: the
  ``pregame_roles`` historical-proxy pool, frozen #39 ``project_minutes``
  expected minutes, #309 conditional minutes and pace proxy, identical on
  every arm of a row. ``conditional_on_playing`` /
  ``historical_proxy_all`` / ``eligible_roster`` bases are never silently
  mixed (the scorer raises); the historical pins carry no verified roster,
  so the eligible sample has zero rows and is reported unavailable.
* **Arms.** ``pooled_count`` (expanding strictly-earlier league per-36;
  the falsification-retained baseline), ``recent_per_minute`` (last ten
  regular appearances strictly earlier, per-36, league fallback flagged
  per statistic), ``exposure_adj`` (below) and ``neutral_309`` (the direct
  ``stl_per_36`` / ``blk_per_36`` / ``pf_per_36`` columns of the frozen
  Kalman parent via ``FEATURE_CODES``; clock-flagged diagnostic-only on
  the 2021-22/2022-23 folds, exactly as #557).
* **Exposure adjustment.** Player rates come from the same last-ten
  strictly-earlier window, shrunk toward the expanding league rate with
  frozen pseudo-counts (never tuned). Opponent rates are trailing
  expanding box-log rates (team ``tov`` / ``fga`` / ``pfd`` per team
  ``poss`` from the pinned team logs), shrunk toward the expanding league
  rate with the #555-style pseudo-count, updated only after each whole
  date. The heavy #555 pilot loader is deliberately *not* joined: live
  turnovers are approximated as opponent box TOVs times the frozen
  ``tov_live_share`` prior 0.55 from ``m12_events.CHANNELS`` (labelled
  approximation, not pilot-classified live TOVs), and opponent fouls
  drawn use the box ``pfd`` rate with the #555 ``fouls_drawn_per_possession``
  prior/pseudo-count as the frozen fallback scale. A player's faced
  exposures in a past game prorate the opponent team total by on-court
  time share ``minutes / game_minutes`` (``game_minutes`` = team minutes
  / 5 from the box logs): no stint data is used.
  - STL: player steals per opponent *live-TOV faced* (shrunk, frozen
    pseudo 25 live TOVs) x expected opponent live TOVs faced, capped at
    that expectation. **Deviation from the lead's literal wording**
    ("per defensive possession x expected opponent live TOVs faced"):
    that product is dimensionally inconsistent and would shrink means by
    roughly the league live-TOV-per-possession factor (~0.08); the
    BLK-parallel per-live-TOV-faced rate implemented here is the form
    that respects eligible opponent events and makes the cap binding.
  - BLK: player blocks per opponent FGA faced (shrunk, pseudo 250 FGA)
    x expected opponent FGA faced, capped at that expectation. Primary
    denominator is opponent FGA (2PA sensitivity is not run).
  - PF: player fouls per defensive possession faced (shrunk, pseudo 200)
    x defensive possessions faced x (opponent fouls-drawn-per-possession
    shrunk / league rate), the #555 rate-kind combination
    (``off * def / league``); PF means are capped at 6 (foul-out).
  Forecast possessions faced use the row's minutes (conditional or #39
  expected) and the #309 pace proxy, identical across arms. Missing
  exposure yields a ``None`` mean plus a fallback flag, never a zero;
  a zero expected live-TOV exposure yields a zero STL mean (capped).
* **Foul separation honesty.** Pilot play-by-play distinguishes committing
  player x foul type for pilot-covered games (foul-event label plus the
  PLAYER1_ID actor; ``bil.features.pbp`` also labels foul types with the
  committing team), but it is neither joined nor checked in this PR: the
  derived features-v2 foul table drops the committing player (it keeps
  foul_type, committing team and drawn_player_id), and the box ``pf``
  definition is undocumented beyond the primitive source field. Box PF
  remains the scored target, treated strictly as the official
  personal-foul count; committed-type splits are out of scope for #560,
  not unavailable in principle, and no such split is claimed here.
* **Distributions (net-new).** Each arm mean is scored under (a) a Poisson
  baseline (variance = mean; the #557 ``poisson_log_score`` with its
  declared floor) and (b) a negative-binomial-2 candidate
  (variance = mu + mu^2/r) whose ``r`` is estimated by method of moments
  from the player's strictly-prior last-ten window
  (``r = sum(mu_i^2) / sum((x_i-mu_i)^2 - mu_i)`` with ``mu_i`` at the
  window per-36 rate), clipped to a frozen per-frequency-band range and
  falling back to Poisson when unstable (few games, zero band, or no
  excess variance). PF distributions are censored at 6: mass at/above 6
  sits at 6 (foul-out) under both distributions. Both distributions are
  reported for every scored cell.
* **Scoring.** Per sample x set x arm x statistic and per subgroup
  (conditional-minutes bands <10 / 10-20 / 20-30 / 30+ crossed with
  trailing-frequency bands zero / sparse / regular per-36): MAE/RMSE/
  bias, Poisson and NegBin log scores, empirical zero-rate vs predicted
  P(0), empirical tail rate (STL/BLK >= 3, PF = 6) vs predicted tail
  probability, 50/80/95% central-interval coverage under both
  distributions, and ``n`` / unknown / null-prediction counts. Paired
  Monday-week deltas (seed 535 pattern from #557) for exposure_adj minus
  pooled_count are the primary falsification contrast.

CLI (writes only to caller-chosen paths outside the repository)::

    python -m bil.models.m12_sparse_defense --data-root "$ROOT/data" \
        --output /tmp/m12-sparse560/evidence.json \
        --forecasts-csv /tmp/m12-sparse560/sparse-defense.csv.gz
"""

from __future__ import annotations

import argparse
import bisect
import csv
import gzip
import json
import math
import time
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, Literal, cast

import numpy as np

from bil.features.box import FEATURE_CODES
from bil.models.m12_events import CHANNEL_BY_NAME
from bil.models.m12_player_lines import (
    BASIS_HISTORICAL_PROXY,
    BASIS_VERIFIED_ROSTER,
    BOOTSTRAP_DRAWS,
    BOOTSTRAP_SEED,
    NEUTRAL_DIAGNOSTIC_ONLY_SEASONS,
    NEUTRAL_PARENT_TRAIN_CUTOFF,
    POISSON_FLOOR,
    SETS,
    eastern_midnight_iso,
    monday_week,
    poisson_log_score,
    verify_file_hash,
)

VERSION = "m12-sparse-defense-issue-560-v1"
EVIDENCE_LABEL = "retrospective_proxy_development"

STATS = ("steals", "blocks", "personal_fouls")
StatName = Literal["steals", "blocks", "personal_fouls"]
ARMS = ("pooled_count", "recent_per_minute", "exposure_adj", "neutral_309")
SAMPLES = ("conditional_on_playing", "historical_proxy_all", "eligible_roster")
SampleName = Literal["conditional_on_playing", "historical_proxy_all", "eligible_roster"]
HISTORY_SEASONS = (2018, 2019, 2020)
EVAL_SEASONS = (2021, 2022, 2023, 2024, 2025)
POSSESSION_SEASONS = (*HISTORY_SEASONS, *EVAL_SEASONS)
RECENT_GAMES = 10
PACE_REFERENCE = 100.0
PACE_FALLBACK = 100.0

# Frozen priors/pseudo-counts borrowed from #555 channels (not tuned here).
TOV_LIVE_SHARE = CHANNEL_BY_NAME["tov_live_share"].prior  # 0.55 frozen prior
TOV_RATE_PRIOR = CHANNEL_BY_NAME["tov_rate"].prior
TOV_PSEUDO_POSS = CHANNEL_BY_NAME["tov_rate"].pseudo_count
FOULS_DRAWN_PRIOR = CHANNEL_BY_NAME["fouls_drawn_per_possession"].prior
FOULS_DRAWN_PSEUDO = CHANNEL_BY_NAME["fouls_drawn_per_possession"].pseudo_count
FGA_PER_POSS_PRIOR = 0.85  # frozen fallback scale; no #555 channel exists
OPP_PSEUDO_POSS = 250.0
# Frozen player shrinkage pseudo-counts, in each stat's denominator units.
PLAYER_PSEUDO_LIVE_TOV = 25.0
PLAYER_PSEUDO_OPP_FGA = 250.0
PLAYER_PSEUDO_DEF_POSS = 200.0
PLAYER_PSEUDOS = (PLAYER_PSEUDO_LIVE_TOV, PLAYER_PSEUDO_OPP_FGA, PLAYER_PSEUDO_DEF_POSS)

PF_CAP = 6
PF_MEAN_CAP = 6.0
# Frozen NB dispersion clip ranges per trailing-frequency band; None = Poisson.
NB_MIN_WINDOW = 5
NB_CLIP_BY_BAND: dict[str, tuple[float, float] | None] = {
    "zero": None,
    "sparse": (1.0, 20.0),
    "regular": (0.5, 50.0),
    "unknown": None,
}
FREQ_SPARSE_MAX_PER36 = 2.0  # frozen: sparse is 0 < per36 < 2.0
COVERAGES = (0.50, 0.80, 0.95)
TAIL_DEFINITIONS = {
    "steals": "actual >= 3",
    "blocks": "actual >= 3",
    "personal_fouls": "actual == 6 (foul-out; box max is 6)",
}
# Direct neutral per-36 columns by FEATURE_CODES position.
NEUTRAL_INDEX = {
    "steals": FEATURE_CODES.index("stl_per_36"),
    "blocks": FEATURE_CODES.index("blk_per_36"),
    "personal_fouls": FEATURE_CODES.index("pf_per_36"),
}
ACTUAL_BASES = ("appeared", "proxy_nonappearance", "explicit_dnp", "unknown")


def shrunk_rate(
    events: float, denominator: float, prior: float | None, pseudo: float
) -> float | None:
    """``(events + pseudo*prior) / (denominator + pseudo)``; None without a prior.

    With a zero denominator and no prior the rate is unknown (``None``),
    never a fake zero. With a prior it is exactly the prior.
    """
    if not math.isfinite(events) or not math.isfinite(denominator) or denominator < 0:
        raise ValueError("events/denominator must be finite with denominator nonnegative")
    if prior is None:
        return events / denominator if denominator > 0 else None
    return (events + pseudo * prior) / (denominator + pseudo)


def frequency_band(per36: float | None, minutes_exposure: float) -> str:
    """Frozen trailing-frequency band for one statistic's recent window."""
    if minutes_exposure <= 0 or per36 is None:
        return "unknown"
    if per36 <= 0.0:
        return "zero"
    if per36 < FREQ_SPARSE_MAX_PER36:
        return "sparse"
    return "regular"


def minutes_band(conditional_minutes: float) -> str:
    if conditional_minutes < 10.0:
        return "<10"
    if conditional_minutes < 20.0:
        return "10-20"
    if conditional_minutes < 30.0:
        return "20-30"
    return "30+"


def estimate_negbin_r(pairs: Sequence[tuple[float, float]], band: str) -> float | None:
    """Method-of-moments NB2 size ``r`` from strictly-prior (actual, mu) pairs.

    ``r = sum(mu^2) / sum((x-mu)^2 - mu)``, clipped to the frozen
    per-frequency-band range. Returns ``None`` (Poisson fallback) when
    the band has no clip range, the window is short, all means are zero,
    or there is no excess variance (denominator <= 0).
    """
    clip = NB_CLIP_BY_BAND.get(band)
    if clip is None or len(pairs) < NB_MIN_WINDOW:
        return None
    num = 0.0
    excess = 0.0
    for actual, mu in pairs:
        if not math.isfinite(actual) or not math.isfinite(mu) or actual < 0 or mu < 0:
            raise ValueError("dispersion pairs must be finite and nonnegative")
        num += mu * mu
        excess += (actual - mu) ** 2 - mu
    if num <= 0.0 or excess <= 0.0:
        return None
    r = num / excess
    return min(max(r, clip[0]), clip[1])


# --- count distributions -------------------------------------------------------


def _floored(mean: float) -> float:
    if not math.isfinite(mean) or mean < 0:
        raise ValueError("count mean must be finite and nonnegative")
    return max(mean, POISSON_FLOOR)


def _log_pmf_uncensored(k: int, mean: float, r: float | None) -> float:
    mu = _floored(mean)
    if r is None:
        return k * math.log(mu) - mu - math.lgamma(k + 1.0)
    if not math.isfinite(r) or r <= 0:
        raise ValueError("negbin r must be positive and finite")
    return (
        math.lgamma(k + r)
        - math.lgamma(r)
        - math.lgamma(k + 1.0)
        + r * math.log(r / (r + mu))
        + (k * math.log(mu / (r + mu)) if k else 0.0)
    )


def _cdf(stat: str, k: int, mean: float, r: float | None) -> float:
    """CDF at ``k``; PF is censored at 6 (CDF(>=6) == 1)."""
    if stat == "personal_fouls" and k >= PF_CAP:
        return 1.0
    top = PF_CAP - 1 if stat == "personal_fouls" else k
    return sum(math.exp(_log_pmf_uncensored(i, mean, r)) for i in range(min(k, top) + 1))


def count_pmf(stat: str, k: int, mean: float, r: float | None = None) -> float:
    """PMF at ``k`` (PF censored: all mass >= 6 at 6, zero above 6)."""
    if stat not in STATS:
        raise ValueError(f"unknown stat {stat!r}")
    if k < 0:
        return 0.0
    if stat == "personal_fouls":
        if k > PF_CAP:
            return 0.0
        if k == PF_CAP:
            return max(0.0, 1.0 - _cdf(stat, PF_CAP - 1, mean, r))
    return math.exp(_log_pmf_uncensored(k, mean, r))


def distribution_log_scores(
    stat: str, actual: float, mean: float, r: float | None
) -> tuple[float, float]:
    """(Poisson, NegBin2) log scores; NegBin falls back to Poisson if r is None."""
    if not math.isfinite(actual) or actual < 0:
        raise ValueError("actual must be finite and nonnegative")
    _floored(mean)
    capped = min(actual, float(PF_CAP)) if stat == "personal_fouls" else actual
    if stat == "personal_fouls" and capped >= PF_CAP:
        pois = math.log(max(1.0 - _cdf(stat, PF_CAP - 1, mean, None), 1e-300))
        nb = pois if r is None else math.log(max(1.0 - _cdf(stat, PF_CAP - 1, mean, r), 1e-300))
        return pois, nb
    pois = poisson_log_score(capped, mean)
    if r is None:
        return pois, pois
    return pois, _log_pmf_uncensored(int(capped), mean, r)


@dataclass(frozen=True)
class DistEval:
    poisson_log_score: float
    negbin_log_score: float
    p0_poisson: float
    p0_negbin: float
    tail_poisson: float
    tail_negbin: float
    intervals_poisson: tuple[tuple[int, int], ...]
    intervals_negbin: tuple[tuple[int, int], ...]
    negbin_is_poisson_fallback: bool


def _pmf_sequence(stat: str, mean: float, r: float | None) -> list[float]:
    mu = _floored(mean)
    if stat == "personal_fouls":
        return [count_pmf(stat, k, mean, r) for k in range(PF_CAP + 1)]
    probs: list[float] = []
    if r is None:
        p = math.exp(-mu)
        while True:
            probs.append(p)
            if len(probs) > 3 and sum(probs) >= 0.999999:
                break
            p *= mu / len(probs)
            if len(probs) > 300:
                break
    else:
        p = (r / (r + mu)) ** r
        while True:
            probs.append(p)
            if len(probs) > 3 and sum(probs) >= 0.999999:
                break
            k = len(probs) - 1
            p *= (k + r) / (k + 1.0) * (mu / (r + mu))
            if len(probs) > 300:
                break
    return probs


def _intervals(probs: Sequence[float]) -> tuple[tuple[int, int], ...]:
    cdf: list[float] = []
    total = 0.0
    for p in probs:
        total += p
        cdf.append(min(total, 1.0))

    def first_at(target: float) -> int:
        for k, c in enumerate(cdf):
            if c >= target:
                return k
        return len(cdf) - 1

    out: list[tuple[int, int]] = []
    for cov in COVERAGES:
        lo = first_at((1.0 - cov) / 2.0)
        hi = first_at((1.0 + cov) / 2.0)
        out.append((lo, hi))
    return tuple(out)


def evaluate_distribution(stat: str, actual: float, mean: float, r: float | None) -> DistEval:
    """Both distributions' log score, P(0), tail probability and intervals."""
    pois_log, nb_log = distribution_log_scores(stat, actual, mean, r)
    pois_probs = _pmf_sequence(stat, mean, None)
    nb_probs = pois_probs if r is None else _pmf_sequence(stat, mean, r)

    def tail(probs: Sequence[float], rr: float | None) -> float:
        if stat == "personal_fouls":
            return probs[PF_CAP]
        return max(0.0, 1.0 - sum(count_pmf(stat, k, mean, rr) for k in range(3)))

    return DistEval(
        poisson_log_score=pois_log,
        negbin_log_score=nb_log,
        p0_poisson=pois_probs[0],
        p0_negbin=nb_probs[0],
        tail_poisson=tail(pois_probs, None),
        tail_negbin=tail(nb_probs, r),
        intervals_poisson=_intervals(pois_probs),
        intervals_negbin=_intervals(nb_probs),
        negbin_is_poisson_fallback=r is None,
    )


def _is_tail(stat: str, actual: float) -> bool:
    return actual >= PF_CAP if stat == "personal_fouls" else actual >= 3.0


# --- pure forecast core --------------------------------------------------------


@dataclass(frozen=True)
class SparseHistory:
    """One regular appearance usable in strictly-earlier windows.

    ``denominators`` aligns with STATS: opponent live-TOVs faced (box TOV
    prorated by time share x frozen 0.55), opponent FGA faced, defensive
    possessions faced. Any element may be ``None`` (unknown, never zero).
    """

    game_date: date
    player_id: int
    minutes: float
    counts: tuple[float | None, float | None, float | None]
    denominators: tuple[float | None, float | None, float | None]
    season_type: str = "regular"


def sparse_recent_window(
    history: Sequence[SparseHistory], origin: date, *, games: int = RECENT_GAMES
) -> tuple[SparseHistory, ...]:
    """Last ``games`` positive-minute regular appearances strictly before ``origin``."""
    eligible = sorted(
        (
            row
            for row in history
            if row.game_date < origin and row.minutes > 0 and row.season_type == "regular"
        ),
        key=lambda r: (r.game_date, r.player_id),
    )
    return tuple(eligible[-games:])


@dataclass(frozen=True)
class RecentSparseRates:
    per36: tuple[float | None, float | None, float | None]  # league fallback if no minutes
    trailing_per36: tuple[float | None, float | None, float | None]
    league_fallback_per_minute: tuple[bool, bool, bool]
    minutes_exposure: tuple[float, float, float]
    count_sums: tuple[float, float, float]
    denominator_sums: tuple[float, float, float]
    shrunk_rate_per_denominator: tuple[float | None, float | None, float | None]
    denominator_league_fallback: tuple[bool, bool, bool]
    frequency_bands: tuple[str, str, str]
    negbin_r: tuple[float | None, float | None, float | None]


def sparse_rates_from_window(
    window: Sequence[SparseHistory],
    *,
    league_per36: Sequence[float | None],
    league_rate_per_denominator: Sequence[float | None],
) -> RecentSparseRates:
    """Recent per-36 and shrunk per-denominator rates over one window.

    Counts and denominators accumulate per statistic over appearances
    where that count is known. A statistic with no minutes falls back to
    the league per-36 rate (``None`` league -> ``None`` rate, flagged);
    a statistic with no denominator exposure falls back to the league
    per-denominator rate (or ``None``), flagged separately.
    """
    if len(league_per36) != 3 or len(league_rate_per_denominator) != 3:
        raise ValueError("league rates must have one value per statistic")
    per36: list[float | None] = []
    trailing: list[float | None] = []
    fb_min: list[bool] = []
    fb_den: list[bool] = []
    min_exp: list[float] = []
    counts_sum: list[float] = []
    den_sum: list[float] = []
    shrunk: list[float | None] = []
    bands: list[str] = []
    rs: list[float | None] = []
    for j in range(3):
        count = 0.0
        minutes = 0.0
        denom = 0.0
        pairs: list[tuple[float, float]] = []
        for row in window:
            value = row.counts[j]
            if value is None:
                continue
            count += value
            minutes += row.minutes
            d = row.denominators[j]
            if d is not None:
                denom += d
        raw36 = count * 36.0 / minutes if minutes > 0 else None
        trailing.append(raw36)
        bands.append(frequency_band(raw36, minutes))
        rate36: float | None
        if minutes > 0:
            per36.append(raw36)
            fb_min.append(False)
            rate36 = raw36 if raw36 is not None else 0.0
        else:
            league_rate = league_per36[j]
            per36.append(league_rate)
            fb_min.append(True)
            rate36 = None if league_rate is None else float(league_rate)
        if rate36 is not None:
            for row in window:
                value = row.counts[j]
                if value is not None and row.minutes > 0:
                    pairs.append((value, rate36 * row.minutes / 36.0))
        rs.append(estimate_negbin_r(pairs, bands[-1]))
        rate = shrunk_rate(count, denom, league_rate_per_denominator[j], PLAYER_PSEUDOS[j])
        shrunk.append(rate)
        fb_den.append(denom <= 0.0)
        min_exp.append(minutes)
        counts_sum.append(count)
        den_sum.append(denom)
    return RecentSparseRates(
        per36=cast("tuple[float | None, float | None, float | None]", tuple(per36)),
        trailing_per36=cast("tuple[float | None, float | None, float | None]", tuple(trailing)),
        league_fallback_per_minute=cast("tuple[bool, bool, bool]", tuple(fb_min)),
        minutes_exposure=cast("tuple[float, float, float]", tuple(min_exp)),
        count_sums=cast("tuple[float, float, float]", tuple(counts_sum)),
        denominator_sums=cast("tuple[float, float, float]", tuple(den_sum)),
        shrunk_rate_per_denominator=cast(
            "tuple[float | None, float | None, float | None]", tuple(shrunk)
        ),
        denominator_league_fallback=cast("tuple[bool, bool, bool]", tuple(fb_den)),
        frequency_bands=cast("tuple[str, str, str]", tuple(bands)),
        negbin_r=cast("tuple[float | None, float | None, float | None]", tuple(rs)),
    )


@dataclass(frozen=True)
class OpponentRates:
    tov_per_poss: float
    fga_per_poss: float
    fouls_drawn_per_poss: float
    league_fouls_drawn_per_poss: float
    fouls_drawn_adj: float | None
    league_possessions: float
    team_possessions: float


def opponent_rates(
    *,
    team_tov: float,
    team_poss: float,
    team_fga: float,
    team_pfd: float,
    league_tov: float,
    league_poss: float,
    league_fga: float,
    league_pfd: float,
) -> OpponentRates:
    """#555-style shrunk trailing opponent rates (rate-kind combination inputs)."""
    if league_poss > 0:
        league_tov_r = league_tov / league_poss
        league_fga_r = league_fga / league_poss
        league_pfd_r = league_pfd / league_poss
    else:
        league_tov_r, league_fga_r, league_pfd_r = (
            TOV_RATE_PRIOR,
            FGA_PER_POSS_PRIOR,
            FOULS_DRAWN_PRIOR,
        )
    tov = shrunk_rate(team_tov, team_poss, league_tov_r, TOV_PSEUDO_POSS)
    fga = shrunk_rate(team_fga, team_poss, league_fga_r, OPP_PSEUDO_POSS)
    pfd = shrunk_rate(team_pfd, team_poss, league_pfd_r, FOULS_DRAWN_PSEUDO)
    assert tov is not None and fga is not None and pfd is not None
    adj = pfd / league_pfd_r if league_pfd_r > 0 else None
    return OpponentRates(
        tov_per_poss=tov,
        fga_per_poss=fga,
        fouls_drawn_per_poss=pfd,
        league_fouls_drawn_per_poss=league_pfd_r,
        fouls_drawn_adj=adj,
        league_possessions=league_poss,
        team_possessions=team_poss,
    )


@dataclass(frozen=True)
class ExposureForecast:
    """Expected opponent exposures faced at one minutes basis."""

    def_possessions_faced: float | None
    opp_live_tovs_faced: float | None
    opp_fga_faced: float | None
    fouls_drawn_adj: float | None


def exposures_at_minutes(minutes: float, pace48: float, rates: OpponentRates) -> ExposureForecast:
    if not math.isfinite(minutes) or minutes < 0 or not math.isfinite(pace48) or pace48 <= 0:
        raise ValueError("minutes must be finite nonnegative and pace positive")
    def_poss = minutes / 48.0 * pace48
    return ExposureForecast(
        def_possessions_faced=def_poss,
        opp_live_tovs_faced=def_poss * rates.tov_per_poss * TOV_LIVE_SHARE,
        opp_fga_faced=def_poss * rates.fga_per_poss,
        fouls_drawn_adj=rates.fouls_drawn_adj,
    )


def exposure_adj_means(
    shrunk_rates: Sequence[float | None],
    exposure: ExposureForecast,
) -> tuple[float | None, float | None, float | None]:
    """Exposure-adjusted means; ``None`` per stat when its exposure is missing.

    STL is capped at expected opponent live TOVs faced and BLK at
    expected opponent FGA faced, so a zero live-TOV exposure forces a
    zero STL mean. PF combines multiplicatively (rate-kind) and is
    capped at the foul-out mean.
    """
    if len(shrunk_rates) != 3:
        raise ValueError("shrunk rates must have one value per statistic")
    stl_rate, blk_rate, pf_rate = shrunk_rates
    stl: float | None = None
    if stl_rate is not None and exposure.opp_live_tovs_faced is not None:
        stl = min(stl_rate * exposure.opp_live_tovs_faced, exposure.opp_live_tovs_faced)
    blk: float | None = None
    if blk_rate is not None and exposure.opp_fga_faced is not None:
        blk = min(blk_rate * exposure.opp_fga_faced, exposure.opp_fga_faced)
    pf: float | None = None
    if (
        pf_rate is not None
        and exposure.def_possessions_faced is not None
        and exposure.fouls_drawn_adj is not None
    ):
        pf = min(pf_rate * exposure.def_possessions_faced * exposure.fouls_drawn_adj, PF_MEAN_CAP)
    return (stl, blk, pf)


def _scale_per36(
    rates: Sequence[float | None], minutes: float, pace48: float
) -> tuple[float | None, float | None, float | None]:
    factor = minutes / 36.0 * (pace48 / PACE_REFERENCE)
    out: list[float | None] = []
    for j, rate in enumerate(rates):
        if rate is None:
            out.append(None)
            continue
        if not math.isfinite(rate) or rate < 0:
            raise ValueError("per-36 rates must be finite and nonnegative")
        value = float(rate) * factor
        if j == 2:
            value = min(value, PF_MEAN_CAP)
        out.append(value)
    return cast("tuple[float | None, float | None, float | None]", tuple(out))


def arm_means_sparse(
    *,
    pooled_per36: Sequence[float | None],
    recent_per36: Sequence[float | None],
    neutral_per36: Sequence[float],
    exposure_conditional: Sequence[float | None],
    exposure_unconditional: Sequence[float | None],
    conditional_minutes: float,
    expected_minutes: float,
    pace48: float,
) -> tuple[
    dict[str, tuple[float | None, float | None, float | None]],
    dict[str, tuple[float | None, float | None, float | None]],
]:
    """Conditional/unconditional means per arm at identical minutes and pace."""
    for name, values in (
        ("pooled_per36", pooled_per36),
        ("recent_per36", recent_per36),
        ("exposure_conditional", exposure_conditional),
        ("exposure_unconditional", exposure_unconditional),
    ):
        if len(values) != 3:
            raise ValueError(f"{name} must have one value per statistic")
    if len(neutral_per36) != 3 or any(not math.isfinite(v) or v < 0 for v in neutral_per36):
        raise ValueError("neutral_per36 must be three finite nonnegative rates")
    if (
        not math.isfinite(conditional_minutes)
        or not math.isfinite(expected_minutes)
        or not math.isfinite(pace48)
        or conditional_minutes < 0
        or expected_minutes < 0
        or pace48 <= 0
    ):
        raise ValueError("minutes must be finite and nonnegative and pace positive")
    conditional: dict[str, tuple[float | None, float | None, float | None]] = {
        "pooled_count": _scale_per36(pooled_per36, conditional_minutes, pace48),
        "recent_per_minute": _scale_per36(recent_per36, conditional_minutes, pace48),
        "neutral_309": _scale_per36(neutral_per36, conditional_minutes, pace48),
        "exposure_adj": cast(
            "tuple[float | None, float | None, float | None]", tuple(exposure_conditional)
        ),
    }
    unconditional: dict[str, tuple[float | None, float | None, float | None]] = {
        "pooled_count": _scale_per36(pooled_per36, expected_minutes, pace48),
        "recent_per_minute": _scale_per36(recent_per36, expected_minutes, pace48),
        "neutral_309": _scale_per36(neutral_per36, expected_minutes, pace48),
        "exposure_adj": cast(
            "tuple[float | None, float | None, float | None]", tuple(exposure_unconditional)
        ),
    }
    return conditional, unconditional


# --- forecast rows and strict sample handling ----------------------------------


@dataclass(frozen=True)
class ForecastRowSparse:
    """One player/game/team/origin sparse-defense forecast, #557-style labels."""

    game_id: str
    season_start_year: int
    game_date: date
    origin_iso: str
    team_id: str
    opp_team_id: str
    player_id: int
    eligibility_basis: str
    playing_probability: float | None
    playing_probability_basis: str
    p_play_historical_proxy: float | None
    conditional_minutes: float
    expected_minutes_39: float
    projected_pace48: float
    recent_games: int
    recent_minutes_exposure: tuple[float, float, float]
    trailing_per36: tuple[float | None, float | None, float | None]
    frequency_bands: tuple[str, str, str]
    negbin_r: tuple[float | None, float | None, float | None]
    exposure_conditional: ExposureForecast
    exposure_unconditional: ExposureForecast
    fallback_flags: tuple[str, ...]
    conditional_means: dict[str, tuple[float | None, float | None, float | None]]
    unconditional_means: dict[str, tuple[float | None, float | None, float | None]]
    actuals: tuple[float | None, float | None, float | None]
    actual_minutes: float
    appeared: bool
    participated: bool
    actual_basis: str
    explicit_dnp: bool | None = None

    def __post_init__(self) -> None:
        if self.eligibility_basis not in (BASIS_HISTORICAL_PROXY, BASIS_VERIFIED_ROSTER):
            raise ValueError(f"unknown eligibility basis {self.eligibility_basis!r}")
        for name, prob in (
            ("playing_probability", self.playing_probability),
            ("p_play_historical_proxy", self.p_play_historical_proxy),
        ):
            if prob is not None and (not math.isfinite(prob) or not 0.0 <= prob <= 1.0):
                raise ValueError(f"{name} must be finite and lie in [0, 1]")
        if (
            self.eligibility_basis == BASIS_HISTORICAL_PROXY
            and self.playing_probability is not None
        ):
            raise ValueError("historical proxy rows carry no supported playing probability")
        if self.explicit_dnp is not None and type(self.explicit_dnp) is not bool:
            raise ValueError("explicit_dnp must be boolean or unknown")
        for name, value in (
            ("conditional_minutes", self.conditional_minutes),
            ("expected_minutes_39", self.expected_minutes_39),
            ("actual_minutes", self.actual_minutes),
        ):
            if not math.isfinite(value) or value < 0:
                raise ValueError(f"{name} must be finite and nonnegative")
        if len(self.recent_minutes_exposure) != 3 or any(
            not math.isfinite(v) or v < 0 for v in self.recent_minutes_exposure
        ):
            raise ValueError("recent_minutes_exposure must be three finite nonnegative values")
        if (
            len(self.trailing_per36) != 3
            or len(self.frequency_bands) != 3
            or len(self.negbin_r) != 3
        ):
            raise ValueError("trailing/band/dispersion fields must have one value per statistic")
        for band in self.frequency_bands:
            if band not in NB_CLIP_BY_BAND:
                raise ValueError(f"unknown frequency band {band!r}")
        for r in self.negbin_r:
            if r is not None and (not math.isfinite(r) or r <= 0):
                raise ValueError("negbin r must be positive finite or None (Poisson fallback)")
        for label, means in (
            ("conditional_means", self.conditional_means),
            ("unconditional_means", self.unconditional_means),
        ):
            if set(means) != set(ARMS):
                raise ValueError(f"{label} must carry exactly the arms {ARMS}")
            for arm, values in means.items():
                if len(values) != 3:
                    raise ValueError(f"{label}[{arm!r}] must have one value per statistic")
                for j, v in enumerate(values):
                    if v is not None and (not math.isfinite(v) or v < 0):
                        raise ValueError(f"{label}[{arm!r}] must be finite nonnegative or None")
                    if j == 2 and v is not None and v > PF_MEAN_CAP + 1e-9:
                        raise ValueError("personal-foul means are capped at 6 (foul-out)")
        if len(self.actuals) != 3:
            raise ValueError("actuals must have one value per statistic")
        for actual_value in self.actuals:
            if actual_value is not None and (not math.isfinite(actual_value) or actual_value < 0):
                raise ValueError("actuals must be finite and nonnegative or unknown (None)")
        if self.actual_basis not in ACTUAL_BASES:
            raise ValueError(f"unknown actual basis {self.actual_basis!r}; expected {ACTUAL_BASES}")
        if self.participated and not self.appeared:
            raise ValueError("a participated row must have appeared")
        if not self.appeared and self.actual_minutes != 0:
            raise ValueError("minutes without an appearance contradict the evidence")
        if self.participated != (self.appeared and self.actual_minutes > 0):
            raise ValueError("participated must agree with appeared and positive minutes")
        if self.appeared and self.actual_basis != "appeared":
            raise ValueError("an appeared row must carry actual_basis 'appeared'")
        if not self.appeared and self.actual_basis == "appeared":
            raise ValueError("actual_basis 'appeared' requires an appearance")
        if self.actual_basis == "explicit_dnp" and (
            self.explicit_dnp is not True
            or self.eligibility_basis != BASIS_VERIFIED_ROSTER
            or self.participated
        ):
            raise ValueError(
                "explicit DNP evidence requires a verified roster, explicit_dnp=True "
                "and non-participation"
            )
        if self.explicit_dnp is True and (
            self.actual_basis != "explicit_dnp"
            or self.eligibility_basis != BASIS_VERIFIED_ROSTER
            or self.appeared
        ):
            raise ValueError("explicit_dnp=True requires verified explicit-DNP evidence")
        if self.actual_basis == "proxy_nonappearance" and (
            self.eligibility_basis != BASIS_HISTORICAL_PROXY or self.explicit_dnp is True
        ):
            raise ValueError(
                "proxy nonappearances belong to historical proxy rows and are never "
                "explicit DNPs; verified unverified nonappearances stay 'unknown'"
            )

    @property
    def key(self) -> tuple[str, str, int, str]:
        return (self.game_id, self.team_id, self.player_id, self.origin_iso)


def _check_sample_basis(rows: Sequence[ForecastRowSparse], sample: str) -> None:
    if sample not in SAMPLES:
        raise ValueError(f"unknown sample {sample!r}; expected one of {SAMPLES}")
    bases = {row.eligibility_basis for row in rows}
    if sample == "historical_proxy_all" and bases not in (set(), {BASIS_HISTORICAL_PROXY}):
        raise ValueError(
            "historical_proxy_all sample requires eligibility_basis="
            f"{BASIS_HISTORICAL_PROXY!r} on every row; got {sorted(bases)}"
        )
    if sample == "eligible_roster" and bases not in (set(), {BASIS_VERIFIED_ROSTER}):
        raise ValueError(
            "eligible_roster sample requires eligibility_basis="
            f"{BASIS_VERIFIED_ROSTER!r} on every row; got {sorted(bases)}"
        )
    if sample == "conditional_on_playing" and len(bases) > 1:
        raise ValueError(
            "conditional_on_playing rows mix eligibility bases "
            f"{sorted(bases)}; score each basis separately"
        )


def _actual_for(row: ForecastRowSparse, sample: str, j: int) -> float | None:
    if sample == "conditional_on_playing":
        return row.actuals[j] if row.participated else None
    if sample == "historical_proxy_all":
        if row.appeared:
            return row.actuals[j]
        return 0.0 if row.actual_basis == "proxy_nonappearance" else None
    if sample == "eligible_roster":
        if row.appeared:
            return row.actuals[j]
        return 0.0 if (row.explicit_dnp is True and row.actual_basis == "explicit_dnp") else None
    raise ValueError(f"unknown sample {sample!r}")


def _prediction_for(row: ForecastRowSparse, sample: str, arm: str, j: int) -> float | None:
    means = row.conditional_means if sample == "conditional_on_playing" else row.unconditional_means
    if arm not in means:
        raise ValueError(f"unknown arm {arm!r}; expected one of {ARMS}")
    return means[arm][j]


def _exclusion_kind(row: ForecastRowSparse, sample: str) -> str:
    if sample == "conditional_on_playing" and not row.participated:
        return "excluded"
    return "unknown"


def _check_duplicate_keys(rows: Sequence[ForecastRowSparse]) -> None:
    seen: set[tuple[str, str, int, str]] = set()
    for row in rows:
        if row.key in seen:
            raise ValueError(f"duplicate forecast key {row.key}")
        seen.add(row.key)


# --- scorer (overall + subgroups in one pass) ----------------------------------


@dataclass
class _Cell:
    n: int = 0
    n_unknown: int = 0
    n_excluded: int = 0
    n_null_prediction: int = 0
    sum_abs: float = 0.0
    sum_sq: float = 0.0
    sum_bias: float = 0.0
    sum_pois: float = 0.0
    sum_nb: float = 0.0
    sum_p0_pois: float = 0.0
    sum_p0_nb: float = 0.0
    sum_tail_pois: float = 0.0
    sum_tail_nb: float = 0.0
    count_zero: int = 0
    count_tail: int = 0
    n_nb_fallback: int = 0
    n_pois_floored: int = 0
    cov_pois: list[int] = field(default_factory=lambda: [0, 0, 0])
    cov_nb: list[int] = field(default_factory=lambda: [0, 0, 0])

    def metrics(self, stat: str) -> dict[str, Any]:
        n = self.n

        def mean(v: float) -> float | None:
            return v / n if n else None

        def rate(c: int) -> float | None:
            return c / n if n else None

        pois = mean(self.sum_pois)
        nb = mean(self.sum_nb)
        cov_p: dict[str, float | None] = {
            str(int(c * 100)): rate(self.cov_pois[i]) for i, c in enumerate(COVERAGES)
        }
        cov_n: dict[str, float | None] = {
            str(int(c * 100)): rate(self.cov_nb[i]) for i, c in enumerate(COVERAGES)
        }
        return {
            "n": n,
            "n_unknown_actual": self.n_unknown,
            "n_sample_excluded": self.n_excluded,
            "n_null_prediction": self.n_null_prediction,
            "mae": mean(self.sum_abs),
            "rmse": math.sqrt(self.sum_sq / n) if n else None,
            "bias": mean(self.sum_bias),
            "poisson_log_score": pois,
            "poisson_nll": -pois if pois is not None else None,
            "negbin_log_score": nb,
            "negbin_nll": -nb if nb is not None else None,
            "poisson_floor": POISSON_FLOOR,
            "n_poisson_floored": self.n_pois_floored,
            "n_negbin_poisson_fallback": self.n_nb_fallback,
            "empirical_zero_rate": rate(self.count_zero),
            "predicted_p0_poisson": mean(self.sum_p0_pois),
            "predicted_p0_negbin": mean(self.sum_p0_nb),
            "empirical_tail_rate": rate(self.count_tail),
            "predicted_tail_poisson": mean(self.sum_tail_pois),
            "predicted_tail_negbin": mean(self.sum_tail_nb),
            "tail_definition": TAIL_DEFINITIONS[stat],
            "coverage_poisson": cov_p,
            "coverage_negbin": cov_n,
        }


def _aggregate(
    rows: Sequence[ForecastRowSparse],
    sample: SampleName,
    arms: Sequence[str],
    group_of: Any,  # Callable[[ForecastRowSparse, int], str]
) -> dict[str, dict[str, dict[str, dict[str, Any]]]]:
    _check_sample_basis(rows, sample)
    _check_duplicate_keys(rows)
    for arm in arms:
        if arm not in ARMS:
            raise ValueError(f"unknown arm {arm!r}; expected one of {ARMS}")
    cells: dict[tuple[str, str, str], _Cell] = {}

    def cell(group: str, arm: str, stat: str) -> _Cell:
        key = (group, arm, stat)
        if key not in cells:
            cells[key] = _Cell()
        return cells[key]

    for row in rows:
        for j, stat in enumerate(STATS):
            group = str(group_of(row, j))
            actual = _actual_for(row, sample, j)
            for arm in arms:
                c = cell(group, arm, stat)
                if actual is None:
                    if _exclusion_kind(row, sample) == "unknown":
                        c.n_unknown += 1
                    else:
                        c.n_excluded += 1
                    continue
                pred = _prediction_for(row, sample, arm, j)
                if pred is None:
                    c.n_null_prediction += 1
                    continue
                c.n += 1
                err = pred - actual
                c.sum_abs += abs(err)
                c.sum_sq += err * err
                c.sum_bias += err
                if pred < POISSON_FLOOR:
                    c.n_pois_floored += 1
                ev = evaluate_distribution(stat, actual, pred, row.negbin_r[j])
                if ev.negbin_is_poisson_fallback:
                    c.n_nb_fallback += 1
                c.sum_pois += ev.poisson_log_score
                c.sum_nb += ev.negbin_log_score
                c.sum_p0_pois += ev.p0_poisson
                c.sum_p0_nb += ev.p0_negbin
                c.sum_tail_pois += ev.tail_poisson
                c.sum_tail_nb += ev.tail_negbin
                c.count_zero += int(actual == 0.0)
                c.count_tail += int(_is_tail(stat, actual))
                for i in range(3):
                    lo, hi = ev.intervals_poisson[i]
                    c.cov_pois[i] += int(lo <= actual <= hi)
                    lo, hi = ev.intervals_negbin[i]
                    c.cov_nb[i] += int(lo <= actual <= hi)
    out: dict[str, dict[str, dict[str, dict[str, Any]]]] = {}
    for (group, arm, stat), c in cells.items():
        out.setdefault(group, {}).setdefault(stat, {})[arm] = c.metrics(stat)
    return out


def score_forecasts_sparse(
    rows: Sequence[ForecastRowSparse],
    *,
    sample: SampleName,
    arms: Sequence[str] = ARMS,
) -> dict[str, Any]:
    """Overall per-arm/stat metrics for one strict sample (both distributions)."""
    grouped = _aggregate(rows, sample, arms, lambda r, j: "all")
    by_stat: dict[str, Any] = {}
    for stat in STATS:
        by_stat[stat] = {arm: grouped.get("all", {}).get(stat, {}).get(arm) for arm in arms}
    return by_stat


def score_subgroups(
    rows: Sequence[ForecastRowSparse],
    *,
    sample: SampleName,
    arms: Sequence[str] = ARMS,
) -> dict[str, Any]:
    """Minutes-band x trailing-frequency-band cells for one strict sample."""
    grouped = _aggregate(
        rows,
        sample,
        arms,
        lambda r, j: f"{minutes_band(r.conditional_minutes)}|{r.frequency_bands[j]}",
    )
    return grouped


def _week_interval(
    sums_by_week: Mapping[date, float], counts_by_week: Mapping[date, int], *, draws: int, seed: int
) -> tuple[float, float] | None:
    weeks = sorted(sums_by_week)
    if not weeks:
        return None
    if draws <= 0:
        total = sum(sums_by_week.values())
        count = sum(counts_by_week.values())
        value = total / count if count else None
        return None if value is None else (value, value)
    sums = np.array([sums_by_week[w] for w in weeks], dtype=np.float64)
    counts = np.array([counts_by_week[w] for w in weeks], dtype=np.float64)
    rng = np.random.default_rng(seed)
    index = rng.integers(0, len(weeks), size=(draws, len(weeks)))
    estimates = sums[index].sum(axis=1) / counts[index].sum(axis=1)
    lower, upper = np.percentile(estimates, [2.5, 97.5])
    return float(lower), float(upper)


def paired_contrasts_sparse(
    rows: Sequence[ForecastRowSparse],
    *,
    sample: SampleName,
    stat: StatName,
    contrasts: Sequence[tuple[str, str]],
    draws: int = BOOTSTRAP_DRAWS,
    seed: int = BOOTSTRAP_SEED,
) -> dict[str, dict[str, Any]]:
    """Paired candidate-minus-control Monday-week deltas in one row pass.

    Reports MAE, MSE and both Poisson/NegBin log-score deltas with
    Monday-Sunday Eastern-week bootstrap intervals (seed 535), exactly
    the #557 paired shape extended to the second distribution. Rows
    whose either-arm mean is missing are counted (``n_null_paired``),
    never silently dropped from the accounting.
    """
    _check_sample_basis(rows, sample)
    _check_duplicate_keys(rows)
    j = STATS.index(stat)
    n_unknown = 0
    n_excluded = 0
    # First pass: per-row per-arm values (abs/sq/pois/nb) for scored rows;
    # a missing arm mean is stored as NaN and counted per contrast below.
    scored_cache: list[tuple[date, dict[str, float]]] = []
    for row in rows:
        actual = _actual_for(row, sample, j)
        if actual is None:
            if _exclusion_kind(row, sample) == "unknown":
                n_unknown += 1
            else:
                n_excluded += 1
            continue
        vals: dict[str, float] = {}
        for arm in ARMS:
            pred = _prediction_for(row, sample, arm, j)
            if pred is None:
                vals[arm] = float("nan")
                continue
            err = pred - actual
            pois, nb = distribution_log_scores(stat, actual, pred, row.negbin_r[j])
            vals[arm] = abs(err)
            vals[f"{arm}:sq"] = err * err
            vals[f"{arm}:pois"] = pois
            vals[f"{arm}:nb"] = nb
        scored_cache.append((monday_week(row.game_date), vals))
    out: dict[str, dict[str, Any]] = {}
    for cand, ctrl in contrasts:
        name = f"{cand}_minus_{ctrl}"
        mae_s: dict[date, float] = {}
        mse_s: dict[date, float] = {}
        pois_s: dict[date, float] = {}
        nb_s: dict[date, float] = {}
        counts: dict[date, int] = {}
        cand_abs: list[float] = []
        ctrl_abs: list[float] = []
        cand_sq: list[float] = []
        ctrl_sq: list[float] = []
        cand_p: list[float] = []
        ctrl_p: list[float] = []
        cand_n: list[float] = []
        ctrl_n: list[float] = []
        nulls = 0
        for week, vals in scored_cache:
            if math.isnan(vals.get(cand, float("nan"))) or math.isnan(vals.get(ctrl, float("nan"))):
                nulls += 1
                continue
            mae_s[week] = mae_s.get(week, 0.0) + vals[cand] - vals[ctrl]
            mse_s[week] = mse_s.get(week, 0.0) + vals[f"{cand}:sq"] - vals[f"{ctrl}:sq"]
            pois_s[week] = pois_s.get(week, 0.0) + vals[f"{cand}:pois"] - vals[f"{ctrl}:pois"]
            nb_s[week] = nb_s.get(week, 0.0) + vals[f"{cand}:nb"] - vals[f"{ctrl}:nb"]
            counts[week] = counts.get(week, 0) + 1
            cand_abs.append(vals[cand])
            ctrl_abs.append(vals[ctrl])
            cand_sq.append(vals[f"{cand}:sq"])
            ctrl_sq.append(vals[f"{ctrl}:sq"])
            cand_p.append(vals[f"{cand}:pois"])
            ctrl_p.append(vals[f"{ctrl}:pois"])
            cand_n.append(vals[f"{cand}:nb"])
            ctrl_n.append(vals[f"{ctrl}:nb"])
        nn = len(cand_abs)

        def _mean(v: list[float]) -> float | None:
            return float(np.mean(v)) if v else None

        out[name] = {
            "stat": stat,
            "sample": sample,
            "candidate": cand,
            "control": ctrl,
            "n": nn,
            "n_unknown_actual": n_unknown,
            "n_sample_excluded": n_excluded,
            "n_null_paired": nulls,
            "weeks": len(counts),
            "mae_candidate": _mean(cand_abs),
            "mae_control": _mean(ctrl_abs),
            "delta_mae": (float(np.mean(cand_abs)) - float(np.mean(ctrl_abs))) if nn else None,
            "ci95_week_mae": _week_interval(mae_s, counts, draws=draws, seed=seed),
            "rmse_candidate": float(np.sqrt(np.mean(cand_sq))) if nn else None,
            "rmse_control": float(np.sqrt(np.mean(ctrl_sq))) if nn else None,
            "delta_mse": (float(np.mean(cand_sq)) - float(np.mean(ctrl_sq))) if nn else None,
            "ci95_week_mse": _week_interval(mse_s, counts, draws=draws, seed=seed),
            "poisson_log_score_candidate": _mean(cand_p),
            "poisson_log_score_control": _mean(ctrl_p),
            "delta_poisson_log_score": (float(np.mean(cand_p)) - float(np.mean(ctrl_p)))
            if nn
            else None,
            "ci95_week_poisson_log_score": _week_interval(pois_s, counts, draws=draws, seed=seed),
            "negbin_log_score_candidate": _mean(cand_n),
            "negbin_log_score_control": _mean(ctrl_n),
            "delta_negbin_log_score": (float(np.mean(cand_n)) - float(np.mean(ctrl_n)))
            if nn
            else None,
            "ci95_week_negbin_log_score": _week_interval(nb_s, counts, draws=draws, seed=seed),
            "poisson_floor": POISSON_FLOOR,
        }
    return out


def paired_week_delta_sparse(
    rows: Sequence[ForecastRowSparse],
    *,
    sample: SampleName,
    candidate: str,
    control: str,
    stat: StatName,
    draws: int = BOOTSTRAP_DRAWS,
    seed: int = BOOTSTRAP_SEED,
) -> dict[str, Any]:
    """Single-contrast convenience wrapper over :func:`paired_contrasts_sparse`."""
    return paired_contrasts_sparse(
        rows, sample=sample, stat=stat, contrasts=((candidate, control),), draws=draws, seed=seed
    )[f"{candidate}_minus_{control}"]


def verdict_for_stat(
    exp_paired: Mapping[str, Any], neu_paired: Mapping[str, Any]
) -> dict[str, Any]:
    """Frozen falsification verdict from Gold-pooled proxy paired contrasts.

    Adopt ``exposure_adj`` only when its MAE week interval lies wholly
    below zero against ``pooled_count`` and both log-score deltas are
    positive; the neutral diagnostic wins the same way only when it also
    beats the exposure candidate on MAE. Otherwise retain pooled.
    """

    def ok(p: Mapping[str, Any]) -> bool:
        interval = p.get("ci95_week_mae")
        return bool(
            p.get("delta_mae") is not None
            and float(p["delta_mae"]) < 0
            and interval is not None
            and interval[1] < 0
            and (p.get("delta_poisson_log_score") or 0.0) > 0
            and (p.get("delta_negbin_log_score") or 0.0) > 0
        )

    exp_ok, neu_ok = ok(exp_paired), ok(neu_paired)
    exp_mae = exp_paired.get("delta_mae")
    neu_mae = neu_paired.get("delta_mae")
    if exp_ok and (
        not neu_ok or (exp_mae is not None and neu_mae is not None and exp_mae <= neu_mae)
    ):
        verdict = "adopt_exposure_adj"
    elif neu_ok:
        verdict = "neutral_309_best_diagnostic"
    else:
        verdict = "retain_pooled_count"
    return {
        "verdict": verdict,
        "exposure_beats_pooled": exp_ok,
        "neutral_beats_pooled": neu_ok,
        "exposure_delta_mae": exp_mae,
        "neutral_delta_mae": neu_mae,
        "rule": (
            "Gold-pooled historical_proxy_all: MAE Monday-week CI wholly < 0 and "
            "Poisson+NegBin log deltas > 0 vs pooled_count; neutral also must beat "
            "exposure on MAE to displace it; otherwise retain pooled_count"
        ),
    }


# --- pinned loading and the dated sweep ----------------------------------------


@dataclass(frozen=True)
class TeamExposureRow:
    game_id: str
    team_id: str
    opp_team_id: str
    game_date: date
    poss: float | None
    fga: float | None
    tov: float | None
    pfd: float | None
    pace: float | None


def _canonical_game_id(value: Any) -> str:
    from bil.data.pilot_inputs import nba_game_id

    return nba_game_id(str(value))


def _load_team_exposures(
    data_root: Path,
) -> tuple[dict[tuple[str, str], TeamExposureRow], dict[int, dict[str, float]], dict[str, Any]]:
    """Verify BOX_PINS team hashes, then load regular-season team exposures."""
    import duckdb

    from bil.models.lebron.luck import BOX_PINS

    by_key: dict[tuple[str, str], TeamExposureRow] = {}
    pace_by_game: dict[int, dict[str, float]] = {}
    digests: dict[str, Any] = {}
    with duckdb.connect() as db:
        db.execute("SET threads=2")
        for season in POSSESSION_SEASONS:
            snapshot, _player_sha, team_sha = BOX_PINS[season]
            label = f"{season}-{(season + 1) % 100:02d}"
            team_path = data_root / "raw" / label / snapshot / "team_game_logs.parquet"
            verified = verify_file_hash(team_path, team_sha)
            digests[str(season)] = {"snapshot": snapshot, "team_game_logs_sha256": verified}
            pace_sums: dict[str, list[float]] = defaultdict(list)
            for gid, team, opp, gdate, poss, fga, tov, pfd, pace in db.execute(
                "SELECT game_id, team_id, opp_team_id, game_date, poss, fga, tov, pfd, pace "
                "FROM read_parquet(?) WHERE poss IS NOT NULL",
                [str(team_path)],
            ).fetchall():
                gid_s = _canonical_game_id(gid)
                if not gid_s.startswith("002"):
                    continue
                day = gdate if isinstance(gdate, date) else date.fromisoformat(str(gdate)[:10])
                row = TeamExposureRow(
                    game_id=gid_s,
                    team_id=str(team),
                    opp_team_id=str(opp),
                    game_date=day,
                    poss=None if poss is None else float(poss),
                    fga=None if fga is None else float(fga),
                    tov=None if tov is None else float(tov),
                    pfd=None if pfd is None else float(pfd),
                    pace=None if pace is None else float(pace),
                )
                by_key[(gid_s, str(team))] = row
                if pace is not None and float(pace) > 0:
                    pace_sums[gid_s].append(float(pace))
            pace_by_game[season] = {
                gid: float(np.mean(values)) for gid, values in pace_sums.items() if values
            }
    return by_key, pace_by_game, digests


@dataclass
class _LeagueSumsSparse:
    count: list[float] = field(default_factory=lambda: [0.0] * 3)
    minutes: list[float] = field(default_factory=lambda: [0.0] * 3)
    denom: list[float] = field(default_factory=lambda: [0.0] * 3)

    def add(self, row: SparseHistory) -> None:
        for j in range(3):
            value = row.counts[j]
            if value is None:
                continue
            self.count[j] += value
            self.minutes[j] += row.minutes
            d = row.denominators[j]
            if d is not None:
                self.denom[j] += d

    def per36(self) -> tuple[float | None, float | None, float | None]:
        return cast(
            "tuple[float | None, float | None, float | None]",
            tuple(
                self.count[j] * 36.0 / self.minutes[j] if self.minutes[j] > 0 else None
                for j in range(3)
            ),
        )

    def per_denominator(self) -> tuple[float | None, float | None, float | None]:
        return cast(
            "tuple[float | None, float | None, float | None]",
            tuple(self.count[j] / self.denom[j] if self.denom[j] > 0 else None for j in range(3)),
        )


@dataclass
class _OpponentState:
    league: list[float] = field(default_factory=lambda: [0.0] * 4)  # tov, poss, fga, pfd
    teams: dict[str, list[float]] = field(default_factory=dict)

    def add(self, row: TeamExposureRow) -> None:
        values = [row.tov, row.poss, row.fga, row.pfd]
        for i, v in enumerate(values):
            if v is not None:
                self.league[i] += v
        cell = self.teams.setdefault(row.team_id, [0.0] * 4)
        for i, v in enumerate(values):
            if v is not None:
                cell[i] += v

    def rates_for(self, opp_team: str) -> OpponentRates:
        cell = self.teams.get(opp_team, [0.0] * 4)
        return opponent_rates(
            team_tov=cell[0],
            team_poss=cell[1],
            team_fga=cell[2],
            team_pfd=cell[3],
            league_tov=self.league[0],
            league_poss=self.league[1],
            league_fga=self.league[2],
            league_pfd=self.league[3],
        )


@dataclass(frozen=True)
class BuildResultSparse:
    forecasts: tuple[ForecastRowSparse, ...]
    coverage_by_season: dict[str, Any]
    digests: dict[str, Any]


def _sparse_counts(a: Any) -> tuple[float | None, float | None, float | None]:
    return (
        None if a.stl is None else float(a.stl),
        None if a.blk is None else float(a.blk),
        None if a.pf is None else float(a.pf),
    )


def build_forecasts_sparse(data_root: Path) -> BuildResultSparse:
    """Dated historical-proxy sparse-defense forecasts for the eval seasons."""
    from bil.models.darko.box_forecast import pregame_roles
    from bil.models.darko.dpm import KalmanSkillTracker
    from bil.models.darko.validation import (
        SKILLS_BENCH,
        _load_all_logs_and_games,
        _load_kalman_params,
    )
    from bil.models.expected_impact_outer import ADDENDUM, parse_config
    from bil.models.team_outcomes import BoxIndex, project_minutes

    processed = data_root / "processed"
    skills_path = processed / SKILLS_BENCH.relative_to("data/processed")
    digests: dict[str, Any] = {"skills_benchmark_sha256": _sha256_file(skills_path)}
    team_by_key, pace_by_season, team_digests = _load_team_exposures(data_root)
    digests["box_pins_team"] = team_digests
    logs, games = _load_all_logs_and_games(data_root / "raw", parse_config(ADDENDUM.read_text()))
    params = _load_kalman_params(skills_path)
    common = tuple(params[c].prior_mean for c in FEATURE_CODES)
    tracker = KalmanSkillTracker([a for s in sorted(logs) for a in logs[s]], params, {})
    index = BoxIndex.build(logs)

    # Team minutes totals give the on-court time share for faced exposures.
    team_minutes: dict[tuple[str, str], float] = defaultdict(float)
    for season in sorted(logs):
        for a in logs[season]:
            if a.season_type == "regular":
                team_minutes[(a.game_id, a.team_id)] += a.minutes_ms / 60_000.0

    history_by_player: dict[int, list[SparseHistory]] = defaultdict(list)
    regular_by_date: dict[date, list[SparseHistory]] = defaultdict(list)
    opp_by_date: dict[date, list[TeamExposureRow]] = defaultdict(list)
    for row in team_by_key.values():
        opp_by_date[row.game_date].append(row)
    for season in sorted(logs):
        for a in logs[season]:
            if a.season_type != "regular" or a.minutes_ms <= 0:
                continue
            minutes = a.minutes_ms / 60_000.0
            total_team_minutes = team_minutes.get((a.game_id, a.team_id), 0.0)
            share = (5.0 * minutes / total_team_minutes) if total_team_minutes > 0 else None
            opp_row = team_by_key.get((a.game_id, a.opp_team_id))

            def denoms(opp_val: float | None, scale: float) -> float | None:
                return None if (opp_val is None or share is None) else opp_val * share * scale

            hist = SparseHistory(
                game_date=a.game_date,
                player_id=int(a.player_id),
                minutes=minutes,
                counts=_sparse_counts(a),
                denominators=(
                    denoms(None if opp_row is None else opp_row.tov, TOV_LIVE_SHARE),
                    denoms(None if opp_row is None else opp_row.fga, 1.0),
                    denoms(None if opp_row is None else opp_row.poss, 1.0),
                ),
            )
            history_by_player[hist.player_id].append(hist)
            regular_by_date[a.game_date].append(hist)
    for rows_for_player in history_by_player.values():
        rows_for_player.sort(key=lambda r: (r.game_date, r.player_id))
    player_dates = {
        pid: [r.game_date for r in rows_for_player]
        for pid, rows_for_player in history_by_player.items()
    }

    forecasts: list[ForecastRowSparse] = []
    coverage: dict[str, Any] = {}
    league = _LeagueSumsSparse()
    opp_state = _OpponentState()
    regular_dates = sorted(regular_by_date)
    opp_dates = sorted(opp_by_date)
    league_pointer = 0
    opp_pointer = 0
    first_eval_date = min(g.day for g in games if g.season in EVAL_SEASONS)

    for season in EVAL_SEASONS:
        games_by_day: dict[date, list[Any]] = defaultdict(list)
        for g in games:
            if g.season == season:
                games_by_day[g.day].append(g)
        apps_by_day: dict[date, list[Any]] = defaultdict(list)
        for box in logs[season]:
            apps_by_day[box.game_date].append(box)
        observed_pace = pace_by_season.get(season, {})
        pace_history: dict[str, list[float]] = defaultdict(list)
        season_coverage: dict[str, Any] = {
            "scheduled_regular_games": 0,
            "scheduled_regular_team_games": 0,
            "candidate_rows": 0,
            "participated_rows": 0,
            "proxy_nonappearance_rows": 0,
            "zero_minute_appearance_rows": 0,
            "omitted_participants": 0,
            "positive_participant_rows_total": 0,
            "unknown_actual_by_stat": {stat: 0 for stat in STATS},
            "exposure_null_prediction_by_stat": {stat: 0 for stat in STATS},
            "recent_league_fallback_rows_by_stat": {stat: 0 for stat in STATS},
            "denominator_league_fallback_rows_by_stat": {stat: 0 for stat in STATS},
        }
        for day in sorted(games_by_day):
            while league_pointer < len(regular_dates) and regular_dates[league_pointer] < day:
                for hist in regular_by_date[regular_dates[league_pointer]]:
                    league.add(hist)
                league_pointer += 1
            while opp_pointer < len(opp_dates) and opp_dates[opp_pointer] < day:
                for trow in opp_by_date[opp_dates[opp_pointer]]:
                    opp_state.add(trow)
                opp_pointer += 1
            if day < first_eval_date:
                continue
            skills = tracker.advance_to(day)
            league_per36 = league.per36()
            league_den = league.per_denominator()
            matches = games_by_day[day]
            by_key = {(a.game_id, a.team_id, int(a.player_id)): a for a in apps_by_day[day]}
            schedule: list[tuple[str, str, str, bool]] = []
            for g in matches:
                for team, opp in (g.teams, reversed(g.teams)):
                    schedule.append((g.game_id, team, opp, not g.playoff))
            opp_rates_cache: dict[str, OpponentRates] = {}
            for gid, team, opp, is_regular in schedule:
                if not is_regular:
                    continue
                season_coverage["scheduled_regular_team_games"] += 1
                prior_pace = pace_history[team][-10:] + pace_history[opp][-10:]
                pace_estimate = float(np.mean(prior_pace)) if prior_pace else PACE_FALLBACK
                roles = pregame_roles(index, {}, season, team, day)
                baseline_minutes = project_minutes(index, season, team, day).minutes
                actual_participants = index.minutes.get((gid, team), {})
                season_coverage["positive_participant_rows_total"] += len(actual_participants)
                season_coverage["omitted_participants"] += len(
                    set(actual_participants) - set(roles)
                )
                if opp not in opp_rates_cache:
                    opp_rates_cache[opp] = opp_state.rates_for(opp)
                opp_rates = opp_rates_cache[opp]
                for pid in sorted(roles):
                    role = roles[pid]
                    appearance = by_key.get((gid, team, pid))
                    appeared = appearance is not None
                    actual_minutes = appearance.minutes_ms / 60_000.0 if appearance else 0.0
                    participated = appeared and actual_minutes > 0
                    if appeared:
                        actuals = _sparse_counts(appearance)
                        actual_basis = "appeared"
                        for jj, stat in enumerate(STATS):
                            if actuals[jj] is None:
                                season_coverage["unknown_actual_by_stat"][stat] += 1
                    else:
                        actuals = (0.0, 0.0, 0.0)
                        actual_basis = "proxy_nonappearance"
                    if appeared and actual_minutes == 0:
                        season_coverage["zero_minute_appearance_rows"] += 1
                    player_history = history_by_player.get(pid, [])
                    dates = player_dates.get(pid, [])
                    end = bisect.bisect_left(dates, day)
                    window = tuple(player_history[max(0, end - RECENT_GAMES) : end])
                    recent = sparse_rates_from_window(
                        window, league_per36=league_per36, league_rate_per_denominator=league_den
                    )
                    neutral_vec = skills.means.get(str(pid), common)
                    neutral_per36 = tuple(
                        max(0.0, float(neutral_vec[NEUTRAL_INDEX[stat]])) for stat in STATS
                    )
                    exp_cond = exposures_at_minutes(
                        role.minutes_if_playing, pace_estimate, opp_rates
                    )
                    exp_uncond = exposures_at_minutes(
                        baseline_minutes.get(pid, 0.0), pace_estimate, opp_rates
                    )
                    exposure_cond = exposure_adj_means(recent.shrunk_rate_per_denominator, exp_cond)
                    exposure_uncond = exposure_adj_means(
                        recent.shrunk_rate_per_denominator, exp_uncond
                    )
                    conditional, unconditional = arm_means_sparse(
                        pooled_per36=league_per36,
                        recent_per36=recent.per36,
                        neutral_per36=neutral_per36,
                        exposure_conditional=exposure_cond,
                        exposure_unconditional=exposure_uncond,
                        conditional_minutes=role.minutes_if_playing,
                        expected_minutes=baseline_minutes.get(pid, 0.0),
                        pace48=pace_estimate,
                    )
                    flags: list[str] = []
                    if str(pid) not in skills.means:
                        flags.append("neutral:league_prior_no_history")
                    if opp_rates.league_possessions <= 0:
                        flags.append("opponent:frozen_prior_fallback")
                    for jj, stat in enumerate(STATS):
                        if recent.league_fallback_per_minute[jj]:
                            flags.append(f"recent_per_minute:{stat}:league_fallback")
                            season_coverage["recent_league_fallback_rows_by_stat"][stat] += 1
                        if recent.denominator_league_fallback[jj]:
                            flags.append(f"exposure_adj:{stat}:league_fallback_sparse_exposure")
                            season_coverage["denominator_league_fallback_rows_by_stat"][stat] += 1
                        if exposure_cond[jj] is None:
                            flags.append(f"exposure_adj:{stat}:missing_exposure")
                            season_coverage["exposure_null_prediction_by_stat"][stat] += 1
                    forecasts.append(
                        ForecastRowSparse(
                            game_id=gid,
                            season_start_year=season,
                            game_date=day,
                            origin_iso=eastern_midnight_iso(day),
                            team_id=team,
                            opp_team_id=opp,
                            player_id=pid,
                            eligibility_basis=BASIS_HISTORICAL_PROXY,
                            playing_probability=None,
                            playing_probability_basis="unsupported_historical_proxy_only",
                            p_play_historical_proxy=role.probability_play,
                            conditional_minutes=role.minutes_if_playing,
                            expected_minutes_39=baseline_minutes.get(pid, 0.0),
                            projected_pace48=pace_estimate,
                            recent_games=len(window),
                            recent_minutes_exposure=recent.minutes_exposure,
                            trailing_per36=recent.trailing_per36,
                            frequency_bands=recent.frequency_bands,
                            negbin_r=recent.negbin_r,
                            exposure_conditional=exp_cond,
                            exposure_unconditional=exp_uncond,
                            fallback_flags=tuple(flags),
                            conditional_means=conditional,
                            unconditional_means=unconditional,
                            actuals=actuals,
                            actual_minutes=actual_minutes,
                            appeared=appeared,
                            participated=bool(participated),
                            actual_basis=actual_basis,
                        )
                    )
                    season_coverage["candidate_rows"] += 1
                    season_coverage["participated_rows"] += int(bool(participated))
                    season_coverage["proxy_nonappearance_rows"] += int(not appeared)
            for gid, team, _opp, _regular in schedule:
                if gid in observed_pace:
                    pace_history[team].append(observed_pace[gid])
        season_coverage["scheduled_regular_games"] = sum(
            1 for g in games if g.season == season and not g.playoff
        )
        season_coverage["participant_accounting_ok"] = (
            season_coverage["participated_rows"] + season_coverage["omitted_participants"]
            == season_coverage["positive_participant_rows_total"]
        )
        coverage[str(season)] = season_coverage
    return BuildResultSparse(
        forecasts=tuple(forecasts), coverage_by_season=coverage, digests=digests
    )


def _sha256_file(path: Path) -> str:
    import hashlib

    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


# --- evidence -------------------------------------------------------------------

CONTRASTS: tuple[tuple[str, str], ...] = (
    ("exposure_adj", "pooled_count"),
    ("recent_per_minute", "pooled_count"),
    ("neutral_309", "pooled_count"),
    ("exposure_adj", "recent_per_minute"),
)


def _rows_for_seasons(
    rows: Sequence[ForecastRowSparse], seasons: Sequence[int]
) -> list[ForecastRowSparse]:
    allowed = set(seasons)
    return [r for r in rows if r.season_start_year in allowed]


def score_sets_sparse(
    rows: Sequence[ForecastRowSparse], *, draws: int = BOOTSTRAP_DRAWS
) -> dict[str, Any]:
    """Per-set overall, subgroup and paired results for the proxy samples."""
    results: dict[str, Any] = {}
    for set_name, seasons in SETS:
        subset = _rows_for_seasons(rows, seasons)
        entry: dict[str, Any] = {
            "seasons": list(seasons),
            "forecast_rows": len(subset),
            "neutral_309_clock": {
                "parent_train_cutoff": NEUTRAL_PARENT_TRAIN_CUTOFF,
                "diagnostic_only": any(s in NEUTRAL_DIAGNOSTIC_ONLY_SEASONS for s in seasons),
                "diagnostic_only_seasons": [
                    s for s in seasons if s in NEUTRAL_DIAGNOSTIC_ONLY_SEASONS
                ],
            },
        }
        for sample in ("historical_proxy_all", "conditional_on_playing"):
            typed: SampleName = sample
            entry[sample] = {
                "arms": score_forecasts_sparse(subset, sample=typed),
                "subgroups": score_subgroups(subset, sample=typed),
                "paired": {
                    stat: paired_contrasts_sparse(
                        subset,
                        sample=typed,
                        stat=cast(StatName, stat),
                        contrasts=CONTRASTS,
                        draws=draws,
                    )
                    for stat in STATS
                },
            }
        entry["eligible_roster"] = {
            "available": False,
            "rows_with_verified_basis": 0,
            "reason": (
                "no verified dated roster basis in the pinned historical inputs; "
                "historical proxy rows are never relabelled as eligible"
            ),
        }
        results[set_name] = entry
    return results


def per_stat_verdicts(results: Mapping[str, Any]) -> dict[str, Any]:
    gold = results.get("gold_pooled", {}).get("historical_proxy_all", {}).get("paired", {})
    verdicts: dict[str, Any] = {}
    for stat in STATS:
        paired = gold.get(stat, {})
        verdicts[stat] = verdict_for_stat(
            paired.get("exposure_adj_minus_pooled_count", {}),
            paired.get("neutral_309_minus_pooled_count", {}),
        )
    return verdicts


def _forecast_csv_rows(rows: Sequence[ForecastRowSparse]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for r in rows:
        record: dict[str, Any] = {
            "origin_iso": r.origin_iso,
            "game_id": r.game_id,
            "season_start_year": r.season_start_year,
            "game_date": r.game_date.isoformat(),
            "team_id": r.team_id,
            "opp_team_id": r.opp_team_id,
            "player_id": r.player_id,
            "eligibility_basis": r.eligibility_basis,
            "playing_probability": r.playing_probability,
            "playing_probability_basis": r.playing_probability_basis,
            "p_play_historical_proxy": r.p_play_historical_proxy,
            "conditional_minutes": r.conditional_minutes,
            "expected_minutes_39": r.expected_minutes_39,
            "projected_pace48": r.projected_pace48,
            "recent_games": r.recent_games,
            "fallback_flags": ";".join(r.fallback_flags),
            "neutral_parent_train_cutoff": NEUTRAL_PARENT_TRAIN_CUTOFF,
            "neutral_diagnostic_only": int(r.season_start_year in NEUTRAL_DIAGNOSTIC_ONLY_SEASONS),
            "tov_live_share_frozen": TOV_LIVE_SHARE,
        }
        for j, stat in enumerate(STATS):
            record[f"trailing_per36_{stat}"] = r.trailing_per36[j]
            record[f"frequency_band_{stat}"] = r.frequency_bands[j]
            record[f"negbin_r_{stat}"] = r.negbin_r[j]
            record[f"recent_minutes_exposure_{stat}"] = r.recent_minutes_exposure[j]
        for label, exp in (
            ("conditional", r.exposure_conditional),
            ("unconditional", r.exposure_unconditional),
        ):
            record[f"exposure_{label}_def_possessions_faced"] = exp.def_possessions_faced
            record[f"exposure_{label}_opp_live_tovs_faced"] = exp.opp_live_tovs_faced
            record[f"exposure_{label}_opp_fga_faced"] = exp.opp_fga_faced
            record[f"exposure_{label}_fouls_drawn_adj"] = exp.fouls_drawn_adj
        for arm in ARMS:
            for j, stat in enumerate(STATS):
                record[f"{arm}_conditional_{stat}"] = r.conditional_means[arm][j]
                record[f"{arm}_unconditional_{stat}"] = r.unconditional_means[arm][j]
        record["minutes_band"] = minutes_band(r.conditional_minutes)
        out.append(record)
    return out


def run_evidence(
    data_root: Path,
    output: Path,
    *,
    forecasts_csv: Path | None = None,
    bootstrap_draws: int = BOOTSTRAP_DRAWS,
) -> dict[str, Any]:
    if output.exists():
        raise FileExistsError(f"refusing to overwrite evidence: {output}")
    if forecasts_csv is not None and forecasts_csv.exists():
        raise FileExistsError(f"refusing to overwrite forecasts: {forecasts_csv}")
    if forecasts_csv is not None and forecasts_csv.resolve() == output.resolve():
        raise ValueError("evidence and forecast outputs must differ")
    started = time.perf_counter()
    built = build_forecasts_sparse(data_root)
    rows = built.forecasts
    results = score_sets_sparse(rows, draws=bootstrap_draws)
    evidence: dict[str, Any] = {
        "version": VERSION,
        "evidence_label": EVIDENCE_LABEL,
        "evidence_class": (
            "retrospective development evidence on pinned artifacts; historical "
            "proxy pool labelled, not a verified roster; neutral_309 parent "
            f"trained through {NEUTRAL_PARENT_TRAIN_CUTOFF} (diagnostic-only on "
            "2021-22/2022-23); opponent live TOVs approximated from box TOV x "
            f"frozen tov_live_share {TOV_LIVE_SHARE} (pilot loader not joined)"
        ),
        "config": {
            "stats": list(STATS),
            "arms": list(ARMS),
            "samples": list(SAMPLES),
            "recent_games": RECENT_GAMES,
            "origin": "Eastern midnight on game_date; strictly earlier played dates only",
            "minutes": "frozen #39 project_minutes; conditional minutes from #309 pregame_roles",
            "pace": "#309 proxy pace48, identical across arms on a row",
            "bootstrap_draws": bootstrap_draws,
            "bootstrap_seed": BOOTSTRAP_SEED,
            "frozen_priors": {
                "tov_live_share": TOV_LIVE_SHARE,
                "tov_rate_prior": TOV_RATE_PRIOR,
                "fouls_drawn_prior": FOULS_DRAWN_PRIOR,
                "fga_per_possession_prior": FGA_PER_POSS_PRIOR,
            },
            "pseudo_counts": {
                "opponent_tov_per_poss": TOV_PSEUDO_POSS,
                "opponent_fga_per_poss": OPP_PSEUDO_POSS,
                "opponent_fouls_drawn_per_poss": FOULS_DRAWN_PSEUDO,
                "player_steals_per_live_tov": PLAYER_PSEUDO_LIVE_TOV,
                "player_blocks_per_opp_fga": PLAYER_PSEUDO_OPP_FGA,
                "player_pf_per_def_poss": PLAYER_PSEUDO_DEF_POSS,
            },
            "stl_denominator_deviation": (
                "lead wording 'STL per defensive possession x expected live TOVs' is "
                "dimensionally inconsistent; implemented BLK-parallel steals per "
                "opponent live-TOV faced x expected live TOVs faced, capped"
            ),
            "distributions": {
                "poisson": "baseline, variance=mean, #557 floor 1e-6 counted",
                "negbin2": (
                    "variance=mu+mu^2/r; r by method of moments from strictly-prior "
                    "last-10 window, clipped per frequency band, Poisson fallback "
                    f"when unstable; clips={NB_CLIP_BY_BAND}, min_window={NB_MIN_WINDOW}"
                ),
                "personal_fouls": "both pmfs censored at 6 (mass >=6 at 6); PF means capped at 6",
            },
            "frequency_bands": f"zero per36==0; sparse 0<per36<{FREQ_SPARSE_MAX_PER36}; regular >={FREQ_SPARSE_MAX_PER36}; unknown=no minutes",
            "minutes_bands": ["<10", "10-20", "20-30", "30+"],
            "tail_definitions": TAIL_DEFINITIONS,
            "foul_separation": (
                "pilot play-by-play (foul label + PLAYER1_ID actor) distinguishes "
                "committing player x foul type for pilot-covered games but is neither "
                "joined nor checked here; the features-v2 foul table drops the "
                "committing player (keeps foul_type, committing team, "
                "drawn_player_id); box PF remains the scored target (official "
                "personal-foul count; definition undocumented beyond the primitive "
                "source field); committed-type splits are out of scope for #560, "
                "not unavailable in principle"
            ),
            "off_ball_value": "outputs cannot establish off-ball defensive value",
        },
        "input_digests": built.digests,
        "coverage_by_season": built.coverage_by_season,
        "participant_accounting_ok": all(
            c["participant_accounting_ok"] for c in built.coverage_by_season.values()
        ),
        "per_stat_verdicts": per_stat_verdicts(results),
        "results": results,
        "runtime_seconds": round(time.perf_counter() - started, 1),
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(evidence, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if forecasts_csv is not None:
        records = _forecast_csv_rows(rows)
        forecasts_csv.parent.mkdir(parents=True, exist_ok=True)
        opener = gzip.open if forecasts_csv.suffix == ".gz" else open
        with opener(forecasts_csv, "wt", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(records[0].keys()))
            writer.writeheader()
            writer.writerows(records)
    return evidence


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True, help="evidence JSON (must not exist)")
    parser.add_argument(
        "--forecasts-csv", type=Path, help="pregame-only forecast CSV[.gz] (must not exist)"
    )
    parser.add_argument("--bootstrap-draws", type=int, default=BOOTSTRAP_DRAWS)
    args = parser.parse_args(argv)
    run_evidence(
        args.data_root.resolve(),
        args.output.resolve(),
        forecasts_csv=args.forecasts_csv.resolve() if args.forecasts_csv else None,
        bootstrap_draws=args.bootstrap_draws,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
