"""xPM time-decayed game-state ridge RAPM (#353, spec §3.3, §3.5, §3.9, §4).

For a cutoff *d* the fit minimizes

    sum_p w_p (y_p - a[cell(p)] - C_p g - X_p b)^2 + l_O |b_O|^2 + l_D |b_D|^2

over possessions before *d* aged 1 to 1,825 days. ``y_p`` is the luck-adjusted target of #352
(times 100), ``C_p`` the unpenalized pre-possession controls, ``a[cell]`` one unpenalized
intercept per (season, calendar month, regular/playoff) cell, and ``w_p = 0.5 ** (age_p / h)``.
The solver is #26/#28's two-penalty joint ridge (``bil.models.rapm.targets.fit_joint``); the cell
intercepts enter as dummy columns of its unpenalized block, with the chronologically last cell as
the reference. The fit does not separate sides, so there is one intercept per cell.

**Forecast intercept rule (Original).** Scoring a possession whose cell has no fitted intercept
(a cutoff inside a month with no earlier rows) uses the intercept of the latest fitted regular cell
at or before it in the same season, else the previous season's last fitted regular cell. A playoff
possession uses the latest fitted playoff cell of its season, else its season's last fitted regular
cell. The rule is fixed before any outcome is scored.

**Playoffs (spec §3.1).** Regular-season and playoff rows train the fit; playoff rows have their
own month cells.

Hyperparameters (h, lambda_O, lambda_D) are selected once, for the primary arm, on #26's eight
development origins (four regular-season blocks of 2021-22 and 2022-23) with rows before
2023-07-01 only. ``select_hyperparameters`` takes a development subset and refuses later rows.

Usage:
    python -m bil.models.xpm.rapm <data_root> <out> [--arms xpm,w2-0,...] [--selection PATH]
"""

from __future__ import annotations

import argparse
import json
import platform
import resource
import subprocess
import sys
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
from numpy.typing import NDArray

import bil.models.xpm.possessions as possessions
from bil.models.lebron.luck import BOX_PINS, _box_paths, _quote, _sha256, season_sources
from bil.models.rapm.multiseason import (
    PENALTY_GRID,
    SPLIT_FACTORS,
    Design,
    build_matrix,
    search_penalties,
)
from bil.models.rapm.targets import fit_joint

FloatArray = NDArray[np.float64]
IntArray = NDArray[np.int64]
BoolArray = NDArray[np.bool_]

CONTRACT = "xpm-rapm-issue-353-v1"
DEV_END = date(2023, 7, 1)
MAX_AGE_DAYS = 1825
HALF_LIVES = (90.0, 180.0, 365.0, 730.0)
DEV_SEASONS = (2021, 2022)
M60_DAYS = 60
EPOCH_ORDINAL = date(1970, 1, 1).toordinal()
PLAYOFF_CELL = 50  # cell = season * 100 + (50 if playoff) + months since October

FULL_CONTROLS = (*possessions.CONTEXT_COLUMN_NAMES, "garbage", "foul_state")
BASE_CONTROLS = (  # #223's home_score_time family (`ctx-base`)
    "offense_home",
    "margin_clipped",
    "period_2",
    "period_3",
    "period_4",
    "overtime",
    "end_of_period",
    "final_two_minutes",
)


@dataclass(frozen=True, slots=True)
class Arm:
    """One RAPM configuration: a target column and the control columns."""

    name: str
    target: str
    controls: tuple[str, ...]
    weight: str | None = None  # a per-row weight column (``gt-weight``)


ARMS: dict[str, Arm] = {
    "xpm": Arm("xpm", "y_w25", FULL_CONTROLS),
    "w2-0": Arm("w2-0", "y_w0", FULL_CONTROLS),
    "w2-50": Arm("w2-50", "y_w50", FULL_CONTROLS),
    "raw": Arm("raw", "y_raw", FULL_CONTROLS),
    "ctx-base": Arm("ctx-base", "y_w25", BASE_CONTROLS),
    "gt-weight": Arm(
        "gt-weight", "y_w25", tuple(c for c in FULL_CONTROLS if c != "garbage"), "gt_weight"
    ),
    "foul-wide": Arm(
        "foul-wide",
        "y_w25",
        tuple("foul_state_wide" if c == "foul_state" else c for c in FULL_CONTROLS),
    ),
}
TARGET_COLUMNS = ("y_raw", "y_w0", "y_w25", "y_w50")
EXTRA_COLUMNS = ("foul_state_wide", "gt_weight")


def cell_key(season: int, month: int, playoff: bool) -> int:
    """Chronologically sortable (season, calendar month, regular/playoff) cell."""
    index = (month - 4) % 12 if playoff else (month - 10) % 12
    return season * 100 + (PLAYOFF_CELL if playoff else 0) + index


def cell_keys(season: IntArray, month: IntArray, playoff: BoolArray) -> IntArray:
    """Playoff cells count months from April, so the 2019-20 bubble's October 2020 playoff cell
    sorts after its August and September cells; regular cells count from October."""
    index = np.where(playoff, (month - 4) % 12, (month - 10) % 12)
    return season * 100 + np.where(playoff, PLAYOFF_CELL, 0) + index


# --- Rows ------------------------------------------------------------------------------------


@dataclass(slots=True)
class XpmRows:
    """Possession rows of #352's build joined to their lineups, in chronological season order."""

    season: IntArray
    playoff: BoolArray
    day: IntArray  # date.toordinal()
    cell: IntArray
    y: dict[str, FloatArray]  # per 100 possessions: y_raw, y_w0, y_w25, y_w50
    controls: dict[str, FloatArray]
    offense: IntArray
    defense: IntArray

    def __len__(self) -> int:
        return int(self.day.size)

    def subset(self, mask: BoolArray) -> XpmRows:
        return XpmRows(
            self.season[mask],
            self.playoff[mask],
            self.day[mask],
            self.cell[mask],
            {k: v[mask] for k, v in self.y.items()},
            {k: v[mask] for k, v in self.controls.items()},
            self.offense[mask],
            self.defense[mask],
        )

    def before(self, cutoff: date) -> XpmRows:
        """Rows played strictly before ``cutoff`` (the development view when ``cutoff`` is 2023-07-01)."""
        return self.subset(self.day < cutoff.toordinal())


def make_design(rows: XpmRows) -> Design:
    return build_matrix(rows.offense, rows.defense)


def load_rows(
    data_root: Path,
    possessions_dir: Path,
    seasons: Sequence[int] | None = None,
    digests: dict[str, str] | None = None,
) -> XpmRows:
    """Read #352's per-season Parquet and attach each possession's ten players from the model rows."""
    processed = data_root / "processed"
    manifest = json.loads((possessions_dir / "manifest.json").read_bytes())
    listed = {r["season_start_year"]: r for r in manifest["seasons"]}
    columns = (*TARGET_COLUMNS, *FULL_CONTROLS, *EXTRA_COLUMNS)
    parts: list[dict[str, Any]] = []
    for source in season_sources():
        if seasons is not None and source.year not in seasons:
            continue
        if source.year not in listed:
            continue
        table = possessions_dir / listed[source.year]["output"]
        actual = _sha256(table)
        if actual != listed[source.year]["output_sha256"]:
            raise ValueError(f"{table} does not match its manifest digest")
        model_row = processed / source.label / source.row_set / "model_row.parquet"
        if digests is not None:
            digests[str(table)] = actual
            digests[str(model_row)] = _sha256(model_row)
        select = ", ".join(f"x.{c}::DOUBLE AS {c}" for c in columns)
        lineup = ", ".join(
            f"m.offense_player_ids[{i}]::BIGINT AS o{i}, m.defense_player_ids[{i}]::BIGINT AS d{i}"
            for i in range(1, 6)
        )
        sql = (
            f"SELECT x.season_start_year::BIGINT AS season, x.season_type = 'playoffs' AS playoff, "
            f"datediff('day', DATE '1970-01-01', x.game_date::DATE)::BIGINT AS day, "
            f"month(x.game_date)::BIGINT AS month, {select}, {lineup} "
            f"FROM read_parquet({_quote(str(table))}) x JOIN read_parquet({_quote(str(model_row))}) m "
            f"USING (game_id, stream_revision, game_revision, possession_seq) "
            f"WHERE len(m.offense_player_ids) = 5 AND len(m.defense_player_ids) = 5 "
            f"ORDER BY x.game_date, x.game_id, x.possession_seq"
        )
        data = duckdb.connect().execute(sql).fetchnumpy()
        if len(data["day"]) != listed[source.year]["rows"]:
            raise ValueError(f"{source.label}: lineup join changed the row count")
        parts.append(data)
    if not parts:
        raise ValueError("no seasons loaded")
    cat = {k: np.concatenate([np.asarray(p[k]) for p in parts]) for k in parts[0]}
    season = cat["season"].astype(np.int64)
    playoff = cat["playoff"].astype(bool)
    return XpmRows(
        season=season,
        playoff=playoff,
        day=cat["day"].astype(np.int64) + EPOCH_ORDINAL,
        cell=cell_keys(season, cat["month"].astype(np.int64), playoff),
        y={c: 100.0 * np.asarray(cat[c], dtype=np.float64) for c in TARGET_COLUMNS},
        controls={
            c: np.asarray(cat[c], dtype=np.float64) for c in (*FULL_CONTROLS, *EXTRA_COLUMNS)
        },
        offense=np.column_stack([cat[f"o{i}"] for i in range(1, 6)]).astype(np.int64),
        defense=np.column_stack([cat[f"d{i}"] for i in range(1, 6)]).astype(np.int64),
    )


# --- Fits ------------------------------------------------------------------------------------


@dataclass(slots=True)
class WindowFit:
    """One cutoff's fit. Effects are indexed by ``Design`` column: offense block, defense block."""

    cutoff: int
    arm: str
    controls: tuple[str, ...]
    gamma: FloatArray
    intercepts: dict[int, float]
    offense: FloatArray
    defense: FloatArray
    exposure: FloatArray  # unweighted possessions on court per player in the window
    rows: int
    weight_sum: float
    info: dict[str, float] = field(default_factory=dict)


def decay_weights(day: IntArray, cutoff: date, half_life: float | None) -> FloatArray:
    """0.5 ** (age / h) for rows aged 1 to ``MAX_AGE_DAYS`` days; 0 elsewhere. h None = uniform."""
    age = cutoff.toordinal() - day
    keep = (age >= 1) & (age <= MAX_AGE_DAYS)
    weights = np.zeros(day.shape, dtype=np.float64)
    weights[keep] = 1.0 if half_life is None else 0.5 ** (age[keep] / half_life)
    return weights


def fit_rows(
    rows: XpmRows,
    design: Design,
    index: IntArray,
    weights: FloatArray,
    arm: Arm,
    offense_ridge: float,
    defense_ridge: float,
    cutoff: date,
) -> WindowFit:
    """Fit the arm on ``rows[index]`` with per-row ``weights`` (positive)."""
    cells = np.unique(rows.cell[index])
    dummies = (rows.cell[index][:, None] == cells[None, :-1]).astype(np.float64)
    controls = np.column_stack([rows.controls[c][index] for c in arm.controls])
    if arm.weight is not None:
        weights = weights * rows.controls[arm.weight][index]
    fit, gamma = fit_joint(
        design,
        index,
        rows.y[arm.target][index],
        weights,
        np.column_stack([controls, dummies]),
        offense_ridge,
        defense_ridge,
    )
    k = len(arm.controls)
    base = fit.intercept
    intercepts = {int(cells[-1]): float(base)}
    for j, key in enumerate(cells[:-1]):
        intercepts[int(key)] = float(base + gamma[k + j])
    half = design.size
    return WindowFit(
        cutoff=cutoff.toordinal(),
        arm=arm.name,
        controls=arm.controls,
        gamma=gamma[:k].copy(),
        intercepts=intercepts,
        offense=fit.effects[:half].copy(),
        defense=fit.effects[half:].copy(),
        exposure=fit.exposure.copy(),
        rows=int(index.size),
        weight_sum=float(weights.sum()),
        info=dict(fit.info),
    )


def fit_cutoff(
    rows: XpmRows,
    design: Design,
    cutoff: date,
    arm: Arm,
    half_life: float | None,
    offense_ridge: float,
    defense_ridge: float,
    *,
    window: tuple[date, date] | None = None,
    regular_only: bool = False,
) -> WindowFit | None:
    """Fit on rows strictly before ``cutoff``. ``window`` = [start, end) restricts to that range."""
    weights = decay_weights(rows.day, cutoff, half_life)
    if window is not None:
        weights = np.where(
            (rows.day >= window[0].toordinal()) & (rows.day < window[1].toordinal()), 1.0, 0.0
        )
        weights = np.where(rows.day < cutoff.toordinal(), weights, 0.0)
    if regular_only:
        weights = np.where(rows.playoff, 0.0, weights)
    index = np.flatnonzero(weights > 0)
    if index.size == 0:
        return None
    return fit_rows(rows, design, index, weights[index], arm, offense_ridge, defense_ridge, cutoff)


def intercept_for(fit: WindowFit, season: int, month: int, playoff: bool) -> float:
    """The forecast-intercept rule (module docstring). Cells are fitted in the window or absent."""
    target = cell_key(season, month, playoff)
    if target in fit.intercepts:
        return fit.intercepts[target]
    regular = [k for k in fit.intercepts if k % 100 < PLAYOFF_CELL]
    if playoff:
        same = [
            k
            for k in fit.intercepts
            if k // 100 == season and k % 100 >= PLAYOFF_CELL and k <= target
        ]
        if same:
            return fit.intercepts[max(same)]
        pool = [k for k in regular if k // 100 == season] or [k for k in regular if k < target]
    else:
        pool = [k for k in regular if k <= target]
    return fit.intercepts[max(pool or list(fit.intercepts))]


def predict_rows(
    rows: XpmRows, design: Design, fit: WindowFit, index: IntArray, months: IntArray
) -> FloatArray:
    """Intercept + controls + lineup sum for ``rows[index]`` using ``fit`` (per 100 possessions)."""
    effects = np.concatenate([fit.offense, fit.defense])
    lineup = design.players[index] @ effects
    controls = np.column_stack([rows.controls[c][index] for c in fit.controls]) @ fit.gamma
    base = np.empty(index.size, dtype=np.float64)
    keys = rows.cell[index]
    for key in np.unique(keys):
        which = keys == key
        season, rest = divmod(int(key), 100)
        playoff = rest >= PLAYOFF_CELL
        month = int(months[which][0])
        base[which] = intercept_for(fit, season, month, playoff)
    return np.asarray(base + controls + lineup, dtype=np.float64)


def months_of(rows: XpmRows) -> IntArray:
    """Calendar month per row, recovered from the cell key."""
    rest = rows.cell % 100
    playoff = rest >= PLAYOFF_CELL
    rest = np.where(playoff, rest - PLAYOFF_CELL, rest)
    return np.asarray(np.where(playoff, (rest + 3) % 12 + 1, (rest + 9) % 12 + 1), dtype=np.int64)


# --- Selection (development origins only) ------------------------------------------------------


Block = tuple[int, date, date | None]


def dev_blocks(season: int) -> list[Block]:
    """#26's four regular-season blocks of one season: (season, cutoff, next cutoff). Scoring is
    restricted to that season's regular-season rows, as ``multiseason.season_blocks`` does."""
    cut = [date(season, 10, 1), date(season, 12, 1), date(season + 1, 2, 1), date(season + 1, 4, 1)]
    return [
        (season, cut[0], cut[1]),
        (season, cut[1], cut[2]),
        (season, cut[2], cut[3]),
        (season, cut[3], None),
    ]


@dataclass(slots=True)
class DevScorer:
    """Pooled possession MSE against unadjusted points over the eight development blocks."""

    rows: XpmRows
    design: Design
    arm: Arm
    months: IntArray
    blocks: list[Block]
    memo: dict[tuple[float, float, float], float] = field(default_factory=dict)
    fits: int = 0

    def scored_index(self, season: int, cutoff: date, end: date | None) -> IntArray:
        """Regular-season rows of ``season`` in [cutoff, end): never another season's rows."""
        scored = (
            (self.rows.season == season)
            & (~self.rows.playoff)
            & (self.rows.day >= cutoff.toordinal())
        )
        if end is not None:
            scored &= self.rows.day < end.toordinal()
        return np.asarray(np.flatnonzero(scored), dtype=np.int64)

    def block_mse(
        self, season: int, cutoff: date, end: date | None, half_life: float, lo: float, ld: float
    ) -> tuple[float, int]:
        fit = fit_cutoff(self.rows, self.design, cutoff, self.arm, half_life, lo, ld)
        if fit is None:
            raise ValueError(f"no rows before {cutoff}")
        self.fits += 1
        index = self.scored_index(season, cutoff, end)
        pred = predict_rows(self.rows, self.design, fit, index, self.months[index])
        err = self.rows.y["y_raw"][index] - pred
        return float(np.sum(err * err)), int(index.size)

    def pooled(self, half_life: float, lo: float, ld: float) -> float:
        key = (half_life, lo, ld)
        if key not in self.memo:
            total, count = 0.0, 0
            for season, cutoff, end in self.blocks:
                s, n = self.block_mse(season, cutoff, end, half_life, lo, ld)
                total += s
                count += n
            self.memo[key] = total / count
        return self.memo[key]


def select_hyperparameters(
    dev_rows: XpmRows,
    arm: Arm = ARMS["xpm"],
    half_lives: Sequence[float] = HALF_LIVES,
    seasons: Sequence[int] = DEV_SEASONS,
    log: Callable[[str], None] = print,
) -> dict[str, Any]:
    """#26's coordinate search for each half-life, then the best half-life. Dev rows only."""
    if len(dev_rows) == 0 or int(np.max(dev_rows.day)) >= DEV_END.toordinal():
        raise ValueError("selection needs a nonempty development view that ends before 2023-07-01")
    design = make_design(dev_rows)
    months = months_of(dev_rows)
    blocks = [b for s in seasons for b in dev_blocks(s)]
    report: dict[str, Any] = {}
    best: tuple[float, float, float, float] | None = None
    for h in half_lives:
        scorer = DevScorer(dev_rows, design, arm, months, blocks)
        started = time.perf_counter()

        def pooled(o: float, d: float, h: float = h, s: DevScorer = scorer) -> float:
            return s.pooled(h, o, d)

        (lo, ld), memo = search_penalties(pooled)
        mse = memo[(lo, ld)]
        report[f"{h:g}"] = {
            "offense_ridge": lo,
            "defense_ridge": ld,
            "pooled_mse": mse,
            "configurations": len(memo),
            "fits": scorer.fits,
            "seconds": round(time.perf_counter() - started, 1),
            "evaluated": [
                {"offense_ridge": o, "defense_ridge": d, "pooled_mse": v}
                for (o, d), v in sorted(memo.items())
            ],
        }
        log(f"h={h:g}: lambda_O={lo:g} lambda_D={ld:g} pooled MSE {mse:.5f}")
        if best is None or (mse, h) < (best[0], best[1]):
            best = (mse, h, lo, ld)
    assert best is not None
    return {
        "arm": arm.name,
        "label": "development-period selection (2021-22 and 2022-23 origins, rows before 2023-07-01)",
        "half_life_days": best[1],
        "offense_ridge": best[2],
        "defense_ridge": best[3],
        "pooled_mse": best[0],
        "penalty_grid": list(PENALTY_GRID),
        "split_factors": list(SPLIT_FACTORS),
        "origins": [f"{c.isoformat()}" for _, c, _ in blocks],
        "per_half_life": report,
    }


# --- Cutoff schedules --------------------------------------------------------------------------


def weekly_cutoffs(opener: date, last_regular: date) -> list[date]:
    """The opening day and every 7th day after it through the last regular-season date."""
    out = []
    d = opener
    while d <= last_regular:
        out.append(d)
        d += timedelta(days=7)
    return out


def season_calendar(rows: XpmRows) -> dict[int, tuple[date, date]]:
    """First and last regular-season dates per season present in ``rows``."""
    out: dict[int, tuple[date, date]] = {}
    for season in np.unique(rows.season):
        mask = (rows.season == season) & ~rows.playoff
        if mask.any():
            out[int(season)] = (
                date.fromordinal(int(rows.day[mask].min())),
                date.fromordinal(int(rows.day[mask].max())),
            )
    return out


def box_openers(data_root: Path, seasons: Iterable[int]) -> dict[int, date]:
    """Opening regular-season date per season from the pinned team box logs."""
    raw = data_root / "raw"
    out: dict[int, date] = {}
    with duckdb.connect() as db:
        for year in seasons:
            if year not in BOX_PINS:
                continue
            _, team = _box_paths(raw, year)
            value = db.execute(
                f"SELECT min(game_date::DATE) FROM read_parquet({_quote(str(team))}) "
                "WHERE substr(lpad(game_id::VARCHAR, 10, '0'), 1, 3) = '002'"
            ).fetchone()
            if value is not None and value[0] is not None:
                out[year] = value[0]
    return out


# --- Build -------------------------------------------------------------------------------------


R_FIELDS = ("arm", "cutoff", "season", "player_id", "offense", "defense", "exposure")


def build_arm_r(
    rows: XpmRows,
    design: Design,
    arm: Arm,
    half_life: float,
    offense_ridge: float,
    defense_ridge: float,
    cutoffs: Mapping[int, Sequence[date]],
    log: Callable[[str], None] = print,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """Weekly decayed fits. Returns player, fit-metadata and cell-intercept column dicts."""
    ids = np.asarray(design.player_ids, dtype=np.int64)
    players: dict[str, list[Any]] = {k: [] for k in R_FIELDS}
    meta: dict[str, list[Any]] = {
        k: []
        for k in (
            "arm",
            "cutoff",
            "season",
            "rows",
            "weight_sum",
            "iterations",
            "converged",
            "fit_seconds",
            "forecast_intercept",
            *(f"gamma_{c}" for c in FULL_CONTROLS),
        )
    }
    cells: dict[str, list[Any]] = {"arm": [], "cutoff": [], "cell": [], "intercept": []}
    for season, dates in cutoffs.items():
        for cutoff in dates:
            fit = fit_cutoff(rows, design, cutoff, arm, half_life, offense_ridge, defense_ridge)
            if fit is None:
                continue
            used = fit.exposure > 0
            n = int(used.sum())
            players["arm"] += [arm.name] * n
            players["cutoff"] += [cutoff.toordinal()] * n
            players["season"] += [season] * n
            players["player_id"] += ids[used].tolist()
            players["offense"] += fit.offense[used].tolist()
            players["defense"] += fit.defense[used].tolist()
            players["exposure"] += fit.exposure[used].tolist()
            gamma = dict(zip(fit.controls, fit.gamma, strict=True))
            meta["arm"].append(arm.name)
            meta["cutoff"].append(cutoff.toordinal())
            meta["season"].append(season)
            meta["rows"].append(fit.rows)
            meta["weight_sum"].append(fit.weight_sum)
            meta["iterations"].append(fit.info["iterations"])
            meta["converged"].append(fit.info["converged"])
            meta["fit_seconds"].append(fit.info["fit_seconds"])
            meta["forecast_intercept"].append(intercept_for(fit, season, cutoff.month, False))
            for c in FULL_CONTROLS:
                meta[f"gamma_{c}"].append(float(gamma.get(c, np.nan)))
            for key, value in fit.intercepts.items():
                cells["arm"].append(arm.name)
                cells["cutoff"].append(cutoff.toordinal())
                cells["cell"].append(key)
                cells["intercept"].append(value)
        log(f"{arm.name} season {season}: {len(dates)} cutoffs done")
    return players, meta, cells


def fit_m60(
    rows: XpmRows,
    design: Design,
    cutoff: date,
    opener: date,
    arm: Arm,
    offense_ridge: float,
    defense_ridge: float,
) -> WindowFit | None:
    """M60 (spec §3.5): zero-prior uniform-weight ridge on regular-season rows in
    [max(d - 60, opener), d). ``None`` when the window holds no rows (M60 is then 0)."""
    start = max(cutoff - timedelta(days=M60_DAYS), opener)
    if start >= cutoff:
        return None
    try:
        return fit_cutoff(
            rows,
            design,
            cutoff,
            arm,
            None,
            offense_ridge,
            defense_ridge,
            window=(start, cutoff),
            regular_only=True,
        )
    except ValueError:  # collinear controls in a window with almost no rows
        return None


def _git_commit() -> str | None:
    result = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
        cwd=Path(__file__).parent,
    )
    return result.stdout.strip() or None


def peak_rss_bytes() -> int:
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return int(peak if sys.platform == "darwin" else peak * 1024)


def write_parquet(path: Path, columns: Mapping[str, Any]) -> None:
    db = duckdb.connect()
    db.register("t", {k: np.asarray(v) for k, v in columns.items()})
    db.execute(f"COPY t TO {_quote(str(path))} (FORMAT parquet, COMPRESSION zstd)")


def run(
    data_root: Path,
    out: Path,
    arms: Sequence[str],
    *,
    possessions_dir: Path,
    selection: Path | None = None,
    thin_days: int = 7,
    log: Callable[[str], None] = print,
) -> dict[str, Any]:
    if out.exists():
        raise FileExistsError(f"{out} exists; each build uses a new output directory")
    started = time.perf_counter()
    staging = out.with_name(out.name + ".partial")
    staging.mkdir(parents=True, exist_ok=True)
    digests: dict[str, str] = {}
    rows = load_rows(data_root, possessions_dir, digests=digests)
    log(f"loaded {len(rows):,} rows")
    if selection is not None:
        chosen = json.loads(selection.read_bytes())
    elif (staging / "selection.json").exists():
        chosen = json.loads((staging / "selection.json").read_bytes())
    else:
        t_sel = time.perf_counter()
        chosen = select_hyperparameters(rows.before(DEV_END), log=log)
        chosen["runtime_seconds"] = round(time.perf_counter() - t_sel, 1)
        chosen["peak_rss_bytes_after_selection"] = peak_rss_bytes()
        (staging / "selection.json").write_text(json.dumps(chosen, indent=2, sort_keys=True) + "\n")
    h, lo, ld = chosen["half_life_days"], chosen["offense_ridge"], chosen["defense_ridge"]
    log(f"selected h={h} lambda_O={lo} lambda_D={ld}")
    design = make_design(rows)
    calendar = season_calendar(rows)
    openers = box_openers(data_root, range(2004, 2026))
    schedule: dict[int, list[date]] = {}
    for season in sorted(openers):
        if season in calendar:
            first, last = calendar[season]
            step = weekly_cutoffs(first, last)
            schedule[season] = step if thin_days == 7 else step[:: max(1, thin_days // 7)]
        else:
            schedule[season] = [openers[season]]  # season-ahead only: no canonical rows in-season
    schedule = {s: d for s, d in schedule.items() if s >= 2005}
    receipts: dict[str, Any] = {}
    for name in arms:
        arm = ARMS[name]
        t0 = time.perf_counter()
        players, meta, cells = build_arm_r(rows, design, arm, h, lo, ld, schedule, log)
        write_parquet(staging / f"r_{name}.parquet", players)
        write_parquet(staging / f"r_{name}_fits.parquet", meta)
        write_parquet(staging / f"r_{name}_cells.parquet", cells)
        receipts[name] = {
            "target": arm.target,
            "controls": list(arm.controls),
            "weight_column": arm.weight,
            "cutoffs": len(meta["cutoff"]),
            "player_rows": len(players["player_id"]),
            "non_converged": int(sum(1 for c in meta["converged"] if c < 1)),
            "seconds": round(time.perf_counter() - t0, 1),
            "output": f"r_{name}.parquet",
            "output_sha256": _sha256(staging / f"r_{name}.parquet"),
        }
        log(f"arm {name}: {receipts[name]}")
    manifest = {
        "contract": CONTRACT,
        "git_commit": _git_commit(),
        "code_sha256": {
            m.__name__: _sha256(Path(m.__file__ or ""))
            for m in (sys.modules[__name__], possessions)
        },
        "config": {
            "max_age_days": MAX_AGE_DAYS,
            "half_lives": list(HALF_LIVES),
            "penalty_grid": list(PENALTY_GRID),
            "split_factors": list(SPLIT_FACTORS),
            "controls": {"full": list(FULL_CONTROLS), "base": list(BASE_CONTROLS)},
            "cell": "season * 100 + 50 * playoff + months since October",
            "cutoff_cadence_days": thin_days,
            "selected": {"half_life_days": h, "offense_ridge": lo, "defense_ridge": ld},
        },
        "possessions_manifest_sha256": _sha256(possessions_dir / "manifest.json"),
        "input_sha256": dict(sorted(digests.items())),
        "schedule": {str(s): [d.isoformat() for d in ds] for s, ds in schedule.items()},
        "arms": receipts,
        "rows": len(rows),
        "python": platform.python_version(),
        "selection_runtime_seconds": chosen.get("runtime_seconds"),
        "selection_peak_rss_bytes": chosen.get("peak_rss_bytes_after_selection"),
        "runtime_seconds": round(time.perf_counter() - started, 1),
        "peak_rss_bytes": peak_rss_bytes(),
    }
    (staging / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    staging.rename(out)
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data_root", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--possessions", type=Path, default=None)
    parser.add_argument("--arms", default="xpm")
    parser.add_argument("--selection", type=Path, default=None)
    parser.add_argument("--thin-days", type=int, default=7)
    args = parser.parse_args()
    run(
        args.data_root,
        args.out,
        args.arms.split(","),
        possessions_dir=args.possessions or args.data_root / "processed/xpm-possessions-v2",
        selection=args.selection,
        thin_days=args.thin_days,
    )


if __name__ == "__main__":
    main()
