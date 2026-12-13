"""Issue #492 Era-1 LeagueGameLog canonicalizer + 1993-96 hardening fixtures (offline)."""

from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path
from typing import Any

import duckdb
import pytest

from bil.data.historical_box_era1 import (
    CHARLOTTE_DECISION_NOTE,
    CROSSWALK_CORE_STATS,
    FIRST_RECORDED,
    apply_game_crosswalk_backfill,
    build_game_crosswalk,
    build_hardening_artifacts,
    build_team_season_dim_rows,
    canonicalize_league_game_log,
    canonicalize_payload_file,
    validate_team_count_sanity,
)

HEADERS = [
    "SEASON_YEAR",
    "PLAYER_ID",
    "PLAYER_NAME",
    "TEAM_ID",
    "TEAM_NAME",
    "GAME_ID",
    "GAME_DATE",
    "MATCHUP",
    "WL",
    "MIN",
    "FGM",
    "FGA",
    "FG_PCT",
    "FG3M",
    "FG3A",
    "FG3_PCT",
    "FTM",
    "FTA",
    "FT_PCT",
    "OREB",
    "DREB",
    "REB",
    "AST",
    "TOV",
    "STL",
    "BLK",
    "PF",
    "PTS",
    "PLUS_MINUS",
    "GS",
]


def base_row(**overrides: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "SEASON_YEAR": "1993-94",
        "PLAYER_ID": 600012,
        "PLAYER_NAME": "Test Player",
        "TEAM_ID": 1610612747,
        "TEAM_NAME": "Los Angeles Lakers",
        "GAME_ID": "0029300001",
        "GAME_DATE": "1993-11-05T00:00:00",
        "MATCHUP": "LAL vs. BOS",
        "WL": "W",
        "MIN": 34.5,
        "FGM": 8,
        "FGA": 18,
        "FG_PCT": 0.444,
        "FG3M": 2,
        "FG3A": 5,
        "FG3_PCT": 0.4,
        "FTM": 4,
        "FTA": 5,
        "FT_PCT": 0.8,
        "OREB": 3,
        "DREB": 7,
        "REB": 10,
        "AST": 6,
        "TOV": 3,
        "STL": 2,
        "BLK": 1,
        "PF": 4,
        "PTS": 24,
        "PLUS_MINUS": 7,
        "GS": 1,
    }
    row.update(overrides)
    return row


def payload(rows: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "resultSets": [
            {
                "name": "LeagueGameLog",
                "headers": HEADERS,
                "rowSet": [[row.get(h) for h in HEADERS] for row in rows],
            }
        ]
    }


def one(season: int, grain: str = "P", **overrides: Any) -> dict[str, Any]:
    overrides.setdefault("SEASON_YEAR", f"{season}-{(season + 1) % 100:02d}")
    last_two = f"{season % 100:02d}"
    overrides.setdefault("GAME_ID", f"002{last_two}00001")
    rows = canonicalize_league_game_log(
        payload([base_row(**overrides)]),
        grain=grain,
        season_start_year=season,
        season_type="Regular Season",
    )
    assert len(rows) == 1
    return rows[0]


@pytest.mark.parametrize(
    ("season", "null_fields", "kept_fields"),
    [
        (
            1946,
            ["minutes", "reb", "oreb", "dreb", "stl", "blk", "tov", "fg3m", "fg3a"],
            ["pts", "ast", "fgm"],
        ),
        (1950, ["minutes", "oreb", "dreb", "stl", "blk", "tov", "fg3m"], ["reb", "pts"]),
        (1951, ["oreb", "dreb", "stl", "tov", "fg3m"], ["minutes", "reb"]),
        (1972, ["oreb", "dreb", "stl", "blk", "tov", "fg3m"], ["reb", "minutes"]),
        (1973, ["tov", "fg3m", "fg3a"], ["stl", "blk", "oreb", "dreb", "reb"]),
        (1977, ["fg3m", "fg3a"], ["tov", "stl"]),
        (1979, [], ["fg3m", "fg3a", "tov"]),
        (1993, [], ["fg3m", "tov", "stl"]),
    ],
)
def test_era_null_map_subera_boundaries(
    season: int, null_fields: list[str], kept_fields: list[str]
):
    row = one(season)
    for field in null_fields:
        assert row[field] is None, (season, field)
        assert field in row["missing_fields"]
    for field in kept_fields:
        assert row[field] is not None, (season, field)


def test_pre1951_per_game_path_and_total_reb_path():
    early = one(1946)
    assert early["minutes_state"] == "missing_not_recorded"
    assert early["feature_rate_basis"] == "per_game_count"
    assert early["fg2_pct"] == pytest.approx(8 / 18)  # whole FG line pre-3PT
    mid = one(1950)
    assert mid["reb"] == 10 and mid["oreb"] is None and mid["dreb"] is None
    assert mid["reb_state"] == "total_only"
    modern51 = one(1951)
    assert modern51["feature_rate_basis"] == "recorded_minutes"
    split = one(1973)
    assert split["reb_state"] == "split_recorded"
    three = one(1979)
    assert three["fg3_pct"] == pytest.approx(2 / 5)
    assert three["fg2_pct"] == pytest.approx(6 / 13)  # (8-2)/(18-5)


def test_team_tov_recorded_from_1973_player_not_until_1977():
    team73 = one(1973, grain="T")
    assert team73["tov"] == 3 and team73["person_id"] is None
    player73 = one(1973, grain="P")
    assert player73["tov"] is None
    player77 = one(1977, grain="P")
    assert player77["tov"] == 3


def test_plus_minus_always_null_era1_raw_retained():
    for season in (1946, 1973, 1993):
        row = one(season, PLUS_MINUS=9)
        assert row["plus_minus"] is None
        assert row["plus_minus_raw"] == 9
        assert row["plus_minus_state"] == "era1_unavailable_null"
    zeroed = one(1993, PLUS_MINUS=0)
    assert zeroed["plus_minus"] is None and zeroed["plus_minus_raw"] == 0


def test_identity_gates_fail_closed():
    with pytest.raises(ValueError, match="PLAYER_ID"):
        one(1993, PLAYER_ID=None)
    with pytest.raises(ValueError, match="PLAYER_ID"):
        one(1993, PLAYER_ID=0)
    with pytest.raises(ValueError, match="TEAM_ID"):
        one(1993, TEAM_ID=None)
    with pytest.raises(ValueError, match="game_id gate"):
        one(1993, GAME_ID="0029400001")  # season digits say 1994-95
    with pytest.raises(ValueError, match="game_id gate"):
        one(1993, GAME_ID="0049300001")  # playoff prefix on a regular-season row
    with pytest.raises(ValueError, match="game_id gate"):
        one(1993, GAME_ID="not-an-id")
    with pytest.raises(ValueError, match="era1 canonicalizer scope"):
        one(1996)
    with pytest.raises(ValueError, match="SEASON_YEAR gate"):
        one(1993, SEASON_YEAR="1994-95")


def test_team_season_dim_mapping_gate_and_franchise():
    dim = {(1993, 1610612747): 1610612747}
    ok = canonicalize_league_game_log(
        payload([base_row()]),
        grain="P",
        season_start_year=1993,
        season_type="Regular Season",
        team_season_dim=dim,
    )
    assert ok[0]["franchise_team_id"] == 1610612747
    assert ok[0]["team_mapping_state"] == "mapped"
    with pytest.raises(ValueError, match="team-season dim has no mapping"):
        canonicalize_league_game_log(
            payload([base_row(TEAM_ID=1610612738)]),
            grain="P",
            season_start_year=1993,
            season_type="Regular Season",
            team_season_dim=dim,
        )


def test_team_count_sanity_era_parameterized():
    rows = [{"team_id": 1}, {"team_id": 2}]
    report = validate_team_count_sanity(rows, season_start_year=1946)
    assert report == {
        "season_start_year": 1946,
        "n_teams": 2,
        "max_expected_teams": 29,
        "ok": True,
    }
    with pytest.raises(ValueError, match="team-count gate"):
        validate_team_count_sanity(
            [{"team_id": 1}, {"team_id": 43}],
            season_start_year=1993,
            team_season_dim={(1993, 1): 1},
        )


def test_capture_script_era_constants_in_sync():
    spec = importlib.util.spec_from_file_location(
        "capture_era1_sync", Path(__file__).parents[1] / "scripts" / "capture_era1_nba_stats.py"
    )
    assert spec is not None and spec.loader is not None
    cap = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cap)
    expected = {
        "REB": FIRST_RECORDED["reb"],
        "MIN": FIRST_RECORDED["minutes"],
        "GS": FIRST_RECORDED["games_started"],
        "OREB": FIRST_RECORDED["oreb"],
        "DREB": FIRST_RECORDED["dreb"],
        "STL": FIRST_RECORDED["stl"],
        "BLK": FIRST_RECORDED["blk"],
        "FG3M": FIRST_RECORDED["fg3m"],
        "FG3A": FIRST_RECORDED["fg3a"],
        "FG3_PCT": FIRST_RECORDED["fg3a"],
    }
    assert cap.ERA_NULL_FROM == expected
    assert cap.PLAYER_TOV_FROM == FIRST_RECORDED["tov_player"]
    assert cap.TEAM_TOV_FROM == FIRST_RECORDED["tov_team"]


def test_canonicalize_payload_file(tmp_path: Path):
    path = tmp_path / "leaguegamelog_P_1993-94_Regular_Season.json"
    path.write_text(json.dumps(payload([base_row()])), encoding="utf-8")
    rows = canonicalize_payload_file(path, grain="P", season_start_year=1993)
    assert rows[0]["person_id"] == 600012
    assert rows[0]["game_date"] == "1993-11-05"
    assert rows[0]["team_abbr"] == "LAL" and rows[0]["opp_abbr"] == "BOS"
    assert rows[0]["home_away"] == "home" and rows[0]["is_win"] is True


def _line(pts: int, **overrides: int) -> dict[str, int]:
    line = {name: 0 for name in CROSSWALK_CORE_STATS}
    line["pts"] = pts
    line.update(overrides)
    return line


def _stat_cols() -> str:
    return ", ".join(f"{c} BIGINT" for c in CROSSWALK_CORE_STATS)


def _write_parquet(path: Path, table_def: str, rows: list[tuple[Any, ...]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    placeholders = ", ".join("?" for _ in rows[0])
    with duckdb.connect() as con:
        con.execute(f"CREATE TABLE t ({table_def})")
        con.executemany(f"INSERT INTO t VALUES ({placeholders})", rows)
        con.execute(f"COPY t TO '{path}' (FORMAT PARQUET)")


def _hardening_fixtures(tmp_path: Path) -> tuple[Path, Path]:
    native_cols = (
        "season_start_year BIGINT, season_type VARCHAR, nba_game_id VARCHAR, "
        "source_team_id BIGINT, team_abbr VARCHAR, home_away VARCHAR, person_id BIGINT, "
        f"did_not_play BOOLEAN, minutes DOUBLE, {_stat_cols()}"
    )
    espn_cols = (
        "season_start_year BIGINT, season_type VARCHAR, espn_game_id BIGINT, "
        "source_team_id BIGINT, team_abbr VARCHAR, game_date DATE, "
        "source_opp_team_id BIGINT, opp_team_abbr VARCHAR, home_away VARCHAR, "
        "person_id BIGINT, did_not_play BOOLEAN, " + _stat_cols()
    )
    lal, bos, chh = 1610612747, 1610612738, 1610612766

    def nat(
        game: str, team: int, abbr: str, home: str, pid: int, line: dict[str, int]
    ) -> tuple[Any, ...]:
        return (1993, "regular", game, team, abbr, home, pid, False, 30.0) + tuple(
            line[c] for c in CROSSWALK_CORE_STATS
        )

    def esp(
        game: int,
        team: int,
        abbr: str,
        date_: str,
        opp_id: int,
        opp: str,
        home: str,
        pid: int,
        line: dict[str, int],
    ) -> tuple[Any, ...]:
        return (1993, "regular", game, team, abbr, date_, opp_id, opp, home, pid, False) + tuple(
            line[c] for c in CROSSWALK_CORE_STATS
        )

    line_a1, line_a2 = _line(20, fgm=8, fga=15), _line(12, fgm=5, fga=9)
    line_b1, line_b2 = _line(18, fgm=7, fga=14), _line(9, fgm=4, fga=8)
    line_u1, line_u2 = _line(30, fgm=12, fga=20), _line(4, fgm=2, fga=6)  # unmatched native lines
    line_c1, line_c2 = _line(15, fgm=6, fga=11), _line(11, fgm=4, fga=10)  # ambiguous lines
    line_e1 = _line(21, fgm=9, fga=16)
    line_e2 = _line(13, fgm=5, fga=12)
    line_e3 = _line(7, fgm=3, fga=7)

    native_rows = [
        # Game A: exact match available on both teams.
        nat("0029300001", lal, "LAL", "home", 101, line_a1),
        nat("0029300001", lal, "LAL", "home", 102, line_a2),
        nat("0029300001", bos, "BOS", "away", 201, line_b1),
        nat("0029300001", bos, "BOS", "away", 202, line_b2),
        # Game B: native-only (unmatched, must be flagged, never guessed).
        nat("0029300002", lal, "LAL", "home", 101, line_u1),
        nat("0029300002", bos, "BOS", "away", 201, line_u2),
        # Game C: same lines in two ESPN games -> ambiguous tie.
        nat("0029300003", lal, "LAL", "home", 103, line_c1),
        nat("0029300003", bos, "BOS", "away", 203, line_c2),
        # Charlotte dim presence only.
        nat("0029300004", chh, "CHH", "home", 301, line_a1),
        # Game E: only 1 of 3 native lines matches an ESPN game -> below threshold.
        nat("0029300005", lal, "LAL", "home", 101, line_e1),
        nat("0029300005", lal, "LAL", "home", 102, line_e2),
        nat("0029300005", lal, "LAL", "home", 105, line_e3),
    ]
    espn_rows = [
        esp(555001, 14, "LAL", "1993-11-05", 3, "BOS", "home", 101, line_a1),
        esp(555001, 14, "LAL", "1993-11-05", 3, "BOS", "home", 102, line_a2),
        esp(555001, 3, "BOS", "1993-11-05", 14, "LAL", "away", 201, line_b1),
        esp(555001, 3, "BOS", "1993-11-05", 14, "LAL", "away", 202, line_b2),
        esp(555003, 14, "LAL", "1993-11-07", 3, "BOS", "home", 103, line_c1),
        esp(555003, 3, "BOS", "1993-11-07", 14, "LAL", "away", 203, line_c2),
        esp(555004, 14, "LAL", "1993-11-08", 3, "BOS", "home", 103, line_c1),
        esp(555004, 3, "BOS", "1993-11-08", 14, "LAL", "away", 203, line_c2),
        esp(555005, 14, "LAL", "1993-11-09", 3, "BOS", "home", 101, line_e1),
    ]
    native_path, espn_path = tmp_path / "native.parquet", tmp_path / "espn.parquet"
    _write_parquet(native_path, native_cols, native_rows)
    _write_parquet(espn_path, espn_cols, espn_rows)
    return native_path, espn_path


def test_team_season_dim_charlotte_decision(tmp_path: Path):
    native_path, _espn_path = _hardening_fixtures(tmp_path)
    dim = build_team_season_dim_rows(native_path)
    chh = [r for r in dim if r["team_abbr"] == "CHH"]
    assert len(chh) == 1
    assert chh[0]["source_team_id"] == 1610612766
    assert chh[0]["franchise_team_id"] == 1610612766
    assert chh[0]["charlotte_decision"] == CHARLOTTE_DECISION_NOTE
    assert "1610612740" in CHARLOTTE_DECISION_NOTE


def test_game_crosswalk_exact_unmatched_ambiguous_and_backfill(tmp_path: Path):
    native_path, espn_path = _hardening_fixtures(tmp_path)
    before = {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in (native_path, espn_path)}
    rows, report = build_game_crosswalk(native_path, espn_path)
    by_key = {(r["nba_game_id"], r["native_source_team_id"]): r for r in rows}
    lal_a = by_key[("0029300001", 1610612747)]
    assert lal_a["match_status"] == "exact_player_stat_match"
    assert lal_a["espn_game_id"] == 555001
    assert lal_a["espn_game_date"] == "1993-11-05"
    assert lal_a["espn_opp_team_abbr"] == "BOS"
    assert lal_a["matched_players"] == 2
    assert by_key[("0029300002", 1610612747)]["match_status"] == "unmatched_no_candidate"
    assert by_key[("0029300002", 1610612747)]["espn_game_id"] is None
    assert by_key[("0029300003", 1610612747)]["match_status"] == "unmatched_ambiguous"
    below = by_key[("0029300005", 1610612747)]
    assert below["match_status"] == "unmatched_below_threshold"
    assert below["espn_game_id"] is None and below["matched_players"] == 1
    block = report["by_season_type"][0]
    assert block["native_team_games"] == 8
    assert block["matched_team_games"] == 2
    assert block["unmatched_no_candidate"] == 3
    assert block["unmatched_ambiguous"] == 2
    assert block["unmatched_below_threshold"] == 1
    assert block["exact_player_matches"] == 4

    native_like = [
        {
            "season_start_year": 1993,
            "season_type": "regular",
            "nba_game_id": "0029300001",
            "source_team_id": 1610612747,
            "game_date": None,
            "opp_team_abbr": None,
            "source_opp_team_id": None,
        },
        {
            "season_start_year": 1993,
            "season_type": "regular",
            "nba_game_id": "0029300002",
            "source_team_id": 1610612747,
            "game_date": None,
            "opp_team_abbr": None,
            "source_opp_team_id": None,
        },
    ]
    filled = apply_game_crosswalk_backfill(native_like, rows)
    assert filled[0]["game_date_backfilled"] == "1993-11-05"
    assert filled[0]["game_date_source"] == "espn_crosswalk"
    assert filled[0]["opp_team_abbr_backfilled"] == "BOS"
    assert filled[0]["opp_source_team_id_backfilled"] == 3
    assert filled[1]["game_date_backfilled"] is None
    assert filled[1]["crosswalk_match_status"] == "unmatched_no_candidate"
    # Inputs untouched (immutability).
    after = {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in (native_path, espn_path)}
    assert after == before


def test_build_hardening_artifacts_writes_versioned_outputs(tmp_path: Path):
    native_path, espn_path = _hardening_fixtures(tmp_path)
    before = {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in (native_path, espn_path)}
    out_dir = tmp_path / "era1-hardening-v1"
    report = build_hardening_artifacts(native_path, espn_path, out_dir)
    assert report["team_season_dim_rows"] == 3
    assert (out_dir / "team_season_dim.parquet").exists()
    assert (out_dir / "game_crosswalk.parquet").exists()
    assert (out_dir / "report.json").exists()
    with duckdb.connect() as con:
        assert (
            con.execute(
                f"SELECT count(*) FROM read_parquet('{out_dir / 'game_crosswalk.parquet'}')"
            ).fetchone()[0]
            == 8
        )
        assert (
            con.execute(
                f"SELECT count(*) FROM read_parquet('{out_dir / 'team_season_dim.parquet'}')"
            ).fetchone()[0]
            == 3
        )
    after = {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in (native_path, espn_path)}
    assert after == before
    with pytest.raises(ValueError, match="not empty"):
        build_hardening_artifacts(native_path, espn_path, out_dir)
