"""Prior-informed luck-adjusted RAPM: the LEBRON v2 reference ratings (#392; #317, spec §3.4–3.5).

**Design (S8, Documented).** One joint ridge on canonical possession rows (unit weight, so a
possession row is S8's stint row weighted by its possessions). Target 100·points; +1 columns
for the five offensive players, −1 for the five defenders, and an intercept, so a positive D
coefficient is good defense.

**Shrink to prior (S1/S3 Documented, residual form Inferred).** Fit the ridge on
y − (Σ_off O_prior − Σ_def D_prior), then add the #316 box prior back.

**v2 changes (#392, from #381 and #382; Experimental evidence on development folds).**

- **Penalty.** A fixed α, independent of the window's size (the Bayesian MAP form), replaces
  S8's α = λ·n/2 for every fit. S8's form grows with the window, so opening-week fits barely
  shrink and moved players by ±10–27 points per 100 (#381). ``fit_window(..., penalty=
  "scaled")`` keeps α = λ·Σw/2 for v1 comparisons, labeled as such.
- **Level.** A possession's level is a decayed mean of all earlier unadjusted points with
  half-life h days (``recent:h``), not the fit window's mean, which lags rising scoring.
- **Luck.** Variant A's offense target is ``shooter_modelrow`` (``lebron-luck-v4``): p̂ counts
  only the model-row attempts, removing a −1.0 per 100 team-dependent shift (#382). Variant
  ``A_v1`` is v1's A (box-log p̂).

α and h are selected jointly per configuration on development folds (``select``): cutoffs on
days 0, 1, 3, 7 and 14 of each season, then every 14 days, each scoring the regular-season
possessions up to the next cutoff, so every development possession is scored once. Selection
uses #381's selection seasons; #381's test seasons (2020–23) are the gate's held-out folds. The
zero-prior α (ablation and agreement) is selected the same way with a zero prior. The 2026
half-life stays #317's 365 days (#381 found the surface flat). Nothing on or after 2023-07-01
is read by the selection.

**Luck variants (#314).** A: O from the offense-rule target and D from the defense-rule
(team) target, two fits. B offense rule on both sides, C shooter-padded, N unadjusted.

**Windows.** ``lebron-classic``: one season. ``lebron-2026``: rows up to 10 seasons (3,650 days)
old with weight 0.5^(age / half-life).

**Solver.** Exact ridge solves on a window's active columns: the intercept is eliminated by
weighted centering, and one Cholesky factor per α serves every target and prior (``Normal``).

**Scale.** Each side is centered to a mean of 0: descriptive ratings over the season's own
possessions, as-of ratings over the fit window's (decayed) on-court possessions; LEBRON = O + D.
−2.7 is S1's replacement level (Documented; not re-derived).

**Clocks.**
- Descriptive: season-long rows and the descriptive box prior (classic: that season; 2026:
  the 10-season window ending with the season, with each player's latest descriptive prior),
  fit with the selected fixed α.
- As-of: before each game date, rows strictly before the date and each player's latest #316
  as-of prior (else the latest earlier-season descriptive prior). One row per player-game from
  2005–06. Luck variants A and N are published, with the centered prior and the level.

No LEBRON value or EPM output is read or fit.

Usage:
    python -m bil.models.lebron.rapm --out data/processed/lebron-rapm-v3 \\
        --summary docs/research/lebron-rapm-v3.json
"""

from __future__ import annotations

import argparse
import json
import math
import time
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from hashlib import sha256
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
import scipy.linalg  # type: ignore[import-untyped]
from numpy.typing import NDArray

from bil.models.lebron import roles
from bil.models.lebron.luck import _quote, _sha256, _verified_tables, _verify, season_sources
from bil.models.rapm.multiseason import Design, build_matrix, paired_delta, verdict

FloatArray = NDArray[np.float64]
IntArray = NDArray[np.int64]
BoolArray = NDArray[np.bool_]

CONTRACT = "lebron-rapm-issue-392-v3"
LUCK_BUILD = Path("data/processed/lebron-luck-v4")
LUCK_MANIFEST_SHA256 = "82a04180b8eed575c18aa0653b048ad5bc5628a2c982e084aba68a8926f9f347"
BOX_BUILD = Path("data/processed/lebron-box-prior-v3")
BOX_MANIFEST_SHA256 = "4977940dcdb150739cdfea03f75be621fb08d3d485ca4c3fab666c83b37a4225"
CONFIGS = ("classic", "2026")
WINDOW_OF = {"classic": "season", "2026": "decay"}
CONFIG_OF = {"season": "classic", "decay": "2026"}
# Target columns: (name, season-clock luck column, as-of luck column).
TARGETS = {
    "shooter": ("adj_shooter_season", "adj_shooter_asof"),
    "team": ("adj_team_season", "adj_team_asof"),
    "padded": ("adj_shooter_padded_season", "adj_shooter_padded_asof"),
    "modelrow": ("adj_shooter_modelrow_season", "adj_shooter_modelrow_asof"),
    "none": ("model_points", "model_points"),
}
# Luck variants: (offense target, defense target).
VARIANTS = {
    "A": ("modelrow", "team"),
    "B": ("modelrow", "modelrow"),
    "C": ("padded", "padded"),
    "N": ("none", "none"),
    "A_v1": ("shooter", "team"),  # v1's variant A (box-log p̂)
}
ASOF_VARIANTS = ("A", "N")
FIXED_ALPHAS = (30.0, 100.0, 300.0, 1000.0, 3000.0, 10000.0, 30000.0, 100000.0)
LEVELS = ("window", "recent:30", "recent:90", "recent:365")
HALF_LIFE = 365.0  # #317's selected 2026 half-life, kept (#381: the surface is flat)
FALLBACK_HALF_LIFE = 365.0  # the `window` level of an empty window
# v1 (#317 freeze, docs/research/lebron-freeze.json): α = λ·Σw/2, window level, variant A_v1.
V1_LAMBDA = {"classic": 0.1, "2026": 0.025}
V1_ZERO_LAMBDA = {"classic": 0.05, "2026": 0.01}
WINDOW_DAYS = 3650
DEV_END = date(2023, 7, 1)
EARLY_DAYS = (0, 1, 3, 7, 14)  # cutoffs this many days after the season's first game day
STEP_DAYS = 14
# #381's seasons (2011-12, 2013-14 and 2017-18 have no luck rows; 2004-05 no as-of priors).
SELECT = {
    "classic": (2005, 2006, 2007, 2008, 2009, 2010, 2012, 2014, 2015, 2016, 2018, 2019),
    "2026": (2014, 2015, 2016, 2018, 2019),
}
TEST = (2020, 2021, 2022)
REPLACEMENT = -2.7


# --- Rows -------------------------------------------------------------------------------------


@dataclass
class Rows:
    season: IntArray
    day: IntArray  # date ordinal
    y: dict[str, FloatArray]  # "<target>:<clock>" -> 100·points
    design: Design


@dataclass
class KeyedRows:
    rows: Rows
    game_id: NDArray[np.str_]
    seq: IntArray
    playoff: BoolArray


def load_rows(data_root: Path, digests: dict[str, str]) -> KeyedRows:
    """Every model row with its luck targets, game, possession sequence and season type."""
    luck = data_root.parent / LUCK_BUILD
    digests[str(LUCK_BUILD / "manifest.json")] = _verify(
        luck / "manifest.json", LUCK_MANIFEST_SHA256
    )
    receipts = {s["label"]: s for s in json.loads((luck / "manifest.json").read_bytes())["seasons"]}
    db = duckdb.connect()
    parts: list[dict[str, Any]] = []
    names = sorted({c for pair in TARGETS.values() for c in pair})
    for source in sorted(season_sources(), key=lambda s: s.year):
        tables = _verified_tables(source, data_root / "processed")
        path = luck / f"{source.label}.parquet"
        digests[str(LUCK_BUILD / path.name)] = _verify(
            path, receipts[source.label]["output_sha256"]
        )
        players = ", ".join(
            f"CAST(m.{side}_player_ids[{i}] AS BIGINT) AS {side[0]}{i}"
            for side in ("offense", "defense")
            for i in range(1, 6)
        )
        data = db.execute(
            f"""
            SELECT m.game_id, m.possession_seq, m.game_date, m.season_start_year,
              l.season_type, {players}, {", ".join(f"l.{c}" for c in names)}
            FROM read_parquet({_quote(str(tables["model_row"]))}) m
            JOIN read_parquet({_quote(str(path))}) l
              USING (game_id, stream_revision, possession_seq)
            ORDER BY m.game_date, m.game_id, m.possession_seq
            """
        ).fetchnumpy()
        model_rows = db.execute(
            f"SELECT count(*) FROM read_parquet({_quote(str(tables['model_row']))})"
        ).fetchone()
        if model_rows is None or model_rows[0] != len(data["game_id"]):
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
    return KeyedRows(
        rows=Rows(
            season=data["season_start_year"].astype(np.int64),
            day=day.astype(np.int64),
            y=y,
            design=build_matrix(offense, defense),
        ),
        game_id=data["game_id"].astype(str),
        seq=data["possession_seq"].astype(np.int64),
        playoff=data["season_type"].astype(str) == "playoffs",
    )


# --- Windows and level ------------------------------------------------------------------------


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


def window(
    rows: Rows, kind: str, cutoff: int, season: int, half_life: float = HALF_LIFE
) -> tuple[IntArray, FloatArray]:
    """The as-of fit window: ``season`` (classic) or ``decay`` (2026), rows before ``cutoff``."""
    if kind == "season":
        index = season_window(rows, season, cutoff)
        return index, np.ones(index.size)
    if kind == "decay":
        return decay(rows, cutoff, half_life)
    raise ValueError(f"unknown window {kind!r}")


def level(rows: Rows, kind: str, index: IntArray, weights: FloatArray, cutoff: int) -> float:
    """The possession level. ``window``: v1's (the fit window's weighted mean of unadjusted
    points; a decayed 365-day mean when the window is empty). ``recent:h``: a decayed mean of
    all earlier rows with half-life h days, across seasons."""
    if kind == "window" and index.size:
        return float(np.average(rows.y["none:asof"][index], weights=weights))
    h = FALLBACK_HALF_LIFE if kind == "window" else float(kind.split(":")[1])
    back, w = decay(rows, cutoff, h)
    return float(np.average(rows.y["none:asof"][back], weights=w)) if back.size else float("nan")


# --- Solver -----------------------------------------------------------------------------------


def penalty_alpha(penalty: str, sumw: float) -> float:
    """``fixed:<α>`` is α itself; ``scaled:<λ>`` is S8's α = λ·Σw/2 (v1)."""
    kind, value = penalty.split(":")
    if kind == "fixed":
        return float(value)
    if kind == "scaled":
        return float(value) * sumw / 2
    raise ValueError(f"unknown penalty {penalty!r}")


class Normal:
    """Weighted, intercept-centered normal equations of one window's active player columns,
    with one Cholesky factor per α shared by every response."""

    def __init__(self, rows: Rows, index: IntArray, weights: FloatArray) -> None:
        design = rows.design
        self.index, self.weights = index, weights
        self.size = design.size
        self.sumw = float(weights.sum())
        self.exposure = np.asarray(weights @ design.on_court[index], dtype=np.float64).ravel()
        self._factors: dict[float, Any] = {}
        if index.size == 0:
            self.cols = np.zeros(0, dtype=np.int64)
            return
        x = design.players[index]
        self.cols = np.flatnonzero(np.bincount(x.indices, minlength=x.shape[1]) > 0).astype(
            np.int64
        )
        xa = x[:, self.cols].tocsc()
        weighted = xa.multiply(weights[:, None]).tocsc()
        gram = np.asarray((xa.T @ weighted).toarray(), dtype=np.float64)
        s = np.asarray(xa.T @ weights, dtype=np.float64).ravel()
        gram -= np.outer(s, s) / self.sumw
        self.gram, self.xbar = gram, s / self.sumw
        self.matrix = xa.tocsr()

    def factor(self, alpha: float) -> Any:
        if alpha not in self._factors:
            eye = np.eye(len(self.cols))
            self._factors[alpha] = scipy.linalg.cho_factor(
                self.gram + alpha * eye, check_finite=False
            )
        return self._factors[alpha]

    def solve(
        self, responses: Mapping[str, FloatArray], alpha: float
    ) -> dict[str, tuple[FloatArray, float]]:
        """Player effects (2m, zero for inactive columns) and the intercept per response."""
        if not np.isfinite(alpha) or alpha <= 0:
            raise ValueError("α must be positive and finite")
        out: dict[str, tuple[FloatArray, float]] = {}
        if self.index.size == 0:
            return {k: (np.zeros(2 * self.size), float("nan")) for k in responses}
        names = list(responses)
        rhs, means = [], []
        for name in names:
            r = responses[name]
            mean = float(self.weights @ r) / self.sumw
            rhs.append(np.asarray(self.matrix.T @ (self.weights * (r - mean)), dtype=np.float64))
            means.append(mean)
        beta = scipy.linalg.cho_solve(self.factor(alpha), np.column_stack(rhs), check_finite=False)
        for j, name in enumerate(names):
            full = np.zeros(2 * self.size)
            full[self.cols] = beta[:, j]
            out[name] = (full, means[j] - float(self.xbar @ beta[:, j]))
        return out


@dataclass
class WindowFit:
    offense: FloatArray  # per design player, prior + residual effect (uncentered)
    defense: FloatArray
    off_weight: FloatArray  # (decayed) on-court possessions in the window
    def_weight: FloatArray
    intercept: float
    league_mean: float


def fit_targets(
    rows: Rows,
    normal: Normal,
    targets: Sequence[str],
    prior_off: FloatArray,
    prior_def: FloatArray,
    alpha: float,
) -> dict[str, WindowFit]:
    """Prior-informed ridge fits of several ``targets`` (``<name>:<clock>``) on one window."""
    m = rows.design.size
    index, weights = normal.index, normal.weights
    if index.size == 0:
        zero = np.zeros(m)
        return {
            t: WindowFit(prior_off.copy(), prior_def.copy(), zero, zero, 0.0, float("nan"))
            for t in targets
        }
    prior = np.concatenate([prior_off, prior_def])
    offset = np.asarray(rows.design.players[index] @ prior, dtype=np.float64)
    responses = {t: rows.y[t][index] - offset for t in targets}
    out = {}
    for t, (effects, intercept) in normal.solve(responses, alpha).items():
        out[t] = WindowFit(
            prior_off + effects[:m],
            prior_def + effects[m:],
            normal.exposure[:m],
            normal.exposure[m:],
            intercept,
            float(np.average(rows.y[t][index], weights=weights)),
        )
    return out


def fit_window(
    rows: Rows,
    index: IntArray,
    weights: FloatArray,
    target: str,
    prior_off: FloatArray,
    prior_def: FloatArray,
    lam: float,
    *,
    penalty: str,
) -> WindowFit:
    """One prior-informed ridge fit. ``penalty="fixed"`` (v2) uses α = ``lam``;
    ``penalty="scaled"`` (S8, v1) uses α = λ·Σw/2."""
    if penalty not in ("fixed", "scaled"):
        raise ValueError(f"unknown penalty {penalty!r}")
    normal = Normal(rows, index, weights)
    alpha = penalty_alpha(f"{penalty}:{lam!r}", normal.sumw)
    return fit_targets(rows, normal, [target], prior_off, prior_def, alpha)[target]


def centered(values: FloatArray, weight: FloatArray) -> FloatArray:
    total = float(weight.sum())
    if total <= 0:
        return values
    return values - float((values * weight).sum() / total)


def predict_rows(
    rows: Rows, index: IntArray, offense: FloatArray, defense: FloatArray, level: float
) -> FloatArray:
    """Level + Σ offense − Σ defense for each row."""
    return np.asarray(level + rows.design.players[index] @ np.concatenate([offense, defense]))


# --- Priors -----------------------------------------------------------------------------------


def box_build(
    data_root: Path, build_path: Path, manifest_sha256: str | None, digests: dict[str, str]
) -> Path:
    """Verify a #316 box-prior build (manifest pin, when given, and its outputs)."""
    build = data_root.parent / build_path
    manifest = build / "manifest.json"
    digests[str(build_path / "manifest.json")] = (
        _verify(manifest, manifest_sha256) if manifest_sha256 else _sha256(manifest)
    )
    outputs = json.loads(manifest.read_bytes())["outputs_sha256"]
    for name in ("descriptive.parquet", "asof.parquet"):
        digests[str(build_path / name)] = _verify(build / name, outputs[name])
    return build


class BoxPriors:
    """#316 box priors for any column. As-of: the latest non-missing as-of row of the season
    dated on or before the cutoff (pre-game), else the latest non-missing earlier-season
    descriptive value, else 0 and unknown. Padding (iv) is missing (NaN) on a player's first
    game of a season, so it falls back to the earlier value."""

    def __init__(self, build: Path, design: Design, columns: Sequence[str]) -> None:
        cols = ", ".join(f'"{c}"' for c in columns)
        db = duckdb.connect()
        desc = db.execute(
            f"SELECT season_start_year, player_id, {cols} "
            f"FROM read_parquet({_quote(str(build / 'descriptive.parquet'))}) ORDER BY 1, 2"
        ).fetchnumpy()
        asof = db.execute(
            f"SELECT season_start_year, player_id, game_id, game_date, {cols} "
            f"FROM read_parquet({_quote(str(build / 'asof.parquet'))}) "
            "ORDER BY game_date, game_id, player_id"
        ).fetchnumpy()
        pos = {int(p): i for i, p in enumerate(design.player_ids)}
        self.size = design.size
        self.desc_season = desc["season_start_year"].astype(np.int64)
        self.desc_pos = np.array([pos.get(int(p), -1) for p in desc["player_id"]], dtype=np.int64)
        self.desc = {c: desc[c].astype(np.float64) for c in columns}
        self.season = asof["season_start_year"].astype(np.int64)
        epoch = date(1970, 1, 1).toordinal()
        self.day = asof["game_date"].astype("datetime64[D]").astype(np.int64) + epoch
        self.pos = np.array([pos.get(int(p), -1) for p in asof["player_id"]], dtype=np.int64)
        self.player_id = asof["player_id"].astype(np.int64)
        self.game_id = asof["game_id"].astype(str)
        self.values = {c: asof[c].astype(np.float64) for c in columns}
        self._base: dict[tuple[int, str], tuple[FloatArray, BoolArray]] = {}

    def descriptive(self, season: int, column: str) -> tuple[FloatArray, BoolArray]:
        """The season's own descriptive value (0 and unknown if missing)."""
        out, known = np.zeros(self.size), np.zeros(self.size, dtype=bool)
        values = self.desc[column]
        rows = np.flatnonzero(
            (self.desc_season == season) & (self.desc_pos >= 0) & np.isfinite(values)
        )
        out[self.desc_pos[rows]] = values[rows]
        known[self.desc_pos[rows]] = True
        return out, known

    def latest_descriptive(self, before: int, column: str) -> tuple[FloatArray, BoolArray]:
        """Each player's latest non-missing descriptive value from seasons before ``before``."""
        key = (before, column)
        if key not in self._base:
            out = np.zeros(self.size)
            known = np.zeros(self.size, dtype=bool)
            for s in sorted({int(v) for v in self.desc_season if v < before}):
                values, have = self.descriptive(s, column)
                out[have] = values[have]
                known |= have
            self._base[key] = (out, known)
        return self._base[key]

    def at(self, cutoff: int, season: int, column: str) -> tuple[FloatArray, BoolArray]:
        base, known = self.latest_descriptive(season, column)
        out, known = base.copy(), known.copy()
        values = self.values[column]
        rows = np.flatnonzero(
            (self.season == season) & (self.day <= cutoff) & (self.pos >= 0) & np.isfinite(values)
        )
        if rows.size:
            _, first = np.unique(self.pos[rows][::-1], return_index=True)
            last = rows[::-1][first]
            out[self.pos[last]] = values[last]
            known[self.pos[last]] = True
        return out, known


def prior_columns(config: str, variant: str = "ii", suffix: str = "") -> tuple[str, str]:
    return (f"{config}_{variant}_off{suffix}", f"{config}_{variant}_def{suffix}")


def asof_prior(
    priors: BoxPriors, config: str, cutoff: int, season: int
) -> tuple[FloatArray, FloatArray]:
    off_col, def_col = prior_columns(config)
    return priors.at(cutoff, season, off_col)[0], priors.at(cutoff, season, def_col)[0]


# --- Development folds ------------------------------------------------------------------------


def cutoffs(rows: Rows, season: int) -> list[int]:
    """Early-season cutoffs, then every two weeks, all before 2023-07-01."""
    days = rows.day[rows.season == season]
    if days.size == 0:
        return []
    first, last = int(days.min()), int(days.max())
    out = [first + k for k in EARLY_DAYS]
    nxt = first + EARLY_DAYS[-1] + STEP_DAYS
    while nxt <= last:
        out.append(nxt)
        nxt += STEP_DAYS
    end = DEV_END.toordinal()
    return [c for c in out if c <= last and c < end]


def holdouts(rows: Rows, playoff: BoolArray, season: int) -> list[tuple[int, IntArray]]:
    """Each cutoff with its regular-season rows up to the next cutoff: every regular-season
    development possession is scored exactly once."""
    cuts = cutoffs(rows, season)
    end = DEV_END.toordinal()
    out = []
    for i, c in enumerate(cuts):
        nxt = cuts[i + 1] if i + 1 < len(cuts) else end
        mask = (rows.season == season) & (rows.day >= c) & (rows.day < min(nxt, end)) & ~playoff
        hold = np.flatnonzero(mask).astype(np.int64)
        if hold.size:
            out.append((c, hold))
    return out


@dataclass(frozen=True)
class Spec:
    """A forecast arm: prior (``box`` or ``zero``), luck variant and penalty."""

    prior: str
    variant: str
    penalty: str  # "fixed:<α>" or "scaled:<λ>"

    @property
    def name(self) -> str:
        return f"{self.prior}/{self.variant}/{self.penalty}"


@dataclass
class Scored:
    """Held-out truth and level-free predictions per arm, plus each level, row-aligned."""

    y: list[FloatArray] = field(default_factory=list)
    game: list[NDArray[np.str_]] = field(default_factory=list)
    day: list[IntArray] = field(default_factory=list)  # days since the season's first game
    season: list[IntArray] = field(default_factory=list)
    base: dict[str, list[FloatArray]] = field(default_factory=dict)
    levels: dict[str, list[FloatArray]] = field(default_factory=dict)


class Preds(Mapping[str, FloatArray]):
    """``<arm>|<level>`` predictions, built on demand from bases and levels."""

    def __init__(self, base: dict[str, FloatArray], levels: dict[str, FloatArray]) -> None:
        self.base, self.levels = base, levels

    def __getitem__(self, key: str) -> FloatArray:
        arm, kind = key.split("|")
        return self.base[arm] + self.levels[kind]

    def __iter__(self) -> Iterator[str]:
        return (f"{a}|{k}" for a in self.base for k in self.levels)

    def __len__(self) -> int:
        return len(self.base) * len(self.levels)


@dataclass
class Folds:
    y: FloatArray
    game: IntArray  # game codes for clustering
    day: IntArray
    season: IntArray
    preds: Preds


def arrays(scored: Scored) -> Folds:
    return Folds(
        y=np.concatenate(scored.y),
        game=np.unique(np.concatenate(scored.game), return_inverse=True)[1].astype(np.int64),
        day=np.concatenate(scored.day),
        season=np.concatenate(scored.season),
        preds=Preds(
            {k: np.concatenate(v) for k, v in scored.base.items()},
            {k: np.concatenate(v) for k, v in scored.levels.items()},
        ),
    )


def forecast(
    keyed: KeyedRows,
    priors: BoxPriors,
    config: str,
    seasons: Sequence[int],
    specs: Sequence[Spec],
    levels: Sequence[str] = LEVELS,
    log: bool = True,
) -> Scored:
    """Predictions for every arm in ``specs`` on every held-out regular-season possession of
    ``seasons``, plus the centered box prior alone (``box_only``)."""
    rows = keyed.rows
    m = rows.design.size
    out = Scored()
    groups: dict[tuple[str, str], list[Spec]] = {}
    for spec in specs:
        groups.setdefault((spec.prior, spec.penalty), []).append(spec)
    zero = np.zeros(m)
    for season in seasons:
        started = time.perf_counter()
        first = int(rows.day[rows.season == season].min())
        for cutoff, hold in holdouts(rows, keyed.playoff, season):
            po, pd = asof_prior(priors, config, cutoff, season)
            index, weights = window(rows, WINDOW_OF[config], cutoff, season)
            normal = Normal(rows, index, weights)
            off_w, def_w = normal.exposure[:m], normal.exposure[m:]
            out.y.append(rows.y["none:asof"][hold])
            out.game.append(keyed.game_id[hold])
            out.day.append((rows.day[hold] - first).astype(np.int64))
            out.season.append(np.full(hold.size, season, dtype=np.int64))
            for kind in levels:
                value = level(rows, kind, index, weights, cutoff)
                out.levels.setdefault(kind, []).append(np.full(hold.size, value))
            box = (centered(po, off_w), centered(pd, def_w))
            out.base.setdefault("box_only", []).append(predict_rows(rows, hold, *box, 0.0))
            for (prior, penalty), group in groups.items():
                p_off, p_def = (po, pd) if prior == "box" else (zero, zero)
                targets = sorted({f"{t}:asof" for s in group for t in VARIANTS[s.variant]})
                fits = fit_targets(
                    rows, normal, targets, p_off, p_def, penalty_alpha(penalty, normal.sumw)
                )
                for spec in group:
                    ot, dt = VARIANTS[spec.variant]
                    o = centered(fits[f"{ot}:asof"].offense, off_w)
                    d = centered(fits[f"{dt}:asof"].defense, def_w)
                    out.base.setdefault(spec.name, []).append(predict_rows(rows, hold, o, d, 0.0))
        if log:
            print(f"{config} {season}: {time.perf_counter() - started:.0f}s", flush=True)
    return out


def compare(y: FloatArray, game: IntArray, a: FloatArray, b: FloatArray) -> dict[str, Any]:
    """Paired MSE difference a − b with a game-clustered 95% interval."""
    out = paired_delta(y, a, b, {"game": game})
    return {
        "delta": round(float(out["delta"]), 4),
        "ci95_game": [round(float(x), 4) for x in out["ci95_game"]],
        "verdict": verdict(out),
    }


def _mse(y: FloatArray, pred: FloatArray) -> float:
    return round(float(np.mean((y - pred) ** 2)), 4)


def select(keyed: KeyedRows, priors: BoxPriors, log: bool = True) -> dict[str, Any]:
    """Joint (α, level) selection per configuration on the selection seasons, the zero-prior α
    at that level, and the v1 → v2 gate on the development folds."""
    rows = keyed.rows
    if int(np.max(rows.day[rows.season == max(TEST)])) >= DEV_END.toordinal():
        raise RuntimeError("development seasons reach past the development cutoff")
    out: dict[str, Any] = {}
    for config in CONFIGS:
        v1_penalty = f"scaled:{V1_LAMBDA[config]:g}"
        fixed = [f"fixed:{a:g}" for a in FIXED_ALPHAS]
        specs = [
            *(Spec("box", v, p) for v in ("A", "A_v1") for p in (*fixed, v1_penalty)),
            *(Spec("zero", "A", p) for p in fixed),
        ]
        seasons = sorted({*SELECT[config], *TEST})
        f = arrays(forecast(keyed, priors, config, seasons, specs, log=log))
        sel = np.isin(f.season, SELECT[config])
        test = np.isin(f.season, TEST)
        early = f.day <= EARLY_DAYS[-1]
        grid = {
            f"{p}|{k}": _mse(f.y[sel], f.preds[f"box/A/{p}|{k}"][sel])
            for p in fixed
            for k in LEVELS
        }
        if not all(math.isfinite(v) for v in grid.values()):
            raise ValueError(f"{config}: a selection forecast has no level (no earlier rows)")
        best = min(grid, key=lambda k: grid[k])
        penalty, kind = best.split("|")
        zero_grid = {p: _mse(f.y[sel], f.preds[f"zero/A/{p}|{kind}"][sel]) for p in fixed}
        zero_penalty = min(zero_grid, key=lambda k: zero_grid[k])
        v2 = f.preds[f"box/A/{penalty}|{kind}"]
        v1 = f.preds[f"box/A_v1/{v1_penalty}|window"]
        others = {
            "fixed_alpha": f.preds[f"box/A/{v1_penalty}|{kind}"],
            "recent_level": f.preds[f"box/A/{penalty}|window"],
            "modelrow_phat": f.preds[f"box/A_v1/{penalty}|{kind}"],
        }
        subsets = {
            "development": np.ones(f.y.size, dtype=bool),
            "development_days_0_14": early,
            "test": test,
            "test_days_0_14": test & early,
        }
        gate = {
            name: compare(f.y[mask], f.game[mask], v2[mask], v1[mask])
            for name, mask in subsets.items()
        }
        components = {
            name: {
                subset: compare(f.y[mask], f.game[mask], v2[mask], other[mask])
                for subset, mask in subsets.items()
                if subset in ("development", "test")
            }
            for name, other in others.items()
        }
        out[config] = {
            "seasons": {"select": list(SELECT[config]), "test": list(TEST)},
            "possessions": {k: int(v.sum()) for k, v in subsets.items()},
            "alpha": float(penalty.split(":")[1]),
            "level": kind,
            "zero_prior_alpha": float(zero_penalty.split(":")[1]),
            "at_grid_edge": {
                "alpha": penalty in (fixed[0], fixed[-1]),
                "zero_prior_alpha": zero_penalty in (fixed[0], fixed[-1]),
            },
            "select_mse": grid,
            "select_zero_prior_mse": zero_grid,
            "mse": {
                subset: {
                    "v2": _mse(f.y[mask], v2[mask]),
                    "v1": _mse(f.y[mask], v1[mask]),
                    "box_only_recent": _mse(f.y[mask], f.preds[f"box_only|{kind}"][mask]),
                }
                for subset, mask in subsets.items()
            },
            "gate_v2_minus_v1": gate,
            "v2_minus_without": components,
        }
    required = [
        ("classic", "development"),
        ("classic", "development_days_0_14"),
        ("classic", "test"),
        ("classic", "test_days_0_14"),
        ("2026", "development"),
        ("2026", "test"),
    ]
    return {
        "configs": out,
        "gate": {
            "rule": "v2 minus v1 possession MSE, game-clustered 95% interval entirely below 0, "
            "for every listed (configuration, subset)",
            "required": [f"{c}:{s}" for c, s in required],
            "passed": all(out[c]["gate_v2_minus_v1"][s]["ci95_game"][1] < 0 for c, s in required),
        },
    }


def compare_priors(
    keyed: KeyedRows, base: BoxPriors, candidate: BoxPriors, log: bool = True
) -> dict[str, Any]:
    """#392's optional box-prior check on the development folds. Each prior gets its own
    (α, level) chosen on the selection seasons, as ``select`` does; the candidate is promoted
    only if it beats the base on every development fold (game-clustered interval below 0 for
    both configurations, overall and on the held-out test seasons) and is not worse in the
    first two weeks."""
    fixed = [f"fixed:{a:g}" for a in FIXED_ALPHAS]
    specs = [Spec("box", "A", p) for p in fixed]
    out: dict[str, Any] = {}
    passed = True
    for config in CONFIGS:
        seasons = sorted({*SELECT[config], *TEST})
        folds = {
            name: arrays(forecast(keyed, priors, config, seasons, specs, log=log))
            for name, priors in (("base", base), ("candidate", candidate))
        }
        f = folds["base"]
        if not (
            np.array_equal(f.y, folds["candidate"].y)
            and np.array_equal(f.day, folds["candidate"].day)
        ):
            raise ValueError("the two priors scored different possessions")
        sel = np.isin(f.season, SELECT[config])
        pick: dict[str, str] = {}
        for name, g in folds.items():
            grid = {
                f"box/A/{p}|{k}": _mse(g.y[sel], g.preds[f"box/A/{p}|{k}"][sel])
                for p in fixed
                for k in LEVELS
            }
            pick[name] = min(grid, key=lambda k: grid[k])
        a = folds["candidate"].preds[pick["candidate"]]
        b = f.preds[pick["base"]]
        early = f.day <= EARLY_DAYS[-1]
        test = np.isin(f.season, TEST)
        subsets = {
            "development": np.ones(f.y.size, dtype=bool),
            "development_days_0_14": early,
            "test": test,
        }
        contrasts = {k: compare(f.y[m], f.game[m], a[m], b[m]) for k, m in subsets.items()}
        ok = (
            contrasts["development"]["ci95_game"][1] < 0
            and contrasts["test"]["ci95_game"][1] < 0
            and contrasts["development_days_0_14"]["ci95_game"][0] <= 0
        )
        passed &= ok
        out[config] = {"picks": pick, "candidate_minus_base": contrasts, "beats_base": ok}
    return {"configs": out, "promote": passed}


# --- Outputs ----------------------------------------------------------------------------------


def _end_ordinal(rows: Rows, season: int) -> int:
    return int(rows.day[rows.season == season].max()) + 1


def descriptive(
    rows: Rows, priors: BoxPriors, alphas: Mapping[str, float], half_life: float = HALF_LIFE
) -> dict[str, list[Any]]:
    """Season-long ratings for every variant, with the selected fixed α."""
    design = rows.design
    m = design.size
    out: dict[str, list[Any]] = {k: [] for k in ("season_start_year", "player_id")}
    ids = np.asarray(design.player_ids, dtype=np.int64)
    targets = [f"{t}:season" for t in TARGETS]
    for season in sorted({int(s) for s in rows.season}):
        fits: dict[str, Any] = {}
        own = season_window(rows, season)
        counts = np.asarray(design.on_court[own].sum(axis=0), dtype=np.float64).ravel()
        w_off, w_def = counts[:m], counts[m:]
        for config in CONFIGS:
            off_col, def_col = prior_columns(config)
            if config == "classic":
                index, weights = own, np.ones(own.size)
                po, pd = (
                    priors.descriptive(season, off_col)[0],
                    priors.descriptive(season, def_col)[0],
                )
            else:
                index, weights = decay(rows, _end_ordinal(rows, season), half_life)
                po = priors.latest_descriptive(season + 1, off_col)[0]
                pd = priors.latest_descriptive(season + 1, def_col)[0]
            normal = Normal(rows, index, weights)
            cache = fit_targets(rows, normal, targets, po, pd, alphas[config])
            for var, (ot, dt) in VARIANTS.items():
                # Spec §3.5: mean 0 per side over the season's own possessions.
                o = centered(cache[f"{ot}:season"].offense, w_off)
                d = centered(cache[f"{dt}:season"].defense, w_def)
                fits[f"{config}_{var}"] = (o, d)
            fits[f"{config}_prior"] = (po, pd)
        played = (w_off + w_def) > 0
        out["season_start_year"].extend([season] * int(played.sum()))
        out["player_id"].extend(ids[played].tolist())
        out.setdefault("poss_off", []).extend(w_off[played].tolist())
        out.setdefault("poss_def", []).extend(w_def[played].tolist())
        for name, (o, d) in fits.items():
            out.setdefault(f"{name}_off", []).extend(o[played].tolist())
            out.setdefault(f"{name}_def", []).extend(d[played].tolist())
            out.setdefault(f"{name}_total", []).extend((o + d)[played].tolist())
    return out


def asof_ratings(
    rows: Rows,
    priors: BoxPriors,
    config: str,
    cutoff: int,
    season: int,
    alpha: float,
    level_kind: str,
    variants: Sequence[str] = ASOF_VARIANTS,
    normal: Normal | None = None,
) -> dict[str, Any]:
    """A configuration's as-of ratings at ``cutoff`` (rows strictly before it): per variant,
    centered (offense, defense), plus the prior (raw and centered), exposure and level."""
    m = rows.design.size
    po, pd = asof_prior(priors, config, cutoff, season)
    if normal is None:
        index, weights = window(rows, WINDOW_OF[config], cutoff, season)
        normal = Normal(rows, index, weights)
    off_w, def_w = normal.exposure[:m], normal.exposure[m:]
    targets = sorted({f"{t}:asof" for v in variants for t in VARIANTS[v]})
    fits = fit_targets(rows, normal, targets, po, pd, alpha)
    out: dict[str, Any] = {
        "prior": (po, pd),
        "prior_centered": (centered(po, off_w), centered(pd, def_w)),
        "exposure": off_w + def_w,
        "level": level(rows, level_kind, normal.index, normal.weights, cutoff),
    }
    for v in variants:
        ot, dt = VARIANTS[v]
        out[v] = (
            centered(fits[f"{ot}:asof"].offense, off_w),
            centered(fits[f"{dt}:asof"].defense, def_w),
        )
    return out


def asof_season(
    rows: Rows,
    priors: BoxPriors,
    season: int,
    alphas: Mapping[str, float],
    levels: Mapping[str, str],
) -> dict[str, list[Any]]:
    """One row per player-game: ratings fit on rows strictly before the game date."""
    games = np.flatnonzero(priors.season == season)
    gday, gpos = priors.day[games], priors.pos[games]
    # Box-score players with no model rows (no on-court possession) have no rating.
    keep = gpos >= 0
    games, gday, gpos = games[keep], gday[keep], gpos[keep]
    out: dict[str, list[Any]] = {}
    for cutoff in np.unique(gday).tolist():
        today = games[gday == cutoff]
        out.setdefault("season_start_year", []).extend([season] * today.size)
        out.setdefault("player_id", []).extend(priors.player_id[today].tolist())
        out.setdefault("game_id", []).extend(priors.game_id[today].tolist())
        out.setdefault("game_date", []).extend([date.fromordinal(cutoff)] * today.size)
        here = gpos[gday == cutoff]
        for config in CONFIGS:
            r = asof_ratings(rows, priors, config, cutoff, season, alphas[config], levels[config])
            for name, (o, d) in (("prior", r["prior"]), ("prior_centered", r["prior_centered"])):
                out.setdefault(f"{config}_{name}_off", []).extend(o[here].tolist())
                out.setdefault(f"{config}_{name}_def", []).extend(d[here].tolist())
            for var in ASOF_VARIANTS:
                o, d = r[var]
                out.setdefault(f"{config}_{var}_off", []).extend(o[here].tolist())
                out.setdefault(f"{config}_{var}_def", []).extend(d[here].tolist())
                out.setdefault(f"{config}_{var}_total", []).extend((o + d)[here].tolist())
            out.setdefault(f"{config}_window_poss", []).extend(r["exposure"][here].tolist())
            out.setdefault(f"{config}_level", []).extend([r["level"]] * today.size)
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


def load_priors(
    data_root: Path, design: Design, digests: dict[str, str], columns: Sequence[str] | None = None
) -> BoxPriors:
    build = box_build(data_root, BOX_BUILD, BOX_MANIFEST_SHA256, digests)
    cols = columns or [c for config in CONFIGS for c in prior_columns(config)]
    return BoxPriors(build, design, cols)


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
    keyed = load_rows(data_root, digests)
    rows = keyed.rows
    priors = load_priors(data_root, rows.design, digests)
    seasons = sorted({int(s) for s in rows.season})
    selection_path = staging / "selection.json"
    if selection_path.exists():
        selection = json.loads(selection_path.read_text())
    else:
        started = time.perf_counter()
        selection = select(keyed, priors)
        selection["runtime_seconds"] = round(time.perf_counter() - started, 1)
        scratch_json = selection_path.with_suffix(".tmp")
        scratch_json.write_text(json.dumps(selection, indent=2, sort_keys=True) + "\n")
        scratch_json.rename(selection_path)
    alphas = {c: float(selection["configs"][c]["alpha"]) for c in CONFIGS}
    levels = {c: str(selection["configs"][c]["level"]) for c in CONFIGS}
    db = duckdb.connect()
    desc_path = staging / "descriptive.parquet"
    if not desc_path.exists():
        scratch = desc_path.with_suffix(".tmp")
        roles._write_parquet(
            db,
            _arrays(descriptive(rows, priors, alphas)),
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
            started = time.perf_counter()
            cols = asof_season(rows, priors, season, alphas, levels)
            scratch = path.with_suffix(".tmp")
            roles._write_parquet(
                db,
                _arrays(cols),
                scratch,
                "season_start_year, player_id, game_date, game_id",
                staging,
            )
            scratch.rename(path)
            print(f"as-of {season}: {time.perf_counter() - started:.0f}s", flush=True)
        asof_paths.append(path)
    manifest = {
        "contract": CONTRACT,
        "code_sha256": code,
        "constants": {
            "fixed_alphas_grid": list(FIXED_ALPHAS),
            "levels_grid": list(LEVELS),
            "half_life": HALF_LIFE,
            "fallback_half_life": FALLBACK_HALF_LIFE,
            "v1_lambda": V1_LAMBDA,
            "window_days": WINDOW_DAYS,
            "dev_end": DEV_END.isoformat(),
            "early_days": list(EARLY_DAYS),
            "step_days": STEP_DAYS,
            "select_seasons": {k: list(v) for k, v in SELECT.items()},
            "test_seasons": list(TEST),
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
                  corr("{config}_A_total", "{config}_A_v1_total"),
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
                "r_A_A_v1": _round(row[5], 4),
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
    parser.add_argument("--out", type=Path)
    parser.add_argument("--summary", type=Path)
    parser.add_argument("--summary-only", action="store_true")
    parser.add_argument(
        "--compare-prior",
        nargs=2,
        metavar=("BUILD", "MANIFEST_SHA256"),
        help="#392's box-prior check: a candidate build against the pinned prior; writes --summary",
    )
    args = parser.parse_args()
    if args.compare_prior:
        if args.summary is None:
            parser.error("--compare-prior needs --summary")
        digests: dict[str, str] = {}
        keyed = load_rows(args.data_root, digests)
        base = load_priors(args.data_root, keyed.rows.design, digests)
        build, sha = Path(args.compare_prior[0]), args.compare_prior[1]
        cols = [c for config in CONFIGS for c in prior_columns(config)]
        candidate = BoxPriors(
            box_build(args.data_root, build, sha, digests), keyed.rows.design, cols
        )
        started = time.perf_counter()
        result = compare_priors(keyed, base, candidate)
        result["inputs_sha256"] = dict(sorted(digests.items()))
        result["runtime_seconds"] = round(time.perf_counter() - started, 1)
        args.summary.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
        return
    if args.out is None:
        parser.error("--out is required")
    if not args.summary_only:
        run(args.data_root, args.out)
    if args.summary:
        summary = summarize(args.out)
        args.summary.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
