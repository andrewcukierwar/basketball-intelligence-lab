"""Roster census from mirror captures, and its combination with #217 events (#256)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import duckdb
import pytest

from bil.data import mirror_capture as mc
from bil.data.player_identity import EASTERN, RosterBuild, blocked_players, effective_instant
from bil.data.roster_census import (
    CensusError,
    build_roster_census,
    census_series,
    latest_census,
    roster_from_census,
)
from bil.models.availability_minutes import RosterEvent, RosterSnapshot, roster_at

TEAMS = [1610612737 + i for i in range(30)]
RETRIEVED = datetime(2026, 11, 30, 17, 0, tzinfo=UTC)
PIN = "a" * 64


def roster_bytes(
    tmp_path: Path, extra: list[tuple[int, int, str | None]] = (), per_team: int = 13
) -> bytes:
    """30 teams x ``per_team`` players named ``First<id> Last<id>``, plus explicit extra rows."""
    rows: list[tuple[int, int, str | None]] = []
    for t, team in enumerate(TEAMS):
        for p in range(per_team):
            pid = 1000 * (t + 1) + p
            rows.append((team, pid, f"First{pid} Last{pid}"))
    rows += list(extra)
    path = tmp_path / f"roster-{len(list(tmp_path.glob('roster-*')))}.parquet"
    with duckdb.connect() as connection:
        connection.execute(
            "CREATE TABLE r (team_id BIGINT, player_id BIGINT, player VARCHAR, season INTEGER)"
        )
        connection.executemany("INSERT INTO r VALUES (?, ?, ?, 2027)", rows)
        connection.execute("COPY r TO ? (FORMAT PARQUET)", [str(path)])
    return path.read_bytes()


def capture_roster(
    tmp_path: Path, root: Path, data: bytes, moment: datetime, updated: str | None
) -> mc.MirrorCapture:
    def fetch(url: str) -> mc.Response:
        if "/releases/tags/" in url:
            item: dict[str, Any] = {"name": "rosters_2027.parquet", "id": 7, "size": len(data)}
            if updated:
                item["updated_at"] = updated
            return mc.Response(200, json.dumps({"assets": [item]}).encode())
        return mc.Response(200, data)

    summary = mc.capture(
        root, groups=("roster",), fetch=fetch, clock=lambda: moment, sleep=lambda s: None
    )
    return mc.load_mirror_capture(root, summary["capture"])


def test_census_clocks_are_the_retrieval_time_and_pin_the_stored_bytes(tmp_path: Path) -> None:
    root = tmp_path / "store"
    capture = capture_roster(
        tmp_path, root, roster_bytes(tmp_path), RETRIEVED, "2026-11-30T15:02:00Z"
    )
    census = build_roster_census(root, capture)
    asset = capture.asset("roster")
    assert asset is not None
    snap = census.snapshot
    assert snap.effective_at == snap.available_at == asset.retrieved_at == RETRIEVED
    assert snap.sha256 == asset.sha256 and len(snap.complete_teams) == 30
    assert len(snap.members) == 30 * 13 and census.flags == ()
    assert census.mirror_lag == timedelta(hours=1, minutes=58)
    assert snap.members[0].report_name == "Last1000, First1000"
    later = build_roster_census(root, capture, effective_at=RETRIEVED + timedelta(hours=1))
    assert later.snapshot.available_at == RETRIEVED
    with pytest.raises(CensusError, match="before it was retrieved"):
        build_roster_census(root, capture, effective_at=RETRIEVED - timedelta(seconds=1))
    with pytest.raises(CensusError, match="timezone"):
        build_roster_census(root, capture, effective_at=datetime(2026, 12, 1))


def test_stale_or_undated_mirrors_claim_no_team(tmp_path: Path) -> None:
    root = tmp_path / "store"
    data = roster_bytes(tmp_path)
    stale = capture_roster(tmp_path, root, data, RETRIEVED, "2026-11-28T15:00:00Z")
    census = build_roster_census(root, stale)
    assert "stale_mirror" in census.flags and census.snapshot.complete_teams == frozenset()
    undated = capture_roster(tmp_path, root, data, RETRIEVED + timedelta(days=1), None)
    flagged = build_roster_census(root, undated)
    assert "mirror_updated_at_unknown" in flagged.flags and not flagged.snapshot.complete_teams
    future = capture_roster(
        tmp_path, root, data, RETRIEVED + timedelta(days=2), "2027-01-01T00:00:00Z"
    )
    with pytest.raises(CensusError, match="after the capture"):
        build_roster_census(root, future)
    rejected: dict[str, str] = {}
    series = census_series(root, rejected)
    assert (
        len(series) == 2
        and len(rejected) == 1
        and "after the capture" in next(iter(rejected.values()))
    )
    assert latest_census(series, RETRIEVED + timedelta(days=5)) is None


def test_unplaceable_players_are_unknown_not_members(tmp_path: Path) -> None:
    root = tmp_path / "store"
    extra = [
        (TEAMS[0], 7, "Madonna"),  # no provable report spelling
        (TEAMS[0], 8, "Dup Player"),
        (TEAMS[1], 8, "Dup Player"),  # traded duplicate, both rows
    ]
    capture = capture_roster(
        tmp_path, root, roster_bytes(tmp_path, extra), RETRIEVED, "2026-11-30T16:00:00Z"
    )
    census = build_roster_census(root, capture)
    assert census.unknown_players == {7, 8}
    assert {m.player_id for m in census.snapshot.members}.isdisjoint({7, 8})
    assert "unknown_players_present" in census.flags


def test_small_teams_are_not_complete(tmp_path: Path) -> None:
    root = tmp_path / "store"
    capture = capture_roster(
        tmp_path, root, roster_bytes(tmp_path, per_team=12), RETRIEVED, "2026-11-30T16:00:00Z"
    )
    census = build_roster_census(root, capture)
    assert census.snapshot.complete_teams == frozenset()
    assert "fewer_than_30_complete_teams" in census.flags


def test_series_orders_captures_and_picks_the_latest_usable_census(tmp_path: Path) -> None:
    root = tmp_path / "store"
    data = roster_bytes(tmp_path)
    for days in (0, 7, 3):
        capture_roster(
            tmp_path,
            root,
            data,
            RETRIEVED + timedelta(days=days),
            (RETRIEVED + timedelta(days=days, hours=-2)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        )
    series = census_series(root)
    times = [c.snapshot.available_at for c in series]
    assert times == sorted(times) and len(series) == 3
    assert latest_census(series, RETRIEVED - timedelta(seconds=1)) is None
    assert latest_census(series, RETRIEVED + timedelta(days=4)) is series[1]
    assert latest_census(series, RETRIEVED + timedelta(days=30)) is series[2]


# --- Combination with #217 events ------------------------------------------------------------


def block(player: int, day: str, name: str | None = None, team: str | None = "9") -> RosterEvent:
    return RosterEvent(
        player_id=player,
        destination=team,
        report_name=name,
        effective_at=effective_instant(datetime.fromisoformat(day).date()),
        available_at=datetime(2026, 11, 29, 21, 6, tzinfo=UTC),
        sha256=PIN,
    )


def make_build(*events: RosterEvent) -> RosterBuild:
    blocks = tuple("report_name_unverified" if e.report_name is None else "" for e in events)
    return RosterBuild(tuple(events), blocks, (), (), (), {})


def test_a_census_supersedes_earlier_blocks_but_not_later_ones(tmp_path: Path) -> None:
    root = tmp_path / "store"
    capture = capture_roster(
        tmp_path, root, roster_bytes(tmp_path), RETRIEVED, "2026-11-30T16:00:00Z"
    )
    census = build_roster_census(root, capture)
    team = str(TEAMS[0])
    early = block(1000, "2026-11-28")  # dated before the census; effective 11-29 00:00 ET
    late = block(2000, "2026-11-30")  # effective 12-01 00:00 ET, after the census
    clean = block(3000, "2026-12-01", "Last3000, First3000", team)
    build = make_build(early, late, clean)
    origin = datetime(2026, 12, 2, 19, 0, tzinfo=EASTERN)

    assert blocked_players(build, origin) == {1000, 2000}
    assert blocked_players(build, origin, census.snapshot.effective_at) == {2000}

    result = roster_from_census(census, build, origin)
    assert result.unknown_players == {2000}
    assert 1000 in result.roster.members and 2000 not in result.roster.members
    assert result.roster.members[3000].team_id == team  # clean event rolled forward
    assert (
        PIN in result.roster.source_sha256 and census.snapshot.sha256 in result.roster.source_sha256
    )

    # Without the per-player handling the later block still fails the whole call.
    with pytest.raises(ValueError, match="report identity"):
        roster_at(census.snapshot, list(build.events), origin)

    # An origin before the late block takes effect sees no unknowns at all.
    before = datetime(2026, 11, 30, 23, 0, tzinfo=EASTERN)
    assert roster_from_census(census, build, before).unknown_players == frozenset()


def test_census_unknowns_carry_into_the_combined_result_and_future_census_is_refused(
    tmp_path: Path,
) -> None:
    root = tmp_path / "store"
    capture = capture_roster(
        tmp_path,
        root,
        roster_bytes(tmp_path, [(TEAMS[0], 7, "Madonna")]),
        RETRIEVED,
        "2026-11-30T16:00:00Z",
    )
    census = build_roster_census(root, capture)
    origin = datetime(2026, 12, 2, 19, 0, tzinfo=EASTERN)
    result = roster_from_census(census, make_build(), origin)
    assert result.unknown_players == {7} and 7 not in result.roster.members
    with pytest.raises(ValueError, match="no eligible roster snapshot"):
        roster_from_census(census, make_build(), RETRIEVED - timedelta(minutes=1))


def test_snapshot_type_matches_the_170_contract(tmp_path: Path) -> None:
    root = tmp_path / "store"
    capture = capture_roster(
        tmp_path, root, roster_bytes(tmp_path), RETRIEVED, "2026-11-30T16:00:00Z"
    )
    assert isinstance(build_roster_census(root, capture).snapshot, RosterSnapshot)
