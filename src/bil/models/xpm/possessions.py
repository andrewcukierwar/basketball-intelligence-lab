"""xPM luck-adjusted possession targets and pre-possession game-state controls (#352).

Specification: ``docs/research/xpm-methodology.md`` §3.1, §3.2, the control construction of §3.3,
the relevant rows of §3.9 and §4, and ADR-0056. The RAPM fit that consumes these rows is #353.

**Target (§3.2).** For each canonical model row

    y_xpm = points + Σ_FTA (p̂_FT − made) + 3·Σ_3PA (p̂_3P − made) + w₂·2·Σ_2PA (p̂_2P − made)

with w₂ ∈ {0, 0.25, 0.50}; ``raw`` is ``model_points``. p̂ is the shooter's strict as-of expected
make: the shooter's earlier model-row attempts this season, padded with S7's X toward his
prior-season box-log rate, itself padded with X toward the prior-season league rate
(#314 ``shooter_modelrow_asof``, plus a ``fg2`` class with X_2P = 127.33). The same shooter-based
adjustment applies to the shooter's offense row and, through the same row, to the opposing
defense: there is one target per possession and no team-opponent rate. Ownership follows #314 and
#138: ``OWNED_SQL`` widened to ``fg2``.

**Controls (§3.3).** Pre-possession state only: the score and clock at the last event sequenced
strictly before the possession's first event (#24's ``CONTEXT_SQL``). Columns come from #24's
``feature_columns`` unchanged. Garbage time restates #223's rule on xPM's own arrays; ``foul_state``
is new.

Usage:
    python -m bil.models.xpm.possessions <data_root> <out> [--falsify-json PATH]
"""

from __future__ import annotations

import argparse
import json
import platform
import resource
import subprocess
import sys
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
from numpy.typing import NDArray

import bil.models.lebron.luck as luck
import bil.models.rapm.context_ablation as context_ablation
import bil.models.rapm.final_context_masks as final_context_masks
from bil.models.lebron.luck import (
    ATTEMPT_SQL,
    BOX_GAME_PREFIXES,
    BOX_PINS,
    OWNED_SQL,
    X_3P,
    X_FT,
    SeasonSource,
    _artifact,
    _box_paths,
    _one,
    _quote,
    _script,
    _sha256,
    _verify,
    raw_classes,
    season_sources,
)
from bil.models.rapm.context_ablation import (
    CONTEXT_SQL,
    ContextRows,
    feature_columns,
    period_end_ms,
    period_start_ms,
)

FloatArray = NDArray[np.float64]
BoolArray = NDArray[np.bool_]
IntArray = NDArray[np.int64]

CONTRACT = "xpm-possessions-issue-427-v3"
RECENTER_MIN_ATTEMPTS = 500  # Original: prior league attempts of the class needed to recenter
RECENTER_MODES = ("cumulative", "trailing", "prior")  # cumulative is v2's rule (#427 double count)
RECENTER_MODE = "trailing"  # Original (#427), the primary rule declared before any build
RECENTER_WINDOW_DAYS = 30  # Original (#427), trailing window length; not tuned
P_HAT_CLIP = (0.001, 0.999)  # Original
X_2P = 127.33  # S7 fg2_pct stabilization (xpm-methodology.md §3.2)
W_2PA = {"w0": 0.0, "w25": 0.25, "w50": 0.50}
TARGETS = ("raw", *W_2PA)  # columns y_raw, y_w0, y_w25, y_w50

GARBAGE_PERIOD = 4
GARBAGE_MARGIN = 20.0
FOUL_SECONDS, FOUL_LEAD = 60.0, (1.0, 10.0)
FOUL_WIDE_SECONDS, FOUL_WIDE_LEAD = 120.0, (1.0, 12.0)
GT_WEIGHT = 0.5
DEVELOPMENT_END_YEAR = 2022  # seasons starting 2022 or earlier end before 2023-07-01
DRIFT_LIMIT = 0.2  # points per 100 (#352 falsification)

CONTEXT_COLUMN_NAMES = (
    "offense_home",
    "margin_clipped",
    "margin_clipped_x_late",
    "period_2",
    "period_3",
    "period_4",
    "overtime",
    "end_of_period",
    "final_two_minutes",
)

# --- Arithmetic ---------------------------------------------------------------------------------


def expected_points(
    points: FloatArray, d_ft: FloatArray, d_fg3: FloatArray, d_fg2: FloatArray, w2: float
) -> FloatArray:
    """y = points + Σ_FTA(p̂−made) + 3·Σ_3PA(p̂−made) + w₂·2·Σ_2PA(p̂−made); d's are Σ(p̂−made)."""
    return points + d_ft + 3.0 * d_fg3 + w2 * 2.0 * d_fg2


# --- Pre-possession state -----------------------------------------------------------------------


def offense_margin(
    home_before: FloatArray, away_before: FloatArray, offense_home: BoolArray
) -> FloatArray:
    margin: FloatArray = np.where(
        offense_home, home_before - away_before, away_before - home_before
    )
    return margin


def garbage_time(period: IntArray, home_before: FloatArray, away_before: FloatArray) -> BoolArray:
    """#223's rule on xPM's own arrays: period >= 4 and |home_before - away_before| >= 20."""
    margin = home_before - away_before
    return np.asarray((period >= GARBAGE_PERIOD) & (np.abs(margin) >= GARBAGE_MARGIN), dtype=bool)


def foul_state(
    period: IntArray,
    remaining_s: FloatArray,
    margin: FloatArray,
    *,
    seconds: float = FOUL_SECONDS,
    lead: tuple[float, float] = FOUL_LEAD,
) -> BoolArray:
    """Period >= 4, at most ``seconds`` left, and the offense leads by ``lead[0]`` to ``lead[1]``."""
    return np.asarray(
        (period >= GARBAGE_PERIOD)
        & (remaining_s <= seconds)
        & (margin >= lead[0])
        & (margin <= lead[1]),
        dtype=bool,
    )


def game_state(
    period: IntArray,
    home_before: FloatArray,
    away_before: FloatArray,
    offense_home: BoolArray,
    neutral: BoolArray,
    elapsed_before_ms: FloatArray,
) -> dict[str, Any]:
    """Every pre-possession covariate. Inputs are the score and clock before the first event."""
    elapsed = np.maximum(elapsed_before_ms, period_start_ms(period))
    margin = offense_margin(home_before, away_before, offense_home)
    covariates = ContextRows(
        observations=[],
        dates=[],
        offense_home=offense_home,
        neutral=neutral,
        neutral_unknown=np.zeros(period.shape, dtype=bool),
        margin=margin,
        period=period,
        elapsed_ms=elapsed,
    )
    columns = feature_columns(covariates)
    remaining_s = (period_end_ms(period) - elapsed) / 1000.0
    garbage = garbage_time(period, home_before, away_before)
    out: dict[str, Any] = {name: columns[name] for name in CONTEXT_COLUMN_NAMES}
    out["margin"] = margin
    out["remaining_s"] = remaining_s
    out["garbage"] = garbage
    out["foul_state"] = foul_state(period, remaining_s, margin)
    out["foul_state_wide"] = foul_state(
        period, remaining_s, margin, seconds=FOUL_WIDE_SECONDS, lead=FOUL_WIDE_LEAD
    )
    out["gt_weight"] = np.where(garbage, GT_WEIGHT, 1.0)
    return out


# --- SQL ----------------------------------------------------------------------------------------

# #314's ownership rule, widened to two-point attempts (#352).
OWNED_XPM_SQL = OWNED_SQL.replace(
    "WHERE t.cls IN ('fg3', 'ft')", "WHERE t.cls IN ('fg2', 'fg3', 'ft')"
)
if OWNED_SQL.count("WHERE t.cls IN ('fg3', 'ft')") != 1:  # pragma: no cover - guards #314's text
    raise RuntimeError("#314 OWNED_SQL no longer has the expected class filter")

# Outputs ``pl`` (player box logs, seasons now and prev) and ``tl`` (league totals by season).
BOX_XPM_SQL = """
CREATE OR REPLACE TEMP TABLE pl AS
SELECT year, CAST(player_id AS BIGINT) AS id, game_date,
       sum(coalesce(ftm, 0)) AS ftm, sum(coalesce(fta, 0)) AS fta,
       sum(coalesce(fg3m, 0)) AS fg3m, sum(coalesce(fg3a, 0)) AS fg3a,
       sum(coalesce(fgm, 0) - coalesce(fg3m, 0)) AS fg2m,
       sum(coalesce(fga, 0) - coalesce(fg3a, 0)) AS fg2a
FROM (SELECT {now} AS year, * FROM read_parquet({player_now}) UNION ALL BY NAME
      SELECT {prev} AS year, * FROM read_parquet({player_prev}))
WHERE substr(lpad(CAST(game_id AS VARCHAR), 10, '0'), 1, 3) IN {prefixes}
GROUP BY ALL;
CREATE OR REPLACE TEMP TABLE tl AS
SELECT year,
       sum(coalesce(ftm, 0)) AS ftm, sum(coalesce(fta, 0)) AS fta,
       sum(coalesce(fg3m, 0)) AS fg3m, sum(coalesce(fg3a, 0)) AS fg3a,
       sum(coalesce(fgm, 0) - coalesce(fg3m, 0)) AS fg2m,
       sum(coalesce(fga, 0) - coalesce(fg3a, 0)) AS fg2a
FROM (SELECT {now} AS year, * FROM read_parquet({team_now}) UNION ALL BY NAME
      SELECT {prev} AS year, * FROM read_parquet({team_prev}))
WHERE substr(lpad(CAST(game_id AS VARCHAR), 10, '0'), 1, 3) IN {prefixes}
GROUP BY ALL
"""

# Inputs: ``owned`` (#314 ownership, widened), ``mr`` (model rows), ``pl`` and ``tl``; ``prev`` is
# the prior season's start year. Output ``rated``: strict as-of ``p_hat`` per owned attempt.
RATE_XPM_SQL = """
CREATE OR REPLACE TEMP TABLE league AS
SELECT year, 'ft' AS cls, sum(ftm) / sum(fta) AS rate FROM tl GROUP BY year
UNION ALL SELECT year, 'fg3', sum(fg3m) / sum(fg3a) FROM tl GROUP BY year
UNION ALL SELECT year, 'fg2', sum(fg2m) / sum(fg2a) FROM tl GROUP BY year;
CREATE OR REPLACE TEMP TABLE ptot AS
SELECT year, id, 'ft' AS cls, sum(ftm) AS m, sum(fta) AS a FROM pl GROUP BY year, id
UNION ALL SELECT year, id, 'fg3', sum(fg3m), sum(fg3a) FROM pl GROUP BY year, id
UNION ALL SELECT year, id, 'fg2', sum(fg2m), sum(fg2a) FROM pl GROUP BY year, id;
CREATE OR REPLACE TEMP TABLE base AS
SELECT o.*, m.game_date, m.season_type, m.offense_team_id, m.defense_team_id,
  CASE o.cls WHEN 'ft' THEN {x_ft} WHEN 'fg3' THEN {x_3p} ELSE {x_2p} END AS x,
  CASE WHEN o.pts > 0 THEN 1 ELSE 0 END AS made
FROM owned o
JOIN mr m ON m.game_id = o.game_id AND m.stream_revision = o.stream_revision
  AND m.possession_seq = o.possession_seq
WHERE o.ownership = 'owned';
CREATE OR REPLACE TEMP TABLE mgame AS
SELECT shooter_id AS id, cls, game_date, sum(made) AS m, count(*) AS a
FROM base GROUP BY shooter_id, cls, game_date;
CREATE OR REPLACE TEMP TABLE mcum AS
SELECT id, cls, game_date, sum(m) OVER w AS m, sum(a) OVER w AS a
FROM mgame WINDOW w AS (PARTITION BY id, cls ORDER BY game_date);
CREATE OR REPLACE TEMP TABLE rated0 AS
WITH joined AS (
  SELECT b.*, lp.rate AS l_p,
    coalesce(pp.m, 0) AS m_p, coalesce(pp.a, 0) AS a_p,
    coalesce(mc.m, 0) AS m_b, coalesce(mc.a, 0) AS a_b
  FROM base b
  JOIN league lp ON lp.year = {prev} AND lp.cls = b.cls
  LEFT JOIN ptot pp ON pp.year = {prev} AND pp.id = b.shooter_id AND pp.cls = b.cls
  ASOF LEFT JOIN mcum mc ON mc.id = b.shooter_id AND mc.cls = b.cls
    AND b.game_date > mc.game_date
)
SELECT *, (m_p + x * l_p) / (a_p + x) AS p_prior, x / (a_b + x) AS w_prior,
  (m_b + x * ((m_p + x * l_p) / (a_p + x))) / (a_b + x) AS p_hat_raw FROM joined;
-- Original amendments: strictly as-of league recentering of p̂ by class, over regular-season
-- attempts dated before the possession's date this season, zero below the attempt threshold.
--   cumulative (v2, 2026-12-07): delta = realized - mean p_hat_raw, season to date; p_hat_raw + delta.
--   trailing (#427): the same gap over the {window} days ending at the last earlier game date.
--   prior (#427): delta = realized - mean prior-season p_prior, season to date, added to the
--     prior only, so p_hat_raw + w_prior * delta. A shooter's own makes never enter twice.
CREATE OR REPLACE TEMP TABLE ldaily AS
SELECT cls, game_date, sum(made) AS m, count(*) AS a, sum({reference}) AS sp
FROM rated0 WHERE season_type = 'regular' GROUP BY cls, game_date;
CREATE OR REPLACE TEMP TABLE lcum AS
SELECT cls, game_date, sum(m) OVER w AS m, sum(a) OVER w AS a, sum(sp) OVER w AS sp
FROM ldaily WINDOW w AS (PARTITION BY cls ORDER BY game_date {frame});
CREATE OR REPLACE TEMP TABLE rated AS
WITH d AS (
  SELECT r.*, CASE WHEN {recenter} AND coalesce(c.a, 0) >= {min_attempts}
                   THEN ({scale}) * (c.m / c.a - c.sp / c.a) ELSE 0.0 END AS delta
  FROM rated0 r ASOF LEFT JOIN lcum c ON c.cls = r.cls AND r.game_date > c.game_date
)
SELECT * EXCLUDE (delta),
  delta AS recenter_delta,
  CASE WHEN {recenter} THEN least({hi}, greatest({lo}, p_hat_raw + delta)) ELSE p_hat_raw END
    AS p_hat
FROM d
"""

DELTA_SQL = """
CREATE OR REPLACE TEMP TABLE delta AS
SELECT game_id, stream_revision, possession_seq,
  CAST(count(*) FILTER (WHERE cls = 'ft') AS INTEGER) AS fta,
  CAST(coalesce(sum(made) FILTER (WHERE cls = 'ft'), 0) AS INTEGER) AS ftm,
  CAST(count(*) FILTER (WHERE cls = 'fg3') AS INTEGER) AS fg3a,
  CAST(coalesce(sum(made) FILTER (WHERE cls = 'fg3'), 0) AS INTEGER) AS fg3m,
  CAST(count(*) FILTER (WHERE cls = 'fg2') AS INTEGER) AS fg2a,
  CAST(coalesce(sum(made) FILTER (WHERE cls = 'fg2'), 0) AS INTEGER) AS fg2m,
  coalesce(sum(p_hat - made ORDER BY seq) FILTER (WHERE cls = 'ft'), 0) AS d_ft,
  coalesce(sum(p_hat - made ORDER BY seq) FILTER (WHERE cls = 'fg3'), 0) AS d_fg3,
  coalesce(sum(p_hat - made ORDER BY seq) FILTER (WHERE cls = 'fg2'), 0) AS d_fg2,
  coalesce(sum(p_hat_raw - made ORDER BY seq) FILTER (WHERE cls = 'ft'), 0) AS d0_ft,
  coalesce(sum(p_hat_raw - made ORDER BY seq) FILTER (WHERE cls = 'fg3'), 0) AS d0_fg3,
  coalesce(sum(p_hat_raw - made ORDER BY seq) FILTER (WHERE cls = 'fg2'), 0) AS d0_fg2
FROM rated GROUP BY game_id, stream_revision, possession_seq
"""

ROWS_SQL = """
SELECT c.game_id, c.stream_revision, c.game_revision, c.possession_seq, c.game_date,
       c.season_start_year, c.season_type, c.period, c.offense_team_id,
       m.defense_team_id, c.model_points, c.offense_home AS offense_is_home,
       coalesce(c.neutral_site, false) AS neutral, c.home_before, c.away_before,
       c.elapsed_before_ms,
       coalesce(d.fta, 0) AS fta, coalesce(d.ftm, 0) AS ftm,
       coalesce(d.fg3a, 0) AS fg3a, coalesce(d.fg3m, 0) AS fg3m,
       coalesce(d.fg2a, 0) AS fg2a, coalesce(d.fg2m, 0) AS fg2m,
       coalesce(d.d_ft, 0) AS d_ft, coalesce(d.d_fg3, 0) AS d_fg3, coalesce(d.d_fg2, 0) AS d_fg2,
       coalesce(d.d0_ft, 0) AS d0_ft, coalesce(d.d0_fg3, 0) AS d0_fg3,
       coalesce(d.d0_fg2, 0) AS d0_fg2
FROM context c
JOIN mr m ON m.game_id = c.game_id AND m.stream_revision = c.stream_revision
  AND m.possession_seq = c.possession_seq
LEFT JOIN delta d ON d.game_id = c.game_id AND d.stream_revision = c.stream_revision
  AND d.possession_seq = c.possession_seq
ORDER BY c.game_date, c.game_id, c.possession_seq
"""

INT_COLUMNS = ("fta", "ftm", "fg3a", "fg3m", "fg2a", "fg2m")
KEY_COLUMNS = (
    "game_id",
    "stream_revision",
    "game_revision",
    "possession_seq",
    "game_date",
    "season_start_year",
    "season_type",
    "period",
    "offense_team_id",
    "defense_team_id",
)


def build_rated(
    db: duckdb.DuckDBPyConnection, now: int, *, recenter: bool = True, mode: str | None = None
) -> None:
    """Create ``rated`` and ``delta`` from ``owned``, ``mr``, ``pl`` and ``tl`` (prior now-1).

    ``recenter=False`` reproduces #314's ``shooter_modelrow_asof`` for the FT and 3PA terms.
    ``mode`` picks the recentering rule (``RECENTER_MODES``; default ``RECENTER_MODE``).
    """
    mode = RECENTER_MODE if mode is None else mode
    if mode not in RECENTER_MODES:
        raise ValueError(f"unknown recentering mode {mode!r}")
    values = {
        "prev": now - 1,
        "x_ft": repr(X_FT),
        "x_3p": repr(X_3P),
        "x_2p": repr(X_2P),
        "recenter": "true" if recenter else "false",
        "min_attempts": RECENTER_MIN_ATTEMPTS,
        "lo": P_HAT_CLIP[0],
        "hi": P_HAT_CLIP[1],
        "window": RECENTER_WINDOW_DAYS,
        "reference": "p_prior" if mode == "prior" else "p_hat_raw",
        "scale": "r.w_prior" if mode == "prior" else "1.0",
        "frame": (
            f"RANGE BETWEEN INTERVAL {RECENTER_WINDOW_DAYS - 1} DAYS PRECEDING AND CURRENT ROW"
            if mode == "trailing"
            else "ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW"
        ),
    }
    _script(db, RATE_XPM_SQL.format(**values))
    db.execute(DELTA_SQL)


def target_arrays(data: dict[str, Any]) -> dict[str, FloatArray]:
    """All four targets, in points per possession, from a ROWS_SQL result."""
    points = np.asarray(data["model_points"], dtype=np.float64)
    d = [np.asarray(data[k], dtype=np.float64) for k in ("d_ft", "d_fg3", "d_fg2")]
    out = {"y_raw": points.copy()}
    for name, w2 in W_2PA.items():
        out[f"y_{name}"] = expected_points(points, d[0], d[1], d[2], w2)
    return out


# --- Season build -------------------------------------------------------------------------------


def _git_commit() -> str | None:
    try:
        out = subprocess.run(
            ["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True
        )
    except (OSError, subprocess.CalledProcessError):
        return None
    return out.stdout.strip()


def _peak_rss_bytes() -> int:
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return int(peak if sys.platform == "darwin" else peak * 1024)


def _listed(manifest: Path) -> dict[str, str]:
    return {
        a["filename"]: a["sha256"] for a in json.loads(manifest.read_bytes())["output_artifacts"]
    }


def _tables(source: SeasonSource, processed: Path, digests: dict[str, str]) -> dict[str, Path]:
    """Verified pilot and row-set tables: #314's list plus ``game`` for the context."""
    pilot = processed / source.label / source.pilot_build
    rows = processed / source.label / source.row_set
    digests[str(pilot / "manifest.json")] = _verify(
        pilot / "manifest.json", source.pilot_manifest_sha256
    )
    digests[str(rows / "manifest.json")] = _verify(
        rows / "manifest.json", source.row_manifest_sha256
    )
    pilot_listed, row_listed = _listed(pilot / "manifest.json"), _listed(rows / "manifest.json")
    tables: dict[str, Path] = {}
    for name in ("event", "event_actor", "possession", "score_allocation", "game"):
        tables[name] = pilot / f"{name}.parquet"
        digests[str(tables[name])] = _verify(tables[name], pilot_listed[f"{name}.parquet"])
    tables["model_row"] = rows / "model_row.parquet"
    digests[str(tables["model_row"])] = _verify(
        tables["model_row"], row_listed["model_row.parquet"]
    )
    return tables


def _classes(
    db: duckdb.DuckDBPyConnection, source: SeasonSource, raw: Path, data_root: Path
) -> dict[str, str]:
    artifacts = [
        r[0]
        for r in db.execute(
            "SELECT DISTINCT source_refs[1].artifact_id FROM ev "
            "WHERE kind IN ('shot', 'free_throw') ORDER BY 1"
        ).fetchall()
    ]
    classes: dict[tuple[str, str], str] = {}
    archives: dict[str, str] = {}
    for artifact_id in artifacts:
        path = _artifact(raw, source.label, artifact_id)
        archives[artifact_id] = str(path.relative_to(data_root))
        for game, event, cls in raw_classes(path):
            if classes.setdefault((game, event), cls) != cls:
                raise ValueError(f"{source.label} event {game}/{event} has conflicting classes")
    db.execute("CREATE TABLE cls (game_id VARCHAR, event_id VARCHAR, cls VARCHAR)")
    db.executemany("INSERT INTO cls VALUES (?, ?, ?)", [(g, e, c) for (g, e), c in classes.items()])
    return archives


def build_season(
    source: SeasonSource,
    data_root: Path,
    out: Path,
    temp: Path,
    digests: dict[str, str],
    mode: str | None = None,
) -> dict[str, Any]:
    """Write one season's xPM possession rows and return its receipt."""
    processed, raw = data_root / "processed", data_root / "raw"
    tables = _tables(source, processed, digests)
    db = duckdb.connect()
    db.execute(f"SET temp_directory = {_quote(str(temp))}")
    for name, views in (
        ("event", ("ev", "event")),
        ("event_actor", ("ea",)),
        ("possession", ("pos",)),
        ("score_allocation", ("sa",)),
        ("model_row", ("mr", "model_row")),
        ("game", ("game",)),
    ):
        for view in views:
            db.execute(
                f"CREATE VIEW {view} AS SELECT * FROM read_parquet({_quote(str(tables[name]))})"
            )
    if _one(db, "SELECT count(*) FROM ev WHERE revises_seq IS NOT NULL"):
        raise ValueError(f"{source.label} has revised events; the ownership rule assumes none")
    archives = _classes(db, source, raw, data_root)
    db.execute(ATTEMPT_SQL)
    unmatched = _one(
        db,
        "SELECT count(*) FROM attempt WHERE cls IS NULL "
        "OR (shooter_id IS NULL AND cls <> 'team_heave')",
    )
    if unmatched:
        raise ValueError(f"{source.label}: {unmatched} unmatched attempts")
    inconsistent = _one(
        db,
        "SELECT count(*) FROM attempt WHERE pts NOT IN (0, CASE cls WHEN 'fg2' THEN 2 "
        "WHEN 'fg3' THEN 3 WHEN 'team_heave' THEN 0 ELSE 1 END)",
    )
    if inconsistent:
        raise ValueError(f"{source.label}: {inconsistent} attempts whose score change contradicts")
    db.execute(OWNED_XPM_SQL)
    player_now, team_now = _box_paths(raw, source.year)
    player_prev, team_prev = _box_paths(raw, source.year - 1)
    for path in (player_now, team_now, player_prev, team_prev):
        digests[str(path)] = _sha256(path)
    _script(
        db,
        BOX_XPM_SQL.format(
            now=source.year,
            prev=source.year - 1,
            prefixes="(" + ", ".join(_quote(p) for p in BOX_GAME_PREFIXES) + ")",
            player_now=_quote(str(player_now)),
            player_prev=_quote(str(player_prev)),
            team_now=_quote(str(team_now)),
            team_prev=_quote(str(team_prev)),
        ),
    )
    build_rated(db, source.year, mode=mode)
    db.execute(f"CREATE TEMP TABLE context AS {CONTEXT_SQL}")
    data = db.execute(ROWS_SQL).fetchnumpy()
    rows = len(data["game_id"])
    if rows != _one(db, "SELECT count(*) FROM mr"):
        raise ValueError(f"{source.label}: output rows differ from model rows")
    owned_made = _one(db, "SELECT count(*) FROM rated WHERE made = 1")
    allocated_made = _one(
        db,
        "SELECT count(*) FROM owned o JOIN mr m ON m.game_id = o.game_id "
        "AND m.stream_revision = o.stream_revision AND m.possession_seq = o.allocated "
        "WHERE o.pts > 0",
    )
    if owned_made != allocated_made:
        raise ValueError(f"{source.label}: owned makes {owned_made} != allocated {allocated_made}")
    ownership = {
        f"{cls}/{state}": n
        for cls, state, n in db.execute(
            "SELECT cls, ownership, count(*) FROM owned GROUP BY ALL ORDER BY ALL"
        ).fetchall()
    }

    period = np.asarray(data["period"], dtype=np.int64)
    state = game_state(
        period,
        np.asarray(data["home_before"], dtype=np.float64),
        np.asarray(data["away_before"], dtype=np.float64),
        np.asarray(data["offense_is_home"], dtype=bool),
        np.asarray(data["neutral"], dtype=bool),
        np.asarray(data["elapsed_before_ms"], dtype=np.float64),
    )
    columns: dict[str, Any] = {k: data[k] for k in KEY_COLUMNS}
    columns["model_points"] = np.asarray(data["model_points"], dtype=np.float64)
    for name in INT_COLUMNS:
        columns[name] = np.asarray(data[name], dtype=np.int32)
    for name in ("d_ft", "d_fg3", "d_fg2", "d0_ft", "d0_fg3", "d0_fg2"):
        columns[name] = np.asarray(data[name], dtype=np.float64)
    columns.update(target_arrays(data))
    columns["home_before"] = np.asarray(data["home_before"], dtype=np.int32)
    columns["away_before"] = np.asarray(data["away_before"], dtype=np.int32)
    columns.update(state)
    db.register("final", columns)
    target = out / f"{source.label}.parquet"
    db.execute(f"COPY final TO {_quote(str(target))} (FORMAT parquet, COMPRESSION zstd)")
    receipt = {
        "season_start_year": source.year,
        "label": source.label,
        "pilot_build": source.pilot_build,
        "row_set": source.row_set,
        "play_by_play_archives": archives,
        "box_pins": {str(y): list(BOX_PINS[y]) for y in (source.year - 1, source.year)},
        "output": target.name,
        "output_sha256": _sha256(target),
        "rows": rows,
        "owned_attempts": _one(db, "SELECT count(*) FROM rated"),
        "attempt_ownership": ownership,
        "garbage_rows": int(np.count_nonzero(state["garbage"])),
        "foul_state_rows": int(np.count_nonzero(state["foul_state"])),
        "foul_state_wide_rows": int(np.count_nonzero(state["foul_state_wide"])),
    }
    db.close()
    return receipt


def run(
    data_root: Path, out: Path, seasons: Sequence[int] | None = None, mode: str | None = None
) -> dict[str, Any]:
    mode = RECENTER_MODE if mode is None else mode
    if out.exists():
        raise FileExistsError(f"{out} exists; each build uses a new output directory")
    started = time.perf_counter()
    sources = [s for s in season_sources() if seasons is None or s.year in seasons]
    staging = out.with_name(out.name + ".partial")
    staging.mkdir(parents=True)
    temp = staging / "duckdb-temp"
    temp.mkdir()
    digests: dict[str, str] = {}
    receipts = [build_season(s, data_root, staging, temp, digests, mode) for s in sources]
    temp.rmdir()
    code = {
        m.__name__: _sha256(Path(m.__file__ or ""))
        for m in (sys.modules[__name__], luck, context_ablation, final_context_masks)
    }
    manifest = {
        "contract": CONTRACT,
        "code_sha256": code,
        "git_commit": _git_commit(),
        "config": {
            "x_ft": X_FT,
            "x_3p": X_3P,
            "x_2p": X_2P,
            "w_2pa": W_2PA,
            "recenter": {
                "mode": mode,
                "min_attempts": RECENTER_MIN_ATTEMPTS,
                "clip": list(P_HAT_CLIP),
                "window_days": RECENTER_WINDOW_DAYS if mode == "trailing" else None,
            },
            "targets": [f"y_{t}" for t in TARGETS],
            "garbage": {"period_at_least": GARBAGE_PERIOD, "abs_margin_at_least": GARBAGE_MARGIN},
            "foul_state": {"seconds": FOUL_SECONDS, "lead": list(FOUL_LEAD)},
            "foul_state_wide": {"seconds": FOUL_WIDE_SECONDS, "lead": list(FOUL_WIDE_LEAD)},
            "gt_weight": GT_WEIGHT,
            "context_columns": list(CONTEXT_COLUMN_NAMES),
            "box_game_prefixes": list(BOX_GAME_PREFIXES),
            "seasons_without_canonical_rows": [2003, 2011, 2013, 2017],
        },
        "input_sha256": dict(sorted(digests.items())),
        "seasons": receipts,
        "python": platform.python_version(),
        "duckdb": duckdb.__version__,
        "runtime_seconds": round(time.perf_counter() - started, 1),
        "peak_rss_bytes": _peak_rss_bytes(),
    }
    (staging / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    staging.rename(out)
    return manifest


# --- Falsification (#352), development seasons only ---------------------------------------------


def _fe_residual_variance(y: FloatArray, off: IntArray, dfn: IntArray, iters: int = 30) -> float:
    """Variance of y after removing additive offense-team and defense-team means (alternating)."""
    resid = y - y.mean()
    n_off, n_def = int(np.max(off)) + 1, int(np.max(dfn)) + 1
    for _ in range(iters):
        resid = (
            resid
            - (np.bincount(off, resid, n_off) / np.maximum(np.bincount(off, minlength=n_off), 1))[
                off
            ]
        )
        resid = (
            resid
            - (np.bincount(dfn, resid, n_def) / np.maximum(np.bincount(dfn, minlength=n_def), 1))[
                dfn
            ]
        )
    return float(resid.var())


def _split_half(y: FloatArray, team: IntArray, parity: IntArray) -> float:
    n = int(np.max(team)) + 1
    means = []
    for p in (0, 1):
        m = parity == p
        counts = np.maximum(np.bincount(team[m], minlength=n), 1)
        means.append(np.bincount(team[m], y[m], n) / counts)
    return float(np.corrcoef(means[0], means[1])[0, 1])


def _decompose(db: duckdb.DuckDBPyConnection, path: Path, label: str) -> dict[str, Any]:
    """Where the drift comes from: p̂ minus the make rate by class, overall and by season third."""
    rows = db.execute(
        "WITH s AS (SELECT *, least(2, CAST(floor(3.0 * date_diff('day', min(game_date) OVER (), "
        "game_date) / (date_diff('day', min(game_date) OVER (), max(game_date) OVER ()) + 1)) "
        "AS INTEGER)) AS third "
        f"FROM read_parquet({_quote(str(path))}) WHERE season_start_year <= {DEVELOPMENT_END_YEAR}) "
        "SELECT third, count(*), sum(fta), sum(ftm), sum(d_ft), sum(fg3a), sum(fg3m), sum(d_fg3), "
        "sum(fg2a), sum(fg2m), sum(d_fg2) FROM s GROUP BY ROLLUP (third) ORDER BY third NULLS FIRST"
    ).fetchall()
    out: dict[str, Any] = {"season": label}
    for third, n, fta, ftm, d_ft, fg3a, fg3m, d_fg3, fg2a, fg2m, d_fg2 in rows:
        key = "all" if third is None else f"third_{third + 1}"
        out[key] = {
            "possessions": int(n),
            "ft": {
                "make_rate": round(ftm / fta, 4),
                "mean_p_hat_minus_make_rate": round(d_ft / fta, 5),
            },
            "fg3": {
                "make_rate": round(fg3m / fg3a, 4),
                "mean_p_hat_minus_make_rate": round(d_fg3 / fg3a, 5),
            },
            "fg2": {
                "make_rate": round(fg2m / fg2a, 4),
                "mean_p_hat_minus_make_rate": round(d_fg2 / fg2a, 5),
            },
            "contribution_per_100_at_full_weight": {
                "ft": round(100 * d_ft / n, 4),
                "fg3": round(300 * d_fg3 / n, 4),
                "fg2": round(200 * d_fg2 / n, 4),
            },
        }
    return out


def falsify(build: Path) -> dict[str, Any]:
    """Aggregates on seasons that end before 2023-07-01 only; later seasons are never read."""
    manifest = json.loads((build / "manifest.json").read_bytes())
    db = duckdb.connect()
    seasons: list[dict[str, Any]] = []
    decomposition: list[dict[str, Any]] = []
    for receipt in manifest["seasons"]:
        if receipt["season_start_year"] > DEVELOPMENT_END_YEAR:
            continue
        path = build / receipt["output"]
        _verify(path, receipt["output_sha256"])
        data = db.execute(
            "SELECT season_type, offense_team_id, defense_team_id, game_id, model_points, "
            "month(game_date) AS month, "
            + ", ".join(f"y_{t}" for t in TARGETS)
            + f" FROM read_parquet({_quote(str(path))})"
            + f" WHERE season_start_year <= {DEVELOPMENT_END_YEAR}"
        ).fetchnumpy()
        for scope in ("all", "regular"):
            keep = (
                np.ones(len(data["game_id"]), dtype=bool)
                if scope == "all"
                else np.asarray(data["season_type"]) == "regular"
            )
            off = np.unique(np.asarray(data["offense_team_id"])[keep], return_inverse=True)[1]
            dfn = np.unique(np.asarray(data["defense_team_id"])[keep], return_inverse=True)[1]
            off, dfn = off.astype(np.int64), dfn.astype(np.int64)
            parity = np.array([int(g) % 2 for g in np.asarray(data["game_id"])[keep]])
            actual = np.asarray(data["model_points"], dtype=np.float64)[keep]
            entry: dict[str, Any] = {
                "season": receipt["label"],
                "scope": scope,
                "possessions": int(keep.sum()),
                "actual_points_per_100": round(100 * float(actual.mean()), 4),
                "targets": {},
            }
            raw_var = 0.0
            for t in TARGETS:
                y = np.asarray(data[f"y_{t}"], dtype=np.float64)[keep]
                drift = 100 * float((y - actual).mean())
                resid_var = _fe_residual_variance(y, off, dfn)
                if t == "raw":
                    raw_var = resid_var
                entry["targets"][t] = {
                    "adjusted_points_per_100": round(100 * float(y.mean()), 4),
                    "drift_per_100": round(drift, 4),
                    "drift_flag": abs(drift) > DRIFT_LIMIT,
                    "variance": round(float(y.var()), 6),
                    "team_fe_residual_variance": round(resid_var, 6),
                    "residual_variance_ratio_to_raw": round(resid_var / raw_var, 6),
                    "split_half_offense_corr": round(_split_half(y, off, parity), 4),
                    "split_half_defense_corr": round(_split_half(y, dfn, parity), 4),
                }
            if scope == "regular":
                month = np.asarray(data["month"], dtype=np.int64)[keep]
                entry["monthly_drift_per_100"] = {
                    t: {
                        str(m): round(
                            100
                            * float(
                                (
                                    np.asarray(data[f"y_{t}"], dtype=np.float64)[keep][month == m]
                                    - actual[month == m]
                                ).mean()
                            ),
                            4,
                        )
                        for m in np.unique(month).tolist()
                    }
                    for t in TARGETS
                    if t != "raw"
                }
            seasons.append(entry)
        decomposition.append(_decompose(db, path, receipt["label"]))
    db.close()
    flagged = [
        f"{e['season']}/{e['scope']}/{t}"
        for e in seasons
        for t, v in e["targets"].items()
        if v["drift_flag"]
    ]
    not_reduced = [
        f"{e['season']}/{e['scope']}/{t}"
        for e in seasons
        for t, v in e["targets"].items()
        if t != "raw" and v["residual_variance_ratio_to_raw"] >= 1.0
    ]
    return {
        "contract": CONTRACT,
        "build_manifest_sha256": _sha256(build / "manifest.json"),
        "development_end_season_start_year": DEVELOPMENT_END_YEAR,
        "drift_limit_per_100": DRIFT_LIMIT,
        "seasons": seasons,
        "drift_decomposition": decomposition,
        "drift_flags": flagged,
        "residual_variance_not_reduced": not_reduced,
        "recenter": manifest["config"]["recenter"],
        "mean_abs_monthly_drift_per_100": {
            t: round(
                float(
                    np.mean(
                        [
                            abs(v)
                            for e in seasons
                            if e["scope"] == "regular"
                            for v in e["monthly_drift_per_100"][t].values()
                        ]
                    )
                ),
                4,
            )
            for t in TARGETS
            if t != "raw"
        },
        "mean_abs_drift_per_100": {
            t: round(float(np.mean([abs(e["targets"][t]["drift_per_100"]) for e in seasons])), 4)
            for t in TARGETS
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data_root", type=Path)
    parser.add_argument("out", type=Path, help="a new output directory")
    parser.add_argument("--season", type=int, action="append", help="limit to these start years")
    parser.add_argument("--falsify-json", type=Path, help="write development-season aggregates")
    parser.add_argument("--recenter", choices=RECENTER_MODES, default=RECENTER_MODE)
    parser.add_argument(
        "--falsify-only", action="store_true", help="skip the build; out must already exist"
    )
    args = parser.parse_args()
    if not args.falsify_only:
        manifest = run(args.data_root, args.out, args.season, args.recenter)
        print(
            json.dumps(
                {
                    "rows": sum(s["rows"] for s in manifest["seasons"]),
                    "runtime_seconds": manifest["runtime_seconds"],
                    "peak_rss_bytes": manifest["peak_rss_bytes"],
                }
            )
        )
    if args.falsify_json is not None:
        body = json.dumps(falsify(args.out), indent=2, sort_keys=True) + "\n"
        args.falsify_json.write_text(body)


if __name__ == "__main__":
    main()
