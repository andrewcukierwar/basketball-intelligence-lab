"""Unit tests for DARKO Box DPM and decayed prior-informed on-court DPM (M9.4 / #299)."""

from __future__ import annotations

from dataclasses import replace
from datetime import date, timedelta

import numpy as np
import pytest

from bil.features.box import FEATURES, Appearance
from bil.models.darko.dpm import (
    BOX_DPM_FEATURE_NAMES,
    KalmanSkillTracker,
    diagonal_posterior_variance,
    fit_box_dpm,
    fit_dpm_as_of,
    predict_box_dpm,
    predict_dpm_possessions,
)
from bil.models.darko.kalman_skills import StatKalmanParams, project_skills_as_of
from bil.models.darko.validation import _development_folds
from bil.models.rapm.multiseason import Analysis, Rows, Scenario, Temporal, build_matrix


def _dummy_params() -> dict[str, StatKalmanParams]:
    return {
        f.code: StatKalmanParams(
            feature_code=f.code,
            prior_mean=0.5 if f.scale == 1 else 5.0,
            prior_var=0.04 if f.scale == 1 else 4.0,
            obs_var=0.09 if f.scale == 1 else 9.0,
            q_day=1e-5,
            q_off=0.005,
            rho_off=0.1,
            w_ref=2_160_000.0 if f.scale > 1 else 5.0,
        )
        for f in FEATURES
    }


def _make_appearance(
    pid: str, day: date, gid: str, *, minutes: float = 30.0, fg2m: int = 4, fg2a: int = 8
) -> Appearance:
    fgm = fg2m + 2
    fga = fg2a + 5
    return Appearance.from_record(
        {
            "game_id": gid,
            "player_id": pid,
            "team_id": "1610612737",
            "opp_team_id": "1610612738",
            "game_date": day,
            "season_type": "regular",
            "min": minutes,
            "fgm": fgm,
            "fga": fga,
            "fg3m": 2,
            "fg3a": 5,
            "ftm": 3,
            "fta": 4,
            "oreb": 1,
            "dreb": 4,
            "ast": 4,
            "stl": 1,
            "blk": 1,
            "tov": 2,
            "pf": 2,
            "pts": 2 * fg2m + 6 + 3,
        }
    )


def test_kalman_tracker_matches_project_skills_as_of() -> None:
    params = _dummy_params()
    birthdates = {"101": date(1998, 5, 10), "102": date(2001, 2, 15)}
    apps = [
        _make_appearance("101", date(2022, 10, 20), "g1", minutes=32, fg2m=6, fg2a=10),
        _make_appearance("102", date(2022, 10, 20), "g1", minutes=24, fg2m=2, fg2a=6),
        _make_appearance("101", date(2022, 10, 24), "g2", minutes=35, fg2m=7, fg2a=11),
        _make_appearance("102", date(2022, 10, 28), "g3", minutes=28, fg2m=5, fg2a=9),
        _make_appearance("101", date(2023, 1, 15), "g4", minutes=30, fg2m=3, fg2a=9),
    ]
    tracker = KalmanSkillTracker(apps, params, birthdates)
    for cutoff in (date(2022, 10, 21), date(2022, 10, 25), date(2022, 11, 1), date(2023, 2, 1)):
        inc = tracker.advance_to(cutoff)
        ref = project_skills_as_of(apps, params, birthdates, cutoff=cutoff)
        assert inc.cutoff == ref.cutoff
        assert inc.games_played == ref.games_played
        assert inc.career_minutes == ref.career_minutes
        assert set(inc.means) == set(ref.means)
        for pid in ref.means:
            np.testing.assert_allclose(inc.means[pid], ref.means[pid], rtol=1e-12, atol=1e-12)
            np.testing.assert_allclose(
                inc.variances[pid], ref.variances[pid], rtol=1e-12, atol=1e-12
            )

    with pytest.raises(ValueError, match="monotonic"):
        tracker.advance_to(date(2022, 12, 1))


def test_box_dpm_ridge_gbdt_blend_fit_and_predict() -> None:
    rng = np.random.default_rng(7)
    n, k = 160, len(BOX_DPM_FEATURE_NAMES)
    x = rng.normal(0.0, 1.0, size=(n, k))
    y_off = 1.5 * x[:, 0] - 0.8 * x[:, 1] + 0.4 * (x[:, 2] > 0.0) + rng.normal(0.0, 0.3, n)
    y_def = -1.2 * x[:, 3] + 0.9 * x[:, 4] + rng.normal(0.0, 0.3, n)
    w = rng.uniform(500.0, 3000.0, size=n)

    for kind in ("ridge", "gbdt", "blend"):
        fit = fit_box_dpm(
            x,
            y_off,
            y_def,
            w,
            w,
            model_kind=kind,  # type: ignore[arg-type]
            train_cutoff=date(2023, 7, 1),
            ridge_alpha=10.0,
            gbdt_max_iter=30,
            gbdt_max_depth=2,
            gbdt_min_samples_leaf=10,
        )
        po, pd, vo, vd = predict_box_dpm(fit, x, np.full(n, 0.25))
        assert po.shape == (n,) and pd.shape == (n,)
        assert np.corrcoef(po, y_off)[0, 1] > 0.75
        assert np.corrcoef(pd, y_def)[0, 1] > 0.75
        # Cold-start players (var_ratio=1.0) must carry strictly larger variance than veterans (0.2).
        _, _, vo_cold, vd_cold = predict_box_dpm(fit, x[:2], np.array([1.0, 0.2]))
        assert vo_cold[0] > vo_cold[1]
        assert vd_cold[0] > vd_cold[1]


def _synthetic_analysis(seed: int = 11, n_poss: int = 500) -> tuple[Analysis, list[int]]:
    rng = np.random.default_rng(seed)
    pids = list(range(101, 121))  # 20 players
    true_off = {p: (3.0 if p == 101 else (-3.0 if p == 102 else 0.0)) for p in pids}
    true_def = {p: (2.0 if p == 103 else 0.0) for p in pids}

    start = date(2023, 10, 20)
    off_arr = np.empty((n_poss, 5), dtype=np.int64)
    def_arr = np.empty((n_poss, 5), dtype=np.int64)
    days = np.empty(n_poss, dtype=np.int64)
    games = np.empty(n_poss, dtype=np.int64)
    y = np.empty(n_poss, dtype=np.float64)

    for i in range(n_poss):
        perm = rng.choice(pids, size=10, replace=False)
        # Keep player 120 absent from on-court possessions so we can verify cold-start uncertainty.
        while 120 in perm:
            perm = rng.choice(pids, size=10, replace=False)
        off_arr[i] = perm[:5]
        def_arr[i] = perm[5:]
        day_offset = i // 10
        days[i] = (start + timedelta(days=day_offset)).toordinal()
        games[i] = day_offset
        mean_y = (
            110.0
            + sum(true_off[int(p)] for p in off_arr[i])
            - sum(true_def[int(p)] for p in def_arr[i])
        )
        y[i] = mean_y + rng.normal(0.0, 20.0)

    rows = Rows(
        season=np.full(n_poss, 2023, dtype=np.int64),
        playoff=np.zeros(n_poss, dtype=np.bool_),
        day=days,
        game=games,
        game_ids=tuple(f"g{g}" for g in range(int(games.max()) + 1)),
        team_game=np.zeros(n_poss, dtype=np.int64),
        possession_seq=np.arange(n_poss, dtype=np.int64),
        period=np.ones(n_poss, dtype=np.int64),
        y=y,
        offense=off_arr,
        defense=def_arr,
        context=np.zeros((n_poss, 1), dtype=np.float64),
        no_livedata=np.zeros(n_poss, dtype=np.bool_),
    )
    design = build_matrix(rows.offense, rows.defense)
    analysis = Analysis(rows, design, Scenario("primary", np.ones(n_poss, dtype=np.bool_)), [], [])
    return analysis, pids


def test_fit_dpm_as_of_zero_leakage_and_uncertainty_shrinkage() -> None:
    analysis, pids = _synthetic_analysis()
    params = _dummy_params()
    birthdates = {str(p): date(1997, 1, 1) for p in pids}
    apps = [_make_appearance(str(p), date(2023, 10, 25), f"g_{p}", minutes=30.0) for p in pids]
    cutoff = date(2023, 11, 20)
    skill = project_skills_as_of(apps, params, birthdates, cutoff=cutoff)

    # Fit a simple zero-centered Box DPM strictly before cutoff.
    rng = np.random.default_rng(3)
    x_tr = rng.normal(0.0, 1.0, size=(40, len(BOX_DPM_FEATURE_NAMES)))
    box_fit = fit_box_dpm(
        x_tr,
        rng.normal(0.0, 1.0, 40),
        rng.normal(0.0, 1.0, 40),
        np.ones(40),
        np.ones(40),
        model_kind="ridge",
        train_cutoff=date(2023, 7, 1),
    )

    snap = fit_dpm_as_of(
        analysis,
        cutoff=cutoff,
        skill_snapshot=skill,
        box_fit=box_fit,
        kalman_params=params,
        birthdates=birthdates,
        temporal=Temporal("H365", 1825, 365.0),
        offense_ridge=500.0,
        defense_ridge=500.0,
    )

    # Leakage guard: future box_fit train_cutoff or mismatched skill cutoff must raise.
    bad_box = fit_box_dpm(
        x_tr,
        rng.normal(0.0, 1.0, 40),
        rng.normal(0.0, 1.0, 40),
        np.ones(40),
        np.ones(40),
        model_kind="ridge",
        train_cutoff=cutoff,
    )
    with pytest.raises(ValueError, match="train_cutoff"):
        fit_dpm_as_of(
            analysis,
            cutoff=cutoff,
            skill_snapshot=skill,
            box_fit=bad_box,
            kalman_params=params,
            birthdates=birthdates,
            temporal=Temporal("H365", 1825, 365.0),
            offense_ridge=500.0,
            defense_ridge=500.0,
        )

    # Player 120 had 0 on-court possessions; active player 101 had many -> strictly smaller std.
    idx_101 = int(np.where(snap.player_ids == 101)[0][0])
    idx_120 = int(np.where(snap.player_ids == 120)[0][0])
    assert snap.eff_off_poss[idx_101] > 50.0
    assert snap.eff_off_poss[idx_120] == 0.0
    assert snap.total_std[idx_101] < snap.total_std[idx_120]

    # Introduce a future game revision with a debutant and the box-only player 120.
    # Neither the future roster nor its scores may affect a published snapshot.
    extra = analysis.rows.day >= cutoff.toordinal()
    first_future = np.flatnonzero(extra)[0]
    offense = analysis.rows.offense.copy()
    offense[first_future, :2] = (999, 120)
    y = analysis.rows.y.copy()
    y[first_future] = 700.0
    revised_rows = replace(analysis.rows, offense=offense, y=y)
    revised = Analysis(
        revised_rows, build_matrix(offense, revised_rows.defense), analysis.scenario, [], []
    )
    revised_snap = fit_dpm_as_of(
        revised,
        cutoff=cutoff,
        skill_snapshot=skill,
        box_fit=box_fit,
        kalman_params=params,
        birthdates={**birthdates, "999": date(2004, 1, 1)},
        temporal=Temporal("H365", 1825, 365.0),
        offense_ridge=500.0,
        defense_ridge=500.0,
    )
    np.testing.assert_array_equal(revised_snap.player_ids, snap.player_ids)
    assert 999 not in revised_snap.to_net_map()
    np.testing.assert_allclose(revised_snap.offense, snap.offense, atol=1e-9)
    np.testing.assert_allclose(revised_snap.defense, snap.defense, atol=1e-9)
    np.testing.assert_allclose(revised_snap.total_std, snap.total_std, atol=1e-9)

    # Scored predictions on rows after cutoff must be finite and exact shape.
    scored = np.flatnonzero(analysis.rows.day >= cutoff.toordinal()).astype(np.int64)
    p_full = predict_dpm_possessions(analysis, snap, scored, box_only=False)
    p_box = predict_dpm_possessions(analysis, snap, scored, box_only=True)
    assert p_full.shape == scored.shape and p_box.shape == scored.shape
    assert np.all(np.isfinite(p_full)) and np.all(np.isfinite(p_box))
    assert snap.to_net_map()[101] == pytest.approx(float(snap.total[idx_101]))
    assert snap.to_box_net_map()[101] == pytest.approx(
        float(snap.box_offense[idx_101] + snap.box_defense[idx_101])
    )


def test_bayesian_posterior_variance_strictly_monotonic_at_realistic_scale() -> None:
    """Regression test: posterior std must decrease strictly monotonically as n_eff grows."""
    sigma2_y = 14_250.0
    box_var = np.full(4, 0.85, dtype=np.float64)
    exposures = np.array([0.0, 500.0, 2000.0, 8000.0], dtype=np.float64)
    post_var = diagonal_posterior_variance(box_var, exposures, sigma2_y)
    assert post_var[0] == pytest.approx(0.85)
    assert np.all(np.diff(post_var) < 0.0)


def test_development_fold_uses_complete_prior_seasons_and_eligible_kalman_fit() -> None:
    last_days = {
        2018: date(2019, 6, 13),
        2019: date(2020, 10, 11),
        2020: date(2021, 7, 20),
        2021: date(2022, 6, 16),
        2022: date(2023, 6, 12),
    }
    logs = {s: [_make_appearance("101", day, str(s))] for s, day in last_days.items()}
    targets = {
        f"contiguous@{day + timedelta(days=1)}": {
            (earlier, 101): (1.0, 1.0, 800.0, 800.0) for earlier in logs if earlier <= season
        }
        for season, day in last_days.items()
    }
    before = _development_folds(logs, targets, {})
    logs[2021].append(_make_appearance("101", date(2022, 1, 1), "new", fg2m=0))
    after = _development_folds(logs, targets, {})
    fold = before[2021]
    assert fold.cutoff == date(2021, 7, 21)
    assert fold.last_game == date(2021, 7, 20)
    assert fold.evaluation_origin == "contiguous@2022-06-17"
    # Three appearances, including both delayed season finales, each at 30 minutes.
    assert fold.train[0][-1, -2] == pytest.approx(np.log1p(90.0))
    assert after[2021].params == fold.params
    np.testing.assert_array_equal(after[2021].train[0], fold.train[0])
    assert not np.array_equal(after[2021].validation[0], fold.validation[0])
    assert after[2022].params != before[2022].params
