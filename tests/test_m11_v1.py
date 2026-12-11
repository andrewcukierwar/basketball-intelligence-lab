import json
from datetime import date
from pathlib import Path

import numpy as np
import pytest

from bil.evaluation import m11_inputs, m11_run, m11_v1
from bil.evaluation.m11 import mse_decomposition
from bil.evaluation.m11_ratings import DailyRatings, RatingSnapshot

DAY = date(2023, 10, 25)


def ratings(model: str) -> DailyRatings:
    snapshot = RatingSnapshot(
        model, "frozen", DAY, 2023, np.array([1, 2]), np.array([1.0, -1.0]), np.zeros(2)
    )
    return DailyRatings(model, "frozen", {(2023, DAY): snapshot})


def test_paired_var_delta_matches_decomposition_and_ignores_constant_shifts() -> None:
    rng = np.random.default_rng(0)
    y = rng.normal(100, 30, 600)
    model = y + rng.normal(2, 20, 600)
    reference = y + rng.normal(-1, 25, 600)
    clusters = {"game": np.repeat(np.arange(60), 10), "week": np.repeat(np.arange(6), 100)}
    out = m11_v1.paired_var_delta(y, model, reference, clusters, resamples=500)
    expected = mse_decomposition(y, model)["var_mse"] - mse_decomposition(y, reference)["var_mse"]
    assert out["delta"] == pytest.approx(expected, abs=1e-9)
    for name in clusters:
        low, high = out[f"ci95_{name}"]
        assert low <= out["delta"] <= high
    shifted = m11_v1.paired_var_delta(y, model + 7.0, model, clusters, resamples=200)
    assert shifted["delta"] == pytest.approx(0.0, abs=1e-8)
    assert shifted["ci95_game"] == pytest.approx([0.0, 0.0], abs=1e-8)


def test_pipm_harness_drift_allows_only_the_adr_0058_files() -> None:
    frozen = {
        "code_sha256": {"src/bil/evaluation/m11.py": "a", "src/bil/models/pipm/rating.py": "b"},
        "inputs_sha256": {"m11_protocol": "c"},
        "arms": ["classic"],
    }
    harness = {
        **frozen,
        "code_sha256": {"src/bil/evaluation/m11.py": "x", "src/bil/models/pipm/rating.py": "b"},
        "inputs_sha256": {"m11_protocol": "y"},
    }
    assert m11_v1.pipm_harness_drift(frozen, harness) == [
        "code_sha256:src/bil/evaluation/m11.py",
        "inputs_sha256:m11_protocol",
    ]
    assert m11_v1.pipm_harness_drift(frozen, frozen) == []
    rating = {
        **frozen,
        "code_sha256": {**frozen["code_sha256"], "src/bil/models/pipm/rating.py": "z"},
    }
    with pytest.raises(ValueError, match="outside the harness"):
        m11_v1.pipm_harness_drift(frozen, rating)
    with pytest.raises(ValueError, match="outside the harness"):
        m11_v1.pipm_harness_drift(frozen, {**frozen, "arms": ["refit"]})
    with pytest.raises(ValueError, match="keys changed"):
        m11_v1.pipm_harness_drift(frozen, {**frozen, "extra": 1})


def test_freeze_pointers_match_the_live_owner_bindings() -> None:
    """Live-HEAD consistency (#505): FREEZES must name the freeze files the owners bind
    (epm v2_outer v3, bpm validation v3), while the committed m11-v1 manifest stays the
    historical record whose recorded freeze-file hashes still match those files."""
    from bil.models.bpm import validation as bpm_validation
    from bil.models.epm import v2_outer

    # Paths derive from the test file: in CI the installed wheel's RESEARCH/FREEZE
    # constants point into site-packages, outside the checkout.
    research = Path(__file__).resolve().parents[1] / "docs" / "research"
    assert m11_v1.FREEZES["epm_v2"] == v2_outer.FREEZE.name
    assert m11_v1.FREEZES["bpm_bpm2"] == bpm_validation.FREEZE.name
    for arm in ("epm_v2", "bpm_bpm2", "lebron", "openrapm", "pipm_classic"):
        assert (research / m11_v1.FREEZES[arm]).is_file(), arm
    manifest = json.loads((research / "m11-v1-freeze.json").read_text())
    for arm, entry in manifest["models"].items():
        if entry.get("freeze", "").endswith(".json"):
            assert "freeze_sha256" in entry, arm
            assert m11_v1.sha256_file(research / entry["freeze"]) == entry["freeze_sha256"], arm


def test_cold_priors_reach_game_totals_and_restore_the_harness(monkeypatch) -> None:
    monkeypatch.setattr(m11_inputs, "canonical_parquet", lambda m, c, p: ratings(m))
    references = m11_run.REFERENCES
    with m11_v1.cold_priors({"pipm_classic": (-1.7, -0.3)}):
        assert m11_run.REFERENCES == m11_v1.ALL
        pipm = m11_inputs.load_rating_adapter(
            "pipm_classic", Path("."), Path("."), (2023,), canonical=(Path("x"), "frozen")
        )
        other = m11_inputs.load_rating_adapter(
            "epm_v2", Path("."), Path("."), (2023,), canonical=(Path("x"), "frozen")
        )
    assert m11_run.REFERENCES == references
    assert m11_inputs.canonical_parquet("pipm_classic", "", Path()).days[2023, DAY].cold == (0, 0)
    team = pipm.snapshot(2023, DAY).team()
    assert team.cold == pytest.approx(-2.0)
    assert team.total == {1: 1.0, 2: -1.0}
    assert other.snapshot(2023, DAY).team().cold == 0.0
    # The matched possession view never reads the cold prior.
    component, missing = pipm.snapshot(2023, DAY).component(np.array([1, 9]), 0, native=False)
    assert component.tolist() == [1.0, 0.0] and missing == 1


def test_pairs_and_report_helpers_keep_registered_order() -> None:
    assert m11_v1.pairs(("a", "b", "c")) == [("a", "b"), ("a", "c"), ("b", "c")]
    paired = {"ei_daily_minus_epm_v2": 1, "epm_v2_minus_ei_daily": -1, "hca_minus_team_daily": 0}
    assert m11_v1._unordered(paired) == {"epm_v2_minus_ei_daily": -1}
    assert m11_v1.leaderboard({"b": 1.0, "a": 1.0, "c": 0.5}) == ["c", "a", "b"]
    assert len(m11_v1.pairs(m11_v1.ALL)) == 36


def test_loaders_compose_epm_heads_outside_the_cold_wrapper(monkeypatch) -> None:
    from bil.evaluation import m11_ratings
    from bil.models.epm import v2_validate

    gamma = np.zeros(8)
    monkeypatch.setattr(
        v2_validate, "load_heads", lambda path: {("epm_v2", 2023, DAY): (110.0, gamma, -1.0, -0.5)}
    )
    monkeypatch.setattr(m11_ratings, "canonical_parquet", lambda m, c, p: ratings(m))
    monkeypatch.setattr(m11_inputs, "canonical_parquet", lambda m, c, p: ratings(m))
    original = m11_inputs.canonical_parquet
    frozen = {"models": {n: {"cold_prior": [-1.7, -0.3]} for n in ("pipm_classic", "bpm_bpm2")}}
    with m11_v1.loaders(Path("."), frozen):
        epm = m11_inputs.canonical_parquet("epm_v2", "frozen", Path("x")).days[2023, DAY]
        bpm = m11_inputs.canonical_parquet("bpm_bpm2", "frozen", Path("x")).days[2023, DAY]
    assert m11_inputs.canonical_parquet is original
    assert epm.native_level == 110.0 and epm.cold == (-1.0, -0.5)
    assert epm.team().cold == pytest.approx(-1.5)
    assert bpm.native_level is None and bpm.team().cold == pytest.approx(-2.0)


def _scores(names: tuple[str, ...], segments: bool = False) -> dict[str, object]:
    block: dict[str, object] = {
        "possessions": 10,
        "games": 2,
        "mse": {n: 1.0 for n in names},
        "decomposition": {n: {"mean_error": 0.1, "bias_sq": 0.01, "var_mse": 0.99} for n in names},
        "paired": {},
    }
    if segments:
        block["segments"] = {"rookie": _scores(names)}
    return block


def test_summarize_keeps_role_only_decomposition() -> None:
    names = ("epm_v2", "hca")
    arm = {"margin_rmse": 1.0, "log_loss": 0.5, "calibration": {"slope": 1.0, "intercept": 0.0}}
    games = {s: {"games": 2, "arms": {n: arm for n in names}, "paired": {}} for s in m11_run.SLOTS}
    block = {
        "exposure": "development_exposed",
        "possessions": {
            v: _scores(names, segments=True) for v in ("context_matched", "context_free")
        },
        "games": games,
        "native": {"mse": {}, "paired": {}},
        "native_minus_shared_mse": {},
        "native_context_only_minus_shared": {},
        "coverage": {},
        "role_only_context_matched": {"offense_only": _scores(("epm_v2",))},
        "rookie_possessions": 3,
        "m9_parity_absolute_error": {},
        "reference_native_possession_mse": {},
    }
    out = m11_v1.summarize({"cohorts": {"silver_2025_26": block}, "player_diagnostics": {}})
    role = out["cohorts"]["silver_2025_26"]["role_only_context_matched"]["offense_only"]
    assert role["decomposition"]["epm_v2"]["var_mse"] == 0.99
    segment = out["cohorts"]["silver_2025_26"]["possessions"]["context_matched"]["segments"]
    assert segment["rookie"]["decomposition"]["hca"]["bias_sq"] == 0.01
