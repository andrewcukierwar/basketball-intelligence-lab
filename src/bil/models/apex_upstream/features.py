"""Build APEX 2026–27 possessions, pre-tip player universe and lagged enrichment.

The daily player universe consists only of prior appearances (450 days), draft
cohorts and candidates already known to the T-30 model. Neither stand-in box
scores nor same-day appearances seed a player's first rating.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import duckdb
import numpy as np

from bil.models import bil_xrapm_pure as pure
from bil.models.apex.config import AUTHORIZED_LIVE_SEASON_END, require_admissible_season

from .config import BuildConfig


def build_features(cfg: BuildConfig) -> None:
    """Consume minutes_v2 and complete the pre-rating feature artifacts."""
    require_admissible_season(
        2027, max_season_end=AUTHORIZED_LIVE_SEASON_END, allow_authorized_2027=True
    )
    panels = cfg.out / "panels"
    panels.mkdir()
    for y in range(1996, 2026):
        shutil.copyfile(cfg.panels / f"{y}.npz", panels / f"{y}.npz")
    with _connect(cfg) as db:
        _live_panel(db, cfg)
    with _connect(cfg) as db:
        _box_logs(db, cfg)
        _schedule_and_candidates(db, cfg)
        _player_index(db, cfg)
    with _connect(cfg) as db:
        _enrich(db, cfg)


def _connect(cfg: BuildConfig) -> duckdb.DuckDBPyConnection:
    db = duckdb.connect(
        config={
            "threads": 4,
            "memory_limit": "2GB",
            "temp_directory": str(cfg.out / "tmp"),
            "preserve_insertion_order": False,
        }
    )
    db.execute("SET VARIABLE excluded = ?", [sorted(cfg.standins)])
    db.execute("SET VARIABLE cutoff = ?", [cfg.day])
    db.execute("""CREATE MACRO played(g,d) AS (
         d::DATE <= getvariable('cutoff')
         AND NOT list_contains(getvariable('excluded')::VARCHAR[], lpad(g::VARCHAR, 10, '0'))
    )""")
    return db


def _live_panel(c: duckdb.DuckDBPyConnection, cfg: BuildConfig) -> None:
    """Use FT-aware games first, then reviewed stints from the live season."""
    out_p = cfg.out / "panels" / "2026.npz"
    ft_dir = cfg.split
    rv_dir = cfg.refresh / "season/data/processed/stint-split-v1-reviewed/2026-27"
    xpts_shot = cfg.refresh / "season/data/processed/features-v2-1-audited/2026-27/shot.parquet"

    c.execute(
        f"""
        CREATE TABLE seg AS
        WITH ft AS (
            SELECT game_id, stream_revision, possession_seq, stint_seq, period, game_date,
                   season_type, offense_team_id, defense_team_id, home_lineup_id, away_lineup_id,
                   control_points, possession_weight, possession_weight_ftaware
            FROM '{ft_dir}/possession_segment.parquet'
            WHERE season_type='regular' AND game_id LIKE '00226%' AND played(game_id, game_date)
        ),
        rv AS (
            SELECT game_id, stream_revision, possession_seq, stint_seq, period, game_date,
                   season_type, offense_team_id, defense_team_id, home_lineup_id, away_lineup_id,
                   control_points, possession_weight, possession_weight AS possession_weight_ftaware
            FROM '{rv_dir}/possession_segment.parquet'
            WHERE season_type='regular' AND game_id LIKE '00226%' AND played(game_id, game_date)
              AND game_id NOT IN (SELECT DISTINCT game_id FROM ft)
        )
        SELECT *, split_part(home_lineup_id, ':', 1) = offense_team_id AS ish
        FROM (SELECT * FROM ft UNION ALL SELECT * FROM rv)
        """
    )
    extra = (
        f"LEFT JOIN (SELECT game_id, stream_revision, seq, team_id, xpts FROM '{xpts_shot}') "
        "USING(game_id, stream_revision, seq, team_id)"
        if xpts_shot.exists()
        else "CROSS JOIN (SELECT NULL::DOUBLE xpts)"
    )
    c.execute(
        f"""
        CREATE TABLE att_all AS
        WITH fta AS (
            SELECT game_id, stream_revision, possession_seq, seq, team_id, shot_class, points_delta
            FROM '{ft_dir}/attempt_ledger.parquet' WHERE game_id IN (SELECT game_id FROM seg)
        ),
        rva AS (
            SELECT game_id, stream_revision, possession_seq, seq, team_id, shot_class, points_delta
            FROM '{rv_dir}/attempt_ledger.parquet'
            WHERE game_id IN (SELECT game_id FROM seg) AND game_id NOT IN (SELECT game_id FROM fta)
        )
        SELECT * FROM fta UNION ALL SELECT * FROM rva
        """
    )
    c.execute(
        f"""
        CREATE TABLE a AS
        SELECT game_id, stream_revision, possession_seq, team_id,
               countif(shot_class IN ('fg2','fg3')) fga, countif(shot_class='ft') fta0,
               sum(if(shot_class='ft', points_delta, 0)) ftm,
               sum(CASE WHEN shot_class='ft' THEN .76-points_delta WHEN shot_class='fg3' THEN 1.065-points_delta ELSE 0 END) luck,
               sum(coalesce(xpts-points_delta, 0)) dx, count(xpts) nx
        FROM att_all {extra} GROUP BY ALL
        """
    )
    z = c.execute(
        """
        WITH b AS (SELECT game_id, stream_revision, possession_seq, game_date, period, season_type,
        offense_team_id, defense_team_id, ish, offense_team_id team_id, sum(control_points) pts FROM seg GROUP BY ALL)
        SELECT game_id::INT g, possession_seq::INT q, date_diff('day', DATE '1970-01-01', game_date)::INT+719163 daynum,
        season_type='regular' reg, period per, offense_team_id::BIGINT ot, defense_team_id::BIGINT dt, ish,
        pts::DOUBLE pts, coalesce(fga,0)::DOUBLE fga, coalesce(fta0,0)::DOUBLE fta, coalesce(ftm,0)::DOUBLE ftm,
        coalesce(luck,0)::DOUBLE luck, coalesce(dx,0)::DOUBLE dx, coalesce(nx,0) nx
        FROM b LEFT JOIN a USING(game_id, stream_revision, possession_seq, team_id)
        ORDER BY game_date, game_id, possession_seq
        """
    ).fetchnumpy()
    cols = ",".join(
        f"string_split(split_part(if(ish,{a}_lineup_id,{b}_lineup_id),':',2),'-')[{i}]::INT {a}{i}"
        for a, b in [("home", "away"), ("away", "home")]
        for i in range(1, 6)
    )
    v = c.execute(
        f"SELECT game_id::INT g, possession_seq q, possession_weight::DOUBLE w, possession_weight_ftaware::DOUBLE ft, {cols} "
        "FROM seg ORDER BY game_date, game_id, possession_seq, stint_seq"
    ).fetchnumpy()
    if not len(v["g"]):
        raise ValueError("No completed 2026–27 possessions through cutoff")
    ix = (
        np.r_[True, (v["g"][1:] != v["g"][:-1]) | (v["q"][1:] != v["q"][:-1])].cumsum() - 1
    ).astype("int32")
    if not (np.array_equal(z["g"][ix], v["g"]) and np.array_equal(z["q"][ix], v["q"])):
        raise ValueError("Mismatched possession/segment keys")
    for a_k in ("w", "ft"):
        if not np.allclose(np.bincount(ix, v[a_k]), 1.0):
            raise ValueError(f"Possession weights do not sum to one: {a_k}")
    g, pts, per = z["g"], z["pts"], z["per"]
    home = z["ish"].astype(float) * 2 - 1
    cumul = np.cumsum(home * pts) - home * pts
    margin = (
        cumul
        - cumul[np.maximum.accumulate(np.where(np.r_[True, g[1:] != g[:-1]], np.arange(len(g)), 0))]
    ) * home
    ctx = np.column_stack(
        [home, margin, per == 2, per == 3, per == 4, per > 4, ~z["reg"], (~z["reg"]) * home]
    )
    actual = 100.0 * pts
    luck = actual + 100.0 * z["luck"]
    # A later game's xPTS coverage cannot change an earlier game's target.
    starts = np.flatnonzero(np.r_[True, g[1:] != g[:-1]])
    observed = np.add.reduceat(z["nx"], starts) > 0
    use_xpts = np.repeat(observed, np.diff(np.r_[starts, len(g)]))
    third = np.where(use_xpts, actual + 50.0 * z["dx"], 0.5 * (actual + luck))
    empty = (z["fga"] + z["fta"]) == 0
    tov = -110.0 * empty
    reb = 110.0 * (z["fga"] + 0.44 * z["fta"] + empty - 1.0)
    ft = 100.0 * (z["ftm"] - 1.1 * 0.44 * z["fta"])
    Y = np.column_stack([actual, luck, third, actual - tov - reb - ft, tov, reb, ft])
    if not (np.isfinite(Y).all() and np.allclose(Y[:, 3:].sum(1), actual)):
        raise ValueError("Invalid four-factor possession targets")
    arrays = dict(
        day=z["daynum"],
        gid=g,
        reg=z["reg"],
        ctx=ctx.astype("float32"),
        ot=z["ot"],
        dt=z["dt"],
        idx=ix,
        ft=v["ft"],
        base=v["w"],
        Y=Y.astype("float32"),
    )
    for side, key in [("home", "off"), ("away", "defn")]:
        arr = np.column_stack([v[f"{side}{i}"] for i in range(1, 6)])
        if not (arr > 0).all() or np.ma.getmaskarray(arr).any():
            raise ValueError(f"Invalid {side} player ID")
        arrays[key] = arr
    np.savez(out_p, **arrays)
    print(
        f"Built panel 2026-27: games={len(np.unique(g))}, poss={len(g):,}, xpts={int(z['nx'].sum()):,}",
        flush=True,
    )


def _resolve_box_sides(c: duckdb.DuckDBPyConnection, context: Path, season_end: int) -> None:
    """Validate both team sides before filling neutral-court player flags."""
    c.execute(
        """CREATE TEMP TABLE box_sides AS
        SELECT game_id::INT game_id,team_id::BIGINT team_id,game_date::DATE game_date,
               designated_home,neutral_site
        FROM read_parquet(?) WHERE season=?""",
        [str(context), season_end - 1],
    )
    mismatch = c.execute(
        """WITH sides AS (
        SELECT DISTINCT game_id,game_date,team_id,home FROM logs WHERE season_end=?
    )
    SELECT game_id FROM sides l LEFT JOIN box_sides b USING(game_id,game_date,team_id)
    GROUP BY game_id HAVING count(*)<>2 OR count(DISTINCT team_id)<>2
        OR count(designated_home)<>2 OR countif(designated_home)<>1
        OR bool_or(CASE WHEN home IS NULL THEN neutral_site IS NOT TRUE
                        ELSE home<>designated_home END)
    """,
        [season_end],
    ).fetchone()
    if mismatch:
        raise ValueError(f"Invalid player box sides for {mismatch[0]}")
    c.execute(
        """UPDATE logs l SET home=b.designated_home FROM box_sides b
        WHERE l.season_end=? AND l.game_id=b.game_id AND l.team_id=b.team_id
        AND l.game_date=b.game_date AND l.home IS NULL""",
        [season_end],
    )
    c.execute("DROP TABLE box_sides")


def _box_logs(c: duckdb.DuckDBPyConnection, cfg: BuildConfig) -> None:
    sql = []
    for y in range(1996, 2026):
        sql.append(
            f"SELECT {y + 1}::INT season_end, game_date::DATE game_date, game_id::INT game_id, "
            f"team_id::BIGINT team_id, player_id::BIGINT player_id, home::BOOL home, "
            f"game_id LIKE '004%' is_playoffs, min::DOUBLE m, pts::DOUBLE pts, "
            f"fg3a, fg3m, fga, fgm, ftm, fta, oreb, dreb, tov, ast, stl, blk, pf "
            f"FROM '{cfg.root}/data/{pure.log_path(y)[0]}' "
            f"WHERE (game_id LIKE '002%' OR game_id LIKE '004%') AND min > 0 AND game_date::DATE <= DATE '2026-06-30'"
        )
    sql.append(
        f"SELECT 2027::INT season_end, game_date::DATE game_date, game_id::INT game_id, "
        f"team_id::BIGINT team_id, player_id::BIGINT player_id, home::BOOL home, "
        f"FALSE is_playoffs, min::DOUBLE m, pts::DOUBLE pts, "
        f"fg3a, fg3m, fga, fgm, ftm, fta, oreb, dreb, tov, ast, stl, blk, pf "
        f"FROM '{cfg.refresh}/season/data/raw/2026-27/issue-861-v3r4/player_game_logs.parquet' "
        f"WHERE lpad(game_id::VARCHAR, 10, '0') LIKE '00226%' AND min > 0 AND played(game_id, game_date)"
    )
    c.execute("CREATE TABLE logs AS " + " UNION ALL ".join(sql))
    _resolve_box_sides(c, cfg.context, AUTHORIZED_LIVE_SEASON_END)
    c.execute(f"COPY logs TO '{cfg.out}/logs_2027.parquet' (FORMAT PARQUET, COMPRESSION ZSTD)")


def _schedule_and_candidates(c: duckdb.DuckDBPyConnection, cfg: BuildConfig) -> None:
    # Include the slate in the schedule even though its copied boxes were removed.
    c.execute(f"""CREATE TABLE cal AS
        SELECT DISTINCT season_end, game_date, game_id, team_id, is_playoffs, home FROM logs
        UNION
        SELECT 2027, game_date::DATE, game_id::INT, team_id::BIGINT, FALSE, designated_home
        FROM '{cfg.context}' WHERE season=2026 AND game_date::DATE <= getvariable('cutoff')
        AND list_contains(getvariable('excluded')::VARCHAR[], lpad(game_id::VARCHAR,10,'0'))
    """)
    c.execute(
        """CREATE TABLE past AS SELECT *, lead(game_date) OVER (PARTITION BY player_id ORDER BY game_date) nxt,
        avg(m) OVER (PARTITION BY player_id ORDER BY game_date ROWS 9 PRECEDING) typical,
        avg(m) OVER (PARTITION BY player_id ORDER BY game_date ROWS 2 PRECEDING) recent FROM logs"""
    )
    # Strictly causal roster: ONLY players whose previous game was STRICTLY < d.game_date!
    c.execute(
        """CREATE TABLE roster AS SELECT d.season_end, d.game_date, p.player_id, p.team_id, p.game_date last_seen, p.typical, p.recent
        FROM (SELECT DISTINCT season_end, game_date FROM cal WHERE season_end BETWEEN 2002 AND 2027) d
        JOIN past p ON p.game_date < d.game_date AND (p.nxt IS NULL OR p.nxt >= d.game_date)
        AND d.game_date - p.game_date <= 450"""
    )
    c.execute(
        f"""COPY (
            SELECT season_end, game_date, player_id, bool_or(known) AS scale_pool FROM (
            SELECT season_end, game_date, player_id, true AS known FROM roster
            UNION ALL
            SELECT season_end::INT, game_date::DATE, player_id::BIGINT, false
            FROM '{cfg.out}/minutes_v2_2027.parquet'
            WHERE season_end BETWEEN 2017 AND 2027 AND game_date::DATE<=getvariable('cutoff')
            UNION ALL
            SELECT d.season_end, d.game_date, dr.player_id::BIGINT AS player_id, true
            FROM (SELECT DISTINCT season_end, game_date FROM cal WHERE season_end BETWEEN 2002 AND 2027) d
            JOIN {cfg.with_newcomers("draft_history.parquet", "draft.parquet", "draft_year, player_id")} dr
              ON dr.draft_year = d.season_end - 1 AND dr.player_id IS NOT NULL
            ) GROUP BY ALL ORDER BY 2, 3
        ) TO '{cfg.out}/skeleton_2027.parquet' (FORMAT PARQUET, COMPRESSION ZSTD)"""
    )
    c.execute(f"COPY roster TO '{cfg.out}/roster_2027.parquet' (FORMAT PARQUET, COMPRESSION ZSTD)")
    c.execute(
        """CREATE TABLE rot AS WITH z AS (
            SELECT season_end, game_date, game_id, team_id, player_id, is_playoffs, home,
                   (.6*typical+.4*recent)*exp(-least(100, game_date-last_seen)/if(is_playoffs, 11, 38.)) AS val
            FROM cal JOIN roster USING(season_end, game_date, team_id) WHERE season_end >= 2016
        ), r AS (
            SELECT *, rank() OVER (PARTITION BY game_id, team_id ORDER BY val DESC, player_id) priority FROM z
        ), a AS (
            SELECT *, val*if(is_playoffs AND priority>7, .65, 1) wt FROM r WHERE priority <= 13
        )
        SELECT season_end, game_date, game_id, team_id, player_id,
               240*wt/sum(wt) OVER (PARTITION BY game_id, team_id) AS minutes, is_playoffs, home FROM a"""
    )
    c.execute(f"COPY rot TO '{cfg.out}/rotation_2027.parquet' (FORMAT PARQUET, COMPRESSION ZSTD)")


def _player_index(c: duckdb.DuckDBPyConnection, cfg: BuildConfig) -> None:
    # All players needed to encode the data, not the subset eligible for daily ratings.
    ids = []
    for y in range(1996, 2027):
        with np.load(cfg.out / "panels" / f"{y}.npz") as pf:
            ids.extend([np.unique(pf["off"]), np.unique(pf["defn"])])
    logs_old = pure.load_box_logs(cfg.root / "data", 2025)
    ids.append(logs_old.player)
    ids.append(
        c.execute(f"SELECT DISTINCT player_id FROM '{cfg.out}/logs_2027.parquet'").fetchnumpy()[
            "player_id"
        ]
    )
    ids.append(
        c.execute(f"SELECT DISTINCT player_id FROM '{cfg.out}/skeleton_2027.parquet'").fetchnumpy()[
            "player_id"
        ]
    )
    players = np.unique(np.concatenate(ids)).astype(np.int64)
    np.save(cfg.out / "players_2027.npy", players)
    sk_cnt = c.execute(
        f"SELECT COUNT(*), MAX(season_end) FROM '{cfg.out}/skeleton_2027.parquet'"
    ).fetchone()
    if not sk_cnt or sk_cnt[1] != 2027:
        raise ValueError("Missing live season in skeleton")
    print(
        f"Built leak-free skeleton_2027 ({sk_cnt[0]:,} rows, max_s={sk_cnt[1]}) & players_2027 ({players.size:,})",
        flush=True,
    )


def _enrich(db: duckdb.DuckDBPyConnection, cfg: BuildConfig) -> None:
    """Prior-season and strictly lagged game-level enrichment, 2002..2027."""
    processed = cfg.root / "data/processed"

    def table(n: str, s: str) -> None:
        source = s.replace("'@", f"'{processed}/").replace("'#", f"'{processed}/nba-enrich-v2/")
        db.execute("CREATE TEMP TABLE " + n + " AS " + source)

    def check_keys(name: str, keys: str) -> None:
        duplicates = db.execute(
            f"SELECT count(*) - count(DISTINCT ({keys})) FROM {name}"
        ).fetchone()
        if not duplicates or duplicates[0] != 0:
            raise ValueError(f"Non-unique {keys} in {name}")

    def names(t: str) -> list[str]:
        return [r[0] for r in db.execute(f"DESCRIBE {t}").fetchall()]

    paths = [str(cfg.root / "data" / pure.log_path(y)[0]) for y in range(2000, 2026)]
    paths.append(f"{cfg.refresh}/season/data/raw/2026-27/issue-861-v3r4/player_game_logs.parquet")
    table(
        "lg",
        f"""SELECT game_id::BIGINT g, player_id::BIGINT p, team_id::BIGINT t, game_date::DATE d, "min"::DOUBLE m,
        nullif(least(135, greatest(65, pace)), 65) tempo, fg3a, fg3m, oreb, dreb
        FROM read_parquet({paths}, union_by_name=true) WHERE "min">0 AND game_date::DATE >= '2000-10-01' AND played(game_id, game_date)
        AND substr(lpad(game_id::VARCHAR, 10, '0'), 1, 3) IN ('002', '004')
        AND substr(lpad(game_id::VARCHAR, 10, '0'), 4, 2)::INT + 2001 <= 2027""",
    )
    db.execute("DELETE FROM lg WHERE g=20700367")
    check_keys("lg", "p,d")
    table(
        "tempo",
        "SELECT g, t, sum(tempo*m)/sum(m) teamtempo FROM lg WHERE tempo IS NOT NULL GROUP BY ALL",
    )
    featpaths = [
        f"{processed}/features-v2-2/{y}-{(y + 1) % 100:02d}/player_game.parquet"
        for y in range(2003, 2026)
    ]
    f26 = f"{cfg.refresh}/season/data/processed/features-v2-1-audited/2026-27/player_game.parquet"
    if Path(f26).exists():
        featpaths.append(f26)
    table(
        "fx",
        f"""SELECT game_id::BIGINT g, player_id::BIGINT p, game_date::DATE d, live_ball_turnovers live_t, dead_ball_turnovers dead_t,
        rim_contest_fouls_drawn rim_f, shooting_fouls_drawn shoot_f, xpts_sum, xfg_fga
        FROM read_parquet({featpaths}, union_by_name=true)
        WHERE played(game_id, game_date) AND substr(lpad(game_id::VARCHAR,10,'0'), 4, 2)::INT + 2001 <= 2027
          AND observed_date::DATE <= game_date::DATE""",
    )
    table(
        "trk",
        f"""SELECT game_id::BIGINT g, person_id::BIGINT p, game_date::DATE d, trk_touches touches, trk_passes passes, trk_speed speed, trk_distance dist,
        if(trk_uncontested_field_goals_attempted>=0, trk_contested_field_goals_attempted, null) contested,
        if(trk_uncontested_field_goals_attempted>=0, trk_uncontested_field_goals_attempted, null) easy,
        trk_defended_at_rim_field_goals_attempted dfs, trk_defended_at_rim_field_goals_made dfm,
        hus_contested_shots hcontests, hus_deflections hdefl, hus_screen_assists screens, hus_charges_drawn charges, hus_box_outs boxes
        FROM '{cfg.hustle}'
        WHERE game_date::DATE >= '2013-09-01' AND played(game_id, game_date) AND substr(lpad(game_id::VARCHAR, 10, '0'), 4, 2)::INT + 2001 <= 2027""",
    )
    table(
        "clk",
        f"""SELECT game_id::BIGINT g, player_id::BIGINT p, countif(shot_clock<=7) late, count(shot_clock) shots
        FROM '{cfg.shots}' WHERE season_end BETWEEN 2001 AND 2027 GROUP BY ALL""",
    )
    table(
        "observed",
        """SELECT lg.*, teamtempo, fx.* EXCLUDE(g,p,d), trk.* EXCLUDE(g,p,d), clk.* EXCLUDE(g,p)
        FROM lg LEFT JOIN tempo USING(g,t) LEFT JOIN fx USING(g,p,d) LEFT JOIN trk USING(g,p,d) LEFT JOIN clk USING(g,p)""",
    )
    check_keys("observed", "p,d")
    rates = {
        "hdefl": "deflections",
        "screens": "shot_pressure_screens",
        "charges": "charges36",
        "boxes": "box_out36",
        "hcontests": "contests36",
        "touches": "touches36",
        "passes": "passes36",
        "dist": "dist36",
        "dfs": "rim_contests36",
        "live_t": "live_tov36",
        "dead_t": "dead_tov36",
        "rim_f": "rim_fouls36",
        "shoot_f": "shoot_fouls36",
        "oreb": "orb",
        "dreb": "drb",
    }
    expr = [
        f"36*sum({k}) OVER w/(120+sum(m) FILTER(WHERE {k} IS NOT NULL) OVER w) {v}"
        for k, v in rates.items()
    ]
    expr += [
        "avg(m) OVER short_run shot_pressure_load",
        "(sum(fg3m-.36*fg3a) OVER short_run)/(3+count(*) OVER short_run) shot_pressure_threes",
        "sum(late) OVER short_run/(10+sum(shots) OVER short_run) shot_pressure_late",
        "sum(100*(.64*dfs-dfm)) OVER w/(70+sum(dfs) OVER w) tracked_rim",
        "avg(speed) OVER w tracking_speed",
        "sum(easy) OVER w/(30+sum(easy+contested) OVER w) uncontested_share",
        "sum(xpts_sum-xfg_fga) OVER w/(50+sum(xfg_fga) OVER w) xpts_delta",
        "sum(m*(tempo-teamtempo)) OVER w/(600+sum(m) OVER w) pace_impact",
        "count(touches) OVER w tracked_games",
        "count(xfg_fga) OVER w xpts_games",
        "count(hdefl) OVER w hustle_games",
    ]
    table(
        "rolling",
        f"""SELECT p, d, {",".join(expr)} FROM observed
        WINDOW w AS (PARTITION BY p ORDER BY d ROWS BETWEEN 35 PRECEDING AND CURRENT ROW),
        short_run AS (PARTITION BY p ORDER BY d ROWS BETWEEN 9 PRECEDING AND CURRENT ROW)""",
    )
    for n in ("observed", "lg", "tempo", "fx", "trk", "clk"):
        db.execute("DROP TABLE " + n)

    tables = []

    def annual(n: str, data: str, cols: str, group: bool = False, extra: str = "") -> None:
        # season_end in 2001..2026 shifts to s = season_end + 1 in 2002..2027 (strictly prior season!)
        table(
            n,
            f"""SELECT season_end+1 s, player_id::BIGINT p, {cols} FROM '{data}.parquet'
            WHERE season_end BETWEEN 2001 AND 2026 {extra} {"GROUP BY ALL" if group else ""}""",
        )
        check_keys(n, "s,p")
        tables.append(n)

    def pt(n: str, cols: str) -> None:
        annual("pt_" + n, "#pt_stats_" + n, cols, extra="AND season_type='regular' AND min>0")

    pt(
        "drives",
        "36*drives/(min+200) drives_creation, 36*drive_ast/(min+200) drives_ast36, (drive_pts-.55*drives)/(drives+100) drive_eff",
    )
    pt(
        "catch_shoot",
        "36*catch_shoot_fga/(min+200) catch_shoot, (catch_shoot_pts-1.1*catch_shoot_fga)/(150+catch_shoot_fga) catch_eff",
    )
    pt(
        "pull_up",
        "36*pull_up_fga/(min+200) pull_up, (pull_up_pts-pull_up_fga)/(150+pull_up_fga) pull_eff",
    )
    pt(
        "passing",
        "36*potential_ast/(min+200) passing_gravity, 36*secondary_ast/(min+200) secondary_ast, 36*passes_made/(min+200) pass_vol",
    )
    pt(
        "possessions",
        "36*time_of_poss/(min+200) poss_time, 36*elbow_touches/(min+200) elbow, 36*front_ct_touches/(min+200) frontcourt",
    )
    pt(
        "rebounding",
        "36*oreb_contest/(min+200) oreb_contested, 36*dreb_contest/(min+200) dreb_contested, (oreb-.3*oreb_chances)/(100+oreb_chances) oreb_conversion, (dreb-.6*dreb_chances)/(100+dreb_chances) dreb_conversion",
    )
    pt(
        "post_touch",
        "36*post_touches/(min+200) post_volume, 36*post_touch_passes/(min+200) post_passing",
    )
    pt(
        "paint_touch",
        "36*paint_touches/(min+200) paint_volume, 36*paint_touch_pts/(min+200) paint_scoring",
    )
    categories = [
        ("Overall", "overall_d"),
        ("3 Pointers", "perim_3pt_d"),
        ("2 Pointers", "two_d"),
        ("Less Than 6Ft", "rim_d"),
        ("Less Than 10Ft", "paint_d"),
        ("Greater Than 15Ft", "deep_d"),
    ]
    annual(
        "ptd",
        "#pt_defend",
        ",".join(
            f"max(if(defense_category='{cat}', -100*pct_plusminus*d_fga/(250+d_fga), null)) {nm}"
            for cat, nm in categories
        ),
        True,
        "AND season_type='regular'",
    )
    volume = "(100+ra_fga+paint_fga+mid_fga+lc3_fga+rc3_fga+ab3_fga)"
    annual(
        "zones",
        "#player_shot_locations",
        f"""ra_fga/{volume} rim_freq, mid_fga/{volume} mid_freq, (lc3_fga+rc3_fga)/{volume} corner_3, ab3_fga/{volume} abovebreak,
        (ra_fgm-.62*ra_fga)/(100+ra_fga) rim_making, (mid_fgm-.41*mid_fga)/(120+mid_fga) mid_making,
        (lc3_fgm+rc3_fgm-.38*(lc3_fga+rc3_fga))/(120+lc3_fga+rc3_fga) corner_making,
        (ab3_fgm-.35*ab3_fga)/(150+ab3_fga) above_making""",
        extra="AND season_type='regular'",
    )
    table(
        "clutch",
        """WITH a AS (SELECT season_end+1 s, player_id::BIGINT p, season_type, poss, off_rating, def_rating, usg_pct,
        sum(off_rating*poss) OVER w/sum(poss) OVER w league_o, sum(def_rating*poss) OVER w/sum(poss) OVER w league_d
        FROM '#player_clutch_advanced.parquet' WHERE season_end BETWEEN 2001 AND 2026 AND poss>0
        WINDOW w AS (PARTITION BY season_end, season_type))
        SELECT s, p, sum((off_rating-league_o)*poss)/(1500+sum(poss)) clutch_o,
        sum((league_d-def_rating)*poss)/(1500+sum(poss)) clutch_d, sum((usg_pct-.2)*poss)/(100+sum(poss)) clutch_usage, sum(poss) clutch_poss FROM a GROUP BY ALL""",
    )
    tables.append("clutch")
    annual(
        "syn",
        "@synergy-ptshot-673/v2/synergy_player_profile",
        """(off_isolation_pts-.9*off_isolation_poss)/(100+off_isolation_poss) iso_o,
        (.9*def_isolation_poss-def_isolation_pts)/(150+def_isolation_poss) iso_d,
        (off_prballhandler_pts-.9*off_prballhandler_poss)/(150+off_prballhandler_poss) pnr_o,
        (.9*def_prballhandler_poss-def_prballhandler_pts)/(200+def_prballhandler_poss) pnr_d,
        off_isolation_poss/(100+off_poss_listed) iso_share, off_prrollman_poss/(100+off_poss_listed) roll_share,
        off_transition_poss/(100+off_poss_listed) transition_share, off_offscreen_poss/(100+off_poss_listed) offscreen_share""",
    )
    annual(
        "ptshot",
        "@synergy-ptshot-673/v2/ptshot_player_season",
        ",".join(
            f"sum(fga) FILTER(WHERE dimension='{dim}' AND range_value LIKE '{pref}%')/(80+sum(fga) FILTER(WHERE dimension='{dim}')) {nm}"
            for dim, pref, nm in [
                ("close_def", "6+", "wide_open"),
                ("dribbles", "7+", "long_dribble"),
                ("touch_time", "Touch <", "instant"),
                ("shot_clock", "4-0", "very_late"),
            ]
        ),
        True,
    )
    annual(
        "euro",
        "@euroleague-939-v1/player_game",
        "sum(mins) eu_min, 36*sum(points)/(200+sum(mins)) eu_pts, 36*sum(assists-turnovers)/(200+sum(mins)) eu_creation, 36*sum(steals+blocks)/(200+sum(mins)) eu_stocks",
        True,
        "AND player_id IS NOT NULL AND game_date::DATE<='2026-08-31'",
    )
    annual(
        "gleag",
        "@pre-nba-674/v2/gleague_player_game",
        "sum(minutes) gl_min, 36*sum(pts)/(200+sum(minutes)) gl_pts, 36*sum(ast-tov)/(200+sum(minutes)) gl_creation, 36*sum(stl+blk)/(200+sum(minutes)) gl_stocks",
        True,
        "AND player_id IS NOT NULL AND game_date::DATE<='2026-08-31'",
    )
    table(
        "ncaa",
        """SELECT ncaa_season_end+1 s, player_id::BIGINT p, sum(mins) college_min, 36*sum(pts)/(200+sum(mins)) college_pts,
        36*sum(ast-tov)/(200+sum(mins)) college_creation, 36*sum(stl+blk)/(200+sum(mins)) college_stocks,
        (sum(tpm)-.35*sum(tpa))/(120+sum(tpa)) college_3 FROM '@pre-nba-674/v2/ncaa_player_season.parquet'
        WHERE ncaa_season_end BETWEEN 2001 AND 2026 AND player_id IS NOT NULL AND last_game_date::DATE<='2026-08-31' GROUP BY ALL""",
    )
    tables.append("ncaa")
    table(
        "skeleton",
        f"SELECT season_end::INT s, game_date::DATE dt, player_id::BIGINT p FROM '{cfg.out}/skeleton_2027.parquet' WHERE season_end BETWEEN 2002 AND 2027 AND game_date::DATE<=getvariable('cutoff')",
    )
    table("players", "SELECT DISTINCT s, p FROM skeleton")
    table(
        "combine",
        "SELECT season_end s0, player_id::BIGINT p, height_wo_shoes-78 height_delta, weight-220 weight_delta, wingspan-81 span_delta, standing_reach-103 reach_delta, hand_length-9 hand_delta, max_vertical_leap-35 vert_delta, lane_agility_time-11 agility_delta, three_quarter_sprint-3.3 sprint_delta, 1 AS combine_flag FROM "
        + cfg.with_newcomers(
            "draft_combine.parquet",
            "combine.parquet",
            "season_end, player_id, height_wo_shoes, weight, wingspan, standing_reach, hand_length, "
            "max_vertical_leap, lane_agility_time, three_quarter_sprint",
        )
        + " WHERE season_end BETWEEN 2001 AND 2027 AND player_id IS NOT NULL",
    )
    table(
        "draft",
        "SELECT player_id::BIGINT p, min(draft_year) dy, arg_min(overall_pick, draft_year) pick FROM "
        + cfg.with_newcomers(
            "draft_history.parquet", "draft.parquet", "draft_year, player_id, overall_pick"
        )
        + " WHERE draft_year<=2026 AND player_id IS NOT NULL AND overall_pick>0 GROUP BY ALL",
    )
    table(
        "bio",
        "SELECT player_id::BIGINT p, min(from_year) debut FROM '#player_index.parquet' WHERE from_year<=2025 GROUP BY ALL",
    )
    table(
        "annuals",
        "SELECT a.*, b.* EXCLUDE(p,s0), if(dy<s, ln(61/least(60, pick)), 0) draft_strength, if(debut<s-1, least(20, s-1-debut), 0) prior_seasons FROM "
        "(SELECT * FROM players " + " ".join(f"LEFT JOIN {n} USING(s,p)" for n in tables) + ") a "
        "ASOF LEFT JOIN combine b ON a.p=b.p AND a.s>=b.s0 LEFT JOIN draft c ON a.p=c.p LEFT JOIN bio d ON a.p=d.p",
    )
    check_keys("annuals", "s,p")
    ar = names("annuals")[2:]
    rr = names("rolling")[2:]
    features = ar + rr
    table(
        "lagkeys",
        "SELECT a.s, a.dt, a.p, b.d FROM skeleton a ASOF LEFT JOIN rolling b ON a.p=b.p AND a.dt>b.d",
    )
    if db.execute("SELECT 1 FROM lagkeys WHERE dt<=d LIMIT 1").fetchone():
        raise ValueError("Same-day or future game in enrichment")
    (cfg.out / "enrich_columns.json").write_text(
        json.dumps({"annual": ar, "rolling": rr}, indent=2)
    )
    cols_sql = ",".join(f"coalesce({k},0)::FLOAT {k}" for k in features)
    out_p = cfg.out / "enrich_v2_2027.parquet"
    tmp = cfg.out / "enrich_v2_2027.partial.parquet"
    db.execute(
        f"COPY (SELECT s season_end, dt game_date, p player_id, {cols_sql} FROM lagkeys "
        f"LEFT JOIN rolling USING(p,d) LEFT JOIN annuals USING(s,p)) "
        f"TO '{tmp}' (FORMAT PARQUET, COMPRESSION ZSTD, ROW_GROUP_SIZE 65536)"
    )
    summary = db.execute(f"SELECT max(season_end), count(*) FROM '{tmp}'").fetchone()
    if not summary or summary[0] != 2027:
        raise ValueError("Missing live season in enrichment")
    tmp.replace(out_p)
    print(f"Built {out_p}: {summary[1]:,} rows x {len(features)} features", flush=True)
