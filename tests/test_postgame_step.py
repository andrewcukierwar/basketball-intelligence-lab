from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

pytest.importorskip("pyarrow")

import pyarrow.parquet as pq

from bil.live import postgame_step
from bil.models.m12_game_attribution import BUCKETS
from bil.site import profiles


def test_the_first_nights_have_little_to_check(tmp_path: Path) -> None:
    assert postgame_step.checks([], []) == {}
    postgame_step.save([], tmp_path / "none.parquet")
    assert profiles.happened([], pq.read_table(tmp_path / "none.parquet").to_pylist()) == {}
    wanted = {f"postgame_{w}_{k}" for w in ("points", "wpa") for k in profiles.COMPONENTS}
    assert wanted <= set(pq.read_schema(tmp_path / "none.parquet").names)


def test_a_few_shots_are_enough() -> None:
    buckets = {b: (0.0, 0.0) for b in BUCKETS} | {BUCKETS[0]: (-1.5, 0.0)}
    game = SimpleNamespace(margin=4, buckets=buckets, total=lambda i: (4.0, 0.5)[i])
    few = cast(Any, [game])
    assert "largest_calibration_gap" not in postgame_step.checks(few, [("g", 1, 2, 0.5, True)] * 9)
    made = postgame_step.checks(few, [("g", 1, 2, 0.5, True)] * 12)
    assert made["unallocated_points"] == 1.5
    assert made["largest_calibration_gap"] == 1.0
    assert made["largest_points_gap"] == made["largest_win_gap"] == 0.0
