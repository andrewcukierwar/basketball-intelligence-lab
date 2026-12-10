from __future__ import annotations

import duckdb

from bil.data.stint_split import materialize, verify


def test_split_keeps_a_stopped_clock_substitution_and_canonical_ft_credit():
    with duckdb.connect() as db:
        db.execute("""
            CREATE TABLE game AS SELECT 'g' game_id, 1 revision, DATE '2020-12-01' game_date,
                'regular' season_type;
            CREATE TABLE game_stream AS SELECT 'g' game_id, 1 revision, 1 official_game_revision,
                DATE '2020-12-01' observed_date, true complete, 'accepted' quality;
            CREATE TABLE lineup AS SELECT 'g' game_id, 1 stream_revision, id lineup_id, [id] player_ids
                FROM (VALUES ('h1'), ('h2'), ('a')) x(id);
            CREATE TABLE stint AS SELECT 'g' game_id, 1 stream_revision, 1 period, *,
                'a' away_lineup_id FROM (VALUES (1, 1, 3, 0, 1000, 'h1'),
                                               (2, 3, 5, 1000, 1000, 'h2'))
                x(stint_seq, start_seq, end_seq, start_elapsed_ms, end_elapsed_ms, home_lineup_id);
            CREATE TABLE event_context AS SELECT 'g' game_id, 1 stream_revision, 1 period,
                'home' team_id, 0 away_delta, * FROM (VALUES
                    (1, 0, 'period_start', NULL, 0), (2, 1000, 'shot', 'fg2', 0),
                    (3, 1000, 'substitution', NULL, 0), (4, 1000, 'free_throw', 'ft', 1))
                x(seq, elapsed_ms, kind, shot_class, home_delta);
            CREATE VIEW event AS SELECT * FROM event_context;
            CREATE TABLE possession AS SELECT 'g' game_id, 1 stream_revision, 1 period,
                1 possession_seq, 1 start_seq, 5 end_seq, 'home' offense_team_id,
                'away' defense_team_id, 'accepted' status;
            CREATE TABLE possession_disposition AS SELECT 'g' game_id, 1 stream_revision,
                1 possession_seq, 'multiple_lineups' reason;
            CREATE TABLE score_allocation AS SELECT 'g' game_id, 1 stream_revision, 4 seq,
                1 possession_seq, 1 credited_stint_seq, 'home' scoring_team_id, 1 points_delta,
                'control_possession' possession_reason;
        """)
        materialize(db)
        assert verify(db)["attempt_coverage"] == [("fg2", 1, 0, 1), ("ft", 1, 0, 1)]
        assert db.sql("""
            SELECT start_seq, end_seq, exposure_ms, possession_weight, control_points, fta
            FROM possession_segment ORDER BY stint_seq
        """).fetchall() == [(1, 3, 1000, 1.0, 1, 0), (3, 5, 0, 0.0, 0, 1)]
        assert db.sql("SELECT stint_seq FROM attempt_ledger WHERE shot_class='ft'").fetchall() == [
            (2,)
        ]
        assert db.sql("SELECT credited_stint_seq FROM score_ledger").fetchall() == [(1,)]
