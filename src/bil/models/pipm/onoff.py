"""Player-level luck-adjusted On/Off and AVG for PIPM (#330, spec §3.1-§3.2, §3.5, §3.8, §4).

For every player-team stint, and for each clock, this computes:

- O-On/Off, D-On/Off, O-AVG and D-AVG from S6's player-level luck adjustment;
- the same four components without the adjustment (``raw``);
- player-level values: possession-weighted means over stints, with MP and the S5 factor
  sqrt(MP / 3936).

Clocks: ``season`` (descriptive), ``half0`` and ``half1`` (even and odd game ids, for split-half
stability) and ``asof``. ``asof`` gives one state per regular-season game date d, from games
strictly before d. Rates are pooled over owned attempts on canonical model rows. On the as-of
clock they are padded with S7's X toward the prior season's box-log rates, which are themselves
padded toward the prior-season league rate.

Inputs are read-only: the canonical model rows, #314's ``lebron-luck-v4`` attempts and the pinned
box logs. Nothing under ``bil.models.lebron`` is modified.
"""

from __future__ import annotations

import argparse
import json
import math
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import duckdb

from bil.models.lebron.luck import (
    X_3P,
    X_FT,
    SeasonSource,
    _box_paths,
    _quote,
    _sha256,
    _verified_tables,
    _verify,
    season_sources,
)

CONTRACT = "pipm-onoff-issue-330-v1"
LUCK_BUILD = Path("processed/lebron-luck-v4")
LUCK_MANIFEST_SHA256 = "82a04180b8eed575c18aa0653b048ad5bc5628a2c982e084aba68a8926f9f347"
FULL_MINUTES = 3936.0  # 48 minutes x 82 games (S5)
DESCRIPTIVE_CUTOFF = "9999-12-31"
COMPONENTS = ("o_onoff", "d_onoff", "o_avg", "d_avg")
CLOCKS = ("season", "half0", "half1", "asof")
MIN_STABILITY_POSS = 1000  # S6's ">1,000 total possessions" for its 2017-18 tables
MIN_HALF_POSS = 500
DEVELOPMENT_END = 2022  # seasons starting 2022 or earlier end before 2023-07-01

# --- Inputs ------------------------------------------------------------------------------------
# Every builder writes the same temp tables, which the SQL below consumes:
#   rows(game_id, gdate, off_team, def_team, off_ids, def_ids, pts, parity)
#   att(gdate, off_team, def_team, shooter, cls, made, off_ids, def_ids, parity)
#   mins(team, player, gdate, mp, parity)
#   prior(team, ft_own, fg3_own, ft_opp, fg3_opp) and prior_league(ft, fg3)

ROWS_SQL = """
CREATE OR REPLACE TEMP TABLE rows AS
SELECT game_id, stream_revision, possession_seq, game_date::DATE AS gdate,
       offense_team_id::BIGINT AS off_team, defense_team_id::BIGINT AS def_team,
       offense_player_ids::BIGINT[] AS off_ids,
       defense_player_ids::BIGINT[] AS def_ids,
       model_points::DOUBLE AS pts, (game_id::BIGINT % 2)::INTEGER AS parity
FROM read_parquet({model_row})
WHERE season_type = 'regular';
CREATE OR REPLACE TEMP TABLE att AS
SELECT r.gdate, r.off_team, r.def_team, a.shooter_id::BIGINT AS shooter, a.cls,
       a.made::INTEGER AS made, r.off_ids, r.def_ids, r.parity
FROM read_parquet({attempts}) a
JOIN rows r USING (game_id, stream_revision, possession_seq)
WHERE a.cls IN ('ft', 'fg3');
CREATE OR REPLACE TEMP TABLE mins AS
SELECT team_id::BIGINT AS team, player_id::BIGINT AS player, game_date::DATE AS gdate,
       max(coalesce(min, 0))::DOUBLE AS mp, (game_id::BIGINT % 2)::INTEGER AS parity
FROM read_parquet({player_box})
WHERE substr(lpad(game_id::VARCHAR, 10, '0'), 1, 3) = '002'
GROUP BY team, player, gdate, game_id;
"""

PRIOR_SQL = """
CREATE OR REPLACE TEMP TABLE tbox AS
SELECT team_id::BIGINT AS team, opp_team_id::BIGINT AS opp,
       ftm::DOUBLE AS ftm, fta::DOUBLE AS fta, fg3m::DOUBLE AS fg3m, fg3a::DOUBLE AS fg3a
FROM read_parquet({team_box})
WHERE substr(lpad(game_id::VARCHAR, 10, '0'), 1, 3) = '002';
CREATE OR REPLACE TEMP TABLE prior_league AS
SELECT sum(ftm) / sum(fta) AS ft, sum(fg3m) / sum(fg3a) AS fg3 FROM tbox;
CREATE OR REPLACE TEMP TABLE prior AS
WITH own AS (SELECT team, sum(ftm) ftm, sum(fta) fta, sum(fg3m) fg3m, sum(fg3a) fg3a
             FROM tbox GROUP BY team),
     opp AS (SELECT opp AS team, sum(ftm) ftm, sum(fta) fta, sum(fg3m) fg3m, sum(fg3a) fg3a
             FROM tbox GROUP BY opp)
SELECT own.team,
       (own.ftm + {xft} * l.ft) / (own.fta + {xft}) AS ft_own,
       (own.fg3m + {x3} * l.fg3) / (own.fg3a + {x3}) AS fg3_own,
       (opp.ftm + {xft} * l.ft) / (opp.fta + {xft}) AS ft_opp,
       (opp.fg3m + {x3} * l.fg3) / (opp.fg3a + {x3}) AS fg3_opp
FROM own JOIN opp USING (team), prior_league l;
"""

# --- Daily counts and states -------------------------------------------------------------------

DAILY_SQL = """
CREATE OR REPLACE TEMP TABLE d_on AS
WITH p AS (SELECT gdate, off_team AS team, unnest(off_ids) AS player, pts FROM rows_v),
     a AS (SELECT gdate, off_team AS team, unnest(off_ids) AS player, shooter, cls, made
           FROM att_v)
SELECT team, player, gdate, sum(poss) AS poss, sum(pts) AS pts, sum(tm_fta) AS tm_fta,
       sum(tm_ftm) AS tm_ftm, sum(tm_3a) AS tm_3a, sum(tm_3m) AS tm_3m
FROM (SELECT team, player, gdate, 1.0::DOUBLE AS poss, pts, 0.0::DOUBLE tm_fta, 0.0::DOUBLE tm_ftm, 0.0::DOUBLE tm_3a, 0.0::DOUBLE tm_3m
      FROM p
      UNION ALL
      SELECT team, player, gdate, 0.0::DOUBLE, 0.0::DOUBLE,
             (cls = 'ft')::DOUBLE, (cls = 'ft' AND made = 1)::DOUBLE,
             (cls = 'fg3')::DOUBLE, (cls = 'fg3' AND made = 1)::DOUBLE
      FROM a WHERE shooter IS DISTINCT FROM player)
GROUP BY ALL;
CREATE OR REPLACE TEMP TABLE d_don AS
WITH p AS (SELECT gdate, def_team AS team, unnest(def_ids) AS player, pts FROM rows_v),
     a AS (SELECT gdate, def_team AS team, unnest(def_ids) AS player, cls, made FROM att_v)
SELECT team, player, gdate, sum(poss) AS dposs, sum(pts) AS dpts, sum(op_fta) AS op_fta,
       sum(op_ftm) AS op_ftm, sum(op_3a) AS op_3a, sum(op_3m) AS op_3m
FROM (SELECT team, player, gdate, 1.0::DOUBLE AS poss, pts, 0.0::DOUBLE op_fta, 0.0::DOUBLE op_ftm, 0.0::DOUBLE op_3a, 0.0::DOUBLE op_3m
      FROM p
      UNION ALL
      SELECT team, player, gdate, 0.0::DOUBLE, 0.0::DOUBLE,
             (cls = 'ft')::DOUBLE, (cls = 'ft' AND made = 1)::DOUBLE,
             (cls = 'fg3')::DOUBLE, (cls = 'fg3' AND made = 1)::DOUBLE
      FROM a)
GROUP BY ALL;
CREATE OR REPLACE TEMP TABLE d_team AS
SELECT team, gdate, sum(poss) poss, sum(pts) pts, sum(fta) fta, sum(ftm) ftm, sum(f3a) f3a,
       sum(f3m) f3m, sum(dposs) dposs, sum(dpts) dpts, sum(ofta) ofta, sum(oftm) oftm,
       sum(of3a) of3a, sum(of3m) of3m
FROM (SELECT off_team AS team, gdate, 1.0::DOUBLE poss, pts, 0.0::DOUBLE fta, 0.0::DOUBLE ftm, 0.0::DOUBLE f3a, 0.0::DOUBLE f3m,
             0.0::DOUBLE dposs, 0.0::DOUBLE dpts, 0.0::DOUBLE ofta, 0.0::DOUBLE oftm, 0.0::DOUBLE of3a, 0.0::DOUBLE of3m FROM rows_v
      UNION ALL
      SELECT def_team, gdate, 0.0::DOUBLE, 0.0::DOUBLE, 0.0::DOUBLE, 0.0::DOUBLE, 0.0::DOUBLE,
             0.0::DOUBLE, 1.0::DOUBLE, pts, 0.0::DOUBLE, 0.0::DOUBLE, 0.0::DOUBLE, 0.0::DOUBLE
      FROM rows_v
      UNION ALL
      SELECT off_team, gdate, 0, 0, (cls = 'ft')::DOUBLE, (cls = 'ft' AND made = 1)::DOUBLE,
             (cls = 'fg3')::DOUBLE, (cls = 'fg3' AND made = 1)::DOUBLE, 0, 0, 0, 0, 0, 0
      FROM att_v
      UNION ALL
      SELECT def_team, gdate, 0, 0, 0, 0, 0, 0, 0, 0,
             (cls = 'ft')::DOUBLE, (cls = 'ft' AND made = 1)::DOUBLE,
             (cls = 'fg3')::DOUBLE, (cls = 'fg3' AND made = 1)::DOUBLE
      FROM att_v)
GROUP BY ALL;
CREATE OR REPLACE TEMP TABLE d_own AS
SELECT off_team AS team, shooter AS player, gdate,
       sum((cls = 'ft')::DOUBLE) AS fta, sum((cls = 'ft' AND made = 1)::DOUBLE) AS ftm,
       sum((cls = 'fg3')::DOUBLE) AS f3a, sum((cls = 'fg3' AND made = 1)::DOUBLE) AS f3m
FROM att_v WHERE shooter IS NOT NULL GROUP BY ALL;
CREATE OR REPLACE TEMP TABLE d_lg AS
SELECT gdate, count(*)::DOUBLE AS poss, sum(pts) AS pts FROM rows_v GROUP BY ALL;
"""

STATE_SQL = """
CREATE OR REPLACE TEMP TABLE s_on AS
SELECT c.cutoff, d.team, d.player, sum(poss) poss, sum(pts) pts, sum(tm_fta) tm_fta,
       sum(tm_ftm) tm_ftm, sum(tm_3a) tm_3a, sum(tm_3m) tm_3m
FROM cutoffs c JOIN d_on d ON d.gdate < c.cutoff GROUP BY ALL;
CREATE OR REPLACE TEMP TABLE s_don AS
SELECT c.cutoff, d.team, d.player, sum(dposs) dposs, sum(dpts) dpts, sum(op_fta) op_fta,
       sum(op_ftm) op_ftm, sum(op_3a) op_3a, sum(op_3m) op_3m
FROM cutoffs c JOIN d_don d ON d.gdate < c.cutoff GROUP BY ALL;
CREATE OR REPLACE TEMP TABLE s_mp AS
SELECT c.cutoff, d.team, d.player, sum(mp) mp
FROM cutoffs c JOIN mins_v d ON d.gdate < c.cutoff GROUP BY ALL;
CREATE OR REPLACE TEMP TABLE s_team AS
SELECT c.cutoff, d.team, sum(poss) t_poss, sum(pts) t_pts, sum(fta) t_fta, sum(ftm) t_ftm,
       sum(f3a) t_3a, sum(f3m) t_3m, sum(dposs) t_dposs, sum(dpts) t_dpts, sum(ofta) t_ofta,
       sum(oftm) t_oftm, sum(of3a) t_of3a, sum(of3m) t_of3m
FROM cutoffs c JOIN d_team d ON d.gdate < c.cutoff GROUP BY ALL;
CREATE OR REPLACE TEMP TABLE s_own AS
SELECT c.cutoff, d.team, d.player, sum(fta) own_fta, sum(ftm) own_ftm, sum(f3a) own_3a,
       sum(f3m) own_3m
FROM cutoffs c JOIN d_own d ON d.gdate < c.cutoff GROUP BY ALL;
CREATE OR REPLACE TEMP TABLE s_lg AS
SELECT c.cutoff, sum(pts) lg_pts, sum(poss) lg_poss
FROM cutoffs c JOIN d_lg d ON d.gdate < c.cutoff GROUP BY ALL;
CREATE OR REPLACE TEMP TABLE state AS
WITH k AS (SELECT cutoff, team, player FROM s_on UNION SELECT cutoff, team, player FROM s_don)
SELECT k.cutoff, k.team, k.player,
       coalesce(o.poss, 0) poss, coalesce(o.pts, 0) pts, coalesce(o.tm_fta, 0) tm_fta,
       coalesce(o.tm_ftm, 0) tm_ftm, coalesce(o.tm_3a, 0) tm_3a, coalesce(o.tm_3m, 0) tm_3m,
       coalesce(d.dposs, 0) dposs, coalesce(d.dpts, 0) dpts, coalesce(d.op_fta, 0) op_fta,
       coalesce(d.op_ftm, 0) op_ftm, coalesce(d.op_3a, 0) op_3a, coalesce(d.op_3m, 0) op_3m,
       coalesce(m.mp, 0) mp, coalesce(w.own_fta, 0) own_fta, coalesce(w.own_ftm, 0) own_ftm,
       coalesce(w.own_3a, 0) own_3a, coalesce(w.own_3m, 0) own_3m,
       t.t_poss, t.t_pts, t.t_fta, t.t_ftm, t.t_3a, t.t_3m, t.t_dposs, t.t_dpts, t.t_ofta,
       t.t_oftm, t.t_of3a, t.t_of3m, l.lg_pts, l.lg_poss,
       coalesce(pr.ft_own, pl.ft) pr_ft_own, coalesce(pr.fg3_own, pl.fg3) pr_3_own,
       coalesce(pr.ft_opp, pl.ft) pr_ft_opp, coalesce(pr.fg3_opp, pl.fg3) pr_3_opp
FROM k
LEFT JOIN s_on o USING (cutoff, team, player)
LEFT JOIN s_don d USING (cutoff, team, player)
LEFT JOIN s_mp m USING (cutoff, team, player)
LEFT JOIN s_own w USING (cutoff, team, player)
JOIN s_team t USING (cutoff, team)
JOIN s_lg l USING (cutoff)
LEFT JOIN prior pr USING (team)
CROSS JOIN prior_league pl;
"""

# S6 arithmetic on a ``state`` table. {xft} and {x3} are 0 on season clocks (no padding).
COMPONENT_SQL = """
CREATE OR REPLACE TEMP TABLE stint AS
WITH r AS (
  SELECT *,
    t_fta - own_fta AS pool_fta, t_3a - own_3a AS pool_3a,
    (t_ftm - own_ftm + {xft} * pr_ft_own) / nullif(t_fta - own_fta + {xft}, 0) AS p_ft_tm,
    (t_3m - own_3m + {x3} * pr_3_own) / nullif(t_3a - own_3a + {x3}, 0) AS p_3_pool,
    (t_oftm + {xft} * pr_ft_opp) / nullif(t_ofta + {xft}, 0) AS p_ft_opp,
    (t_of3m + {x3} * pr_3_opp) / nullif(t_of3a + {x3}, 0) AS p_3_opp,
    100.0 * lg_pts / lg_poss AS lg_rtg
  FROM state
), a AS (
  SELECT *,
    (tm_3m + (t_3a - own_3a) * p_3_pool) / nullif(tm_3a + (t_3a - own_3a), 0) AS p_tilde,
    coalesce(tm_fta * p_ft_tm - tm_ftm, 0) AS adj_o_ft,
    coalesce(op_fta * p_ft_opp - op_ftm, 0) AS adj_d_ft,
    coalesce(3 * (op_3a * p_3_opp - op_3m), 0) AS adj_d_3
  FROM r
), b AS (
  SELECT *, coalesce(3 * (tm_3a * p_tilde - tm_3m), 0) AS adj_o_3 FROM a
), c AS (
  SELECT *, pts + adj_o_ft + adj_o_3 AS adj_pts, dpts + adj_d_ft + adj_d_3 AS adj_dpts FROM b
)
SELECT cutoff, team, player, poss, dposs, mp, pts, dpts, adj_pts, adj_dpts,
  adj_o_ft, adj_o_3, adj_d_ft, adj_d_3, t_poss, t_pts, t_dposs, t_dpts, lg_rtg,
  {adjusted},
  {raw}
FROM c
"""


def _components(on_pts: str, on_dpts: str, suffix: str) -> str:
    """The four components from on-court points; spec §3.2 and the §3.8 zero rules."""
    o_on = f"100.0 * {on_pts} / nullif(poss, 0)"
    o_off = f"100.0 * (t_pts - {on_pts}) / nullif(t_poss - poss, 0)"
    d_on = f"100.0 * {on_dpts} / nullif(dposs, 0)"
    d_off = f"100.0 * (t_dpts - {on_dpts}) / nullif(t_dposs - dposs, 0)"
    return ",\n  ".join(
        (
            f"coalesce({o_on} - {o_off}, 0) AS o_onoff{suffix}",
            f"coalesce({d_off} - {d_on}, 0) AS d_onoff{suffix}",
            f"coalesce({o_on} - lg_rtg, 0) AS o_avg{suffix}",
            f"coalesce(lg_rtg - {d_on}, 0) AS d_avg{suffix}",
            f"{o_on} AS ortg_on{suffix}",
            f"{d_on} AS drtg_on{suffix}",
        )
    )


PLAYER_SQL = """
CREATE OR REPLACE TEMP TABLE player AS
SELECT cutoff, player, count(*) AS stints, sum(poss) AS poss, sum(dposs) AS dposs,
  sum(mp) AS mp, sqrt(greatest(sum(mp), 0) / {full}) AS shrink,
  {weighted}
FROM stint GROUP BY cutoff, player
"""


def _weighted() -> str:
    parts = []
    for suffix in ("", "_raw"):
        for comp in COMPONENTS:
            w = "poss" if comp.startswith("o_") else "dposs"
            parts.append(
                f"coalesce(sum({w} * {comp}{suffix}) / nullif(sum({w}), 0), 0) AS {comp}{suffix}"
            )
        for rtg, w in (("ortg_on", "poss"), ("drtg_on", "dposs")):
            parts.append(f"sum({w} * {rtg}{suffix}) / nullif(sum({w}), 0) AS {rtg}{suffix}")
    return ",\n  ".join(parts)


def _shrunk() -> str:
    """S5's first regression: every component times sqrt(MP / 3936) (spec §3.5 step 1)."""
    return ",\n  ".join(
        f"{c}{s} * shrink AS {c}{s}_shrunk" for s in ("", "_raw") for c in COMPONENTS
    )


def compute(db: duckdb.DuckDBPyConnection, padded: bool) -> None:
    """Turn the ``rows_v``/``att_v``/``mins_v`` views and ``cutoffs`` into ``stint``/``player``."""
    db.execute(DAILY_SQL)
    db.execute(STATE_SQL)
    xft, x3 = (X_FT, X_3P) if padded else (0.0, 0.0)
    db.execute(
        COMPONENT_SQL.format(
            xft=xft,
            x3=x3,
            adjusted=_components("adj_pts", "adj_dpts", ""),
            raw=_components("pts", "dpts", "_raw"),
        )
    )
    db.execute(PLAYER_SQL.format(full=FULL_MINUTES, weighted=_weighted()))
    db.execute(f"CREATE OR REPLACE TEMP TABLE player AS SELECT *, {_shrunk()} FROM player")


def _clock(db: duckdb.DuckDBPyConnection, clock: str) -> None:
    """Point the views at one clock's games and cutoffs, then compute it."""
    where = {"season": "TRUE", "half0": "parity = 0", "half1": "parity = 1", "asof": "TRUE"}[clock]
    for view, table in (("rows_v", "rows"), ("att_v", "att"), ("mins_v", "mins")):
        db.execute(f"CREATE OR REPLACE TEMP VIEW {view} AS SELECT * FROM {table} WHERE {where}")
    if clock == "asof":
        db.execute(
            "CREATE OR REPLACE TEMP TABLE cutoffs AS SELECT DISTINCT gdate AS cutoff FROM rows"
        )
    else:
        db.execute(
            f"CREATE OR REPLACE TEMP TABLE cutoffs AS SELECT DATE '{DESCRIPTIVE_CUTOFF}' AS cutoff"
        )
    compute(db, padded=clock == "asof")


# --- Season build ------------------------------------------------------------------------------


def _luck_attempts(data_root: Path, year: int) -> tuple[Path, str]:
    root = data_root / LUCK_BUILD
    _verify(root / "manifest.json", LUCK_MANIFEST_SHA256)
    manifest = json.loads((root / "manifest.json").read_bytes())
    entry = next(s for s in manifest["seasons"] if s["season_start_year"] == year)
    path = root / entry["attempts_output"]
    return path, _verify(path, entry["attempts_output_sha256"])


def build_season(source: SeasonSource, data_root: Path, out: Path, temp: Path) -> dict[str, Any]:
    """Write one season's stint and player components for every clock; return its receipt."""
    processed, raw = data_root / "processed", data_root / "raw"
    tables = _verified_tables(source, processed)
    attempts, attempts_sha = _luck_attempts(data_root, source.year)
    player_box, _ = _box_paths(raw, source.year)
    _, prior_team_box = _box_paths(raw, source.year - 1)
    db = duckdb.connect()
    db.execute(f"SET temp_directory = {_quote(str(temp))}")
    db.execute("SET memory_limit = '6GB'")
    db.execute(
        ROWS_SQL.format(
            model_row=_quote(str(tables["model_row"])),
            attempts=_quote(str(attempts)),
            player_box=_quote(str(player_box)),
        )
    )
    db.execute(PRIOR_SQL.format(team_box=_quote(str(prior_team_box)), xft=X_FT, x3=X_3P))
    files: dict[str, str] = {}
    counts: dict[str, int] = {}
    for clock in CLOCKS:
        _clock(db, clock)
        for kind in ("stint", "player"):
            name = f"{source.label}.{clock}.{kind}.parquet"
            db.execute(
                f"COPY (SELECT {source.year} AS season, '{clock}' AS clock, * FROM {kind} "
                f"ORDER BY ALL) TO {_quote(str(out / name))} (FORMAT parquet)"
            )
            files[name] = _sha256(out / name)
            counts[f"{clock}.{kind}"] = int(_one(db, f"SELECT count(*) FROM {kind}"))
    receipt = {
        "season_start_year": source.year,
        "label": source.label,
        "model_row_sha256": _sha256(tables["model_row"]),
        "attempts_sha256": attempts_sha,
        "rows": int(_one(db, "SELECT count(*) FROM rows")),
        "attempts": int(_one(db, "SELECT count(*) FROM att")),
        "outputs": files,
        "counts": counts,
    }
    db.close()
    return receipt


def _one(db: duckdb.DuckDBPyConnection, sql: str) -> Any:
    row = db.execute(sql).fetchone()
    if row is None:
        raise ValueError(f"no row from {sql}")
    return row[0]


def run(data_root: Path, out: Path, seasons: Sequence[int] | None = None) -> dict[str, Any]:
    if out.exists():
        raise FileExistsError(f"{out} exists; each build uses a new output directory")
    sources = [s for s in season_sources() if seasons is None or s.year in seasons]
    staging = out.with_name(out.name + ".partial")
    staging.mkdir(parents=True)
    temp = staging / "duckdb-temp"
    temp.mkdir()
    receipts = [build_season(s, data_root, staging, temp) for s in sources]
    temp.rmdir()
    manifest = {
        "contract": CONTRACT,
        "code_sha256": _sha256(Path(__file__)),
        "luck_manifest_sha256": LUCK_MANIFEST_SHA256,
        "x_ft": X_FT,
        "x_3p": X_3P,
        "full_minutes": FULL_MINUTES,
        "clocks": list(CLOCKS),
        "seasons": receipts,
    }
    (staging / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    staging.rename(out)
    return manifest


# --- Summary and stability (#330 falsification check) ------------------------------------------


def _corr(pairs: list[tuple[float, float]]) -> float | None:
    n = len(pairs)
    if n < 3:
        return None
    mx = sum(p[0] for p in pairs) / n
    my = sum(p[1] for p in pairs) / n
    sxy = sum((x - mx) * (y - my) for x, y in pairs)
    sxx = sum((x - mx) ** 2 for x, _ in pairs)
    syy = sum((y - my) ** 2 for _, y in pairs)
    return sxy / math.sqrt(sxx * syy) if sxx > 0 and syy > 0 else None


def summarize(build: Path) -> dict[str, Any]:
    """Aggregate diagnostics: identities, adjustment sizes, split-half and year-to-year r."""
    manifest = json.loads((build / "manifest.json").read_bytes())
    db = duckdb.connect()
    glob = _quote(str(build / "*.{clock}.{kind}.parquet"))

    def view(clock: str, kind: str) -> str:
        return f"read_parquet({glob.format(clock=clock, kind=kind)})"

    per_season = db.execute(
        f"""
        SELECT season, count(*) AS stints,
          max(lineup_error) AS lineup_error,
          sum(adj_o_ft + adj_o_3) / sum(poss) * 100 AS mean_o_adjustment_per100,
          sum(adj_d_ft + adj_d_3) / sum(dposs) * 100 AS mean_d_adjustment_per100,
          sum(poss * o_avg) / sum(poss) AS poss_weighted_o_avg,
          sum(dposs * d_avg) / sum(dposs) AS poss_weighted_d_avg
        FROM (SELECT *, abs(sum(poss) OVER w - 5 * t_poss) + abs(sum(dposs) OVER w - 5 * t_dposs)
                AS lineup_error
              FROM {view("season", "stint")} WINDOW w AS (PARTITION BY season, team))
        GROUP BY season ORDER BY season
        """
    ).fetchall()
    cols = [
        "season",
        "stints",
        "lineup_error",
        "mean_o_adjustment_per100",
        "mean_d_adjustment_per100",
        "poss_weighted_o_avg",
        "poss_weighted_d_avg",
    ]
    seasons = [
        {k: (round(v, 6) if isinstance(v, float) else v) for k, v in zip(cols, r, strict=True)}
        for r in per_season
    ]
    metrics = [*COMPONENTS, "net_onoff"]

    def value(row: dict[str, float], metric: str, suffix: str) -> float:
        if metric == "net_onoff":
            return row[f"o_onoff{suffix}"] + row[f"d_onoff{suffix}"]
        return row[f"{metric}{suffix}"]

    def fetch(clock: str) -> dict[tuple[int, int], dict[str, float]]:
        names = [f"{c}{s}" for s in ("", "_raw") for c in COMPONENTS]
        q = f"SELECT season, player, poss, dposs, {', '.join(names)} FROM {view(clock, 'player')}"
        out = {}
        for r in db.execute(q).fetchall():
            out[(r[0], r[1])] = dict(zip(["poss", "dposs", *names], r[2:], strict=True))
        return out

    season, half0, half1 = fetch("season"), fetch("half0"), fetch("half1")
    stability: dict[str, Any] = {"split_half": {}, "year_to_year": {}}
    for metric in metrics:
        for suffix, label in (("", "adjusted"), ("_raw", "raw")):
            halves = [
                (value(a, metric, suffix), value(half1[k], metric, suffix))
                for k, a in half0.items()
                if k[0] <= DEVELOPMENT_END
                and k in half1
                and min(a["poss"], a["dposs"], half1[k]["poss"], half1[k]["dposs"]) >= MIN_HALF_POSS
            ]
            years = [
                (value(a, metric, suffix), value(season[(k[0] + 1, k[1])], metric, suffix))
                for k, a in season.items()
                if k[0] + 1 <= DEVELOPMENT_END
                and (k[0] + 1, k[1]) in season
                and min(
                    a["poss"],
                    a["dposs"],
                    season[(k[0] + 1, k[1])]["poss"],
                    season[(k[0] + 1, k[1])]["dposs"],
                )
                >= MIN_STABILITY_POSS
            ]
            stability["split_half"].setdefault(metric, {})[label] = {
                "r": _round(_corr(halves)),
                "n": len(halves),
            }
            stability["year_to_year"].setdefault(metric, {})[label] = {
                "r": _round(_corr(years)),
                "n": len(years),
            }
    asof_rows = int(_one(db, f"SELECT count(*) FROM {view('asof', 'player')}"))
    db.close()
    digest = _sha256(build / "manifest.json")
    return {
        "contract": manifest["contract"],
        "manifest_sha256": digest,
        "code_sha256": manifest["code_sha256"],
        "development_seasons_end": DEVELOPMENT_END,
        "min_half_possessions": MIN_HALF_POSS,
        "min_year_possessions": MIN_STABILITY_POSS,
        "asof_player_rows": asof_rows,
        "seasons": seasons,
        "stability": stability,
    }


def _round(x: float | None) -> float | None:
    return None if x is None else round(x, 4)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--out", type=Path, required=True, help="the build directory")
    parser.add_argument("--season", type=int, action="append", help="limit to these start years")
    parser.add_argument("--summary", type=Path, help="summarize an existing build into this file")
    args = parser.parse_args()
    if args.summary is not None:
        args.summary.write_text(json.dumps(summarize(args.out), indent=2, sort_keys=True) + "\n")
        return
    manifest = run(args.data, args.out, args.season)
    for receipt in manifest["seasons"]:
        print(json.dumps({"season": receipt["label"], **receipt["counts"]}))


if __name__ == "__main__":
    main()
