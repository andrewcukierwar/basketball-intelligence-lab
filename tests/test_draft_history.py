"""Offline unit tests for pinned SportsDataverse draft history and leak-free reader (#413)."""

from __future__ import annotations

import hashlib
import json
from datetime import date
from pathlib import Path

import duckdb
import numpy as np
import pytest

from bil.data.draft_history import (
    DraftRecord,
    _http_get,
    _write_immutable,
    classify_draft_slot,
    draft_known_as_of,
    load_draft_history,
    verify_manifest,
)
from bil.features.box import Appearance
from bil.models.darko.rookie_prior import build_crosswalk_from_draft_history


def _write_draft_fixture(
    draft_dir: Path,
    end_year: int,
    rows: list[tuple[int, str, int, int, int, int]],
) -> Path:
    draft_dir.mkdir(parents=True, exist_ok=True)
    pq_path = draft_dir / f"draft_{end_year}.parquet"
    with duckdb.connect() as db:
        db.execute(
            """
            CREATE TABLE d (
                person_id BIGINT,
                player_name VARCHAR,
                season INTEGER,
                round_number BIGINT,
                round_pick BIGINT,
                overall_pick BIGINT
            )
            """
        )
        db.executemany("INSERT INTO d VALUES (?, ?, ?, ?, ?, ?)", rows)
        db.execute("COPY d TO ? (FORMAT PARQUET)", [str(pq_path)])
    digest = hashlib.sha256(pq_path.read_bytes()).hexdigest()
    manifest_path = draft_dir / "manifest.json"
    if manifest_path.exists():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    else:
        manifest = {
            "schema_version": "nba-draft-history-v1",
            "assets": [],
        }
    manifest["assets"].append(
        {
            "kind": "draft_release",
            "path": pq_path.name,
            "season_end_year": end_year,
            "draft_year": end_year - 1,
            "row_count": len(rows),
            "size_bytes": pq_path.stat().st_size,
            "sha256": digest,
        }
    )
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return pq_path


def _write_roster_fixture(
    rosters_dir: Path,
    end_year: int,
    rows: list[tuple[int, str, str]],
) -> Path:
    rosters_dir.mkdir(parents=True, exist_ok=True)
    pq_path = rosters_dir / f"rosters_{end_year}.parquet"
    with duckdb.connect() as db:
        db.execute("CREATE TABLE r (player_id BIGINT, height VARCHAR, exp VARCHAR)")
        db.executemany("INSERT INTO r VALUES (?, ?, ?)", rows)
        db.execute("COPY r TO ? (FORMAT PARQUET)", [str(pq_path)])
    return pq_path


def _make_appearance(player_id: str, game_id: str, game_date: date) -> Appearance:
    return Appearance(
        game_id=game_id,
        player_id=player_id,
        team_id="1610612738",
        opp_team_id="1610612747",
        season_type="regular",
        game_date=game_date,
        minutes_ms=1_200_000,
        fgm=5,
        fga=10,
        fg3m=2,
        fg3a=4,
        ftm=2,
        fta=2,
        pts=14,
        oreb=1,
        dreb=4,
        ast=3,
        tov=1,
        stl=1,
        blk=0,
        pf=2,
    )


def test_draft_known_as_of_dates() -> None:
    assert draft_known_as_of(2003) == date(2003, 7, 1)
    assert draft_known_as_of(2020) == date(2020, 11, 18)
    assert draft_known_as_of(2021) == date(2021, 7, 29)
    assert draft_known_as_of(2025) == date(2025, 7, 1)


def test_load_and_verify_draft_history(tmp_path: Path) -> None:
    draft_dir = tmp_path / "draft"
    _write_draft_fixture(
        draft_dir,
        2026,
        [
            (1642843, "Cooper Flagg", 2026, 1, 1, 1),
            (1642850, "Later Pick", 2026, 1, 20, 20),
        ],
    )
    digests: dict[str, str] = {}
    records = load_draft_history(draft_dir, verify=True, digests=digests)
    assert set(records) == {"1642843", "1642850"}
    assert records["1642843"].draft_year == 2025
    assert records["1642843"].overall_pick == 1
    assert records["1642843"].known_as_of == date(2025, 7, 1)
    assert str(draft_dir / "draft_2026.parquet") in digests
    assert str(draft_dir / "manifest.json") in digests


def test_verify_manifest_rejects_tampering_and_traversal(tmp_path: Path) -> None:
    draft_dir = tmp_path / "draft"
    pq_path = _write_draft_fixture(draft_dir, 2025, [(1, "Test Player", 2025, 1, 1, 1)])
    pq_path.write_bytes(b"corrupted")
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        verify_manifest(draft_dir)

    escape_dir = tmp_path / "escape"
    escape_dir.mkdir()
    (escape_dir / "manifest.json").write_text(
        json.dumps({"assets": [{"path": "../outside.parquet", "sha256": "0" * 64}]}),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="escapes draft directory"):
        verify_manifest(escape_dir)


def test_load_draft_history_rejects_season_mismatch(tmp_path: Path) -> None:
    draft_dir = tmp_path / "draft"
    _write_draft_fixture(draft_dir, 2025, [(1, "Bad Season", 2024, 1, 1, 1)])
    with pytest.raises(ValueError, match="Unexpected season"):
        load_draft_history(draft_dir, verify=True)


def test_http_get_rejects_disallowed_host_and_traversal() -> None:
    with pytest.raises(ValueError, match="disallowed URL"):
        _http_get("https://www.kaggle.com/datasets/justinas/nba-players-data")
    with pytest.raises(ValueError, match="path traversal"):
        _http_get("https://github.com/sportsdataverse/sportsdataverse-data/../other")


def test_write_immutable_sets_readonly_and_refuses_overwrite(tmp_path: Path) -> None:
    target = tmp_path / "immutable.bin"
    _write_immutable(target, b"hello")
    assert target.read_bytes() == b"hello"
    assert (target.stat().st_mode & 0o777) == 0o444
    with pytest.raises(FileExistsError):
        _write_immutable(target, b"overwrite")


def test_duplicate_person_id_keeps_earliest_draft(tmp_path: Path) -> None:
    draft_dir = tmp_path / "draft"
    _write_draft_fixture(draft_dir, 2024, [(555, "Dup Player", 2024, 1, 10, 10)])
    _write_draft_fixture(draft_dir, 2025, [(555, "Dup Player", 2025, 2, 40, 40)])
    records = load_draft_history(draft_dir, verify=True)
    assert records["555"].draft_year == 2023
    assert records["555"].overall_pick == 10


def test_classify_draft_slot_leak_free_and_bounds() -> None:
    records = {
        "100": DraftRecord("100", "Lottery 2020", 2020, 3, 1, 3, draft_known_as_of(2020)),
        "101": DraftRecord("101", "Lottery 2021", 2021, 5, 1, 5, draft_known_as_of(2021)),
        "200": DraftRecord("200", "Second Round", 2024, 38, 2, 8, draft_known_as_of(2024)),
        "250": DraftRecord("250", "Draft And Stash", 2021, 28, 1, 28, draft_known_as_of(2021)),
    }
    # Accepted after Nov 18, 2020 draft.
    assert classify_draft_slot(
        "100",
        debut_season=2020,
        debut_date=date(2020, 12, 23),
        first_career_season=2020,
        draft_records=records,
    ) == (2020, 3, "lottery")

    # Rejected before Nov 18, 2020 draft (leak-free guard).
    assert classify_draft_slot(
        "100",
        debut_season=2020,
        debut_date=date(2020, 10, 1),
        first_career_season=2020,
        draft_records=records,
    ) == (None, None, "missing")

    # COVID 2021 draft (July 29, 2021): rejected before draft, accepted after.
    assert classify_draft_slot(
        "101",
        debut_season=2021,
        debut_date=date(2021, 7, 15),
        first_career_season=2021,
        draft_records=records,
    ) == (None, None, "missing")
    assert classify_draft_slot(
        "101",
        debut_season=2021,
        debut_date=date(2021, 10, 20),
        first_career_season=2021,
        draft_records=records,
    ) == (2021, 5, "lottery")

    # Draft-and-stash: drafted in 2021, debuted in 2024 -> accepted; drafted after debut -> rejected.
    assert classify_draft_slot(
        "250",
        debut_season=2024,
        debut_date=date(2024, 10, 25),
        first_career_season=2024,
        draft_records=records,
    ) == (2021, 28, "later_pick")
    assert classify_draft_slot(
        "200",
        debut_season=2023,
        debut_date=date(2024, 10, 25),
        first_career_season=2023,
        draft_records=records,
    ) == (None, None, "missing")

    # Undrafted within covered window (1996..2025) after draft date.
    assert classify_draft_slot(
        "300",
        debut_season=2025,
        debut_date=date(2025, 10, 25),
        first_career_season=2025,
        draft_records=records,
    ) == (None, None, "undrafted")

    # Symmetric pre-draft guard for undrafted.
    assert classify_draft_slot(
        "300",
        debut_season=2025,
        debut_date=date(2025, 6, 1),
        first_career_season=2025,
        draft_records=records,
    ) == (None, None, "missing")

    # Pre-1996 veteran absent from draft table stays missing, NOT undrafted.
    assert classify_draft_slot(
        "400",
        debut_season=2003,
        debut_date=date(2003, 10, 29),
        first_career_season=1992,
        draft_records=records,
    ) == (None, None, "missing")

    # Post-2025 rookie (2026-27) outside pinned window stays missing, NOT undrafted.
    assert classify_draft_slot(
        "500",
        debut_season=2026,
        debut_date=date(2026, 10, 22),
        first_career_season=2026,
        draft_records=records,
    ) == (None, None, "missing")


def test_build_crosswalk_from_draft_history_is_leak_free(tmp_path: Path) -> None:
    draft_dir = tmp_path / "draft"
    rosters_dir = tmp_path / "rosters"
    _write_draft_fixture(
        draft_dir,
        2026,
        [(1001, "Lottery Rookie", 2026, 1, 2, 2)],
    )
    # Earlier-season roster (2001-02 -> rosters_2002) with no player debuting in 2001 in careers:
    # must still be scanned so pre-1996 veteran 1004 (first box game in 2004-05) gets career_first=1992.
    _write_roster_fixture(
        rosters_dir,
        2002,
        [(1004, "6-9", "9")],
    )
    _write_roster_fixture(
        rosters_dir,
        2005,
        [(1004, "6-9", "10")],
    )
    # Debut season roster (2025-26 -> rosters_2026) and a future roster (2026-27 -> rosters_2027)
    _write_roster_fixture(
        rosters_dir,
        2026,
        [
            (1001, "6-8", "R"),
            (1002, "6-3", "R"),
        ],
    )
    # Future roster has a different height for 1001; must NOT leak back to 2025 debut.
    _write_roster_fixture(
        rosters_dir,
        2027,
        [
            (1001, "6-10", "1"),
            (1003, "6-5", "R"),
        ],
    )
    careers = {
        "1001": [_make_appearance("1001", "0022500001", date(2025, 10, 22))],
        "1002": [_make_appearance("1002", "0022500001", date(2025, 10, 22))],
        "1003": [_make_appearance("1003", "0022600001", date(2026, 10, 21))],
        "1004": [_make_appearance("1004", "0020400001", date(2004, 11, 3))],
    }
    birthdates = {
        "1001": date(2006, 12, 21),
        "1002": date(2003, 5, 10),
        "1003": date(2007, 1, 5),
        "1004": date(1971, 10, 22),
    }
    crosswalk = build_crosswalk_from_draft_history(
        careers,
        draft_dir,
        rosters_dir,
        birthdates,
        min_covered_draft_year=1996,
    )

    p1 = crosswalk["1001"]
    assert p1.draft_year == 2025
    assert p1.pick == 2
    assert p1.draft_status == "lottery"
    assert p1.height_inches == 80  # 6-8 from debut season, not 6-10 from future roster
    assert p1.design(date(2025, 10, 21)) is None  # before known_as_of
    design = p1.design(date(2025, 10, 22))
    assert design is not None and np.all(np.isfinite(design))

    p2 = crosswalk["1002"]
    assert p2.draft_year is None
    assert p2.pick is None
    assert p2.draft_status == "undrafted"
    assert p2.design(date(2025, 10, 22)) is not None

    # 2026-27 rookie beyond pinned 2025 draft window stays missing, NOT undrafted.
    p3 = crosswalk["1003"]
    assert p3.draft_status == "missing"

    # Pre-1996 veteran whose earlier roster (2001-02) implies 1992 career start stays missing.
    p4 = crosswalk["1004"]
    assert p4.earlier_bio_season == 1992
    assert p4.draft_status == "missing"
