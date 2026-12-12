import json
from pathlib import Path

import numpy as np
import pytest

from bil.evaluation import m12_reference as ref

RESEARCH = Path(__file__).resolve().parents[1] / "docs" / "research"


def _freeze() -> dict:
    return json.loads((RESEARCH / "m11-final-freeze.json").read_text())


def test_pin_exports_are_the_registered_ten_in_order() -> None:
    pins = ref.pin_exports(_freeze())
    assert [p["arm"] for p in pins] == list(ref.ARMS)
    assert len(pins) == 10
    by_arm = {p["arm"]: p for p in pins}
    # Both EPM versions are present: epm_v2 (canonical export) and ei_daily (M9.6 cache).
    assert by_arm["epm_v2"]["artifact_sha256"]
    assert "source" in by_arm["ei_daily"]
    assert by_arm["arc"]["game_replacement_total"] == 0.0
    assert by_arm["xpm"]["game_replacement_total"] == -2.0
    assert by_arm["pipm_classic"]["cold_prior"] == [-1.7, -0.3]
    digest = ref.records_digest(pins)
    tampered = json.loads(json.dumps(pins))
    tampered[0]["config_hash"] = "0" * 64
    assert ref.records_digest(tampered) != digest


def test_pin_exports_fail_closed_on_drift() -> None:
    freeze = _freeze()
    del freeze["models"]["arc"]
    with pytest.raises(ValueError, match="missing"):
        ref.pin_exports(freeze)
    freeze = _freeze()
    freeze["arms"] = list(reversed(freeze["arms"]))
    with pytest.raises(ValueError, match="registered ten-arm order"):
        ref.pin_exports(freeze)
    freeze = _freeze()
    freeze["models"]["xpm"]["config_hash"] = "not-a-digest"
    with pytest.raises(ValueError, match="xpm: config hash"):
        ref.pin_exports(freeze)
    freeze = _freeze()
    del freeze["models"]["arc"]["artifact_sha256"]
    with pytest.raises(ValueError, match="arc: artifact without"):
        ref.pin_exports(freeze)


def test_pinned_counts_and_ensemble_scores_match_the_issue() -> None:
    assert ref.EXPECTED_GAME_COUNTS[ref.GOLD] == 2455
    assert ref.EXPECTED_GAME_COUNTS[ref.SILVER] == 1225
    assert abs(ref.PINNED_ENSEMBLE_MARGIN_MSE[ref.GOLD] - 194.16896247) < 1e-6
    assert abs(ref.PINNED_ENSEMBLE_MARGIN_MSE[ref.SILVER] - 207.76355698) < 1e-6
    assert set(ref.BASE) == {"darko_dpm", "epm_v2"}
    assert "epm_v2" in ref.ARMS and "ei_daily" in ref.ARMS and "arc" in ref.ARMS


def test_context_head_is_the_frozen_pre_2023_head() -> None:
    head, payload = ref.context_head()
    assert head.gamma.shape == (8,)
    assert head.fit_through.isoformat() == "2023-04-09"
    assert payload["regular_possessions"] == 418731


def test_possession_scores_include_level_free_view() -> None:
    y = np.array([100.0, 110.0, 90.0, 105.0])
    pred = y + np.array([5.0, -5.0, 5.0, -5.0])
    scores = ref.possession_scores(y, {"a": pred})["a"]
    assert scores["mse"] == pytest.approx(25.0)
    assert scores["mean_error"] == pytest.approx(0.0)
    assert scores["var_mse"] == pytest.approx(scores["mse"] - scores["bias_sq"])
    shifted = pred + 10.0
    level = ref.possession_scores(y, {"a": shifted})["a"]
    assert level["var_mse"] == pytest.approx(scores["var_mse"])
    assert level["mse"] > scores["mse"]
    with pytest.raises(ValueError, match="incomplete"):
        ref.possession_scores(y, {"a": pred[:2]})
    with pytest.raises(ValueError, match="Invalid outcomes"):
        ref.possession_scores([np.nan], {"a": [1.0]})


def test_calibrated_view_adds_the_frozen_intercept() -> None:
    matched = {"a": np.array([1.0, 2.0]), "hca": np.array([3.0, 4.0])}
    out = ref.calibrated_predictions(matched, {"a": -1.5, "hca": 0.0})
    assert out["a"] == pytest.approx([-0.5, 0.5])
    assert out["hca"] == pytest.approx([3.0, 4.0])
    with pytest.raises(ValueError, match="missing development intercept"):
        ref.calibrated_predictions(matched, {"a": 0.0})


def test_game_scores_and_primary_view_guard() -> None:
    scores = ref.game_scores([10.0, -10.0], {"a": [12.0, -8.0]})["a"]
    assert scores["margin_mse"] == pytest.approx(4.0)
    assert scores["margin_rmse"] == pytest.approx(2.0)
    assert ref.require_primary_view("projected") == "projected"
    with pytest.raises(ValueError, match="oracle diagnostic"):
        ref.require_primary_view("actual")
    with pytest.raises(ValueError, match="Unknown game-minutes view"):
        ref.require_primary_view("oracle")


def test_ensemble_prediction_uses_frozen_weights_and_fails_closed() -> None:
    base = np.zeros(3)
    signals = {"a": (np.array([1.0, 0.0, -1.0]), np.array([0.0, 1.0, 0.0]))}
    pred = ref.ensemble_prediction(base, signals, [10.0, 2.0, 3.0], ["a"])
    assert pred == pytest.approx([12.0, 13.0, 8.0])
    game = ref.ensemble_prediction(None, {"a": (np.array([1.0, 2.0]),)}, [5.0, 2.0], ["a"])
    assert game == pytest.approx([7.0, 9.0])
    with pytest.raises(ValueError, match="do not match"):
        ref.ensemble_prediction(base, signals, [10.0, 2.0], ["a"])
    with pytest.raises(ValueError, match="registered member columns"):
        ref.ensemble_prediction(base, signals, [10.0, 2.0, 3.0, 4.0], ["a"])


def test_align_keys_proves_missing_extra_and_duplicate_fail() -> None:
    expected = [(1, 1), (1, 2), (2, 1)]
    candidate = [(2, 1), (1, 1), (1, 2)]
    assert ref.align_keys(expected, candidate).tolist() == [1, 2, 0]
    with pytest.raises(ValueError, match="missing"):
        ref.align_keys(expected, candidate[:2])
    with pytest.raises(ValueError, match="unexpected"):
        ref.align_keys(expected, [*candidate, (9, 9)])
    with pytest.raises(ValueError, match="duplicates"):
        ref.align_keys(expected, [candidate[0], candidate[0], candidate[1]])


def test_common_player_panel_is_the_intersection() -> None:
    tables = {
        "a": {1: (1, 1, 2), 2: (2, 2, 4), 3: (3, 3, 6)},
        "b": {2: (2, 2, 4), 3: (3, 3, 6), 4: (4, 4, 8)},
    }
    assert ref.common_player_ids(tables) == [2, 3]
    with pytest.raises(ValueError, match="fewer than two"):
        ref.common_player_ids({"a": {1: (0, 0, 0)}, "b": {2: (0, 0, 0)}})


def _mini_fixture(tmp_path: Path) -> tuple[ref.ReferenceFixture, Path]:
    rng = np.random.default_rng(0)
    n_poss, n_games = 40, 8
    y = rng.normal(105, 25, n_poss)
    possessions: dict = {
        "game_id": np.repeat(np.arange(100, 108), 5).astype(np.int64),
        "possession_seq": np.tile(np.arange(5), 8).astype(np.int64),
        "season": np.full(n_poss, 2023, dtype=np.int64),
        "day": np.full(n_poss, 738_000, dtype=np.int64),
        "y": y,
        "playoff": np.zeros(n_poss, dtype=bool),
        "cohort": np.zeros(n_poss, dtype=np.int64),
    }
    intercepts = {arm: 0.0 for arm in ref.ALL_ARMS}
    matched_scores: dict = {}
    for arm in ref.ALL_ARMS:
        pred = y + rng.normal(0, 4, n_poss)
        possessions[f"matched_{arm}"] = pred
        possessions[f"calibrated_{arm}"] = pred
        matched_scores[arm] = ref.possession_scores(y, {arm: pred})[arm]
    possessions["ensemble_all"] = y + rng.normal(0, 1, n_poss)
    possessions["ensemble_base"] = y + rng.normal(0, 2, n_poss)
    margin = rng.normal(0, 12, n_games)
    games: dict = {
        "game_id": np.arange(100, 108, dtype=np.int64),
        "season": np.full(n_games, 2023, dtype=np.int64),
        "day": np.full(n_games, 738_000, dtype=np.int64),
        "margin": margin,
        "playoff": np.zeros(n_games, dtype=bool),
        "cohort": np.zeros(n_games, dtype=np.int64),
        "ensemble_all_projected": margin + rng.normal(0, 1, n_games),
        "ensemble_base_projected": margin + rng.normal(0, 1, n_games),
    }
    proj_rmse: dict = {}
    actual_rmse: dict = {}
    for arm in ref.ALL_ARMS:
        pred = margin + rng.normal(0, 3, n_games)
        actual_pred = pred + rng.normal(0, 1, n_games)
        games[f"projected_{arm}"] = pred
        games[f"actual_{arm}"] = actual_pred
        proj_rmse[arm] = {"margin_rmse": float(np.sqrt(np.mean((margin - pred) ** 2)))}
        actual_rmse[arm] = {"margin_rmse": float(np.sqrt(np.mean((margin - actual_pred) ** 2)))}
    head, context_payload = ref.context_head()
    weights = {
        "possession_weights": {"all": [0.0, 1.0]},
        "game_weights": {"all": [0.0, 1.0]},
        "members": {"all": ["arc"]},
    }
    manifest = {
        "version": ref.REFERENCE_VERSION,
        "weights": {**weights, "sha256": ref.records_digest(weights)},
        "context": {
            "level": head.level,
            "gamma": head.gamma.tolist(),
            "fit_through": str(head.fit_through),
            "columns": context_payload["columns"],
            "sha256": ref.CONTEXT_SHA256,
        },
        "pace": ref.EXPECTED_PACE,
        "intercepts": intercepts,
        "minutes": {"actual": {"primary": False, "diagnostic": True}},
        "counts": {label: {"possessions": 0, "games": 0} for label in ref.COHORT_LABELS},
        "scores": {
            "possessions": {
                label: {
                    "context_matched": {a: {"mse": 0.0} for a in ref.ALL_ARMS},
                    "context_calibrated": {a: {"mse": 0.0} for a in ref.ALL_ARMS},
                }
                for label in ref.COHORT_LABELS
            },
            "games": {
                label: {"projected": proj_rmse, "actual": actual_rmse}
                for label in ref.COHORT_LABELS
            },
        },
    }
    manifest["counts"][ref.GOLD] = {"possessions": n_poss, "games": n_games}
    for arm in ref.ALL_ARMS:
        manifest["scores"]["possessions"][ref.GOLD]["context_matched"][arm] = {
            "mse": matched_scores[arm]["mse"]
        }
        manifest["scores"]["possessions"][ref.GOLD]["context_calibrated"][arm] = {
            "mse": matched_scores[arm]["mse"]
        }
    fixture = ref.ReferenceFixture(possessions=possessions, games=games, manifest=manifest)
    return fixture, tmp_path / "fixture"


def _reseal(output: Path, manifest: dict) -> None:
    manifest.pop("manifest_sha256", None)
    manifest["manifest_sha256"] = ref.records_digest(manifest)
    (output / "reference.json").write_text(json.dumps(manifest))


def test_fixture_roundtrip_and_drift_fail_closed(tmp_path: Path, monkeypatch) -> None:
    fixture, output = _mini_fixture(tmp_path)
    ref.write_fixture(fixture, output, parquet=False)
    original = json.loads((output / "reference.json").read_text())
    monkeypatch.setattr(ref, "REFERENCE_CONTENT_SHA256", ref._content_digest(original))
    loaded = ref.read_fixture(output)
    assert loaded.possessions["matched_arc"].shape == (40,)
    # Count drift is rejected on read even with a re-sealed canonical manifest digest.
    manifest = json.loads((output / "reference.json").read_text())
    manifest["counts"][ref.GOLD]["possessions"] = 39
    _reseal(output, manifest)
    with pytest.raises(ValueError, match="count drifted"):
        ref.read_fixture(output)


def test_write_fixture_refuses_to_overwrite(tmp_path: Path) -> None:
    fixture, output = _mini_fixture(tmp_path)
    ref.write_fixture(fixture, output, parquet=False)
    original = (output / "reference.json").read_bytes()
    with pytest.raises(ValueError, match="Refusing to overwrite"):
        ref.write_fixture(fixture, output, parquet=False)
    assert (output / "reference.json").read_bytes() == original
    existing = tmp_path / "already-there"
    existing.mkdir()
    (existing / "keep.txt").write_text("keep")
    with pytest.raises(ValueError, match="Refusing to overwrite"):
        ref.write_fixture(fixture, existing, parquet=False)
    assert (existing / "keep.txt").read_text() == "keep"


def test_read_fixture_rejects_mutated_game_key(tmp_path: Path) -> None:
    fixture, output = _mini_fixture(tmp_path)
    ref.write_fixture(fixture, output, parquet=False)
    games = {k: v.copy() for k, v in fixture.games.items()}
    games["game_id"][0] += 999_999
    np.savez_compressed(output / "games.npz", **games)
    with pytest.raises(ValueError, match="pinned digest|pinned digests"):
        ref.read_fixture(output)


def test_read_fixture_rejects_unsealed_manifest_and_weight_drift(tmp_path: Path) -> None:
    fixture, output = _mini_fixture(tmp_path)
    ref.write_fixture(fixture, output, parquet=False)
    manifest = json.loads((output / "reference.json").read_text())
    manifest["weights"]["game_weights"]["all"] = [99.0, 1.0]
    (output / "reference.json").write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="canonical digest"):
        ref.read_fixture(output)
    # Re-sealing the manifest does not help: the weights digest pin itself must match.
    _reseal(output, manifest)
    with pytest.raises(ValueError, match="weights differ from their pinned digest"):
        ref.read_fixture(output)


def test_read_fixture_rejects_clock_pin_drift(tmp_path: Path) -> None:
    fixture, output = _mini_fixture(tmp_path)
    ref.write_fixture(fixture, output, parquet=False)
    manifest = json.loads((output / "reference.json").read_text())
    manifest["pace"] = 100.0
    _reseal(output, manifest)
    with pytest.raises(ValueError, match="pace differs"):
        ref.read_fixture(output)
    manifest = json.loads((output / "reference.json").read_text())
    manifest["pace"] = ref.EXPECTED_PACE
    manifest["context"]["fit_through"] = "2023-04-10"
    _reseal(output, manifest)
    with pytest.raises(ValueError, match="context clock"):
        ref.read_fixture(output)


@pytest.mark.parametrize("change", ["key", "weights", "heads", "scores", "calibrated", "cohort"])
def test_independent_pin_rejects_regenerated_fixture(tmp_path, monkeypatch, change):
    fixture, output = _mini_fixture(tmp_path)
    ref.write_fixture(fixture, output, parquet=False)
    pristine = json.loads((output / "reference.json").read_text())
    monkeypatch.setattr(ref, "REFERENCE_CONTENT_SHA256", ref._content_digest(pristine))
    expected = "external M11 reference pin"
    if change == "key":
        fixture.games["game_id"][0] = 999
    elif change == "weights":
        weights = fixture.manifest["weights"]
        weights["game_weights"]["all"] = [9.0, 9.0]
        weights["sha256"] = ref.records_digest({k: v for k, v in weights.items() if k != "sha256"})
    elif change == "heads":
        fixture.manifest["heads"] = {"arc": {"a": 5}}
    elif change == "scores":
        fixture.manifest["scores"]["games"][ref.GOLD]["projected"]["arc"]["margin_rmse"] = 99
    elif change == "calibrated":
        fixture.manifest["intercepts"]["arc"] = 5.0
        expected = "Calibration mismatch"
    else:
        fixture.games["cohort"][0] = 9
        expected = "Unregistered cohort"
    regenerated = tmp_path / "regenerated"
    ref.write_fixture(fixture, regenerated, parquet=False)
    with pytest.raises(ValueError, match=expected):
        ref.read_fixture(regenerated)


def test_verify_fixture_rejects_in_memory_ensemble_drift(tmp_path, monkeypatch):
    fixture, output = _mini_fixture(tmp_path)
    ref.write_fixture(fixture, output, parquet=False)
    pristine = json.loads((output / "reference.json").read_text())
    monkeypatch.setattr(ref, "REFERENCE_CONTENT_SHA256", ref._content_digest(pristine))
    loaded = ref.read_fixture(output)
    loaded.possessions["ensemble_all"][0] += 500.0
    with pytest.raises(ValueError, match="column digest mismatch"):
        ref.verify_fixture(loaded)


def test_game_id_digest_is_order_independent() -> None:
    assert ref.game_id_digest([3, 1, 2]) == ref.game_id_digest([1, 2, 3])
    assert ref.game_id_digest([1, 2]) != ref.game_id_digest([1, 2, 3])


def test_installed_context_fallback_requires_exact_checkout_bytes(tmp_path, monkeypatch):
    expected = RESEARCH / "m11-context-freeze.json"
    monkeypatch.setattr(ref.m11_run, "CONTEXT_FREEZE", tmp_path / "site-packages" / expected.name)
    monkeypatch.chdir(tmp_path)
    doc = tmp_path / "docs" / "research" / expected.name
    doc.parent.mkdir(parents=True)
    doc.write_bytes(expected.read_bytes())
    assert ref.context_path() == doc
    doc.write_bytes(doc.read_bytes() + b" ")
    with pytest.raises(ValueError, match="digest mismatch"):
        ref.context_head()
