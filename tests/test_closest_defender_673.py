"""Offline tests for the #673 closest-defender tables (synthetic fixtures, no network)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import duckdb
import pytest

from bil.data import closest_defender_673 as cd

CSV_HEADER = (
    "PLAYER_ID,PLAYER,TEAM,AGE,GP,G,FREQ%,FGM,FGA,FG%,EFG%,2FG FREQ%,2FGM,2FGA,2FG%,"
    "3FG FREQ%,3PM,3PA,3P%\n"
)
JSON_HEADERS = [
    "PLAYER_ID",
    "PLAYER_NAME",
    "PLAYER_LAST_TEAM_ID",
    "PLAYER_LAST_TEAM_ABBREVIATION",
    "AGE",
    "GP",
    "G",
    "FGA_FREQUENCY",
    "FGM",
    "FGA",
    "FG_PCT",
    "EFG_PCT",
    "FG2A_FREQUENCY",
    "FG2M",
    "FG2A",
    "FG2_PCT",
    "FG3A_FREQUENCY",
    "FG3M",
    "FG3A",
    "FG3_PCT",
]


def _csv(players: dict[int, tuple[int, int, int, int]]) -> bytes:
    """players: id -> (fg2m, fg2a, fg3m, fg3a)."""
    lines = [CSV_HEADER]
    for pid, (m2, a2, m3, a3) in players.items():
        fgm, fga = m2 + m3, a2 + a3
        lines.append(
            f"{pid},P{pid},AAA,25.0,10,10.0,25.0,{fgm},{fga}.0,50.0,50.0,10.0,{m2},{a2},1.0,"
            f"10.0,{m3},{a3},1.0\n"
        )
    return "".join(lines).encode()


def _json(
    season_end: int, season_type: str, players: dict[int, tuple[int, int, int, int]]
) -> bytes:
    rows = []
    for pid, (m2, a2, m3, a3) in players.items():
        rows.append(
            [pid, f"P{pid}", 1, "AAA", 25.0, 10, 10, 1.0, m2 + m3, a2 + a3, 0.5, 0.5, 0.5, m2]
            + [a2, 0.5, 0.5, m3, a3, 0.3]
        )
    return json.dumps(
        {
            "resource": "leaguedashplayerptshot",
            "parameters": {
                "Season": cd.season_string(season_end),
                "SeasonType": cd.SEASON_TYPES[season_type],
                "PerMode": "Totals",
                "LeagueID": "00",
                "CloseDefDistRange": None,
            },
            "resultSets": [{"name": "LeagueDashPTShots", "headers": JSON_HEADERS, "rowSet": rows}],
        }
    ).encode()


# Each player's bands split his overall shots exactly.
OVERALL = {1: (8, 20, 4, 12), 2: (4, 8, 0, 4)}
BAND_SPLITS = {
    "very_tight": {1: (4, 8, 0, 0), 2: (2, 4, 0, 0)},
    "tight": {1: (2, 6, 1, 4), 2: (1, 2, 0, 1)},
    "open": {1: (1, 4, 2, 4), 2: (1, 2, 0, 2)},
    "wide_open": {1: (1, 2, 1, 4), 2: (0, 0, 0, 1)},
}


def _files(season_end: int = 2025) -> dict[cd.PinKey, bytes]:
    files: dict[cd.PinKey, bytes] = {}
    for season_type in cd.SEASON_TYPES:
        for band, players in BAND_SPLITS.items():
            files[("gabriel", season_end, season_type, band)] = _csv(players)
        files[("sdv", season_end, season_type, "overall")] = _json(season_end, season_type, OVERALL)
    return files


def _pins(files: dict[cd.PinKey, bytes]) -> dict[cd.PinKey, tuple[int, str]]:
    return {k: (len(v), hashlib.sha256(v).hexdigest()) for k, v in files.items()}


def _capture(tmp_path: Path, files: dict[cd.PinKey, bytes]) -> Path:
    by_url = {cd.raw_url(k): v for k, v in files.items()}
    out = tmp_path / "capture"
    pins = _pins(files)
    with pytest.raises(cd.ClosestDefenderError, match="no pin"):
        cd.capture(out, pins=pins, fetch=by_url.__getitem__)  # full scope is required
    cd.capture(out, pins=pins, fetch=by_url.__getitem__, expected=pins)
    return out


def test_pin_table_covers_every_expected_file() -> None:
    assert set(cd.PINS) == set(cd.expected_keys())
    assert len(cd.PINS) == 130
    assert all(cd.raw_url(k).startswith("https://raw.githubusercontent.com/") for k in cd.PINS)


def test_capture_rejects_bytes_that_do_not_match_the_pin(tmp_path: Path) -> None:
    files = _files()
    pins = _pins(files)
    key = ("gabriel", 2025, "regular-season", "open")
    pins[key] = (len(files[key]), "0" * 64)
    urls = {cd.raw_url(k): v for k, v in files.items()}
    with pytest.raises(cd.ClosestDefenderError, match="does not match its pin"):
        cd.capture(tmp_path / "c", pins=pins, fetch=urls.__getitem__, expected=pins)
    assert not (tmp_path / "c").exists()


def test_fetch_refuses_non_github_urls() -> None:
    with pytest.raises(cd.ClosestDefenderError, match="not a GitHub URL"):
        cd._fetch("https://stats.nba.com/stats/leaguedashplayerptshot")


def test_parse_band_csv_maps_columns_and_labels() -> None:
    rows = cd.parse_band_csv(_csv({7: (3, 5, 1, 4)}), 2025, "playoffs", "very_tight", "x")
    assert rows == [
        {
            "season_end": 2025,
            "season_type": "playoffs",
            "dimension": "close_def",
            "range_value": "0-2 Feet - Very Tight",
            "player_id": 7,
            "team_abbreviation": "AAA",
            "gp": 10,
            "g": 10,
            "fgm": 4,
            "fga": 9,
            "fg2m": 3,
            "fg2a": 5,
            "fg3m": 1,
            "fg3a": 4,
            "source": "gabriel",
            "source_sha256": "x",
        }
    ]


@pytest.mark.parametrize(
    ("raw", "match"),
    [
        (CSV_HEADER + "1,A,AAA,25,10,10,1,2,3,1,1,1,1,2,1,1,1,2,1\n", "2PT \\+ 3PT"),
        (CSV_HEADER + "1,A,AAA,25,10,10,1,5,4,1,1,1,3,2,1,1,2,2,1\n", "makes exceed"),
        (CSV_HEADER + "1,A,AAA,25,10,10,1,-1,4,1,1,1,0,2,1,1,0,2,1\n", "non-negative"),
        (CSV_HEADER + "1,A,AAA,25,10,10,1,1.5,4,1,1,1,0,2,1,1,0,2,1\n", "whole count"),
        (CSV_HEADER + "0,A,AAA,25,10,10,1,1,4,1,1,1,1,2,1,1,0,2,1\n", "non-positive"),
        (
            CSV_HEADER
            + "1,A,AAA,25,10,10,1,1,4,1,1,1,1,2,1,1,0,2,1\n"
            + "1,A,AAA,25,10,10,1,1,4,1,1,1,1,2,1,1,0,2,1\n",
            "duplicate",
        ),
        (CSV_HEADER, "no rows"),
        ("PLAYER_ID,FGA\n1,2\n", "missing columns"),
    ],
)
def test_parse_band_csv_rejects_bad_rows(raw: str, match: str) -> None:
    with pytest.raises(cd.ClosestDefenderError, match=match):
        cd.parse_band_csv(raw.encode(), 2025, "regular-season", "open", "x")


def test_parse_overall_json_checks_parameters() -> None:
    good = _json(2025, "regular-season", OVERALL)
    assert len(cd.parse_overall_json(good, 2025, "regular-season", "x")) == 2
    with pytest.raises(cd.ClosestDefenderError, match="Season"):
        cd.parse_overall_json(good, 2024, "regular-season", "x")
    with pytest.raises(cd.ClosestDefenderError, match="SeasonType"):
        cd.parse_overall_json(good, 2025, "playoffs", "x")
    for name, value in (("CloseDefDistRange", "0-2 Feet - Very Tight"), ("LastNGames", 10)):
        filtered = json.loads(good)
        filtered["parameters"][name] = value
        with pytest.raises(cd.ClosestDefenderError, match="filtered payload"):
            cd.parse_overall_json(json.dumps(filtered).encode(), 2025, "regular-season", "x")


def test_player_partition_check_raises_on_excess_and_orphans() -> None:
    base = {"season_end": 2025, "season_type": "regular-season", "player_id": 1}
    overall = {**base, "dimension": "overall", "fga": 100}
    ok = [overall, {**base, "dimension": "close_def", "fga": 103}]
    assert cd.player_partition_check(ok) == {
        "2025:regular-season": {"players": 1, "short_of_overall": 0}
    }
    short = [overall, {**base, "dimension": "close_def", "fga": 90}]
    assert cd.player_partition_check(short)["2025:regular-season"]["short_of_overall"] == 1
    with pytest.raises(cd.ClosestDefenderError, match="bands sum to 104"):
        cd.player_partition_check([overall, {**base, "dimension": "close_def", "fga": 104}])
    with pytest.raises(cd.ClosestDefenderError, match="no overall row"):
        cd.player_partition_check([{**base, "dimension": "close_def", "fga": 1}])


def _appearances(tmp_path: Path, players: tuple[int, ...]) -> Path:
    path = tmp_path / "app.parquet"
    values = ", ".join(
        f"(2025::smallint, {p}::bigint, 1500.0, true, '{kind}')"
        for p in players
        for kind in ("regular", "playoffs")
    )
    duckdb.connect().execute(
        f"copy (select * from (values {values}) "
        f"t(season_end, player_id, minutes, canonical_played, season_type)) to '{path}'"
    )
    return path


def test_build_end_to_end_is_deterministic(tmp_path: Path) -> None:
    files = _files()
    capture_dir = _capture(tmp_path, files)
    pins = _pins(files)
    appearances = _appearances(tmp_path, (1, 2))
    record = cd.build(tmp_path / "v1", capture_dir=capture_dir, appearances=appearances, pins=pins)
    again = cd.build(tmp_path / "v2", capture_dir=capture_dir, appearances=appearances, pins=pins)
    assert record["files"] == again["files"]
    assert record["rows"] == 2 * (4 * 2 + 2)
    assert record["join"]["matched"] == record["join"]["players"] == 2
    ratio = record["league_partition"]["2025:regular-season:close_def"]["fga_ratio_to_overall"]
    assert ratio == pytest.approx(1.0)
    table = tmp_path / "v1" / "closest_defender_player_season.parquet"
    assert table.stat().st_mode & 0o777 == 0o444
    count = duckdb.connect().execute(
        "select count(*) from read_parquet(?) where dimension = 'close_def'", [str(table)]
    )
    assert count.fetchone() == (16,)
    with pytest.raises(cd.ClosestDefenderError, match="already exists"):
        cd.build(tmp_path / "v1", capture_dir=capture_dir, appearances=appearances, pins=pins)


def test_build_refuses_an_appearance_table_without_the_season(tmp_path: Path) -> None:
    files = _files()
    capture_dir = _capture(tmp_path, files)
    path = tmp_path / "old.parquet"
    duckdb.connect().execute(
        "copy (select * from (values (2024::smallint, 1::bigint, 1500.0, true, 'regular'))"
        f" t(season_end, player_id, minutes, canonical_played, season_type)) to '{path}'"
    )
    with pytest.raises(cd.ClosestDefenderError, match="no canonical games for"):
        cd.build(tmp_path / "out", capture_dir=capture_dir, appearances=path, pins=_pins(files))


def test_build_refuses_players_without_a_canonical_appearance(tmp_path: Path) -> None:
    files = _files()
    capture_dir = _capture(tmp_path, files)
    with pytest.raises(cd.ClosestDefenderError, match="no canonical appearance"):
        cd.build(
            tmp_path / "out",
            capture_dir=capture_dir,
            appearances=_appearances(tmp_path, (1,)),
            pins=_pins(files),
        )
    assert not (tmp_path / "out").exists()


def test_build_detects_a_tampered_capture(tmp_path: Path) -> None:
    files = _files()
    capture_dir = _capture(tmp_path, files)
    path = capture_dir / "files" / "gabriel" / cd.source_path(("gabriel", 2025, "playoffs", "open"))
    path.chmod(0o644)
    path.write_bytes(path.read_bytes() + b"\n")
    with pytest.raises(cd.ClosestDefenderError, match="does not match its pin"):
        cd.build(
            tmp_path / "out",
            capture_dir=capture_dir,
            appearances=_appearances(tmp_path, (1, 2)),
            pins=_pins(files),
        )
