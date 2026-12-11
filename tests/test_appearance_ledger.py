"""Regression tests for receipt-backed final-box classification and reconciliation."""

from __future__ import annotations

import json
from hashlib import sha256
from pathlib import Path

import duckdb
import pytest

from bil.data.appearance_ledger import box_appearance, load_appearance_evidence
from bil.data.local_capture import write_immutable_object


def test_explicit_final_box_evidence_and_ambiguous_reasons():
    def classify(reason: str, *, dnp: bool | None = True, played: bool = False):
        return box_appearance(
            reconciled_played=played,
            did_not_play=dnp,
            minutes=None if dnp else 0.0,
            reason=reason,
        )

    assert classify("COACH’S DECISION") == ("dnp_cd", "unknown")
    assert classify("RIGHT SOLEUS STRAIN") == ("inactive_injured", "minor_soft_tissue")
    assert classify("SUSPENDED BY LEAGUE") == ("unknown", "personal_suspension")
    assert classify("COACH'S DECISION", dnp=False, played=True) == ("played", "unknown")
    assert classify("COACH'S DECISION", dnp=False) == ("unknown", "unknown")
    with pytest.raises(ValueError, match="conflicts"):
        classify("COACH'S DECISION", played=True)


def test_appearance_ledger_reconciles_pins_and_keeps_rounded_zero_minute_players(tmp_path: Path):
    store = tmp_path / "store"
    crosswalk = tmp_path / "crosswalk"
    crosswalk.mkdir()
    pbox = tmp_path / "box.parquet"
    with duckdb.connect() as db:
        db.execute(
            """copy (select 101 as game_id, 2 as season_type, date '2026-11-05' as game_date,
                         2 as team_id, 31 as athlete_id, false as did_not_play,
                         'COACH''S DECISION' as reason, false as starter, 0.0 as minutes
                     union all select 101, 2, date '2026-11-05', 2, 32, true, 'ILLNESS', false, null
                     union all select 101, 2, date '2026-11-05', 13, 33, true, 'REST', false, null
                     union all select 102, 2, date '2026-11-06', 2, 31, false, '', false, 28.0)
               to ? (format parquet)""",
            [str(pbox)],
        )
        tables = {
            "game_crosswalk": """select '0022600001' as nba_game_id, '101' as espn_game_id,
                date '2026-11-05' as game_date, true as admitted, 'exact' as match_status,
                '2' as espn_home_team_id, '13' as espn_away_team_id,
                '1610612738' as home_team_id, '1610612747' as away_team_id""",
            "player_crosswalk": """select '31' as espn_athlete_id, '101' as nba_player_id,
                'exact' as match_status union all select '32', '102', 'exact'""",
            "player_game_logs": """select '0022600001' as game_id, '101' as player_id,
                '1610612738' as team_id, 0.0 as min""",
        }
        outputs = {}
        for table, query in tables.items():
            file = crosswalk / f"{table}.parquet"
            db.execute(f"copy ({query}) to ? (format parquet)", [str(file)])
            outputs[file.name] = {"sha256": sha256(file.read_bytes()).hexdigest()}

    digest, path, _ = write_immutable_object(store, pbox.read_bytes(), ext="parquet")
    receipt = store / "postgame.json"
    receipt.write_text(
        json.dumps(
            {
                "job": "postgame_github",
                "season_end_year": 2027,
                "entries": [
                    {
                        "key": "sdv_espn_player_box",
                        "ok": True,
                        "sha256": digest,
                        "object_relpath": str(path.relative_to(store)),
                        "observed_utc": "2026-11-06T08:00:00Z",
                    }
                ],
            }
        )
    )
    metadata = {
        "issue": "#303",
        "season_end_year": 2027,
        "built_utc": "2026-11-06T10:00:00Z",
        "inputs": {"sdv_espn_player_box": {"sha256": digest}},
        "outputs": outputs,
    }
    manifest = crosswalk / "crosswalk_manifest.json"
    manifest.write_text(json.dumps(metadata))
    rows, summary = load_appearance_evidence(store, receipt, crosswalk)
    assert [(r["status"], r["minutes"]) for r in rows] == [
        ("played", 0.0),
        ("inactive_injured", 0.0),
    ]
    assert all(r["available_at"] == "2026-11-06T10:00:00+00:00" for r in rows)
    assert summary["regular_espn_box_games"] == 2 and summary["games_with_appearances"] == 1
    assert summary["excluded_player_rows"] == {"unmapped_athlete": 1}

    metadata["inputs"]["sdv_espn_player_box"]["sha256"] = "0" * 64
    manifest.write_text(json.dumps(metadata))
    with pytest.raises(ValueError, match="exact ESPN player box bytes"):
        load_appearance_evidence(store, receipt, crosswalk)
