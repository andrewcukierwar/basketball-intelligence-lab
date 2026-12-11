import numpy as np
import pandas as pd

from bil.features.pbp import SHOT_INPUTS, score_shots


def test_xfg_scores_located_shots_and_leaves_unmapped_shots_missing():
    history = pd.DataFrame({key: [0.0, 1.0] * 120 for key in SHOT_INPUTS})
    history = history.assign(three=0, zone="Mid-Range", made=[1, 0] * 120)
    current = history.iloc[:2].assign(season_type="regular")
    current.loc[1, "distance"] = np.nan
    prediction, metrics = score_shots(history, current)
    assert 0 < prediction[0] < 1
    assert np.isnan(prediction[1])
    assert metrics["n"] == 1
    assert score_shots(history.iloc[:0], current)[1] == {"n": 0}


def test_cutoff_context_gaps_and_neutral_foul_actor():
    from datetime import date

    import duckdb

    from bil.features.pbp import event_features

    with duckdb.connect() as db:
        db.execute("""
            CREATE TABLE game AS SELECT 'g' game_id, 1 revision, DATE '2020-12-01' game_date,
                'regular' season_type, 'home' home_team_id, 'away' away_team_id
                UNION ALL SELECT 'next', 1, DATE '2020-12-02', 'regular', 'home', 'away';
            CREATE TABLE game_stream AS SELECT game_id, revision, game_date AS observed_date,
                1 official_game_revision, true complete, 'accepted' quality FROM game;
            CREATE TABLE possession AS
                SELECT 'g' game_id, 1 stream_revision, 1 period, * FROM (VALUES
                    (1, 1, 3, 'home', 'away', 'made_shot', 'accepted'),
                    (2, 3, 5, 'away', 'home', 'turnover', 'unresolved'),
                    (3, 5, 10, 'home', 'away', 'turnover', 'accepted')
                ) x(possession_seq, start_seq, end_seq, offense_team_id, defense_team_id, end_reason, status);
            CREATE TABLE event_context AS
                SELECT 'g' game_id, 1 stream_revision, 1 period, 600000 remaining_ms,
                    seq * 1000 AS elapsed_ms, cast(seq AS VARCHAR) AS source_event_id,
                    NULL::VARCHAR AS shot_class, * FROM (VALUES
                    (1, 'period_start', 'home', '', ''),
                    (2, 'shot', 'home', '', ''),
                    (3, 'timeout', 'away', '', ''),
                    (4, 'turnover', 'away', '', ''),
                    (5, 'foul', 'away', '10', ''),
                    (6, 'foul', 'away', '2', ''),
                    (7, 'foul', 'away', '', 'FLAGRANT.FOUL.TYPE1'),
                    (8, 'foul', 'away', '4', 'OFF.FOUL'),
                    (9, 'turnover', 'home', '', '')
                ) x(seq, kind, team_id, subtype, description);
            CREATE VIEW event AS SELECT * FROM event_context;
            CREATE TABLE event_actor AS
                SELECT 'g' game_id, 1 stream_revision, seq, 'PLAYER2_ID' source_slot,
                    '1' player_id, 'home' team_id, 'other' role FROM (VALUES (5), (6), (7), (8)) x(seq);
            CREATE TABLE chart AS SELECT NULL::VARCHAR AS game_id, NULL::VARCHAR AS source_event_id,
                NULL::VARCHAR AS player_id, NULL::VARCHAR AS team_id,
                0 AS x, 0 AS y, 'Restricted Area' AS zone, '' AS action_type, 1 AS made, 0 AS three
                WHERE false;
            CREATE TABLE stint AS SELECT 'g' game_id, 1 stream_revision, 1 period,
                1 start_seq, 10 end_seq, 'h' home_lineup_id, 'a' away_lineup_id;
        """)
        event_features(db, date(2020, 12, 2))
        assert db.sql("SELECT game_id FROM eligible_game").fetchall() == [("g",)]
        assert db.sql("""
            SELECT prior_status, after_timeout, pace_context
            FROM possession_context WHERE possession_seq = 3
        """).fetchall() == [("unresolved", None, "unknown")]
        assert db.sql("""
            SELECT possession_origin, pace_context FROM possession_context WHERE possession_seq = 1
        """).fetchall() == [("period_start", "unknown")]
        assert db.sql("SELECT drawn_player_id, foul_type FROM foul ORDER BY seq").fetchall() == [
            (None, "double"),
            ("1", "shooting"),
            ("1", "flagrant"),
            ("1", "offensive"),
        ]


def test_lineup_expected_points_price_two_and_three_separately():
    import duckdb

    from bil.features.pbp import aggregate

    with duckdb.connect() as db:
        db.execute("""
            CREATE TABLE eligible_game AS SELECT 'g' game_id, 1 stream_revision,
                DATE '2020-12-01' game_date, DATE '2020-12-01' observed_date,
                'regular' season_type, 'home' home_team_id, 'away' away_team_id;
            CREATE TABLE lineup AS SELECT 'g' game_id, 1 stream_revision, *
                FROM (VALUES ('h','home',['1']),('a','away',['2'])) t(lineup_id,team_id,player_ids);
            CREATE TABLE shot AS SELECT 'g' game_id, 1 stream_revision, DATE '2020-12-01' game_date,
                DATE '2020-12-01' observed_date, 'regular' season_type, '1' player_id,
                'h' home_lineup_id, 'a' away_lineup_id, true home_shot, 'Mid-Range' zone,
                probability::DOUBLE AS xfg, (probability * point_value)::DOUBLE AS xpts
                FROM (VALUES (.50,2),(.40,3)) t(probability,point_value);
            CREATE TABLE foul AS SELECT 'g' game_id, 1 stream_revision, 'away' committing_team_id,
                '1' drawn_player_id, kind AS foul_type, false rim_contest_linked
                FROM (VALUES ('offensive'),('personal'),('flagrant')) t(kind);
            CREATE TABLE turnover AS SELECT 'g' game_id, 1 stream_revision,'1' player_id,
                'unknown' ball_state WHERE false;
        """)
        aggregate(db)
        assert db.sql("""
            SELECT nonshooting_fouls_drawn, offensive_fouls_drawn, flagrant_fouls_drawn,
                   round(xfg_sum,2),round(xpts_sum,2)
            FROM player_game WHERE player_id='1'
        """).fetchall() == [(1, 1, 1, 0.9, 2.2)]
        assert db.sql("""
            SELECT round(xpts_sum_for,2),round(xpts_sum_against,2)
            FROM lineup_game ORDER BY lineup_id
        """).fetchall() == [(None, 2.2), (2.2, None)]
