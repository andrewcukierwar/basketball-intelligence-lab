import json
import shutil
from pathlib import Path

import numpy as np
import pytest

from bil.data.pilot_sources import sha256_file
from bil.evaluation import m11_final
from bil.evaluation import m11_final_supplement as supp

# Repository files, not module paths: CI installs the package as a wheel.
RESEARCH = Path(__file__).resolve().parents[1] / "docs" / "research"
REPORT = RESEARCH / supp.m11_final.REPORT.name
ARC_RESULTS = RESEARCH / supp.ARC_RESULTS.name
SUPPLEMENT = RESEARCH / supp.SUPPLEMENT.name


def test_pair_statistics_separates_residual_rating_and_prediction_correlations() -> None:
    rng = np.random.default_rng(0)
    y = rng.normal(100, 30, 2000)
    base = 100 + rng.normal(0, 3, 2000)
    signals = {"a": rng.normal(0, 2, 2000), "b": rng.normal(0, 2, 2000)}
    predictions = {n: base + s for n, s in signals.items()}
    out = supp.pair_statistics(y, predictions, signals)["a__b"]
    assert out["residual_correlation"] == pytest.approx(
        np.corrcoef(y - predictions["a"], y - predictions["b"])[0, 1]
    )
    assert out["rating_signal_correlation"] == pytest.approx(
        np.corrcoef(signals["a"], signals["b"])[0, 1]
    )
    # The shared head inflates the prediction correlation relative to the signal correlation.
    assert out["prediction_correlation"] > out["rating_signal_correlation"] + 0.3
    # Outcome noise dominates, so residuals are almost perfectly correlated.
    assert out["residual_correlation"] > 0.99
    gap = signals["a"] - signals["b"]
    assert out["mean_disagreement"] == pytest.approx(gap.mean())
    assert out["rms_disagreement"] == pytest.approx(np.sqrt(np.mean(gap**2)))
    assert out["sd_disagreement"] == pytest.approx(gap.std())


def test_role_signals() -> None:
    off = {"a": np.array([1.0, 2.0])}
    dfn = {"a": np.array([0.5, -1.0])}
    assert supp.role_signals(off, dfn, "total")["a"] == pytest.approx([1.5, 1.0])
    assert supp.role_signals(off, dfn, "offense_only")["a"] == pytest.approx([1.0, 2.0])
    assert supp.role_signals(off, dfn, "defense_only")["a"] == pytest.approx([0.5, -1.0])
    with pytest.raises(ValueError):
        supp.role_signals(off, dfn, "bench")


def test_component_swaps_keep_the_reference_component() -> None:
    rng = np.random.default_rng(1)
    n = 3000
    true_off, true_def = rng.normal(0, 2, n), rng.normal(0, 2, n)
    y = true_off + true_def + rng.normal(0, 5, n)
    base = np.zeros(n)
    offense = {"ref": true_off + rng.normal(0, 0.1, n), "good_def": rng.normal(0, 2, n)}
    defense = {"ref": rng.normal(0, 2, n), "good_def": true_def}
    clusters = {"game": np.repeat(np.arange(300), 10), "week": np.repeat(np.arange(10), 300)}
    out = supp.component_swaps(y, base, offense, defense, clusters, references=("ref",))
    good = out["ref"]["defense"]["good_def"]
    assert good["mse"]["delta"] < 0 and good["mse"]["ci95_game"][1] < 0
    assert good["var_mse"]["delta"] < 0
    bad = out["ref"]["offense"]["good_def"]
    assert bad["mse"]["ci95_game"][0] > 0
    assert set(out["ref"]["defense"]) == {"good_def"}


def test_common_panel_uses_one_intersection_while_per_arm_does_not() -> None:
    previous = {
        "a": {1: (1.0, 0.0, 1.0), 2: (2.0, 0.0, 2.0), 3: (3.0, 0.0, 3.0), 9: (9.0, 0.0, 9.0)},
        "b": {1: (1.0, 0.0, 1.0), 2: (2.0, 0.0, 2.0), 3: (3.0, 0.0, 3.0)},
    }
    current = {
        "a": {1: (1.0, 0.0, 1.0), 2: (2.0, 0.0, 2.0), 3: (3.0, 0.0, 3.0), 9: (-9.0, 0.0, -9.0)},
        "b": {1: (3.0, 0.0, 3.0), 2: (2.0, 0.0, 2.0), 3: (1.0, 0.0, 1.0)},
    }
    common = supp.common_panel(previous, current)
    assert common["players"] == 3
    assert common["arms"]["a"]["total"] == pytest.approx(1.0)
    assert common["arms"]["b"]["total"] == pytest.approx(-1.0)
    assert common["arms"]["a"]["defense"] is None
    assert common["ranking_by_total"] == ["a", "b"]
    per_arm = supp.per_arm_panel(previous, current)
    assert per_arm["a"]["players"] == 4 and per_arm["a"]["total"] < 0
    assert per_arm["b"]["players"] == 3


def arc_results(low: float, high: float) -> dict[str, object]:
    entry = {
        "calibrated": {"delta": (low + high) / 2, "ci95_game": [low, high]},
        "demeaned": {"delta": 0.3, "ci95_game": [-1.0, 1.0]},
        "matched": {"delta": -2.0, "ci95_game": [-3.0, -1.0]},
    }
    return {
        "ablation_paired_possessions": {
            m11_final.GOLD: {"arc_vs_arc_box_reg": entry},
            m11_final.SILVER: {"arc_vs_arc_box_reg": entry},
        }
    }


def test_arc_correction_applies_the_registered_rule() -> None:
    orthogonal = {"arc": {"orthogonal": True}}
    out = supp.arc_correction(arc_results(-2.44, 0.58), orthogonal)
    assert not out["ablation_gain"] and out["verdict"] == "test_in_m12"
    assert "-0.93 [-2.44, +0.58]" in out["ablation"]
    assert "+0.65" in out["historical_ablation"]
    assert supp.arc_correction(arc_results(-2.0, -0.5), orthogonal)["verdict"] == "promote"
    none = supp.arc_correction(arc_results(-1.0, 1.0), {"arc": {"orthogonal": False}})
    assert none["verdict"] == "do_not_promote"


def test_historical_gap_matches_the_frozen_prediction_correlation_field() -> None:
    rng = np.random.default_rng(2)
    y = rng.normal(size=500)
    base = rng.normal(size=500)
    signals = {n: rng.normal(size=500) for n in ("darko_dpm", "xpm")}
    current = {
        role: supp.pair_statistics(y, {n: base + s for n, s in signals.items()}, signals)
        for role in supp.ROLES
    }
    corr = current["total"]["darko_dpm__xpm"]["prediction_correlation"]
    frozen = {
        "possessions": 500,
        **{
            role: {"versus": {"darko_dpm": {"xpm": {"signal_correlation": corr}}}}
            for role in supp.ROLES
        },
    }
    gaps = supp.historical_checks(frozen, current)
    assert set(gaps) == {f"{role}:darko_dpm:xpm" for role in supp.ROLES}
    assert max(gaps.values()) == pytest.approx(0.0, abs=1e-12)
    with pytest.raises(ValueError, match="no recomputed correlation"):
        supp.historical_checks(frozen, {role: {} for role in supp.ROLES})


def _complete_checks() -> dict[str, float]:
    return dict.fromkeys(supp.expected_historical(), 1e-15)


def test_verify_historical_counts_the_full_coverage() -> None:
    replayed = supp.verify_historical(_complete_checks())
    assert replayed["regimes"] == 22
    assert replayed["pairs"] == 22 * 3 * 2 * 9


def test_verify_historical_rejects_incomplete_regime_coverage() -> None:
    gold_all = {
        k: v for k, v in _complete_checks().items() if k.startswith("outer_gold_2023_25:all:")
    }
    with pytest.raises(ValueError, match="coverage differs"):
        supp.verify_historical(gold_all)
    with pytest.raises(ValueError, match="coverage differs"):
        supp.verify_historical({})


def test_verify_historical_rejects_an_out_of_tolerance_correlation() -> None:
    checks = _complete_checks()
    checks["outer_gold_2023_25:all:total:darko_dpm:openrapm"] = 0.9094396918
    with pytest.raises(ValueError, match="openrapm differs"):
        supp.verify_historical(checks)
    checks = _complete_checks()
    checks[min(checks)] = float("nan")
    with pytest.raises(ValueError, match="differs by nan"):
        supp.verify_historical(checks)


def _published() -> tuple[dict, dict]:
    report = supp.verify_report(REPORT)
    published = report["analysis"]
    analysis = {
        "benchmark_sha256": report["m11"]["outputs_sha256"]["benchmark.json"],
        "freeze_sha256": report["freeze_sha256"],
        "development": published["development"],
        "cohorts": published["cohorts"],
        "reproduction_checks": report["reproduction"]["analysis"]["checks"],
        "reproduction_max_gap": report["reproduction"]["analysis"]["max_gap"],
    }
    return report, analysis


def test_verify_analysis_accepts_the_published_record() -> None:
    report, analysis = _published()
    supp.verify_analysis(analysis, report, analysis["benchmark_sha256"], analysis["freeze_sha256"])


def test_verify_analysis_rejects_a_stale_benchmark_digest() -> None:
    report, analysis = _published()
    benchmark, freeze = analysis["benchmark_sha256"], analysis["freeze_sha256"]
    with pytest.raises(ValueError, match="different benchmark"):
        supp.verify_analysis({**analysis, "benchmark_sha256": "0" * 64}, report, benchmark, freeze)
    with pytest.raises(ValueError, match="differs from the frozen"):
        supp.verify_analysis(analysis, report, "0" * 64, freeze)


def test_verify_analysis_rejects_changed_historical_content() -> None:
    report, analysis = _published()
    benchmark, freeze = analysis["benchmark_sha256"], analysis["freeze_sha256"]
    cohorts = json.loads(json.dumps(analysis["cohorts"]))
    gold = cohorts["outer_gold_2023_25"]["regimes"]
    gold["all"]["total"]["versus"]["darko_dpm"]["openrapm"]["signal_correlation"] = 0.0
    with pytest.raises(ValueError, match="cohorts differs"):
        supp.verify_analysis({**analysis, "cohorts": cohorts}, report, benchmark, freeze)
    del gold["clutch"]
    gold["all"]["total"]["versus"]["darko_dpm"]["openrapm"]["signal_correlation"] = analysis[
        "cohorts"
    ]["outer_gold_2023_25"]["regimes"]["all"]["total"]["versus"]["darko_dpm"]["openrapm"][
        "signal_correlation"
    ]
    with pytest.raises(ValueError, match="cohorts differs"):
        supp.verify_analysis({**analysis, "cohorts": cohorts}, report, benchmark, freeze)


def test_verify_report_rejects_a_changed_published_report(tmp_path: Path) -> None:
    copy = tmp_path / "m11-final-benchmark.json"
    shutil.copy(REPORT, copy)
    assert supp.verify_report(copy)["orthogonality"]["arc"]["orthogonal"] is True
    report = json.loads(copy.read_text())
    report["orthogonality"]["arc"]["orthogonal"] = False
    copy.write_text(json.dumps(report, indent=2) + "\n")
    with pytest.raises(ValueError, match="differs from its published version"):
        supp.verify_report(copy)


def test_pinned_report_matches_the_committed_supplement() -> None:
    supplement = json.loads(SUPPLEMENT.read_text())
    assert supplement["binding"]["m11_final_report_sha256"] == supp.REPORT_SHA256
    assert supplement["reproduction"]["historical_prediction_correlation_checks"] == 22


def test_verify_arc_results_rejects_changed_results(tmp_path: Path) -> None:
    copy = tmp_path / "arc-loki-validation-v3.json"
    shutil.copy(ARC_RESULTS, copy)
    supp.verify_arc_results(copy)
    copy.write_text(copy.read_text() + " ")
    with pytest.raises(ValueError, match="differ from their pinned version"):
        supp.verify_arc_results(copy)
    supplement = json.loads(SUPPLEMENT.read_text())
    assert supplement["binding"]["arc_results_sha256"] == supp.ARC_RESULTS_SHA256


def _pulse_exports(data: Path, freeze_sha: str) -> Path:
    exports = m11_final._path(data, "pulse_exports")
    exports.mkdir(parents=True)
    artifact = exports / "current_pulse.parquet"
    artifact.write_bytes(b"archived current_pulse ratings")
    native = {
        "freeze_sha256": freeze_sha,
        "exports_sha256": {"current_pulse": sha256_file(artifact)},
        "git_commit": "2d0e04f",
    }
    (exports / "native.json").write_text(json.dumps(native))
    return artifact


def test_historical_pulse_binding_uses_the_v1_freeze_while_live_uses_v2(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from bil.models.pulse import validation as pulse_validation

    v1 = m11_final.PULSE_HISTORICAL["freeze_sha256"]
    v2 = sha256_file(RESEARCH / "pulse-freeze-v2.json")
    assert sha256_file(RESEARCH / "pulse-freeze-v1.json") == v1 != v2
    frozen = json.loads((RESEARCH / "m11-final-freeze.json").read_text())
    pinned = frozen["models"]["current_pulse"]
    assert {k: pinned[k] for k in m11_final.PULSE_HISTORICAL} == m11_final.PULSE_HISTORICAL

    calls: list[Path] = []

    def live_check(processed: Path, cache: Path) -> str:
        calls.append(processed)
        return v2

    monkeypatch.setattr(m11_final, "RESEARCH", RESEARCH)
    monkeypatch.setattr(m11_final, "_parquet_config_hash", lambda name, path: "config")
    monkeypatch.setattr(pulse_validation, "check_freeze", live_check)
    artifact = _pulse_exports(tmp_path, v1)

    historical = m11_final.pulse_binding(tmp_path, tmp_path, historical=True)
    assert not calls
    assert historical["artifact_sha256"] == sha256_file(artifact)
    assert historical["freeze_status"] == pinned["freeze_status"]
    # The live path still validates pulse-freeze-v2, which the archived v1 exports fail.
    with pytest.raises(ValueError, match="different freeze"):
        m11_final.pulse_binding(tmp_path, tmp_path)
    assert calls == [tmp_path / "processed"]


def test_historical_pulse_binding_rejects_changed_exports(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(m11_final, "RESEARCH", RESEARCH)
    monkeypatch.setattr(m11_final, "_parquet_config_hash", lambda name, path: "config")
    artifact = _pulse_exports(tmp_path, m11_final.PULSE_HISTORICAL["freeze_sha256"])
    artifact.write_bytes(b"changed ratings")
    with pytest.raises(ValueError, match="unexpected input digest"):
        m11_final.pulse_binding(tmp_path, tmp_path, historical=True)

    receipt = tmp_path / "v2"
    _pulse_exports(receipt, sha256_file(RESEARCH / "pulse-freeze-v2.json"))
    with pytest.raises(ValueError, match="different freeze"):
        m11_final.pulse_binding(receipt, receipt, historical=True)

    research = tmp_path / "research"
    research.mkdir()
    (research / "pulse-freeze-v1.json").write_text("{}")
    monkeypatch.setattr(m11_final, "RESEARCH", research)
    with pytest.raises(ValueError, match="differs from the M11 final"):
        m11_final.pulse_binding(receipt, receipt, historical=True)


def test_verify_record_rejects_a_substituted_pulse_export() -> None:
    frozen = json.loads((RESEARCH / "m11-final-freeze.json").read_text())
    supp.verify_record(frozen, frozen)
    # A new parquet with a rewritten receipt that still binds v1 passes pulse_binding; the
    # whole-manifest comparison rejects it.
    current = json.loads(json.dumps(frozen))
    current["models"]["current_pulse"]["artifact_sha256"] = "0" * 64
    current["models"]["current_pulse"]["native_json_sha256"] = "1" * 64
    with pytest.raises(ValueError, match="current_pulse"):
        supp.verify_record(frozen, current)
