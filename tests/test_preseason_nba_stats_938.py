"""Offline tests for official NBA Stats preseason box-score builder (#938)."""

from __future__ import annotations

import json
from pathlib import Path

import pyarrow as pa  # type: ignore[import-untyped]
import pyarrow.parquet as pq  # type: ignore[import-untyped]

from bil.data import preseason_nba_stats_938 as pre
from bil.data.local_capture import write_immutable_object


def _sample_payload() -> bytes:
    headers = [
        "SEASON_ID", "PLAYER_ID", "PLAYER_NAME", "TEAM_ID", "TEAM_ABBREVIATION",
        "TEAM_NAME", "GAME_ID", "GAME_DATE", "MATCHUP", "WL", "MIN",
        "FGM", "FGA", "FG3M", "FG3A", "FTM", "FTA", "OREB", "DREB",
        "AST", "STL", "BLK", "TOV", "PF", "PTS", "PLUS_MINUS",
    ]  # fmt: skip
    rows = [
        [
            "12019",
            2544,
            "LeBron James",
            1610612747,
            "LAL",
            "Los Angeles Lakers",
            "0011900001",
            "2019-10-05",
            "LAL @ GSW",
            "W",
            18,
            5,
            10,
            1,
            3,
            4,
            5,
            1,
            7,
            8,
            1,
            0,
            2,
            1,
            15,
            9.0,
        ],
        # Non-NBA exhibition opponent must be excluded.
        [
            "12019",
            999999,
            "Guest Player",
            12345,
            "MAC",
            "Maccabi",
            "0011900002",
            "2019-10-06",
            "MAC @ LAL",
            "L",
            20,
            2,
            5,
            0,
            1,
            0,
            0,
            0,
            2,
            1,
            0,
            0,
            1,
            2,
            4,
            -10.0,
        ],
    ]
    return json.dumps(
        {"resultSets": [{"name": "LeagueGameLog", "headers": headers, "rowSet": rows}]}
    ).encode()


def test_validate_parse_and_build(tmp_path: Path) -> None:
    raw = _sample_payload()
    assert pre.validate_preseason_payload(raw) == (True, None)
    assert pre.validate_preseason_payload(b"{}")[0] is False

    store = tmp_path / "store"
    digest, _, _ = write_immutable_object(store, raw)
    cap_dir = store / "captures" / "20261226T000000Z"
    cap_dir.mkdir(parents=True)
    (cap_dir / "observations.jsonl").write_text(
        json.dumps({"key": "preseason_P_2019-20", "season_end": 2020, "ok": True, "sha256": digest})
        + "\n",
        encoding="utf-8",
    )

    ref_box = tmp_path / "ref_box.parquet"
    schema = pa.schema(
        [
            ("game_id", pa.string()),
            ("season_end", pa.int64()),
            ("side", pa.string()),
            ("team_id", pa.int64()),
            ("player_id", pa.int64()),
            ("player", pa.string()),
            ("position", pa.string()),
            ("comment", pa.string()),
            ("played_ms", pa.int64()),
            ("field_goals_made", pa.int64()),
            ("field_goals_attempted", pa.int64()),
            ("threes_made", pa.int64()),
            ("threes_attempted", pa.int64()),
            ("free_throws_made", pa.int64()),
            ("free_throws_attempted", pa.int64()),
            ("offensive_rebounds", pa.int64()),
            ("defensive_rebounds", pa.int64()),
            ("assists", pa.int64()),
            ("steals", pa.int64()),
            ("blocks", pa.int64()),
            ("turnovers", pa.int64()),
            ("fouls", pa.int64()),
            ("points", pa.int64()),
            ("plus_minus", pa.float64()),
        ]
    )
    pq.write_table(pa.Table.from_pylist([], schema=schema), ref_box)

    out = tmp_path / "out"
    manifest = pre.build(store, ref_box, out)
    assert manifest["rows"] == 1
    assert manifest["rows_by_season"] == {2020: 1}
    assert manifest["unique_games_by_season"] == {2020: 1}
    table = pq.read_table(out / "box.parquet").to_pylist()
    assert len(table) == 1
    row = table[0]
    assert row["game_id"] == "0011900001"
    assert row["side"] == "away"
    assert row["played_ms"] == 1_080_000
    assert row["points"] == 15 and row["plus_minus"] == 9.0
    game_rows = pq.read_table(out / "game.parquet").to_pylist()
    assert game_rows == [{"game_id": "0011900001", "game_date": "2019-10-05"}]


def test_validator_rejects_missing_headers_and_parser_rejects_duplicates() -> None:
    import pytest

    missing_hdr = json.dumps(
        {
            "resultSets": [
                {
                    "name": "LeagueGameLog",
                    "headers": ["TEAM_ID", "GAME_ID", "PLAYER_ID"],
                    "rowSet": [[1610612747, "0011900001", 2544]],
                }
            ]
        }
    ).encode()
    ok, err = pre.validate_preseason_payload(missing_hdr)
    assert not ok and err is not None and "missing required headers" in err

    dup_payload = json.loads(_sample_payload())
    dup_payload["resultSets"][0]["rowSet"].append(dup_payload["resultSets"][0]["rowSet"][0])
    with pytest.raises(ValueError, match="duplicate player-game row"):
        pre.parse_season_rows(dup_payload, 2020)
