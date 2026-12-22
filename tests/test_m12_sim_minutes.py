from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from bil.evaluation import m12_sim_minutes as sm
from bil.evaluation.sub13_development import digest
from bil.models.m12_anchored_sim import STATS


def saved(tmp: Path, players: list[int]) -> Path:
    with (tmp / "lines.csv").open("w", newline="") as stream:
        out = csv.writer(stream)
        out.writerow(["game_id", "player_id", "minutes", *(f"{s}_mean" for s in STATS)])
        for p in players:
            out.writerow([1, p, 30 + p, *range(len(STATS))])
    np.savez(
        tmp / "minutes.npz", trees=np.array([9.0, *(20.0 + p for p in players)]),
        played=np.array([9.0, *(30.0 + p for p in players)]),
    )  # fmt: skip
    (tmp / "results.json").write_text(json.dumps({"lines_sha256": digest(tmp / "lines.csv")}))
    return tmp


def test_swap_changes_only_minutes_and_lines(tmp_path: Path) -> None:
    old = {
        "game_id": np.array([1, 1]), "player_id": np.array([3, 4]), "minutes": np.zeros(2),
        "lines": np.zeros((2, len(STATS))), "skills": np.ones((2, 2)),
    }  # fmt: skip
    np.savez(tmp_path / "old.npz", **old)  # type: ignore[arg-type]
    sm.swap(tmp_path / "old.npz", saved(tmp_path, [3, 4]), tmp_path / "new.npz")
    with np.load(tmp_path / "new.npz") as new:
        assert set(new.files) == set(old)
        assert new["minutes"].tolist() == [23.0, 24.0]
        assert new["lines"][1].tolist() == list(range(len(STATS)))
        assert new["skills"].tolist() == old["skills"].tolist()
    with pytest.raises(ValueError, match="row order"):
        sm.swap(tmp_path / "old.npz", saved(tmp_path, [4, 3]), tmp_path / "other.npz")


def test_switch_needs_a_gain_and_no_lost_check() -> None:
    def part(high: float, ok: bool) -> dict[str, Any]:
        return {
            "paired": {"pra": {"ci95": [-1.0, high]}},
            "checks": {"current": {"a": True, "b": False}, "learned": {"a": ok, "b": False}},
        }

    assert sm.switch(part(-0.1, True), part(0.1, True))
    assert not sm.switch(part(0.1, True), part(-0.1, True))
    assert not sm.switch(part(-0.1, False), part(-0.1, True))
    assert not sm.switch(part(-0.1, True), part(-0.1, False))
