"""Issue #648 challenger selection (synthetic, FS-free logic)."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from bil.evaluation.m12_challenger_selection import (
    MATCHED_MINUTES_TEN_ARM,
    ORIGINAL_TEN_ARM,
    DevConfig,
    assert_before_dev_cutoff,
    build_freeze_manifest,
    combination_assessment,
    evaluate_historical_veto,
    freeze_then_score,
    score_panel_arrays,
    select_challenger,
    verify_freeze_manifest,
)
from bil.evaluation.m12_panels import DEV_CUTOFF

NOW = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)


def _config(name: str = "cand", **kw: Any) -> DevConfig:
    base: dict[str, Any] = {
        "name": name,
        "blocks": ("D",),
        "pooled_rmse": 13.50,
        "fold_deltas_vs_both": {
            "2021": {"prior_only_team": -0.10, "b2b_control": -0.08},
            "2022": {"prior_only_team": -0.09, "b2b_control": -0.07},
        },
        "pooled_week_upper_vs_both": {"prior_only_team": -0.01, "b2b_control": -0.02},
        "pooled_holm_reject_vs_both": {"prior_only_team": True, "b2b_control": True},
        "max_slice_rel_harm_vs_b2b": 0.01,
        "coverage_min": 1.0,
        "n_weeks_pooled": 50,
        "complexity_rank": 3,
        "cost_seconds": 10.0,
    }
    base.update(kw)
    return DevConfig(**base)


def _selection(**kw: Any) -> dict[str, Any]:
    sel: dict[str, Any] = {
        "selected_candidate": kw.get("candidate", None),
        "combination": {"combination": kw.get("combination")},
        "earned_blocks": kw.get("earned_blocks", []),
        "retained_dev_comparator": "b2b_control",
        "scope_exclusions": ["J-L separate later cycles"],
    }
    return sel


# --- fail-closed dates ----------------------------------------------------------


def test_dev_cutoff_fail_closed() -> None:
    assert_before_dev_cutoff(date(2023, 6, 30), "tuning")
    with pytest.raises(ValueError, match="not before DEV_CUTOFF"):
        assert_before_dev_cutoff(DEV_CUTOFF, "tuning")
    with pytest.raises(ValueError, match="not before DEV_CUTOFF"):
        assert_before_dev_cutoff(date(2024, 1, 1), "tuning")


def test_tuning_through_on_cutoff_raises() -> None:
    with pytest.raises(ValueError, match="DEV_CUTOFF"):
        select_challenger([_config(tuning_through=DEV_CUTOFF)])


# --- earned gate / selection tie-breaks ------------------------------------------


def test_earned_config_selected() -> None:
    selected = select_challenger([_config()])
    assert selected is not None and selected.name == "cand"


def test_null_point_gain_not_earned() -> None:
    # Mirrors best eligible #639 stack: negative points, CI spans zero, Holm fails.
    cfg = _config(
        pooled_week_upper_vs_both={"prior_only_team": 0.017, "b2b_control": 0.073},
        pooled_holm_reject_vs_both={"prior_only_team": False, "b2b_control": False},
    )
    assert select_challenger([cfg]) is None


@pytest.mark.parametrize(
    "kw",
    [
        {
            "fold_deltas_vs_both": {
                "2021": {"prior_only_team": -0.1, "b2b_control": -0.08},
                "2022": {"prior_only_team": -0.09, "b2b_control": 0.002},
            }
        },
        {"max_slice_rel_harm_vs_b2b": 0.021},
        {"coverage_min": 0.94},
        {"n_weeks_pooled": 19},
        {"ancestry_eligible": False},
        {"margin_vintage": False},
        {"fold_deltas_vs_both": {"2021": {"prior_only_team": -0.1, "b2b_control": -0.08}}},
    ],
)
def test_each_gate_failure_blocks_earned(kw: dict[str, Any]) -> None:
    assert select_challenger([_config(**kw)]) is None


def test_tie_break_complexity_then_cost() -> None:
    a = _config("a", pooled_rmse=13.5, complexity_rank=5, cost_seconds=1.0)
    b = _config("b", pooled_rmse=13.5, complexity_rank=2, cost_seconds=99.0)
    c = _config("c", pooled_rmse=13.5, complexity_rank=2, cost_seconds=3.0)
    assert select_challenger([a, b, c]) is not None
    winner = select_challenger([a, b, c])
    assert winner is not None and winner.name == "c"
    # Lower pooled RMSE beats complexity.
    d = _config("d", pooled_rmse=13.49, complexity_rank=9, cost_seconds=99.0)
    winner2 = select_challenger([a, b, c, d])
    assert winner2 is not None and winner2.name == "d"


def test_no_earned_returns_none() -> None:
    assert select_challenger([]) is None
    assert select_challenger([_config(margin_vintage=False)]) is None


# --- combination / leave-one-out ---------------------------------------------------


def test_combination_only_earned_with_vintage() -> None:
    empty = combination_assessment([], ["D"])
    assert empty["combination"] is None and empty["leave_one_out"] == []
    withheld = combination_assessment(["G"], ["D"])
    assert withheld["combination"] is None
    combo = combination_assessment(["D", "I"], ["D", "I"])
    assert combo["combination"] == ["D", "I"]
    loo = combo["leave_one_out"]
    assert loo[0] == {"removed_block": "D", "remaining_blocks": ["I"]}
    assert loo[1] == {"removed_block": "I", "remaining_blocks": ["D"]}


# --- freeze manifest + freeze-before-score ordering --------------------------------


def test_manifest_verify_and_tamper() -> None:
    manifest = build_freeze_manifest(
        selection=_selection(), dev_input_sha256={"issue639": "abc"}, frozen_at=NOW
    )
    sha = verify_freeze_manifest(manifest, expected_candidate=None, now=NOW)
    assert sha == manifest["content_sha256"]
    tampered = dict(manifest)
    tampered["candidate"] = "stack_simplex_elig"
    with pytest.raises(ValueError, match="content hash mismatch"):
        verify_freeze_manifest(tampered, expected_candidate=None, now=NOW)


def test_manifest_candidate_mismatch_and_future_freeze() -> None:
    manifest = build_freeze_manifest(
        selection=_selection(candidate="other"), dev_input_sha256={}, frozen_at=NOW
    )
    with pytest.raises(ValueError, match="reselection"):
        verify_freeze_manifest(manifest, expected_candidate=None, now=NOW)
    future = build_freeze_manifest(
        selection=_selection(),
        dev_input_sha256={},
        frozen_at=NOW + timedelta(days=1),
    )
    with pytest.raises(ValueError, match="order violated"):
        verify_freeze_manifest(future, expected_candidate=None, now=NOW)


def test_freeze_then_score_ordering() -> None:
    calls: list[str] = []

    def scorer(sha: str) -> str:
        calls.append(f"score:{sha[:8]}")
        return "exposed"

    manifest = build_freeze_manifest(
        selection=_selection(), dev_input_sha256={}, frozen_at=NOW - timedelta(hours=1)
    )
    sha, result = freeze_then_score(manifest, expected_candidate=None, now=NOW, score_fn=scorer)
    assert result == "exposed"
    assert calls == [f"score:{sha[:8]}"]
    # Tampered manifest: scorer must never run.
    calls.clear()
    bad = dict(manifest)
    bad["earned_blocks"] = ["D"]
    with pytest.raises(ValueError, match="content hash mismatch"):
        freeze_then_score(bad, expected_candidate=None, now=NOW, score_fn=scorer)
    assert calls == []


# --- historical veto ---------------------------------------------------------------


def _veto(deltas: dict[str, dict[str, float]] | None, **kw: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "candidate_deltas": deltas,
        "panel_coverage": {
            p: 1.0 for p in ("gold_2023_24", "gold_2024_25", "gold_pooled", "silver_2025_26")
        },
        "panel_weeks": {
            p: 25 for p in ("gold_2023_24", "gold_2024_25", "gold_pooled", "silver_2025_26")
        },
        "controls_present": {ORIGINAL_TEN_ARM: True, MATCHED_MINUTES_TEN_ARM: True},
    }
    base.update(kw)
    return evaluate_historical_veto(**base)


def _neg() -> dict[str, float]:
    return {p: -0.1 for p in ("gold_2023_24", "gold_2024_25", "gold_pooled", "silver_2025_26")}


def test_veto_pass_direction_only() -> None:
    out = _veto({ORIGINAL_TEN_ARM: _neg(), MATCHED_MINUTES_TEN_ARM: _neg()})
    assert out["overall"] == "pass_direction_only_no_promotion_claim"


def test_veto_tie_and_loss() -> None:
    tied = _neg()
    tied["silver_2025_26"] = 0.0
    out = _veto({ORIGINAL_TEN_ARM: tied, MATCHED_MINUTES_TEN_ARM: _neg()})
    assert out["by_control"][ORIGINAL_TEN_ARM]["status"] == "vetoed"
    assert "tie_in_silver_2025_26" in out["by_control"][ORIGINAL_TEN_ARM]["reasons"][0]
    assert out["overall"] == "vetoed_stop_advancement"
    lost = _neg()
    lost["gold_pooled"] = 0.05
    out2 = _veto({ORIGINAL_TEN_ARM: _neg(), MATCHED_MINUTES_TEN_ARM: lost})
    assert out2["by_control"][MATCHED_MINUTES_TEN_ARM]["status"] == "vetoed"


def test_veto_missing_control_coverage_weeks_insufficient() -> None:
    missing = _veto(
        {ORIGINAL_TEN_ARM: _neg()},
        controls_present={ORIGINAL_TEN_ARM: True, MATCHED_MINUTES_TEN_ARM: False},
    )
    assert missing["by_control"][MATCHED_MINUTES_TEN_ARM]["status"] == "insufficient_evidence"
    assert missing["overall"] == "insufficient_evidence_stop_advancement"
    cov = _veto(
        {ORIGINAL_TEN_ARM: _neg(), MATCHED_MINUTES_TEN_ARM: _neg()},
        panel_coverage={
            "gold_2023_24": 1.0,
            "gold_2024_25": 1.0,
            "gold_pooled": 1.0,
            "silver_2025_26": 0.949,
        },
    )
    assert cov["overall"] == "insufficient_evidence_stop_advancement"
    wks = _veto(
        {ORIGINAL_TEN_ARM: _neg(), MATCHED_MINUTES_TEN_ARM: _neg()},
        panel_weeks={
            "gold_2023_24": 25,
            "gold_2024_25": 19,
            "gold_pooled": 50,
            "silver_2025_26": 25,
        },
    )
    assert wks["overall"] == "insufficient_evidence_stop_advancement"


def test_veto_no_candidate() -> None:
    out = _veto(None, controls_present={ORIGINAL_TEN_ARM: True, MATCHED_MINUTES_TEN_ARM: False})
    assert out["overall"] == "no_candidate_stop_advancement"
    assert out["by_control"][ORIGINAL_TEN_ARM]["status"] == "no_candidate_not_evaluated"


# --- exposed panel array scoring ------------------------------------------------------


def test_score_panel_arrays_hand_checked() -> None:
    start = date(2023, 10, 16)  # a Monday
    days = [(start + timedelta(days=7 * w)).toordinal() for w in range(3) for _ in range(2)]
    y = [10.0, -10.0] * 3
    pred = [8.0, -8.0] * 3
    entry = score_panel_arrays(y, pred, days, expected_n=7)
    assert entry["n_scored"] == 6
    assert entry["n_missing_or_nonfinite"] == 1
    assert entry["coverage"] == pytest.approx(6 / 7)
    assert entry["n_nonempty_weeks_mon_sun_et"] == 3
    assert entry["rmse"] == pytest.approx(2.0)
    assert entry["mae"] == pytest.approx(2.0)
    assert entry["bias_actual_minus_pred"] == pytest.approx(0.0)


def test_score_panel_arrays_nonfinite_excluded() -> None:
    entry = score_panel_arrays(
        [1.0, float("inf")],
        [1.0, 2.0],
        [date(2024, 1, 1).toordinal()] * 2,
        expected_n=2,
    )
    assert entry["n_scored"] == 1 and entry["rmse"] == pytest.approx(0.0)


# --- layout-robust CLI guard (both layouts, #639 pattern) ------------------------------


def test_main_rejects_output_inside_repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import bil
    from bil.evaluation.m12_challenger_selection import main

    fake_repo = tmp_path / "fake-repo"
    fake_repo.mkdir()
    monkeypatch.chdir(fake_repo)
    inside = fake_repo / "should-not-exist-648.json"
    missing = tmp_path / "no-evidence-639.json"
    common = [
        "--evidence-637",
        str(missing),
        "--evidence-639",
        str(missing),
        "--evidence-642",
        str(missing),
        "--evidence-643",
        str(missing),
        "--evidence-644",
        str(missing),
        "--evidence-640",
        str(missing),
    ]
    with pytest.raises(SystemExit, match="outside the repository"):
        main(
            [
                *common,
                "--output",
                str(inside),
                "--manifest",
                str(missing),
                "--fixture",
                str(missing),
            ]
        )
    assert not inside.exists()
    monkeypatch.chdir(tmp_path)
    inside_pkg = Path(bil.__file__).resolve().parent / "should-not-exist-648.json"
    with pytest.raises(SystemExit, match="outside the repository"):
        main(
            [
                *common,
                "--output",
                str(inside_pkg),
                "--manifest",
                str(missing),
                "--fixture",
                str(missing),
            ]
        )
    assert not inside_pkg.exists()
    # Freeze mode guard fires identically, before any input loading.
    inside_freeze = fake_repo / "should-not-exist-freeze.json"
    monkeypatch.chdir(fake_repo)
    with pytest.raises(SystemExit, match="outside the repository"):
        main([*common, "--freeze-output", str(inside_freeze)])
    assert not inside_freeze.exists()
