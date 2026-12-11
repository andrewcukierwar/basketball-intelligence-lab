from __future__ import annotations

import json

import duckdb
import pytest

from bil.data.stint_split import (
    continuous_box_pin,
    materialize,
    regular_season_sources,
    verify,
)
from bil.models.lebron.luck import BOX_PINS, season_sources


@pytest.mark.parametrize(
    "case", ["mixed_clock", "all_stopped", "quarantined", "heave", "outside_credit"]
)
def test_split_routes_ft_and_explicitly_handles_special_exposure(case):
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
        if case == "all_stopped":
            db.execute(
                "UPDATE event_context SET elapsed_ms=0; UPDATE stint SET start_elapsed_ms=0,end_elapsed_ms=0"
            )
        if case == "quarantined":
            db.execute("UPDATE game_stream SET quality='quarantined'")
        if case == "heave":
            db.execute("UPDATE event_context SET kind='other',shot_class='team_heave' WHERE seq=2")
        if case == "outside_credit":
            db.execute("UPDATE possession SET start_seq=3")
        materialize(db)
        receipt = verify(db)
        attempts = (
            [("ft", 1, 0, 1), ("team_heave", 1, 0, 1)]
            if case == "heave"
            else [("fg2", 1, 0, int(case != "outside_credit")), ("ft", 1, 0, 1)]
        )
        assert receipt["attempt_coverage"] == attempts
        observed = db.sql("""
            SELECT start_seq, end_seq, exposure_ms, possession_weight, control_points, fta
            FROM possession_segment ORDER BY stint_seq
        """).fetchall()
        if case == "quarantined":
            assert observed == []
        elif case == "outside_credit":
            assert observed == [(3, 5, 0, 1.0, 0, 1)]
            assert receipt["score_routing"] == [("accepted_control_outside_segment", 1, 1)]
        elif case == "all_stopped":
            assert observed == [(1, 3, 0, 0.5, 1, 0), (3, 5, 0, 0.5, 0, 1)]
        else:
            assert observed == [(1, 3, 1000, 1.0, 1, 0), (3, 5, 0, 0.0, 0, 1)]
        assert db.sql("SELECT stint_seq FROM attempt_ledger WHERE shot_class='ft'").fetchall() == [
            (2,)
        ]
        assert db.sql("SELECT credited_stint_seq FROM score_ledger").fetchall() == [(1,)]


def _two_game_db():
    """The stopped-clock fixture duplicated for a regular and a playoff game."""
    db = duckdb.connect()
    db.execute("""
        CREATE TABLE game AS SELECT * FROM (VALUES
            ('g', 1, DATE '2020-12-01', 'regular'), ('p', 1, DATE '2021-04-01', 'playoffs')
        ) x(game_id, revision, game_date, season_type);
        CREATE TABLE game_stream AS SELECT * FROM (VALUES
            ('g', 1, 1, DATE '2020-12-01', true, 'accepted'),
            ('p', 1, 1, DATE '2021-04-01', true, 'accepted')
        ) x(game_id, revision, official_game_revision, observed_date, complete, quality);
        CREATE TABLE lineup AS SELECT g.game_id, 1 stream_revision, id lineup_id, [id] player_ids
            FROM (VALUES ('g'), ('p')) g(game_id), (VALUES ('h1'), ('h2'), ('a')) x(id);
        CREATE TABLE stint AS SELECT g.game_id, 1 stream_revision, 1 period, *,
            'a' away_lineup_id FROM (VALUES ('g'), ('p')) g(game_id),
            (VALUES (1, 1, 3, 0, 1000, 'h1'), (2, 3, 5, 1000, 1000, 'h2'))
            x(stint_seq, start_seq, end_seq, start_elapsed_ms, end_elapsed_ms, home_lineup_id);
        CREATE TABLE event_context AS SELECT g.game_id, 1 stream_revision, 1 period,
            'home' team_id, 0 away_delta, * FROM (VALUES ('g'), ('p')) g(game_id),
            (VALUES (1, 0, 'period_start', NULL, 0), (2, 1000, 'shot', 'fg2', 0),
                    (3, 1000, 'substitution', NULL, 0), (4, 1000, 'free_throw', 'ft', 1))
            x(seq, elapsed_ms, kind, shot_class, home_delta);
        CREATE VIEW event AS SELECT * FROM event_context;
        CREATE TABLE possession AS SELECT g.game_id, 1 stream_revision, 1 period,
            1 possession_seq, 1 start_seq, 5 end_seq, 'home' offense_team_id,
            'away' defense_team_id, 'accepted' status FROM (VALUES ('g'), ('p')) g(game_id);
        CREATE TABLE possession_disposition AS SELECT g.game_id, 1 stream_revision,
            1 possession_seq, 'multiple_lineups' reason FROM (VALUES ('g'), ('p')) g(game_id);
        CREATE TABLE score_allocation AS SELECT g.game_id, 1 stream_revision, 4 seq,
            1 possession_seq, 1 credited_stint_seq, 'home' scoring_team_id, 1 points_delta,
            'control_possession' possession_reason FROM (VALUES ('g'), ('p')) g(game_id);
    """)
    return db


def test_regular_scope_excludes_playoff_games_from_every_ledger():
    with _two_game_db() as db:
        materialize(db, ("regular",))
        counts = verify(db, ("regular",))
        assert counts["season_types"] == ["regular"]
        for table in ("possession_segment", "stint_ledger", "attempt_ledger", "score_ledger"):
            assert {row[0] for row in db.sql(f"SELECT game_id FROM {table}").fetchall()} == {"g"}
        # The unscoped verify correctly refuses the scoped build: the playoff
        # game's accepted possession has no segment.
        with pytest.raises(ValueError, match="reconciliation"):
            verify(db)


def test_unknown_season_type_scope_is_refused():
    with _two_game_db() as db:
        with pytest.raises(ValueError, match="season_types"):
            materialize(db, ("preseason",))
    with _two_game_db() as db:
        with pytest.raises(ValueError, match="season_types"):
            materialize(db, ())


def test_regular_season_sources_are_the_490_cohort_and_leave_expanded_alone():
    sources = regular_season_sources()
    assert [(s.year, s.label) for s in sources] == [
        (2002, "2002-03"),
        (2003, "2003-04"),
        (2011, "2011-12"),
        (2013, "2013-14"),
    ]
    assert {s.row_set for s in sources} == {"issue-490-rows-v1"}
    # The 2002 box pin is registration-local (no global BOX_PINS entry: that dict
    # is inside live freeze-record code closures, and its loaders stay >= 2003).
    assert 2002 not in BOX_PINS
    assert continuous_box_pin(2002) == (
        "issue-105-v1",
        "4df5091b79d4940433bb349650a6dc03f5d92d76a9c1930fc93603d6dbd53965",
        "c2fdc099f71e2eda99f64825bd496fb87288f89fd33095106d0064faa40c8137",
    )
    # Where BOX_PINS does pin the year, the registration pin must agree with it.
    for year in (2003, 2011, 2013):
        assert continuous_box_pin(year) == BOX_PINS[year]
    # The SHA-pinned expanded cohort does not absorb the continuous seasons.
    expanded = {s.year for s in season_sources()}
    assert expanded.isdisjoint(s.year for s in sources)


def test_regular_season_sources_refuse_a_tampered_registration(tmp_path):
    # Derive from this test file: in CI bil is installed into site-packages, so
    # package-relative repo paths (REPO_ROOT) do not resolve there.
    from pathlib import Path

    registration = (
        Path(__file__).resolve().parents[1] / "docs/research/regular-season-continuous-v1.json"
    )
    manifest = json.loads(registration.read_bytes())
    manifest["seasons"][0]["row_manifest_sha256"] = "0" * 64
    tampered = tmp_path / "registration.json"
    tampered.write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="pin"):
        regular_season_sources(tampered)


def test_scoped_verify_refuses_accepted_possessions_it_cannot_classify():
    # Reviewer repro (#497): an accepted possession whose game (or stream) row
    # is missing drops out of materialize's bounds AND must not drop out of
    # scoped verify's reconciliation.
    with _two_game_db() as db:
        db.execute("DELETE FROM game WHERE game_id = 'g'")
        db.execute("UPDATE game SET season_type = 'regular' WHERE game_id = 'p'")
        materialize(db, ("regular",))
        with pytest.raises(ValueError, match="reconciliation"):
            verify(db, ("regular",))
    with _two_game_db() as db:
        db.execute("DELETE FROM game_stream WHERE game_id = 'g'")
        db.execute("UPDATE game SET season_type = 'regular' WHERE game_id = 'p'")
        materialize(db, ("regular",))
        with pytest.raises(ValueError, match="reconciliation"):
            verify(db, ("regular",))
    with _two_game_db() as db:
        db.execute("UPDATE game SET season_type = NULL WHERE game_id = 'g'")
        db.execute("UPDATE game SET season_type = 'regular' WHERE game_id = 'p'")
        materialize(db, ("regular",))
        with pytest.raises(ValueError, match="reconciliation"):
            verify(db, ("regular",))
