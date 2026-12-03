"""Unit and integration tests for #304 reconciled 2026-27 silver possessions and #43 EI refresh."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from hashlib import sha256
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
import pytest

from bil.data.espn_box_crosswalk import NBA_TEAM_IDS
from bil.data.live_2027_reconciled import (
    adr0051_accounting_checks_matrix,
    build_reconciled_2027_silver,
    load_reconciled_2027_season_load,
    verify_units_and_compare_historical,
)
from bil.data.live_silver_bridge import TEAM_COLUMNS, _write_parquet_atomic
from bil.features.box import Appearance
from bil.models.ei_2027_silver_refresh import (
    _build_analysis,
    run_operational_drills,
)
from bil.models.expected_impact import SpmFit
from bil.models.rapm.multiseason import assemble
from bil.models.spm import LinearPrior
from bil.refresh import Inputs, RefreshError, check_origin, resolution_for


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


def _synthetic_reconciled_fixture(
    tmp_path: Path,
    *,
    score_correction: bool = False,
) -> tuple[Path, Path]:
    store = tmp_path / "store"
    obj_dir = store / "objects"

    # Two games:
    # Game 1 (0022600001): exact score, includes 2-pt, 0-pt (scoreless), and OT (period=5)
    # Game 2 (0022600002): 1-pt technical FT (msg_type=3, act_type=16) explaining 1-pt diff
    pbp_cols = [
        ("game_id", "VARCHAR"),
        ("game_date", "DATE"),
        ("team_home", "VARCHAR"),
        ("team_away", "VARCHAR"),
        ("period", "DOUBLE"),
        ("secs_game", "DOUBLE"),
        ("order", "DOUBLE"),
        ("event_num", "DOUBLE"),
        ("hs", "DOUBLE"),
        ("vs", "DOUBLE"),
        ("team_abb", "VARCHAR"),
        ("msg_type", "DOUBLE"),
        ("act_type", "DOUBLE"),
        ("shot_pts", "DOUBLE"),
    ]
    pbp_rows = [
        (
            "0022600001",
            date(2026, 11, 10),
            "BOS",
            "NYK",
            1.0,
            10.0,
            1.0,
            1.0,
            2.0,
            0.0,
            "BOS",
            1.0,
            1.0,
            2.0,
        ),
        (
            "0022600001",
            date(2026, 11, 10),
            "BOS",
            "NYK",
            5.0,
            3100.0,
            10.0,
            10.0,
            5.0,
            2.0,
            "BOS",
            1.0,
            1.0,
            3.0,
        ),
        (
            "0022600002",
            date(2026, 11, 12),
            "BOS",
            "NYK",
            1.0,
            20.0,
            1.0,
            1.0,
            2.0,
            0.0,
            "BOS",
            1.0,
            1.0,
            2.0,
        ),
        (
            "0022600002",
            date(2026, 11, 12),
            "BOS",
            "NYK",
            4.0,
            2800.0,
            20.0,
            20.0,
            3.0,
            2.0,
            "BOS",
            3.0,
            16.0,
            1.0,
        ),
    ]
    if score_correction:
        # Late score correction lowers Game 1 ordered final score from max(6,2) to (5,2)
        pbp_rows.insert(
            1,
            (
                "0022600001",
                date(2026, 11, 10),
                "BOS",
                "NYK",
                4.0,
                2800.0,
                8.0,
                8.0,
                6.0,
                2.0,
                "BOS",
                1.0,
                1.0,
                3.0,
            ),
        )
    pbp_sha = _write_parquet(obj_dir / "pbp.parquet", pbp_cols, pbp_rows)

    bos_lineup = "101 A, 102 B, 103 C, 104 D, 105 E"
    nyk_lineup = "201 F, 202 G, 203 H, 204 I, 205 J"
    poss_cols = [
        ("game_id", "VARCHAR"),
        ("period", "DOUBLE"),
        ("start_time", "VARCHAR"),
        ("score_team_start", "DOUBLE"),
        ("score_opp_start", "DOUBLE"),
        ("team_poss", "VARCHAR"),
        ("opp", "VARCHAR"),
        ("pts_poss", "DOUBLE"),
        ("lineup_team", "VARCHAR"),
        ("lineup_opp", "VARCHAR"),
        ("poss_num_team", "DOUBLE"),
    ]
    poss_rows = [
        # Game 1: 2-pt, scoreless 0-pt, 2-pt away, and 3-pt OT (period=5) with varied pre-scores
        ("0022600001", 1.0, "12:00.00", 0.0, 0.0, "BOS", "NYK", 2.0, bos_lineup, nyk_lineup, 1.0),
        ("0022600001", 1.0, "11:40.00", 0.0, 2.0, "NYK", "BOS", 0.0, nyk_lineup, bos_lineup, 1.0),
        ("0022600001", 2.0, "08:20.00", 4.0, 2.0, "NYK", "BOS", 2.0, nyk_lineup, bos_lineup, 2.0),
        ("0022600001", 5.0, "05:00.00", 2.0, 4.0, "BOS", "NYK", 3.0, bos_lineup, nyk_lineup, 2.0),
        # Game 2: BOS scores 2 in possessions (+ 1 tech FT = 3 final), NYK scores 2
        ("0022600002", 1.0, "12:00.00", 3.0, 0.0, "BOS", "NYK", 2.0, bos_lineup, nyk_lineup, 1.0),
        ("0022600002", 3.0, "06:30.00", 0.0, 2.0, "NYK", "BOS", 2.0, nyk_lineup, bos_lineup, 1.0),
    ]
    poss_sha = _write_parquet(obj_dir / "poss.parquet", poss_cols, poss_rows)

    mpath = store / "captures" / "postgame_github" / "20261202T032146Z" / "manifest.json"
    mpath.parent.mkdir(parents=True, exist_ok=True)
    mpath.write_text(
        json.dumps(
            {
                "season_end_year": 2027,
                "entries": [
                    {
                        "key": "bentes_pbp_regular",
                        "ok": True,
                        "sha256": pbp_sha,
                        "object_relpath": "objects/pbp.parquet",
                        "observed_utc": "2026-12-02T03:21:46Z",
                    },
                    {
                        "key": "bentes_possessions_regular",
                        "ok": True,
                        "sha256": poss_sha,
                        "object_relpath": "objects/poss.parquet",
                        "observed_utc": "2026-12-02T03:21:48Z",
                    },
                ],
            }
        ),
        encoding="utf-8",
    )

    # #303 Crosswalk directory with independent ESPN team_game_logs + manifest (1 missed completed)
    xwalk_dir = tmp_path / "xwalk"
    xwalk_dir.mkdir(parents=True, exist_ok=True)
    team_rows = [
        {
            "season": 2027,
            "game_id": "0022600001",
            "team_id": NBA_TEAM_IDS["BOS"],
            "opp_team_id": NBA_TEAM_IDS["NYK"],
            "game_date": date(2026, 11, 10),
            "home": True,
            "win": True,
            "min": 53.0,
            "fgm": 2,
            "fga": 4,
            "fg_pct": 0.5,
            "fg3m": 1,
            "fg3a": 2,
            "fg3_pct": 0.5,
            "ftm": 0,
            "fta": 0,
            "ft_pct": None,
            "oreb": 0,
            "dreb": 2,
            "reb": 2,
            "ast": 1,
            "tov": 0,
            "stl": 0,
            "blk": 0,
            "blka": None,
            "pf": 1,
            "pfd": None,
            "pts": 5,
            "plus_minus": 3,
        },
        {
            "season": 2027,
            "game_id": "0022600001",
            "team_id": NBA_TEAM_IDS["NYK"],
            "opp_team_id": NBA_TEAM_IDS["BOS"],
            "game_date": date(2026, 11, 10),
            "home": False,
            "win": False,
            "min": 53.0,
            "fgm": 1,
            "fga": 4,
            "fg_pct": 0.25,
            "fg3m": 0,
            "fg3a": 1,
            "fg3_pct": 0.0,
            "ftm": 0,
            "fta": 0,
            "ft_pct": None,
            "oreb": 0,
            "dreb": 2,
            "reb": 2,
            "ast": 1,
            "tov": 0,
            "stl": 0,
            "blk": 0,
            "blka": None,
            "pf": 1,
            "pfd": None,
            "pts": 2,
            "plus_minus": -3,
        },
        {
            "season": 2027,
            "game_id": "0022600002",
            "team_id": NBA_TEAM_IDS["BOS"],
            "opp_team_id": NBA_TEAM_IDS["NYK"],
            "game_date": date(2026, 11, 12),
            "home": True,
            "win": True,
            "min": 48.0,
            "fgm": 1,
            "fga": 2,
            "fg_pct": 0.5,
            "fg3m": 0,
            "fg3a": 0,
            "fg3_pct": None,
            "ftm": 1,
            "fta": 1,
            "ft_pct": 1.0,
            "oreb": 0,
            "dreb": 1,
            "reb": 1,
            "ast": 1,
            "tov": 0,
            "stl": 0,
            "blk": 0,
            "blka": None,
            "pf": 0,
            "pfd": None,
            "pts": 3,
            "plus_minus": 1,
        },
        {
            "season": 2027,
            "game_id": "0022600002",
            "team_id": NBA_TEAM_IDS["NYK"],
            "opp_team_id": NBA_TEAM_IDS["BOS"],
            "game_date": date(2026, 11, 12),
            "home": False,
            "win": False,
            "min": 48.0,
            "fgm": 1,
            "fga": 2,
            "fg_pct": 0.5,
            "fg3m": 0,
            "fg3a": 0,
            "fg3_pct": None,
            "ftm": 0,
            "fta": 0,
            "ft_pct": None,
            "oreb": 0,
            "dreb": 1,
            "reb": 1,
            "ast": 0,
            "tov": 0,
            "stl": 0,
            "blk": 0,
            "blka": None,
            "pf": 1,
            "pfd": None,
            "pts": 2,
            "plus_minus": -1,
        },
    ]
    tlog_sha = _write_parquet_atomic(xwalk_dir / "team_game_logs.parquet", team_rows, TEAM_COLUMNS)
    (xwalk_dir / "crosswalk_manifest.json").write_text(
        json.dumps(
            {
                "outputs": {"team_game_logs.parquet": {"sha256": tlog_sha}},
                "game_reconciliation": {
                    "schedule_audit": {"espn_scoreboard": {"missed_completed": 1}}
                },
            }
        ),
        encoding="utf-8",
    )
    return store, xwalk_dir


def test_reconciled_units_score_correction_tech_ft_and_26_checks(tmp_path: Path) -> None:
    store, xwalk_dir = _synthetic_reconciled_fixture(tmp_path, score_correction=True)
    out = tmp_path / "reconciled"
    manifest = build_reconciled_2027_silver(store, xwalk_dir, out)

    assert manifest["tier"] == "silver_preliminary"
    assert len(adr0051_accounting_checks_matrix()) == 26
    rec = manifest["reconciliation"]
    assert rec["accepted_games"] == 2
    assert rec["exact_score_games"] == 1
    assert rec["within_tolerance_games"] == 1
    assert rec["completed_schedule_denominator"] == 3
    assert rec["score_corrections_vs_max_score"] == 1
    assert rec["espn_box_score_agreements"] == 2
    assert rec["attribution_counts"] == {"exact": 1, "exact_technical_ft": 1}

    load = load_reconciled_2027_season_load(out)
    check = verify_units_and_compare_historical(load)
    assert check["two_pt_reaches_200"] is True
    assert check["scoreless_assembled_y_values"] == [0.0]
    assert check["overtime_possessions"] == 1
    assert check["overtime_min_elapsed_ms"] == 2_880_000.0

    rows = assemble([load])
    # Verify exact 200.0 outcome for 2-pt possessions
    assert float(rows.y[0]) == 200.0
    assert float(rows.y[1]) == 0.0
    assert float(rows.y[3]) == 300.0


def test_refresh_guards_preserved_for_default_outer_seasons(tmp_path: Path) -> None:
    # Default OUTER_SEASONS (2023, 2024) still refuses >= FINAL_CUTOFF
    with pytest.raises(RefreshError):
        check_origin(date(2025, 10, 25))
    # Explicit modern season=(2026,) allows 2026-27 origins
    assert check_origin(date(2026, 12, 3), (2026,)) == 2026

    store, xwalk_dir = _synthetic_reconciled_fixture(tmp_path)
    out = tmp_path / "reconciled"
    build_reconciled_2027_silver(store, xwalk_dir, out)
    load = load_reconciled_2027_season_load(out)
    analysis = _build_analysis([load])
    dummy_prior = LinearPrior((0,), np.zeros(1), np.ones(1), np.zeros(1), 0.0)
    spm = SpmFit((dummy_prior, dummy_prior), "test-spm", "contiguous@2023-06-13")
    inputs_empty_caps = Inputs(
        analysis=analysis,
        spm=spm,
        logs={2025: [], 2026: []},
        config={"window": "W2", "offense_ridge": 1000.0, "defense_ridge": 1000.0},
        input_ids={"rows": {}, "box_logs": {}},
        parents={},
        seasons=(2026,),
        captures=(),
        mode="strict_rolling",
    )
    # strict_rolling without captures still refuses
    with pytest.raises(RefreshError):
        resolution_for(date(2026, 12, 3), inputs_empty_caps)


def test_operational_drills_retry_partial_and_late_correction(tmp_path: Path) -> None:
    store, xwalk_dir = _synthetic_reconciled_fixture(tmp_path)
    out = tmp_path / "reconciled"
    build_reconciled_2027_silver(store, xwalk_dir, out)
    load_2026 = load_reconciled_2027_season_load(out)

    # Create synthetic prior-season loads with distinct game_ids/dates for W2 window
    def _shift_season(src: Any, year: int, delta_days: int, prefix: str) -> Any:
        data = {k: np.array(v, copy=True) for k, v in src.data.items()}
        data["season_start_year"] = np.full(data["season_start_year"].shape, year, dtype=np.int64)
        data["game_id"] = np.array([f"{prefix}{g[5:]}" for g in data["game_id"].astype(str)])
        data["game_date"] = data["game_date"] - np.timedelta64(delta_days, "D")
        return type(src)(
            year, src.pin, src.row_manifest, src.pilot_digests, src.audit, src.coverage, data, set()
        )

    load_2024 = _shift_season(load_2026, 2024, 700, "00224")
    load_2025 = _shift_season(load_2026, 2025, 365, "00225")

    def _app(gid: str, pid: int, tid: str, opp: str, gdate: date) -> Appearance:
        return Appearance.from_record(
            {
                "game_id": gid,
                "player_id": str(pid),
                "team_id": tid,
                "opp_team_id": opp,
                "game_date": gdate,
                "min": 24.0,
                "fgm": 2,
                "fga": 4,
                "fg3m": 0,
                "fg3a": 1,
                "ftm": 0,
                "fta": 0,
                "pts": 4,
                "oreb": 1,
                "dreb": 2,
                "reb": 3,
                "ast": 1,
                "tov": 1,
                "stl": 0,
                "blk": 0,
                "pf": 1,
            }
        )

    logs_2025 = [
        _app("0022500001", pid, NBA_TEAM_IDS["BOS"], NBA_TEAM_IDS["NYK"], date(2025, 11, 10))
        for pid in (101, 102, 103, 104, 105)
    ]
    logs_2026 = [
        _app("0022600001", pid, NBA_TEAM_IDS["BOS"], NBA_TEAM_IDS["NYK"], date(2026, 11, 10))
        for pid in (101, 102, 103, 104, 105)
    ] + [
        _app("0022600002", pid, NBA_TEAM_IDS["NYK"], NBA_TEAM_IDS["BOS"], date(2026, 11, 12))
        for pid in (201, 202, 203, 204, 205)
    ]

    dummy_prior = LinearPrior((0,), np.zeros(1), np.ones(1), np.zeros(1), 0.0)
    spm = SpmFit((dummy_prior, dummy_prior), "test-spm", "contiguous@2023-06-13")

    drills = run_operational_drills(
        tmp_path / "drills",
        load_2024=load_2024,
        load_2025=load_2025,
        load_2026=load_2026,
        logs_2025=logs_2025,
        logs_2026=logs_2026,
        spm=spm,
        ei_config={"window": "W2", "offense_ridge": 1000.0, "defense_ridge": 1000.0},
        parents={"spm_fit_id": "test-spm"},
        base_input_ids={
            "rows": {"2024-25": "h24", "2025": "h25", "2026": "h26"},
            "box_logs": {"2025": "b25", "2026": "b26"},
        },
        live_observed_utc=datetime(2026, 12, 2, 3, 21, 53, tzinfo=UTC),
        live_box_sha="b" * 64,
        live_poss_sha="p" * 64,
        historical_digests={"rows_2024": "h24", "rows_2025": "h25", "box_2025": "b25"},
    )
    assert drills["retry_idempotence"]["passed"] is True
    assert drills["partial_capture"]["passed"] is True
    assert drills["late_correction"]["passed"] is True
    assert drills["late_correction"]["origin_1_reproduces_exact_prior"] is True
    assert drills["late_correction"]["origin_2_revised_game_revision"] == 2
    assert drills["late_correction"]["origin_2_ratings_changed"] is True
