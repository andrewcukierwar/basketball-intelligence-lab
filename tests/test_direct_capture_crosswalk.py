"""Direct-capture crosswalk rehearsal (#214). Synthetic fixtures only; no network."""

from __future__ import annotations

import csv
import gzip
import io
import json
import sys
import tarfile
from pathlib import Path

import pytest

duckdb = pytest.importorskip("duckdb")

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import direct_capture_crosswalk as x  # noqa: E402

from bil.data.pilot_v3_events import LIVE_FIELDS, V3_FIELDS  # noqa: E402

GAME = "0029900001"  # synthetic


def _archive(path: Path, rows: list[dict[str, str]], columns: tuple[str, ...]) -> Path:
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=columns)
    writer.writeheader()
    writer.writerows(rows)
    data = buffer.getvalue().encode()
    with tarfile.open(path, "w:xz") as archive:
        info = tarfile.TarInfo(path.name.replace(".tar.xz", ".csv"))
        info.size = len(data)
        archive.addfile(info, io.BytesIO(data))
    return path


def _v3_action(number: int, **fields: object) -> dict[str, object]:
    base: dict[str, object] = {
        "actionNumber": number,
        "clock": "PT11M26.00S",
        "period": 1,
        "teamId": 1610612745,
        "teamTricode": "HOU",
        "personId": 1631095,
        "playerName": "Smith Jr.",
        "playerNameI": "J. Smith Jr.",
        "xLegacy": 0,
        "yLegacy": 0,
        "shotDistance": 0,
        "shotResult": "",
        "isFieldGoal": 0,
        "scoreHome": "",
        "scoreAway": "",
        "pointsTotal": 0,
        "location": "v",
        "description": "Smith Jr. S.FOUL (P1.T1)",
        "actionType": "Foul",
        "subType": "Shooting",
        "videoAvailable": 1,
        "shotValue": 0,
        "actionId": number,
    }
    return base | fields


def _pbp() -> dict[str, object]:
    return {
        "game": {
            "gameId": GAME,
            "videoAvailable": 1,
            "actions": [
                _v3_action(2, actionType="period", subType="start", teamId=0, personId=0),
                _v3_action(12),
            ],
        }
    }


def _box() -> dict[str, object]:
    def player(person: int, minutes: str, plus_minus: float) -> dict[str, object]:
        return {
            "personId": person,
            "statistics": {
                "minutes": minutes,
                "plusMinusPoints": plus_minus,
                "freeThrowsMade": 1,
                "freeThrowsAttempted": 2,
                "points": 3,
            },
        }

    return {
        "boxScoreTraditional": {
            "gameId": GAME,
            "homeTeamId": 1,
            "awayTeamId": 2,
            "homeTeam": {"teamId": 1, "players": [player(11, "45:15", 2.0), player(12, "", 0.0)]},
            "awayTeam": {"teamId": 2, "players": [player(21, "30:00", -2.0)]},
        }
    }


def test_values_take_the_archive_text_forms() -> None:
    assert x.text(None) == ""
    assert x.text(False) == "FALSE"
    assert x.text(["pointsinthepaint", "2ndchance"]) == "pointsinthepaint, 2ndchance"
    assert x.text([1631096, 1641717]) == "1631096, 1641717"
    assert x.text(7.49) == "7.49"
    assert x.archive_game_id("0022500001") == "22500001"


def test_v3_rows_use_the_archive_columns_and_game_id() -> None:
    rows = x.v3_rows(_pbp())
    assert [tuple(r) for r in rows] == [x.V3_ARCHIVE_COLUMNS] * 2
    assert rows[1]["gameId"] == "29900001"
    assert rows[1]["teamId"] == "1610612745"
    assert set(V3_FIELDS) <= set(x.V3_ARCHIVE_COLUMNS)


def test_live_rows_flatten_lists_and_booleans() -> None:
    payload = {
        "game": {
            "gameId": GAME,
            "actions": [
                {
                    "actionNumber": 18,
                    "qualifiers": ["pointsinthepaint"],
                    "personIdsFilter": [1631096, 1641717],
                    "isTargetScoreLastPeriod": False,
                    "assistPersonId": 1641717,
                }
            ],
        }
    }
    (row,) = x.live_rows(payload)
    assert row["qualifiers"] == "pointsinthepaint"
    assert row["personIdsFilter"] == "1631096, 1641717"
    assert row["isTargetScoreLastPeriod"] == "FALSE"
    assert row["stealPersonId"] == ""  # absent in the response, empty in the archive
    assert set(LIVE_FIELDS) <= set(x.LIVE_ARCHIVE_COLUMNS)


def test_compare_rows_counts_field_and_key_differences() -> None:
    direct = x.v3_rows(_pbp())
    archived = [dict(r) for r in direct]
    archived[1]["shotDistance"] = "0.0"  # numerically equal
    archived[1]["description"] = "changed"
    archived.append({**archived[0], "actionId": "99"})
    result = x.compare_rows(direct, archived, x.V3_ARCHIVE_COLUMNS)
    assert (result["direct_rows"], result["archive_rows"]) == (2, 3)
    assert result["matched_rows"] == 2
    assert result["rows_identical_numeric"] == 1
    assert result["rows_identical_text"] == 1
    assert result["only_archive"] == 1
    assert result["column_mismatches"] == {"description": 1}
    assert result["column_text_differences"] == {"description": 1, "shotDistance": 1}
    assert result["ordered_lists_identical_text"] is False


def test_compare_rows_keeps_paired_actions_that_share_an_action_number() -> None:
    # V3 gives a turnover and its steal one actionNumber and two actionIds.
    payload = _pbp()
    actions = payload["game"]["actions"]  # type: ignore[index]
    actions.append(_v3_action(12, actionId=13, actionType="Turnover", subType="Bad Pass"))
    direct = x.v3_rows(payload)
    archived = [dict(r) for r in direct]
    archived[2]["subType"] = "Lost Ball"  # the second row of the pair differs
    result = x.compare_rows(direct, archived, x.V3_ARCHIVE_COLUMNS)
    assert (result["direct_rows"], result["archive_rows"], result["matched_rows"]) == (3, 3, 3)
    assert result["repeated_keys_direct"] == 0
    assert result["column_mismatches"] == {"subType": 1}
    # Keyed on actionNumber, the pair collapses to one key and is counted, not overwritten.
    by_number = x.compare_rows(direct, archived, x.V3_ARCHIVE_COLUMNS, key="actionNumber")
    assert by_number["repeated_keys_direct"] == 1 and by_number["matched_rows"] == 2


def test_numerically_equal_text_is_reported_separately() -> None:
    direct = x.v3_rows(_pbp())
    archived = [dict(r) for r in direct]
    archived[0]["shotDistance"] = "0.0"
    result = x.compare_rows(direct, archived, x.V3_ARCHIVE_COLUMNS)
    assert result["rows_identical_numeric"] == 2
    assert result["rows_identical_text"] == 1
    assert result["column_mismatches"] == {}
    assert result["column_text_differences"] == {"shotDistance": 1}


def test_field_gaps_of_a_route_without_live_data() -> None:
    gaps = x.adapter_field_gaps(
        {
            "v3": x.V3_ARCHIVE_COLUMNS,
            "shot": ("GAME_ID", "TEAM_ID", "GAME_EVENT_ID", "LOC_X", "LOC_Y", "SHOT_DISTANCE"),
            "player_box": x.PLAYER_BOX_FIELDS,
            "team_box": ("game_id", "team_id", "opp_team_id", "home", "pts"),
        }
    )
    assert gaps["v3"] == [] and gaps["shot"] == [] and gaps["player_box"] == []
    assert gaps["live"] == list(LIVE_FIELDS)
    assert gaps["team_box"] == ["game_date"]


def test_box_minutes_and_players() -> None:
    assert x.minutes("45:15") == pytest.approx(45.25)
    assert x.minutes("") == 0.0
    players = x.player_box(_box())
    assert players[11]["team_id"] == 1 and players[21]["plus_minus"] == -2.0


def test_rehearse_compares_a_bundle_with_the_archive_and_logs(tmp_path: Path) -> None:
    bundle = tmp_path / f"{GAME}.json.gz"
    bundle.write_bytes(
        gzip.compress(json.dumps({"playbyplay": _pbp(), "boxscore": _box()}).encode())
    )
    archive = _archive(tmp_path / "nbastatsv3_1999.tar.xz", x.v3_rows(_pbp()), x.V3_ARCHIVE_COLUMNS)
    logs = tmp_path / "player_game_logs.parquet"
    with duckdb.connect() as con:
        con.execute(
            "copy (select * from (values "
            f"('{GAME}', 11, 1, 45.25, 2, 1, 2, 3), ('{GAME}', 21, 2, 30.0, -1, 1, 2, 3)"
            ") t(game_id, player_id, team_id, min, plus_minus, ftm, fta, pts)) "
            f"to '{logs}'"
        )
    report = x.rehearse([bundle], archive, logs)
    assert report["v3"]["rows_identical_text"] == 2
    assert report["v3"]["ordered_lists_identical_text"] is True
    # Player 12 did not play, so only two appearances; player 21's plus-minus differs.
    assert report["player_box"]["matched"] == 2
    assert report["player_box"]["field_mismatches"] == {"plus_minus": 1}


def test_player_box_counts_appearances_on_one_side_only(tmp_path: Path) -> None:
    logs = tmp_path / "player_game_logs.parquet"
    with duckdb.connect() as con:
        con.execute(
            "copy (select * from (values "
            f"('{GAME}', 11, 1, 45.25, 2, 1, 2, 3), ('{GAME}', 31, 2, 5.0, 0, 0, 0, 0)"
            ") t(game_id, player_id, team_id, min, plus_minus, ftm, fta, pts)) "
            f"to '{logs}'"
        )
    report = x.compare_player_box({GAME: x.player_box(_box())}, logs)
    assert report["matched"] == 1
    assert report["only_box"] == 1  # player 21 played but has no log row
    assert report["only_logs"] == 1  # player 31 has a log row but is not in the box
    assert report["field_mismatches"] == {}


def test_load_bundle_accepts_raw_endpoint_responses(tmp_path: Path) -> None:
    pbp = tmp_path / "playbyplayv3.json"
    pbp.write_text(json.dumps(_pbp()))
    box = tmp_path / "boxscore.json.gz"
    box.write_bytes(gzip.compress(json.dumps(_box()).encode()))
    assert x.load_bundle(pbp) == (_pbp(), None)
    assert x.load_bundle(box) == (None, _box())


def test_shots_compare_v3_legacy_fields_and_derived_distance(tmp_path: Path) -> None:
    v3 = [
        {
            **{c: "" for c in x.V3_ARCHIVE_COLUMNS},
            "gameId": "29900001",
            "actionNumber": "7",
            "isFieldGoal": "1",
            "teamId": "5",
            "xLegacy": "175",
            "yLegacy": "202",
            "shotDistance": "27",
        },
        {
            **{c: "" for c in x.V3_ARCHIVE_COLUMNS},
            "gameId": "29900001",
            "actionNumber": "8",
            "isFieldGoal": "0",
        },
    ]
    columns = ("GAME_ID", "GAME_EVENT_ID", "TEAM_ID", "LOC_X", "LOC_Y", "SHOT_DISTANCE")
    shots = [
        {
            "GAME_ID": "29900001",
            "GAME_EVENT_ID": "7",
            "TEAM_ID": "5",
            "LOC_X": "175",
            "LOC_Y": "202",
            "SHOT_DISTANCE": "26",
        },
    ]
    report = x.compare_shots(
        _archive(tmp_path / "nbastatsv3_1999.tar.xz", v3, x.V3_ARCHIVE_COLUMNS),
        _archive(tmp_path / "shotdetail_1999.tar.xz", shots, columns),
    )
    assert report["matched"] == 1 and report["v3_field_goals"] == 1
    assert report["field_mismatches"] == {"SHOT_DISTANCE": 1}
    assert report["shot_distance_equals_floor_of_legacy_hypot"] == 1


def test_edit_lags_measure_corrections_after_the_last_action() -> None:
    rows = [
        {"gameId": "1", "timeActual": "2025-10-21T23:43:24.700Z", "edited": "2025-10-21T23:43:24Z"},
        {"gameId": "1", "timeActual": "2025-10-22T02:00:00.000Z", "edited": "2025-10-22T04:00:00Z"},
        {"gameId": "2", "timeActual": "2025-10-22T02:00:00.000Z", "edited": "2025-10-22T02:30:00Z"},
        {"gameId": "2", "timeActual": "", "edited": ""},
    ]
    report = x.edit_lags(rows)
    assert report["games"] == 2
    assert report["max_h"] == 2.0
    assert report["games_with_lag_over_h"]["1"] == 1
    assert x.edit_lags([])["games"] == 0
