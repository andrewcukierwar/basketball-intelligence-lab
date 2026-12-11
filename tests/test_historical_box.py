"""Historical (pre-1996) ESPN box-score ingest tests (#492)."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import duckdb
import pytest

from bil.data.historical_box import (
    CANONICAL_STATS,
    INDEX_NAME,
    STAT_COLUMNS,
    billmill_overlap_ids,
    box_url,
    build_crosswalk,
    canonicalize,
    capture_historical_box,
    normalize_name,
    parse_player_index,
)


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _write_parquet(path: Path, columns: list[tuple[str, str]], rows: list[tuple[Any, ...]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    schema = ", ".join(f'"{name}" {kind}' for name, kind in columns)
    with duckdb.connect() as con:
        con.execute(f"CREATE TABLE tbl ({schema})")
        if rows:
            placeholders = ", ".join("?" for _ in columns)
            con.executemany(f"INSERT INTO tbl VALUES ({placeholders})", rows)
        escaped = str(path).replace("'", "''")
        con.execute(f"COPY tbl TO '{escaped}' (FORMAT PARQUET)")


def _index_text(rows: list[tuple[int, str, str, str]]) -> str:
    entries = ",\n".join(
        f'[{pid}, "{last}", "{first}", "{full}", False]' for pid, last, first, full in rows
    )
    return f"# synthetic player index\nplayers = [\n{entries},\n]\n"


# --- parse_player_index ---------------------------------------------------


def test_parse_player_index_parses_entries() -> None:
    text = (
        "# header\n"
        "players = [\n"
        '[600012, "Mikan", "George", "George Mikan", False],\n'
        '[700001, "Smith", "John", "John Smith", True],\n'
        '[800001, "Williams", "John", "John Williams", False]\n'
        "]\n"
    )
    assert parse_player_index(text) == [
        (600012, "Mikan", "George", "George Mikan"),
        (700001, "Smith", "John", "John Smith"),
        (800001, "Williams", "John", "John Williams"),
    ]


def test_parse_player_index_missing_list_raises() -> None:
    with pytest.raises(ValueError, match="player index list not found"):
        parse_player_index("other = [[1, 2]]\n")
    with pytest.raises(ValueError, match="player index list not found"):
        parse_player_index("")


# --- normalize_name -------------------------------------------------------


def test_normalize_name_punctuation_accents_and_suffixes() -> None:
    assert normalize_name("Nikola Jokić") == "nikola jokic"
    assert normalize_name("José María López Sr.") == "jose maria lopez"
    assert normalize_name("Ken Griffey Jr.") == "ken griffey"
    assert normalize_name("John Smith III") == "john smith"
    assert normalize_name("Jean-Luc Picard") == "jean luc picard"
    assert normalize_name("Mary-Kate O'Neil") == "mary kate o neil"
    # Only the suffix tokens themselves are dropped, not longer names.
    assert normalize_name("Junior Smith") == "junior smith"


def test_normalize_name_drop_initials_removes_single_letter_tokens_only() -> None:
    assert normalize_name("John S. Williams") == "john s williams"
    assert normalize_name("John S. Williams", drop_initials=True) == "john williams"
    assert normalize_name("J. R. Smith", drop_initials=True) == "smith"
    # Two-letter tokens are not initials and survive.
    assert normalize_name("Jo Smith", drop_initials=True) == "jo smith"
    assert normalize_name("S Williams", drop_initials=True) == "williams"


# --- build_crosswalk ------------------------------------------------------

_CROSSWALK_INDEX: list[tuple[int, str, str, str]] = [
    (600012, "Mikan", "George", "George Mikan"),
    (700001, "Smith", "John", "John Smith"),
    (700002, "Smith", "John", "John Smith"),
    (710001, "Brown", "James", "James Brown"),
    (710002, "Brown", "James", "James Brown"),
    (800001, "Williams", "John", "John Williams"),
]


def test_build_crosswalk_tiers() -> None:
    athletes = [
        (101, "George Mikan"),
        (102, "John Smith"),
        (103, "James Brown"),
        (104, "John S. Williams"),
        (105, "Zzyzx Nobody"),
    ]
    # Only one of the duplicated John Smith ids is in the overlap set, and
    # neither duplicated James Brown id is.
    result = build_crosswalk(athletes, _CROSSWALK_INDEX, overlap_ids={700002})
    assert result == {
        # Unique exact normalized-name match.
        101: (600012, "exact_single"),
        # Ambiguous duplicate resolved by overlap membership: labeled as
        # inferred (overlap-resolved), not as a proven unique match.
        102: (700002, "exact_overlap_resolved"),
        # Ambiguous duplicate with no overlap member: never guess.
        103: (None, "ambiguous_unresolved"),
        # Middle initial dropped to reach "John Williams".
        104: (800001, "name_variant_initial_dropped"),
        # No index name resembles this at all.
        105: (None, "unresolved"),
    }


# --- box_url --------------------------------------------------------------


def test_box_url() -> None:
    assert box_url("player", 1995) == (
        "player_box_1995.parquet",
        "https://github.com/sportsdataverse/sportsdataverse-data"
        "/releases/download/espn_nba_player_boxscores/player_box_1995.parquet",
    )
    assert box_url("team", 1996) == (
        "team_box_1996.parquet",
        "https://github.com/sportsdataverse/sportsdataverse-data"
        "/releases/download/espn_nba_team_boxscores/team_box_1996.parquet",
    )


# --- capture_historical_box -----------------------------------------------

_FIXED_NOW = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
_INDEX_URL = "https://example.test/nba_api_players_data.py"


def _capture_fixture() -> tuple[
    dict[str, bytes], dict[int, dict[str, tuple[str, int, int]]], tuple[str, int]
]:
    player_bytes = b"player-parquet-bytes"
    team_bytes = b"team-parquet-bytes!"
    index_bytes = b"players = []  # synthetic index bytes"
    _, player_url = box_url("player", 1995)
    _, team_url = box_url("team", 1995)
    payloads = {player_url: player_bytes, team_url: team_bytes, _INDEX_URL: index_bytes}
    pins = {
        1995: {
            "player": (_sha256(player_bytes), len(player_bytes), 111001),
            "team": (_sha256(team_bytes), len(team_bytes), 222002),
        }
    }
    index_pin = (_sha256(index_bytes), len(index_bytes))
    return payloads, pins, index_pin


def test_capture_historical_box_writes_verified_artifacts_and_manifest(tmp_path: Path) -> None:
    payloads, pins, index_pin = _capture_fixture()
    calls: list[str] = []

    def fake_fetch(url: str) -> bytes:
        calls.append(url)
        return payloads[url]

    dest = tmp_path / "raw" / "capture"
    manifest = capture_historical_box(
        dest,
        pins=pins,
        index_pin=index_pin,
        index_url=_INDEX_URL,
        fetch=fake_fetch,
        now=lambda: _FIXED_NOW,
    )

    player_name, player_url = box_url("player", 1995)
    team_name, team_url = box_url("team", 1995)
    assert calls == [player_url, team_url, _INDEX_URL]
    assert manifest["schema_version"] == 1
    assert manifest["issue"] == 492
    assert manifest["captured_at"] == _FIXED_NOW.isoformat()
    assert manifest["artifacts"] == [
        {
            "name": player_name,
            "url": player_url,
            "sha256": pins[1995]["player"][0],
            "size_bytes": len(payloads[player_url]),
            "release_asset_id": 111001,
            "retrieved_at": _FIXED_NOW.isoformat(),
        },
        {
            "name": team_name,
            "url": team_url,
            "sha256": pins[1995]["team"][0],
            "size_bytes": len(payloads[team_url]),
            "release_asset_id": 222002,
            "retrieved_at": _FIXED_NOW.isoformat(),
        },
        {
            "name": INDEX_NAME,
            "url": _INDEX_URL,
            "sha256": index_pin[0],
            "size_bytes": len(payloads[_INDEX_URL]),
            "release_asset_id": None,
            "retrieved_at": _FIXED_NOW.isoformat(),
        },
    ]
    assert (dest / player_name).read_bytes() == payloads[player_url]
    assert (dest / team_name).read_bytes() == payloads[team_url]
    assert (dest / INDEX_NAME).read_bytes() == payloads[_INDEX_URL]
    assert json.loads((dest / "manifest.json").read_text(encoding="utf-8")) == manifest


def test_capture_historical_box_sha_mismatch_raises(tmp_path: Path) -> None:
    payloads, pins, index_pin = _capture_fixture()
    _, player_url = box_url("player", 1995)
    # Same length as the pinned bytes, so only the SHA-256 check can catch it.
    tampered = b"X" + payloads[player_url][1:]
    assert len(tampered) == len(payloads[player_url])

    def fake_fetch(url: str) -> bytes:
        return tampered if url == player_url else payloads[url]

    dest = tmp_path / "capture"
    with pytest.raises(ValueError, match="pinned bytes mismatch for player_box_1995.parquet"):
        capture_historical_box(
            dest,
            pins=pins,
            index_pin=index_pin,
            index_url=_INDEX_URL,
            fetch=fake_fetch,
            now=lambda: _FIXED_NOW,
        )
    assert not (dest / "player_box_1995.parquet").exists()
    assert not (dest / "manifest.json").exists()


def test_capture_historical_box_refuses_non_empty_destination(tmp_path: Path) -> None:
    _, pins, index_pin = _capture_fixture()
    dest = tmp_path / "capture"
    dest.mkdir()
    (dest / "keep.txt").write_text("keep", encoding="utf-8")
    calls: list[str] = []

    def fake_fetch(url: str) -> bytes:
        calls.append(url)
        raise AssertionError("fetch must not be called for a non-empty destination")

    with pytest.raises(ValueError, match="destination is not empty"):
        capture_historical_box(
            dest,
            pins=pins,
            index_pin=index_pin,
            index_url=_INDEX_URL,
            fetch=fake_fetch,
            now=lambda: _FIXED_NOW,
        )
    assert calls == []
    assert (dest / "keep.txt").read_text(encoding="utf-8") == "keep"


# --- billmill_overlap_ids ---------------------------------------------------


def test_billmill_overlap_ids_reads_varchar_player_ids(tmp_path: Path) -> None:
    columns = [("player_id", "VARCHAR"), ("pts", "INTEGER")]
    first = tmp_path / "player_game_logs.parquet"
    second = tmp_path / "player_game_logs_2.parquet"
    _write_parquet(first, columns, [("600012", 10), ("700002", 20), ("600012", 12)])
    _write_parquet(second, columns, [("800001", 5), ("600012", 3)])
    assert billmill_overlap_ids([first, second]) == {600012, 700002, 800001}
    assert billmill_overlap_ids([first]) == {600012, 700002}


# --- canonicalize -----------------------------------------------------------

# Stats are in STAT_COLUMNS order:
# fgm, fga, 3pm, 3pa, ftm, fta, oreb, dreb, reb, ast, stl, blk, tov, pf, pts
_GEORGE_STATS = (10, 20, 2, 5, 3, 4, 2, 8, 10, 5, 1, 2, 3, 2, 25)
_JOHN_STATS = (8, 16, 1, 4, 2, 2, 1, 5, 6, 7, 2, 0, 2, 3, 19)
_MYSTERY_STATS = (1, 2, 0, 0, 0, 0, 0, 1, 1, 0, 0, 0, 0, 1, 2)
_DNP_STATS: tuple[Any, ...] = (None,) * len(STAT_COLUMNS)
# George + Mystery (played together for team 1 in game 2 only).
_TEAM1_GAME2_STATS = (11, 22, 2, 5, 3, 4, 2, 9, 11, 5, 1, 2, 3, 3, 27)


def _write_raw_box_fixture(raw_dir: Path) -> None:
    raw_dir.mkdir(parents=True, exist_ok=True)
    (raw_dir / INDEX_NAME).write_text(
        _index_text(
            [
                (600012, "Mikan", "George", "George Mikan"),
                (800001, "Williams", "John", "John Williams"),
            ]
        ),
        encoding="utf-8",
    )

    def player_row(
        game_id: int,
        season_type: int,
        game_date: date,
        athlete_id: int,
        name: str,
        team_id: int,
        team_abbr: str,
        opp_id: int,
        opp_abbr: str,
        home_away: str,
        starter: bool,
        did_not_play: bool,
        minutes: float | None,
        stats: tuple[Any, ...],
    ) -> tuple[Any, ...]:
        return (
            game_id,
            1995,
            season_type,
            game_date,
            athlete_id,
            name,
            team_id,
            team_abbr,
            opp_id,
            opp_abbr,
            home_away,
            starter,
            did_not_play,
            minutes,
            *stats,
            "0",
        )

    player_columns: list[tuple[str, str]] = [
        ("game_id", "BIGINT"),
        ("season", "INTEGER"),
        ("season_type", "INTEGER"),
        ("game_date", "DATE"),
        ("athlete_id", "BIGINT"),
        ("athlete_display_name", "VARCHAR"),
        ("team_id", "INTEGER"),
        ("team_abbreviation", "VARCHAR"),
        ("opponent_team_id", "INTEGER"),
        ("opponent_team_abbreviation", "VARCHAR"),
        ("home_away", "VARCHAR"),
        ("starter", "BOOLEAN"),
        ("did_not_play", "BOOLEAN"),
        ("minutes", "DOUBLE"),
        *[(column, "INTEGER") for column in STAT_COLUMNS],
        ("plus_minus", "VARCHAR"),
    ]
    regular_date = date(1994, 11, 4)
    playoffs_date = date(1995, 4, 27)
    player_rows = [
        # Game 1995001 (regular): team 1 home. Mystery is the DNP row.
        player_row(
            1995001,
            2,
            regular_date,
            101,
            "George Mikan",
            1,
            "AAA",
            2,
            "BBB",
            "home",
            True,
            False,
            36.0,
            _GEORGE_STATS,
        ),
        player_row(
            1995001,
            2,
            regular_date,
            102,
            "John S. Williams",
            2,
            "BBB",
            1,
            "AAA",
            "away",
            True,
            False,
            34.0,
            _JOHN_STATS,
        ),
        player_row(
            1995001,
            2,
            regular_date,
            103,
            "Mystery Player",
            1,
            "AAA",
            2,
            "BBB",
            "home",
            False,
            True,
            None,
            _DNP_STATS,
        ),
        # Game 1995002 (playoffs): team 2 home, everyone plays.
        player_row(
            1995002,
            3,
            playoffs_date,
            101,
            "George Mikan",
            1,
            "AAA",
            2,
            "BBB",
            "away",
            True,
            False,
            36.0,
            _GEORGE_STATS,
        ),
        player_row(
            1995002,
            3,
            playoffs_date,
            102,
            "John S. Williams",
            2,
            "BBB",
            1,
            "AAA",
            "home",
            True,
            False,
            34.0,
            _JOHN_STATS,
        ),
        player_row(
            1995002,
            3,
            playoffs_date,
            103,
            "Mystery Player",
            1,
            "AAA",
            2,
            "BBB",
            "away",
            False,
            False,
            12.0,
            _MYSTERY_STATS,
        ),
    ]
    _write_parquet(raw_dir / "player_box_1995.parquet", player_columns, player_rows)

    team_columns: list[tuple[str, str]] = [
        ("game_id", "BIGINT"),
        ("season", "INTEGER"),
        ("season_type", "INTEGER"),
        ("game_date", "DATE"),
        ("team_id", "INTEGER"),
        ("team_abbreviation", "VARCHAR"),
        ("opponent_team_id", "INTEGER"),
        ("opponent_team_abbreviation", "VARCHAR"),
        ("home_away", "VARCHAR"),
        *[(column, "INTEGER") for column in STAT_COLUMNS],
        ("team_score", "INTEGER"),
    ]

    def team_row(
        game_id: int,
        season_type: int,
        game_date: date,
        team_id: int,
        team_abbr: str,
        opp_id: int,
        opp_abbr: str,
        home_away: str,
        stats: tuple[Any, ...],
        team_score: int,
    ) -> tuple[Any, ...]:
        return (
            game_id,
            1995,
            season_type,
            game_date,
            team_id,
            team_abbr,
            opp_id,
            opp_abbr,
            home_away,
            *stats,
            team_score,
        )

    team_rows = [
        team_row(1995001, 2, regular_date, 1, "AAA", 2, "BBB", "home", _GEORGE_STATS, 25),
        team_row(1995001, 2, regular_date, 2, "BBB", 1, "AAA", "away", _JOHN_STATS, 19),
        team_row(1995002, 3, playoffs_date, 1, "AAA", 2, "BBB", "away", _TEAM1_GAME2_STATS, 27),
        team_row(1995002, 3, playoffs_date, 2, "BBB", 1, "AAA", "home", _JOHN_STATS, 19),
    ]
    _write_parquet(raw_dir / "team_box_1995.parquet", team_columns, team_rows)


def test_canonicalize_end_to_end(tmp_path: Path) -> None:
    raw_dir = tmp_path / "raw"
    out_dir = tmp_path / "out"
    _write_raw_box_fixture(raw_dir)

    report = canonicalize(
        raw_dir, out_dir, overlap_ids={600012, 800001}, allow_missing_manifest=True
    )

    assert json.loads((out_dir / "report.json").read_text(encoding="utf-8")) == report
    season = report["seasons"]["1994"]
    assert season["ending_year"] == 1995
    assert season["games_by_type"] == {"regular": 1, "playoffs": 1}
    assert season["rows"] == 6
    assert season["played_rows"] == 5
    assert season["teams"] == 2
    assert season["expected_regular_games_82_game_schedule"] == 82
    assert season["plus_minus_placeholder_all_zero"] is True
    # Player sums match the team totals exactly (DNP excluded). The module
    # reports a per-stat mismatch count, so "no mismatches" is all zeros
    # rather than an empty dict.
    assert season["team_total_mismatches"] == {
        canonical: 0 for canonical in CANONICAL_STATS.values()
    }
    assert season["defect_team_games"] == []
    assert report["crosswalk_athletes_total"] == 3
    assert report["crosswalk_distinct_athletes"] == 3
    assert report["crosswalk_athlete_seasons"] == 3
    assert report["crosswalk_athletes_by_status"] == {
        "exact_single": 1,
        "name_variant_initial_dropped": 1,
        "unresolved": 1,
    }

    with duckdb.connect() as con:
        rows = con.execute(
            """
            SELECT season_start_year, season_type, espn_game_id, athlete_id,
                   athlete_name, person_id, person_match_status, did_not_play,
                   minutes, fgm, fga, reb, pts, plus_minus, plus_minus_raw
            FROM read_parquet(?)
            ORDER BY espn_game_id, athlete_id
            """,
            [str(out_dir / "historical_box_player.parquet")],
        ).fetchall()
        crosswalk = con.execute(
            """
            SELECT athlete_id, athlete_name, person_id, match_status
            FROM read_parquet(?) ORDER BY athlete_id
            """,
            [str(out_dir / "player_crosswalk.parquet")],
        ).fetchall()

    assert rows == [
        # Regular-season game: exact, initial-variant, and DNP/unresolved.
        (
            1994,
            "regular",
            1995001,
            101,
            "George Mikan",
            600012,
            "exact_single",
            False,
            36.0,
            10,
            20,
            10,
            25,
            None,
            "0",
        ),
        (
            1994,
            "regular",
            1995001,
            102,
            "John S. Williams",
            800001,
            "name_variant_initial_dropped",
            False,
            34.0,
            8,
            16,
            6,
            19,
            None,
            "0",
        ),
        (
            1994,
            "regular",
            1995001,
            103,
            "Mystery Player",
            None,
            "unresolved",
            True,
            None,
            None,
            None,
            None,
            None,
            None,
            "0",
        ),
        # Playoff game: Mystery plays this time, still unresolved.
        (
            1994,
            "playoffs",
            1995002,
            101,
            "George Mikan",
            600012,
            "exact_single",
            False,
            36.0,
            10,
            20,
            10,
            25,
            None,
            "0",
        ),
        (
            1994,
            "playoffs",
            1995002,
            102,
            "John S. Williams",
            800001,
            "name_variant_initial_dropped",
            False,
            34.0,
            8,
            16,
            6,
            19,
            None,
            "0",
        ),
        (
            1994,
            "playoffs",
            1995002,
            103,
            "Mystery Player",
            None,
            "unresolved",
            False,
            12.0,
            1,
            2,
            1,
            2,
            None,
            "0",
        ),
    ]
    # Explicit placeholder invariant, beyond the exact row comparison above.
    assert all(row[13] is None and row[14] == "0" for row in rows)
    assert crosswalk == [
        (101, "George Mikan", 600012, "exact_single"),
        (102, "John S. Williams", 800001, "name_variant_initial_dropped"),
        (103, "Mystery Player", None, "unresolved"),
    ]
    # Strictly one crosswalk row per athlete_id (no athlete-season fan-out, #506).
    assert len(crosswalk) == len({row[0] for row in crosswalk})


def test_conflict_sets_quarantine_duplicate_person_claims() -> None:
    from bil.data.historical_box import _conflict_sets

    persons, athletes = _conflict_sets(
        [
            {101: (600012, "exact_single"), 102: (700001, "exact_single")},
            {106: (600012, "exact_single"), 102: (700002, "exact_overlap_resolved")},
        ]
    )
    assert persons == {600012}
    assert athletes == {102}


def test_build_crosswalk_conflicting_names() -> None:
    result = build_crosswalk(
        [(201, "George Mikan"), (201, "Georgie Mikan")], _CROSSWALK_INDEX, overlap_ids=set()
    )
    assert result == {201: (None, "conflicting_names")}


def _write_native_fixture(
    raw_dir: Path, *, season_type: str = "2", minutes: Any = "34:12", single_team: bool = False
) -> None:
    raw_dir.mkdir(parents=True, exist_ok=True)
    columns = [
        ("game_id", "VARCHAR"),
        ("season", "INTEGER"),
        ("season_type_id", "VARCHAR"),
        ("person_id", "BIGINT"),
        ("first_name", "VARCHAR"),
        ("family_name", "VARCHAR"),
        ("team_id", "BIGINT"),
        ("team_tricode", "VARCHAR"),
        ("side", "VARCHAR"),
        ("minutes", "VARCHAR"),
        ("field_goals_made", "INTEGER"),
        ("field_goals_attempted", "INTEGER"),
        ("three_pointers_made", "INTEGER"),
        ("three_pointers_attempted", "INTEGER"),
        ("free_throws_made", "INTEGER"),
        ("free_throws_attempted", "INTEGER"),
        ("rebounds_offensive", "INTEGER"),
        ("rebounds_defensive", "INTEGER"),
        ("rebounds_total", "INTEGER"),
        ("assists", "INTEGER"),
        ("steals", "INTEGER"),
        ("blocks", "INTEGER"),
        ("turnovers", "INTEGER"),
        ("fouls_personal", "INTEGER"),
        ("points", "INTEGER"),
        ("plus_minus_points", "DOUBLE"),
    ]
    stats = (10, 20, 0, 0, 5, 6, 3, 7, 10, 2, 1, 2, 3, 4, 25, 7.0)
    if minutes is None:
        george_dec = 0.0
    elif ":" in str(minutes):
        mm, ss = str(minutes).split(":")
        george_dec = int(mm) + int(ss) / 60.0
    else:
        george_dec = float(minutes)
    # Complete 2-team game so the fail-closed sanity checks pass: LAL totals 245 minutes
    # (George + balancer + 8 x 23), CHI totals 240 (10 x 24); target 245 keeps the sum
    # clear of floating-point noise at the [240, 390] bounds.
    balancer = 245.0 - george_dec - 8 * 23
    balancer_text = str(int(balancer)) if balancer == int(balancer) else f"{balancer:.4f}"
    rows = [
        (
            "0029400001",
            1994,
            season_type,
            600012,
            "George",
            "Mikan",
            1610612747,
            "LAL",
            "home",
            minutes,
            *stats,
        ),
        *[
            (
                "0029400001",
                1994,
                season_type,
                600101 + i,
                "Mate",
                f"Laker{i}",
                1610612747,
                "LAL",
                "home",
                balancer_text if i == 0 else "23",
                *stats,
            )
            for i in range(9)
        ],
        *(
            []
            if single_team
            else [
                (
                    "0029400001",
                    1994,
                    season_type,
                    600201 + i,
                    "Opp",
                    f"Bull{i}",
                    1610612741,
                    "CHI",
                    "away",
                    "24",
                    *stats,
                )
                for i in range(10)
            ]
        ),
    ]
    _write_parquet(raw_dir / "player_boxscores_1994.parquet", columns, rows)


def test_canonicalize_native_mmss_minutes_and_real_plus_minus(tmp_path: Path) -> None:
    from bil.data.historical_box import canonicalize_nba_native

    raw_dir, out_dir = tmp_path / "raw", tmp_path / "out"
    _write_native_fixture(raw_dir)
    report = canonicalize_nba_native(
        raw_dir, out_dir, overlap_ids={600012}, allow_missing_manifest=True
    )
    season = report["seasons"]["1993"]
    assert season["games_by_type"] == {"regular": 1}
    assert season["teams"] == 2
    assert season["rows"] == 20
    assert season["plus_minus_placeholder_all_zero"] is False
    assert season["athletes_in_overlap_set"] == 1
    with duckdb.connect() as con:
        row = con.execute(
            f"SELECT person_id, nba_game_id, minutes, plus_minus, fg3m, pts, "
            f"athlete_id, source_system, source_team_id "
            f"FROM read_parquet('{out_dir / 'historical_box_player.parquet'}') "
            f"WHERE person_id = 600012"
        ).fetchone()
    # MM:SS is decimal minutes (34 + 12/60), not seconds; native rows carry no ESPN
    # athlete id, and the NBA team id sits under source_team_id/source_system (#506).
    assert row == (600012, "0029400001", 34.2, 7.0, 0, 25, None, "nba_stats", 1610612747)


def test_canonicalize_native_rejects_unknown_season_type(tmp_path: Path) -> None:
    from bil.data.historical_box import canonicalize_nba_native

    raw_dir, out_dir = tmp_path / "raw", tmp_path / "out"
    _write_native_fixture(raw_dir, season_type="1")
    with pytest.raises(ValueError, match="unknown season_type_id"):
        canonicalize_nba_native(raw_dir, out_dir, overlap_ids=set(), allow_missing_manifest=True)
    assert not out_dir.exists()


def test_capture_failure_leaves_no_partial_destination(tmp_path: Path) -> None:
    def bad_fetch(url: str) -> bytes:
        return b"wrong-bytes"

    destination = tmp_path / "capture"
    with pytest.raises(ValueError, match="pinned bytes mismatch"):
        capture_historical_box(destination, fetch=bad_fetch)
    assert not destination.exists()
    assert not list(tmp_path.glob(".capture.staging-*"))


def test_canonicalize_refuses_non_empty_output_dir(tmp_path: Path) -> None:
    raw_dir = tmp_path / "raw"
    out_dir = tmp_path / "out"
    _write_raw_box_fixture(raw_dir)
    out_dir.mkdir()
    (out_dir / "keep.txt").write_text("keep", encoding="utf-8")
    with pytest.raises(ValueError, match="output directory is not empty"):
        canonicalize(raw_dir, out_dir, overlap_ids=set())
    assert (out_dir / "keep.txt").read_text(encoding="utf-8") == "keep"
    assert not (out_dir / "report.json").exists()


def test_minutes_expression_is_decimal_minutes_in_both_formats() -> None:
    from bil.data.historical_box import _minutes_expression

    with duckdb.connect() as con:
        out = []
        for value in ("34:12", "34", "0:00", None, "45:15"):
            con.execute("CREATE OR REPLACE TEMP TABLE probe (minutes VARCHAR)")
            con.execute("DELETE FROM probe")
            con.execute("INSERT INTO probe VALUES (?)", [value])
            out.append(con.execute(f"SELECT {_minutes_expression()} FROM probe").fetchone()[0])
    assert out == [34.2, 34.0, 0.0, None, 45.25]


def _manifest_dir(raw_dir: Path, *, artifacts: list[str], expected_names: list[str]) -> dict:
    raw_dir.mkdir(parents=True, exist_ok=True)
    expected = {}
    entries = []
    for name in expected_names:
        path = raw_dir / name
        data = f"bytes:{name}".encode()
        path.write_bytes(data)
        expected[name] = (_sha256(data), len(data))
    if artifacts is not None:
        for name in artifacts:
            sha, size = expected.get(name, (_sha256(b"x"), 1))
            entries.append({"name": name, "sha256": sha, "size_bytes": size})
        (raw_dir / "manifest.json").write_text(
            json.dumps({"schema_version": 1, "artifacts": entries}), encoding="utf-8"
        )
    return expected


def test_verify_manifest_fails_closed() -> None:
    from bil.data.historical_box import _verify_manifest

    with pytest.raises(ValueError, match="manifest.json missing"):
        _verify_manifest(Path("nonexistent-raw-for-test"), {"a.parquet": ("x", 1)})


def test_verify_manifest_exact_cover_and_refusals(tmp_path: Path) -> None:
    from bil.data.historical_box import _verify_manifest

    raw_dir = tmp_path / "raw"
    expected = _manifest_dir(
        raw_dir, artifacts=["a.parquet", "b.parquet"], expected_names=["a.parquet", "b.parquet"]
    )
    _verify_manifest(raw_dir, expected)  # exact cover passes

    (raw_dir / "manifest.json").write_text(
        json.dumps(
            {
                "artifacts": [
                    {
                        "name": "a.parquet",
                        "sha256": expected["a.parquet"][0],
                        "size_bytes": expected["a.parquet"][1],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="do not cover"):
        _verify_manifest(raw_dir, expected)

    _manifest_dir(raw_dir, artifacts=["a.parquet", "a.parquet"], expected_names=[])
    with pytest.raises(ValueError, match="duplicate"):
        _verify_manifest(raw_dir, expected)

    _manifest_dir(
        raw_dir, artifacts=["a.parquet", "b.parquet"], expected_names=["a.parquet", "b.parquet"]
    )
    (raw_dir / "c.parquet").write_bytes(b"unpinned")
    with pytest.raises(ValueError, match="unpinned parquet"):
        _verify_manifest(raw_dir, expected)
    (raw_dir / "c.parquet").unlink()

    (raw_dir / "a.parquet").write_bytes(b"tampered")
    with pytest.raises(ValueError, match="differs from manifest"):
        _verify_manifest(raw_dir, expected)


def test_canonicalize_native_refuses_missing_manifest_by_default(tmp_path: Path) -> None:
    from bil.data.historical_box import canonicalize_nba_native

    raw_dir, out_dir = tmp_path / "raw", tmp_path / "out"
    _write_native_fixture(raw_dir)
    with pytest.raises(ValueError, match="manifest.json missing"):
        canonicalize_nba_native(raw_dir, out_dir, overlap_ids=set())
    assert not out_dir.exists()


def test_canonicalize_native_sanity_rejects_single_team_game(tmp_path: Path) -> None:
    from bil.data.historical_box import canonicalize_nba_native

    raw_dir, out_dir = tmp_path / "raw", tmp_path / "out"
    _write_native_fixture(raw_dir, single_team=True)
    with pytest.raises(ValueError, match="exactly 2 teams"):
        canonicalize_nba_native(raw_dir, out_dir, overlap_ids=set(), allow_missing_manifest=True)
    assert not out_dir.exists()
    assert not list(tmp_path.glob(".*staging-*"))


def _copy_fixture_season(raw_dir: Path, *, rename_athlete: bool = False) -> None:
    """Duplicate the 1995-ending ESPN fixture as a second season (1996-ending)."""
    import shutil

    shutil.copyfile(raw_dir / "player_box_1995.parquet", raw_dir / "player_box_1996.parquet")
    shutil.copyfile(raw_dir / "team_box_1995.parquet", raw_dir / "team_box_1996.parquet")
    if rename_athlete:
        path = raw_dir / "player_box_1996.parquet"
        with duckdb.connect() as con:
            con.execute(f"CREATE TABLE t AS SELECT * FROM read_parquet('{path}')")
            con.execute("UPDATE t SET athlete_display_name = 'ZZZ Unknown' WHERE athlete_id = 101")
            con.execute(f"COPY t TO '{path}.tmp' (FORMAT PARQUET)")
        Path(f"{path}.tmp").replace(path)


def test_crosswalk_collapses_athlete_seasons_to_one_row_per_athlete(tmp_path: Path) -> None:
    raw_dir, out_dir = tmp_path / "raw", tmp_path / "out"
    _write_raw_box_fixture(raw_dir)
    _copy_fixture_season(raw_dir)
    report = canonicalize(
        raw_dir, out_dir, overlap_ids={600012, 800001}, allow_missing_manifest=True
    )
    # 3 athletes x 2 seasons collapse to 3 crosswalk rows; seasons counted separately.
    assert report["crosswalk_athlete_seasons"] == 6
    assert report["crosswalk_athletes_total"] == report["crosswalk_distinct_athletes"] == 3
    with duckdb.connect() as con:
        assert con.execute(
            f"SELECT count(*), count(DISTINCT athlete_id) "
            f"FROM read_parquet('{out_dir / 'player_crosswalk.parquet'}')"
        ).fetchone() == (3, 3)


def test_crosswalk_inconsistent_resolution_across_seasons_raises(tmp_path: Path) -> None:
    raw_dir, out_dir = tmp_path / "raw", tmp_path / "out"
    _write_raw_box_fixture(raw_dir)
    _copy_fixture_season(raw_dir, rename_athlete=True)
    with pytest.raises(ValueError, match="resolves inconsistently"):
        canonicalize(raw_dir, out_dir, overlap_ids={600012, 800001}, allow_missing_manifest=True)
    assert not out_dir.exists()


def test_canonicalize_native_sanity_rejects_minutes_out_of_range(tmp_path: Path) -> None:
    from bil.data.historical_box import canonicalize_nba_native

    raw_dir, out_dir = tmp_path / "raw", tmp_path / "out"
    _write_native_fixture(raw_dir)
    path = raw_dir / "player_boxscores_1994.parquet"
    with duckdb.connect() as con:
        con.execute(f"CREATE TABLE t AS SELECT * FROM read_parquet('{path}')")
        con.execute("UPDATE t SET minutes = '60' WHERE team_tricode = 'CHI'")
        con.execute(f"COPY t TO '{path}.tmp' (FORMAT PARQUET)")
    Path(f"{path}.tmp").replace(path)
    with pytest.raises(ValueError, match=r"outside \[240, 390\]"):
        canonicalize_nba_native(raw_dir, out_dir, overlap_ids=set(), allow_missing_manifest=True)
    assert not out_dir.exists()


def test_canonical_outputs_have_identical_schema_and_union(tmp_path: Path) -> None:
    from bil.data.historical_box import canonicalize_nba_native

    espn_raw, espn_out = tmp_path / "espn-raw", tmp_path / "espn-out"
    _write_raw_box_fixture(espn_raw)
    canonicalize(espn_raw, espn_out, overlap_ids={600012, 800001}, allow_missing_manifest=True)

    native_raw, native_out = tmp_path / "native-raw", tmp_path / "native-out"
    _write_native_fixture(native_raw)
    canonicalize_nba_native(native_raw, native_out, overlap_ids=set(), allow_missing_manifest=True)

    espn_path = str(espn_out / "historical_box_player.parquet")
    native_path = str(native_out / "historical_box_player.parquet")
    with duckdb.connect() as con:

        def schema(path: str) -> list[tuple[str, str]]:
            return [
                (str(r[0]), str(r[1]))
                for r in con.execute(f"DESCRIBE SELECT * FROM read_parquet('{path}')").fetchall()
            ]

        assert schema(espn_path) == schema(native_path)
        total = con.execute(
            f"SELECT count(*) FROM read_parquet('{espn_path}') "
            f"UNION ALL SELECT count(*) FROM read_parquet('{native_path}')"
        ).fetchall()
        union_count = con.execute(
            f"SELECT count(*) FROM (SELECT * FROM read_parquet('{espn_path}') "
            f"UNION ALL SELECT * FROM read_parquet('{native_path}'))"
        ).fetchone()
    assert total == [(6,), (20,)]
    assert union_count == (26,)
