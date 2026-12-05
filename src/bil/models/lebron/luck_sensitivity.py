"""Team-level padding and model-row p̂ for LEBRON luck adjustment (#382, Experimental).

#314's luck build (``bil.models.lebron.luck``) pads both the shooter's and the defending team's
as-of rates with S7's *player* stabilization constants (24.11 FTA, 242.61 3PA). A team faces
about 22 FTA and 35 3PA a game, so after a few games ``team_asof`` mostly trusts the team's
year-to-date opponent shooting, which is largely luck. Separately, the published season rates
that #314 uses as p̂ include attempts in possessions the model drops (``multiple_lineups`` and
period ends). That shifts adjustments by a team-dependent −0.8 to −1.3 per 100 (#314 doc).

This module recomputes p̂ from each luck season's ``attempts`` file, which holds every owned
attempt on a model row. The #314 build stays unchanged.

| Column | p̂ |
| --- | --- |
| ``team_teamx_asof`` | as ``team_asof``, but with team X: X = p(1−p)/var_true of the defending team's season opponent rate, estimated on 2004–05 to 2022–23 box logs (**Original**). An X that is not finite means league p̂. |
| ``shooter_modelrow_asof`` | as ``shooter_asof``, but the current season's counts are the shooter's earlier model-row attempts. The prior season still comes from the box logs. |
| ``shooter_modelrow_season`` | the shooter's season rate over his model-row attempts (look-ahead, as ``shooter_season``) |

Adjusted points are ``model_points + Σ value·(p̂ − made)`` per model row, as in #314. A run
first rebuilds #314's ``adj_shooter_asof`` and ``adj_team_asof`` from the attempts and checks
them against the build to 1e-9.

Usage:
    python -m bil.models.lebron.luck_sensitivity --out data/processed/lebron-luck-sensitivity-v1
"""

from __future__ import annotations

import argparse
import json
import math
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
from numpy.typing import NDArray

from bil.models.lebron import rapm
from bil.models.lebron.luck import (
    BOX_GAME_PREFIXES,
    BOX_SQL,
    X_3P,
    X_FT,
    _box_paths,
    _quote,
    _script,
    _sha256,
    _verify,
    season_sources,
)

FloatArray = NDArray[np.float64]

CONTRACT = "lebron-luck-sensitivity-issue-382-v1"
STABILIZATION_SEASONS = tuple(range(2004, 2023))  # development seasons only
COLUMNS = ("team_teamx_asof", "shooter_modelrow_asof", "shooter_modelrow_season")
CHECKED = ("shooter_asof", "team_asof")


def team_stabilization(made: Sequence[FloatArray], attempts: Sequence[FloatArray]) -> float:
    """X = p(1−p) / var_true for team-season rates, pooled over seasons.

    For each season, var_true is the attempt-weighted between-team variance of made/attempts
    minus its expected binomial part, mean over teams of p(1−p)/attempts. Seasons are pooled
    by averaging p(1−p) and var_true. ``inf`` when var_true ≤ 0, so p̂ is the league rate."""
    noise, signal = [], []
    for m, a in zip(made, attempts, strict=True):
        ok = a > 0
        m, a = m[ok], a[ok]
        p = float(m.sum() / a.sum())
        rate = m / a
        observed = float(np.average((rate - p) ** 2, weights=a)) * len(a) / max(len(a) - 1, 1)
        binomial = float(np.average(p * (1 - p) / a, weights=a))
        noise.append(p * (1 - p))
        signal.append(observed - binomial)
    true_var = float(np.mean(signal))
    return float(np.mean(noise)) / true_var if true_var > 0 else math.inf


def _team_totals(db: duckdb.DuckDBPyConnection, raw: Path, year: int) -> dict[str, FloatArray]:
    _, team = _box_paths(raw, year)
    prefixes = "(" + ", ".join(_quote(p) for p in BOX_GAME_PREFIXES) + ")"
    data = db.execute(
        f"""
        SELECT CAST(opp_team_id AS BIGINT) AS id, sum(coalesce(ftm, 0)) ftm,
          sum(coalesce(fta, 0)) fta, sum(coalesce(fg3m, 0)) fg3m, sum(coalesce(fg3a, 0)) fg3a
        FROM read_parquet({_quote(str(team))})
        WHERE substr(lpad(CAST(game_id AS VARCHAR), 10, '0'), 1, 3) IN {prefixes}
        GROUP BY 1 ORDER BY 1
        """
    ).fetchnumpy()
    return {k: np.asarray(v, dtype=np.float64) for k, v in data.items() if k != "id"}


def stabilization(raw: Path) -> dict[str, float]:
    db = duckdb.connect()
    totals = [_team_totals(db, raw, y) for y in STABILIZATION_SEASONS]
    return {
        "ft": team_stabilization([t["ftm"] for t in totals], [t["fta"] for t in totals]),
        "fg3": team_stabilization([t["fg3m"] for t in totals], [t["fg3a"] for t in totals]),
    }


def _sql_x(x: float) -> str:
    return "NULL" if math.isinf(x) else repr(x)


SENSITIVITY_SQL = """
CREATE OR REPLACE TEMP TABLE league AS
SELECT year, sum(ftm) / sum(fta) AS ft, sum(fg3m) / sum(fg3a) AS fg3 FROM tgame GROUP BY year;
CREATE OR REPLACE TEMP TABLE ptot AS
SELECT year, id, sum(ftm) ftm, sum(fta) fta, sum(fg3m) fg3m, sum(fg3a) fg3a FROM pgame GROUP BY ALL;
CREATE OR REPLACE TEMP TABLE ttot AS
SELECT year, id, sum(ftm) ftm, sum(fta) fta, sum(fg3m) fg3m, sum(fg3a) fg3a FROM tgame GROUP BY ALL;
CREATE OR REPLACE TEMP TABLE pcum AS
SELECT id, game_date,
  sum(ftm) OVER w ftm, sum(fta) OVER w fta, sum(fg3m) OVER w fg3m, sum(fg3a) OVER w fg3a
FROM pgame WHERE year = {now} WINDOW w AS (PARTITION BY id ORDER BY game_date);
CREATE OR REPLACE TEMP TABLE tcum AS
SELECT id, game_date,
  sum(ftm) OVER w ftm, sum(fta) OVER w fta, sum(fg3m) OVER w fg3m, sum(fg3a) OVER w fg3a
FROM tgame WHERE year = {now} WINDOW w AS (PARTITION BY id ORDER BY game_date);
-- Model-row attempts per shooter and date, cumulative (inclusive; joined strictly before).
CREATE OR REPLACE TEMP TABLE mgame AS
SELECT shooter_id AS id, game_date,
  sum(made) FILTER (WHERE cls = 'ft') AS ftm, count(*) FILTER (WHERE cls = 'ft') AS fta,
  sum(made) FILTER (WHERE cls = 'fg3') AS fg3m, count(*) FILTER (WHERE cls = 'fg3') AS fg3a
FROM att GROUP BY ALL;
CREATE OR REPLACE TEMP TABLE mcum AS
SELECT id, game_date,
  sum(coalesce(ftm, 0)) OVER w ftm, sum(fta) OVER w fta,
  sum(coalesce(fg3m, 0)) OVER w fg3m, sum(fg3a) OVER w fg3a
FROM mgame WINDOW w AS (PARTITION BY id ORDER BY game_date);
CREATE OR REPLACE TEMP TABLE mtot AS
SELECT id, sum(coalesce(ftm, 0)) ftm, sum(fta) fta, sum(coalesce(fg3m, 0)) fg3m, sum(fg3a) fg3a
FROM mgame GROUP BY id;
CREATE OR REPLACE TEMP TABLE scored AS
WITH joined AS (
  SELECT b.*,
    CASE WHEN b.cls = 'ft' THEN {x_ft} ELSE {x_3p} END AS x,
    CASE WHEN b.cls = 'ft' THEN {tx_ft} ELSE {tx_3p} END AS tx,
    CASE WHEN b.cls = 'ft' THEN 1 ELSE 3 END AS value,
    CASE WHEN b.cls = 'ft' THEN ls.ft ELSE ls.fg3 END AS l_s,
    CASE WHEN b.cls = 'ft' THEN lp.ft ELSE lp.fg3 END AS l_p,
    coalesce(CASE WHEN b.cls = 'ft' THEN pp.ftm ELSE pp.fg3m END, 0) AS m_p,
    coalesce(CASE WHEN b.cls = 'ft' THEN pp.fta ELSE pp.fg3a END, 0) AS a_p,
    coalesce(CASE WHEN b.cls = 'ft' THEN pc.ftm ELSE pc.fg3m END, 0) AS m_b,
    coalesce(CASE WHEN b.cls = 'ft' THEN pc.fta ELSE pc.fg3a END, 0) AS a_b,
    coalesce(CASE WHEN b.cls = 'ft' THEN tp.ftm ELSE tp.fg3m END, 0) AS om_p,
    coalesce(CASE WHEN b.cls = 'ft' THEN tp.fta ELSE tp.fg3a END, 0) AS oa_p,
    coalesce(CASE WHEN b.cls = 'ft' THEN tc.ftm ELSE tc.fg3m END, 0) AS om_b,
    coalesce(CASE WHEN b.cls = 'ft' THEN tc.fta ELSE tc.fg3a END, 0) AS oa_b,
    coalesce(CASE WHEN b.cls = 'ft' THEN mc.ftm ELSE mc.fg3m END, 0) AS mm_b,
    coalesce(CASE WHEN b.cls = 'ft' THEN mc.fta ELSE mc.fg3a END, 0) AS ma_b,
    coalesce(CASE WHEN b.cls = 'ft' THEN mt.ftm ELSE mt.fg3m END, 0) AS mm_s,
    coalesce(CASE WHEN b.cls = 'ft' THEN mt.fta ELSE mt.fg3a END, 0) AS ma_s
  FROM att b
  JOIN league ls ON ls.year = {now}
  JOIN league lp ON lp.year = {prev}
  LEFT JOIN ptot pp ON pp.year = {prev} AND pp.id = b.shooter_id
  LEFT JOIN ttot tp ON tp.year = {prev} AND tp.id = CAST(b.defense_team_id AS BIGINT)
  LEFT JOIN mtot mt ON mt.id = b.shooter_id
  ASOF LEFT JOIN pcum pc ON pc.id = b.shooter_id AND b.game_date > pc.game_date
  ASOF LEFT JOIN tcum tc ON tc.id = CAST(b.defense_team_id AS BIGINT)
    AND b.game_date > tc.game_date
  ASOF LEFT JOIN mcum mc ON mc.id = b.shooter_id AND b.game_date > mc.game_date
)
SELECT game_id, stream_revision, possession_seq, value, made,
  (m_b + x * ((m_p + x * l_p) / (a_p + x))) / (a_b + x) AS p_shooter_asof,
  (om_b + x * ((om_p + x * l_p) / (oa_p + x))) / (oa_b + x) AS p_team_asof,
  CASE WHEN tx IS NULL THEN l_p
       ELSE (om_b + tx * ((om_p + tx * l_p) / (oa_p + tx))) / (oa_b + tx) END AS p_team_teamx_asof,
  (mm_b + x * ((m_p + x * l_p) / (a_p + x))) / (ma_b + x) AS p_shooter_modelrow_asof,
  CASE WHEN ma_s > 0 THEN mm_s / ma_s ELSE l_s END AS p_shooter_modelrow_season
FROM joined;
"""


def build_season(
    db: duckdb.DuckDBPyConnection,
    raw: Path,
    luck: Path,
    receipt: dict[str, Any],
    team_x: dict[str, float],
    out: Path,
) -> dict[str, Any]:
    year, label = int(receipt["season_start_year"]), str(receipt["label"])
    attempts = luck / receipt["attempts_output"]
    possessions = luck / receipt["output"]
    _verify(attempts, receipt["attempts_output_sha256"])
    _verify(possessions, receipt["output_sha256"])
    player_now, team_now = _box_paths(raw, year)
    player_prev, team_prev = _box_paths(raw, year - 1)
    values = {
        "now": year,
        "prev": year - 1,
        "x_ft": repr(X_FT),
        "x_3p": repr(X_3P),
        "tx_ft": _sql_x(team_x["ft"]),
        "tx_3p": _sql_x(team_x["fg3"]),
        "prefixes": "(" + ", ".join(_quote(p) for p in BOX_GAME_PREFIXES) + ")",
        "player_now": _quote(str(player_now)),
        "player_prev": _quote(str(player_prev)),
        "team_now": _quote(str(team_now)),
        "team_prev": _quote(str(team_prev)),
    }
    db.execute(
        f"CREATE OR REPLACE TEMP TABLE att AS SELECT * FROM read_parquet({_quote(str(attempts))})"
    )
    _script(db, BOX_SQL.format(**values))
    _script(db, SENSITIVITY_SQL.format(**values))
    names = (*CHECKED, *COLUMNS)
    sums = ",\n  ".join(
        f"l.model_points + coalesce(sum(s.value * (s.p_{n} - s.made) ORDER BY s.value, s.made, "
        f"s.p_{n}), 0) AS adj_{n}"
        for n in names
    )
    db.execute(
        f"""
        CREATE OR REPLACE TEMP TABLE result AS
        SELECT l.game_id, l.stream_revision, l.possession_seq, l.offense_team_id,
          l.defense_team_id, l.season_type, l.model_points, l.adj_shooter_asof AS ref_shooter_asof,
          l.adj_team_asof AS ref_team_asof, l.adj_shooter_season AS ref_shooter_season, {sums}
        FROM read_parquet({_quote(str(possessions))}) l
        LEFT JOIN scored s USING (game_id, stream_revision, possession_seq)
        GROUP BY l.game_id, l.stream_revision, l.possession_seq, l.offense_team_id,
          l.defense_team_id, l.season_type, l.model_points, l.adj_shooter_asof, l.adj_team_asof,
          l.adj_shooter_season
        ORDER BY l.game_id, l.stream_revision, l.possession_seq
        """
    )
    worst = db.execute(
        "SELECT max(abs(adj_shooter_asof - ref_shooter_asof)), "
        "max(abs(adj_team_asof - ref_team_asof)) FROM result"
    ).fetchone()
    assert worst is not None
    missing = db.execute(
        "SELECT count(*) FROM result WHERE adj_shooter_asof IS NULL OR adj_team_asof IS NULL "
        "OR ref_shooter_asof IS NULL OR ref_team_asof IS NULL"
    ).fetchone()
    if missing is None or missing[0]:
        raise ValueError(f"{label}: {missing} rebuilt or #314 values are missing")
    if max(float(worst[0] or 0), float(worst[1] or 0)) > 1e-9:
        raise ValueError(f"{label}: rebuilt #314 columns differ from the build by {worst}")
    target = out / f"{label}.parquet"
    keep = ", ".join(f"adj_{n}" for n in COLUMNS)
    db.execute(
        f"COPY (SELECT game_id, stream_revision, possession_seq, {keep} FROM result "
        f"ORDER BY game_id, stream_revision, possession_seq) TO {_quote(str(target))} "
        "(FORMAT parquet)"
    )
    # Level shift by offense team (regular season, per 100): season-rate vs model-row p̂.
    shift = db.execute(
        """
        SELECT stddev_pop(a), avg(a), stddev_pop(b), avg(b) FROM (
          SELECT offense_team_id, 100 * avg(ref_shooter_season - model_points) AS a,
            100 * avg(adj_shooter_modelrow_season - model_points) AS b
          FROM result WHERE season_type = 'regular' GROUP BY 1)
        """
    ).fetchone()
    assert shift is not None
    return {
        "label": label,
        "output": target.name,
        "output_sha256": _sha256(target),
        "rows": int(db.execute("SELECT count(*) FROM result").fetchone()[0]),  # type: ignore[index]
        "max_rebuild_error": [float(worst[0] or 0), float(worst[1] or 0)],
        "team_level_shift_per_100": {
            "shooter_season": {"mean": round(shift[1], 4), "sd": round(shift[0], 4)},
            "shooter_modelrow_season": {"mean": round(shift[3], 4), "sd": round(shift[2], 4)},
        },
    }


def run(data_root: Path, out: Path) -> dict[str, Any]:
    if out.exists():
        raise FileExistsError(f"{out} exists; each build uses a new output directory")
    raw = data_root / "raw"
    luck = data_root.parent / rapm.LUCK_BUILD
    _verify(luck / "manifest.json", rapm.LUCK_MANIFEST_SHA256)
    receipts = json.loads((luck / "manifest.json").read_bytes())["seasons"]
    wanted = {s.label for s in season_sources()}
    team_x = stabilization(raw)
    staging = out.with_name(out.name + ".partial")
    staging.mkdir(parents=True)
    db = duckdb.connect()
    db.execute(f"SET temp_directory = {_quote(str(staging / 'duckdb-temp'))}")
    seasons = [
        build_season(db, raw, luck, r, team_x, staging) for r in receipts if r["label"] in wanted
    ]
    manifest = {
        "contract": CONTRACT,
        "code_sha256": _sha256(Path(__file__)),
        "luck_manifest_sha256": rapm.LUCK_MANIFEST_SHA256,
        "stabilization_seasons": list(STABILIZATION_SEASONS),
        "team_x": {k: (None if math.isinf(v) else round(v, 2)) for k, v in team_x.items()},
        "player_x": {"ft": X_FT, "fg3": X_3P},
        "columns": list(COLUMNS),
        "seasons": seasons,
    }
    (staging / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    temp = staging / "duckdb-temp"
    if temp.exists():
        for leftover in temp.iterdir():
            leftover.unlink()
        temp.rmdir()
    staging.rename(out)
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, default=Path("data"))
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    run(args.data_root, args.out)


if __name__ == "__main__":
    main()
