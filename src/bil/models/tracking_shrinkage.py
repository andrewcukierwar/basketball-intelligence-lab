"""Compute registered matchup rates from available earlier opportunities."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date

import numpy as np
from numpy.typing import NDArray

from bil.models.spm import FloatArray
from bil.models.tracking_spm import TrackingGame

PSEUDO_EXPOSURE = np.array([500.0, 500.0, 50.0])
HALF_LIVES = np.array([730.0, 365.0, 365.0])


@dataclass(frozen=True)
class TrackingRates:
    raw: FloatArray
    shrunk: FloatArray
    exposure: FloatArray
    numerator: FloatArray
    observed_games: NDArray[np.int64]
    invalid_games: NDArray[np.int64]
    unlinked_games: NDArray[np.int64]
    league_rate: FloatArray


def estimate_tracking_rates(
    games: Iterable[TrackingGame],
    players: Sequence[int],
    cutoff: date,
    *,
    regular_only: bool = False,
    recency: bool = False,
) -> TrackingRates:
    """Pool strictly earlier valid counts and leave zero denominators unavailable.

    The league rate uses every linked player in the same clock and season-type window.
    Row rates and the league rate use the same three opportunity-specific weights.
    """
    earlier = [game for game in games if game.day < cutoff and not (regular_only and game.playoff)]
    counts = np.asarray([game.totals for game in earlier], dtype=np.float64).reshape(-1, 4)
    pp, tov, fga, fgm = counts.T
    unlinked = np.asarray([game.failure == "unlinked" for game in earlier], dtype=bool)
    permitted = np.asarray([game.failure is None for game in earlier], dtype=bool)
    valid = permitted & np.isfinite(counts).all(axis=1) & (counts >= 0).all(axis=1) & (fgm <= fga)
    data = np.column_stack((100 * tov, 100 * fga, fgm, pp, pp, fga))
    if recency:
        ages = np.asarray([(cutoff - game.day).days for game in earlier])
        weight = 0.5 ** (ages[:, None] / HALF_LIVES)
        data *= np.tile(weight, (1, 2))
    data = np.where(valid[:, None], data, 0.0)
    league = data.sum(axis=0).reshape(2, 3)

    ids, columns = np.unique([game.player for game in earlier], return_inverse=True)
    totals = np.zeros((ids.size, 6))
    np.add.at(totals, columns, data)
    counts_observed = np.bincount(columns, weights=valid, minlength=ids.size).astype(np.int64)
    counts_invalid = np.bincount(columns, weights=~valid & ~unlinked, minlength=ids.size).astype(
        np.int64
    )
    counts_unlinked = np.bincount(columns, weights=unlinked, minlength=ids.size).astype(np.int64)
    selected = np.searchsorted(ids, players)
    present = selected < ids.size
    present[present] = ids[selected[present]] == np.asarray(players)[present]
    obs_data = np.zeros((len(players), 6))
    obs_data[present] = totals[selected[present]]
    observed = np.zeros(len(players), dtype=np.int64)
    invalid = np.zeros(len(players), dtype=np.int64)
    bad_links = np.zeros(len(players), dtype=np.int64)
    observed[present], invalid[present] = (
        counts_observed[selected[present]],
        counts_invalid[selected[present]],
    )
    bad_links[present] = counts_unlinked[selected[present]]
    numerator, exposure = obs_data[:, :3], obs_data[:, 3:]
    prior = np.divide(league[0], league[1], out=np.full(3, np.nan), where=league[1] > 0)
    raw = np.divide(numerator, exposure, out=np.full_like(exposure, np.nan), where=exposure > 0)
    shrunk = np.divide(
        numerator + PSEUDO_EXPOSURE * prior,
        exposure + PSEUDO_EXPOSURE,
        out=np.full_like(exposure, np.nan),
        where=exposure > 0,
    )
    return TrackingRates(
        raw,
        shrunk,
        exposure,
        numerator / np.array([100, 100, 1]),
        observed,
        invalid,
        bad_links,
        prior,
    )
