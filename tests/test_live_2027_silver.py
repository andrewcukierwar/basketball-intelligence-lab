"""Offline unit tests for #167 2026-27 live silver_preliminary possession builder."""

from __future__ import annotations

import json
from datetime import date
from hashlib import sha256
from pathlib import Path

import duckdb
import pytest

from bil.data.live_2027_silver import (
    build_live_2027_silver,
    clock_to_elapsed_ms,
    parse_lineup_ids,
)


def test_parse_lineup_ids_and_clock() -> None:
    lineup = "1628369 Tatum, 1628401 White, 1629011 Robinson, 1641775 Walsh, 202331 George"
    assert parse_lineup_ids(lineup) == (202331, 1628369, 1628401, 1629011, 1641775)
    assert parse_lineup_ids("1 A, 1 B, 2 C, 3 D, 4 E") is None  # duplicate ID
    assert parse_lineup_ids("1 A, 2 B, 3 C, 4 D") is None  # only 4 players
    assert parse_lineup_ids("") is None

    assert clock_to_elapsed_ms(1, "12:00.00") == pytest.approx(0.0)
    assert clock_to_elapsed_ms(1, "11:48.00") == pytest.approx(12_000.0)
    assert clock_to_elapsed_ms(5, "04:00.00") == pytest.approx((2880.0 + 60.0) * 1000.0)


def test_build_live_2027_silver_accepts_good_and_quarantines_bad_game(tmp_path: Path) -> None:
    store = tmp_path / "store"
    obj_dir = store / "objects" / "aa"
    obj_dir.mkdir(parents=True)
    pbp_path = obj_dir / "pbp.parquet"
    poss_path = obj_dir / "poss.parquet"

    off_l = "1 A, 2 B, 3 C, 4 D, 5 E"
    def_l = "6 F, 7 G, 8 H, 9 I, 10 J"

    with duckdb.connect() as conn:
        conn.execute(
            "CREATE TABLE pbp (game_id VARCHAR, game_date DATE, team_home VARCHAR, "
            "team_away VARCHAR, hs DOUBLE, vs DOUBLE)"
        )
        conn.executemany(
            "INSERT INTO pbp VALUES (?, ?, ?, ?, ?, ?)",
            [
                ("0022600001", date(2026, 10, 20), "BOS", "DET", 5.0, 2.0),
                ("0022600002", date(2026, 10, 20), "LAL", "GSW", 100.0, 90.0),  # bad score diff
            ],
        )
        conn.execute(f"COPY pbp TO '{pbp_path}' (FORMAT PARQUET)")

        conn.execute(
            "CREATE TABLE poss (game_id VARCHAR, period DOUBLE, start_time VARCHAR, "
            "score_team_start DOUBLE, score_opp_start DOUBLE, team_poss VARCHAR, opp VARCHAR, "
            "pts_poss DOUBLE, poss_num_team INTEGER, lineup_team VARCHAR, lineup_opp VARCHAR)"
        )
        conn.executemany(
            "INSERT INTO poss VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                ("0022600001", 1.0, "12:00.00", 0.0, 0.0, "BOS", "DET", 3.0, 1, off_l, def_l),
                ("0022600001", 1.0, "11:40.00", 0.0, 3.0, "DET", "BOS", 2.0, 2, def_l, off_l),
                ("0022600001", 1.0, "11:20.00", 3.0, 2.0, "BOS", "DET", 2.0, 3, off_l, def_l),
                ("0022600002", 1.0, "12:00.00", 0.0, 0.0, "LAL", "GSW", 2.0, 1, off_l, def_l),
            ],
        )
        conn.execute(f"COPY poss TO '{poss_path}' (FORMAT PARQUET)")

    pbp_sha = sha256(pbp_path.read_bytes()).hexdigest()
    poss_sha = sha256(poss_path.read_bytes()).hexdigest()
    cap_dir = store / "captures" / "postgame_github" / "20261202T032201Z"
    cap_dir.mkdir(parents=True)
    (cap_dir / "manifest.json").write_text(
        json.dumps(
            {
                "season_end_year": 2027,
                "entries": [
                    {
                        "key": "bentes_pbp_regular",
                        "ok": True,
                        "sha256": pbp_sha,
                        "object_relpath": "objects/aa/pbp.parquet",
                    },
                    {
                        "key": "bentes_possessions_regular",
                        "ok": True,
                        "sha256": poss_sha,
                        "object_relpath": "objects/aa/poss.parquet",
                    },
                ],
            }
        ),
        encoding="utf-8",
    )

    out = tmp_path / "out"
    m = build_live_2027_silver(store, out)
    assert m["total_games"] == 2
    assert m["accepted_games"] == 1
    assert m["exact_score_games"] == 1
    assert m["quarantined_games"] == 1
    assert m["eligible_possessions"] == 3
    assert (out / "silver_2026_27_manifest.json").exists()

    # Verify chronological ordering and output Parquet contents.
    with duckdb.connect() as conn:
        seqs = conn.execute(
            "SELECT possession_seq, elapsed_ms, model_points FROM read_parquet(?) "
            "ORDER BY possession_seq",
            [str(out / "model_row_2026_27.parquet")],
        ).fetchall()
        assert seqs == [(1, 0.0, 300.0), (2, 20000.0, 200.0), (3, 40000.0, 200.0)]


def test_dropped_overlapping_lineup_triggers_quarantine_and_sha_tamper_fails(
    tmp_path: Path,
) -> None:
    from bil.data.live_2027_silver import LiveSilverError

    store = tmp_path / "store"
    obj_dir = store / "objects" / "bb"
    obj_dir.mkdir(parents=True)
    pbp_path = obj_dir / "pbp.parquet"
    poss_path = obj_dir / "poss.parquet"

    overlap_l = "1 A, 2 B, 3 C, 4 D, 6 F"  # player 6 appears on both offense and defense
    def_l = "6 F, 7 G, 8 H, 9 I, 10 J"

    with duckdb.connect() as conn:
        conn.execute(
            "CREATE TABLE pbp (game_id VARCHAR, game_date DATE, team_home VARCHAR, "
            "team_away VARCHAR, hs DOUBLE, vs DOUBLE)"
        )
        conn.execute("INSERT INTO pbp VALUES ('0022600009', DATE '2026-10-21', 'BOS', 'DET', 3, 0)")
        conn.execute(f"COPY pbp TO '{pbp_path}' (FORMAT PARQUET)")

        conn.execute(
            "CREATE TABLE poss (game_id VARCHAR, period DOUBLE, start_time VARCHAR, "
            "score_team_start DOUBLE, score_opp_start DOUBLE, team_poss VARCHAR, opp VARCHAR, "
            "pts_poss DOUBLE, poss_num_team INTEGER, lineup_team VARCHAR, lineup_opp VARCHAR)"
        )
        conn.execute(
            "INSERT INTO poss VALUES "
            f"('0022600009', 1.0, '12:00.00', 0.0, 0.0, 'BOS', 'DET', 3.0, 1, '{overlap_l}', '{def_l}')"
        )
        conn.execute(f"COPY poss TO '{poss_path}' (FORMAT PARQUET)")

    pbp_sha = sha256(pbp_path.read_bytes()).hexdigest()
    poss_sha = sha256(poss_path.read_bytes()).hexdigest()
    cap_dir = store / "captures" / "postgame_github" / "20261202T032201Z"
    cap_dir.mkdir(parents=True)
    manifest_file = cap_dir / "manifest.json"
    manifest_file.write_text(
        json.dumps(
            {
                "season_end_year": 2027,
                "entries": [
                    {
                        "key": "bentes_pbp_regular",
                        "ok": True,
                        "sha256": pbp_sha,
                        "object_relpath": "objects/bb/pbp.parquet",
                    },
                    {
                        "key": "bentes_possessions_regular",
                        "ok": True,
                        "sha256": poss_sha,
                        "object_relpath": "objects/bb/poss.parquet",
                    },
                ],
            }
        ),
        encoding="utf-8",
    )

    out = tmp_path / "out"
    m = build_live_2027_silver(store, out)
    assert m["accepted_games"] == 0
    assert m["quarantined_games"] == 1
    with duckdb.connect() as conn:
        reason = conn.execute(
            "SELECT reason FROM read_parquet(?)", [str(out / "game_reconciliation.parquet")]
        ).fetchone()
        assert reason == ("no_eligible_possessions",)

    # Tamper with Parquet and confirm SHA-256 check raises LiveSilverError.
    poss_path.write_bytes(b"tampered")
    with pytest.raises(LiveSilverError, match="SHA-256 mismatch"):
        build_live_2027_silver(store, out)
