"""Revision-behavior measurement (#255). Synthetic fixtures only; no network."""

from __future__ import annotations

import csv
import gzip
import io
import json
import sys
import tarfile
from datetime import UTC, datetime
from pathlib import Path

import pytest

pytest.importorskip("duckdb")

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import revision_behavior as rb  # noqa: E402

SHOT_HEADER = [
    "GRID_TYPE", "GAME_ID", "GAME_EVENT_ID", "PLAYER_ID", "PLAYER_NAME", "TEAM_ID", "TEAM_NAME",
    "PERIOD", "MINUTES_REMAINING", "SECONDS_REMAINING", "EVENT_TYPE", "ACTION_TYPE", "SHOT_TYPE",
    "SHOT_ZONE_BASIC", "SHOT_ZONE_AREA", "SHOT_ZONE_RANGE", "SHOT_DISTANCE", "LOC_X", "LOC_Y",
    "SHOT_ATTEMPTED_FLAG", "SHOT_MADE_FLAG", "GAME_DATE", "HTM", "VTM",
]  # fmt: skip
END = datetime(2029, 1, 1, 3, 0, tzinfo=UTC)


def shot(event: str, player: str = "1", made: str = "0", x: str = "10") -> tuple[str, ...]:
    values = {c: "" for c in SHOT_HEADER}
    values.update(
        GAME_ID="29900001", GAME_EVENT_ID=event, PLAYER_ID=player, TEAM_ID="7", PERIOD="1",
        MINUTES_REMAINING="5", SECONDS_REMAINING="0", EVENT_TYPE="Made Shot" if made == "1"
        else "Missed Shot", SHOT_TYPE="2PT Field Goal", SHOT_MADE_FLAG=made, LOC_X=x, LOC_Y="0",
        SHOT_DISTANCE="1",
    )  # fmt: skip
    return tuple(values[c] for c in SHOT_HEADER)


def write_archive(path: Path, header: list[str], rows: list[tuple[str, ...]], mtime: int) -> Path:
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(header)
    writer.writerows(rows)
    data = buffer.getvalue().encode()
    with tarfile.open(path, "w:xz") as archive:
        info = tarfile.TarInfo(path.name.replace(".tar.xz", ".csv"))
        info.size, info.mtime = len(data), mtime
        archive.addfile(info, io.BytesIO(data))
    return path


def test_read_archive_groups_rows_and_reports_mtime(tmp_path: Path) -> None:
    stamp = int(datetime(2029, 1, 2, tzinfo=UTC).timestamp())
    rows = [shot("1"), shot("2"), (*shot("3")[:1], "0029900002", *shot("3")[2:])]
    path = write_archive(tmp_path / "shotdetail_2028.tar.xz", SHOT_HEADER, rows, stamp)
    mtime, header, games = rb.read_archive(path, "GAME_ID")
    assert mtime == datetime(2029, 1, 2, tzinfo=UTC)
    assert header == SHOT_HEADER
    assert sorted(games) == ["29900001", "29900002"]
    assert len(games["29900001"]) == 2


def test_version_transitions_count_changed_and_added_games() -> None:
    a = {"1": rb.digest([("x",)]), "2": rb.digest([("y",)])}
    b = {"1": rb.digest([("x",)]), "2": rb.digest([("z",)]), "3": rb.digest([("w",)])}
    (t,) = rb.version_transitions([("a", a), ("b", b)])
    assert (t["games_common"], t["games_changed"], t["games_added"], t["games_dropped"]) == (
        2,
        1,
        1,
        0,
    )
    assert t["changed_sample"] == ["2"]


def test_shot_change_classification_and_impact() -> None:
    h = SHOT_HEADER
    assert rb.classify_shot_change(h, shot("1", player="1"), shot("1", player="2")) == ["player"]
    renamed = tuple(
        "New Name" if c == "PLAYER_NAME" else v for c, v in zip(h, shot("1"), strict=True)
    )
    assert rb.classify_shot_change(h, shot("1"), renamed) == ["names"]
    assert rb.classify_shot_change(h, None, shot("1", made="1")) == ["added", "score"]
    assert rb.classify_shot_change(h, shot("1"), None) == ["removed"]
    assert rb.impact(["player"]) == {"score": False, "possession": False, "lineup": False}
    assert rb.impact(["added"])["possession"] and not rb.impact(["added"])["score"]
    assert rb.impact(["added", "score"])["score"]
    made = rb.classify_shot_change(h, shot("1"), shot("1", made="1"))
    assert "score" in made and rb.impact(made)["possession"]


def test_shot_revisions_bins_by_age_and_ignores_reordering() -> None:
    early = datetime(2029, 1, 1, 15, tzinfo=UTC)  # 12 h after END
    later = datetime(2029, 1, 20, tzinfo=UTC)
    v1 = {"29900001": [shot("1"), shot("2"), shot("3", x="5")], "29900002": [shot("9")]}
    v2 = {
        "29900001": [shot("2"), shot("1", player="8"), shot("3", x="6"), shot("4", made="1")],
        "29900002": [shot("9")],
        "29900003": [shot("1")],
    }
    report = rb.shot_revisions(
        iter([("a", early, SHOT_HEADER, v1), ("b", later, SHOT_HEADER, v2)]),
        {"29900001": END, "29900002": END},
    )
    (t,) = report["transitions"]
    assert t["games_common"] == 2
    assert t["games_with_shot_changes"] == 1
    assert t["shots_changed"] == 3
    assert t["changes_by_group"] == {"added": 1, "location": 1, "player": 1, "score": 1}
    bucket = t["by_age_at_earlier_capture"]["0-24h"]
    assert bucket["games"] == 2 and bucket["games_changed"] == 1
    assert bucket["score_changes"] == 1 and bucket["possession_changes"] == 1
    assert bucket["build_field_changes"] == 2  # the location change and the added shot
    assert {c["event"] for c in report["changes"]} == {"1", "3", "4"}
    assert rb.age_bin(None) == "unknown" and rb.age_bin(800) == ">=720h"


def test_bundle_time_reads_meta_time_as_eastern() -> None:
    summer = rb.bundle_time({"meta": {"time": "2026-04-12T23:20:21.2021Z"}})
    winter = rb.bundle_time({"meta": {"time": "2025-11-13T01:20:21.2021Z"}})
    assert summer == datetime(2026, 4, 13, 3, 20, 21, 202100, tzinfo=UTC)
    assert winter == datetime(2025, 11, 13, 6, 20, 21, 202100, tzinfo=UTC)
    assert rb.bundle_time({}) is None


def test_bundle_pairs_compare_two_captures(tmp_path: Path) -> None:
    columns = list(rb.crosswalk.V3_ARCHIVE_COLUMNS)
    action = {c: "" for c in columns} | {
        "actionNumber": "1",
        "actionId": "1",
        "period": "1",
        "scoreHome": "2",
        "scoreAway": "0",
    }
    payload = {
        "playbyplay": {
            "meta": {"time": "2029-01-01T00:00:00.000Z"},
            "game": {"gameId": "0029900001", "actions": [action]},
        }
    }
    (tmp_path / "0029900001.json.gz").write_bytes(gzip.compress(json.dumps(payload).encode()))
    row = tuple("29900001" if c == "gameId" else action[c] for c in columns)
    first = {"29900001": ("a", datetime(2029, 1, 2, tzinfo=UTC))}
    same = rb.bundle_pairs(
        sorted(tmp_path.glob("*.json.gz")), columns, {"29900001": [row]}, first, {"29900001": END}
    )
    assert same["games_identical"] == 1
    (game,) = same["per_game"]
    assert game["billmill_capture_age_h"] == pytest.approx(2.0)  # 00:00 Eastern = 05:00 UTC
    assert game["archive_capture_bound_age_h"] == pytest.approx(21.0)
    assert game["final_score_v3_billmill"] == ("2", "0")
    changed = tuple("4" if c == "scoreHome" else v for c, v in zip(columns, row, strict=True))
    differ = rb.bundle_pairs(
        sorted(tmp_path.glob("*.json.gz")),
        columns,
        {"29900001": [changed]},
        first,
        {"29900001": END},
    )
    assert differ["games_different"] == ["29900001"]
    assert differ["per_game"][0]["column_differences"] == {"scoreHome": 1}


LIVE_HEADER = ["gameId", "actionNumber", "period", "clock", "scoreHome", "scoreAway",
               "actionType", "subType", "shotResult", "description", "timeActual", "edited"]  # fmt: skip


def live(number: str, kind: str, sub: str, result: str, text: str) -> tuple[str, ...]:
    return ("29900001", number, "1", "PT08M15.00S", "2", "0", kind, sub, result, text,
            "2029-01-01T02:00:00Z", "2029-01-01T02:30:00Z")  # fmt: skip


def bentes(number: float, kind: str, sub: str, result: str | None, text: str) -> dict[str, object]:
    return {
        "game_id": "0029900001", "event_num": number, "period": 1.0, "clock": "08:15.00",
        "hs": 2.0, "vs": 0.0, "action_type": kind, "sub_type": sub, "shot_result": result,
        "description": text,
    }  # fmt: skip


def test_live_second_capture_excludes_known_bentes_transforms() -> None:
    games = {
        "29900001": [
            live("1", "substitution", "out", "", "SUB out: A"),
            live("2", "freethrow", "1 of 2", "Missed", "MISS B Free Throw 1 of 2"),
            live("3", "2pt", "Layup", "Made", "C Layup"),
        ]
    }
    rows = [
        bentes(1, "substitution", "sub", None, "A replaced by D"),
        bentes(2, "freethrow", "1 of 2", "Made", "B Free Throw 1 of 2 (1 PTS)"),
        bentes(3, "2pt", "Layup", "Made", "C Layup"),
        bentes(9999, "period", "end", None, "Last possession of quarter"),
    ]
    report = rb.live_second_capture(LIVE_HEADER, games, rows)
    assert report["matched_actions"] == 3
    assert report["bentes_synthetic_rows"] == 1
    assert report["field_differences"] == {"description": 1, "shotResult": 1}
    (diff,) = report["semantic_differences"]
    assert (diff["action"], diff["field"], diff["archive"], diff["bentes"]) == (
        "2",
        "shotResult",
        "Missed",
        "Made",
    )


def test_livedata_censoring_groups_edit_lags_by_capture_age() -> None:
    times = {
        "1": {"end": END, "last_edited": END.replace(hour=5)},
        "2": {"end": END, "last_edited": END.replace(hour=3, minute=30)},
    }
    first = {
        "1": ("a", END.replace(hour=13)),
        "2": ("b", datetime(2029, 2, 1, tzinfo=UTC)),
    }
    groups = rb.livedata_censoring(times, first)
    assert groups["0-24h"] == {
        "games": 1,
        "max_edit_lag_h": 2.0,
        "games_edit_lag_over_1h": 1,
        "games_edit_lag_over_3h": 0,
    }
    assert groups[">=720h"]["max_edit_lag_h"] == 0.5
