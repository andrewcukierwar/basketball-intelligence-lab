"""Unit tests for DARKO M9.2 Kalman box-skill engine and M9.3 chronological aging curves."""

from __future__ import annotations

from datetime import date, timedelta

import numpy as np

from bil.features.box import FEATURES, Appearance
from bil.models.darko.aging import (
    AgeCurve,
    fit_chronological_aging_curves,
    player_age_years,
    summarize_aging_curves,
)
from bil.models.darko.kalman_skills import (
    StatKalmanParams,
    benchmark_kalman_skills,
    fit_kalman_params,
    project_skills_as_of,
)


def _app(
    *,
    pid: str,
    gid: str,
    day: date,
    mins: float = 30.0,
    pts: int = 15,
    fga: int = 12,
    fgm: int = 6,
    fg3a: int = 4,
    fg3m: int = 2,
    fta: int = 2,
    ftm: int = 1,
    ast: int = 4,
) -> Appearance:
    return Appearance.from_record(
        {
            "game_id": gid,
            "player_id": pid,
            "team_id": "1610612738",
            "opp_team_id": "1610612747",
            "game_date": day,
            "min": mins,
            "fgm": fgm,
            "fga": fga,
            "fg3m": fg3m,
            "fg3a": fg3a,
            "ftm": ftm,
            "fta": fta,
            "pts": pts,
            "oreb": 1,
            "dreb": 4,
            "ast": ast,
            "tov": 2,
            "stl": 1,
            "blk": 0,
            "pf": 2,
        }
    )


def test_kalman_rookie_vs_veteran_uncertainty_and_offseason_inflation() -> None:
    fga_feat = next(f for f in FEATURES if f.code == "fga_per_36")
    params = {
        fga_feat.code: StatKalmanParams(
            feature_code=fga_feat.code,
            prior_mean=12.0,
            prior_var=25.0,
            obs_var=64.0,
            q_day=0.01,
            q_off=4.0,
            rho_off=0.10,
            w_ref=36 * 60_000.0,
        )
    }

    apps: list[Appearance] = []
    start = date(2023, 11, 1)
    for i in range(30):
        apps.append(
            _app(pid="vet", gid=f"0022300{i:03d}", day=start + timedelta(days=2 * i), fga=20)
        )
    apps.append(_app(pid="rookie", gid="0022300900", day=start + timedelta(days=58), fga=20))

    in_season = project_skills_as_of(
        apps, params, {}, cutoff=start + timedelta(days=60), features=(fga_feat,)
    )
    assert in_season.variances["vet"][0] < in_season.variances["rookie"][0]
    assert in_season.means["vet"][0] > in_season.means["rookie"][0]

    next_season = project_skills_as_of(
        apps, params, {}, cutoff=date(2024, 10, 15), features=(fga_feat,)
    )
    assert next_season.variances["vet"][0] > in_season.variances["vet"][0]
    assert next_season.means["vet"][0] < in_season.means["vet"][0]


def test_kalman_strict_no_same_day_or_future_leakage() -> None:
    fga_feat = next(f for f in FEATURES if f.code == "fga_per_36")
    params = {
        fga_feat.code: StatKalmanParams(
            feature_code=fga_feat.code,
            prior_mean=12.0,
            prior_var=20.0,
            obs_var=50.0,
            q_day=0.01,
            q_off=2.0,
            rho_off=0.05,
            w_ref=36 * 60_000.0,
        )
    }
    cutoff = date(2024, 1, 10)
    base_apps = [_app(pid="p1", gid="0022300001", day=date(2024, 1, 5), fga=16)]
    future_apps = [
        *base_apps,
        _app(pid="p1", gid="0022300002", day=cutoff, fga=40),
        _app(pid="p1", gid="0022300003", day=date(2024, 1, 12), fga=50),
    ]
    s1 = project_skills_as_of(base_apps, params, {}, cutoff=cutoff, features=(fga_feat,))
    s2 = project_skills_as_of(future_apps, params, {}, cutoff=cutoff, features=(fga_feat,))
    assert s1.means["p1"] == s2.means["p1"]
    assert s1.variances["p1"] == s2.variances["p1"]


def test_fit_kalman_and_benchmark_beats_last10_on_noisy_synthetic() -> None:
    rng = np.random.default_rng(42)
    fga_feat = next(f for f in FEATURES if f.code == "fga_per_36")
    apps: list[Appearance] = []
    start = date(2022, 10, 20)
    for p_idx in range(15):
        true_fga = float(rng.normal(14.0, 4.0))
        for g_idx in range(40):
            day = start + timedelta(days=3 * g_idx)
            obs_fga = max(1, int(round(rng.normal(true_fga, 6.0))))
            apps.append(
                _app(
                    pid=f"p{p_idx}",
                    gid=f"00222{p_idx:02d}{g_idx:03d}",
                    day=day,
                    mins=36.0,
                    fga=obs_fga,
                )
            )

    split = start + timedelta(days=60)
    train = [a for a in apps if a.game_date < split]
    params = fit_kalman_params(train, {}, features=(fga_feat,), maxiter=40)
    res = benchmark_kalman_skills(
        apps,
        params,
        {},
        eval_start=split,
        eval_end=start + timedelta(days=150),
        features=(fga_feat,),
    )
    m = res[fga_feat.code]
    assert m["scored_rows"] > 100
    assert m["kalman_w_rmse"] < m["last10_w_rmse"]


def test_aging_curve_respects_cutoff_and_bounds() -> None:
    fga_feat = next(f for f in FEATURES if f.code == "fga_per_36")
    curve = AgeCurve(
        fga_feat.code, c0=0.0, c1=-0.2, c2=-0.02, ref_age=26.0, cap=1.5, transitions=50
    )
    assert curve.drift(20.0, 21.0) > 0.0
    assert curve.drift(33.0, 34.0) < 0.0
    assert curve.drift(25.0, 25.0) == 0.0
    assert player_age_years(date(2000, 1, 1), date(2026, 1, 1)) is not None

    apps = [_app(pid="p1", gid="0022200001", day=date(2023, 1, 1), fga=16)]
    curves = fit_chronological_aging_curves(
        apps, {"p1": date(2000, 1, 1)}, cutoff_date=date(2023, 1, 1), features=(fga_feat,)
    )
    assert curves[fga_feat.code].transitions == 0
    summary = summarize_aging_curves(curves)
    assert summary[fga_feat.code]["transitions"] == 0
