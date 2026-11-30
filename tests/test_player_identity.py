"""Offline fixture tests for the #217 age and roster-event adapter."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from typing import Any

import duckdb
import pytest

from bil.data.player_identity import (
    EASTERN,
    IdentityError,
    age_at_origin,
    age_years,
    audit_against_box,
    blocked_players,
    build,
    build_age_records,
    build_roster_events,
    effective_instant,
    load_capture,
    load_pinned_age_records,
    parse_birth_date,
    parse_movement,
    report_name,
)
from bil.models.availability_minutes import Member, RosterSnapshot, roster_at

CAPTURED = datetime(2026, 11, 29, 21, 0, tzinfo=UTC)
EARLIER = datetime(2026, 11, 24, 23, 0, tzinfo=UTC)
TEAM_A, TEAM_B = 1610612737, 1610612738


def _roster(path: Path, rows: list[tuple[Any, ...]]) -> None:
    with duckdb.connect() as connection:
        connection.execute("CREATE TABLE r (player_id BIGINT, player VARCHAR, birth_date VARCHAR)")
        connection.executemany("INSERT INTO r VALUES (?, ?, ?)", rows)
        connection.execute("COPY r TO ? (FORMAT PARQUET)", [str(path)])


def _movement(rows: list[dict[str, Any]]) -> bytes:
    return json.dumps({"NBA_Player_Movement": {"rows": rows}}).encode()


def move(kind: str, day: str, team: int, player: float | None, origin: float | None = None):
    return {
        "Transaction_Type": kind,
        "TRANSACTION_DATE": f"{day}T00:00:00",
        "TRANSACTION_DESCRIPTION": f"{kind} Two-Way fixture",
        "TEAM_ID": float(team),
        "PLAYER_ID": player,
        "Additional_Sort": origin,
    }


def capture(
    root: Path, rosters: dict[int, list[tuple[Any, ...]]], moves: list[dict[str, Any]]
) -> Path:
    root.mkdir(parents=True)
    assets = []
    for season, rows in rosters.items():
        name = f"rosters_{season}.parquet"
        _roster(root / name, rows)
        retrieved = EARLIER if season == 2023 else CAPTURED
        assets.append(("roster_release", name, retrieved, season))
    (root / "movement.json").write_bytes(_movement(moves))
    assets.append(("player_movement", "movement.json", CAPTURED, None))
    manifest = {
        "schema_version": 1,
        "attribution": "NBA.com",
        "assets": [
            {
                "path": name,
                "sha256": sha256((root / name).read_bytes()).hexdigest(),
                "size_bytes": (root / name).stat().st_size,
                "retrieved_at": retrieved.isoformat(),
                "kind": kind,
                "season_end_year": season,
            }
            for kind, name, retrieved, season in assets
        ],
    }
    (root / "manifest.json").write_text(json.dumps(manifest))
    return root


ROSTERS = {
    2023: [
        (1, "Alpha Able", "SEP 06, 2001"),
        (2, "Bravo Baker", "JAN 02, 1990"),
        (3, "Cy Cole", None),
        (8, "Hal Hunt", "JAN 02, 1995"),
    ],
    2024: [
        (1, "Alpha Able", "Sep 06, 2001"),
        (2, "Bravo Baker", "JAN 03, 1990"),
        (4, "Dee Dunn Jr.", "FEB 29, 2000"),
        (5, "Ed Moon Sun", "MAR 05, 1999"),
        (6, "Fay Fox", "not a date"),
        (7, "Gus Gray", "JAN 01, 1930"),
        (8, "Hal Hunt", "garbage"),
    ],
}


def test_birth_date_parsing_is_strict() -> None:
    assert parse_birth_date("SEP 06, 2001") == date(2001, 9, 6)
    assert parse_birth_date("2001-09-06") is None
    assert parse_birth_date("JAN 01, 1930") is None
    assert parse_birth_date("") is None


def test_receipt_rejects_changed_bytes(tmp_path: Path) -> None:
    root = capture(tmp_path / "c", ROSTERS, [])
    assert load_capture(root).manifest_sha256
    with (root / "rosters_2023.parquet").open("ab") as handle:
        handle.write(b"x")
    with pytest.raises(IdentityError, match="differ from the receipt"):
        load_capture(root)


def test_age_ledger_fails_closed_on_conflict_missing_and_implausible(tmp_path: Path) -> None:
    built = build_age_records(load_capture(capture(tmp_path / "c", ROSTERS, [])))
    status = {r.player_id: r.status for r in built.records}
    assert status == {
        1: "verified",
        2: "conflict",
        3: "missing",
        4: "verified",
        5: "verified",
        6: "missing",
        7: "missing",
        8: "conflict",
    }
    first = next(r for r in built.records if r.player_id == 1)
    assert first.known_at == EARLIER  # earliest receipt that evidenced the date
    assert built.profile["unparsable_birth_rows"] == 3
    assert built.names[4] == "Dee Dunn Jr."


def test_age_strict_refuses_later_receipt_and_retrospective_labels_it(tmp_path: Path) -> None:
    records = {
        r.player_id: r
        for r in build_age_records(load_capture(capture(tmp_path / "c", ROSTERS, []))).records
    }
    on = date(2025, 1, 1)
    assert age_years(records, 1, on, CAPTURED, strict=True) == pytest.approx(23.32, abs=0.01)
    before = EARLIER - timedelta(days=1)
    with pytest.raises(IdentityError, match="not yet known"):
        age_years(records, 4, on, before, strict=True)
    assert age_years(records, 4, on, before, strict=False) > 24
    for bad in (2, 3, 99):
        with pytest.raises(IdentityError, match="no verified birthdate"):
            age_years(records, bad, on, CAPTURED, strict=False)
    with pytest.raises(IdentityError, match="follow the birthdate"):
        age_years(records, 1, date(2001, 9, 6), CAPTURED, strict=False)


def test_pinned_age_loader_checks_both_receipts_and_keeps_statuses(tmp_path: Path) -> None:
    artifact = tmp_path / "age"
    artifact.mkdir()
    parquet = artifact / "player_age.parquet"
    with duckdb.connect() as connection:
        connection.execute(
            "CREATE TABLE age (player_id BIGINT, status VARCHAR, birth_date DATE, "
            "known_at TIMESTAMPTZ, first_season INTEGER, last_season INTEGER, source_sha256 VARCHAR)"
        )
        connection.executemany(
            "INSERT INTO age VALUES (?, ?, ?, ?, ?, ?, ?)",
            [
                (1, "verified", date(2000, 1, 2), CAPTURED, 2021, 2025, "a" * 64),
                (2, "missing", None, None, 2025, 2025, ""),
                (3, "conflict", None, None, 2024, 2025, "b" * 64),
            ],
        )
        connection.execute("COPY age TO ? (FORMAT PARQUET)", [str(parquet)])
    parquet_pin = sha256(parquet.read_bytes()).hexdigest()
    manifest = {
        "artifact": "player_age",
        "evidence_tier": "retrospective_capture_bound",
        "files": {"player_age.parquet": parquet_pin},
        "rows": 3,
    }
    manifest_path = artifact / "manifest.json"
    manifest_path.write_text(json.dumps(manifest))
    manifest_pin = sha256(manifest_path.read_bytes()).hexdigest()
    records = load_pinned_age_records(
        artifact, expected_manifest_sha256=manifest_pin, expected_parquet_sha256=parquet_pin
    )
    assert records[1].status == "verified"
    assert records[1].seasons == (2021, 2025)
    assert records[2].status == "missing"
    assert records[3].status == "conflict"
    assert (
        age_years(records, 1, date(2025, 1, 1), datetime(2026, 1, 1, tzinfo=EASTERN), strict=False)
        > 24
    )
    origin = datetime(2025, 1, 2, 2, tzinfo=UTC)
    expected = (date(2025, 1, 1) - date(2000, 1, 2)).days / 365.25
    assert age_at_origin(records, 1, origin, strict=False) == expected
    with pytest.raises(IdentityError, match="not yet known"):
        age_at_origin(records, 1, origin, strict=True)
    with pytest.raises(IdentityError, match="parquet differs"):
        load_pinned_age_records(
            artifact, expected_manifest_sha256=manifest_pin, expected_parquet_sha256="0" * 64
        )


def test_report_names_are_provable_or_absent() -> None:
    assert report_name("Alpha Able") == "Able, Alpha"
    assert report_name("Jaren Jackson Jr.") == "Jackson Jr., Jaren"
    assert report_name("Ed Moon Sun") is None
    assert report_name(None) is None


def test_movement_quarantines_only_rows_without_a_player() -> None:
    payload = _movement(
        [
            move("Signing", "2026-11-01", TEAM_A, 1.0),
            move("Trade", "2026-11-01", TEAM_A, 0.0, TEAM_B),
            move("ContractConverted", "2026-11-01", TEAM_A, 1.0),
        ]
    )
    kept, held, counts = parse_movement(payload)
    assert [t.kind for t in kept] == ["Signing"]
    assert kept[0].flags == ("two_way",)
    assert [h.reason for h in held] == ["no_player_id"]
    assert counts["ContractConverted"] == 1
    with pytest.raises(IdentityError):
        parse_movement(json.dumps({"NBA_Player_Movement": {"rows": [{"x": 1}]}}).encode())


@pytest.mark.parametrize(
    ("kind", "player"),
    [
        ("Trade", "1629029"),
        ("Trade", None),
        ("Trade", -3.0),
        ("Trade", 4.5),
        ("Trade", True),
        ("Signing", 0.0),
    ],
)
def test_unusable_player_ids_fail_closed(kind: str, player: Any) -> None:
    row = {**move(kind, "2026-11-01", TEAM_A, 1.0, TEAM_B), "PLAYER_ID": player}
    with pytest.raises(IdentityError, match="unusable PLAYER_ID"):
        parse_movement(_movement([move("Signing", "2026-11-01", TEAM_B, 9.0), row]))


def _row(change: dict[str, Any]) -> dict[str, Any]:
    return {**move("Waive", "2026-11-01", TEAM_A, 1.0), **change}


@pytest.mark.parametrize(
    ("row", "reason"),
    [
        (_row({"TEAM_ID": None}), "no_team_id"),
        (_row({"TRANSACTION_DATE": "2026-11-01T13:00:00"}), "unexpected_clock_time"),
        (_row({"TRANSACTION_DATE": "yesterday"}), "unparsable_date"),
        (_row({"Transaction_Type": "Mystery"}), "unknown_transaction_type"),
        (
            _row({"Transaction_Type": "Trade", "Additional_Sort": float(TEAM_A)}),
            "trade_with_self",
        ),
    ],
)
def test_defective_rows_naming_a_player_fail_closed(row: dict[str, Any], reason: str) -> None:
    with pytest.raises(IdentityError, match=reason):
        parse_movement(_movement([move("Signing", "2026-11-01", TEAM_B, 9.0), row]))


def test_blocked_players_lists_only_applicable_blocks(tmp_path: Path) -> None:
    moves = [
        move("Trade", "2026-11-10", TEAM_B, 5.0, TEAM_A),
        move("Waive", "2026-11-10", TEAM_A, 1.0),
    ]
    cap = load_capture(capture(tmp_path / "c", ROSTERS, moves))
    built = build_roster_events(cap, build_age_records(cap).names, basis="official_date")
    assert blocked_players(built, datetime(2026, 11, 10, 12, tzinfo=EASTERN)) == frozenset()
    assert blocked_players(built, datetime(2026, 11, 12, 12, tzinfo=EASTERN)) == frozenset({5})
    later = datetime(2026, 11, 11, 6, tzinfo=EASTERN)
    origin = datetime(2026, 11, 12, 12, tzinfo=EASTERN)
    assert blocked_players(built, origin, later) == frozenset()
    earlier = datetime(2026, 11, 10, 6, tzinfo=EASTERN)
    assert blocked_players(built, origin, earlier) == frozenset({5})


def test_events_obey_the_170_as_of_contract(tmp_path: Path) -> None:
    moves = [
        move("Trade", "2026-11-10", TEAM_B, 1.0, TEAM_A),
        move("Waive", "2026-11-12", TEAM_B, 1.0),
        move("Signing", "2026-11-12", TEAM_A, 4.0),
        move("Waive", "2026-11-12", TEAM_A, 4.0),  # same day, opposing outcomes
        move("Signing", "2026-11-12", TEAM_B, 5.0),  # name cannot be verified
        move("Signing", "2026-11-12", TEAM_B, 77.0),  # no identity in the age ledger
    ]
    root = capture(tmp_path / "c", ROSTERS, moves)
    cap = load_capture(root)
    names = build_age_records(cap).names
    strict = build_roster_events(cap, names)
    assert sorted(h.reason for h in strict.quarantined) == [
        "report_name_unverified",
        "report_name_unverified",
        "same_day_conflict",
        "same_day_conflict",
    ]
    assert {e.player_id for e in strict.events} == {1, 4, 5, 77}
    arrival, departure = (e for e in strict.events if e.player_id == 1)
    assert arrival.report_name == "Able, Alpha" and arrival.destination == str(TEAM_B)
    assert arrival.effective_at == datetime(2026, 11, 11, tzinfo=EASTERN)
    assert departure.destination is None
    assert (
        arrival.available_at == CAPTURED
        and arrival.sha256 == cap.of_kind("player_movement")[0].sha256
    )

    snapshot = RosterSnapshot(
        datetime(2026, 11, 1, tzinfo=UTC),
        datetime(2026, 11, 1, tzinfo=UTC),
        "a" * 64,
        frozenset({str(TEAM_A), str(TEAM_B)}),
        (Member(1, str(TEAM_A), "Able, Alpha"),),
    )
    origin = datetime(2026, 11, 11, 18, 0, tzinfo=EASTERN)
    # Capture-bound events were not known at a historical origin, so they cannot move a player.
    clean = [e for e in strict.events if e.player_id == 1]
    assert roster_at(snapshot, clean, origin).members[1].team_id == str(TEAM_A)
    replay = build_roster_events(cap, names, basis="official_date")
    clean_replay = [e for e in replay.events if e.player_id == 1]
    assert roster_at(snapshot, clean_replay, origin).members[1].team_id == str(TEAM_B)
    # The movement dated the same day is not effective until that Eastern day has ended.
    same_day = datetime(2026, 11, 10, 20, 0, tzinfo=EASTERN)
    assert roster_at(snapshot, clean_replay, same_day).members[1].team_id == str(TEAM_A)
    live = datetime(2026, 11, 30, 12, 0, tzinfo=EASTERN)
    assert 1 not in roster_at(snapshot, clean, live).members


def _box(path: Path, rows: list[tuple[Any, ...]]) -> None:
    with duckdb.connect() as connection:
        connection.execute(
            "CREATE TABLE b (player_id VARCHAR, team_id VARCHAR, game_date DATE, min DOUBLE)"
        )
        connection.executemany("INSERT INTO b VALUES (?, ?, ?, ?)", rows)
        connection.execute("COPY b TO ? (FORMAT PARQUET)", [str(path)])


def test_build_publishes_separate_artifacts_and_never_overwrites(tmp_path: Path) -> None:
    moves = [
        move("Trade", "2026-11-10", TEAM_B, 1.0, TEAM_A),
        move("Waive", "2026-11-20", TEAM_B, 1.0),
    ]
    root = capture(tmp_path / "c", ROSTERS, moves)
    box = tmp_path / "box.parquet"
    _box(
        box,
        [
            ("1", str(TEAM_B), date(2026, 11, 12), 30.0),
            ("1", str(TEAM_B), date(2026, 11, 25), 5.0),
            ("2", str(TEAM_A), date(2026, 11, 12), 10.0),
            ("9", str(TEAM_A), date(2026, 11, 12), 10.0),
        ],
    )
    age_dir, roster_dir = tmp_path / "age", tmp_path / "roster"
    summary = build(root, age_dir, roster_dir, {"2026-27": [box]})
    assert summary["audit"]["arrival_with_later_appearance"] == 1
    assert summary["audit"]["departure_followed_by_appearance_same_team"] == 1
    assert (age_dir / "player_age.parquet").exists()
    assert not (age_dir / "roster_events.parquet").exists()
    receipt = json.loads((roster_dir / "manifest.json").read_text())
    assert receipt["evidence_tier"] == "retrospective_capture_bound"
    assert (
        receipt["files"]["roster_events.parquet"]
        == sha256((roster_dir / "roster_events.parquet").read_bytes()).hexdigest()
    )
    coverage = json.loads((age_dir / "manifest.json").read_text())["coverage_by_season"]["2026-27"]
    assert coverage["players"] == 3 and coverage["players_with_birthdate"] == 1
    with pytest.raises(IdentityError, match="refusing to overwrite"):
        build(root, age_dir, tmp_path / "other", {"2026-27": [box]})


def test_audit_counts_contradictions(tmp_path: Path) -> None:
    cap = load_capture(capture(tmp_path / "c", ROSTERS, [move("Waive", "2026-11-10", TEAM_A, 1.0)]))
    kept, _, _ = parse_movement((cap.directory / "movement.json").read_bytes())
    box = tmp_path / "b.parquet"
    _box(box, [("1", str(TEAM_A), date(2026, 11, 20), 12.0)])
    audit = audit_against_box({"2026-27": [box]}, {}, kept)
    assert audit.transactions["departure_followed_by_appearance_same_team"] == 1


def _blocked_snapshot(player: int, team: int, name: str) -> RosterSnapshot:
    stamp = datetime(2026, 11, 1, tzinfo=UTC)
    return RosterSnapshot(
        stamp, stamp, "a" * 64, frozenset({str(TEAM_A)}), (Member(player, str(team), name),)
    )


@pytest.mark.parametrize(
    ("moves", "player", "name"),
    [
        # Unverifiable report name: a three-token surname-less display name.
        ([move("Trade", "2026-11-10", TEAM_B, 5.0, TEAM_A)], 5, "Moon, Ed"),
        # Same-day conflict: sign and waive on one day.
        (
            [move("Signing", "2026-11-10", TEAM_B, 4.0), move("Waive", "2026-11-10", TEAM_A, 4.0)],
            4,
            "Dunn Jr., Dee",
        ),
    ],
)
def test_quarantined_movements_cannot_yield_a_stale_roster(
    tmp_path: Path, moves: list[dict[str, Any]], player: int, name: str
) -> None:
    cap = load_capture(capture(tmp_path / "c", ROSTERS, moves))
    built = build_roster_events(cap, build_age_records(cap).names, basis="official_date")
    assert built.quarantined and all(built.blocks)
    snapshot = _blocked_snapshot(player, TEAM_A, name)
    after = datetime(2026, 11, 12, 18, 0, tzinfo=EASTERN)
    # The dropped-event behaviour this guards against: no events means a silent stale answer.
    assert roster_at(snapshot, [], after).members[player].team_id == str(TEAM_A)
    with pytest.raises(ValueError):
        roster_at(snapshot, built.events, after)
    # Before the quarantined movement became effective, the snapshot is still correct.
    before = datetime(2026, 11, 10, 12, 0, tzinfo=EASTERN)
    assert roster_at(snapshot, built.events, before).members[player].team_id == str(TEAM_A)


def test_dst_effective_instants() -> None:
    spring = effective_instant(date(2026, 3, 7))
    fall = effective_instant(date(2026, 10, 31))
    assert spring.isoformat() == "2026-03-08T00:00:00-05:00"
    assert fall.isoformat() == "2026-11-01T00:00:00-04:00"
    assert (
        effective_instant(date(2026, 3, 8)).astimezone(UTC) - spring.astimezone(UTC)
    ) == timedelta(hours=23)
    assert (
        effective_instant(date(2026, 11, 1)).astimezone(UTC) - fall.astimezone(UTC)
    ) == timedelta(hours=25)


def _edit_manifest(root: Path, change: Any) -> None:
    path = root / "manifest.json"
    manifest = json.loads(path.read_text())
    change(manifest)
    path.write_text(json.dumps(manifest))


def test_capture_validation_fails_closed(tmp_path: Path) -> None:
    for name, change, message in (
        ("kind", lambda m: m["assets"][0].update(kind="mystery"), "unknown capture asset kind"),
        ("season", lambda m: m["assets"][0].update(season_end_year=None), "season_end_year"),
        ("naive", lambda m: m["assets"][0].update(retrieved_at="2026-11-29T21:00:00"), "timezone"),
    ):
        root = capture(tmp_path / name, ROSTERS, [])
        _edit_manifest(root, change)
        with pytest.raises(IdentityError, match=message):
            load_capture(root)
    root = capture(tmp_path / "missing", ROSTERS, [])
    (root / "rosters_2023.parquet").unlink()
    with pytest.raises(IdentityError, match="missing"):
        load_capture(root)
    root = capture(tmp_path / "pin", ROSTERS, [])
    digest = load_capture(root).manifest_sha256
    assert load_capture(root, expected_manifest_sha256=digest)
    with pytest.raises(IdentityError, match="pinned receipt"):
        load_capture(root, expected_manifest_sha256="0" * 64)
