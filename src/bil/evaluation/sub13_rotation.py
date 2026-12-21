"""Availability-conditioned margin and prior residual corrections (#728).

The two-stage fit takes OOF residuals, never same-game realized minutes.
Only fully matured prior games enter the form features and correction head.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import replace
from itertools import groupby

import numpy as np
from numpy.typing import NDArray

from bil.evaluation.sub13_baseline import DEV, Forecast, require_keys
from bil.evaluation.sub13_workload import Panel
from bil.models import m12_direct_margin_v2 as v2
from bil.models.m12_direct_margin import minutes_weighted_netdiff
from bil.models.sub13_minutes import Arm

Game = v2.GameExampleV2
Vector = NDArray[np.float64]
RIDGE = 14.0**2
HALF_LIFE = 45.0


def substitute(
    pool: Sequence[Game], ratings: v2.RatingsSource, panel: Panel, arm: Arm
) -> list[Game]:
    """Change the projected slot sum, including its pace interaction. Keep warm history."""
    if {g.game_id for g in pool if g.season >= DEV[0]} != panel.keys():
        raise ValueError("availability panel must retain all development and evaluation games")
    result = []
    for g in pool:
        if g.season < DEV[0]:
            result.append(g)
            continue
        found = ratings.table_for(g.season, g.day)
        if not found:
            raise ValueError("missing origin")
        table, _ = found
        home, away = panel[g.game_id]
        net = {pid: r.net for pid, r in table.items()}
        replay, _ = minutes_weighted_netdiff(home.minutes["pure39"], away.minutes["pure39"], net)
        if not math.isclose(replay, g.netdiff_slots, abs_tol=1e-9):
            raise ValueError("pure39 mismatch")
        diff, cold = minutes_weighted_netdiff(home.minutes[arm], away.minutes[arm], net)
        result.append(replace(g, netdiff_slots=diff, cold_share=cold, minutes_source=arm))
    return result


def _recent(history: list[tuple[int, float]], day: int) -> float:
    """Signed margin surprises against the previous roster and opponent, shrunk by 15 games."""
    numerator = denominator = 0.0
    for known, error in reversed(history):
        age = day - known
        if age > 180:
            break
        if age > 0:
            weight = 2.0 ** (-age / HALF_LIFE)
            numerator += weight * error
            denominator += weight
    return numerator / (15.0 + denominator)


def design(
    original: Sequence[Game],
    updated: Sequence[Game],
    forecasts: Mapping[int, Forecast],
    panel: Panel,
) -> Vector:
    """Features at each team's origin. No fitted scale or centering across games."""
    require_keys(updated, forecasts)
    histories: dict[str, list[tuple[int, float]]] = defaultdict(list)
    features = []
    previous = -1
    for base, g in zip(original, updated, strict=True):
        day = g.day.toordinal()
        if g.day != base.day or g.game_id != base.game_id or day < previous:
            raise ValueError("game order mismatch")
        previous = day
        home_hist = histories[g.home_team]
        away_hist = histories[g.away_team]
        home_form = _recent(home_hist, day)
        away_form = _recent(away_hist, day)
        lost = largest = interaction = 0.0
        if g.season >= DEV[0]:
            home, away = panel[g.game_id]
            lost = (away.lost - home.lost) / 30
            largest = (away.largest - home.largest) / 30
            interaction = (home_form * home.lost - away_form * away.lost) / 60
        features.append(
            (
                g.netdiff_slots - base.netdiff_slots,
                lost,
                largest,
                home_form - away_form,
                interaction,
            )
        )
        residual = g.margin - forecasts[g.game_id].margin
        home_hist.append((g.known_ord, residual))
        away_hist.append((g.known_ord, -residual))
    return np.asarray(features, dtype=float)


def rotation(
    original: Sequence[Game],
    updated: Sequence[Game],
    forecasts: Mapping[int, Forecast],
    panel: Panel,
) -> dict[int, Forecast]:
    """Fit residual ridge weekly. One coefficient per point-scaled feature, shrunk to zero.

    Start in 2013 after one OOF warm season. Probability calibration is on the
    actual earlier-season OOF rotation predictions, with #686's 200-game floor.
    """
    x = design(original, updated, forecasts, panel)
    y = np.array([g.margin for g in updated])
    base = np.array([forecasts[g.game_id].margin for g in updated])
    known = np.array([g.known_ord for g in updated])
    years = np.array([g.season for g in updated])
    pred = base.copy()
    prob = np.array([forecasts[g.game_id].probability for g in updated])
    for (season, _), group in groupby(
        range(len(updated)), key=lambda i: (updated[i].season, updated[i].week_monday_ord)
    ):
        if season == 2012:
            continue
        idx = list(group)
        cutoff = updated[idx[0]].day.toordinal()
        train = (years >= 2013) & (years <= season) & (known < cutoff)
        if np.count_nonzero(train) < 30:
            continue
        past = x[train]
        beta = np.linalg.solve(
            past.T @ past + RIDGE * np.eye(x.shape[1]), past.T @ (y[train] - base[train])
        )
        pred[idx] += x[idx] @ beta
        calibration = (years < season) & (known < cutoff)
        if np.count_nonzero(calibration) < 200:
            prob[idx] = v2.win_prob_phi(pred[idx], v2.FALLBACK_SIGMA)
            continue
        # Constant scaling of both fit and evaluation does not change a Platt fit.
        alpha, slope = v2.fit_platt(pred[calibration], y[calibration] > 0, 14.0)
        if slope <= 0:
            raise ValueError("nonpositive calibration slope")
        prob[idx] = v2.platt_prob(pred[idx], 14.0, alpha, slope)
    return {g.game_id: Forecast(float(pred[i]), float(prob[i])) for i, g in enumerate(updated)}
