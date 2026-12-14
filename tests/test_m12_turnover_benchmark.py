"""Issue #640 turnover benchmark (synthetic, hand-checked where stated)."""

from __future__ import annotations

import math
import os
import subprocess
import sys
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path

import pytest

from bil.evaluation.m12_turnover_benchmark import (
    BASE_FEATURES,
    CONFIG_GRIDS,
    DEV_FOLDS,
    ROLE_FEATURES,
    TurnoverRow,
    build_features,
    calibration_bins,
    downstream_transfer,
    evaluate_gate,
    fit_predict_family,
    hb_posterior_checks,
    head_to_head_contrasts,
    library_availability,
    make_label_shuffle_transform,
    make_time_shift_transform,
    pilot_audit_matches,
    run_benchmark,
    score_scope,
    season_block_inner,
    weekly_walk_forward,
    write_evidence_json,
)

TEAMS = ("1610612737", "1610612738", "1610612739", "1610612740")
ROOT = Path(__file__).resolve().parents[1]


def _row(
    gid: str,
    team: str,
    opp: str,
    season: int,
    day: date,
    *,
    events: int = 14,
    trials: int = 100,
    home: bool = True,
    feats: dict[str, float] | None = None,
) -> TurnoverRow:
    base = {n: 0.0 for n in BASE_FEATURES}
    base.update({n: 0.0 for n in ROLE_FEATURES})
    base["league_logit"] = math.log(0.14 / 0.86)
    base["is_home"] = 1.0 if home else 0.0
    if feats:
        base.update(feats)
    return TurnoverRow(
        game_id=gid,
        team_id=team,
        opp_team_id=opp,
        season=season,
        day=day,
        tier="gold",
        admitted=True,
        pilot_present=True,
        is_home=home,
        events=events,
        trials=trials,
        pilot_tov_live=7,
        pilot_tov_dead=7,
        pilot_tov_other=0,
        pilot_tov_team_only=0,
        minutes=48.0,
        points=110,
        fgm=40,
        fga=85,
        fg3m=12,
        fg3a=34,
        ftm=20,
        fta=26,
        features=base,
    )


def _paired_season(
    season: int, n_games_per_pair: int = 30, *, seed_events: int = 14
) -> list[TurnoverRow]:
    rows: list[TurnoverRow] = []
    start = date(season, 10, 19)
    k = 0
    pairs = [(TEAMS[0], TEAMS[1]), (TEAMS[2], TEAMS[3]), (TEAMS[0], TEAMS[2]), (TEAMS[1], TEAMS[3])]
    for a, b in pairs:
        for i in range(n_games_per_pair):
            k += 1
            day = start + timedelta(days=7 * (i // 3) + (k % 2))
            gid = f"002{season}000{k:04d}"
            ev_a = seed_events + (i % 5) - 2
            ev_b = seed_events + ((i + 2) % 5) - 2
            rows.append(_row(gid, a, b, season, day, events=ev_a, home=True))
            rows.append(_row(gid, b, a, season, day, events=ev_b, home=False))
    return rows


def test_config_grids_at_most_six_per_family() -> None:
    for family, grid in CONFIG_GRIDS.items():
        assert 1 <= len(grid) <= 6, family
        names = [name for name, _cfg in grid]
        assert len(names) == len(set(names))


def test_library_availability_shape() -> None:
    avail = library_availability()
    for name in ("numpy", "scipy", "sklearn", "lightgbm", "xgboost", "catboost", "pygam", "tabpfn"):
        assert name in avail
        assert avail[name]["status"] in ("available", "missing")


def test_fail_closed_dev_cutoff() -> None:
    late = _row("0022200001", TEAMS[0], TEAMS[1], 2022, date(2023, 8, 1), home=True)
    early = _row("0022200001", TEAMS[1], TEAMS[0], 2022, date(2023, 8, 1), home=False)
    with pytest.raises(ValueError, match="cutoff"):
        weekly_walk_forward([late, early], "logistic", {"lam": 10.0}, BASE_FEATURES, (2022,))


def test_season_block_inner_rejects_overlapping_train() -> None:
    # Train-season row dated after the inner test season starts (impossible in
    # real pins) must fail closed rather than leak.
    train_rows = _paired_season(2019, n_games_per_pair=8)
    train_rows = [
        replace(r, day=date(2020, 11, 1)) if i == 0 else r for i, r in enumerate(train_rows)
    ]
    test_rows = _paired_season(2020, n_games_per_pair=8)
    with pytest.raises(ValueError, match="inner leak"):
        season_block_inner(train_rows + test_rows, "logistic", BASE_FEATURES, (2020,))


def test_weekly_walk_forward_earlier_only_and_finite() -> None:
    rows = _paired_season(2019, n_games_per_pair=25) + _paired_season(2021, n_games_per_pair=25)
    preds, failures, meta = weekly_walk_forward(
        rows, "logistic", {"lam": 10.0}, BASE_FEATURES, (2021,)
    )
    expected = {r.key for r in rows if r.season == 2021 and r.admitted}
    assert set(preds) == expected
    assert all(0.001 <= p <= 0.999 and math.isfinite(p) for p in preds.values())
    assert meta["n_weeks"] >= 5
    _ = failures


def test_build_features_future_mutation_invariant() -> None:
    rows = _paired_season(2019, n_games_per_pair=12)
    built = build_features(rows, {}, {})
    by_key = {r.key: r for r in built}
    early_key = min(by_key, key=lambda k: by_key[k].day)
    early_feats = dict(by_key[early_key].features)
    mutated = [replace(r, events=99) if r.day > by_key[early_key].day else r for r in rows]
    rebuilt = build_features(mutated, {}, {})
    rebuilt_by_key = {r.key: r for r in rebuilt}
    assert rebuilt_by_key[early_key].features == early_feats
    # every BASE/ROLE feature name exists (nan allowed for missing history)
    for r in built:
        for name in BASE_FEATURES + ROLE_FEATURES:
            assert name in r.features


def test_same_date_mutation_invariance() -> None:
    # Whole-date batches: mutating any other row on the SAME date (including
    # the same game's opponent row) cannot change a row's features.
    d0, d1 = date(2019, 10, 19), date(2019, 10, 26)
    rows = [
        _row("0021900001", TEAMS[0], TEAMS[1], 2019, d0, events=14, home=True),
        _row("0021900001", TEAMS[1], TEAMS[0], 2019, d0, events=16, home=False),
        _row("0021900002", TEAMS[0], TEAMS[1], 2019, d1, events=12, home=True),
        _row("0021900002", TEAMS[1], TEAMS[0], 2019, d1, events=18, home=False),
        _row("0021900003", TEAMS[2], TEAMS[3], 2019, d1, events=20, home=True),
        _row("0021900003", TEAMS[3], TEAMS[2], 2019, d1, events=9, home=False),
    ]
    built = build_features(rows, {}, {})
    target_before = {r.key: r for r in built}[("0021900002", TEAMS[0])]
    mutated = [
        replace(r, events=99) if r.day == d1 and r.key != target_before.key else r for r in rows
    ]
    rebuilt = build_features(mutated, {}, {})
    target_after = {r.key: r for r in rebuilt}[("0021900002", TEAMS[0])]
    assert target_after.features == target_before.features


def test_placebo_transforms_null_mechanics() -> None:
    rows = _paired_season(2019, n_games_per_pair=15)
    train, test = rows[:40], rows[40:44]
    shuffled, test_after = make_label_shuffle_transform(seed=535)(list(train), list(test), 700000)
    assert sorted((r.events, r.trials) for r in shuffled) == sorted(
        (r.events, r.trials) for r in train
    )
    assert test_after == test


def test_time_shift_mapping_and_collapse_direction() -> None:
    # Alternating strong signal: team A's rate flips every game and its
    # signal feature flips with it.  A 1-game time shift therefore flips
    # every test feature, which must worsen MAE sharply (collapse direction)
    # and change most predictions -- not merely empty the feature dicts.
    games: list[TurnoverRow] = []
    start = date(2019, 10, 19)
    for i in range(60):
        day = start + timedelta(days=7 * i)
        ev_a = 30 if i % 2 == 0 else 2
        sig = 3.0 if i % 2 == 0 else -3.0
        gid = f"002190{i:04d}"
        games.append(
            _row(
                gid,
                TEAMS[0],
                TEAMS[1],
                2019,
                day,
                events=ev_a,
                home=True,
                feats={"off_logit_diff_exp": sig},
            )
        )
        games.append(
            _row(
                gid,
                TEAMS[1],
                TEAMS[0],
                2019,
                day,
                events=14,
                home=False,
                feats={"off_logit_diff_exp": 0.0},
            )
        )
    train = games[:80]
    test = [r for r in games[80:] if r.team_id == TEAMS[0]]
    assert len(test) == 20
    tf = make_time_shift_transform(games, shift=1)
    _tr_shifted, test_shifted = tf(list(train), list(test), 700000)
    # Exact mapping: shifted features of test game i equal team A's row i-1.
    a_rows = [r for r in games if r.team_id == TEAMS[0]]
    for shifted_row, original in zip(test_shifted, test, strict=True):
        idx = a_rows.index(original)
        assert (
            shifted_row.features["off_logit_diff_exp"]
            == a_rows[idx - 1].features["off_logit_diff_exp"]
        )
    avail = library_availability()
    if avail["scipy"]["status"] != "available":
        pytest.skip("scipy unavailable")
    preds_plain = fit_predict_family("logistic", {"lam": 10.0}, train, test, BASE_FEATURES)
    preds_shift = fit_predict_family("logistic", {"lam": 10.0}, train, test_shifted, BASE_FEATURES)

    def _mae(preds: list[float]) -> float:
        return sum(abs((r.rate or 0.0) - p) for r, p in zip(test, preds, strict=True)) / len(test)

    assert _mae(preds_shift) > _mae(preds_plain) + 0.05
    assert sum(1 for a, b in zip(preds_plain, preds_shift, strict=True) if abs(a - b) > 0.05) >= 15


def test_calibration_sanity_perfect_predictions() -> None:
    rows: list[TurnoverRow] = []
    preds: list[float] = []
    start = date(2021, 10, 19)
    for i in range(100):
        ev = 5 + (i % 20)
        r = _row(
            f"002210{i:04d}",
            TEAMS[0],
            TEAMS[1],
            2021,
            start + timedelta(days=i),
            events=ev,
            trials=100,
        )
        rows.append(r)
        preds.append(ev / 100.0)
    bins = calibration_bins(rows, preds, n_bins=5)
    assert len(bins) == 5
    for b in bins:
        assert b["actual_rate"] is not None
        assert abs(float(b["mean_predicted"]) - float(b["actual_rate"])) < 0.02


def test_pilot_audit_matches_zero_counts() -> None:
    got = {
        "team_games_compared": 2438,
        "mismatched_team_games": 0,
        "sum_difference_pilot_minus_box": 0,
    }
    pub = {"team_games": 2438, "mismatched_team_games": 0, "sum_difference": 0}
    assert pilot_audit_matches(got, pub) is True
    assert pilot_audit_matches({}, pub) is False


def test_refuse_overwrite(tmp_path: Path) -> None:
    out = tmp_path / "evidence.json"
    write_evidence_json(out, {"a": 1})
    with pytest.raises(FileExistsError):
        write_evidence_json(out, {"a": 2})


def test_gate_negative_when_candidate_loses() -> None:
    def con(delta: float) -> dict[str, object]:
        return {
            "vs_strongest_control": "ctrl_555_candidate",
            "mae_delta_week": {
                "delta": delta,
                "ci95": [delta - 0.001, delta + 0.001],
                "p_two_sided": 0.5,
            },
        }

    fold_scores = {
        "2021": {"n_weeks": 25, "contrasts": {"cand": con(0.001)}},
        "2022": {"n_weeks": 25, "contrasts": {"cand": con(0.001)}},
    }
    pooled = {
        "contrasts": {"cand": con(0.001)},
        "holm_week_mae": {"cand": {"p": 0.5, "p_holm": 0.5, "reject05": False}},
        "arms": {"cand": {"coverage": 1.0}},
    }
    slices = {
        "opening_weeks_lt3": {"n": 500, "rel_change_candidate_vs_control": 0.0},
        "low_support_season_games_lt8": {"n": 500, "rel_change_candidate_vs_control": 0.0},
        "high_churn_new_min_share_ge_015": {"n": 500, "rel_change_candidate_vs_control": 0.0},
        "high_exposure_trials_ge_median": {"n": 500, "rel_change_candidate_vs_control": 0.0},
    }
    gate = evaluate_gate(fold_scores, pooled, "cand", slices)
    assert gate["pass"] is False
    assert gate["checks"]["fold_2021_delta_negative"] is False


def test_score_scope_detects_perfect_challenger() -> None:
    rows = _paired_season(2021, n_games_per_pair=25)
    perfect = {r.key: float(r.rate or 0.14) for r in rows}
    league = {r.key: 0.14 for r in rows}
    ctrl_candidate = {r.key: 0.15 for r in rows}
    preds = {
        "ctrl_league": league,
        "ctrl_555_control": league,
        "ctrl_555_candidate": ctrl_candidate,
        "ctrl_trailing_last10": league,
        "perfect": perfect,
    }
    scored = score_scope(rows, preds, ["perfect"], draws=200, seed=535)
    assert scored["arms"]["perfect"]["mae"] == pytest.approx(0.0, abs=1e-12)
    delta = scored["contrasts"]["perfect"]["mae_delta_week"]["delta"]
    assert delta < 0


def test_hb_posterior_checks_synthetic() -> None:
    rows = _paired_season(2019, n_games_per_pair=30) + _paired_season(2020, n_games_per_pair=30)
    checks = hb_posterior_checks(rows, {"sd_off": 0.35, "sd_def": 0.35}, draws=20)
    assert checks["approximation"].startswith("MAP_with_laplace")
    ppc = checks["posterior_predictive"]
    assert 0.0 <= float(ppc["interval90_coverage_on_training_rows"]) <= 1.0
    assert (
        abs(
            float(ppc["replicated_trial_weighted_rate_mean"])
            - float(ppc["observed_trial_weighted_rate"])
        )
        < 0.02
    )


def test_mlp_tiny_fit_runs() -> None:
    avail = library_availability()
    if avail["sklearn"]["status"] != "available":
        pytest.skip("sklearn unavailable")
    rows = _paired_season(2019, n_games_per_pair=30)
    cfg = {"hidden": (8,), "alpha": 1.0, "max_iter": 30}
    preds = fit_predict_family("mlp", cfg, rows[:120], rows[120:140], BASE_FEATURES, seeds=(535,))
    assert len(preds) == 20
    assert all(0.001 <= p <= 0.999 for p in preds)


def test_head_to_head_contrasts_detect_tree_advantage() -> None:
    rows = _paired_season(2021, n_games_per_pair=25)
    perfect = {r.key: float(r.rate or 0.14) for r in rows}
    const = {r.key: 0.14 for r in rows}
    preds = {
        "logistic": const,
        "lightgbm": perfect,
        "xgboost": const,
        "catboost": perfect,
        "logistic_roles": const,
        "lightgbm_roles": perfect,
    }
    out = head_to_head_contrasts(rows, preds, draws=200, seed=535)
    assert set(out["contrasts"]) == {
        "lightgbm_minus_logistic",
        "xgboost_minus_logistic",
        "catboost_minus_logistic",
        "lightgbm_roles_minus_logistic_roles",
    }
    lgbm = out["contrasts"]["lightgbm_minus_logistic"]
    assert lgbm["status"] == "scored"
    assert float(lgbm["mae_delta_week"]["delta"]) < 0
    assert float(lgbm["mae_delta_week"]["ci95"][1]) < 0
    # Identical predictions -> zero delta, Holm present for the family.
    xgb = out["contrasts"]["xgboost_minus_logistic"]["mae_delta_week"]
    assert float(xgb["delta"]) == pytest.approx(0.0, abs=1e-12)
    assert "xgboost_minus_logistic" in out["holm_week_mae"]


def test_downstream_team_count_metrics_and_rmse_ci() -> None:
    rows = _paired_season(2021, n_games_per_pair=20) + _paired_season(2022, n_games_per_pair=20)
    arms = ("a", "b")
    preds = {arm: {r.key: 0.14 if arm == "a" else 0.18 for r in rows} for arm in arms}
    out = downstream_transfer(rows, preds, {}, arms=arms, bootstrap_draws=100)
    pooled_arm = out["scopes"]["pooled"]["arms"]["a"]
    assert pooled_arm["team_points_mae"] is not None
    assert pooled_arm["team_points_rmse"] is not None
    assert pooled_arm["turnover_count_mae"] is not None
    assert pooled_arm["turnover_count_rmse"] is not None
    boot = out["scopes"]["pooled"]["margin_rmse_delta_week_bootstrap_diagnostic"]
    assert boot["ci95"] is not None
    assert boot["label"] == "diagnostic_week_bootstrap_not_a_gate"


def test_gate_opening_slice_inconclusive_without_20_weeks() -> None:
    def con(delta: float) -> dict[str, object]:
        return {
            "vs_strongest_control": "ctrl_555_candidate",
            "mae_delta_week": {"delta": delta, "ci95": [delta - 0.001, delta + 0.001]},
        }

    fold_scores = {
        "2021": {"n_weeks": 25, "contrasts": {"cand": con(-0.001)}},
        "2022": {"n_weeks": 25, "contrasts": {"cand": con(-0.001)}},
    }
    pooled = {
        "contrasts": {"cand": con(-0.001)},
        "holm_week_mae": {"cand": {"p": 0.001, "p_holm": 0.001, "reject05": True}},
        "arms": {"cand": {"coverage": 1.0}},
    }
    slices = {
        "opening_weeks_lt3": {"n": 537, "n_weeks": 6, "rel_change_candidate_vs_control": -0.03},
        "low_support_season_games_lt8": {
            "n": 480,
            "n_weeks": 25,
            "rel_change_candidate_vs_control": -0.01,
        },
        "high_churn_new_min_share_ge_015": {
            "n": 500,
            "n_weeks": 25,
            "rel_change_candidate_vs_control": -0.01,
        },
        "high_exposure_trials_ge_median": {
            "n": 500,
            "n_weeks": 25,
            "rel_change_candidate_vs_control": -0.01,
        },
    }
    gate = evaluate_gate(fold_scores, pooled, "cand", slices)
    opening = gate["safety_slices"]["opening_weeks_lt3"]
    assert opening["supported"] is False
    assert opening["inconclusive"] is True
    assert opening["n_weeks"] == 6
    # Other supported slices pass, so the gate outcome is unchanged here.
    assert gate["checks"]["safety_slices_no_more_than_2pct_harm"] is True


def test_cost_ledger_and_head_to_head_in_benchmark() -> None:
    avail = library_availability()
    if avail["scipy"]["status"] != "available" or avail["lightgbm"]["status"] != "available":
        pytest.skip("scipy/lightgbm unavailable")
    rows: list[TurnoverRow] = []
    for season in (2019, 2020, 2021, 2022):
        rows.extend(_paired_season(season, n_games_per_pair=30))
    const = {r.key: 0.14 for r in rows}
    bench = run_benchmark(
        rows,
        const,
        const,
        {},
        families=("logistic", "lightgbm"),
        bootstrap_draws=100,
        include_placebos=False,
        include_downstream=False,
        include_stress=False,
    )
    cost = bench["cost"]
    assert cost["cost_cap_status"].startswith("NOT_IMPLEMENTED_DEVIATION")
    stages = {rec["stage"] for rec in cost["ledger"]}
    assert "inner_selection" in stages
    assert "outer_weekly" in stages
    assert "logistic" in cost["by_family_totals"]
    assert bench["head_to_head_trees_vs_logit"]["pooled"]["pairs"]


def test_fs_free_import_in_clean_subprocess(tmp_path: Path) -> None:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT / "src")
    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            "import bil.evaluation.m12_turnover_benchmark as m; print(m.VERSION)",
        ],
        cwd=str(tmp_path),
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert "m12-turnover-issue-640-v1" in proc.stdout
    assert DEV_FOLDS == (2021, 2022)
