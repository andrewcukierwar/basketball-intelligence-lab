"""Tests for the LEBRON luck-adjusted possession outcomes (#314)."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import duckdb
import numpy as np
import pytest

from bil.models.lebron import luck, luck_sensitivity


def test_s6_worked_example_arithmetic() -> None:
    """S6, 2016-17 Kawhi Leonard offense: 5,550 + 7.7 − 35.1 = 5,522.6."""
    regressed = luck.regress_rate(780, 0.418, 1533, 0.395)
    assert regressed == pytest.approx(0.403, abs=5e-4)
    free_throws = luck.adjusted_points(0, 642, 482, 489.7 / 642, 0, 0, 0)
    threes = luck.adjusted_points(0, 0, 0, 0, 780, 326, 314.3 / 780)
    assert free_throws == pytest.approx(7.7)
    assert threes == pytest.approx(-35.1)
    total = luck.adjusted_points(5550, 642, 482, 489.7 / 642, 780, 326, 314.3 / 780)
    assert total == pytest.approx(5522.6)


def test_padding_and_expected_values() -> None:
    assert luck.pad(0, 0, 0.36, luck.X_3P) == pytest.approx(0.36)
    # A 40-for-100 shooter padded with S7's 242.61 3PA toward a 36% league.
    assert luck.pad(40, 100, 0.36, luck.X_3P) == pytest.approx((40 + 242.61 * 0.36) / 342.61)
    # A made free throw by an 80% shooter is worth −0.2 points of luck; a missed three by a
    # 40% shooter is worth +1.2.
    assert luck.adjusted_points(1, 1, 1, 0.8, 0, 0, 0) == pytest.approx(0.8)
    assert luck.adjusted_points(0, 0, 0, 0, 1, 0, 0.4) == pytest.approx(1.2)


def test_raw_classification() -> None:
    v2 = {"EVENTMSGTYPE": "2", "HOMEDESCRIPTION": "MISS Curry 26' 3PT Jump Shot"}
    assert luck.classify_v2(v2) == "fg3"
    assert luck.classify_v2({"EVENTMSGTYPE": "1", "VISITORDESCRIPTION": "Layup"}) == "fg2"
    ft = {"EVENTMSGTYPE": "3", "HOMEDESCRIPTION": "McDermott Free Throw Technical (4 PTS)"}
    assert luck.classify_v2(ft) == "ft_technical"
    flagrant = {"EVENTMSGTYPE": "3", "HOMEDESCRIPTION": "Free Throw Flagrant 1 of 2"}
    assert luck.classify_v2(flagrant) == "ft_flagrant"
    assert luck.classify_v2({"EVENTMSGTYPE": "3", "HOMEDESCRIPTION": "Free Throw 1 of 1"}) == "ft"
    assert luck.classify_v2({"EVENTMSGTYPE": "4", "HOMEDESCRIPTION": "REBOUND"}) is None
    v3 = {
        "isFieldGoal": "1",
        "shotValue": "3",
        "actionType": "3pt",
        "subType": "",
        "description": "",
    }
    assert luck.classify_v3(v3) == "fg3"
    v3_ft = {
        "isFieldGoal": "0",
        "shotValue": "",
        "actionType": "Free Throw",
        "subType": "Free Throw Clear Path 1 of 2",
        "description": "",
    }
    assert luck.classify_v3(v3_ft) == "ft"
    with pytest.raises(ValueError):
        luck.classify_v3({**v3, "shotValue": "4"})
    heave = {**v3, "actionType": "Heave", "isFieldGoal": "0", "shotValue": "0"}
    assert luck.classify_v3(heave) == "team_heave"


def _ownership_db() -> duckdb.DuckDBPyConnection:
    """Two possessions: A (offense T1, seq 1-5) and B (offense T2, seq 5-9) share seq 5."""
    db = duckdb.connect()
    db.execute(
        "CREATE TABLE ev (game_id VARCHAR, stream_revision INTEGER, seq INTEGER, kind VARCHAR, "
        "team_id VARCHAR, home_delta SMALLINT, away_delta SMALLINT, source_event_id VARCHAR)"
    )
    db.executemany(
        "INSERT INTO ev VALUES ('g', 1, ?, ?, ?, ?, 0, ?)",
        [
            (2, "shot", "T1", 0, "e2"),  # missed three in A
            (3, "free_throw", "T1", 1, "e3"),  # made FT allocated to A
            (4, "free_throw", "T1", 0, "e4"),  # missed FT in A
            (5, "free_throw", "T1", 1, "e5"),  # made technical, never allocated
            (6, "shot", "T2", 3, "e6"),  # made three allocated to B
            (7, "free_throw", "T2", 1, "e7"),  # made FT the allocation left unassigned
            (8, "shot", "T2", 0, "e8"),  # missed two: never adjusted
        ],
    )
    db.execute(
        "CREATE TABLE ea AS SELECT game_id, stream_revision, seq, 'shooter' AS role, "
        "CAST(100 + seq AS VARCHAR) AS player_id FROM ev"
    )
    db.execute(
        "CREATE TABLE cls AS SELECT * FROM (VALUES ('g', 'e2', 'fg3'), ('g', 'e3', 'ft'), "
        "('g', 'e4', 'ft'), ('g', 'e5', 'ft_technical'), ('g', 'e6', 'fg3'), ('g', 'e7', 'ft'), "
        "('g', 'e8', 'fg2')) t(game_id, event_id, cls)"
    )
    db.execute(
        "CREATE TABLE pos AS SELECT * FROM (VALUES ('g', 1, 10, 1, 5, 'T1'), "
        "('g', 1, 11, 5, 9, 'T2')) t(game_id, stream_revision, possession_seq, start_seq, "
        "end_seq, offense_team_id)"
    )
    db.execute(
        "CREATE TABLE sa AS SELECT * FROM (VALUES ('g', 1, 3, 10), ('g', 1, 6, 11), "
        "('g', 1, 7, NULL)) t(game_id, stream_revision, seq, possession_seq)"
    )
    db.execute(luck.ATTEMPT_SQL)
    db.execute(luck.OWNED_SQL)
    return db


def test_ownership_rules() -> None:
    db = _ownership_db()
    owned = {
        seq: (state, possession)
        for seq, state, possession in db.execute(
            "SELECT seq, ownership, possession_seq FROM owned ORDER BY seq"
        ).fetchall()
    }
    assert owned == {
        2: ("owned", 10),
        3: ("owned", 10),
        4: ("owned", 10),
        6: ("owned", 11),
        7: ("made_unallocated", None),
    }
    # The technical and the two-pointer never enter ownership.
    assert 5 not in owned and 8 not in owned


def test_asof_rates_use_only_earlier_games() -> None:
    """The as-of p̂ for a game on 2020-01-03 ignores that day's and later box games."""
    db = duckdb.connect()
    db.execute(
        "CREATE TABLE owned AS SELECT * FROM (VALUES "
        "('g', 1, 1, 'T1', CAST(7 AS BIGINT), 'fg3', 0, 'owned', 50)) "
        "t(game_id, stream_revision, seq, team_id, shooter_id, cls, pts, ownership, possession_seq)"
    )
    db.execute(
        "CREATE TABLE mr AS SELECT 'g' AS game_id, 1 AS stream_revision, 50 AS possession_seq, "
        "DATE '2020-01-03' AS game_date, 'T1' AS offense_team_id, '9' AS defense_team_id"
    )
    db.execute(
        "CREATE TABLE pgame (year INTEGER, id BIGINT, game_date DATE, ftm INTEGER, fta INTEGER, "
        "fg3m INTEGER, fg3a INTEGER)"
    )
    db.execute("CREATE TABLE tgame AS SELECT * FROM pgame")
    rows = [
        (2019, 7, date(2019, 1, 1), 0, 0, 30, 100),  # prior season: 30%
        (2020, 7, date(2020, 1, 1), 0, 0, 5, 10),  # before the date: 5/10
        (2020, 7, date(2020, 1, 3), 0, 0, 10, 10),  # same day: excluded
        (2020, 7, date(2020, 1, 5), 0, 0, 0, 10),  # later: excluded
    ]
    db.executemany("INSERT INTO pgame VALUES (?, ?, ?, ?, ?, ?, ?)", rows)
    league = [
        (2019, 9, date(2019, 1, 1), 70, 100, 35, 100),
        (2020, 9, date(2020, 1, 1), 70, 100, 36, 100),
    ]
    db.executemany("INSERT INTO tgame VALUES (?, ?, ?, ?, ?, ?, ?)", league)
    values = {"now": 2020, "prev": 2019, "x_ft": repr(luck.X_FT), "x_3p": repr(luck.X_3P)}
    luck._script(db, luck.RATE_SQL.format(**values))
    p_asof, p_season, p_padded_asof = db.execute(
        "SELECT p_shooter_asof, p_shooter_season, p_shooter_padded_asof FROM rated"
    ).fetchone() or (0.0, 0.0, 0.0)
    prior = luck.pad(30, 100, 0.35, luck.X_3P)
    assert p_asof == pytest.approx(luck.pad(5, 10, prior, luck.X_3P))
    assert p_padded_asof == pytest.approx(luck.pad(5, 10, 0.35, luck.X_3P))
    assert p_season == pytest.approx(15 / 30)  # season clock: look-ahead by design


def test_box_rates_direction_filter_and_cumulation(tmp_path: Path) -> None:
    """Opponent rates come from rows where the team is ``opp_team_id``; preseason is ignored;
    as-of sums cover every earlier game and nothing on or after the date."""
    db = duckdb.connect()
    games = [
        # (season, game_id, team, opp, date, fg3m, fg3a); team 9 defends against team 1.
        (2019, "0021900001", 1, 9, "2019-12-01", 30, 100, 0, 0),
        (2020, "0012000001", 1, 9, "2019-12-20", 50, 50, 0, 0),  # preseason: excluded
        (2020, "0022000001", 1, 9, "2020-01-01", 3, 10, 0, 0),
        (2020, "0022000002", 1, 9, "2020-01-02", 4, 10, 0, 0),
        (2020, "0022000003", 1, 9, "2020-01-03", 9, 10, 0, 0),  # the possession's date
        (2020, "0022000004", 9, 1, "2020-01-04", 0, 10, 0, 0),  # team 9's own offense
    ]
    for season in (2019, 2020):
        team = tmp_path / f"team_{season}.parquet"
        player = tmp_path / f"player_{season}.parquet"
        db.execute(
            "CREATE OR REPLACE TABLE t (game_id VARCHAR, team_id BIGINT, opp_team_id BIGINT, "
            "player_id BIGINT, game_date DATE, fg3m INTEGER, fg3a INTEGER, ftm INTEGER, fta INTEGER)"
        )
        db.executemany(
            "INSERT INTO t VALUES (?, ?, ?, 7, ?, ?, ?, ?, ?)",
            [
                (g, tm, op, d, m, a, fm, fa)
                for s, g, tm, op, d, m, a, fm, fa in games
                if s == season
            ],
        )
        db.execute(f"COPY t TO '{team}' (FORMAT parquet)")
        db.execute(f"COPY t TO '{player}' (FORMAT parquet)")
    values = {
        "now": 2020,
        "prev": 2019,
        "x_ft": repr(luck.X_FT),
        "x_3p": repr(luck.X_3P),
        "prefixes": "('002', '004', '005')",
        **{
            f"{kind}_{when}": luck._quote(str(tmp_path / f"{kind}_{year}.parquet"))
            for kind in ("player", "team")
            for when, year in (("now", 2020), ("prev", 2019))
        },
    }
    luck._script(db, luck.BOX_SQL.format(**values))
    db.execute(
        "CREATE TABLE owned AS SELECT 'g' AS game_id, 1 AS stream_revision, 1 AS seq, '1' AS team_id, "
        "CAST(7 AS BIGINT) AS shooter_id, 'fg3' AS cls, 0 AS pts, 'owned' AS ownership, "
        "50 AS possession_seq"
    )
    db.execute(
        "CREATE TABLE mr AS SELECT 'g' AS game_id, 1 AS stream_revision, 50 AS possession_seq, "
        "DATE '2020-01-03' AS game_date, '1' AS offense_team_id, '9' AS defense_team_id"
    )
    luck._script(db, luck.RATE_SQL.format(**values))
    row = db.execute(
        "SELECT m_b, a_b, om_b, oa_b, om_s, oa_s, l_p, p_team_season, p_team_asof, "
        "p_shooter_padded_season FROM rated"
    ).fetchone()
    assert row is not None
    m_b, a_b, om_b, oa_b, om_s, oa_s, l_p, p_team_season, p_team_asof, p_padded = row
    assert (m_b, a_b) == (7, 20)  # two earlier games, not the same-day one or preseason
    assert (om_b, oa_b) == (7, 20)  # team 9 allowed these; its own 0-for-10 is excluded
    assert (om_s, oa_s) == (16, 30)
    assert l_p == pytest.approx(0.3)
    assert p_team_season == pytest.approx(16 / 30)
    prior_team = luck.pad(30, 100, 0.3, luck.X_3P)
    assert p_team_asof == pytest.approx(luck.pad(7, 20, prior_team, luck.X_3P))
    league_now = 16 / 40  # every 2020 regular-season row, both teams
    # The synthetic player logs credit player 7 with every row: 16 of 40 for the season.
    assert p_padded == pytest.approx(luck.pad(16, 40, league_now, luck.X_3P))


def test_ownership_edge_cases() -> None:
    """#382: ambiguous, uncovered, multiply allocated and out-of-range attempts are flagged."""
    db = duckdb.connect()
    db.execute(
        "CREATE TABLE ev (game_id VARCHAR, stream_revision INTEGER, seq INTEGER, kind VARCHAR, "
        "team_id VARCHAR, home_delta SMALLINT, away_delta SMALLINT, source_event_id VARCHAR)"
    )
    db.executemany(
        "INSERT INTO ev VALUES ('g', 1, ?, ?, ?, ?, 0, ?)",
        [
            (5, "shot", "T1", 0, "e5"),  # missed three in two T1 possessions' ranges
            (20, "shot", "T1", 0, "e20"),  # missed three outside every possession
            (3, "shot", "T1", 3, "e3"),  # made three allocated to two possessions
            (12, "free_throw", "T1", 1, "e12"),  # made FT allocated to a T2 possession
        ],
    )
    db.execute(
        "CREATE TABLE ea AS SELECT game_id, stream_revision, seq, 'shooter' AS role, "
        "CAST(100 + seq AS VARCHAR) AS player_id FROM ev"
    )
    db.execute(
        "CREATE TABLE cls AS SELECT * FROM (VALUES ('g', 'e5', 'fg3'), ('g', 'e20', 'fg3'), "
        "('g', 'e3', 'fg3'), ('g', 'e12', 'ft')) t(game_id, event_id, cls)"
    )
    db.execute(
        "CREATE TABLE pos AS SELECT * FROM (VALUES ('g', 1, 10, 1, 6, 'T1'), "
        "('g', 1, 11, 5, 9, 'T1'), ('g', 1, 12, 10, 15, 'T2')) "
        "t(game_id, stream_revision, possession_seq, start_seq, end_seq, offense_team_id)"
    )
    db.execute(
        "CREATE TABLE sa AS SELECT * FROM (VALUES ('g', 1, 3, 10), ('g', 1, 3, 11), "
        "('g', 1, 12, 12)) t(game_id, stream_revision, seq, possession_seq)"
    )
    db.execute(luck.ATTEMPT_SQL)
    db.execute(luck.OWNED_SQL)
    owned = dict(db.execute("SELECT seq, ownership FROM owned ORDER BY seq").fetchall())
    assert owned == {
        3: "made_multiply_allocated",
        5: "miss_ambiguous",
        12: "made_outside_range",
        20: "miss_no_possession",
    }


def test_possession_sql_sums_owned_attempts_and_keeps_rows_without_any() -> None:
    db = duckdb.connect()
    db.execute(
        "CREATE TABLE mr AS SELECT * FROM (VALUES ('g', 1, 1, DATE '2020-01-01', 2019, 'regular', "
        "'T1', 'T2', 3.0), ('g', 1, 2, DATE '2020-01-01', 2019, 'regular', 'T2', 'T1', 0.0)) "
        "t(game_id, stream_revision, possession_seq, game_date, season_start_year, season_type, "
        "offense_team_id, defense_team_id, model_points)"
    )
    db.execute(
        "CREATE TABLE rated AS SELECT * FROM (VALUES ('g', 1, 1, 7, 'fg3', 1, 3, 0.4::DOUBLE), "
        "('g', 1, 1, 8, 'ft', 0, 1, 0.75::DOUBLE)) "
        "t(game_id, stream_revision, possession_seq, seq, cls, made, value, p_x)"
    )
    adjusted = (
        "m.model_points + coalesce(sum(r.value * (r.p_x - r.made) ORDER BY r.seq), 0) AS adj_x"
    )
    rows = db.execute(luck.POSSESSION_SQL.format(adjusted=adjusted)).fetchall()
    first, second = rows
    assert first[9:] == (1, 0, 1, 1, pytest.approx(3.0 + 3 * (0.4 - 1) + 0.75))
    assert second[9:] == (0, 0, 0, 0, 0.0)


def test_team_stabilization_recovers_signal_to_noise() -> None:
    """#382: X = p(1−p)/var_true; no between-team signal means league p̂ (X = inf)."""
    rng = np.random.default_rng(0)
    true_sd, attempts = 0.02, np.full(3000, 2500.0)
    made, att = [], []
    for _ in range(4):
        p = np.clip(0.36 + rng.normal(0, true_sd, attempts.size), 0, 1)
        made.append(rng.binomial(attempts.astype(int), p).astype(float))
        att.append(attempts)
    x = luck_sensitivity.team_stabilization(made, att)
    assert x == pytest.approx(0.36 * 0.64 / true_sd**2, rel=0.1)
    flat = [rng.binomial(2500, 0.36, 3000).astype(float) for _ in range(3)]
    assert luck_sensitivity.team_stabilization(flat, [attempts] * 3) > 5 * x


def test_model_row_and_team_rates_are_strictly_earlier() -> None:
    """#382: the model-row p̂ counts only earlier model-row attempts; team X and league p̂."""
    db = duckdb.connect()
    db.execute(
        "CREATE TABLE pgame (year INTEGER, id BIGINT, game_date DATE, ftm INTEGER, fta INTEGER, "
        "fg3m INTEGER, fg3a INTEGER)"
    )
    db.execute("CREATE TABLE tgame AS SELECT * FROM pgame")
    db.executemany(
        "INSERT INTO pgame VALUES (?, ?, ?, ?, ?, ?, ?)",
        [
            (2019, 7, date(2019, 1, 1), 0, 0, 30, 100),
            (2020, 7, date(2020, 1, 1), 0, 0, 9, 10),  # box: 9/10 before the date
        ],
    )
    db.executemany(
        "INSERT INTO tgame VALUES (?, ?, ?, ?, ?, ?, ?)",
        [
            (2019, 9, date(2019, 1, 1), 70, 100, 35, 100),
            (2020, 9, date(2020, 1, 1), 70, 100, 6, 10),
        ],
    )
    db.execute(
        "CREATE TABLE att AS SELECT * FROM (VALUES "
        "('g1', 1, 1, 50, DATE '2020-01-01', CAST(7 AS BIGINT), '9', 'fg3', 1), "
        "('g1', 1, 2, 51, DATE '2020-01-01', CAST(7 AS BIGINT), '9', 'fg3', 0), "
        "('g2', 1, 1, 60, DATE '2020-01-03', CAST(7 AS BIGINT), '9', 'fg3', 0), "
        "('g3', 1, 1, 70, DATE '2020-01-05', CAST(7 AS BIGINT), '9', 'fg3', 1)) "
        "t(game_id, stream_revision, seq, possession_seq, game_date, shooter_id, "
        "defense_team_id, cls, made)"
    )
    values = {"now": 2020, "prev": 2019, "x_ft": repr(luck.X_FT), "x_3p": repr(luck.X_3P)}
    for tx_3p in ("500.0", "NULL"):
        sql = luck_sensitivity.SENSITIVITY_SQL.format(**values, tx_ft="NULL", tx_3p=tx_3p)
        luck._script(db, sql)
        row = db.execute(
            "SELECT p_shooter_asof, p_shooter_modelrow_asof, p_shooter_modelrow_season, "
            "p_team_asof, p_team_teamx_asof FROM scored WHERE game_id = 'g2'"
        ).fetchone()
        assert row is not None
        box, modelrow, season, team, teamx = row
        prior = luck.pad(30, 100, 0.35, luck.X_3P)
        assert box == pytest.approx(luck.pad(9, 10, prior, luck.X_3P))
        assert modelrow == pytest.approx(luck.pad(1, 2, prior, luck.X_3P))  # g1 only
        assert season == pytest.approx(2 / 4)
        assert team == pytest.approx(luck.pad(6, 10, luck.pad(35, 100, 0.35, luck.X_3P), luck.X_3P))
        if tx_3p == "NULL":
            assert teamx == pytest.approx(0.35)  # league rate of the prior season
        else:
            assert teamx == pytest.approx(luck.pad(6, 10, luck.pad(35, 100, 0.35, 500.0), 500.0))


def test_infinite_team_x_becomes_sql_null() -> None:
    assert luck_sensitivity._sql_x(float("inf")) == "NULL"
    assert luck_sensitivity._sql_x(4117.1) == "4117.1"
