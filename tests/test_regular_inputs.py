"""Guards for the #162 regular-season-only sensitivity loader (ADR-0045)."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from bil.models.rapm import regular_inputs
from bil.models.rapm.multiseason import SeasonLoad, SeasonPin
from bil.models.rapm.regular_inputs import REGISTRATION_SHA256, _regular_only, load_inputs


def _load() -> SeasonLoad:
    return SeasonLoad(
        2003,
        SeasonPin("2003-04", "r", "b", "p", "s"),
        {},
        {},
        {},
        {"regular": {}, "playoffs": {"eligible_possessions": 1}},
        {"season_type": np.array(["regular", "playoffs", "regular"]), "x": np.arange(3)},
        set(),
    )


def test_regular_only_drops_playoff_rows() -> None:
    loaded = _regular_only(_load(), {"label": "2003-04", "regular_usable_rows": 2})
    assert loaded.data["x"].tolist() == [0, 2]
    assert "excluded" in loaded.coverage["playoffs"]


def test_regular_only_refuses_count_drift() -> None:
    with pytest.raises(ValueError, match="regular-season row count"):
        _regular_only(_load(), {"label": "2003-04", "regular_usable_rows": 3})


def test_unregistered_cohort_and_digest_drift_refuse(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="unregistered"):
        load_inputs(tmp_path, "expanded_15", tmp_path)
    fake = tmp_path / "registration.json"
    fake.write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="pinned digest"):
        load_inputs(tmp_path, "regular_18", tmp_path, registration=fake)


def test_registration_is_pinned_and_consistent() -> None:
    path = regular_inputs.REGISTRATION
    assert regular_inputs.sha256_file(path) == REGISTRATION_SHA256
    manifest = json.loads(path.read_text(encoding="utf-8"))
    seasons = {record["year"]: record for record in manifest["seasons"]}
    assert manifest["reference"]["cohort"] == "expanded_15"
    for name, years in regular_inputs.COHORTS.items():
        nested = manifest["nested_cohorts"][name]
        assert nested["adds"] == list(years)
        assert nested["added_regular_rows"] == sum(
            seasons[year]["regular_usable_rows"] for year in years
        )
    for record in seasons.values():
        coverage = record["coverage"]["regular"]
        assert record["season_types"] == ["regular"]
        assert coverage["accepted_games"] >= 0.97 * coverage["expected_games"]
        assert record["regular_diagnostics"]["unresolved_share"] <= 0.001
        assert record["history_only"] == (record["year"] in regular_inputs.HISTORY_ONLY)
