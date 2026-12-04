"""Leak tests for the schema-only LEBRON capture manifests (ADR-0052, #322)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import capture_lebron_static as static  # noqa: E402
from lebron_capture_common import safe_columns, season_counts  # noqa: E402


def dump(value: object) -> bytes:
    return json.dumps(value).encode()


def test_uniform_identifier_fields_are_emitted_without_values() -> None:
    players = [{"nba_id": 1, "lebron": 9.87}, {"nba_id": 2, "lebron": 1.23}]
    result = static.schema(dump({"season": "2020-21", "players": players}))
    assert result == {
        "json": True,
        "season_label": "2020-21",
        "players": 2,
        "fields": ["lebron", "nba_id"],
    }
    assert "9.87" not in json.dumps(result)


def test_player_keyed_records_collapse_to_a_count() -> None:
    keyed = [{"jamesle01": {"lebron": 5.1}}, {"curryst01": {"lebron": 6.0}}]
    result = static.schema(dump({"season": "2020-21", "players": keyed}))
    assert result["field_count"] == 2 and "fields" not in result
    names = [{"lebron_james": 5.1, "stephen_curry": 6.0}]
    result = static.schema(dump({"players": names}))
    assert "fields" not in result and "lebron_james" not in json.dumps(result)


def test_too_many_or_bad_keys_collapse() -> None:
    wide = [{f"k{i}": i for i in range(41)}] * 2
    assert "fields" not in static.schema(dump({"players": wide}))
    bad = [{"Bad Key": 1}, {"Bad Key": 2}]
    assert "fields" not in static.schema(dump({"players": bad}))


def test_non_json_and_bad_season_label() -> None:
    assert static.schema(b"<!doctype html><html></html>") == {"json": False}
    result = static.schema(dump({"season": "9.87", "players": [{"a": 1}, {"a": 2}]}))
    assert result["season_label"] is None


def test_seasons_range() -> None:
    assert static.seasons(2026)[0] == "2009-10"
    assert static.seasons(2026)[-1] == "2026-27"


def test_common_helpers_never_emit_data_rows() -> None:
    assert safe_columns(["A", "2019-20", "9.9"]) == {"column_count": 3}
    assert safe_columns(["Player", "Season"], all_th=False) == {"column_count": 2}
    assert season_counts(["Season"], [["2019-20"], ["9.9"], ["LeBron"]]) == {
        "2019-20": 1,
        "other": 2,
    }
