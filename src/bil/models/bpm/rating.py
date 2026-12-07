"""BPM 2.0 ratings on two clocks (spec docs/research/bpm-methodology.md sections 3 and 4, #337).

- ``season`` (descriptive): that whole regular season, no low-minute regression, VORP;
- ``asof`` (forecasting): every regular-season game date as a cutoff, inputs strictly before it,
  low-minute regression toward the same arm's previous-season descriptive rating (``carry``).

Each preregistered arm is a full pipeline over the same stint table. Published BPM, OBPM, DBPM and
VORP values are never read; S8's coefficients are fixed constants (ADR-0055). Nothing under
``bil.models.lebron``, ``bil.models.pipm`` or ``bil.evaluation`` is modified.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import resource
import subprocess
import time
from pathlib import Path
from typing import Any

import duckdb
import numpy as np

from bil.models.bpm import spec
from bil.models.bpm.spec import ARMS, Arm
from bil.models.lebron.luck import (
    BOX_PINS,
    SeasonSource,
    _box_paths,
    _quote,
    _sha256,
    _verify,
    season_sources,
)

CONTRACT = "bpm-rating-issue-337-v2"
ROSTERS = Path("raw/player-identity-2026-11-29/sportsdataverse-rosters")
DESCRIPTIVE = "9999-12-31"
INVARIANT_TOL = 1e-6
FINAL_COLUMNS = ("raw_bpm", "raw_obpm", "raw_dbpm", "team_c", "team_c_o", "pre_bpm", "pre_obpm")
PLAYER_COLUMNS = ("bpm", "obpm", "dbpm")

# --- Loading ----------------------------------------------------------------------------------

BOX_SQL = """
CREATE OR REPLACE TEMP TABLE bd AS
SELECT lpad(game_id::VARCHAR, 10, '0') AS g, game_date::DATE AS gdate, team_id::BIGINT AS team,
  player_id::BIGINT AS player, coalesce(min, 0)::DOUBLE AS min, coalesce(poss, 0)::DOUBLE AS poss,
  fga::DOUBLE fga, fg3m::DOUBLE fg3m, fta::DOUBLE fta, pts::DOUBLE pts, oreb::DOUBLE oreb,
  dreb::DOUBLE dreb, ast::DOUBLE ast, stl::DOUBLE stl, blk::DOUBLE blk, tov::DOUBLE tov,
  pf::DOUBLE pf
FROM read_parquet({player_box})
WHERE substr(lpad(game_id::VARCHAR, 10, '0'), 1, 3) = '002' AND coalesce(min, 0) > 0;
CREATE OR REPLACE TEMP TABLE tg AS
SELECT t.game_date::DATE AS gdate, t.team_id::BIGINT AS team, t.opp_team_id::BIGINT AS opp,
  t.pts::DOUBLE pts, o.pts::DOUBLE opp_pts, t.poss::DOUBLE poss, o.poss::DOUBLE opp_poss,
  t.fga::DOUBLE fga, t.fta::DOUBLE fta, t.oreb::DOUBLE oreb, t.dreb::DOUBLE dreb,
  t.ast::DOUBLE ast, t.stl::DOUBLE stl, t.blk::DOUBLE blk, t.pf::DOUBLE pf
FROM read_parquet({team_box}) t
JOIN read_parquet({team_box}) o ON o.game_id = t.game_id AND o.team_id = t.opp_team_id
WHERE substr(lpad(t.game_id::VARCHAR, 10, '0'), 1, 3) = '002';
"""

# Original (spec 3.6): L-bar is the margin of the possession's offense at its start, reconstructed
# from cumulative model_points within the game (model_row has no explicit score columns).
LEAD_SQL = """
CREATE OR REPLACE TEMP TABLE lead AS
WITH r AS (
  SELECT game_id, game_date::DATE AS gdate, possession_seq,
    offense_team_id::BIGINT AS off_team, defense_team_id::BIGINT AS def_team,
    model_points::DOUBLE AS pts, stream_revision
  FROM read_parquet({model_row}) WHERE season_type = 'regular'
), x AS (
  SELECT *, least(off_team, def_team) AS ref,
    CASE WHEN off_team = least(off_team, def_team) THEN pts ELSE -pts END AS signed
  FROM r
), y AS (
  SELECT *, coalesce(sum(signed) OVER (PARTITION BY game_id, stream_revision
    ORDER BY possession_seq ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING), 0) AS diff
  FROM x
)
SELECT gdate, off_team AS team, sum(CASE WHEN off_team = ref THEN diff ELSE -diff END) AS lsum,
  count(*)::DOUBLE AS n
FROM y GROUP BY gdate, off_team;
"""
GLOBAL_SQL = """
CREATE TABLE IF NOT EXISTS desc_player (arm VARCHAR, season INT, player BIGINT, bpm DOUBLE,
  obpm DOUBLE, mp DOUBLE, g DOUBLE);
CREATE TABLE IF NOT EXISTS desc_team (season INT, team BIGINT, t DOUBLE, t_o DOUBLE);
"""


def season_label(year: int) -> str:
    return f"{year}-{(year + 1) % 100:02d}"


def listed_case(column: str) -> str:
    cases = " ".join(f"WHEN '{k}' THEN {v}" for k, v in spec.LISTED.items())
    return f"CASE {column} {cases} ELSE {spec.LISTED_MISSING} END"


def load_roster(db: duckdb.DuckDBPyConnection, path: Path | None) -> None:
    """``roster(player, pos)`` from one SportsDataverse file; empty when the file is absent."""
    if path is None:
        db.execute("CREATE OR REPLACE TEMP TABLE roster (player BIGINT, pos DOUBLE)")
        return
    db.execute(
        "CREATE OR REPLACE TEMP TABLE roster AS SELECT player_id::BIGINT AS player, "
        f"{listed_case('first(position ORDER BY team_id, position)')} AS pos "
        f"FROM read_parquet({_quote(str(path))}) WHERE player_id IS NOT NULL AND position IS NOT NULL "
        "GROUP BY player_id"
    )


def load_lead(db: duckdb.DuckDBPyConnection, model_row: Path | None) -> None:
    if model_row is None:
        db.execute(
            "CREATE OR REPLACE TEMP TABLE lead (gdate DATE, team BIGINT, lsum DOUBLE, n DOUBLE)"
        )
    else:
        db.execute(LEAD_SQL.format(model_row=_quote(str(model_row))))


# --- SQL generation ----------------------------------------------------------------------------


def _num(value: float) -> str:
    return f"({value!r})"


def _interp_sql(pair: tuple[float, float], var: str) -> str:
    if pair[0] == pair[1]:
        return _num(pair[0])
    return f"({pair[0]!r} + ({pair[1] - pair[0]!r}) * ({var} - 1) / 4)"


def raw_sql(kind: str) -> str:
    """Raw BPM or OBPM over columns position, role and the per-100 rates (spec 3.4)."""
    terms = [
        f"{_interp_sql(p, 'position')} * {name if name == 'adj_pts' else name + '100'}"
        for name, p in spec.POSITION_COEF[kind].items()
    ]
    terms += [f"{_interp_sql(p, 'role')} * {name}100" for name, p in spec.ROLE_COEF[kind].items()]
    terms.append(f"(-{spec.POSITION_CONST[kind]!r} * greatest(3 - position, 0) / 2)")
    terms.append(f"({spec.ROLE_CONST[kind]!r} * (role - 3) / 2)")
    return " + ".join(terms)


def _div(num: str, den: str) -> str:
    return f"coalesce(({num}) / nullif({den}, 0), 0)"


def _wavg(column: str) -> str:
    """Possession-weighted mean over stints (minutes if the player has no possessions)."""
    return (
        f"CASE WHEN sum(poss) > 0 THEN sum(poss * {column}) / sum(poss) "
        f"ELSE sum(mp * {column}) / sum(mp) END"
    )


TEAM_SQL = """
CREATE OR REPLACE TEMP TABLE tcum AS
SELECT c.cutoff, t.team, count(*)::DOUBLE games, sum(pts) pts, sum(opp_pts) opp_pts,
  sum(poss) poss, sum(opp_poss) opp_poss, sum(fga) fga, sum(fta) fta, sum(oreb + dreb) trb,
  sum(ast) ast, sum(stl) stl, sum(blk) blk, sum(pf) pf
FROM cutoffs c JOIN tg t ON t.gdate < c.cutoff GROUP BY ALL;
CREATE OR REPLACE TEMP TABLE tlg AS
SELECT cutoff, 100 * sum(pts) / sum(poss) AS lg,
  sum(pts) / sum(fga + {fta_w} * fta) AS lg_pptsa
FROM tcum GROUP BY cutoff;
CREATE OR REPLACE TEMP TABLE tbox AS
SELECT t.*, 100 * t.pts / t.poss - l.lg AS box_o, l.lg - 100 * t.opp_pts / t.opp_poss AS box_d
FROM tcum t JOIN tlg l USING (cutoff);
CREATE OR REPLACE TEMP TABLE tsos AS
SELECT c.cutoff, g.team,
  sum(g.poss * o.box_d) / sum(g.poss) AS sos_o, sum(g.poss * o.box_o) / sum(g.poss) AS sos_d
FROM cutoffs c JOIN tg g ON g.gdate < c.cutoff
JOIN tbox o ON o.cutoff = c.cutoff AND o.team = g.opp
GROUP BY ALL;
CREATE OR REPLACE TEMP TABLE tlead AS
SELECT c.cutoff, l.team, sum(l.lsum) / sum(l.n) AS lbar
FROM cutoffs c JOIN lead l ON l.gdate < c.cutoff GROUP BY ALL;
CREATE OR REPLACE TEMP TABLE team AS
SELECT b.cutoff, b.team, b.games AS tm_games, b.pts AS tm_pts, b.poss AS tm_poss,
  b.fga AS tm_fga, b.fta AS tm_fta, b.trb AS tm_trb, b.ast AS tm_ast, b.stl AS tm_stl,
  b.blk AS tm_blk, b.pf AS tm_pf, l.lg, l.lg_pptsa, b.box_o, b.box_d,
  coalesce(s.sos_o, 0) AS sos_o, coalesce(s.sos_d, 0) AS sos_d, coalesce(e.lbar, 0) AS lbar
FROM tbox b JOIN tlg l USING (cutoff)
LEFT JOIN tsos s USING (cutoff, team) LEFT JOIN tlead e USING (cutoff, team);
"""

STINT_SQL = """
CREATE OR REPLACE TEMP TABLE st0 AS
SELECT c.cutoff, d.team, d.player, sum(min) mp, count(*)::DOUBLE g, sum(poss) poss,
  sum(fga) fga, sum(fg3m) fg3m, sum(fta) fta, sum(pts) pts, sum(oreb) oreb, sum(dreb) dreb,
  sum(ast) ast, sum(stl) stl, sum(blk) blk, sum(tov) tov, sum(pf) pf
FROM cutoffs c JOIN bd d ON d.gdate < c.cutoff GROUP BY ALL;
CREATE OR REPLACE TEMP TABLE st1 AS
WITH a AS (
  SELECT s.*, t.*  EXCLUDE (cutoff, team),
    dense_rank() OVER (ORDER BY s.cutoff, s.team) - 1 AS gid,
    5 * s.poss / nullif(sum(s.poss) OVER (PARTITION BY s.cutoff, s.team), 0) AS sh,
    {listed} AS listed
  FROM st0 s JOIN team t ON t.cutoff = s.cutoff AND t.team = s.team
  LEFT JOIN roster r ON r.player = s.player
), b AS (
  SELECT *, coalesce(sh, 0) AS share, (fga + {fta_w} * fta) AS tsa,
    tm_pts / (tm_fga + {fta_w} * tm_fta) AS pptsa
  FROM a
), p AS (
  SELECT *, pts - tsa * (pptsa - {thr}) AS thr_pts,
    {pct_trb} AS pct_trb, {pct_stl} AS pct_stl, {pct_pf} AS pct_pf, {pct_ast} AS pct_ast,
    {pct_blk} AS pct_blk,
    {pct_thr} AS pct_thr
  FROM b
), q AS (
  SELECT *,
    {c0} + {c1} * pct_trb + {c2} * pct_stl + {c3} * pct_pf + {c4} * pct_ast + {c5} * pct_blk
      AS pos_reg,
    {r0} + {r1} * pct_ast + {r2} * pct_thr AS role_reg
  FROM p
)
SELECT *,
  (mp * pos_reg + {shrink} * listed) / (mp + {shrink}) AS pos1,
  (mp * role_reg + {shrink} * {role_prior}) / (mp + {shrink}) AS role1,
  {rates}
FROM q;
"""


def _stint_sql() -> str:
    def pct(col: str, team: str) -> str:
        return _div(col, f"{team} * share")

    p = spec.POS_REG
    r = spec.ROLE_REG
    return STINT_SQL.format(
        listed="coalesce(r.pos, %r)" % spec.LISTED_MISSING,
        fta_w=spec.FTA_WEIGHT,
        thr=spec.THRESH_OFFSET,
        pct_trb=pct("(oreb + dreb)", "tm_trb"),
        pct_stl=pct("stl", "tm_stl"),
        pct_pf=pct("pf", "tm_pf"),
        pct_ast=pct("ast", "tm_ast"),
        pct_blk=pct("blk", "tm_blk"),
        pct_thr=pct(
            "thr_pts",
            f"({spec.THRESH_OFFSET} * tm_fga + {spec.THRESH_OFFSET} * {spec.FTA_WEIGHT} * tm_fta)",
        ),
        c0=_num(p[0]),
        c1=_num(p[1]),
        c2=_num(p[2]),
        c3=_num(p[3]),
        c4=_num(p[4]),
        c5=_num(p[5]),
        r0=_num(r[0]),
        r1=_num(r[1]),
        r2=_num(r[2]),
        shrink=spec.SHRINK_MINUTES,
        role_prior=spec.ROLE_PRIOR,
        rates=", ".join(
            f"{_div(f'100 * {c}', 'poss')} AS {c}100"
            for c in (
                "pts",
                "tsa",
                "fg3m",
                "ast",
                "tov",
                "oreb",
                "dreb",
                "stl",
                "blk",
                "pf",
                "fga",
                "fta",
            )
        ),
    )


def _lead_sql(arm: Arm) -> str:
    return "coalesce(lbar, 0)" if arm.lead else "0.0"


def target_sql(arm: Arm, clock: str) -> str:
    """``tgt(cutoff, team, t, t_o)``: the arm's team targets (spec 3.6)."""
    sos_o = "box_o + sos_o" if arm.team != "raw" else "box_o"
    sos_d = "box_d + sos_d" if arm.team != "raw" else "box_d"
    lead = _lead_sql(arm)
    base = (
        f"SELECT cutoff, team, tm_poss, {sos_o} + {sos_d} + {spec.LEAD_BPM} * {lead} AS t0, "
        f"{sos_o} + {spec.LEAD_OBPM} * {lead} AS to0 FROM team"
    )
    if arm.team == "pad" and clock == "asof":
        pad = (
            f"SELECT b.cutoff, b.team, (b.t0 * b.tm_poss + {spec.X_TEAM} * coalesce(p.t, 0)) / "
            f"(b.tm_poss + {spec.X_TEAM}) AS t, (b.to0 * b.tm_poss + {spec.X_TEAM} * "
            f"coalesce(p.t_o, 0)) / (b.tm_poss + {spec.X_TEAM}) AS t_o "
            f"FROM ({base}) b LEFT JOIN prior_t p ON p.team = b.team"
        )
        return f"CREATE OR REPLACE TEMP TABLE tgt AS {pad}"
    return f"CREATE OR REPLACE TEMP TABLE tgt AS SELECT cutoff, team, t0 AS t, to0 AS t_o FROM ({base})"


def points_shift_sql(arm_pts: str, b_fit: float) -> str:
    """Adjusted-points shift per 100 (spec 3.5): TSA100 * (B - team PPTSA)."""
    if arm_pts == "off":
        return "0.0"
    baseline = repr(b_fit) if arm_pts == "fit" else "lg_pptsa"
    return f"tsa100 * ({baseline} - pptsa)"


def set_normalization(db: duckdb.DuckDBPyConnection) -> None:
    """``kk(gid, kp, kr)``: per-team constants for position and role (spec 3.2, 3.3)."""
    data = db.execute("SELECT gid, mp, pos1, role1 FROM st1 ORDER BY gid").fetchnumpy()
    db.execute("CREATE OR REPLACE TEMP TABLE kk (gid BIGINT, kp DOUBLE, kr DOUBLE)")
    if len(data["gid"]) == 0:
        return
    gid = np.asarray(data["gid"], dtype=np.int64)
    n = int(gid.max()) + 1
    mp = np.asarray(data["mp"], dtype=np.float64)
    kp = spec.normalize_shift(np.asarray(data["pos1"], dtype=np.float64), mp, gid, n)
    kr = spec.normalize_shift(np.asarray(data["role1"], dtype=np.float64), mp, gid, n)
    db.execute(
        "INSERT INTO kk SELECT unnest(?), unnest(?), unnest(?)",
        [list(range(n)), kp.tolist(), kr.tolist()],
    )


def prepare_clock(db: duckdb.DuckDBPyConnection, clock: str, b_fit: float, year: int) -> None:
    """Team table, stint table and normalization constants for one clock (arm independent)."""
    db.execute(TEAM_SQL.format(fta_w=spec.FTA_WEIGHT))
    db.execute(_stint_sql())
    set_normalization(db)
    shift_fit = points_shift_sql("fit", b_fit)
    shift_season = points_shift_sql("season", b_fit)
    db.execute(
        f"""
        CREATE OR REPLACE TEMP TABLE base AS
        WITH x AS (
          SELECT s.*, least(greatest(s.pos1 + k.kp, 1), 5) AS position,
            least(greatest(s.role1 + k.kr, 1), 5) AS role,
            {shift_fit} AS shift_fit, {shift_season} AS shift_season
          FROM st1 s JOIN kk k USING (gid)
        )
        SELECT cutoff, player, sum(mp) mp, sum(g) g, sum(poss) poss, sum(share) share,
          {_wavg("position")} AS position, {_wavg("role")} AS role,
          {_wavg("shift_fit")} AS pts_shift_fit, {_wavg("shift_season")} AS pts_shift_season
        FROM x GROUP BY cutoff, player
        """
    )
    if clock == "asof":
        db.execute(
            f"""
            CREATE OR REPLACE TEMP TABLE uni AS
            SELECT cutoff, player, mp, g, poss, share, position, role, pts_shift_fit,
              pts_shift_season FROM base
            UNION ALL
            SELECT c.cutoff, k.player, 0.0, 0.0, 0.0, 0.0, NULL, NULL, NULL, NULL
            FROM cutoffs c CROSS JOIN (SELECT DISTINCT player FROM desc_player
              WHERE season = {year - 1}) k
            WHERE NOT EXISTS (SELECT 1 FROM base b WHERE b.cutoff = c.cutoff
              AND b.player = k.player)
            """
        )
    else:
        db.execute(
            "CREATE OR REPLACE TEMP TABLE uni AS SELECT cutoff, player, mp, g, poss, share, "
            "position, role, pts_shift_fit, pts_shift_season FROM base"
        )


def run_arm(db: duckdb.DuckDBPyConnection, arm: Arm, clock: str, b_fit: float, year: int) -> float:
    """Materialize ``arm_<name>`` and ``sb`` (stint level) for one arm and clock.

    Returns the largest absolute violation of the team invariants (0.0 for arms without a target).
    """
    position = "3.0" if arm.pos3 else "least(greatest(s.pos1 + k.kp, 1), 5)"
    role = "3.0" if arm.pos3 else "least(greatest(s.role1 + k.kr, 1), 5)"
    db.execute(target_sql(arm, clock))
    shift = points_shift_sql(arm.pts, b_fit)
    team_adjusted = arm.team != "off"
    c_b = "(t - sum(sh * raw_b) OVER w) / nullif(sum(sh) OVER w, 0)" if team_adjusted else "0.0"
    c_o = "(t_o - sum(sh * raw_o) OVER w) / nullif(sum(sh) OVER w, 0)" if team_adjusted else "0.0"
    db.execute(
        f"""
        CREATE OR REPLACE TEMP TABLE sb AS
        WITH x AS (
          SELECT s.*, {position} AS position, {role} AS role
          FROM st1 s JOIN kk k USING (gid)
        ), y AS (
          SELECT *, {shift} AS shift FROM x
        ), z AS (
          SELECT y.*, y.pts100 + y.shift AS adj_pts FROM y
        ), r AS (
          SELECT *, {raw_sql("bpm")} AS raw_b, {raw_sql("obpm")} AS raw_o FROM z
        ), j AS (
          SELECT r.*, g.t, g.t_o FROM r JOIN tgt g USING (cutoff, team)
        ), c AS (
          SELECT *, coalesce({c_b}, 0) AS c_b, coalesce({c_o}, 0) AS c_o FROM j
          WINDOW w AS (PARTITION BY cutoff, team)
        )
        SELECT *, raw_b + c_b AS pre_b, raw_o + c_o AS pre_o FROM c
        """
    )
    violation = 0.0
    if team_adjusted:
        row = db.execute(
            "SELECT coalesce(max(greatest(abs(sb_b - t), abs(sb_o - t_o))), 0) FROM ("
            "SELECT t, t_o, sum(sh * pre_b) AS sb_b, sum(sh * pre_o) AS sb_o FROM sb "
            "GROUP BY cutoff, team, t, t_o)"
        ).fetchall()
        violation = float(row[0][0])
    vorp = f"sum((pre_b + {spec.VORP_REPLACEMENT}) * sh * tm_games / {spec.SEASON_GAMES})"
    db.execute(
        f"""
        CREATE OR REPLACE TEMP TABLE pa AS
        SELECT cutoff, player, sum(mp) mp, {_wavg("raw_b")} AS raw_bpm, {_wavg("raw_o")} AS raw_obpm,
          {_wavg("c_b")} AS team_c, {_wavg("c_o")} AS team_c_o, {_wavg("pre_b")} AS pre_bpm,
          {_wavg("pre_o")} AS pre_obpm, {vorp} AS vorp
        FROM sb GROUP BY cutoff, player
        """
    )
    if clock == "season":
        final = (
            "SELECT u.cutoff, u.player, a.raw_bpm, a.raw_obpm, a.raw_bpm - a.raw_obpm AS raw_dbpm, "
            "a.team_c, a.team_c_o, a.pre_bpm, a.pre_obpm, a.pre_bpm AS bpm, a.pre_obpm AS obpm, "
            "a.pre_bpm - a.pre_obpm AS dbpm, a.vorp FROM uni u JOIN pa a USING (cutoff, player)"
        )
    else:
        db.execute(
            "CREATE OR REPLACE TEMP TABLE carry AS "
            f"WITH d AS (SELECT *, {spec.EST_INTERCEPT} + {spec.EST_SLOPE} * mp / "
            f"(g + {spec.EST_GAMES_OFFSET}) AS est, greatest(0, ({spec.FULL_MINUTES} - mp) / 3) "
            f"AS w FROM desc_player WHERE arm = '{arm.name}' AND season = {year - 1}) "
            "SELECT player, (mp * bpm + w * est) / (mp + w) AS bpm, "
            f"(mp * obpm + w * est * {spec.OBPM_SPLIT!r}) / (mp + w) AS obpm FROM d"
        )
        est = f"({spec.EST_INTERCEPT} + {spec.EST_SLOPE} * u.mp / (u.g + {spec.EST_GAMES_OFFSET}))"
        tb = f"coalesce(k.bpm, {est})" if arm.carry else est
        to = (
            f"coalesce(k.obpm, {est} * {spec.OBPM_SPLIT!r})"
            if arm.carry
            else f"{est} * {spec.OBPM_SPLIT!r}"
        )
        w = f"greatest(0, ({spec.FULL_MINUTES} - u.mp) / 3)"
        final = f"""
            SELECT u.cutoff, u.player, a.raw_bpm, a.raw_obpm, a.raw_bpm - a.raw_obpm AS raw_dbpm,
              a.team_c, a.team_c_o, a.pre_bpm, a.pre_obpm,
              (u.mp * coalesce(a.pre_bpm, 0) + {w} * {tb}) / (u.mp + {w}) AS bpm,
              (u.mp * coalesce(a.pre_obpm, 0) + {w} * {to}) / (u.mp + {w}) AS obpm,
              NULL::DOUBLE AS vorp
            FROM uni u LEFT JOIN pa a USING (cutoff, player) LEFT JOIN carry k
              ON k.player = u.player"""
        final = f"SELECT *, bpm - obpm AS dbpm FROM ({final})"
        final = (
            "SELECT cutoff, player, raw_bpm, raw_obpm, raw_dbpm, team_c, team_c_o, pre_bpm, "
            "pre_obpm, bpm, obpm, dbpm, vorp FROM (" + final + ")"
        )
    db.execute(f"CREATE OR REPLACE TEMP TABLE arm_{arm.name} AS {final}")
    return violation


# --- Season driver -----------------------------------------------------------------------------


def run_clock(
    db: duckdb.DuckDBPyConnection,
    year: int,
    clock: str,
    b_fit: float,
    arms: tuple[Arm, ...] = ARMS,
) -> dict[str, Any]:
    """Compute every arm for one season and clock; leaves ``out_<clock>`` with the wide result.

    Requires ``bd``, ``tg``, ``lead``, ``roster``, ``cutoffs``, ``prior_t`` and (as of) the
    previous season's rows in ``desc_player``.
    """
    prepare_clock(db, clock, b_fit, year)
    violations: dict[str, float] = {}
    for arm in arms:
        violations[arm.name] = run_arm(db, arm, clock, b_fit, year)
        if clock == "season":
            db.execute(
                f"INSERT INTO desc_player SELECT '{arm.name}', {year}, a.player, a.bpm, a.obpm, "
                f"u.mp, u.g FROM arm_{arm.name} a JOIN uni u USING (cutoff, player)"
            )
            if arm.name == "bpm2":  # T-pad's prior-season target (spec 3.6)
                db.execute(f"INSERT INTO desc_team SELECT {year}, team, t, t_o FROM tgt")
    select = ", ".join(
        f"{a.name}.{c} AS {a.name}_{c}"
        for a in arms
        for c in (*FINAL_COLUMNS, *PLAYER_COLUMNS, *(("vorp",) if clock == "season" else ()))
    )
    joins = " ".join(
        f"LEFT JOIN arm_{a.name} {a.name} ON {a.name}.cutoff = u.cutoff "
        f"AND {a.name}.player = u.player"
        for a in arms
    )
    db.execute(
        f"CREATE OR REPLACE TEMP TABLE out_{clock} AS SELECT {year} AS season, '{clock}' AS clock, "
        f"u.*, {select} FROM uni u {joins} ORDER BY u.cutoff, u.player"
    )
    return {"invariant_violation": violations}


def check_complete(db: duckdb.DuckDBPyConnection, clock: str, arms: tuple[Arm, ...] = ARMS) -> int:
    """Fail on any NULL or non-finite final rating; returns the number of rows checked."""
    bad_terms = " OR ".join(
        f"{a.name}_{c} IS NULL OR NOT isfinite({a.name}_{c})" for a in arms for c in PLAYER_COLUMNS
    )
    bad = db.execute(f"SELECT count(*) FROM out_{clock} WHERE {bad_terms}").fetchall()[0][0]
    if bad:
        raise ValueError(f"{clock}: {bad} rows with missing or non-finite final ratings")
    raw_bad = " OR ".join(
        f"({a.name}_raw_bpm IS NOT NULL AND (NOT isfinite({a.name}_raw_bpm) "
        f"OR NOT isfinite({a.name}_pre_bpm) OR NOT isfinite({a.name}_pre_obpm)))"
        for a in arms
    )
    bad = db.execute(f"SELECT count(*) FROM out_{clock} WHERE {raw_bad}").fetchall()[0][0]
    if bad:
        raise ValueError(f"{clock}: {bad} rows with non-finite intermediates")
    return int(db.execute(f"SELECT count(*) FROM out_{clock}").fetchall()[0][0])


# --- Build -------------------------------------------------------------------------------------


def fit_baseline(data_root: Path, digests: dict[str, str]) -> float:
    """B (spec 3.5, Original): league PTS per TSA over the pinned 2003-04 to 2015-16 team logs."""
    db = duckdb.connect()
    totals = np.zeros(2)
    for year in spec.FIT_SEASONS:
        _, team = _box_paths(data_root / "raw", year)
        digests[str(team)] = _sha256(team)
        pts, tsa = db.execute(
            f"SELECT sum(pts::DOUBLE), sum(fga::DOUBLE + {spec.FTA_WEIGHT} * fta::DOUBLE) "
            f"FROM read_parquet({_quote(str(team))}) "
            "WHERE substr(lpad(game_id::VARCHAR, 10, '0'), 1, 3) = '002'"
        ).fetchall()[0]
        totals += (pts, tsa)
    db.close()
    return float(totals[0] / totals[1])


def _git_commit() -> str | None:
    try:
        out = subprocess.run(
            ["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True
        )
    except (OSError, subprocess.CalledProcessError):
        return None
    return out.stdout.strip()


def _model_row(data_root: Path, source: SeasonSource, digests: dict[str, str]) -> Path:
    rows = data_root / "processed" / source.label / source.row_set
    _verify(rows / "manifest.json", source.row_manifest_sha256)
    listed = {
        a["filename"]: a["sha256"]
        for a in json.loads((rows / "manifest.json").read_bytes())["output_artifacts"]
    }
    path = rows / "model_row.parquet"
    digests[str(path)] = _verify(path, listed["model_row.parquet"])
    return path


def _write(db: duckdb.DuckDBPyConnection, out: Path, year: int, clock: str) -> tuple[str, str]:
    name = f"{season_label(year)}.{clock}.parquet"
    db.execute(f"COPY out_{clock} TO {_quote(str(out / name))} (FORMAT parquet, COMPRESSION zstd)")
    return name, _sha256(out / name)


def build(data_root: Path, out: Path, seasons: list[int] | None = None) -> dict[str, Any]:
    if out.exists():
        raise FileExistsError(f"{out} exists; each build uses a new output directory")
    started = time.time()
    digests: dict[str, str] = {}
    b_fit = fit_baseline(data_root, digests)
    sources = {s.year: s for s in season_sources()}
    years = sorted(y for y in BOX_PINS if y >= 2003 and (seasons is None or y in seasons))
    staging = out.with_name(out.name + ".partial")
    staging.mkdir(parents=True)
    temp = staging / "duckdb-temp"
    temp.mkdir()
    db = duckdb.connect(str(staging / "work.duckdb"))
    db.execute(f"SET temp_directory = {_quote(str(temp))}")
    db.execute("SET memory_limit = '6GB'")
    db.execute(GLOBAL_SQL)
    files: dict[str, str] = {}
    cutoffs: dict[str, int] = {}
    rows: dict[str, int] = {}
    no_rows: list[int] = []
    violations: dict[str, float] = {}
    for year in years:
        player_box, team_box = _box_paths(data_root / "raw", year)
        digests[str(player_box)] = _sha256(player_box)
        digests[str(team_box)] = _sha256(team_box)
        db.execute(
            BOX_SQL.format(player_box=_quote(str(player_box)), team_box=_quote(str(team_box)))
        )
        source = sources.get(year)
        if source is None:
            no_rows.append(year)
            load_lead(db, None)
        else:
            load_lead(db, _model_row(data_root, source, digests))
        for clock in ("season", "asof"):
            # Spec 4: descriptive uses the season's own roster file, as-of the previous one.
            roster = (
                data_root / ROSTERS / f"rosters_{year + 1 if clock == 'season' else year}.parquet"
            )
            if roster.exists():
                digests[str(roster)] = _sha256(roster)
                load_roster(db, roster)
            else:
                load_roster(db, None)
            if clock == "season":
                db.execute(
                    f"CREATE OR REPLACE TEMP TABLE cutoffs AS SELECT DATE '{DESCRIPTIVE}' AS cutoff"
                )
            else:
                db.execute(
                    "CREATE OR REPLACE TEMP TABLE cutoffs AS SELECT DISTINCT gdate AS cutoff FROM tg"
                )
                db.execute(
                    "CREATE OR REPLACE TEMP TABLE prior_t AS SELECT team, t, t_o FROM desc_team "
                    f"WHERE season = {year - 1}"
                )
            info = run_clock(db, year, clock, b_fit)
            for arm, v in info["invariant_violation"].items():
                violations[f"{arm}:{clock}"] = max(violations.get(f"{arm}:{clock}", 0.0), v)
            rows[f"{year}:{clock}"] = check_complete(db, clock)
            cutoffs[f"{year}:{clock}"] = int(
                db.execute("SELECT count(*) FROM cutoffs").fetchall()[0][0]
            )
            name, digest = _write(db, staging, year, clock)
            files[name] = digest
    worst = max(violations.values(), default=0.0)
    if worst > INVARIANT_TOL:
        raise ValueError(f"team invariant violated by {worst}")
    db.close()
    (staging / "work.duckdb").unlink()
    temp.rmdir()
    manifest = {
        "contract": CONTRACT,
        "code_sha256": {
            "rating.py": _sha256(Path(__file__)),
            "spec.py": _sha256(Path(spec.__file__)),
        },
        "b_fit": b_fit,
        "b_fit_seasons": [min(spec.FIT_SEASONS), max(spec.FIT_SEASONS)],
        "arms": [dataclasses.asdict(a) for a in ARMS],
        "seasons": years,
        "seasons_without_lead_rows": no_rows,
        "inputs": digests,
        "outputs": files,
        "rows": rows,
        "cutoffs": cutoffs,
        "max_invariant_violation": worst,
        "git_commit": _git_commit(),
        "runtime_seconds": round(time.time() - started, 1),
        "peak_rss_bytes": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
    }
    (staging / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    staging.rename(out)
    return manifest


def summarize(build_dir: Path) -> dict[str, Any]:
    """Aggregate sanity statistics (no player-level data) from a finished build."""
    manifest = json.loads((build_dir / "manifest.json").read_bytes())
    db = duckdb.connect()
    season = _quote(str(build_dir / "*.season.parquet"))
    asof = _quote(str(build_dir / "*.asof.parquet"))
    names = (
        "season",
        "players",
        "raw_mean_before_team_adjustment",
        "final_mean",
        "team_constant_p05",
        "team_constant_median",
        "team_constant_p95",
        "position_mean",
        "position_sd",
        "role_mean",
        "role_sd",
        "vorp_total",
        "bpm_min_over_1000_min",
        "bpm_max_over_1000_min",
        "short_sample_abs_bpm_over_15",
    )
    per_season = []
    for row in db.execute(
        f"""
        SELECT season, count(*), sum(mp * bpm2_raw_bpm) / sum(mp), sum(mp * bpm2_bpm) / sum(mp),
          quantile_cont(bpm2_team_c, 0.05), quantile_cont(bpm2_team_c, 0.5),
          quantile_cont(bpm2_team_c, 0.95), sum(mp * position) / sum(mp),
          sqrt(sum(mp * power(position, 2)) / sum(mp) - power(sum(mp * position) / sum(mp), 2)),
          sum(mp * role) / sum(mp),
          sqrt(sum(mp * power(role, 2)) / sum(mp) - power(sum(mp * role) / sum(mp), 2)),
          sum(bpm2_vorp), min(bpm2_bpm) FILTER (WHERE mp >= 1000),
          max(bpm2_bpm) FILTER (WHERE mp >= 1000),
          count(*) FILTER (WHERE mp < 100 AND abs(bpm2_bpm) > 15)
        FROM read_parquet({season}) GROUP BY season ORDER BY season
        """
    ).fetchall():
        per_season.append(
            {
                k: (round(v, 4) if isinstance(v, float) else v)
                for k, v in zip(names, row, strict=True)
            }
        )
    drift = [r["raw_mean_before_team_adjustment"] for r in per_season]
    arms = [a["name"] for a in manifest["arms"]]
    bad = {
        clock: db.execute(
            "SELECT "
            + ", ".join(
                f"count(*) FILTER (WHERE {a}_{c} IS NULL OR NOT isfinite({a}_{c}))"
                for a in arms
                for c in PLAYER_COLUMNS
            )
            + f" FROM read_parquet({path})"
        ).fetchall()[0]
        for clock, path in (("season", season), ("asof", asof))
    }
    labels = [f"{a}_{c}" for a in arms for c in PLAYER_COLUMNS]
    carry_names = (
        "season",
        "carry_only_rows",
        "carry_only_abs_over_15",
        "played_abs_over_15",
        "rows",
        "cutoffs",
    )
    carry = db.execute(
        f"""
        SELECT season, count(*) FILTER (WHERE mp = 0),
          count(*) FILTER (WHERE mp = 0 AND abs(bpm2_bpm) > 15),
          count(*) FILTER (WHERE mp > 0 AND abs(bpm2_bpm) > 15),
          count(*), count(DISTINCT cutoff)
        FROM read_parquet({asof}) GROUP BY season ORDER BY season
        """
    ).fetchall()
    return {
        "contract": manifest["contract"],
        "manifest_sha256": _sha256(build_dir / "manifest.json"),
        "git_commit": manifest["git_commit"],
        "runtime_seconds": manifest["runtime_seconds"],
        "peak_rss_bytes": manifest["peak_rss_bytes"],
        "b_fit": manifest["b_fit"],
        "arms": arms,
        "seasons_without_lead_rows": manifest["seasons_without_lead_rows"],
        "max_invariant_violation": manifest["max_invariant_violation"],
        "nonfinite_or_null_final_ratings": {
            clock: dict(zip(labels, v, strict=True)) for clock, v in bad.items()
        },
        "raw_mean_drift": {
            "min": min(drift),
            "max": max(drift),
            "range": round(max(drift) - min(drift), 4),
            "exceeds_one_point": max(drift) - min(drift) > 1.0,
        },
        "descriptive": per_season,
        "asof_carry": [dict(zip(carry_names, r, strict=True)) for r in carry],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data_root", type=Path)
    parser.add_argument("out", type=Path, help="new output directory")
    parser.add_argument("--season", type=int, action="append", help="start year, repeatable")
    parser.add_argument("--summary", type=Path, help="write summary statistics of out to a file")
    args = parser.parse_args()
    if args.summary is not None:
        args.summary.write_text(json.dumps(summarize(args.out), indent=2, sort_keys=True) + "\n")
        return
    manifest = build(args.data_root, args.out, args.season)
    print(
        json.dumps(
            {
                "outputs": len(manifest["outputs"]),
                "runtime_seconds": manifest["runtime_seconds"],
                "max_invariant_violation": manifest["max_invariant_violation"],
            }
        )
    )


if __name__ == "__main__":
    main()
