"""Synthetic cases for the V3 and liveData schema inventory (#191)."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

from test_pilot_v3_events import A1, AWAY, GAME, LIVE, _archive, v3

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "v3_schema_inventory.py"
spec = importlib.util.spec_from_file_location("v3_schema_inventory", SCRIPT)
assert spec is not None and spec.loader is not None
inventory = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = inventory
spec.loader.exec_module(inventory)


def test_v3_pairs_are_coded_by_the_frozen_vocabulary(tmp_path: Path) -> None:
    heave = v3(16, 40, "Heave", "Team Field Goal Attempt", 0, 0, "ROCKETS Heave")
    block = v3(17, 41, "Foul", "Personal Block", A1, AWAY, "A1 Personal Block Foul (P1.T1)")
    result = inventory.inventory(
        _archive(tmp_path / "nbastatsv3_2017.tar.xz", [*GAME, heave, block])
    )
    pairs = {(p["action_type"], p["sub_type"]): p for p in result["pairs"]}
    assert pairs[("Heave", "Team Field Goal Attempt")]["coding"] == {"unmapped": 1}
    assert pairs[("Foul", "Personal Block")]["coding"] == {"rule": 1}  # #490 pre-2020 pair
    assert pairs[("Substitution", "")]["coding"] == {
        "exact": pairs[("Substitution", "")]["primary_rows"]
    }
    assert result["games"] == 1 and result["season_start_year"] == 2017 and not result["playoffs"]
    assert result["field_fill"]["Heave"].get("personId") is None  # a zero id is not a filled actor


def test_livedata_reports_fields_without_vocabulary_coding(tmp_path: Path) -> None:
    result = inventory.inventory(_archive(tmp_path / "cdnnba_po_2022.tar.xz", LIVE))
    assert result["source"] == "cdnnba" and result["playoffs"]
    assert all("coding" not in pair for pair in result["pairs"])
    assert "assistPersonId" in result["columns"]
