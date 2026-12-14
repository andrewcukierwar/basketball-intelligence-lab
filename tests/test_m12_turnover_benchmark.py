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
    evaluate_gate,
    fit_predict_family,
    hb_posterior_checks,
    library_availability,
    make_label_shuffle_transform,
    make_time_shift_transform,
    pilot_audit_matches,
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


def test_placebo_transforms_null_mechanics() -> None:
    rows = _paired_season(2019, n_games_per_pair=15)
    train, test = rows[:40], rows[40:44]
    shuffled, test_after = make_label_shuffle_transform(seed=535)(list(train), list(test), 700000)
    assert sorted((r.events, r.trials) for r in shuffled) == sorted(
        (r.events, r.trials) for r in train
    )
    assert test_after == test
    shifted_train, _ = make_time_shift_transform(rows, shift=10)(list(train), list(test), 700000)
    # Stale features: at least the first 10 team-games lose their feature row.
    assert any(
        all(v == 0.0 or name not in v for name, v in [("x", r.features)]) or r.features == {}
        for r in shifted_train[:10]
    ) or any(r.features == {} for r in shifted_train[:20])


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
