"""Issue #630: anchor extension, preregistered constants, holdout gates (synthetic)."""

from __future__ import annotations

import hashlib
import inspect
import json
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from bil.features.defensive_tracking_v2 import as_of_features
from bil.models.matchup_v2 import ALPHAS, ARMS, PSEUDOS
from bil.models.matchup_v2_anchor import anchor_extension_blockers
from bil.models.matchup_v2_anchor_ext import (
    EXTENDED_SEASONS,
    origin_cutoff,
    origin_key,
    verify_reproduction,
)
from bil.models.matchup_v2_holdout import _court_scores, gate_decision, prior_panels

ROOT = Path(__file__).resolve().parents[1]


def test_origin_rule_is_last_calendar_date_plus_one():
    calendar = {
        2022: (date(2022, 10, 18), date(2023, 6, 12)),
        2023: (date(2023, 10, 24), date(2024, 6, 17)),
        2024: (date(2024, 10, 22), date(2025, 6, 22)),
    }
    # The frozen rule (rapm.targets.origin_schedule): calendar last + 1 day.
    assert origin_cutoff(calendar, 2022) == date(2023, 6, 13)
    assert origin_key(calendar, 2023) == "contiguous@2024-06-18"
    assert origin_key(calendar, 2024) == "contiguous@2025-06-23"


def _ext_inputs():
    calendar = {s: (date(s, 10, 24), date(s + 1, 6, 17)) for s in EXTENDED_SEASONS}
    folds = [
        {
            "evaluation_season": s,
            "training_target_set": origin_key(calendar, s - 1),
            "training_seasons": [y for y in EXTENDED_SEASONS if y <= s - 1],
        }
        for s in range(2019, 2025)
    ]
    registered = {"contiguous": {"folds": folds}}
    frozen = {
        origin_key(calendar, s): {
            "closes_season": s,
            "cutoff": origin_cutoff(calendar, s).isoformat(),
        }
        for s in EXTENDED_SEASONS
    }
    return registered, frozen, calendar


def test_extension_blockers_resolved_for_holdout_seasons():
    registered, frozen, calendar = _ext_inputs()
    for season in (2023, 2024):
        assert (
            anchor_extension_blockers(
                season,
                registered=registered,
                frozen=frozen,
                calendar=calendar,
                authorized_seasons=EXTENDED_SEASONS,
            )
            == []
        )


def test_extension_blockers_still_reported_on_frozen_inputs():
    registered, frozen, calendar = _ext_inputs()
    old_folds = [f for f in registered["contiguous"]["folds"] if f["evaluation_season"] <= 2022]
    old_registered = {"contiguous": {"folds": old_folds}}
    old_frozen = {k: v for k, v in frozen.items() if v["closes_season"] <= 2022}
    old_calendar = {s: v for s, v in calendar.items() if s <= 2022}
    blockers = anchor_extension_blockers(
        2023,
        registered=old_registered,
        frozen=old_frozen,
        calendar=old_calendar,
        authorized_seasons=tuple(range(2018, 2023)),
    )
    assert blockers  # unresolved on the frozen #249 inputs, by design


def test_preregistered_constants_match_code():
    doc = (ROOT / "docs/research/m12-486-holdout-preregistration.md").read_text()
    for frozen in ("{500, 1500, 2500}", "{30, 100, 300}", "league_pseudo=50", "365-day"):
        assert frozen in doc
    assert PSEUDOS == (500, 1500, 2500)
    assert ALPHAS == (30, 100, 300)
    signature = inspect.signature(as_of_features)
    assert signature.parameters["league_pseudo"].default == 50.0
    assert signature.parameters["residual_pseudo"].default == 50.0
    assert signature.parameters["window_days"].default == 365
    assert ARMS["shooting_conversion"] == ["two_fg_pct", "three_fg_pct"]
    assert ARMS["playmaking"] == [
        "assist_rate",
        "potential_assist_rate",
        "fta_rate",
        "foul_rate",
        "tov_rate",
    ]
    pre_residual = [
        name
        for arm, names in ARMS.items()
        if arm not in {"full", "three_residual", "three_residual_plus_volume"}
        for name in names
    ]
    assert ARMS["full"] == list(dict.fromkeys(pre_residual))


def _ci(delta: float, high: float) -> dict[str, object]:
    return {"delta": delta, "ci95": [high - 0.1, high], "ci95_game": [high - 0.1, high]}


def test_gate_decision_boundaries():
    passing = gate_decision(
        court_regular=_ci(-1.0, -0.01),
        court_playoff=_ci(-1.0, -0.01),
        k0_overall=_ci(-0.1, -0.01),
        k0_under15=_ci(0.0, 0.05),  # guardrail is <= +0.05
    )
    assert passing["verdict"] == "supported"
    assert all(v is True for k, v in passing.items() if k != "verdict")
    failing = gate_decision(
        court_regular=_ci(-1.0, 0.0),  # court gates are strict: upper must be < 0
        court_playoff=_ci(-1.0, -0.01),
        k0_overall=_ci(-0.1, -0.01),
        k0_under15=_ci(0.0, 0.05),
    )
    assert failing["verdict"] == "not_supported"
    assert failing["court_regular_below_zero"] is False


def test_prior_panels_include_completed_seasons_before_cutoff():
    calendar = {
        2019: (date(2019, 10, 22), date(2020, 10, 11)),
        2022: (date(2022, 10, 18), date(2023, 6, 12)),
        2023: (date(2023, 10, 24), date(2024, 6, 17)),
    }
    history = {year: pd.DataFrame({"season": [year]}) for year in calendar}
    years, panels = prior_panels(history, calendar, date(2023, 6, 13))
    assert years == [2019, 2022]
    assert [int(p["season"].iloc[0]) for p in panels] == years


def test_court_scoring_is_reproducible_on_synthetic():
    rng = np.random.default_rng(7)
    n_games, per_game = 12, 8
    actual = rng.normal(size=n_games * per_game)
    frame = pd.DataFrame(
        {
            "game_id": np.repeat(np.arange(n_games), per_game),
            "playoff": np.repeat([False, True] * (n_games // 2), per_game),
            "actual": actual,
            "box": actual + rng.normal(scale=0.2, size=actual.size),
            "arm": actual + rng.normal(scale=0.1, size=actual.size),
        }
    )
    first = _court_scores(frame, {"arm": ["arm"]})
    second = _court_scores(frame, {"arm": ["arm"]})
    assert first == second


def test_verify_reproduction_compares_fold_inputs():
    def index(digest: str) -> dict[str, object]:
        return {
            "folds": {
                str(s): {
                    "inputs_sha256": {"fits.json": digest},
                    "row_manifest": "r",
                    "context_slopes": [1.0],
                    "rows": 10,
                }
                for s in (2019, 2020, 2021, 2022)
            }
        }

    assert verify_reproduction(index("a"), index("a")) == {str(s): True for s in range(2019, 2023)}
    assert verify_reproduction(index("b"), index("a")) == {str(s): False for s in range(2019, 2023)}


def test_v3_anchor_reproduces_frozen_v2_hashes_when_present():
    v2 = ROOT / "data/processed/tracking_spm/issue-249-shrinkage-v2"
    v3 = ROOT / "data/processed/tracking_spm/issue-249-shrinkage-v3-holdout"
    if not (v2 / "index.json").exists() or not (v3 / "index.json").exists():
        import pytest

        pytest.skip("requires a source checkout with pinned #249/v3 archives")
    index2 = json.loads((v2 / "index.json").read_bytes())
    index3 = json.loads((v3 / "index.json").read_bytes())
    assert hashlib.sha256((v2 / "index.json").read_bytes()).hexdigest() == (
        "a67239dae866a1b4f969a6b9cf0e0b7a5553fb9094a26c7e6826c15148438ba8"
    )
    assert verify_reproduction(index3, index2) == {str(s): True for s in range(2019, 2023)}
