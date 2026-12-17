"""Offline tests for the #674 first-game transaction coverage audit (synthetic data only)."""

from __future__ import annotations

import hashlib
import json
from datetime import date
from pathlib import Path

import duckdb
import pytest

from bil.data import transaction_coverage as tc

E = tc.Event
A = tc.Appearance


def _movement(rows: list[dict]) -> bytes:
    return json.dumps({"NBA_Player_Movement": {"rows": rows, "columns": []}}).encode()


def _row(kind: str, day: str, player: float, team: float) -> dict:
    return {
        "Transaction_Type": kind,
        "TRANSACTION_DATE": f"{day}T00:00:00",
        "PLAYER_ID": player,
        "TEAM_ID": team,
    }


def test_parse_raw_movement() -> None:
    payload = _movement(
        [
            _row("Signing", "2019-07-10", 1.0, 10.0),
            _row("Trade", "2020-02-05", 0.0, 10.0),  # a pick: no player
            _row("Waive", "2020-01-01", 1.0, 10.0),
            _row("ContractConverted", "2020-01-02", 1.0, 10.0),  # no membership change
            _row("AwardOnWaivers", "2020-01-03", 2.0, 20.0),
        ]
    )
    with pytest.raises(tc.TransactionCoverageError):
        tc.parse_raw_movement(payload)  # not the #217 bytes
    events = tc.parse_raw_movement(payload, hashlib.sha256(payload).hexdigest())
    assert events == [
        E(1, 10, date(2019, 7, 10), True),
        E(1, 10, date(2020, 1, 1), False),
        E(2, 20, date(2020, 1, 3), True),
    ]


def test_load_roster_events(tmp_path: Path) -> None:
    path = tmp_path / "roster_events.parquet"
    duckdb.connect().execute(
        "copy (select * from (values "
        "(1::bigint, timestamptz '2019-07-11 04:00:00+00', 'Signing', '10', ''), "
        "(1, timestamptz '2020-01-02 05:00:00+00', 'Waive', null, ''), "
        "(2, timestamptz '2020-01-04 05:00:00+00', 'Signing', '20', 'report_name_unverified')) "
        f"t(player_id, effective_at, kind, destination_team_id, block)) to '{path}'"
    )
    events = tc.load_roster_events(path, hashlib.sha256(path.read_bytes()).hexdigest())
    assert events == [
        E(1, 10, date(2019, 7, 10), True),  # effective next Eastern midnight
        E(1, None, date(2020, 1, 1), False),
        E(2, 20, date(2020, 1, 3), True, blocked=True),
    ]
    with pytest.raises(tc.TransactionCoverageError):
        tc.load_roster_events(path)


def test_team_changes_and_audit() -> None:
    apps = [
        A(1, 10, date(2019, 10, 23), 2020),  # first seen
        A(1, 10, date(2019, 10, 25), 2020),
        A(1, 20, date(2020, 2, 7), 2020),  # in-season trade, dated the day before
        A(1, 30, date(2020, 12, 23), 2021),  # offseason move, signing on game day
        A(2, 40, date(2020, 1, 10), 2020),  # first seen, no transaction
    ]
    changes = tc.team_changes(apps)
    assert [c.kind for c in changes] == ["first_seen", "in_season", "offseason", "first_seen"]
    events = [
        E(1, 10, date(2019, 7, 10), True),
        E(1, 20, date(2020, 2, 6), True),
        E(1, 30, date(2020, 12, 23), True),
        E(1, 20, date(2019, 1, 1), True),  # before the previous game: not this move
    ]
    report = tc.audit(changes, events)
    zero = {"blocked": 0, "same_day_only": 0, "uncovered": 0}
    assert report["totals"] == {
        "first_seen": {"changes": 2, "covered": 1, **zero, "uncovered": 1},
        "in_season": {"changes": 1, "covered": 1, **zero},
        "offseason": {"changes": 1, "covered": 0, **zero, "same_day_only": 1},
    }
    assert tc.audit(changes, events, first_season=2021)["totals"].keys() == {"offseason"}


def test_waive_voids_and_block_overrides() -> None:
    change = tc.TeamChange(1, 20, date(2020, 2, 7), 2020, "in_season", date(2020, 1, 20))
    signed = E(1, 20, date(2020, 1, 25), True)
    for departure_team in (20, None):  # raw waives name the team; built waives do not
        waived = E(1, departure_team, date(2020, 2, 1), False)
        assert tc._classify(change, [signed, waived]) == "uncovered"
    other_team_waive = E(1, 99, date(2020, 2, 1), False)
    assert tc._classify(change, [signed, other_team_waive]) == "covered"
    resigned = E(1, 20, date(2020, 2, 3), True)
    assert tc._classify(change, [signed, E(1, None, date(2020, 2, 1), False), resigned]) == (
        "covered"
    )
    blocked = E(1, 20, date(2020, 1, 30), True, blocked=True)
    assert tc._classify(change, [signed, blocked]) == "blocked"
    assert tc._classify(change, [E(1, 20, date(2020, 2, 7), True)]) == "same_day_only"


def test_write_once_is_read_only_and_never_overwrites(tmp_path: Path) -> None:
    out = tmp_path / "a" / "report.json"
    tc.write_once(out, "{}\n")
    assert not out.stat().st_mode & 0o222
    with pytest.raises(tc.TransactionCoverageError):
        tc.write_once(out, "{}\n")
    assert not list(out.parent.glob(".*tmp"))
