"""Unit and integration tests for ESPN-to-NBA box score crosswalk (#303)."""

from __future__ import annotations

import json
from datetime import date
from hashlib import sha256
from pathlib import Path
from typing import Any

import duckdb
import pytest

from bil.data.espn_box_crosswalk import (
    ESPN_TO_NBA_TRICODE,
    NBA_TEAM_IDS,
    build_espn_box_crosswalk,
    normalize_espn_tricode,
    normalize_name,
    parse_plus_minus,
    strip_name_suffix,
)
from bil.features.box_build import load_appearances
from bil.models.team_outcomes import team_games


def _write_parquet(path: Path, columns: list[tuple[str, str]], rows: list[tuple[Any, ...]]) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    schema = ", ".join(f'"{c}" {t}' for c, t in columns)
    with duckdb.connect() as conn:
        conn.execute(f"CREATE TABLE tbl ({schema})")
        if rows:
            ph = ", ".join("?" for _ in columns)
            conn.executemany(f"INSERT INTO tbl VALUES ({ph})", rows)
        escaped = str(path).replace("'", "''")
        conn.execute(f"COPY tbl TO '{escaped}' (FORMAT PARQUET)")
    return sha256(path.read_bytes()).hexdigest()


def _write_json_obj(path: Path, payload: dict[str, Any]) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")
    return sha256(path.read_bytes()).hexdigest()


def _build_synthetic_store(
    tmp_path: Path,
    *,
    score_conflict: bool = False,
    minutes_conflict: bool = False,
    box_total_conflict: bool = False,
    ambiguous_duplicate_name: bool = False,
    global_pid_collision: bool = False,
    unresolved_played: bool = False,
    movement_after_postgame: bool = False,
) -> Path:
    store = tmp_path / "store"
    obj_dir = store / "objects"

    pbp_cols = [
        ("game_id", "VARCHAR"),
        ("game_date", "DATE"),
        ("team_home", "VARCHAR"),
        ("team_away", "VARCHAR"),
        ("period", "DOUBLE"),
        ("hs", "DOUBLE"),
        ("vs", "DOUBLE"),
    ]
    pbp_rows = [
        ("0022600001", date(2026, 10, 22), "GSW", "NOP", 5.0, 110.0, 105.0),
        ("0022600002", date(2026, 10, 25), "NYK", "SAS", 4.0, 100.0, 95.0),
    ]
    pbp_path = obj_dir / "pbp.parquet"
    pbp_sha = _write_parquet(pbp_path, pbp_cols, pbp_rows)

    lineup_cols = [
        ("game_id", "VARCHAR"),
        ("team", "VARCHAR"),
        ("lineup_team", "VARCHAR"),
        ("secs_played", "DOUBLE"),
    ]
    gsw_lineup = "9001 Alex Trade, 9101 Sam Twin, 9002 Steph Star, 9003 Dray Wing, 9004 Klay Guard"
    nop_lineup = "9102 Sam Twin, 9012 Zion Big, 9013 Trey Wing, 9014 Herb Def, 9015 Jose Guard"
    nyk_lineup = "9001 Alex Trade, 9022 Jalen Guard, 9023 Karl Big, 9024 OG Wing, 9025 Mikal Wing"
    sas_lineup = (
        "9031 Victor Big, 9032 Devin Wing, 9033 Stephon Guard, 9034 Jeremy Fwd, 9035 Keldon Wing"
    )
    if ambiguous_duplicate_name:
        gsw_lineup = (
            "9001 Alex Trade, 9101 Sam Twin, 9199 Sam Twin, 9003 Dray Wing, 9004 Klay Guard"
        )
    if unresolved_played:
        gsw_lineup = (
            "9001 Alex Trade, 9101 Sam Twin, 9002 Steph Star, 9003 Dray Wing, 9099 Other Guard"
        )
    lineup_rows = [
        ("0022600001", "GSW", gsw_lineup, 3180.0),
        ("0022600001", "NOP", nop_lineup, 3180.0),
        ("0022600002", "NYK", nyk_lineup, 2880.0),
        ("0022600002", "SAS", sas_lineup, 2880.0),
    ]
    lineup_path = obj_dir / "lineup.parquet"
    lineup_sha = _write_parquet(lineup_path, lineup_cols, lineup_rows)

    roster_cols = [
        ("player_id", "BIGINT"),
        ("team_id", "BIGINT"),
        ("player", "VARCHAR"),
        ("num", "VARCHAR"),
        ("position", "VARCHAR"),
    ]
    roster_rows = [
        (9001, int(NBA_TEAM_IDS["NYK"]), "Alex Trade", "1", "G"),
        (9101, int(NBA_TEAM_IDS["GSW"]), "Sam Twin", "2", "F"),
        (9102, int(NBA_TEAM_IDS["NOP"]), "Sam Twin", "3", "G"),
        (9201, int(NBA_TEAM_IDS["GSW"]), "Bench Roster", "99", "C"),
    ]
    roster_path = obj_dir / "roster.parquet"
    roster_sha = _write_parquet(roster_path, roster_cols, roster_rows)

    tbox_cols = [
        ("game_id", "INTEGER"),
        ("game_date", "DATE"),
        ("team_id", "INTEGER"),
        ("team_abbreviation", "VARCHAR"),
        ("team_home_away", "VARCHAR"),
        ("team_score", "INTEGER"),
        ("team_winner", "BOOLEAN"),
        ("opponent_team_id", "INTEGER"),
        ("opponent_team_abbreviation", "VARCHAR"),
        ("opponent_team_score", "INTEGER"),
        ("field_goals_made", "INTEGER"),
        ("field_goals_attempted", "INTEGER"),
        ("three_point_field_goals_made", "INTEGER"),
        ("three_point_field_goals_attempted", "INTEGER"),
        ("free_throws_made", "INTEGER"),
        ("free_throws_attempted", "INTEGER"),
        ("offensive_rebounds", "INTEGER"),
        ("defensive_rebounds", "INTEGER"),
        ("total_rebounds", "INTEGER"),
        ("assists", "INTEGER"),
        ("steals", "INTEGER"),
        ("blocks", "INTEGER"),
        ("turnovers", "INTEGER"),
        ("fouls", "INTEGER"),
        ("total_turnovers", "INTEGER"),
    ]
    g1_home_score = 112 if score_conflict else 110
    g1_home_fgm = 45 if box_total_conflict else 40
    # Team turnovers = player turnovers (10) + 2 team turnovers = 12 in Game 1 Home
    tbox_rows = [
        (
            401001,
            date(2026, 10, 22),
            9,
            "GS",
            "home",
            g1_home_score,
            True,
            3,
            "NO",
            105,
            g1_home_fgm,
            80,
            10,
            25,
            20,
            25,
            10,
            30,
            40,
            25,
            5,
            5,
            10,
            15,
            12,
        ),
        (
            401001,
            date(2026, 10, 22),
            3,
            "NO",
            "away",
            105,
            False,
            9,
            "GS",
            g1_home_score,
            40,
            80,
            10,
            25,
            15,
            20,
            10,
            30,
            40,
            20,
            5,
            5,
            10,
            15,
            11,
        ),
        (
            401002,
            date(2026, 10, 25),
            18,
            "NY",
            "home",
            100,
            True,
            24,
            "SA",
            95,
            40,
            80,
            10,
            25,
            10,
            15,
            10,
            30,
            40,
            25,
            5,
            5,
            10,
            15,
            10,
        ),
        (
            401002,
            date(2026, 10, 25),
            24,
            "SA",
            "away",
            95,
            False,
            18,
            "NY",
            100,
            35,
            80,
            10,
            25,
            15,
            20,
            10,
            30,
            40,
            20,
            5,
            5,
            10,
            15,
            10,
        ),
    ]
    tbox_path = obj_dir / "tbox.parquet"
    tbox_sha = _write_parquet(tbox_path, tbox_cols, tbox_rows)

    pbox_cols = [
        ("game_id", "INTEGER"),
        ("game_date", "DATE"),
        ("athlete_id", "INTEGER"),
        ("athlete_display_name", "VARCHAR"),
        ("team_id", "INTEGER"),
        ("team_abbreviation", "VARCHAR"),
        ("home_away", "VARCHAR"),
        ("team_winner", "BOOLEAN"),
        ("team_score", "INTEGER"),
        ("opponent_team_abbreviation", "VARCHAR"),
        ("minutes", "DOUBLE"),
        ("field_goals_made", "INTEGER"),
        ("field_goals_attempted", "INTEGER"),
        ("three_point_field_goals_made", "INTEGER"),
        ("three_point_field_goals_attempted", "INTEGER"),
        ("free_throws_made", "INTEGER"),
        ("free_throws_attempted", "INTEGER"),
        ("offensive_rebounds", "INTEGER"),
        ("defensive_rebounds", "INTEGER"),
        ("rebounds", "INTEGER"),
        ("assists", "INTEGER"),
        ("steals", "INTEGER"),
        ("blocks", "INTEGER"),
        ("turnovers", "INTEGER"),
        ("fouls", "INTEGER"),
        ("plus_minus", "VARCHAR"),
        ("points", "INTEGER"),
        ("did_not_play", "BOOLEAN"),
        ("athlete_jersey", "VARCHAR"),
        ("athlete_position_abbreviation", "VARCHAR"),
        ("active", "BOOLEAN"),
    ]

    def _team_five(
        egid: int,
        gdate: date,
        tid: int,
        tabb: str,
        side: str,
        win: bool,
        tscore: int,
        opp: str,
        players: list[tuple[int, str, str]],
        mins_each: float,
        fgm_each: int,
        fg3m_each: int,
        ftm_each: int,
        fta_each: int,
        ast_each: int,
    ) -> list[tuple[Any, ...]]:
        out = []
        pts_each = 2 * fgm_each + fg3m_each + ftm_each
        for aid, nm, jersey in players:
            out.append(
                (
                    egid,
                    gdate,
                    aid,
                    nm,
                    tid,
                    tabb,
                    side,
                    win,
                    tscore,
                    opp,
                    mins_each,
                    fgm_each,
                    16,
                    fg3m_each,
                    5,
                    ftm_each,
                    fta_each,
                    2,
                    6,
                    8,
                    ast_each,
                    1,
                    1,
                    2,
                    3,
                    "+5" if win else "-5",
                    pts_each,
                    False,
                    jersey,
                    "G",
                    True,
                )
            )
        return out

    g1_mins = 40.0 if minutes_conflict else 53.0
    pbox_rows = []
    pbox_rows.extend(
        _team_five(
            401001,
            date(2026, 10, 22),
            9,
            "GS",
            "home",
            True,
            110,
            "NO",
            [
                (5001, "Alex Trade", "1"),
                (5101, "Sam Twin", "2"),
                (5002, "Steph Star", "30"),
                (5003, "Dray Wing", "23"),
                (5004, "Klay Guard", "11"),
            ],
            g1_mins,
            8,
            2,
            4,
            5,
            5,
        )
    )
    # DNP on roster (explicit did_not_play=True)
    pbox_rows.append(
        (
            401001,
            date(2026, 10, 22),
            5201,
            "Bench Roster",
            9,
            "GS",
            "home",
            True,
            110,
            "NO",
            None,
            None,
            None,
            None,
            None,
            None,
            None,
            None,
            None,
            None,
            None,
            None,
            None,
            None,
            None,
            None,
            None,
            True,
            "99",
            "C",
            False,
        )
    )
    pbox_rows.extend(
        _team_five(
            401001,
            date(2026, 10, 22),
            3,
            "NO",
            "away",
            False,
            105,
            "GS",
            [
                (5102, "Sam Twin", "3"),
                (5012, "Zion Big", "1"),
                (5013, "Trey Wing", "25"),
                (5014, "Herb Def", "5"),
                (5015, "Jose Guard", "15"),
            ],
            53.0,
            8,
            2,
            3,
            4,
            4,
        )
    )
    # DNP resolved via NBA_Player_Movement (also tests active=False with did_not_play=False)
    pbox_rows.append(
        (
            401001,
            date(2026, 10, 22),
            5301,
            "Waived Guy",
            3,
            "NO",
            "away",
            False,
            105,
            "GS",
            None,
            None,
            None,
            None,
            None,
            None,
            None,
            None,
            None,
            None,
            None,
            None,
            None,
            None,
            None,
            None,
            None,
            False,
            "44",
            "F",
            False,
        )
    )
    # If global_pid_collision=True, give Alex Trade a DIFFERENT ESPN athlete_id (5999) in Game 2
    g2_alex_aid = 5999 if global_pid_collision else 5001
    pbox_rows.extend(
        _team_five(
            401002,
            date(2026, 10, 25),
            18,
            "NY",
            "home",
            True,
            100,
            "SA",
            [
                (g2_alex_aid, "Alex Trade", "1"),
                (5022, "Jalen Guard", "11"),
                (5023, "Karl Big", "32"),
                (5024, "OG Wing", "8"),
                (5025, "Mikal Wing", "25"),
            ],
            48.0,
            8,
            2,
            2,
            3,
            5,
        )
    )
    pbox_rows.extend(
        _team_five(
            401002,
            date(2026, 10, 25),
            24,
            "SA",
            "away",
            False,
            95,
            "NY",
            [
                (5031, "Victor Big", "1"),
                (5032, "Devin Wing", "24"),
                (5033, "Stephon Guard", "5"),
                (5034, "Jeremy Fwd", "10"),
                (5035, "Keldon Wing", "0"),
            ],
            48.0,
            7,
            2,
            3,
            4,
            4,
        )
    )
    # Unresolved DNP
    pbox_rows.append(
        (
            401002,
            date(2026, 10, 25),
            5401,
            "Mystery DNP",
            24,
            "SA",
            "away",
            False,
            95,
            "NY",
            None,
            None,
            None,
            None,
            None,
            None,
            None,
            None,
            None,
            None,
            None,
            None,
            None,
            None,
            None,
            None,
            None,
            True,
            "77",
            "C",
            False,
        )
    )
    pbox_path = obj_dir / "pbox.parquet"
    pbox_sha = _write_parquet(pbox_path, pbox_cols, pbox_rows)

    mv_path = obj_dir / "movement.json"
    mv_sha = _write_json_obj(
        mv_path,
        {
            "NBA_Player_Movement": {
                "rows": [
                    {
                        "PLAYER_ID": 9301,
                        "PLAYER_SLUG": "waived-guy",
                        "TEAM_SLUG": "pelicans",
                    }
                ]
            }
        },
    )
    sb_path = obj_dir / "scoreboard.json"
    sb_sha = _write_json_obj(
        sb_path,
        {
            "day": {"date": "2026-10-26"},
            "events": [
                {
                    "id": "401999",
                    "shortName": "UTAH @ WSH",
                    "date": "2026-10-27T00:00Z",
                    "status": {"type": {"name": "STATUS_FINAL", "completed": True}},
                }
            ],
        },
    )

    early_ts = "2026-10-27T03:00:00Z"
    late_ts = "2026-10-27T08:30:00Z"
    for ts, tag in ((early_ts, "20261027T030000Z"), (late_ts, "20261027T083000Z")):
        mpath = store / "captures" / "postgame_github" / tag / "manifest.json"
        mpath.parent.mkdir(parents=True, exist_ok=True)
        mpath.write_text(
            json.dumps(
                {
                    "captured_utc": ts,
                    "season_end_year": 2027,
                    "entries": [
                        {
                            "key": "bentes_pbp_regular",
                            "ok": True,
                            "sha256": pbp_sha,
                            "object_relpath": "objects/pbp.parquet",
                            "observed_utc": ts,
                        },
                        {
                            "key": "bentes_lineup_stats_regular",
                            "ok": True,
                            "sha256": lineup_sha,
                            "object_relpath": "objects/lineup.parquet",
                            "observed_utc": ts,
                        },
                        {
                            "key": "sdv_nba_rosters",
                            "ok": True,
                            "sha256": roster_sha,
                            "object_relpath": "objects/roster.parquet",
                            "observed_utc": ts,
                        },
                        {
                            "key": "sdv_espn_player_box",
                            "ok": True,
                            "sha256": pbox_sha,
                            "object_relpath": "objects/pbox.parquet",
                            "observed_utc": ts,
                        },
                        {
                            "key": "sdv_espn_team_box",
                            "ok": True,
                            "sha256": tbox_sha,
                            "object_relpath": "objects/tbox.parquet",
                            "observed_utc": ts,
                        },
                    ],
                }
            ),
            encoding="utf-8",
        )

    pm_ts = "2026-10-27T04:00:00Z" if movement_after_postgame else "2026-10-27T02:55:00Z"
    pm_tag = "20261027T040000Z" if movement_after_postgame else "20261027T025500Z"
    pm_path = store / "captures" / "pregame" / pm_tag / "manifest.json"
    pm_path.parent.mkdir(parents=True, exist_ok=True)
    pm_path.write_text(
        json.dumps(
            {
                "captured_utc": pm_ts,
                "entries": [
                    {
                        "key": "nba_player_movement",
                        "ok": True,
                        "sha256": mv_sha,
                        "object_relpath": "objects/movement.json",
                        "observed_utc": pm_ts,
                    },
                    {
                        "key": "espn_scoreboard",
                        "ok": True,
                        "sha256": sb_sha,
                        "object_relpath": "objects/scoreboard.json",
                        "observed_utc": pm_ts,
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    return store


def test_normalization_helpers() -> None:
    for espn, nba in ESPN_TO_NBA_TRICODE.items():
        assert normalize_espn_tricode(espn) == nba
    assert normalize_espn_tricode("BOS") == "BOS"
    assert normalize_name("Nikola Jokić") == "nikola jokic"
    assert strip_name_suffix("Gary Trent Jr.") == "gary trent"
    assert parse_plus_minus("+12") == 12
    assert parse_plus_minus("-5") == -5
    assert parse_plus_minus("--") is None


def test_crosswalk_happy_path_trades_ot_dnps_duplicates_and_clocks(tmp_path: Path) -> None:
    store = _build_synthetic_store(tmp_path)
    out = tmp_path / "out"
    manifest = build_espn_box_crosswalk(store, out)

    assert manifest["game_reconciliation"]["admitted_games"] == 2
    assert manifest["game_reconciliation"]["overtime_games"] == 1
    assert manifest["game_reconciliation"]["overtime_periods_breakdown"] == {"1": 1}
    assert manifest["game_reconciliation"]["box_total_mismatches_by_stat"] == {}
    assert (
        manifest["game_reconciliation"]["schedule_audit"]["espn_scoreboard"]["missed_completed"]
        == 1
    )

    # Earliest observed clock preserved despite later 304 manifest
    assert manifest["clocks"]["available_at_utc"] == "2026-10-27T03:00:00Z"

    # Trades, DNPs, duplicate names, and unresolved DNP
    pr = manifest["player_reconciliation"]
    assert pr["multi_team_traded_athletes"] == 1
    assert pr["status_counts"]["exact"] == 21
    assert pr["status_counts"]["unresolved"] == 1
    assert pr["method_counts"]["movement_team_name"] == 1
    assert pr["method_counts"]["roster_team_name"] == 1

    # Consumer verification passed including clock separation
    cv = manifest["consumer_verification"]
    assert cv["box_build_load_appearances"]["usable_games"] == 2
    assert cv["team_outcomes_team_games"]["usable_games"] == 2
    assert cv["realized_minutes_benchmark"]["usable_team_games"] == 4
    assert cv["realized_minutes_benchmark"]["zero_error_self_check"] is True
    assert cv["availability_minutes_box_at"]["clock_separation_enforced"] is True

    # Verify duplicate names resolved to distinct NBA player_ids & team total_turnovers emitted
    with duckdb.connect() as conn:
        twins = dict(
            conn.execute(
                "SELECT espn_athlete_id, nba_player_id FROM read_parquet(?) "
                "WHERE espn_display_name = 'Sam Twin'",
                [str(out / "player_crosswalk.parquet")],
            ).fetchall()
        )
        assert twins == {"5101": "9101", "5102": "9102"}
        g1_home_tov = conn.execute(
            "SELECT tov FROM read_parquet(?) WHERE game_id = '0022600001' AND home = true",
            [str(out / "team_game_logs.parquet")],
        ).fetchone()
        assert g1_home_tov == (12,)  # total_turnovers (10 player + 2 team)
        apps, _ = load_appearances(conn, out, season_start_year=2026)
        assert len(apps) == 20
    games, _ = team_games(out, 2026)
    assert len(games) == 2


def test_movement_observation_clock_propagates_to_available_at(tmp_path: Path) -> None:
    store = _build_synthetic_store(tmp_path, movement_after_postgame=True)
    out = tmp_path / "out"
    manifest = build_espn_box_crosswalk(store, out)
    # movement_obs (04:00Z) > earliest postgame_obs (03:00Z) -> available_at_utc advances to 04:00Z
    assert manifest["clocks"]["available_at_utc"] == "2026-10-27T04:00:00Z"


def test_global_pid_collision_quarantines_both_games(tmp_path: Path) -> None:
    store = _build_synthetic_store(tmp_path, global_pid_collision=True)
    out = tmp_path / "out"
    manifest = build_espn_box_crosswalk(store, out)
    assert manifest["player_reconciliation"]["status_counts"]["conflicting"] == 2
    assert manifest["game_reconciliation"]["admitted_games"] == 0
    assert manifest["game_reconciliation"]["status_counts"]["player_identity_conflict"] == 2


@pytest.mark.parametrize(
    ("flag", "expected_status"),
    [
        ("score_conflict", "score_conflict"),
        ("minutes_conflict", "minutes_conflict"),
        ("box_total_conflict", "box_total_conflict"),
        ("ambiguous_duplicate_name", "player_identity_conflict"),
        ("unresolved_played", "player_identity_conflict"),
    ],
)
def test_falsification_conflicts_quarantined(
    tmp_path: Path, flag: str, expected_status: str
) -> None:
    store = _build_synthetic_store(tmp_path, **{flag: True})
    out = tmp_path / "out"
    manifest = build_espn_box_crosswalk(store, out)

    assert manifest["game_reconciliation"]["admitted_games"] == 1
    assert manifest["game_reconciliation"]["status_counts"][expected_status] == 1
    assert manifest["consumer_verification"]["box_build_load_appearances"]["usable_games"] == 1
    assert manifest["consumer_verification"]["team_outcomes_team_games"]["usable_games"] == 1
