"""Issue #639 regularized ensemble + team form (synthetic, hand-checked)."""

from __future__ import annotations

import os
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pytest

from bil.evaluation.m12_ensemble_teamform import (
    FEATURE_NAMES,
    TeamStateConfig,
    _within_team_permuted_residuals,
    _within_team_signed_residuals,
    add_raw_teamdaily,
    apply_boosted_correction,
    apply_ridge_correction,
    apply_spline_correction,
    assert_panel_eligibility,
    build_correction_features,
    candidate_power_analytic,
    deranged_team_perm,
    evaluate_margin_gate,
    fit_boosted_correction,
    fit_logit2,
    fit_ridge_correction,
    fit_spline_correction,
    fit_stack,
    generate_correction_preds,
    generate_prob_recalibration,
    generate_stack_preds,
    leave_one_arm_out_scores,
    score_candidates,
    team_state_preds,
)
from bil.evaluation.m12_panels import (
    ARM_AUDIT,
    B2B_CONTROL,
    DEV_CUTOFF,
    PRIOR_ONLY,
    CandidateArm,
    ForecastGame,
    HistoryGame,
    Panel,
    SnapshotRecord,
    build_panel,
)

TEAMS = ("A", "B", "C", "D")


def _game(
    gid: str, day: date, *, season: int = 2021, home: str = "A", away: str = "B", **kw: object
) -> ForecastGame:
    return ForecastGame(gid, season, day, home, away, **kw)  # type: ignore[arg-type]


def _weekly_games(
    n_weeks: int = 30, *, start: date = date(2021, 10, 19), season: int = 2021
) -> list[ForecastGame]:
    games: list[ForecastGame] = []
    gid = 0
    for w in range(n_weeks):
        day = start + timedelta(days=7 * w)
        for home, away in (("A", "B"), ("C", "D"), ("A", "C"), ("B", "D")):
            gid += 1
            games.append(
                _game(
                    f"G{gid:04d}",
                    day + timedelta(days=gid % 3),
                    season=season,
                    home=home,
                    away=away,
                )
            )
    return games


def _rmse(pairs: list[tuple[float, float]]) -> float:
    return float(np.sqrt(np.mean([(a - b) ** 2 for a, b in pairs])))


# --- import / eligibility discipline ------------------------------------------------------


def test_fs_free_import(tmp_path: Path) -> None:
    src = Path(__file__).resolve().parents[1] / "src"
    env = {**os.environ, "PYTHONPATH": str(src)}
    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            "from bil.evaluation.m12_ensemble_teamform import VERSION; print(VERSION)",
        ],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert proc.returncode == 0, proc.stderr
    assert "m12-ensemble-teamform-issue-639-v1" in proc.stdout


def test_only_pipm_bpm_eligible_parents() -> None:
    eligible = {a for a, (audit, _line) in ARM_AUDIT.items() if audit == "pre_dev_constants"}
    assert eligible == {"pipm_classic", "bpm_bpm2"}
    assert ARM_AUDIT["darko_dpm"][0] == "dev_tuned"
    assert ARM_AUDIT["epm_v2"][0] == "dev_tuned"


def test_fail_closed_on_cutoff_and_non_dev_season() -> None:
    late = _game("LATE", DEV_CUTOFF, season=2022)
    with pytest.raises(ValueError, match="cutoff"):
        team_state_preds([late], {"LATE": 1.0}, {"LATE": 0.0})
    with pytest.raises(ValueError, match="cutoff"):
        generate_stack_preds(
            [late], {"LATE": 1.0}, {"p": {"LATE": 0.0}}, ("p",), "ols", {"LATE": 0.0}
        )
    old = _game("OLD", date(2021, 1, 4), season=2020)
    with pytest.raises(ValueError, match="not a dev fold"):
        team_state_preds([old], {"OLD": 1.0}, {"OLD": 0.0})


# --- stack fits ----------------------------------------------------------------------------


def test_ols_equal_ridge_simplex_recovery() -> None:
    rng = np.random.default_rng(0)
    x = rng.normal(0, 5, (500, 2))
    y = 2.0 + 0.3 * x[:, 0] + 0.7 * x[:, 1] + rng.normal(0, 0.5, 500)
    ols = fit_stack(x, y, "ols")
    assert ols.intercept == pytest.approx(2.0, abs=0.2)
    assert ols.coef[0] == pytest.approx(0.3, abs=0.05)
    assert ols.coef[1] == pytest.approx(0.7, abs=0.05)
    eq = fit_stack(x, y, "equal_calibrated")
    assert eq.coef[0] == pytest.approx(eq.coef[1])
    assert eq.scale_sum == pytest.approx(1.0, abs=0.1)
    ridge = fit_stack(x, y, "ridge_to_equal")
    assert ridge.coef[0] == pytest.approx(0.3, abs=0.15)
    assert ridge.coef[1] == pytest.approx(0.7, abs=0.15)
    simp = fit_stack(x, y, "simplex_common_scale")
    assert simp.coef[0] >= 0.0 and simp.coef[1] >= 0.0
    assert simp.scale_sum == pytest.approx(1.0, abs=0.15)
    assert simp.coef[1] / simp.scale_sum == pytest.approx(0.7, abs=0.06)


def test_ridge_to_equal_shrinks_deviation_vs_ols() -> None:
    rng = np.random.default_rng(4)
    x1 = rng.normal(0, 5, 600)
    x = np.column_stack([x1, x1 + rng.normal(0, 0.3, 600)])  # near-collinear
    y = x1 + rng.normal(0, 3.0, 600)
    ols = fit_stack(x, y, "ols")
    ridge = fit_stack(x, y, "ridge_to_equal")
    dev_ols = abs(ols.coef[0] - ols.coef[1])
    dev_ridge = abs(ridge.coef[0] - ridge.coef[1])
    assert dev_ridge < dev_ols


def test_simplex_k10_recovers_dominant_arm() -> None:
    rng = np.random.default_rng(2)
    x = rng.normal(0, 5, (500, 10))
    y = 0.8 * x[:, 3] + rng.normal(0, 0.5, 500)
    model = fit_stack(x, y, "simplex_common_scale")
    assert int(np.argmax(model.coef)) == 3
    assert model.coef[3] == pytest.approx(0.8, abs=0.15)
    assert all(c >= -1e-9 for c in model.coef)


def test_weekly_stack_fallback_and_mutation_invariance() -> None:
    rng = np.random.default_rng(3)
    games = _weekly_games(20)
    parents = {
        "p1": {g.game_id: float(rng.normal(0, 3)) for g in games},
        "p2": {g.game_id: float(rng.normal(0, 3)) for g in games},
    }
    labels = {g.game_id: float(rng.normal(0, 8)) for g in games}
    base = {g.game_id: 0.0 for g in games}
    preds, fallback, checkpoints = generate_stack_preds(
        games, labels, parents, ("p1", "p2"), "ols", base, min_train=40
    )
    assert fallback  # early weeks fall back, labelled
    assert checkpoints[0]["fallback"] is True
    assert all(c["pool_max_known_before_checkpoint"] for c in checkpoints)
    mutated = dict(labels)
    mutated[games[-1].game_id] = 999.0
    preds2, _fb2, _cp2 = generate_stack_preds(
        games, mutated, parents, ("p1", "p2"), "ols", base, min_train=40
    )
    assert all(preds[g.game_id] == preds2[g.game_id] for g in games[:-1])


def test_leave_one_arm_out_audit() -> None:
    rng = np.random.default_rng(5)
    games = _weekly_games(40)
    p_good = {g.game_id: float(rng.normal(0, 4)) for g in games}
    parents = {
        "good": p_good,
        "noise": {g.game_id: float(rng.normal(0, 4)) for g in games},
    }
    labels = {g.game_id: 0.9 * p_good[g.game_id] + float(rng.normal(0, 2)) for g in games}
    base = {g.game_id: 0.0 for g in games}
    out = leave_one_arm_out_scores(games, labels, parents, ("good", "noise"), base)
    assert out["dropped"]["good"]["delta_rmse_without_minus_full"] > 0.2
    assert out["dropped"]["noise"]["delta_rmse_without_minus_full"] < 0.1


# --- team residual state --------------------------------------------------------------------


def _persistent_bias_fixture(
    seed: int = 1, n_weeks: int = 30
) -> tuple[list[ForecastGame], dict[str, float], dict[str, float]]:
    rng = np.random.default_rng(seed)
    games = _weekly_games(n_weeks)
    labels = {}
    for g in games:
        bias = 5.0 if g.home_team == "A" else (-3.0 if g.home_team == "C" else 0.0)
        labels[g.game_id] = bias + float(rng.normal(0, 5))
    base = {g.game_id: 0.0 for g in games}
    return games, labels, base


def test_team_state_recovers_persistent_bias_and_same_day_invariance() -> None:
    games, labels, base = _persistent_bias_fixture()
    pred, _corr, _audit = team_state_preds(games, labels, base)
    late = games[-40:]
    base_rmse = _rmse([(labels[g.game_id], base[g.game_id]) for g in late])
    state_rmse = _rmse([(labels[g.game_id], pred[g.game_id]) for g in late])
    assert state_rmse < base_rmse - 0.5
    g0 = games[0]
    mutated = dict(labels)
    mutated[g0.game_id] = 999.0
    pred2, _c, _a = team_state_preds(games, mutated, base)
    same_day = [g.game_id for g in games if g.day == g0.day]
    assert all(pred[x] == pred2[x] for x in same_day)
    assert any(pred[g.game_id] != pred2[g.game_id] for g in games if g.day > g0.day)


def test_team_state_zero_residual_stays_zero() -> None:
    games = _weekly_games(10)
    labels = {g.game_id: 3.0 for g in games}
    base = {g.game_id: 3.0 for g in games}
    pred, corr, _audit = team_state_preds(games, labels, base)
    assert all(v == 0.0 for v in corr.values())
    assert pred == base


def test_team_state_season_churn_shrink_exact_half() -> None:
    games21, labels21, base21 = _persistent_bias_fixture(n_weeks=20)
    games22 = _weekly_games(3, start=date(2022, 10, 18), season=2022)
    games = [*games21, *games22]
    labels = {**labels21, **{g.game_id + "22": 8.0 for g in games22}}
    # Re-key the 2022 games to unique ids consistent with labels.
    games22u = [
        _game(g.game_id + "22", g.day, season=2022, home=g.home_team, away=g.away_team)
        for g in games22
    ]
    games = [*games21, *games22u]
    labels = {**labels21, **{g.game_id: 8.0 for g in games22u}}
    base = {g.game_id: 0.0 for g in games}
    _p, corr_shrunk, audit = team_state_preds(games, labels, base)
    _p2, corr_none, _a2 = team_state_preds(
        games, labels, base, config=TeamStateConfig(season_churn_shrink=1.0)
    )
    first22 = sorted(games22u, key=lambda g: (g.day, g.game_id))[0].game_id
    assert corr_shrunk[first22] == pytest.approx(0.5 * corr_none[first22])
    assert any(r.get("event") == "season_boundary_roster_churn_shrink" for r in audit)


def test_team_id_and_recency_placebos_break_recovery() -> None:
    games, labels, base = _persistent_bias_fixture()
    true_pred, _c, _a = team_state_preds(games, labels, base)
    perm = {"A": "C", "B": "A", "C": "D", "D": "B"}
    placebo, _cp, _ap = team_state_preds(
        games, labels, base, team_perm=perm, perm_is_update_only=True
    )
    recency, _cr, _ar = team_state_preds(games, labels, base, residual_perm_seed=535)
    late = games[-40:]
    true_rmse = _rmse([(labels[g.game_id], true_pred[g.game_id]) for g in late])
    placebo_rmse = _rmse([(labels[g.game_id], placebo[g.game_id]) for g in late])
    recency_rmse = _rmse([(labels[g.game_id], recency[g.game_id]) for g in late])
    assert placebo_rmse > true_rmse + 0.5
    assert recency_rmse > true_rmse
    assert any(abs(true_pred[k] - placebo[k]) > 1e-9 for k in true_pred)


def test_raw_teamdaily_exact_addition() -> None:
    out = add_raw_teamdaily({"g1": 2.0, "g2": -1.0}, {"g1": 3.5, "g2": -2.0})
    assert out == {"g1": 5.5, "g2": -3.0}


# --- correction features + models ------------------------------------------------------------


def test_correction_features_strictly_earlier() -> None:
    games = _weekly_games(12)
    schedule = list(games)
    rng = np.random.default_rng(6)
    pa = {g.game_id: float(rng.normal(0, 3)) for g in games}
    pb = {g.game_id: float(rng.normal(0, 3)) for g in games}
    base = {g.game_id: 1.0 for g in games}
    b2b = {g.game_id: 1.5 for g in games}
    feats = build_correction_features(games, schedule, pa, pb, base, b2b)
    future = _game("FUT", games[-1].day + timedelta(days=30), home="A", away="B")
    feats2 = build_correction_features(games, [*schedule, future], pa, pb, base, b2b)
    assert feats == feats2
    assert len(feats[games[0].game_id]) == len(FEATURE_NAMES) == 10
    assert feats[games[0].game_id][FEATURE_NAMES.index("support_min_log1p")] == 0.0


def test_correction_models_direct_recovery() -> None:
    rng = np.random.default_rng(7)
    n = 900
    x = rng.normal(0, 1, (n, 4))
    resid_lin = 2.0 * x[:, 0] - 1.0 * x[:, 2] + rng.normal(0, 0.5, n)
    ridge = fit_ridge_correction(x[:600], resid_lin[:600])
    pred_r = apply_ridge_correction(ridge, x[600:])
    assert (
        _rmse(list(zip(resid_lin[600:].tolist(), (resid_lin[600:] - pred_r).tolist()))) is not None
    )
    assert (
        float(np.sqrt(np.mean((resid_lin[600:] - pred_r) ** 2)))
        < float(np.sqrt(np.mean(resid_lin[600:] ** 2))) * 0.6
    )
    # Additive nonlinear: hinge shape in x0.
    resid_nl = 4.0 * np.maximum(x[:, 0] - 0.5, 0.0) + rng.normal(0, 0.5, n)
    spline = fit_spline_correction(x[:600], resid_nl[:600])
    pred_s = apply_spline_correction(spline, x[600:])
    assert (
        float(np.sqrt(np.mean((resid_nl[600:] - pred_s) ** 2)))
        < float(np.sqrt(np.mean(resid_nl[600:] ** 2))) * 0.7
    )
    # Interaction: depth-two trees should beat zero and ridge.
    resid_int = np.where((x[:, 0] > 0) & (x[:, 1] > 0), 6.0, 0.0) + rng.normal(0, 0.7, n)
    boost = fit_boosted_correction(x[:600], resid_int[:600], n_trees=40)
    pred_b = apply_boosted_correction(boost, x[600:])
    ridge_i = fit_ridge_correction(x[:600], resid_int[:600])
    pred_ri = apply_ridge_correction(ridge_i, x[600:])
    rmse_zero = float(np.sqrt(np.mean(resid_int[600:] ** 2)))
    rmse_b = float(np.sqrt(np.mean((resid_int[600:] - pred_b) ** 2)))
    rmse_r = float(np.sqrt(np.mean((resid_int[600:] - pred_ri) ** 2)))
    assert rmse_b < rmse_zero * 0.75
    assert rmse_b < rmse_r


def test_correction_weekly_oof_only() -> None:
    rng = np.random.default_rng(8)
    games = _weekly_games(25)
    labels = {g.game_id: float(rng.normal(0, 8)) for g in games}
    base = {g.game_id: 0.0 for g in games}
    pa = {g.game_id: float(rng.normal(0, 3)) for g in games}
    pb = {g.game_id: float(rng.normal(0, 3)) for g in games}
    feats = build_correction_features(games, list(games), pa, pb, base, base)
    preds, _fb, checkpoints = generate_correction_preds(games, labels, base, feats, min_train=60)
    assert all(c["pool_max_known_before_checkpoint"] for c in checkpoints)
    # Zero-correction weeks equal the base exactly.
    first_week = [g.game_id for g in games[:4]]
    assert all(preds["boosted"][gid] == 0.0 for gid in first_week)
    mutated = dict(labels)
    mutated[games[-1].game_id] = 999.0
    preds2, _f2, _c2 = generate_correction_preds(games, mutated, base, feats, min_train=60)
    for model in ("ridge", "spline", "boosted"):
        assert all(preds[model][g.game_id] == preds2[model][g.game_id] for g in games[:-1])


# --- probability recalibration -----------------------------------------------------------------


def test_logit_recalibration_recovers_scale_and_leaves_margins() -> None:
    rng = np.random.default_rng(9)
    margin = rng.normal(0, 10, 2000)
    p_true = 1.0 / (1.0 + np.exp(-(0.4 + 0.09 * margin)))
    win = (rng.random(2000) < p_true).astype(np.float64)
    a, b = fit_logit2(margin, win)
    assert a == pytest.approx(0.4, abs=0.15)
    assert b == pytest.approx(0.09, abs=0.02)
    games = _weekly_games(15)
    labels = {g.game_id: float(rng.normal(0, 10)) for g in games}
    margins = {g.game_id: float(rng.normal(0, 6)) for g in games}
    before = dict(margins)
    probs, _fb, _cp = generate_prob_recalibration(games, labels, margins, min_train=30)
    assert margins == before  # margin head untouched
    assert all(0.0 < v < 1.0 for v in probs.values())


def test_calibration_only_cannot_pass_margin_gate() -> None:
    bad = evaluate_margin_gate(
        fold_deltas_vs_both={
            "2021": {"prior_only_team": 0.01, "b2b_control": 0.01},
            "2022": {"prior_only_team": 0.01, "b2b_control": 0.01},
        },
        pooled_week_upper_vs_both={"prior_only_team": -0.1, "b2b_control": -0.1},
        pooled_holm_reject_vs_both={"prior_only_team": True, "b2b_control": True},
        max_slice_rel_harm_vs_b2b=0.0,
        coverage_vs_both_min=1.0,
        n_weeks_pooled=50,
    )
    assert bad["passes_margin_gate"] is False  # fold point estimates not negative
    good = evaluate_margin_gate(
        fold_deltas_vs_both={
            "2021": {"prior_only_team": -0.2, "b2b_control": -0.1},
            "2022": {"prior_only_team": -0.2, "b2b_control": -0.1},
        },
        pooled_week_upper_vs_both={"prior_only_team": -0.05, "b2b_control": -0.05},
        pooled_holm_reject_vs_both={"prior_only_team": True, "b2b_control": True},
        max_slice_rel_harm_vs_b2b=0.01,
        coverage_vs_both_min=1.0,
        n_weeks_pooled=50,
    )
    assert good["passes_margin_gate"] is True


# --- scoring / Holm scope / placebo null ---------------------------------------------------------


def test_score_candidates_holm_excludes_diagnostic_and_placebo_null() -> None:
    rng = np.random.default_rng(10)
    games = _weekly_games(30)
    y = rng.normal(0, 13, len(games))
    labels = {g.game_id: float(v) for g, v in zip(games, y, strict=True)}
    ctrl_a = {g.game_id: float(v + rng.normal(0, 0.4)) for g, v in zip(games, y, strict=True)}
    preds_by_arm = {
        PRIOR_ONLY: ctrl_a,
        B2B_CONTROL: {
            g.game_id: float(v + rng.normal(0, 0.4)) for g, v in zip(games, y, strict=True)
        },
        "cand_primary": {
            g.game_id: float(v + rng.normal(0, 0.4)) for g, v in zip(games, y, strict=True)
        },
        "cand_diag": {g.game_id: float(v) for g, v in zip(games, y, strict=True)},
    }
    scores = score_candidates(
        games=games,
        labels=labels,
        preds_by_arm=preds_by_arm,
        eligible_candidates=("cand_primary",),
        diagnostic_candidates=("cand_diag",),
        draws=400,
    )
    pooled = scores["pooled"]
    assert "cand_diag_minus_b2b_control" not in pooled["contrasts_primary"]
    assert "cand_diag_minus_b2b_control" in pooled["contrasts_diagnostic"]
    assert scores["holm_scope"]["diagnostic_excluded"] == ["cand_diag"]
    # Exchangeable null candidate (same noise scale as controls): CI covers 0.
    wk = pooled["contrasts_primary"]["cand_primary_minus_b2b_control"]["week"]
    assert wk["ci95"] is not None and wk["ci95"][0] <= 0.0 <= wk["ci95"][1]


# --- CLI / overwrite discipline ---------------------------------------------------------------------


def test_refuse_overwrite_run_evidence(tmp_path: Path) -> None:
    from bil.evaluation.m12_ensemble_teamform import run_evidence

    target = tmp_path / "evidence.json"
    target.write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="Refusing to overwrite"):
        run_evidence(data_root=tmp_path, fixture_dir=None, output=target)


def test_main_rejects_output_inside_repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """B0: guard fires fail-fast (before any input loading) in any layout.

    The inside path is derived from the cwd tree (monkeypatched to a fake repo
    dir), not from the test file location, so this passes identically in a
    checkout and in a pip-installed layout.  The data root does not exist: if
    the guard did not fire first, this would raise FileNotFoundError instead.
    """
    import bil
    from bil.evaluation.m12_ensemble_teamform import main

    fake_repo = tmp_path / "fake-repo"
    fake_repo.mkdir()
    monkeypatch.chdir(fake_repo)
    inside = fake_repo / "should-not-exist-639.json"
    missing_data = tmp_path / "no-such-data-root"
    with pytest.raises(SystemExit, match="outside the repository"):
        main(["--data-root", str(missing_data), "--output", str(inside)])
    assert not inside.exists()
    # Also refuse outputs inside the bil package tree even from an unrelated cwd.
    monkeypatch.chdir(tmp_path)
    inside_pkg = Path(bil.__file__).resolve().parent / "should-not-exist-639.json"
    with pytest.raises(SystemExit, match="outside the repository"):
        main(["--data-root", str(missing_data), "--output", str(inside_pkg)])
    assert not inside_pkg.exists()


# --- #653 repair: derangement / within-team placebo ------------------------------------------


def test_deranged_team_perm_is_derangement_for_all_placebo_seeds() -> None:
    teams30 = [f"T{i:02d}" for i in range(30)]
    for seed in (535, 1001, 1002, 1003, 1004, 1005):
        perm = deranged_team_perm(teams30, seed)
        assert set(perm) == set(teams30)
        assert set(perm.values()) == set(teams30)
        assert all(perm[t] != t for t in teams30)
    perm4 = deranged_team_perm(["A", "B", "C", "D"], 535)
    assert all(perm4[t] != t for t in ("A", "B", "C", "D"))


def test_within_team_permutation_preserves_team_multisets() -> None:
    rng = np.random.default_rng(11)
    games = _weekly_games(15)
    labels = {g.game_id: float(rng.normal(0, 9)) for g in games}
    base = {g.game_id: 0.0 for g in games}
    orig = _within_team_signed_residuals(games, labels, base)
    permuted = _within_team_permuted_residuals(games, labels, base, seed=535)
    assert set(permuted) == set(orig)
    for team in orig:
        assert sorted(permuted[team]) == sorted(orig[team])
    assert any(permuted[t] != orig[t] for t in orig)


def test_within_team_recency_placebo_breaks_recovery() -> None:
    games, labels, base = _persistent_bias_fixture()
    true_pred, _c, _a = team_state_preds(games, labels, base)
    placebo, _cp, _ap = team_state_preds(games, labels, base, within_team_residual_perm_seed=535)
    late = games[-40:]
    true_rmse = _rmse([(labels[g.game_id], true_pred[g.game_id]) for g in late])
    placebo_rmse = _rmse([(labels[g.game_id], placebo[g.game_id]) for g in late])
    # Within-team permutation preserves each team's residual level (multiset), so it need
    # only lose the timing benefit: strictly worse than the true ordering here, and different.
    assert placebo_rmse > true_rmse
    assert any(abs(true_pred[k] - placebo[k]) > 1e-9 for k in true_pred)


# --- #653 repair: power wiring ------------------------------------------------------------------


def test_power_block_wiring_roles_and_perturbations() -> None:
    rng = np.random.default_rng(12)
    n = 300
    y = rng.normal(2, 13, n)
    labels = {f"G{i}": float(v) for i, v in enumerate(y)}
    cand = {f"G{i}": float(v + rng.normal(0, 12)) for i, v in enumerate(y)}
    b2b = {f"G{i}": float(v + rng.normal(0, 13)) for i, v in enumerate(y)}
    prior = {f"G{i}": float(v + rng.normal(0, 13.5)) for i, v in enumerate(y)}
    block = candidate_power_analytic(
        labels=labels, candidate_preds=cand, b2b_preds=b2b, prior_preds=prior, n_games=n
    )
    assert block["control_a"] == B2B_CONTROL
    assert block["control_b"] == PRIOR_ONLY
    # rmse_a is the b2b *control* RMSE, never the candidate RMSE.
    assert block["rmse_a_control"] == pytest.approx(
        float(np.sqrt(np.mean([(labels[k] - b2b[k]) ** 2 for k in labels])))
    )
    assert block["candidate_rmse_pooled"] != pytest.approx(block["rmse_a_control"])
    # SE for side a uses rmse_a (b2b) as its scale.
    expected_se = block["sd_a"] / (2.0 * block["rmse_a_control"] * np.sqrt(n))
    assert block["analytic"]["control_a"]["se_delta_rmse"] == pytest.approx(expected_se)
    # Perturbing prior errors moves sd_b only; perturbing candidate moves both sds
    # but leaves both control RMSEs unchanged.
    prior2 = {k: v + float(rng.normal(0, 4)) for k, v in prior.items()}
    block_p = candidate_power_analytic(
        labels=labels, candidate_preds=cand, b2b_preds=b2b, prior_preds=prior2, n_games=n
    )
    assert block_p["sd_b"] != pytest.approx(block["sd_b"])
    assert block_p["sd_a"] == pytest.approx(block["sd_a"])
    assert block_p["rmse_a_control"] == pytest.approx(block["rmse_a_control"])
    cand2 = {k: v + float(rng.normal(0, 4)) for k, v in cand.items()}
    block_c = candidate_power_analytic(
        labels=labels, candidate_preds=cand2, b2b_preds=b2b, prior_preds=prior, n_games=n
    )
    assert block_c["sd_a"] != pytest.approx(block["sd_a"])
    assert block_c["sd_b"] != pytest.approx(block["sd_b"])
    assert block_c["rmse_a_control"] == pytest.approx(block["rmse_a_control"])
    assert block_c["rmse_b_control"] == pytest.approx(block["rmse_b_control"])


# --- #653 repair: eligibility assertion ----------------------------------------------------------


def _synthetic_panel_with_clean_arm() -> Panel:
    all_games = _weekly_games(12)
    history = [HistoryGame(g, 5.0) for g in all_games[:32]]
    eval_games = all_games[32:]
    records = {g.game_id: SnapshotRecord("m", "a" * 64, g.day, g.season) for g in eval_games}
    arm = CandidateArm(
        "clean_parent",
        {g.game_id: 5.0 for g in eval_games},
        snapshot_records=records,
        tuning_audit="pre_dev_constants",
    )
    labels = {g.game_id: 5.0 for g in eval_games}
    return build_panel(history, eval_games, eval_labels=labels, candidate_arms=[arm])


def test_assert_panel_eligibility_passes_and_fails_closed() -> None:
    panel = _synthetic_panel_with_clean_arm()
    out = assert_panel_eligibility(panel, required=("clean_parent",))
    assert out["assertion"] == "passed"
    assert {c["arm"] for c in out["checked_cells"]} == {"clean_parent"}
    with pytest.raises(ValueError, match="not pre_dev_constants"):
        assert_panel_eligibility(panel, required=("epm_v2",))
    with pytest.raises(ValueError, match="panel eligibility"):
        assert_panel_eligibility(panel, required=("pipm_classic",))
