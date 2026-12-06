"""PIPM ratings: boxPIPM, combination, both shrinkage steps, team adjustment, carry, Wins Added.

Implements spec §3.3-§3.8 and §4 (docs/research/pipm-methodology.md, #331) on top of #330's
``pipm-onoff-v1`` components. Every preregistered #332 arm is materialized on two clocks:

- ``season`` (descriptive): that regular season, second-regression targets at replacement level;
- ``asof`` (forecasting): games strictly before each cutoff date, second-regression targets carried
  from the same arm's previous-season descriptive rating (spec §4).

Seasons without canonical rows (2003-04, 2011-12, 2013-14, 2017-18) get a box-only descriptive
rating from the pinned box logs, used only as a carry target.

Inputs are read-only. Nothing under ``bil.models.lebron`` is modified. No published PIPM, LEBRON
or EPM value is read; ``pipm-refit`` fits only #28's independent RAPM labels before 2023-07-01.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import resource
import subprocess
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import duckdb
import numpy as np

from bil.models.lebron.box_prior import BOX_PIPM, BOX_PIPM_INTERCEPT, load_targets
from bil.models.lebron.luck import (
    BOX_PINS,
    _box_paths,
    _quote,
    _sha256,
    _verify,
    season_sources,
)
from bil.models.pipm import onoff

CONTRACT = "pipm-rating-issue-332-v2"
ONOFF_BUILD = Path("processed/pipm-onoff-v1")
ONOFF_MANIFEST_SHA256 = "472ee7996c6fc38f0dd400404601f816933b04750f60cc6c31ea84d13ad4e7bf"
TARGETS = Path("processed/rapm_targets/issue-28-v1")
TARGET_REFERENCE = "extended"
# pipm-refit parents may use labels only from seasons ending before 2023-07-01 (spec §3.4).
LAST_LABEL_SEASON = 2022

# S5 (spec §3.4, §3.5, §3.7).
COMBINE = {
    "off": (0.24714, 0.47893, 0.20545, -0.29177),
    "def": (0.42754, 0.50307, 0.29603, 0.00504),
}
REPLACEMENT = {"off": (350.0, -1.7), "def": (450.0, -0.3)}
WA_EXPONENT = 13.98
WA_REPLACEMENT = 0.426
X_TEAM = 1007.21  # S7 pm_100 (spec §4, T-pad)
BOX_INPUTS = tuple(BOX_PIPM)  # gs2, pts, trb, ast, stl, blk, tov, pf, fta, fg2a, fg3a
DESCRIPTIVE = onoff.DESCRIPTIVE_CUTOFF


@dataclass(frozen=True)
class Arm:
    """One preregistered #332 configuration (spec §7)."""

    name: str
    luck: str = "adj"  # adj | raw
    shrink: bool = True
    terms: str = "full"  # full | box | pm
    team: str = "raw"  # raw | sos | luck | pad | off
    box_center: bool = False
    final_center: bool = False
    carry: bool = True
    coef: str = "classic"  # classic | refit
    tags: tuple[str, ...] = field(default=())


ARMS = (
    Arm("classic"),
    Arm("refit", coef="refit"),
    Arm("classic_raw", luck="raw"),
    Arm("classic_box", terms="box"),
    Arm("classic_pm", terms="pm"),
    Arm("classic_tsos", team="sos"),
    Arm("classic_tluck", team="luck"),
    Arm("classic_tpad", team="pad"),
    Arm("classic_toff", team="off"),
    Arm("classic_toff_centered", team="off", final_center=True),
    Arm("classic_boxcenter", box_center=True),
    Arm("classic_noshrink", shrink=False),
    Arm("classic_nocarry", carry=False),
)

# --- Box features ------------------------------------------------------------------------------

BOX_DAILY_SQL = """
CREATE OR REPLACE TEMP TABLE bd AS
WITH b AS (
  SELECT lpad(game_id::VARCHAR, 10, '0') AS g, game_date::DATE AS gdate, team_id::BIGINT AS team,
    player_id::BIGINT AS player, coalesce(min, 0)::DOUBLE AS min, coalesce(poss, 0)::DOUBLE AS poss,
    (fgm - fg3m)::DOUBLE fg2m, (fga - fg3a)::DOUBLE fg2a, fg3m::DOUBLE fg3m, fg3a::DOUBLE fg3a,
    ftm::DOUBLE ftm, fta::DOUBLE fta, ast::DOUBLE ast, (oreb + dreb)::DOUBLE trb, stl::DOUBLE stl,
    blk::DOUBLE blk, tov::DOUBLE tov, pf::DOUBLE pf
  FROM read_parquet({player_box})
  WHERE substr(lpad(game_id::VARCHAR, 10, '0'), 1, 3) = '002' AND coalesce(min, 0) > 0
)
SELECT b.*, {started} AS started FROM b {starters_join};
CREATE OR REPLACE TEMP TABLE tg AS
SELECT t.game_date::DATE AS gdate, t.team_id::BIGINT AS team, t.opp_team_id::BIGINT AS opp,
  t.pts::DOUBLE pts, o.pts::DOUBLE opp_pts, t.poss::DOUBLE poss, o.poss::DOUBLE opp_poss,
  t.fta::DOUBLE fta, t.ftm::DOUBLE ftm, t.fg3a::DOUBLE fg3a, t.fg3m::DOUBLE fg3m,
  o.fta::DOUBLE o_fta, o.ftm::DOUBLE o_ftm, o.fg3a::DOUBLE o_fg3a, o.fg3m::DOUBLE o_fg3m
FROM read_parquet({team_box}) t
JOIN read_parquet({team_box}) o ON o.game_id = t.game_id AND o.team_id = t.opp_team_id
WHERE substr(lpad(t.game_id::VARCHAR, 10, '0'), 1, 3) = '002';
"""

STARTERS_SQL = """
CREATE OR REPLACE TEMP TABLE starters AS
SELECT DISTINCT lpad(s.game_id::VARCHAR, 10, '0') AS g, l.team_id::BIGINT AS team,
       unnest(l.player_ids)::BIGINT AS player
FROM read_parquet({stint}) s
JOIN read_parquet({lineup}) l ON s.game_id = l.game_id AND s.stream_revision = l.stream_revision
  AND l.lineup_id IN (s.home_lineup_id, s.away_lineup_id)
WHERE s.stint_seq = 1 AND s.period = 1 AND s.start_elapsed_ms = 0 AND len(l.player_ids) = 5;
CREATE OR REPLACE TEMP TABLE known AS SELECT DISTINCT g, team FROM starters;
"""
PILOT_STARTED = (
    "CASE WHEN k.g IS NULL THEN NULL WHEN s.player IS NULL THEN 0.0 ELSE 1.0 END",
    "LEFT JOIN known k ON k.g = b.g AND k.team = b.team "
    "LEFT JOIN starters s ON s.g = b.g AND s.team = b.team AND s.player = b.player",
)
# Spec §4: box-log seasons have no starter flag; proxy = top five minutes in the team-game.
PROXY_STARTED = (
    "(row_number() OVER (PARTITION BY b.g, b.team ORDER BY b.min DESC, b.player) <= 5)::DOUBLE",
    "",
)


def _box_column(name: str) -> str:
    return "gs2" if name == "gs2" else f"{name}36"


def _box_expr(side: int) -> str:
    """S5 boxPIPM over the feature columns (spec §3.3)."""
    terms = [f"({BOX_PIPM[k][side]}::DOUBLE) * {_box_column(k)}" for k in BOX_INPUTS]
    return " + ".join(terms) + f" + ({BOX_PIPM_INTERCEPT[side]}::DOUBLE)"


def _refit_box_expr(q: str) -> str:
    """The same inputs with a dated parent's refit coefficients (alias ``q``)."""
    terms = [f"{q}.b_{k} * f.{_box_column(k)}" for k in BOX_INPUTS]
    return "(" + " + ".join(terms) + f" + {q}.b_0)"


FEATURE_SQL = """
CREATE OR REPLACE TEMP TABLE bcum AS
SELECT c.cutoff, d.player, sum(min) mp, sum(poss) bposs, sum(fg2m) fg2m, sum(fg2a) fg2a,
  sum(fg3m) fg3m, sum(fg3a) fg3a, sum(ftm) ftm, sum(fta) fta, sum(ast) ast, sum(trb) trb,
  sum(stl) stl, sum(blk) blk, sum(tov) tov, sum(pf) pf, sum(started) gs,
  count(started) gp_known
FROM cutoffs c JOIN bd d ON d.gdate < c.cutoff GROUP BY ALL;
CREATE OR REPLACE TEMP TABLE blg AS
SELECT c.cutoff, 36.0 * sum(poss) / sum(min) AS per36,
  sum(started) / nullif(count(started), 0) AS gs_share
FROM cutoffs c JOIN bd d ON d.gdate < c.cutoff GROUP BY ALL;
INSERT INTO bstint
SELECT {season}, '{clock}', c.cutoff, d.team, d.player, sum(min)
FROM cutoffs c JOIN bd d ON d.gdate < c.cutoff GROUP BY ALL;
CREATE OR REPLACE TEMP TABLE f0 AS
SELECT b.cutoff, b.player, b.mp, b.bposs,
  power(coalesce(b.gs / nullif(b.gp_known, 0), l.gs_share, 0), 2) AS gs2,
  coalesce((2 * fg2m + 3 * fg3m + ftm) / nullif(bposs, 0), 0) * l.per36 AS pts36,
  coalesce(trb / nullif(bposs, 0), 0) * l.per36 AS trb36,
  coalesce(ast / nullif(bposs, 0), 0) * l.per36 AS ast36,
  coalesce(stl / nullif(bposs, 0), 0) * l.per36 AS stl36,
  coalesce(blk / nullif(bposs, 0), 0) * l.per36 AS blk36,
  coalesce(tov / nullif(bposs, 0), 0) * l.per36 AS tov36,
  coalesce(pf / nullif(bposs, 0), 0) * l.per36 AS pf36,
  coalesce(fta / nullif(bposs, 0), 0) * l.per36 AS fta36,
  coalesce(fg2a / nullif(bposs, 0), 0) * l.per36 AS fg2a36,
  coalesce(fg3a / nullif(bposs, 0), 0) * l.per36 AS fg3a36
FROM bcum b JOIN blg l USING (cutoff)
WHERE b.mp > 0;
CREATE OR REPLACE TEMP TABLE f1 AS
SELECT *, {o_box} AS o_box, {d_box} AS d_box FROM f0;
INSERT INTO feat
SELECT {season}, '{clock}', f.cutoff, f.player, f.mp, f.bposs, f.gs2, f.pts36, f.trb36, f.ast36,
  f.stl36, f.blk36, f.tov36, f.pf36, f.fta36, f.fg2a36, f.fg3a36, f.o_box, f.d_box,
  f.o_box - sum(f.bposs * f.o_box) OVER w / sum(f.bposs) OVER w,
  f.d_box - sum(f.bposs * f.d_box) OVER w / sum(f.bposs) OVER w,
  {components}
FROM f1 f {onoff_join}
WINDOW w AS (PARTITION BY f.cutoff);
"""
COMPONENT_COLUMNS = tuple(
    f"{c}{s}{k}" for k in ("", "_shrunk") for s in ("", "_raw") for c in onoff.COMPONENTS
) + ("ortg_on", "drtg_on")

# Team ratings per side, relative to the league (spec §3.6).
TEAM_SQL = """
CREATE OR REPLACE TEMP TABLE tcum AS
SELECT c.cutoff, t.team, sum(pts) pts, sum(opp_pts) opp_pts, sum(poss) poss,
  sum(opp_poss) opp_poss, sum(fta) fta, sum(ftm) ftm, sum(fg3a) fg3a, sum(fg3m) fg3m,
  sum(o_fta) o_fta, sum(o_ftm) o_ftm, sum(o_fg3a) o_fg3a, sum(o_fg3m) o_fg3m
FROM cutoffs c JOIN tg t ON t.gdate < c.cutoff GROUP BY ALL;
CREATE OR REPLACE TEMP TABLE tlg AS
SELECT cutoff, 100 * sum(pts) / sum(poss) AS lg, sum(ftm) / sum(fta) AS lg_ft,
  sum(fg3m) / sum(fg3a) AS lg_3
FROM tcum GROUP BY cutoff;
CREATE OR REPLACE TEMP TABLE tbox AS
SELECT t.cutoff, t.team, t.poss, t.opp_poss,
  100 * t.pts / t.poss - l.lg AS box_o, l.lg - 100 * t.opp_pts / t.opp_poss AS box_d,
  ((t.fta * l.lg_ft - t.ftm) + 3 * (t.fg3a * l.lg_3 - t.fg3m)) AS luck_own,
  ((t.o_fta * l.lg_ft - t.o_ftm) + 3 * (t.o_fg3a * l.lg_3 - t.o_fg3m)) AS luck_opp
FROM tcum t JOIN tlg l USING (cutoff);
CREATE OR REPLACE TEMP TABLE tsos AS
SELECT c.cutoff, g.team,
  sum(g.poss * o.box_d) / sum(g.poss) AS sos_o, sum(g.poss * o.box_o) / sum(g.poss) AS sos_d
FROM cutoffs c JOIN tg g ON g.gdate < c.cutoff
JOIN tbox o ON o.cutoff = c.cutoff AND o.team = g.opp
GROUP BY ALL;
CREATE OR REPLACE TEMP TABLE traw AS {raw_source};
INSERT INTO trel
SELECT {season}, '{clock}', r.cutoff, r.team, r.raw_o, r.raw_d,
  r.raw_o + coalesce(s.sos_o, 0), r.raw_d + coalesce(s.sos_d, 0),
  r.raw_o + coalesce(100 * b.luck_own / nullif(b.poss, 0), 0),
  r.raw_d - coalesce(100 * b.luck_opp / nullif(b.opp_poss, 0), 0),
  {pad_o}, {pad_d}
FROM traw r
LEFT JOIN tsos s USING (cutoff, team)
LEFT JOIN tbox b USING (cutoff, team)
LEFT JOIN prior_team p USING (team);
"""
RAW_FROM_ONOFF = """
SELECT cutoff, team, any_value(t_poss) t_poss, any_value(t_dposs) t_dposs,
  100 * any_value(t_pts) / any_value(t_poss) - any_value(lg_rtg) AS raw_o,
  any_value(lg_rtg) - 100 * any_value(t_dpts) / any_value(t_dposs) AS raw_d
FROM read_parquet({stint}) GROUP BY cutoff, team
"""
RAW_FROM_BOX = (
    "SELECT cutoff, team, poss t_poss, opp_poss t_dposs, box_o raw_o, box_d raw_d FROM tbox"
)
PRIOR_TEAM_SQL = """
CREATE OR REPLACE TEMP TABLE prior_team AS
WITH t AS (
  SELECT t.team_id::BIGINT team, sum(t.pts::DOUBLE) pts, sum(o.pts::DOUBLE) opp_pts,
    sum(t.poss::DOUBLE) poss, sum(o.poss::DOUBLE) opp_poss
  FROM read_parquet({team_box}) t
  JOIN read_parquet({team_box}) o ON o.game_id = t.game_id AND o.team_id = t.opp_team_id
  WHERE substr(lpad(t.game_id::VARCHAR, 10, '0'), 1, 3) = '002' GROUP BY 1
), l AS (SELECT 100 * sum(pts) / sum(poss) lg FROM t)
SELECT team, 100 * pts / poss - lg AS prior_o, lg - 100 * opp_pts / opp_poss AS prior_d FROM t, l;
"""

GLOBAL_SQL = """
CREATE TABLE feat (season INT, clock VARCHAR, cutoff DATE, player BIGINT, mp DOUBLE,
  bposs DOUBLE, gs2 DOUBLE, pts36 DOUBLE, trb36 DOUBLE, ast36 DOUBLE, stl36 DOUBLE, blk36 DOUBLE,
  tov36 DOUBLE, pf36 DOUBLE, fta36 DOUBLE, fg2a36 DOUBLE, fg3a36 DOUBLE, o_box DOUBLE,
  d_box DOUBLE, o_box_c DOUBLE, d_box_c DOUBLE, {component_types});
CREATE TABLE bstint (season INT, clock VARCHAR, cutoff DATE, team BIGINT, player BIGINT,
  mp DOUBLE);
CREATE TABLE trel (season INT, clock VARCHAR, cutoff DATE, team BIGINT, raw_o DOUBLE,
  raw_d DOUBLE, sos_o DOUBLE, sos_d DOUBLE, luck_o DOUBLE, luck_d DOUBLE, pad_o DOUBLE,
  pad_d DOUBLE);
CREATE TABLE parents (season INT, side VARCHAR, origin VARCHAR, {coef_types});
CREATE TABLE carry (arm VARCHAR, season INT, player BIGINT, o DOUBLE, d DOUBLE);
CREATE TABLE opening (season INT, day DATE);
CREATE TABLE fallback (arm VARCHAR, season INT, player BIGINT, o DOUBLE, d DOUBLE);
"""
REFIT_BOX = tuple(f"b_{k}" for k in BOX_INPUTS) + ("b_0",)
REFIT_COMBINE = ("c_onoff", "c_box", "c_avg", "c_0")


def _global(db: duckdb.DuckDBPyConnection) -> None:
    db.execute(
        GLOBAL_SQL.format(
            component_types=", ".join(f"{c} DOUBLE" for c in COMPONENT_COLUMNS),
            coef_types=", ".join(f"{c} DOUBLE" for c in REFIT_BOX + REFIT_COMBINE),
        )
    )


def features(
    db: duckdb.DuckDBPyConnection,
    season: int,
    clock: str,
    onoff_player: str | None,
    onoff_stint: str | None,
) -> None:
    """Fill ``feat``, ``bstint`` and ``trel`` for one season and clock from ``bd``/``tg``.

    ``cutoffs`` and ``prior_team`` must exist. Without on/off inputs (box-log seasons), the
    plus-minus components are 0 and the team rating comes from the box logs (spec §4).
    """

    def component(c: str) -> str:
        if onoff_player:
            return f"p.{c}" if c.endswith("_on") else f"coalesce(p.{c}, 0)"
        return "NULL" if c.endswith("_on") else "0.0"

    components = ", ".join(component(c) for c in COMPONENT_COLUMNS)
    join = (
        f"LEFT JOIN (SELECT * FROM read_parquet({onoff_player})) p "
        "ON p.cutoff = f.cutoff AND p.player = f.player"
        if onoff_player
        else ""
    )
    db.execute(
        FEATURE_SQL.format(
            season=season,
            clock=clock,
            o_box=_box_expr(0),
            d_box=_box_expr(1),
            components=components,
            onoff_join=join,
        )
    )
    raw_source = RAW_FROM_ONOFF.format(stint=onoff_stint) if onoff_stint else RAW_FROM_BOX
    if clock == "asof":
        pad_o = f"(r.raw_o * r.t_poss + {X_TEAM} * coalesce(p.prior_o, 0)) / (r.t_poss + {X_TEAM})"
        pad_d = (
            f"(r.raw_d * r.t_dposs + {X_TEAM} * coalesce(p.prior_d, 0)) / (r.t_dposs + {X_TEAM})"
        )
    else:
        pad_o, pad_d = "r.raw_o", "r.raw_d"
    db.execute(
        TEAM_SQL.format(season=season, clock=clock, raw_source=raw_source, pad_o=pad_o, pad_d=pad_d)
    )


def load_box(
    db: duckdb.DuckDBPyConnection, data_root: Path, year: int, pilot: Path | None
) -> dict[str, str]:
    """Create ``bd`` and ``tg`` from the pinned box logs; starters from the pilot if given."""
    raw = data_root / "raw"
    player_box, team_box = _box_paths(raw, year)
    digests = {str(player_box): _sha256(player_box), str(team_box): _sha256(team_box)}
    if pilot is not None:
        db.execute(
            STARTERS_SQL.format(
                stint=_quote(str(pilot / "stint.parquet")),
                lineup=_quote(str(pilot / "lineup.parquet")),
            )
        )
        started, join = PILOT_STARTED
    else:
        started, join = PROXY_STARTED
    db.execute(
        BOX_DAILY_SQL.format(
            player_box=_quote(str(player_box)),
            team_box=_quote(str(team_box)),
            started=started,
            starters_join=join,
        )
    )
    return digests


def prior_team(db: duckdb.DuckDBPyConnection, data_root: Path, year: int) -> None:
    """Season ``year - 1`` team ratings relative to the league, from the box logs (T-pad).

    Empty when that season is not pinned (only 2002-03, before the 2003-04 fallback season).
    """
    if year - 1 not in BOX_PINS:
        db.execute(
            "CREATE OR REPLACE TEMP TABLE prior_team (team BIGINT, prior_o DOUBLE, prior_d DOUBLE)"
        )
        return
    _, team_box = _box_paths(data_root / "raw", year - 1)
    db.execute(PRIOR_TEAM_SQL.format(team_box=_quote(str(team_box))))


# --- pipm-refit (spec §3.4) --------------------------------------------------------------------


def _wls(x: np.ndarray, y: np.ndarray, w: np.ndarray) -> np.ndarray:
    """Weighted least squares with an intercept as the last coefficient."""
    design = np.column_stack([x, np.ones(len(y))])
    sw = np.sqrt(w)
    coef, *_ = np.linalg.lstsq(design * sw[:, None], y * sw, rcond=None)
    return np.asarray(coef, dtype=np.float64)


def fit_parents(
    db: duckdb.DuckDBPyConnection,
    targets: dict[str, Any],
    closes: dict[str, int],
    seasons: Sequence[int],
    fit_seasons: Sequence[int],
) -> dict[int, dict[str, Any]]:
    """For each output season, fit box then combination weights at its dated parent origin.

    Only canonical seasons (``fit_seasons``) supply training rows; box-log fallback seasons get a
    parent (for their carry targets) but never train one.
    """
    box_cols = [_box_column(k) for k in BOX_INPUTS]
    rows = db.execute(
        f"SELECT season, player, {', '.join(box_cols)}, o_onoff_shrunk, o_avg_shrunk, "
        f"d_onoff_shrunk, d_avg_shrunk FROM feat WHERE clock = 'season' "
        f"AND season IN ({', '.join(map(str, fit_seasons))})"
    ).fetchall()
    feats = {(r[0], r[1]): np.asarray(r[2:], dtype=np.float64) for r in rows}
    fits: dict[str, dict[str, Any]] = {}
    out: dict[int, dict[str, Any]] = {}
    for season in seasons:
        eligible = [
            (c, o)
            for o, c in closes.items()
            if o.startswith(TARGET_REFERENCE + "@") and c < season and c <= LAST_LABEL_SEASON
        ]
        if not eligible:
            continue
        origin = max(eligible)[1]
        if origin not in fits:
            fits[origin] = _fit_origin(targets[origin], feats, len(box_cols))
        if fits[origin]["n"]:  # a partial build may lack the parent's label seasons
            out[season] = {"origin": origin, **fits[origin]}
    return out


def _fit_origin(
    labels: dict[tuple[int, int], tuple[float, float, float, float]],
    feats: dict[tuple[int, int], np.ndarray],
    n_box: int,
) -> dict[str, Any]:
    keys = sorted(k for k in labels if k in feats)
    if not keys:
        return {"n": 0}
    x = np.stack([feats[k] for k in keys])
    lab = np.asarray([labels[k] for k in keys], dtype=np.float64)
    result: dict[str, Any] = {"n": len(keys)}
    for side, target, weight, pm in (
        ("off", lab[:, 0], lab[:, 2], (n_box, n_box + 1)),
        ("def", lab[:, 1], lab[:, 3], (n_box + 2, n_box + 3)),
    ):
        box = _wls(x[:, :n_box], target, weight)
        box_pred = np.column_stack([x[:, :n_box], np.ones(len(keys))]) @ box
        stage = _wls(np.column_stack([x[:, pm[0]], box_pred, x[:, pm[1]]]), target, weight)
        result[side] = {"box": box.tolist(), "combine": stage.tolist()}
    return result


def store_parents(db: duckdb.DuckDBPyConnection, parents: dict[int, dict[str, Any]]) -> None:
    for season, p in parents.items():
        for side in ("off", "def"):
            values = [season, side, p["origin"], *p[side]["box"], *p[side]["combine"]]
            db.execute(f"INSERT INTO parents VALUES ({', '.join('?' * len(values))})", values)


# --- Arms (spec §3.4-§3.7) ---------------------------------------------------------------------


def _side_terms(arm: Arm, side: str) -> tuple[str, str]:
    """(O0 or D0 over feat ``f``, and the arm's box term); spec §3.4 and the §7 ablations."""
    s = side[0]
    suffix = ("" if arm.luck == "adj" else "_raw") + ("_shrunk" if arm.shrink else "")
    onoff_term, avg_term = f"f.{s}_onoff{suffix}", f"f.{s}_avg{suffix}"
    if arm.coef == "refit":
        q = "q" if side == "off" else "q2"
        box = _refit_box_expr(q)
        a1, a2, a3, a0 = (f"{q}.{c}" for c in REFIT_COMBINE)
    else:
        box = f"f.{s}_box" + ("_c" if arm.box_center else "")
        a1, a2, a3, a0 = (str(v) for v in COMBINE[side])
    if arm.terms == "box":
        return box, box
    if arm.terms == "pm":
        return f"{a1} * {onoff_term} + {a3} * {avg_term} + {a0}", box
    return f"{a1} * {onoff_term} + {a2} * {box} + {a3} * {avg_term} + {a0}", box


ARM_SQL = """
CREATE OR REPLACE TEMP TABLE a1 AS
SELECT f.season, f.clock, f.cutoff, f.player, f.mp, f.ortg_on, f.drtg_on,
  {o0} AS o0, {d0} AS d0, {o_box} AS o_box_arm, {d_box} AS d_box_arm,
  coalesce(c.o, {o_rep}) AS o_t, coalesce(c.d, {d_rep}) AS d_t
FROM feat f
{parents_join}
LEFT JOIN carry c ON c.arm = '{arm}' AND c.season = f.season AND c.player = f.player
  AND f.clock = 'asof' AND {use_carry}
WHERE f.clock = '{clock}' AND {season_filter};
CREATE OR REPLACE TEMP TABLE a2 AS
SELECT *, (mp * o0 + {o_k} * o_t) / (mp + {o_k}) AS o1,
  (mp * d0 + {d_k} * d_t) / (mp + {d_k}) AS d1
FROM a1;
CREATE OR REPLACE TEMP TABLE shift AS
SELECT s.season, s.cutoff, s.team, {c_o} AS c_o, {c_d} AS c_d
FROM bstint s
JOIN a2 a ON a.season = s.season AND a.cutoff = s.cutoff AND a.player = s.player
LEFT JOIN trel r ON r.season = s.season AND r.clock = s.clock AND r.cutoff = s.cutoff
  AND r.team = s.team
WHERE s.clock = '{clock}' AND s.mp > 0
GROUP BY s.season, s.cutoff, s.team, r.raw_o, r.raw_d, r.sos_o, r.sos_d, r.luck_o, r.luck_d,
  r.pad_o, r.pad_d;
CREATE OR REPLACE TEMP TABLE a3 AS
SELECT a.*, coalesce(t.c_o, 0) AS team_o, coalesce(t.c_d, 0) AS team_d
FROM a2 a LEFT JOIN (
  SELECT s.season, s.cutoff, s.player,
    sum(s.mp * coalesce(h.c_o, 0)) / sum(s.mp) AS c_o,
    sum(s.mp * coalesce(h.c_d, 0)) / sum(s.mp) AS c_d
  FROM bstint s LEFT JOIN shift h USING (season, cutoff, team)
  WHERE s.clock = '{clock}' AND s.mp > 0 GROUP BY ALL
) t USING (season, cutoff, player);
CREATE OR REPLACE TEMP TABLE arm_out AS
SELECT season, clock, cutoff, player, mp, ortg_on, drtg_on, o_box_arm, d_box_arm, o1, d1,
  team_o, team_d, o1 + team_o {center_o} AS o, d1 + team_d {center_d} AS d
FROM a3 WINDOW w AS (PARTITION BY season, cutoff);
"""


def arm_sql(arm: Arm, clock: str, seasons: Sequence[int] | None = None) -> str:
    """SQL leaving ``arm_out`` for one arm and clock (optionally restricted to ``seasons``)."""
    o0, o_box = _side_terms(arm, "off")
    d0, d_box = _side_terms(arm, "def")
    parents = (
        "JOIN parents q ON q.season = f.season AND q.side = 'off' "
        "JOIN parents q2 ON q2.season = f.season AND q2.side = 'def'"
        if arm.coef == "refit"
        else ""
    )
    if arm.team == "off":
        c_o = c_d = "0.0"
    else:
        # BPM-style shift (spec §3.6): 5 x the minute-weighted mean equals the team rating.
        c_o = f"r.{arm.team}_o / 5 - sum(s.mp * a.o1) / sum(s.mp)"
        c_d = f"r.{arm.team}_d / 5 - sum(s.mp * a.d1) / sum(s.mp)"
    center = arm.final_center
    return ARM_SQL.format(
        o0=o0,
        d0=d0,
        o_box=o_box,
        d_box=d_box,
        o_rep=REPLACEMENT["off"][1],
        d_rep=REPLACEMENT["def"][1],
        o_k=REPLACEMENT["off"][0],
        d_k=REPLACEMENT["def"][0],
        parents_join=parents,
        arm=arm.name,
        use_carry="TRUE" if arm.carry else "FALSE",
        clock=clock,
        season_filter=(
            "TRUE" if seasons is None else f"f.season IN ({', '.join(map(str, seasons))})"
        ),
        c_o=c_o,
        c_d=c_d,
        center_o="- sum(mp * (o1 + team_o)) OVER w / sum(mp) OVER w" if center else "",
        center_d="- sum(mp * (d1 + team_d)) OVER w / sum(mp) OVER w" if center else "",
    )


def wins_added(pipm: float, rbar: float, mp: float) -> float:
    """S5 Wins Added (spec §3.7)."""
    hi = float((rbar + pipm / 2) ** WA_EXPONENT)
    lo = float((rbar - pipm / 2) ** WA_EXPONENT)
    return (hi / (hi + lo) - WA_REPLACEMENT) * mp / 48


WA_SQL = (
    "(power(rb + (o + d) / 2, {k}) / (power(rb + (o + d) / 2, {k}) + power(rb - (o + d) / 2, {k}))"
    " - {rep}) * mp / 48"
)


# r̄ = mean of the luck-adjusted on-court ratings (spec §3.7, Inferred). Original fallback to the
# league rating when they are missing or too small for the Pythagorean form (tiny samples).
RBAR_SQL = (
    "CASE WHEN (ortg_on + drtg_on) / 2 - abs(o + d) / 2 > 0 THEN (ortg_on + drtg_on) / 2 "
    "ELSE lg END"
)


def run_arm(
    db: duckdb.DuckDBPyConnection, arm: Arm, clock: str, seasons: Sequence[int] | None = None
) -> None:
    """Materialize ``arm_<name>_<clock>`` from the global tables."""
    db.execute(arm_sql(arm, clock, seasons))
    wa = WA_SQL.format(k=WA_EXPONENT, rep=WA_REPLACEMENT)
    db.execute(
        f"CREATE OR REPLACE TABLE arm_{arm.name}_{clock} AS "
        f"SELECT *, {wa} AS wa FROM (SELECT *, {RBAR_SQL} AS rb "
        f"FROM arm_out LEFT JOIN (SELECT season, cutoff, any_value(lg_season) AS lg FROM lgr "
        f"GROUP BY ALL) USING (season, cutoff))"
    )


def fallback_arm(arm: Arm) -> Arm:
    """Spec §4: a box-log season's carry target is the arm's own box-only form."""
    return dataclasses.replace(arm, terms="box", carry=False)


def fill_carry(db: duckdb.DuckDBPyConnection, arm: Arm, canonical: Sequence[int]) -> None:
    """Spec §4: as-of targets for season s are the same arm's season s-1 descriptive ratings.

    Box-log seasons use the arm's box-only fallback. Arms without carry get no rows, and a player
    (or arm, e.g. ``refit`` before 2006-07) with no s-1 rating keeps the replacement targets.
    """
    if not arm.carry:
        return
    for season in canonical:
        source = (
            f"arm_{arm.name}_season WHERE season = {season - 1}"
            if season - 1 in canonical
            else f"fallback WHERE arm = '{arm.name}' AND season = {season - 1}"
        )
        db.execute(f"INSERT INTO carry SELECT '{arm.name}', {season}, player, o, d FROM {source}")


# --- Build -------------------------------------------------------------------------------------


def _onoff_paths(data_root: Path, label: str, clock: str) -> tuple[str, str]:
    root = data_root / ONOFF_BUILD
    return (
        _quote(str(root / f"{label}.{clock}.player.parquet")),
        _quote(str(root / f"{label}.{clock}.stint.parquet")),
    )


def _cutoffs(db: duckdb.DuckDBPyConnection, clock: str, player_path: str | None) -> None:
    if clock == "asof" and player_path is not None:
        db.execute(
            "CREATE OR REPLACE TEMP TABLE cutoffs AS "
            f"SELECT DISTINCT cutoff FROM read_parquet({player_path})"
        )
    else:
        db.execute(f"CREATE OR REPLACE TEMP TABLE cutoffs AS SELECT DATE '{DESCRIPTIVE}' AS cutoff")


def build(data_root: Path, out: Path, seasons: Sequence[int] | None = None) -> dict[str, Any]:
    if out.exists():
        raise FileExistsError(f"{out} exists; each build uses a new output directory")
    root = data_root / ONOFF_BUILD
    onoff_manifest = _verify(root / "manifest.json", ONOFF_MANIFEST_SHA256)
    onoff_outputs = {
        name: sha
        for season in json.loads((root / "manifest.json").read_bytes())["seasons"]
        for name, sha in season["outputs"].items()
    }
    started = time.time()
    every = [s.year for s in season_sources()]
    sources = [s for s in season_sources() if seasons is None or s.year in seasons]
    canonical = [s.year for s in sources]
    # Only true box-log seasons fall back; a canonical s-1 outside a partial build has no carry.
    fallback = sorted({y - 1 for y in canonical if y - 1 not in every and y - 1 in BOX_PINS})
    staging = out.with_name(out.name + ".partial")
    staging.mkdir(parents=True)
    temp = staging / "duckdb-temp"
    temp.mkdir()
    db = duckdb.connect(str(staging / "work.duckdb"))
    db.execute(f"SET temp_directory = {_quote(str(temp))}")
    db.execute("SET memory_limit = '6GB'")
    _global(db)
    digests: dict[str, str] = {}
    for year in fallback:
        digests.update(load_box(db, data_root, year, None))
        prior_team(db, data_root, year)
        _cutoffs(db, "season", None)
        features(db, year, "season", None, None)
    for source in sources:
        pilot = data_root / "processed" / source.label / source.pilot_build
        _verify(pilot / "manifest.json", source.pilot_manifest_sha256)
        listed = {
            a["filename"]: a["sha256"]
            for a in json.loads((pilot / "manifest.json").read_bytes())["output_artifacts"]
        }
        for name in ("stint", "lineup"):
            path = pilot / f"{name}.parquet"
            digests[str(path)] = _verify(path, listed[f"{name}.parquet"])
        digests.update(load_box(db, data_root, source.year, pilot))
        db.execute(f"INSERT INTO opening SELECT {source.year}, min(gdate) FROM bd")
        prior_team(db, data_root, source.year)
        for clock in ("season", "asof"):
            for kind in ("player", "stint"):
                name = f"{source.label}.{clock}.{kind}.parquet"
                digests[str(root / name)] = _verify(root / name, onoff_outputs[name])
            player_path, stint_path = _onoff_paths(data_root, source.label, clock)
            _cutoffs(db, clock, player_path)
            features(db, source.year, clock, player_path, stint_path)
    _league_ratings(db, data_root, sources)
    targets, closes = load_targets(data_root / TARGETS, digests)
    parents = fit_parents(db, targets, closes, sorted(canonical + fallback), canonical)
    store_parents(db, parents)
    # Box-only fallback per arm (spec §4): the arm's box form, replacement targets, its team rule.
    if fallback:
        for arm in ARMS:
            db.execute(arm_sql(fallback_arm(arm), "season", fallback))
            db.execute(
                f"INSERT INTO fallback SELECT '{arm.name}', season, player, o, d FROM arm_out"
            )
    for arm in ARMS:
        run_arm(db, arm, "season", canonical)
        fill_carry(db, arm, canonical)
    for arm in ARMS:
        run_arm(db, arm, "asof", canonical)
    expected_missing = check_complete(db, canonical, parents)
    opening_days = {
        str(s): str(d) for s, d in db.execute("SELECT * FROM opening ORDER BY 1").fetchall()
    }
    files = _write(db, staging, sources)
    cutoff_counts = {
        f"{s}:{c}": n
        for s, c, n in db.execute(
            "SELECT season, clock, count(DISTINCT cutoff) FROM feat GROUP BY ALL ORDER BY ALL"
        ).fetchall()
    }
    db.close()
    (staging / "work.duckdb").unlink()
    temp.rmdir()
    manifest = {
        "contract": CONTRACT,
        "code_sha256": {
            "rating.py": _sha256(Path(__file__)),
            "onoff.py": _sha256(Path(onoff.__file__)),
        },
        "onoff_manifest_sha256": onoff_manifest,
        "arms": [arm.__dict__ for arm in ARMS],
        "fallback_seasons": fallback,
        "parents": {str(k): v for k, v in parents.items()},
        "inputs": digests,
        "outputs": files,
        "git_commit": _git_commit(),
        "expected_missing": expected_missing,
        "opening_days": opening_days,
        "cutoffs": cutoff_counts,
        "runtime_seconds": round(time.time() - started, 1),
        "peak_rss_bytes": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
    }
    (staging / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    staging.rename(out)
    return manifest


def check_complete(
    db: duckdb.DuckDBPyConnection, canonical: Sequence[int], parents: dict[int, Any]
) -> dict[str, int]:
    """Fail on any missing, NULL or non-finite rating.

    The only exemption is ``refit`` in seasons without a dated parent (2004-05, 2005-06), whose
    rows are absent by design. Returns those expected-missing counts per arm and clock.
    """
    seasons = ", ".join(map(str, canonical))
    no_parent = [s for s in canonical if s not in parents]
    expected: dict[str, int] = {}
    for arm in ARMS:
        for clock in ("season", "asof"):
            table = f"arm_{arm.name}_{clock}"
            bad = db.execute(
                f"SELECT count(*) FROM {table} "
                "WHERE o IS NULL OR d IS NULL OR NOT isfinite(o) OR NOT isfinite(d)"
            ).fetchall()[0][0]
            missing = dict(
                db.execute(
                    f"SELECT f.season, count(*) FROM feat f WHERE f.clock = '{clock}' "
                    f"AND f.season IN ({seasons}) AND NOT EXISTS (SELECT 1 FROM {table} a "
                    "WHERE a.season = f.season AND a.cutoff = f.cutoff AND a.player = f.player) "
                    "GROUP BY 1"
                ).fetchall()
            )
            allowed = sum(n for s, n in missing.items() if arm.coef == "refit" and s in no_parent)
            if bad or sum(missing.values()) != allowed:
                raise ValueError(
                    f"{arm.name} {clock}: {bad} non-finite and {missing} missing ratings"
                )
            expected[f"{arm.name}:{clock}"] = int(allowed)
    return expected


def _git_commit() -> str | None:
    """The checked-out commit, recorded for provenance (None outside a git checkout)."""
    try:
        out = subprocess.run(
            ["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True
        )
    except (OSError, subprocess.CalledProcessError):
        return None
    return out.stdout.strip()


def _league_ratings(db: duckdb.DuckDBPyConnection, data_root: Path, sources: Any) -> None:
    """``lgr``: each canonical cutoff's league rating on the on/off ledger (WA's r̄ fallback)."""
    root = data_root / ONOFF_BUILD
    parts = []
    for s in sources:
        for clock in ("season", "asof"):
            path = _quote(str(root / f"{s.label}.{clock}.stint.parquet"))
            parts.append(
                f"SELECT {s.year} AS season, cutoff, any_value(lg_rtg) AS lg_season "
                f"FROM read_parquet({path}) GROUP BY cutoff"
            )
    db.execute("CREATE TABLE lgr AS " + " UNION ALL ".join(parts))


def _write(db: duckdb.DuckDBPyConnection, staging: Path, sources: Any) -> dict[str, str]:
    files: dict[str, str] = {}
    for clock in ("season", "asof"):
        select = ", ".join(
            f"{a.name}.o AS {a.name}_o, {a.name}.d AS {a.name}_d, "
            f"{a.name}.o + {a.name}.d AS {a.name}, {a.name}.team_o AS {a.name}_team_o, "
            f"{a.name}.team_d AS {a.name}_team_d, {a.name}.o1 AS {a.name}_o1, "
            f"{a.name}.d1 AS {a.name}_d1, {a.name}.o_box_arm AS {a.name}_o_box, "
            f"{a.name}.d_box_arm AS {a.name}_d_box"
            + (f", {a.name}.wa AS {a.name}_wa" if clock == "season" else "")
            for a in ARMS
        )
        joins = " ".join(
            f"LEFT JOIN arm_{a.name}_{clock} {a.name} ON {a.name}.season = f.season "
            f"AND {a.name}.cutoff = f.cutoff AND {a.name}.player = f.player"
            for a in ARMS
        )
        for s in sources:
            name = f"{s.label}.{clock}.parquet"
            db.execute(
                f"COPY (SELECT f.*, {select} FROM feat f {joins} "
                f"WHERE f.season = {s.year} AND f.clock = '{clock}' ORDER BY f.cutoff, f.player) "
                f"TO {_quote(str(staging / name))} (FORMAT parquet)"
            )
            files[name] = _sha256(staging / name)
    db.execute(
        f"COPY (SELECT * FROM carry ORDER BY ALL) TO {_quote(str(staging / 'carry.parquet'))} "
        "(FORMAT parquet)"
    )
    files["carry.parquet"] = _sha256(staging / "carry.parquet")
    return files


def summarize(build: Path) -> dict[str, Any]:
    """Aggregate diagnostics: drift before the team adjustment, shift sizes, finiteness, WA."""
    manifest = json.loads((build / "manifest.json").read_bytes())
    db = duckdb.connect()
    season = _quote(str(build / "*.season.parquet"))
    asof = _quote(str(build / "*.asof.parquet"))
    per_season = []
    for row in db.execute(
        f"""
        SELECT f.season, count(*) AS players,
          sum(mp * (classic_o - classic_team_o)) / sum(mp) AS classic_pre_team_o,
          sum(mp * (classic_d - classic_team_d)) / sum(mp) AS classic_pre_team_d,
          sum(mp * (refit_o - refit_team_o)) / sum(mp) AS refit_pre_team_o,
          sum(mp * (refit_d - refit_team_d)) / sum(mp) AS refit_pre_team_d,
          sum(mp * abs(classic_team_o)) / sum(mp) AS classic_mean_abs_shift_o,
          sum(mp * abs(classic_team_d)) / sum(mp) AS classic_mean_abs_shift_d,
          sum(mp * classic) / sum(mp) AS classic_mean,
          sum(classic_wa) AS classic_wa_total,
          max(classic) AS classic_max, min(classic) AS classic_min
        FROM read_parquet({season}) f GROUP BY f.season ORDER BY f.season
        """
    ).fetchall():
        names = [
            "season",
            "players",
            "classic_pre_team_o",
            "classic_pre_team_d",
            "refit_pre_team_o",
            "refit_pre_team_d",
            "classic_mean_abs_shift_o",
            "classic_mean_abs_shift_d",
            "classic_mean",
            "classic_wa_total",
            "classic_max",
            "classic_min",
        ]
        per_season.append(
            {
                k: (round(v, 4) if isinstance(v, float) else v)
                for k, v in zip(names, row, strict=True)
            }
        )
    arms = [a.name for a in ARMS]
    nonfinite = {
        clock: db.execute(
            f"SELECT {', '.join(f'count(*) FILTER (WHERE {a} IS NULL OR NOT isfinite({a}))' for a in arms)} "
            f"FROM read_parquet({path})"
        ).fetchall()[0]
        for clock, path in (("season", season), ("asof", asof))
    }
    rows = {
        clock: db.execute(f"SELECT count(*) FROM read_parquet({path})").fetchall()[0][0]
        for clock, path in (("season", season), ("asof", asof))
    }
    db.execute("CREATE TABLE opening (season INT, day DATE)")
    for s, d in manifest["opening_days"].items():
        db.execute("INSERT INTO opening VALUES (?, ?)", [int(s), d])
    early = [
        dict(zip(("season", "arm", "days_0_14_p99", "days_0_14_max", "later_p99"), r, strict=True))
        for r in db.execute(
            f"""
            WITH a AS (
              SELECT f.season, f.cutoff - o.day AS day,
                abs(classic_team_o) AS classic_o, abs(classic_tpad_team_o) AS classic_tpad_o,
                abs(classic_team_d) AS classic_d, abs(classic_tpad_team_d) AS classic_tpad_d
              FROM read_parquet({asof}) f JOIN opening o USING (season)
            ), u AS (
              UNPIVOT a ON classic_o, classic_tpad_o, classic_d, classic_tpad_d
              INTO NAME arm VALUE shift
            )
            SELECT season, arm,
              round(quantile_cont(shift, 0.99) FILTER (WHERE day <= 14), 3),
              round(max(shift) FILTER (WHERE day <= 14), 3),
              round(quantile_cont(shift, 0.99) FILTER (WHERE day > 14), 3)
            FROM u GROUP BY ALL ORDER BY ALL
            """
        ).fetchall()
    ]
    db.close()
    return {
        "contract": manifest["contract"],
        "runtime_seconds": manifest.get("runtime_seconds"),
        "peak_rss_bytes": manifest.get("peak_rss_bytes"),
        "git_commit": manifest.get("git_commit"),
        "early_season_team_shift": early,
        "expected_missing": manifest["expected_missing"],
        "manifest_sha256": _sha256(build / "manifest.json"),
        "code_sha256": manifest["code_sha256"],
        "arms": arms,
        "rows": rows,
        "null_or_nonfinite_by_arm": {
            c: dict(zip(arms, v, strict=True)) for c, v in nonfinite.items()
        },
        "parents": {
            k: {"origin": v["origin"], "n": v["n"]} for k, v in manifest["parents"].items()
        },
        "fallback_seasons": manifest["fallback_seasons"],
        "seasons": per_season,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--season", type=int, action="append")
    parser.add_argument("--summary", type=Path, help="summarize an existing build into this file")
    args = parser.parse_args()
    if args.summary is not None:
        args.summary.write_text(json.dumps(summarize(args.out), indent=2, sort_keys=True) + "\n")
        return
    manifest = build(args.data, args.out, args.season)
    print(json.dumps({"outputs": len(manifest["outputs"]), "parents": len(manifest["parents"])}))


if __name__ == "__main__":
    main()
