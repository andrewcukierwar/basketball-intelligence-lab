"""Offline unit tests for #219/#167 Mac mini local_capture -> silver-tier bridge."""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path

import duckdb
import pytest

from bil.data.live_silver_bridge import (
    CDNNBA_HEADERS,
    SilverBridgeError,
    build_silver_from_local_capture,
    parse_iso_minutes,
)
from bil.data.local_capture import (
    CDN_BOX_TEMPLATE,
    CDN_PBP_TEMPLATE,
    FetchResponse,
    PoliteClient,
    object_path,
    run_postgame_capture,
)


def _sample_pbp(game_id: str) -> bytes:
    return json.dumps(
        {
            "game": {
                "gameId": game_id,
                "actions": [
                    {
                        "actionNumber": 1,
                        "clock": "PT12M00.00S",
                        "period": 1,
                        "actionType": "period",
                        "subType": "start",
                        "scoreHome": "0",
                        "scoreAway": "0",
                        "description": "Start of 1st Period",
                    },
                    {
                        "actionNumber": 2,
                        "clock": "PT11M45.00S",
                        "period": 1,
                        "actionType": "2pt",
                        "subType": "Jump Shot",
                        "personId": 1001,
                        "teamId": 1610612738,
                        "scoreHome": "2",
                        "scoreAway": "0",
                        "description": "Tatum 15' Jump Shot (2 PTS)",
                        "assistPersonId": 1002,
                        "qualifiers": ["2ndchance"],
                    },
                ],
            }
        }
    ).encode("utf-8")


def _sample_box(game_id: str) -> bytes:
    return json.dumps(
        {
            "game": {
                "gameId": game_id,
                "gameStatus": 3,
                "gameTimeUTC": "2026-12-01T00:30:00Z",
                "gameEt": "2026-11-30T19:30:00-05:00",
                "homeTeam": {
                    "teamId": 1610612738,
                    "score": 112,
                    "statistics": {
                        "minutes": "PT240M00.00S",
                        "fieldGoalsMade": 42,
                        "fieldGoalsAttempted": 88,
                        "fieldGoalsPercentage": 0.477,
                        "threePointersMade": 14,
                        "threePointersAttempted": 36,
                        "threePointersPercentage": 0.389,
                        "freeThrowsMade": 14,
                        "freeThrowsAttempted": 18,
                        "freeThrowsPercentage": 0.778,
                        "reboundsOffensive": 10,
                        "reboundsDefensive": 35,
                        "reboundsTotal": 45,
                        "assists": 26,
                        "turnoversTotal": 12,
                        "steals": 8,
                        "blocks": 5,
                        "blocksReceived": 3,
                        "foulsPersonal": 18,
                        "foulsDrawn": 20,
                        "points": 112,
                    },
                    "players": [
                        {
                            "personId": 1001,
                            "played": "1",
                            "statistics": {
                                "minutes": "PT36M30.00S",
                                "fieldGoalsMade": 10,
                                "fieldGoalsAttempted": 20,
                                "points": 28,
                                "plusMinusPoints": 10,
                                "reboundsTotal": 8,
                                "assists": 6,
                            },
                        },
                        {
                            "personId": 1099,
                            "played": "0",
                            "statistics": {"minutes": "PT00M00.00S"},
                        },
                    ],
                },
                "awayTeam": {
                    "teamId": 1610612747,
                    "score": 104,
                    "statistics": {
                        "minutes": "PT240M00.00S",
                        "points": 104,
                    },
                    "players": [
                        {
                            "personId": 2001,
                            "played": "1",
                            "statistics": {
                                "minutes": "PT38M00.00S",
                                "points": 25,
                                "plusMinusPoints": -8,
                            },
                        }
                    ],
                },
            }
        }
    ).encode("utf-8")


def test_parse_iso_minutes() -> None:
    assert parse_iso_minutes("PT34M30.00S") == pytest.approx(34.5)
    assert parse_iso_minutes("PT240M00.00S") == pytest.approx(240.0)
    assert parse_iso_minutes("PT01H05M00S") == pytest.approx(65.0)
    assert parse_iso_minutes("12:30") == pytest.approx(12.5)
    assert parse_iso_minutes("") == 0.0
    for bad in ("not-a-duration", "PT", "aa:bb", "-5:00", True, -1.0, float("nan"), float("inf")):
        with pytest.raises(SilverBridgeError):
            parse_iso_minutes(bad)


def test_build_silver_from_local_capture_roundtrip(tmp_path: Path) -> None:
    store = tmp_path / "store"
    out = tmp_path / "silver_out"
    gid = "0022600301"

    fixtures = {
        CDN_PBP_TEMPLATE.format(game_id=gid): _sample_pbp(gid),
        CDN_BOX_TEMPLATE.format(game_id=gid): _sample_box(gid),
    }

    def fake_fetch(url: str, headers: Mapping[str, str], timeout: int) -> FetchResponse:
        return FetchResponse(200, fixtures[url], {}, url)

    client = PoliteClient(fetcher=fake_fetch, min_interval=0.0, jitter=0.0, max_retries=1)
    run_postgame_capture(
        store,
        client=client,
        now_fn=lambda: datetime(2026, 12, 1, 8, 30, tzinfo=UTC),
        explicit_game_ids=[gid],
    )

    manifest = build_silver_from_local_capture(store, out, season=2026)
    assert manifest["tier"] == "silver_preliminary"
    assert manifest["games"] == 1
    assert manifest["outputs"]["player_game_logs.parquet"]["rows"] == 2  # DNP 1099 excluded
    assert manifest["outputs"]["team_game_logs.parquet"]["rows"] == 2
    assert manifest["outputs"]["cdnnba_live_2026.csv"]["rows"] == 2
    assert manifest["outputs"]["live_actions.parquet"]["rows"] == 2

    with duckdb.connect() as conn:
        p_rows = conn.execute(
            "SELECT season, player_id, team_id, home, win, min, pts, plus_minus "
            "FROM read_parquet(?) ORDER BY player_id",
            [str(out / "player_game_logs.parquet")],
        ).fetchall()
        assert p_rows == [
            (2027, "1001", "1610612738", True, True, 36.5, 28, 10),
            (2027, "2001", "1610612747", False, False, 38.0, 25, -8),
        ]
        t_rows = conn.execute(
            "SELECT season, team_id, home, win, min, pts, plus_minus "
            "FROM read_parquet(?) ORDER BY team_id",
            [str(out / "team_game_logs.parquet")],
        ).fetchall()
        assert t_rows == [
            (2027, "1610612738", True, True, 48.0, 112, 8),
            (2027, "1610612747", False, False, 48.0, 104, -8),
        ]
        act_cols = [
            r[0]
            for r in conn.execute(
                "DESCRIBE SELECT * FROM read_parquet(?)",
                [str(out / "live_actions.parquet")],
            ).fetchall()
        ]
        assert tuple(act_cols) == CDNNBA_HEADERS


def test_build_silver_empty_season_and_quoted_path(tmp_path: Path) -> None:
    store = tmp_path / "empty_store"
    out = tmp_path / "out'quoted"
    manifest = build_silver_from_local_capture(store, out, season=2026)
    assert manifest["games"] == 0
    assert manifest["outputs"]["player_game_logs.parquet"]["rows"] == 0
    assert (out / "silver_manifest.json").exists()


def test_extract_rejects_mismatched_game_id() -> None:
    from bil.data.live_silver_bridge import extract_boxscore_rows, extract_cdnnba_rows

    box = json.loads(_sample_box("0022600301"))
    pbp = json.loads(_sample_pbp("0022600301"))
    with pytest.raises(SilverBridgeError, match="gameId"):
        extract_boxscore_rows(box, expected_game_id="0022600399")
    with pytest.raises(SilverBridgeError, match="gameId"):
        extract_cdnnba_rows(pbp, expected_game_id="0022600399")


def test_build_silver_detects_corrupted_local_capture_object(tmp_path: Path) -> None:
    store = tmp_path / "store"
    out = tmp_path / "silver_out"
    gid = "0022600301"

    fixtures = {
        CDN_PBP_TEMPLATE.format(game_id=gid): _sample_pbp(gid),
        CDN_BOX_TEMPLATE.format(game_id=gid): _sample_box(gid),
    }

    def fake_fetch(url: str, headers: Mapping[str, str], timeout: int) -> FetchResponse:
        return FetchResponse(200, fixtures[url], {}, url)

    client = PoliteClient(fetcher=fake_fetch, min_interval=0.0, jitter=0.0, max_retries=1)
    run_postgame_capture(
        store,
        client=client,
        now_fn=lambda: datetime(2026, 12, 1, 8, 30, tzinfo=UTC),
        explicit_game_ids=[gid],
    )

    finalized = json.loads((store / "state" / "finalized_games.json").read_text(encoding="utf-8"))
    obj = object_path(store, finalized[gid]["pbp_sha256"])
    obj.chmod(0o644)
    obj.write_bytes(b'{"tampered": true}')

    with pytest.raises(SilverBridgeError, match="SHA-256 mismatch"):
        build_silver_from_local_capture(store, out, season=2026)
