"""Synthetic whole-PDF fixtures in the actual #669 schema. No private data required."""

from datetime import UTC, date, datetime
from hashlib import sha256

import duckdb
import pytest

from bil.data import injury_ledger as ledger
from bil.data import sub13_reports as panel

TABLES = {
    "games": ledger.GAME_COLUMNS,
    "reports": ledger.REPORT_COLUMNS,
    "submissions": ledger.SUBMISSION_COLUMNS,
    "players": ledger.PLAYER_COLUMNS,
}
GAME = 22300001
AWAY, HOME = "1610612738", "1610612752"
EARLY = "2024-02-15T22:30:00+00:00"
CUTOFF = "2024-02-15T23:30:00+00:00"
LATE = "2024-02-15T23:30:01+00:00"
TIP = "2024-02-15T19:00:00-05:00"


@pytest.fixture
def db():
    with duckdb.connect() as conn:
        for name, columns in TABLES.items():
            fields = ", ".join(f"{col} VARCHAR" for col in columns)
            conn.execute(f"CREATE TABLE {name} ({fields})")
        yield conn


def add(db, url, clock, *, tip=TIP, status="out", game="0022300001", day="2024-02-15"):
    def insert(table, **fields):
        row = dict(fields, url=url, publication_utc=clock)
        columns = ", ".join(row)
        marks = ", ".join("?" for _ in row)
        db.execute(f"INSERT INTO {table} ({columns}) VALUES ({marks})", list(row.values()))

    insert("reports", parse_status="parsed", availability_basis="printed_publication_clock")
    key = {"game_id": game, "game_date": day}
    insert("games", **key, matchup="BOS@NYK", printed_tip_et=tip, season_type="regular-season")
    for team, pid in [(AWAY, 1), (HOME, 2)]:
        insert(
            "submissions",
            **key,
            matchup="BOS@NYK",
            team_id=team,
            status="reported",
            team_status="name",
        )
        insert(
            "players",
            **key,
            team_id=team,
            player_id=pid,
            status=status,
            match_scope="team",
            submission_status="reported",
        )


@pytest.fixture
def read(db, tmp_path, monkeypatch):
    def load(**kwargs):
        (tmp_path / "manifest.json").write_text("{}")
        for table in TABLES:
            db.execute(f"COPY {table} TO ? (FORMAT PARQUET)", [str(tmp_path / f"{table}.parquet")])
        pins = {p.name: sha256(p.read_bytes()).hexdigest() for p in tmp_path.iterdir()}
        assert set(pins) == set(panel.PINS)
        monkeypatch.setattr(panel, "PINS", pins)
        return panel.load_reports(tmp_path, **kwargs)

    return load


def test_inclusive_utc_cutoffs_and_future_mutation(db, read):
    add(db, "second", CUTOFF, status="questionable")
    add(db, "first", EARLY)
    before = read()
    selected = before[GAME]
    assert selected.day == date(2024, 2, 15)
    assert selected.origin == selected.published == datetime(2024, 2, 15, 23, 30, tzinfo=UTC)
    assert selected.teams == (AWAY, HOME)
    assert selected.team_statuses(AWAY) == {1: "questionable"}
    assert read(lead_minutes=90)[GAME].team_statuses(AWAY) == {1: "out"}
    # A later revision cannot move the origin forward, veto the choice or leak a status.
    add(db, "after", LATE, tip="2024-02-15T21:00:00-05:00", status="available")
    add(db, "also_after", LATE, tip="bad future tip")
    db.execute("UPDATE submissions SET status='invalid' WHERE url='after'")
    db.execute("UPDATE players SET player_id='bad future ID' WHERE url='after'")
    db.execute("""
        UPDATE games SET espn_tip_utc='wrong', published_before_tip='false',
            minutes_before_printed_tip='-1', join_status='unscheduled';
        UPDATE reports SET url_slot_et='wrong';
        UPDATE players SET severity='wrong', reason='wrong'
    """)
    assert read() == before


def test_latest_whole_report_never_carries_earlier_team_or_player(db, read):
    add(db, "a", EARLY)
    add(db, "b", CUTOFF, status="probable")
    db.execute("DELETE FROM submissions WHERE url='b' AND team_id=?", [HOME])
    db.execute("UPDATE players SET player_id=3 WHERE url='b' AND team_id=?", [AWAY])
    selected = read()[GAME]
    assert selected.team_statuses(AWAY) == {3: "probable"}
    assert selected.reason(HOME) == "missing_team"
    assert selected.team_statuses(HOME) is None
    assert selected.team_statuses("1610612756") is None
    assert selected.reason("1610612756") == "team_mismatch"


def test_tip_revision_visible_then_retracted_still_falls_back(db, read):
    add(db, "original", EARLY)
    add(db, "revision", "2024-02-15T23:00:00+00:00", tip="2024-02-15T21:00:00-05:00")
    add(db, "original_again", CUTOFF)
    report = read()[GAME]
    assert report.published is None
    assert report.origin == datetime.fromisoformat(CUTOFF)
    assert report.reason(AWAY) == report.reason(HOME) == "tip_changed"
    assert read(lead_minutes=90)[GAME].reason(AWAY) == "reported"


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ("UPDATE games SET matchup='NYK@BOS' WHERE url='b'", "ambiguous_game"),
        ("UPDATE games SET game_date='2024-02-14' WHERE url='b'", "ambiguous_game"),
        ("UPDATE reports SET availability_basis='unknown' WHERE url='b'", "invalid_report"),
        ("UPDATE reports SET parse_status='invalid' WHERE url='b'", "invalid_report"),
        ("UPDATE players SET player_id=1 WHERE url='b'", "ambiguous_player"),
    ],
)
def test_ambiguous_or_invalid_game_rejects_both_sides(db, read, change, reason):
    add(db, "a", EARLY)
    add(db, "b", CUTOFF)
    db.execute(change)
    report = read()[GAME]
    for team in (AWAY, HOME):
        assert report.reason(team) == reason
        assert report.team_statuses(team) is None


def test_ties_fail_closed_and_no_eligible_report_is_retained(db, read):
    add(db, "later", CUTOFF)
    assert read(lead_minutes=90)[GAME].reason(HOME) == "no_eligible_report"
    add(db, "same_clock", CUTOFF, status="available")
    selected = read()[GAME]
    assert selected.published is None
    assert selected.reason(AWAY) == "ambiguous_publication"


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ("UPDATE submissions SET status='invalid'", "invalid_submission"),
        ("UPDATE submissions SET issues='bad_row'", "invalid_submission"),
        ("UPDATE submissions SET status='not_submitted'", "not_submitted"),
        ("UPDATE submissions SET team_status='team_name_mismatch'", "team_mismatch"),
        ("INSERT INTO submissions SELECT * FROM submissions", "ambiguous_team"),
        ("INSERT INTO players SELECT * FROM players", "ambiguous_player"),
        ("UPDATE players SET status='unknown'", "invalid_player"),
        ("UPDATE players SET submission_status='invalid'", "invalid_player"),
        ("UPDATE players SET game_date='2024-02-14'", "invalid_submission"),
        ("UPDATE players SET publication_utc='later'", "invalid_submission"),
    ],
)
def test_bad_team_does_not_replace_or_suppress_good_team(db, read, change, reason):
    add(db, "earlier", EARLY, status="available")
    add(db, "latest", CUTOFF)
    db.execute(change + " WHERE url='latest' AND team_id=?", [AWAY])
    selected = read()[GAME]
    assert selected.reason(AWAY) == reason
    assert selected.team_statuses(AWAY) is None
    assert selected.team_statuses(HOME) == {2: "out"}


def test_partial_and_wholly_unresolved_crosswalks(db, read):
    add(db, "latest", CUTOFF, status="doubtful")
    db.execute("UPDATE players SET match_scope='team_folded' WHERE team_id=?", [AWAY])
    db.execute("UPDATE players SET match_scope='league' WHERE team_id=?", [HOME])
    db.execute(
        "INSERT INTO players SELECT * REPLACE (NULL AS player_id, 'unmatched' AS match_scope) FROM players"
    )
    selected = read()[GAME]
    assert selected.team_statuses(AWAY) == {1: "doubtful"}
    assert selected.unmatched(AWAY) == 1
    assert selected.team_statuses(HOME) == {}
    assert selected.unmatched(HOME) == 2


def test_only_regular_season_keys_through_june_2026(db, read):
    add(db, "valid", CUTOFF)
    add(db, "playoffs", CUTOFF, game="0042300002")
    add(db, "cup", CUTOFF, game="0022300003")
    db.execute("UPDATE games SET season_type='nba-cup' WHERE url='cup'")
    add(db, "unmatched", CUTOFF, game=None)
    add(db, "live", CUTOFF, game="0022600001", day="2026-10-20")
    add(db, "after", CUTOFF, game="0022500001", day="2026-07-01")
    add(db, "before", CUTOFF, game="0022000001", day="2021-05-01")
    assert set(read()) == {GAME}


@pytest.mark.parametrize("filename", panel.PINS)
def test_replaced_input_rejected_even_with_unchanged_manifest(db, read, tmp_path, filename):
    add(db, "one", CUTOFF)
    assert read()
    path = tmp_path / filename
    path.write_bytes(path.read_bytes() + b"changed")
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        panel.load_reports(tmp_path)


@pytest.mark.parametrize("lead", [0, -1, True, 1.5])
def test_nonpositive_or_noninteger_lead_rejected(tmp_path, lead):
    with pytest.raises(ValueError, match="positive integer"):
        panel.load_reports(tmp_path, lead_minutes=lead)


@pytest.mark.parametrize("tip", [None, "bad", "2024-02-15T19:00:00", "2024-02-16T19:00:00-05:00"])
def test_no_valid_initial_anchor_never_substitutes_later_tip(db, read, tip):
    add(db, "first", EARLY, tip=tip)
    add(db, "second", CUTOFF)
    assert read() == {}


def test_wrong_team_id_does_not_move_status_to_missing_side(db, read):
    add(db, "first", EARLY)
    db.execute("UPDATE submissions SET team_id='1610612756' WHERE team_id=?", [AWAY])
    report = read()[GAME]
    assert report.reason(AWAY) == "team_mismatch"
    assert report.team_statuses(AWAY) is None
    assert report.team_statuses("1610612756") is None
    assert report.team_statuses(HOME) == {2: "out"}


def test_explicit_no_injuries_differs_from_empty_reported_block(db, read):
    add(db, "first", EARLY)
    db.execute("UPDATE submissions SET status='no_injuries' WHERE team_id=?", [AWAY])
    db.execute("DELETE FROM players")
    report = read()[GAME]
    assert report.team_statuses(AWAY) == {}
    assert report.reason(AWAY) == "no_injuries"
    assert report.team_statuses(HOME) is None
    assert report.reason(HOME) == "invalid_submission"
