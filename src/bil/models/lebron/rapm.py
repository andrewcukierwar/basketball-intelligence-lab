"""Prior-informed luck-adjusted RAPM: the LEBRON reference ratings (#317, spec §3.4–3.5, §4).

**Design (S8, Documented).** One joint ridge on canonical possession rows (unit weight, so a
possession row is S8's stint row weighted by its possessions). Target 100·points; +1 columns
for the five offensive players, −1 for the five defenders, and an intercept, so a positive D
coefficient is good defense. The penalty is α = λ·n/2 with n the (weighted) number of rows.
S8's stints average about seven possessions and the loss is possession-weighted, so equal
penalties need λ_stint·n_stints = λ_row·n_rows: a stint λ is about seven times a possession-row
λ (**Inferred** conversion). λ is selected on data anyway.

**Shrink to prior (S1/S3 Documented, residual form Inferred).** Fit the ridge on
y − (Σ_off O_prior − Σ_def D_prior), then add the #316 box prior back.

**Luck variants (#314).** A: O from the offense-rule (shooter) target and D from the
defense-rule (team) target, two fits. B shooter, C shooter-padded, N unadjusted: one fit each.

**Windows.** ``lebron-classic``: one season. ``lebron-2026``: rows up to 10 seasons (3,650 days)
old with weight 0.5^(age / half-life).

**Selection, before 2023-07-01 only.**
- Both use forward-chaining forecasts: fit on rows before each monthly cutoff with pre-game
  #316 as-of priors, and score the possessions in the next 30 days (whole dates, hence whole
  games, held out; nothing on or after 2023-07-01). Held-out games never inform the prior.
- λ per configuration and target, scored on that target's as-of points: classic on single
  seasons 2005–06 to 2022–23; 2026 on decay windows at a provisional 365-day half-life, with
  cutoffs in 2018–19 to 2022–23.
- Half-life (2026): unadjusted possessions after the same 2018–23 cutoffs, variant A ratings
  and the window's league mean, with the λ selected above.

**Scale.** Each side is centered to a mean of 0: descriptive ratings over the season's own
possessions, as-of ratings over the fit window's (decayed) on-court possessions; LEBRON = O + D. −2.7 is S1's replacement level (Documented; not re-derived).

**Clocks.**
- Descriptive: season-long rows and the descriptive box prior (classic: that season; 2026:
  the 10-season window ending with the season, with each player's latest descriptive prior).
- As-of: before each game date, rows strictly before the date and each player's latest #316
  as-of prior (else the latest earlier-season descriptive prior). One row per player-game from
  2005–06 (#315 and #316 as-of outputs start then). Luck variants A and N are published; the
  other arms can be rebuilt with ``fit_window`` for #318.

No LEBRON value or EPM output is read or fit.

Usage:
    python -m bil.models.lebron.rapm --out data/processed/lebron-rapm-v2 \\
        --summary docs/research/lebron-rapm-v1.json
"""

from __future__ import annotations

import argparse
import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from hashlib import sha256
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
from numpy.typing import NDArray

from bil.models.lebron import roles
from bil.models.lebron.luck import _quote, _sha256, _verified_tables, _verify, season_sources
from bil.models.rapm.multiseason import Design, build_matrix, fit_players

FloatArray = NDArray[np.float64]
IntArray = NDArray[np.int64]

CONTRACT = "lebron-rapm-issue-317-v1"
LUCK_BUILD = Path("data/processed/lebron-luck-v3")
LUCK_MANIFEST_SHA256 = "f2290c68c42b3586d0b74c04d2ab9620c0b0d779ac79e5af93600431212ad791"
BOX_BUILD = Path("data/processed/lebron-box-prior-v3")
BOX_MANIFEST_SHA256 = "4977940dcdb150739cdfea03f75be621fb08d3d485ca4c3fab666c83b37a4225"
CONFIGS = ("classic", "2026")
# Target columns: (name, season-clock luck column, as-of luck column).
TARGETS = {
    "shooter": ("adj_shooter_season", "adj_shooter_asof"),
    "team": ("adj_team_season", "adj_team_asof"),
    "padded": ("adj_shooter_padded_season", "adj_shooter_padded_asof"),
    "none": ("model_points", "model_points"),
}
# Luck variants: (offense target, defense target).
VARIANTS = {
    "A": ("shooter", "team"),
    "B": ("shooter", "shooter"),
    "C": ("padded", "padded"),
    "N": ("none", "none"),
}
ASOF_VARIANTS = ("A", "N")
LAMBDAS = (0.001, 0.0025, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5)
HALF_LIVES = (180.0, 365.0, 730.0, 1460.0)
PROVISIONAL_HALF_LIFE = 365.0
WINDOW_DAYS = 3650
DEV_END = date(2023, 7, 1)
FORECAST_DAYS = 30
HALF_LIFE_SEASONS = (2018, 2019, 2020, 2021, 2022)
REPLACEMENT = -2.7


# --- Rows -------------------------------------------------------------------------------------


@dataclass
class Rows:
    season: IntArray
    day: IntArray  # date ordinal
    y: dict[str, FloatArray]  # "<target>:<clock>" -> 100·points
    design: Design


def load_rows(data_root: Path, digests: dict[str, str]) -> Rows:
    luck = data_root.parent / LUCK_BUILD
    _verify(luck / "manifest.json", LUCK_MANIFEST_SHA256)
    receipts = {s["label"]: s for s in json.loads((luck / "manifest.json").read_bytes())["seasons"]}
    parts: list[dict[str, Any]] = []
    db = duckdb.connect()
    for source in sorted(season_sources(), key=lambda s: s.year):
        tables = _verified_tables(source, data_root / "processed")
        path = luck / f"{source.label}.parquet"
        digests[str(LUCK_BUILD / path.name)] = _verify(
            path, receipts[source.label]["output_sha256"]
        )
        targets = ", ".join(f"l.{c}" for c in sorted({c for p in TARGETS.values() for c in p}))
        data = db.execute(
            f"""
            SELECT m.game_id, m.game_date, m.season_start_year,
              {", ".join(f"CAST(m.offense_player_ids[{i}] AS BIGINT) AS o{i}" for i in range(1, 6))},
              {", ".join(f"CAST(m.defense_player_ids[{i}] AS BIGINT) AS d{i}" for i in range(1, 6))},
              {targets}
            FROM read_parquet({_quote(str(tables["model_row"]))}) m
            JOIN read_parquet({_quote(str(path))}) l
              USING (game_id, stream_revision, possession_seq)
            ORDER BY m.game_date, m.game_id, m.possession_seq
            """
        ).fetchnumpy()
        rows = len(data["game_id"])
        model_rows = db.execute(
            f"SELECT count(*) FROM read_parquet({_quote(str(tables['model_row']))})"
        ).fetchone()
        if model_rows is None or model_rows[0] != rows:
            raise ValueError(f"{source.label}: luck rows do not cover every model row")
        parts.append(data)
    data = {k: np.concatenate([p[k] for p in parts]) for k in parts[0]}
    order = np.lexsort((data["game_id"].astype(str), data["game_date"].astype("datetime64[D]")))
    data = {k: v[order] for k, v in data.items()}
    day = data["game_date"].astype("datetime64[D]").astype(np.int64) + date(1970, 1, 1).toordinal()
    offense = np.column_stack([data[f"o{i}"] for i in range(1, 6)]).astype(np.int64)
    defense = np.column_stack([data[f"d{i}"] for i in range(1, 6)]).astype(np.int64)
    y = {}
    for name, (season_col, asof_col) in TARGETS.items():
        y[f"{name}:season"] = 100.0 * data[season_col].astype(np.float64)
        y[f"{name}:asof"] = 100.0 * data[asof_col].astype(np.float64)
    return Rows(
        season=data["season_start_year"].astype(np.int64),
        day=day.astype(np.int64),
        y=y,
        design=build_matrix(offense, defense),
    )


# --- Fitting ----------------------------------------------------------------------------------


@dataclass
class WindowFit:
    offense: FloatArray  # per design player, prior + residual effect (uncentered)
    defense: FloatArray
    off_weight: FloatArray  # (decayed) on-court possessions in the window
    def_weight: FloatArray
    intercept: float
    league_mean: float


def fit_window(
    rows: Rows,
    index: IntArray,
    weights: FloatArray,
    target: str,
    prior_off: FloatArray,
    prior_def: FloatArray,
    lam: float,
    penalty: str = "scaled",
) -> WindowFit:
    """Prior-informed ridge on ``rows`` ``index``: residual fit, prior added back.

    ``penalty="scaled"`` (the reference, S8) uses α = λ·Σw/2. ``penalty="fixed"`` is #381's
    Experimental sample-size-independent form: α = ``lam`` itself."""
    design = rows.design
    m = design.size
    if index.size == 0:
        zero = np.zeros(m)
        return WindowFit(prior_off.copy(), prior_def.copy(), zero, zero, 0.0, float("nan"))
    prior = np.concatenate([prior_off, prior_def])
    offset = np.asarray(design.players[index] @ prior, dtype=np.float64)
    y = rows.y[target][index]
    if penalty == "scaled":
        alpha = lam * float(weights.sum()) / 2
    elif penalty == "fixed":
        alpha = lam
    else:
        raise ValueError(f"unknown penalty {penalty!r}")
    fit = fit_players(design, index, y - offset, weights, alpha, alpha)
    exposure = np.asarray(weights @ design.on_court[index], dtype=np.float64).ravel()
    return WindowFit(
        prior_off + fit.effects[:m],
        prior_def + fit.effects[m:],
        exposure[:m],
        exposure[m:],
        fit.intercept,
        float(np.average(y, weights=weights)),
    )


def centered(values: FloatArray, weight: FloatArray) -> FloatArray:
    total = float(weight.sum())
    if total <= 0:
        return values
    return values - float((values * weight).sum() / total)


def predict_rows(
    rows: Rows, index: IntArray, offense: FloatArray, defense: FloatArray, level: float
) -> FloatArray:
    """League level + Σ offense − Σ defense for each row."""
    return np.asarray(level + rows.design.players[index] @ np.concatenate([offense, defense]))


def decay(rows: Rows, cutoff: int, half_life: float | None) -> tuple[IntArray, FloatArray]:
    """Rows 1 to ``WINDOW_DAYS`` days before ``cutoff`` (an ordinal) and their decay weights."""
    lo = int(np.searchsorted(rows.day, cutoff - WINDOW_DAYS, "left"))
    hi = int(np.searchsorted(rows.day, cutoff, "left"))
    index = np.arange(lo, hi, dtype=np.int64)
    age = (cutoff - rows.day[index]).astype(np.float64)
    weights = np.ones(index.size) if half_life is None else 0.5 ** (age / half_life)
    return index, weights


def season_window(rows: Rows, season: int, cutoff: int | None = None) -> IntArray:
    mask = rows.season == season
    if cutoff is not None:
        mask &= rows.day < cutoff
    return np.flatnonzero(mask).astype(np.int64)


# --- Priors -----------------------------------------------------------------------------------


class PriorTable:
    """Box priors by player: descriptive per season, and as-of per player-game."""

    def __init__(
        self,
        data_root: Path,
        digests: dict[str, str],
        build_path: Path = BOX_BUILD,
        manifest_sha256: str = BOX_MANIFEST_SHA256,
        variant: str = "ii",
    ) -> None:
        """``build_path``, ``manifest_sha256`` and ``variant`` select another prior build or
        padding variant (#382 development comparison). Its columns are read under the primary
        variant's names (``<config>_ii_<side>``), so the rest of the code is unchanged."""
        build = data_root.parent / build_path
        _verify(build / "manifest.json", manifest_sha256)
        manifest = json.loads((build / "manifest.json").read_bytes())
        for name, digest in manifest["outputs_sha256"].items():
            digests[str(build_path / name)] = _verify(build / name, digest)
        cols = ", ".join(
            f'"{c}_{variant}_{s}" AS "{c}_ii_{s}"' for c in CONFIGS for s in ("off", "def")
        )
        db = duckdb.connect()
        self.desc = db.execute(
            f"SELECT season_start_year, player_id, {cols} "
            f"FROM read_parquet({_quote(str(build / 'descriptive.parquet'))}) ORDER BY 1, 2"
        ).fetchnumpy()
        self.asof = db.execute(
            f"SELECT season_start_year, player_id, game_id, game_date, {cols} "
            f"FROM read_parquet({_quote(str(build / 'asof.parquet'))}) "
            "ORDER BY game_date, game_id, player_id"
        ).fetchnumpy()
        for table in (self.desc, self.asof):
            for key in list(table):
                if key.endswith("_off") or key.endswith("_def"):
                    table[key] = np.nan_to_num(table[key].astype(np.float64))

    def descriptive(self, season: int, config: str) -> dict[int, tuple[float, float]]:
        mask = self.desc["season_start_year"] == season
        ids = self.desc["player_id"][mask]
        off = self.desc[f"{config}_ii_off"][mask]
        dfn = self.desc[f"{config}_ii_def"][mask]
        return {int(p): (float(o), float(d)) for p, o, d in zip(ids, off, dfn, strict=True)}

    def latest_descriptive(self, before: int, config: str) -> dict[int, tuple[float, float]]:
        """Each player's descriptive prior from his latest season before ``before``."""
        out: dict[int, tuple[float, float]] = {}
        for season in sorted({int(s) for s in self.desc["season_start_year"] if s < before}):
            out.update(self.descriptive(season, config))
        return out


def prior_vectors(
    design: Design, table: Mapping[int, tuple[float, float]]
) -> tuple[FloatArray, FloatArray]:
    off = np.array([table.get(int(p), (0.0, 0.0))[0] for p in design.player_ids])
    dfn = np.array([table.get(int(p), (0.0, 0.0))[1] for p in design.player_ids])
    return off, dfn


# --- Selection --------------------------------------------------------------------------------


def _end_ordinal(rows: Rows, season: int) -> int:
    return int(rows.day[rows.season == season].max()) + 1


def _monthly_cutoffs(rows: Rows, season: int) -> list[int]:
    days = np.unique(rows.day[rows.season == season])
    first, last = date.fromordinal(int(days[0])), date.fromordinal(int(days[-1]))
    out = []
    month = date(first.year, first.month, 1)
    while month <= last:
        month = (month.replace(day=28) + timedelta(days=4)).replace(day=1)
        if date.fromordinal(int(days[0])) + timedelta(days=14) < month < min(last, DEV_END):
            out.append(month.toordinal())
    return out


class AsofPriors:
    """Each player's box prior at a cutoff: his latest as-of row of the season dated on or
    before the cutoff (as-of rows are pre-game priors, so a game-day row may be used), else
    his descriptive prior from his latest earlier season, else 0."""

    def __init__(self, priors: PriorTable, design: Design, config: str) -> None:
        a = priors.asof
        epoch = date(1970, 1, 1).toordinal()
        self.season = a["season_start_year"].astype(np.int64)
        self.day = a["game_date"].astype("datetime64[D]").astype(np.int64) + epoch
        pos = {int(p): i for i, p in enumerate(design.player_ids)}
        self.pos = np.array([pos.get(int(p), -1) for p in a["player_id"]], dtype=np.int64)
        self.off = a[f"{config}_ii_off"]
        self.dfn = a[f"{config}_ii_def"]
        self.priors = priors
        self.design = design
        self.config = config
        self._base: dict[int, tuple[FloatArray, FloatArray]] = {}

    def base(self, season: int) -> tuple[FloatArray, FloatArray]:
        if season not in self._base:
            self._base[season] = prior_vectors(
                self.design, self.priors.latest_descriptive(season, self.config)
            )
        return self._base[season]

    def at(self, cutoff: int, season: int) -> tuple[FloatArray, FloatArray]:
        off, dfn = (v.copy() for v in self.base(season))
        rows = np.flatnonzero((self.season == season) & (self.day <= cutoff) & (self.pos >= 0))
        if rows.size:
            # Rows are in date order: keep each player's last one.
            _, first = np.unique(self.pos[rows][::-1], return_index=True)
            last = rows[::-1][first]
            off[self.pos[last]] = self.off[last]
            dfn[self.pos[last]] = self.dfn[last]
        return off, dfn


def forecast_sets(rows: Rows, seasons: Sequence[int]) -> list[tuple[int, int, IntArray]]:
    """(season, cutoff, held-out rows): the season's rows in the 30 days from each monthly
    cutoff, all before ``DEV_END``. Whole dates, hence whole games, are held out."""
    out = []
    end = DEV_END.toordinal()
    for season in seasons:
        for cutoff in _monthly_cutoffs(rows, season):
            hold = np.flatnonzero(
                (rows.season == season)
                & (rows.day >= cutoff)
                & (rows.day < min(cutoff + FORECAST_DAYS, end))
            ).astype(np.int64)
            if hold.size:
                out.append((season, cutoff, hold))
    return out


def select_lambda(
    rows: Rows, priors: PriorTable, config: str, seasons: Sequence[int]
) -> dict[str, Any]:
    """λ per target by forward-chaining forecasts: fit on rows before each monthly cutoff with
    pre-game as-of priors, score the target's as-of points over the next 30 days."""
    design = rows.design
    tracker = AsofPriors(priors, design, config)
    sse = {t: {lam: 0.0 for lam in LAMBDAS} for t in TARGETS}
    count = 0
    for season, cutoff, hold in forecast_sets(rows, seasons):
        po, pd = tracker.at(cutoff, season)
        if config == "classic":
            index = season_window(rows, season, cutoff)
            weights = np.ones(index.size)
        else:
            index, weights = decay(rows, cutoff, PROVISIONAL_HALF_LIFE)
        if index.size == 0:
            continue
        count += hold.size
        for target in TARGETS:
            key = f"{target}:asof"
            for lam in LAMBDAS:
                fit = fit_window(rows, index, weights, key, po, pd, lam)
                pred = predict_rows(rows, hold, fit.offense, fit.defense, fit.intercept)
                sse[target][lam] += float(((rows.y[key][hold] - pred) ** 2).sum())
    out: dict[str, Any] = {"possessions": count, "seasons": list(seasons)}
    for target, by_lam in sse.items():
        out[target] = {
            "mse": {f"{lam:g}": round(v / count, 3) for lam, v in by_lam.items()},
            "lambda": min(LAMBDAS, key=lambda lam: by_lam[lam]),
        }
    return out


def select_half_life(
    rows: Rows, priors: PriorTable, lambdas: Mapping[str, float]
) -> dict[str, Any]:
    """Forecast held-out possessions (model points) 30 days after monthly cutoffs."""
    design = rows.design
    asof = AsofPriors(priors, design, "2026")
    off_t, def_t = VARIANTS["A"]
    sse = {h: 0.0 for h in HALF_LIVES}
    prior_sse, count = 0.0, 0
    for season, cutoff, hold in forecast_sets(rows, HALF_LIFE_SEASONS):
        po, pd = asof.at(cutoff, season)
        truth = rows.y["none:asof"][hold]
        for h in HALF_LIVES:
            index, weights = decay(rows, cutoff, h)
            fo = fit_window(rows, index, weights, f"{off_t}:asof", po, pd, lambdas[off_t])
            fd = fit_window(rows, index, weights, f"{def_t}:asof", po, pd, lambdas[def_t])
            o, d = centered(fo.offense, fo.off_weight), centered(fd.defense, fd.def_weight)
            level = float(np.average(rows.y["none:asof"][index], weights=weights))
            sse[h] += float(((truth - predict_rows(rows, hold, o, d, level)) ** 2).sum())
        index, weights = decay(rows, cutoff, HALF_LIVES[0])
        level = float(np.average(rows.y["none:asof"][index], weights=weights))
        prior_sse += float(((truth - predict_rows(rows, hold, po, pd, level)) ** 2).sum())
        count += hold.size
    mse = {f"{h:g}": round(v / count, 4) for h, v in sse.items()}
    best = min(HALF_LIVES, key=lambda h: sse[h])
    return {
        "mse": mse,
        "prior_only_mse": round(prior_sse / count, 4),
        "possessions": count,
        "half_life_days": best,
    }


# --- Outputs ----------------------------------------------------------------------------------


def descriptive(
    rows: Rows,
    priors: PriorTable,
    lambdas: Mapping[str, Mapping[str, float]],
    half_life: float,
) -> dict[str, list[Any]]:
    design = rows.design
    out: dict[str, list[Any]] = {k: [] for k in ("season_start_year", "player_id")}
    ids = np.asarray(design.player_ids, dtype=np.int64)
    for season in sorted({int(s) for s in rows.season}):
        fits: dict[str, Any] = {}
        weight: dict[str, FloatArray] = {}
        for config in CONFIGS:
            if config == "classic":
                index = season_window(rows, season)
                weights = np.ones(index.size)
                table = priors.descriptive(season, config)
            else:
                index, weights = decay(rows, _end_ordinal(rows, season), half_life)
                table = priors.latest_descriptive(season, config)
                table.update(priors.descriptive(season, config))
            po, pd = prior_vectors(design, table)
            cache: dict[str, WindowFit] = {}
            for target in TARGETS:
                cache[target] = fit_window(
                    rows, index, weights, f"{target}:season", po, pd, lambdas[config][target]
                )
            own = season_window(rows, season)
            counts = np.asarray(design.on_court[own].sum(axis=0), dtype=np.float64).ravel()
            weight["off"], weight["def"] = counts[: design.size], counts[design.size :]
            for var, (ot, dt) in VARIANTS.items():
                # Spec §3.5: mean 0 per side over the season's own possessions.
                o = centered(cache[ot].offense, weight["off"])
                d = centered(cache[dt].defense, weight["def"])
                fits[f"{config}_{var}"] = (o, d)
            fits[f"{config}_prior"] = (po, pd)
        played = (weight["off"] + weight["def"]) > 0
        out["season_start_year"].extend([season] * int(played.sum()))
        out["player_id"].extend(ids[played].tolist())
        for side in ("off", "def"):
            out.setdefault(f"poss_{side}", []).extend(weight[side][played].tolist())
        for name, (o, d) in fits.items():
            out.setdefault(f"{name}_off", []).extend(o[played].tolist())
            out.setdefault(f"{name}_def", []).extend(d[played].tolist())
            out.setdefault(f"{name}_total", []).extend((o + d)[played].tolist())
    return out


def asof_season(
    rows: Rows,
    priors: PriorTable,
    season: int,
    lambdas: Mapping[str, Mapping[str, float]],
    half_life: float,
) -> dict[str, list[Any]]:
    """One row per player-game: ratings fit on rows strictly before the game date."""
    design = rows.design
    trackers = {config: AsofPriors(priors, design, config) for config in CONFIGS}
    a = priors.asof
    games = np.flatnonzero(a["season_start_year"] == season)
    gday = trackers["classic"].day[games]
    gpos = trackers["classic"].pos[games]
    # Box-score players with no model rows (no on-court possession) have no rating.
    keep = gpos >= 0
    games, gday, gpos = games[keep], gday[keep], gpos[keep]
    out: dict[str, list[Any]] = {}
    for cutoff in np.unique(gday).tolist():
        today = games[gday == cutoff]
        out.setdefault("season_start_year", []).extend([season] * today.size)
        out.setdefault("player_id", []).extend(a["player_id"][today].astype(np.int64).tolist())
        out.setdefault("game_id", []).extend(a["game_id"][today].astype(str).tolist())
        out.setdefault("game_date", []).extend([date.fromordinal(cutoff)] * today.size)
        here = gpos[gday == cutoff]
        for config in CONFIGS:
            po, pd = trackers[config].at(cutoff, season)
            if config == "classic":
                index = season_window(rows, season, cutoff)
                weights = np.ones(index.size)
            else:
                index, weights = decay(rows, cutoff, half_life)
            cache: dict[str, WindowFit] = {}
            for var in ASOF_VARIANTS:
                for target in VARIANTS[var]:
                    if target not in cache:
                        cache[target] = fit_window(
                            rows, index, weights, f"{target}:asof", po, pd, lambdas[config][target]
                        )
            out.setdefault(f"{config}_prior_off", []).extend(po[here].tolist())
            out.setdefault(f"{config}_prior_def", []).extend(pd[here].tolist())
            for var in ASOF_VARIANTS:
                ot, dt = VARIANTS[var]
                o = centered(cache[ot].offense, cache[ot].off_weight)[here]
                d = centered(cache[dt].defense, cache[dt].def_weight)[here]
                out.setdefault(f"{config}_{var}_off", []).extend(o.tolist())
                out.setdefault(f"{config}_{var}_def", []).extend(d.tolist())
                out.setdefault(f"{config}_{var}_total", []).extend((o + d).tolist())
            weight = cache["none"].off_weight + cache["none"].def_weight
            out.setdefault(f"{config}_window_poss", []).extend(weight[here].tolist())
            mean = cache["none"].league_mean
            out.setdefault(f"{config}_league_mean", []).extend([mean] * today.size)
    return out


def _arrays(cols: Mapping[str, list[Any]]) -> dict[str, NDArray[Any]]:
    out: dict[str, NDArray[Any]] = {}
    for name, values in cols.items():
        if name == "game_date":
            out[name] = np.asarray(values, dtype="datetime64[D]")
        elif name in ("season_start_year", "player_id"):
            out[name] = np.asarray(values, dtype=np.int64)
        elif name == "game_id":
            out[name] = np.asarray(values, dtype=str)
        else:
            out[name] = np.round(np.asarray(values, dtype=np.float64), 8)
    return out


def run(data_root: Path, out: Path) -> dict[str, Any]:
    staging = out.with_name(out.name + ".partial")
    if out.exists():
        raise FileExistsError(f"{out} exists; each build uses a new output directory")
    staging.mkdir(parents=True, exist_ok=True)  # an interrupted build resumes per season
    code = _sha256(Path(__file__))
    stamp = staging / "code_sha256"
    if stamp.exists() and stamp.read_text() != code:
        raise RuntimeError(f"{staging} was started by different code; remove it to rebuild")
    stamp.write_text(code)
    digests: dict[str, str] = {}
    rows = load_rows(data_root, digests)
    priors = PriorTable(data_root, digests)
    seasons = sorted({int(s) for s in rows.season})
    dev = [s for s in seasons if date(s + 1, 7, 1) <= DEV_END]
    selection_path = staging / "selection.json"
    if selection_path.exists():
        selection = json.loads(selection_path.read_text())
    else:
        # Classic: every development season with as-of priors (2004-05 has none).
        classic = select_lambda(rows, priors, "classic", dev[1:])
        modern = select_lambda(rows, priors, "2026", HALF_LIFE_SEASONS)
        lambdas = {
            "classic": {t: classic[t]["lambda"] for t in TARGETS},
            "2026": {t: modern[t]["lambda"] for t in TARGETS},
        }
        half = select_half_life(rows, priors, lambdas["2026"])
        selection = {
            "lambda_classic": classic,
            "lambda_2026": modern,
            "lambdas": lambdas,
            "half_life": half,
        }
        scratch_json = selection_path.with_suffix(".tmp")
        scratch_json.write_text(json.dumps(selection, indent=2, sort_keys=True) + "\n")
        scratch_json.rename(selection_path)
    lambdas = selection["lambdas"]
    half_life = float(selection["half_life"]["half_life_days"])
    db = duckdb.connect()
    desc_path = staging / "descriptive.parquet"
    if not desc_path.exists():
        scratch = desc_path.with_suffix(".tmp")
        roles._write_parquet(
            db,
            _arrays(descriptive(rows, priors, lambdas, half_life)),
            scratch,
            "season_start_year, player_id",
            staging,
        )
        scratch.rename(desc_path)
    asof_paths = []
    for season in seasons:
        if season == seasons[0]:
            continue
        path = staging / f"asof-{roles._label(season)}.parquet"
        if not path.exists():
            cols = asof_season(rows, priors, season, lambdas, half_life)
            scratch = path.with_suffix(".tmp")
            roles._write_parquet(
                db,
                _arrays(cols),
                scratch,
                "season_start_year, player_id, game_date, game_id",
                staging,
            )
            scratch.rename(path)
        asof_paths.append(path)
    manifest = {
        "contract": CONTRACT,
        "code_sha256": code,
        "constants": {
            "lambdas_grid": list(LAMBDAS),
            "half_lives_grid": list(HALF_LIVES),
            "provisional_half_life": PROVISIONAL_HALF_LIFE,
            "window_days": WINDOW_DAYS,
            "dev_end": DEV_END.isoformat(),
            "forecast_days": FORECAST_DAYS,
            "half_life_seasons": list(HALF_LIFE_SEASONS),
            "variants": {k: list(v) for k, v in VARIANTS.items()},
            "asof_variants": list(ASOF_VARIANTS),
            "replacement": REPLACEMENT,
        },
        "selection": selection,
        "inputs_sha256": dict(sorted(digests.items())),
        "outputs_sha256": {p.name: _sha256(p) for p in (desc_path, selection_path, *asof_paths)},
    }
    stamp.unlink()
    (staging / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    staging.rename(out)
    return manifest


# --- Summary ----------------------------------------------------------------------------------


def _round(value: Any, digits: int) -> float | None:
    if value is None or not math.isfinite(value):
        return None
    return round(float(value), digits)


def summarize(build: Path) -> dict[str, Any]:
    manifest_bytes = (build / "manifest.json").read_bytes()
    manifest = json.loads(manifest_bytes)
    for name, digest in manifest["outputs_sha256"].items():
        _verify(build / name, digest)
    db = duckdb.connect()
    desc = f"read_parquet({_quote(str(build / 'descriptive.parquet'))})"
    asof = f"read_parquet({_quote(str(build / 'asof-*.parquet'))})"
    seasons: dict[str, Any] = {}
    for (season,) in db.execute(
        f"SELECT DISTINCT season_start_year FROM {desc} ORDER BY 1"
    ).fetchall():
        entry: dict[str, Any] = {}
        for config in CONFIGS:
            row = db.execute(
                f"""
                SELECT count(*),
                  sqrt(sum(poss_off * "{config}_A_off"^2) / sum(poss_off)),
                  sqrt(sum(poss_def * "{config}_A_def"^2) / sum(poss_def)),
                  corr("{config}_A_total", "{config}_prior_total"),
                  corr("{config}_A_total", "{config}_N_total"),
                  corr("{config}_A_off", "{config}_B_off"),
                  avg(abs("{config}_A_total" - "{config}_prior_total"))
                FROM {desc} WHERE season_start_year = {season} AND poss_off + poss_def >= 2000
                """
            ).fetchone()
            assert row is not None
            entry[config] = {
                "qualified": row[0],
                "rms_off": _round(row[1], 3),
                "rms_def": _round(row[2], 3),
                "r_final_prior": _round(row[3], 4),
                "r_A_N": _round(row[4], 4),
                "r_A_B_off": _round(row[5], 4),
                "mean_abs_final_minus_prior": _round(row[6], 3),
            }
        r = db.execute(
            f'SELECT corr(classic_A_total, "2026_A_total") FROM {desc} '
            f"WHERE season_start_year = {season} AND poss_off + poss_def >= 2000"
        ).fetchone()
        entry["r_classic_2026"] = None if r is None else _round(r[0], 4)
        seasons[roles._label(season)] = entry
    count = db.execute(f"SELECT count(*), count(DISTINCT game_date) FROM {asof}").fetchone()
    last = db.execute(
        f"""
        WITH a AS (SELECT *, row_number() OVER (PARTITION BY season_start_year, player_id
          ORDER BY game_date DESC, game_id DESC) rk FROM {asof})
        SELECT corr(a.classic_A_total, d.classic_A_total), corr(a."2026_A_total", d."2026_A_total")
        FROM a JOIN {desc} d USING (season_start_year, player_id)
        WHERE rk = 1 AND d.poss_off + d.poss_def >= 2000
        """
    ).fetchone()
    faces = {}
    for pid, name in roles.FACE_VALIDITY.items():
        rows = db.execute(
            f'SELECT season_start_year, classic_A_off, classic_A_def, "2026_A_off", "2026_A_def" '
            f"FROM {desc} WHERE player_id = {pid} AND poss_off + poss_def >= 2000 ORDER BY 1"
        ).fetchall()
        faces[name] = [
            {
                "season": roles._label(r[0]),
                "classic_A": [round(r[1], 2), round(r[2], 2)],
                "2026_A": [round(r[3], 2), round(r[4], 2)],
            }
            for r in rows
        ]
    return {
        "contract": manifest["contract"],
        "build_manifest_sha256": sha256(manifest_bytes).hexdigest(),
        "constants": manifest["constants"],
        "selection": manifest["selection"],
        "seasons": seasons,
        "asof_rows": count[0] if count else 0,
        "asof_dates": count[1] if count else 0,
        "asof_last_vs_descriptive_r": None if last is None else [_round(v, 4) for v in last],
        "face_validity": faces,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, default=Path("data"))
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--summary", type=Path)
    parser.add_argument("--summary-only", action="store_true")
    args = parser.parse_args()
    if not args.summary_only:
        run(args.data_root, args.out)
    if args.summary:
        summary = summarize(args.out)
        args.summary.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
