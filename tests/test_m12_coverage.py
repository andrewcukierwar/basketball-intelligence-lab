"""Unit tests for the pure helpers in scripts/m12_coverage.py (#537 review)."""

import importlib.util
import math
from pathlib import Path

REPO = Path(__file__).parents[1]
spec = importlib.util.spec_from_file_location(
    "m12_coverage_script", REPO / "scripts" / "m12_coverage.py"
)
assert spec is not None and spec.loader is not None
m12_coverage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m12_coverage)


def test_season_label_and_bronze_build_mapping():
    assert m12_coverage.season_label(2021) == "2021-22"
    builds = m12_coverage.BRONZE_BUILD_BY_START_YEAR
    assert set(builds) == set(range(1996, 2003))
    assert builds[1996] == builds[2000] == "issue-491-two-rules-v4"
    assert builds[2001] == builds[2002] == "issue-53-two-rules-v1"


def test_measured_player_ids_treats_nan_and_null_as_unmeasured():
    rows = [
        {"player_id": "p1", "drives_36": 1.5},
        {"player_id": "p2", "drives_36": None},
        {"player_id": "p3", "drives_36": math.nan},
        {"player_id": "p4", "drives_36": None, "bio_age": 25.0},
    ]
    assert m12_coverage.measured_player_ids(rows, ("drives_36",)) == {"p1"}
    columns = m12_coverage.lagged_metric_columns(
        ["player_id", "drives_36", "bio_age", "contests_36", "source_season", "target_season"]
    )
    assert columns == ("drives_36",)


def test_bronze_accepted_games_require_quality_and_possession_exposure():
    stream_rows = [
        {"game_id": "0029600001", "quality": "accepted"},
        {"game_id": "0029600002", "quality": "quarantined"},
        {"game_id": "0029600003", "quality": "accepted"},
    ]
    accepted, quarantined = m12_coverage.bronze_accepted_games(
        stream_rows, {"0029600001", "0029600002"}
    )
    # 0003 is accepted-quality but has no possession exposure; 0002 is quarantined.
    assert accepted == {"0029600001"}
    assert quarantined == {"0029600002", "0029600003"}


def test_pregame_fields_used_exclude_postgame_and_coach_columns():
    assert "postgame_attendance" not in m12_coverage.PREGAME_FIELDS
    assert all("coach" not in field for field in m12_coverage.PREGAME_FIELDS)
