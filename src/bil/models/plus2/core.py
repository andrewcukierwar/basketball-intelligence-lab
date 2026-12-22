"""Numerical core shared by the Plus v2 estimators: possessions, a decayed solver, ratings.

This is arithmetic only. Each family owns its prior, features, target, dynamics and grid.
Everything is day-strict: an origin on day ``t`` reads possessions dated before ``t``, and a
served rating comes from the latest origin on or before the served day. Offence and defence
are points per 100 with positive good on both sides.
"""

from __future__ import annotations

import bisect
import hashlib
import json
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

from bil.evaluation.m11_ratings import RatingSnapshot
from bil.evaluation.sub13_shotquality import PANEL_CACHE_MANIFEST_SHA256
from bil.models.sub13_v4 import _verify_sha256
from bil.models.sub13_xrapm import XRAPM_FIRST_SEASON

FloatArray = NDArray[np.float64]
IntArray = NDArray[np.int64]

# The xRAPM v10 possession panel: split-stint lineups, luck-adjusted target, v10 context.
FIRST_SEASON = XRAPM_FIRST_SEASON  # 2014-15
LAST_SEASON = 2025
TUNE_SEASONS = (2017, 2018, 2019, 2020)  # settings are chosen here, before development
NUISANCE_PENALTY = 10.0  # v10's context penalty; the intercept is left free


@dataclass(frozen=True)
class Possessions:
    day: IntArray
    season: IntArray
    playoff: NDArray[np.bool_]
    dense: FloatArray  # intercept, v10 context (8), playoff flag
    y: FloatArray  # points per 100
    y_luck: FloatArray  # v10's luck-adjusted points per 100
    leverage: FloatArray  # v10's blowout weight
    start: IntArray  # segment range of possession i is start[i]:start[i + 1]
    share: FloatArray  # segment share of its possession
    offense: IntArray  # segment x 5 column index into ``players``
    defense: IntArray
    players: IntArray  # column -> player_id

    def target(self, luck: float = 0.0) -> FloatArray:
        """``luck`` is the share of the actual-to-luck-adjusted gap removed."""
        return np.asarray(self.y + luck * (self.y_luck - self.y))


def leverage(context: FloatArray) -> FloatArray:
    """v10's weight: blowout margins count less, more sharply in the fourth quarter."""
    margin, fourth, overtime = np.abs(context[:, 1]), context[:, 4] > 0.5, context[:, 5] > 0.5
    out = np.where(fourth, 1.0 / (1.0 + (margin / 14.0) ** 2), 1.0 / (1.0 + (margin / 22.0) ** 2))
    return np.asarray(np.where(overtime, 1.0, out))


def load_possessions(panel: Path, first: int = FIRST_SEASON) -> Possessions:
    """The pin-verified ``panel-cache-v2`` seasons that xRAPM v10 reads."""
    manifest_path = panel / "manifest.json"
    _verify_sha256(manifest_path, PANEL_CACHE_MANIFEST_SHA256)
    seasons = json.loads(manifest_path.read_text(encoding="utf-8"))["seasons"]
    parts: dict[str, list[Any]] = {
        k: [] for k in ("day", "season", "playoff", "context", "y", "y_luck", "seg", "share",
                        "offense", "defense")
    }  # fmt: skip
    offset = 0
    for year in range(first, LAST_SEASON + 1):
        entry = seasons[str(year)]
        path = panel / str(entry["file"])
        _verify_sha256(path, str(entry["sha256"]))
        with np.load(path, allow_pickle=False) as z:
            n = z["y_pp100"].size
            parts["day"].append(z["known_ord"].astype(np.int64))
            parts["season"].append(np.full(n, year))
            parts["playoff"].append(~z["regular"].astype(bool))
            parts["context"].append(z["context"].astype(np.float64))
            parts["y"].append(z["y_pp100"].astype(np.float64))
            parts["y_luck"].append(z["y_luck_pp100"].astype(np.float64))
            parts["seg"].append(z["seg_possession"].astype(np.int64) + offset)
            parts["share"].append(z["seg_share"].astype(np.float64))
            parts["offense"].append(z["seg_offense"].astype(np.int64))
            parts["defense"].append(z["seg_defense"].astype(np.int64))
            offset += n
    joined = {k: np.concatenate(v) for k, v in parts.items()}
    order = np.argsort(joined["day"], kind="stable")
    rank = np.empty(order.size, dtype=np.int64)
    rank[order] = np.arange(order.size)
    segment_of = rank[joined["seg"]]
    by_possession = np.argsort(segment_of, kind="stable")
    start = np.searchsorted(segment_of[by_possession], np.arange(order.size + 1))
    lineups = np.r_[joined["offense"], joined["defense"]]
    players, index = np.unique(lineups, return_inverse=True)
    index = index.reshape(-1, 5)
    half = joined["offense"].shape[0]
    context = joined["context"][order]
    playoff = joined["playoff"][order]
    return Possessions(
        joined["day"][order],
        joined["season"][order],
        playoff,
        np.column_stack([np.ones(order.size), context, playoff.astype(np.float64)]),
        joined["y"][order],
        joined["y_luck"][order],
        leverage(context),
        start,
        joined["share"][by_possession],
        index[:half][by_possession],
        index[half:][by_possession],
        players.astype(np.int64),
    )


def season_slice(poss: Possessions, season: int) -> Possessions:
    at = np.flatnonzero(poss.season == season)
    if at.size == 0 or at[-1] - at[0] + 1 != at.size:
        raise ValueError(f"season {season} is not one contiguous block")
    lo, hi = int(at[0]), int(at[-1]) + 1
    a, b = int(poss.start[lo]), int(poss.start[hi])
    rows = {
        k: getattr(poss, k)[lo:hi]
        for k in ("day", "season", "playoff", "dense", "y", "y_luck", "leverage")
    }
    return Possessions(
        **rows,
        start=poss.start[lo : hi + 1] - a,
        share=poss.share[a:b],
        offense=poss.offense[a:b],
        defense=poss.defense[a:b],
        players=poss.players,
    )


def lineup_sum(
    poss: Possessions, lo: int, hi: int, offense: FloatArray, defense: FloatArray
) -> FloatArray:
    """Share-weighted offence minus defence values for possessions ``lo:hi``."""
    a, b = int(poss.start[lo]), int(poss.start[hi])
    owner = np.repeat(np.arange(hi - lo), np.diff(poss.start[lo : hi + 1]))
    value = offense[poss.offense[a:b]].sum(axis=1) - defense[poss.defense[a:b]].sum(axis=1)
    return np.bincount(owner, weights=value * poss.share[a:b], minlength=hi - lo)


def origins(poss: Possessions, cadence: str) -> list[tuple[int, int]]:
    """(season, day) refit origins: each game day, or the first one of each week or fortnight."""
    out: list[tuple[int, int]] = []
    seen: set[tuple[int, int]] = set()
    for season, day in sorted({*zip(poss.season.tolist(), poss.day.tolist(), strict=True)}):
        iso = date.fromordinal(day).isocalendar()
        key = {"daily": (season, day), "weekly": (season, iso[0] * 100 + iso[1])}.get(
            cadence, (season, (day - 1) // 14)
        )
        if key not in seen:
            seen.add(key)
            out.append((season, day))
    return out


class Accumulator:
    """Running X'WX and X'Wy with exponential day decay over possessions before an origin."""

    def __init__(
        self,
        poss: Possessions,
        targets: Mapping[str, FloatArray],
        half_life: float,
        playoff_weight: float = 1.0,
    ) -> None:
        self.poss, self.half_life = poss, half_life
        self.targets = dict(targets)
        self.players = poss.players.size
        self.width = 2 * self.players + poss.dense.shape[1]
        self.weight = poss.leverage * np.where(poss.playoff, playoff_weight, 1.0)
        self.gram = np.zeros((self.width, self.width))
        self.moment = {k: np.zeros(self.width) for k in targets}
        self.cursor = 0
        self.day: int | None = None

    def advance(self, day: int) -> None:
        """Absorb every possession dated before ``day``."""
        from scipy import sparse  # type: ignore[import-untyped]

        if self.day is not None:
            if day < self.day:
                raise ValueError("origins must move forward")
            factor = 0.5 ** ((day - self.day) / self.half_life)
            self.gram *= factor
            for value in self.moment.values():
                value *= factor
        self.day = day
        end = int(np.searchsorted(self.poss.day, day, side="left"))
        if end <= self.cursor:
            return
        lo, hi = self.cursor, end
        self.cursor = end
        poss, n = self.poss, hi - lo
        a, b = int(poss.start[lo]), int(poss.start[hi])
        owner = np.repeat(np.arange(n), np.diff(poss.start[lo : hi + 1]))
        columns = np.concatenate([poss.offense[a:b], poss.defense[a:b] + self.players], axis=1)
        share = poss.share[a:b][:, None]
        values = np.concatenate([np.repeat(share, 5, axis=1), -np.repeat(share, 5, axis=1)], axis=1)
        indicators = sparse.csr_matrix(
            (values.ravel(), (np.repeat(owner, 10), columns.ravel())),
            shape=(n, 2 * self.players),
        )
        design = sparse.hstack([indicators, sparse.csr_matrix(poss.dense[lo:hi])], format="csr")
        weight = self.weight[lo:hi] * 0.5 ** ((day - poss.day[lo:hi]) / self.half_life)
        product = (design.T @ sparse.diags(weight) @ design).tocoo()
        np.add.at(self.gram, (product.row, product.col), product.data)
        for name, y in self.targets.items():
            self.moment[name] += design.T @ (weight * y[lo:hi])

    @property
    def exposure(self) -> FloatArray:
        """Decayed offensive and defensive possessions per player column."""
        return np.asarray(np.diag(self.gram)[: 2 * self.players])

    def solve(
        self, target: str, prior: FloatArray, penalty: FloatArray
    ) -> tuple[FloatArray, FloatArray]:
        """Ridge toward ``prior`` (offence then defence); returns player and nuisance values."""
        from scipy.linalg import cho_factor, cho_solve  # type: ignore[import-untyped]

        active = np.flatnonzero(self.exposure > 0)
        nuisance = np.arange(2 * self.players, self.width)
        keep = np.r_[active, nuisance]
        gram = self.gram[np.ix_(keep, keep)]
        center = np.r_[prior[active], np.zeros(nuisance.size)]
        residual = self.moment[target][keep] - gram @ center
        ridge = np.r_[penalty[active], np.full(nuisance.size, 1e-3)]
        ridge[active.size + 1 :] = NUISANCE_PENALTY
        gram[np.diag_indices_from(gram)] += ridge
        step = center + cho_solve(cho_factor(gram), residual)
        theta = prior.copy()
        theta[active] = step[: active.size]
        return theta, step[active.size :]


class TableRatings:
    """``RatingAdapter`` over one rating table per refit origin."""

    def __init__(
        self,
        model_id: str,
        tables: Mapping[int, tuple[IntArray, FloatArray, FloatArray]],
        cold: tuple[float, float],
    ) -> None:
        self.model_id = model_id
        self.tables = dict(tables)
        self.days = sorted(self.tables)
        self.cold = cold
        digest = hashlib.sha256()
        for day in self.days:
            for array in self.tables[day]:
                digest.update(array.tobytes())
        self.config_hash = digest.hexdigest()

    def snapshot(self, season: int, day: date) -> RatingSnapshot:
        at = bisect.bisect_right(self.days, day.toordinal()) - 1
        if at < 0:
            raise ValueError(f"{self.model_id}: no origin on or before {day}")
        ids, offense, defense = self.tables[self.days[at]]
        return RatingSnapshot(
            self.model_id, self.config_hash, day, season, ids, offense, defense, cold=self.cold
        )


def possession_error(
    poss: Possessions,
    fits: Sequence[tuple[int, int, FloatArray, FloatArray]],
    seasons: Sequence[int] = TUNE_SEASONS,
) -> float:
    """Mean squared error of each origin's fit on the possessions until the next origin."""
    total = count = 0.0
    for i, (season, day, theta, nuisance) in enumerate(fits):
        if season not in seasons:
            continue
        stop = fits[i + 1][1] if i + 1 < len(fits) else day + 7
        lo, hi = np.searchsorted(poss.day, [day, min(stop, day + 14)], side="left")
        if hi <= lo:
            continue
        players = poss.players.size
        pred = poss.dense[lo:hi] @ nuisance + lineup_sum(
            poss, int(lo), int(hi), theta[:players], theta[players:]
        )
        weight = poss.leverage[lo:hi]
        total += float(np.sum(weight * (poss.y[lo:hi] - pred) ** 2))
        count += float(weight.sum())
    if not count:
        raise ValueError("no possessions to score")
    return total / count


def season_labels(
    poss: Possessions, penalty: float = 3000.0, target: FloatArray | None = None
) -> dict[int, tuple[FloatArray, FloatArray]]:
    """Zero-prior single-season RAPM and possessions, the training label for box priors."""
    out: dict[int, tuple[FloatArray, FloatArray]] = {}
    response = poss.y if target is None else target
    for season in sorted(set(poss.season.tolist())):
        at = np.flatnonzero(poss.season == season)
        part = season_slice(poss, season)
        acc = Accumulator(part, {"y": response[at]}, half_life=1e12)
        acc.advance(int(part.day[-1]) + 1)
        theta, _ = acc.solve("y", np.zeros(2 * acc.players), np.full(2 * acc.players, penalty))
        out[season] = (theta, acc.exposure.copy())
    return out


def box_ridge(
    x: FloatArray, y: FloatArray, weight: FloatArray, penalty: float
) -> tuple[FloatArray, float, FloatArray, FloatArray]:
    """Weighted ridge with an unpenalized intercept on standardized columns."""
    weight = weight / weight.mean()
    center = np.average(x, axis=0, weights=weight)
    scale = np.sqrt(np.average((x - center) ** 2, axis=0, weights=weight))
    scale[scale == 0] = 1.0
    z = (x - center) / scale
    level = float(np.average(y, weights=weight))
    gram = z.T @ (z * weight[:, None]) + penalty * np.eye(z.shape[1])
    coef = np.linalg.solve(gram, z.T @ (weight * (y - level)))
    return coef, level, center, scale


def ridge_predict(model: tuple[FloatArray, float, FloatArray, FloatArray], x: FloatArray) -> Any:
    coef, level, center, scale = model
    return ((x - center) / scale) @ coef + level


def iterate(acc: Accumulator, days: Sequence[tuple[int, int]]) -> Iterator[tuple[int, int]]:
    for season, day in days:
        acc.advance(day)
        yield season, day
