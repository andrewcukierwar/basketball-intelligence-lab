"""Agreement audit: descriptive BPM 2.0 vs a manually checked Basketball-Reference sample (#339).

Usage:
    uv run python scripts/bpm_manual_audit.py AUDIT.csv BUILD_DIR OUT.json [--show]

``AUDIT.csv`` is the maintainer-supplied table, kept private under ``data/``. It is never
committed, and only aggregate statistics go to ``OUT.json``. ``--show`` prints player-level rows
to the terminal for diagnosis and saves none of them. This is an agreement diagnostic only: no BPM
parameter is fitted, selected or changed against the published values.

Joins (``bpm2`` arm, season clock):
- ``single_team`` and ``multi_team_total`` rows join the season file (possession-weighted over
  stints; VORP summed over stints).
- ``multi_team_stint`` rows join the stint file on the NBA team id of the Basketball-Reference
  team code. Stint VORP = (BPM + 2.0) x share x team games / 82, as in ``rating.py``.

Attribution diagnostic. The only usage-scaled unknown in the formula is the adjusted-points
baseline B (spec §3.5): a change dB moves raw BPM by 0.860 * TSA100 * dB and raw OBPM by
0.605 * TSA100 * dB, and the team adjustment then subtracts the team's share-weighted mean. So
a B difference predicts ``diff = k * x`` with ``x = TSA100 - team TSA per 100 player-possessions``
and the same dB from BPM and OBPM. The script reports the through-origin slope, R² and the
implied dB for each, as attribution evidence only. The implied dB is never adopted.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import duckdb
import numpy as np

from bil.models.bpm import spec
from bil.models.lebron.luck import _box_paths

# Basketball-Reference team codes -> NBA franchise ids (stable across relocations and renames).
BREF_TEAM_IDS = {
    "ATL": 1610612737, "BOS": 1610612738, "CLE": 1610612739, "NOH": 1610612740,
    "NOK": 1610612740, "NOP": 1610612740, "CHI": 1610612741, "DAL": 1610612742,
    "DEN": 1610612743, "GSW": 1610612744, "HOU": 1610612745, "LAC": 1610612746,
    "LAL": 1610612747, "MIA": 1610612748, "MIL": 1610612749, "MIN": 1610612750,
    "NJN": 1610612751, "BRK": 1610612751, "NYK": 1610612752, "ORL": 1610612753,
    "IND": 1610612754, "PHI": 1610612755, "PHO": 1610612756, "POR": 1610612757,
    "SAC": 1610612758, "SAS": 1610612759, "SEA": 1610612760, "OKC": 1610612760,
    "TOR": 1610612761, "UTA": 1610612762, "MEM": 1610612763, "WAS": 1610612764,
    "DET": 1610612765, "CHA": 1610612766, "CHO": 1610612766,
}  # fmt: skip

REGULAR = "substr(lpad(game_id::VARCHAR, 10, '0'), 1, 3) = '002'"  # as rating.BOX_SQL
METRICS = ("bpm", "obpm", "dbpm", "vorp")
CLEAN_MINUTES = 1000
THRESHOLD = 0.3
ADJ_PTS = {"bpm": 0.860, "obpm": 0.605}  # spec.BPM / OBPM adj_pts coefficients


def _box(db: duckdb.DuckDBPyConnection, raw: Path, years: list[int]) -> None:
    """``box(season, team, player, tsa, poss)`` and ``team(season, team, games, tsa, pposs)``."""
    w = spec.FTA_WEIGHT
    db.execute(
        "CREATE TABLE box (season INT, team BIGINT, player BIGINT, tsa DOUBLE, poss DOUBLE);"
        "CREATE TABLE team (season INT, team BIGINT, games DOUBLE, tsa DOUBLE)"
    )
    for y in years:
        player, team = _box_paths(raw, y)
        db.execute(
            f"INSERT INTO box SELECT {y}, team_id, player_id, sum(fga + {w} * fta), "
            f"sum(coalesce(poss, 0)) FROM read_parquet('{player}') "
            f"WHERE {REGULAR} AND coalesce(min, 0) > 0 GROUP BY ALL"
        )
        db.execute(
            f"INSERT INTO team SELECT {y}, team_id, count(DISTINCT game_id), "
            f"sum(fga + {w} * fta) FROM read_parquet('{team}') WHERE {REGULAR} GROUP BY ALL"
        )


def _xs(db: duckdb.DuckDBPyConnection, stint: str) -> None:
    """Use the audited build's own stint possessions, so x matches its possession definition."""
    db.execute(
        f"UPDATE box SET poss = s.poss FROM (SELECT season, team, player, poss "
        f"FROM read_parquet('{stint}') WHERE arm = 'bpm2') s "
        "WHERE s.season = box.season AND s.team = box.team AND s.player = box.player"
    )
    db.execute(
        "CREATE TABLE xs AS SELECT b.season, b.team, b.player, b.poss, t.games, "
        "100 * b.tsa / nullif(b.poss, 0) - 100 * t.tsa / sum(b.poss) OVER "
        "(PARTITION BY b.season, b.team) AS x FROM box b JOIN team t USING (season, team)"
    )


def _load(csv: Path, build: Path, raw: Path) -> list[dict[str, Any]]:
    db = duckdb.connect()
    db.execute(f"CREATE TABLE a AS SELECT * FROM read_csv_auto('{csv}', header=true)")
    teams = ", ".join(f"('{k}', {v})" for k, v in BREF_TEAM_IDS.items())
    db.execute(f"CREATE TABLE tm(code VARCHAR, team BIGINT); INSERT INTO tm VALUES {teams}")
    years = [int(r[0]) for r in db.execute("SELECT DISTINCT season_year FROM a").fetchall()]
    _box(db, raw, years)
    season = str(build / "*.season.parquet")
    stint = str(build / "*.season.stint.parquet")
    _xs(db, stint)
    sql = f"""
    WITH t AS (
      SELECT t.season, t.team, t.player, t.mp, t.g, t.share, t.pre_bpm bpm, t.pre_obpm obpm,
        t.pre_bpm - t.pre_obpm dbpm, (t.pre_bpm + 2.0) * t.share * x.games / 82.0 vorp,
        t.poss, x.x, t.position
      FROM read_parquet('{stint}') t JOIN xs x USING (season, team, player)
      WHERE t.arm = 'bpm2'
    ), s AS (
      SELECT s.season, s.player, s.mp, s.g, s.bpm2_bpm bpm, s.bpm2_obpm obpm,
        s.bpm2_dbpm dbpm, s.bpm2_vorp vorp, s.pts_shift_fit, s.position,
        sum(t.poss * t.x) / sum(t.poss) x, 100 * sum(b.tsa) / sum(b.poss) tsa100
      FROM read_parquet('{season}') s
      JOIN t USING (season, player) JOIN box b USING (season, team, player)
      GROUP BY ALL
    )
    SELECT a.*,
      coalesce(s.mp, t.mp) bil_mp, coalesce(s.bpm, t.bpm) bil_bpm,
      coalesce(s.obpm, t.obpm) bil_obpm, coalesce(s.dbpm, t.dbpm) bil_dbpm,
      coalesce(s.vorp, t.vorp) bil_vorp, coalesce(s.x, t.x) x, s.pts_shift_fit, s.tsa100,
      coalesce(s.position, t.position) position
    FROM a
    LEFT JOIN tm ON tm.code = a.team
    LEFT JOIN s ON a.row_type <> 'multi_team_stint' AND s.season = a.season_year
      AND s.player = a.player_id
    LEFT JOIN t ON a.row_type = 'multi_team_stint' AND t.season = a.season_year
      AND t.player = a.player_id AND t.team = tm.team
    ORDER BY a.season_year, a.player_id, a.row_type, a.team
    """
    check = db.execute(f"""
    WITH t AS (
      SELECT t.season, t.player, sum((t.pre_bpm + 2.0) * t.share * x.games / 82.0) v
      FROM read_parquet('{stint}') t JOIN xs x USING (season, team, player)
      WHERE t.arm = 'bpm2' AND (t.season, t.player) IN (SELECT (season_year, player_id) FROM a)
      GROUP BY ALL
    )
    SELECT coalesce(max(abs(t.v - s.bpm2_vorp)), 0) FROM t
    JOIN read_parquet('{season}') s USING (season, player)""").fetchone()
    if check is None or check[0] > 1e-6:
        raise RuntimeError(f"stint VORP does not sum to season VORP: {check}")
    cur = db.execute(sql)
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, r, strict=True)) for r in cur.fetchall()]


def _stats(rows: list[dict[str, Any]], metric: str) -> dict[str, Any]:
    pairs = [(float(r[f"bil_{metric}"]), float(r[f"bref_{metric}"])) for r in rows]
    if not pairs:
        return {"n": 0}
    bil, ref = (np.array(v) for v in zip(*pairs, strict=True))
    d = bil - ref
    out: dict[str, Any] = {
        "n": len(pairs),
        "mae": round(float(np.mean(np.abs(d))), 3),
        "mean_diff_bil_minus_bref": round(float(np.mean(d)), 3),
        "max_abs_diff": round(float(np.max(np.abs(d))), 3),
        "share_abs_diff_gt_0_3": round(float(np.mean(np.abs(d) > THRESHOLD)), 3),
    }
    if len(pairs) > 2:
        out["corr"] = round(float(np.corrcoef(bil, ref)[0, 1]), 4)
    return out


def _attribution(rows: list[dict[str, Any]], metric: str) -> dict[str, Any]:
    x = np.array([float(r["x"]) for r in rows])
    d = np.array([float(r[f"bil_{metric}"]) - float(r[f"bref_{metric}"]) for r in rows])
    k = float(x @ d / (x @ x))
    resid = d - k * x
    pos = np.array([float(r["position"]) for r in rows])
    out: dict[str, Any] = {
        "n": len(rows),
        "corr_diff_x": round(float(np.corrcoef(d, x)[0, 1]), 3),
        "slope_through_origin": round(k, 4),
        "r2_uncentered": round(1.0 - float(resid @ resid) / float(d @ d), 3),
        "mae_before": round(float(np.mean(np.abs(d))), 3),
        "mae_after_removing_slope_term": round(float(np.mean(np.abs(resid))), 3),
        "share_resid_gt_0_3": round(float(np.mean(np.abs(resid) > THRESHOLD)), 3),
        "mean_resid": round(float(np.mean(resid)), 3),
        "mean_resid_by_position": {
            band: round(float(np.mean(resid[m])), 3) if m.any() else None
            for band, m in (
                ("pos_lt_2_5", pos < 2.5),
                ("pos_2_5_to_3_5", (pos >= 2.5) & (pos < 3.5)),
                ("pos_ge_3_5", pos >= 3.5),
            )
        },
    }
    if metric in ADJ_PTS:
        out["implied_delta_b_bil_minus_bref"] = round(k / ADJ_PTS[metric], 4)
    return out


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("csv", type=Path)
    p.add_argument("build", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--raw", type=Path, default=Path("data/raw"))
    p.add_argument("--show", action="store_true")
    a = p.parse_args()
    rows = _load(a.csv, a.build, a.raw)
    matched = [r for r in rows if r["bil_bpm"] is not None]
    for r in matched:
        r["mp_diff"] = float(r["bil_mp"]) - float(r["mp"])
    clean = [
        r
        for r in matched
        if r["row_type"] == "single_team"
        and float(r["mp"]) >= CLEAN_MINUTES
        and abs(r["mp_diff"]) <= 0.01 * float(r["mp"]) + 5
    ]
    strata = {
        "all": matched,
        "single_team": [r for r in matched if r["row_type"] == "single_team"],
        "multi_team_total": [r for r in matched if r["row_type"] == "multi_team_total"],
        "multi_team_stint": [r for r in matched if r["row_type"] == "multi_team_stint"],
        "clean_full_season": clean,
        "single_team_under_1000_min": [
            r for r in matched if r["row_type"] == "single_team" and float(r["mp"]) < CLEAN_MINUTES
        ],
    }
    manifest = json.loads((a.build / "manifest.json").read_text())
    out: dict[str, Any] = {
        "issue": 339,
        "build": {"contract": manifest["contract"], "git_commit": manifest["git_commit"]},
        "b_fit": manifest["b_fit"],
        "arm": "bpm2",
        "clock": "season",
        "source": "Basketball-Reference.com (Sports Reference LLC), maintainer-checked sample",
        "rows": len(rows),
        "matched": len(matched),
        "players": len({r["player_id"] for r in rows}),
        "seasons": len({r["season_year"] for r in rows}),
        "clean_definition": (
            f"single_team, B-Ref MP >= {CLEAN_MINUTES}, |BIL MP - B-Ref MP| <= 1% + 5"
        ),
        "threshold_pts_per_100": THRESHOLD,
        "strata": {k: {m: _stats(v, m) for m in METRICS} for k, v in strata.items()},
        "minutes_mean_abs_diff": {
            k: round(float(np.mean([abs(r["mp_diff"]) for r in v])), 2) for k, v in strata.items()
        },
        "attribution_clean": {m: _attribution(clean, m) for m in ("bpm", "obpm", "dbpm")},
    }
    out["minutes_max_abs_diff_all"] = round(max(abs(r["mp_diff"]) for r in matched), 1)
    a.out.write_text(json.dumps(out, indent=1, sort_keys=True) + "\n")
    print(json.dumps({k: out[k] for k in ("matched", "attribution_clean")}, indent=1))
    print(json.dumps(out["strata"]["clean_full_season"], indent=1))
    if a.show:
        for r in matched:
            print(
                r["season"], r["player_name"][:18].ljust(18), r["team"], r["row_type"][:6],
                f"x={r['x']:.1f}", f"shift={r['pts_shift_fit']}", f"tsa100={r['tsa100']}",
                *(
                    f"{m}:{r[f'bref_{m}']}/{round(r[f'bil_{m}'], 2)}"
                    for m in METRICS
                ),
            )  # fmt: skip


if __name__ == "__main__":
    main()
