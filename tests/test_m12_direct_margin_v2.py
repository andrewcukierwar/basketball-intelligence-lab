"""Issue #686 direct-margin v2 fixtures (synthetic, data-free)."""

from __future__ import annotations

import csv
import math
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pytest

from bil.models.m12_direct_margin_v2 import (
    ALL_FEATURES,
    ARM_A,
    ARM_B,
    ARM_C,
    ARM_D,
    ARM_SPECS,
    FEATURE_PENALTIES,
    GameContextV2,
    GameExampleV2,
    MappingAvailabilityMinutes,
    OOFRecord,
    Pure39Minutes,
    _assert_context_orientation,
    _box_season_label,
    arm_metrics_v2,
    build_context_by_game,
    dev_panel_evaluation,
    eligible_pool,
    feature_penalties,
    feature_row,
    fit_head_v2,
    fit_platt,
    load_extended_games_and_logs,
    load_pace_csv_v2,
    load_ratings_source,
    score_all_seasons,
)


def _ex(
    game_id: int,
    day: date,
    *,
    season: int = 2023,
    margin: float = 0.0,
    netdiff: float = 0.0,
    pace: float = 100.0,
    neutral: bool = False,
    tov_home: float | None = None,
    tov_away: float | None = None,
    **kw: object,
) -> GameExampleV2:
    return GameExampleV2(
        game_id=game_id,
        game_id_str=f"{game_id:010d}",
        season=season,
        day=day,
        home_team="1610612738",
        away_team="1610612747",
        neutral=neutral,
        margin=margin,
        netdiff_slots=netdiff,
        prior_netdiff_slots=0.5 * netdiff,
        pace_rolling=pace,
        tov_home_rate=tov_home,
        tov_away_rate=tov_away,
        **kw,  # type: ignore[arg-type]
    )


def _series(
    n: int,
    *,
    season: int = 2023,
    start: date = date(2023, 10, 24),
    gid0: int = 1000,
) -> list[GameExampleV2]:
    """Games every 2 days; margin = 2 + 0.9*netdiff + 0.5*b2b_home (exact truth)."""
    out = []
    for i in range(n):
        x = float((i % 21) - 10)
        b2b_home = 1.0 if i % 5 == 0 else 0.0
        out.append(
            _ex(
                gid0 + i,
                start + timedelta(days=2 * i),
                season=season,
                margin=2.0 + 0.9 * x + 0.5 * b2b_home,
                netdiff=x,
                pace=100.0 + (i % 3) - 1.0,
                b2b_home=b2b_home,
            )
        )
    return out


def test_feature_row_hand_computed_and_penalties_predeclared() -> None:
    e = _ex(
        1,
        date(2023, 10, 24),
        margin=5.0,
        netdiff=10.0,
        pace=104.0,
        rest_diff_cap3=2.0,
        b2b_home=1.0,
        b2b_away=0.0,
        travel_away_log1p_km=math.log1p(1000.0 * 1.60934),
        tz_shift_away=-3.0,
        altitude_flag=1.0,
        tov_home=0.12,
        tov_away=0.16,
    )
    row = dict(zip(ALL_FEATURES, feature_row(e, ALL_FEATURES), strict=True))
    assert row["netdiff_slots"] == pytest.approx(10.0)
    assert row["home_ind"] == pytest.approx(1.0)
    assert row["rest_diff_cap3"] == pytest.approx(2.0)
    assert row["b2b_home"] == pytest.approx(1.0)
    assert row["pace_dev"] == pytest.approx(4.0)
    assert row["netdiff_x_pace"] == pytest.approx(10.0 * 4.0 / 100.0)
    # tov differential favours home when away turns it over more: pace*(away-home)
    assert row["tov_diff_pace"] == pytest.approx(104.0 * 0.04)
    pens = dict(zip(ALL_FEATURES, feature_penalties(ALL_FEATURES), strict=True))
    assert pens["netdiff_slots"] == 10.0
    assert pens["home_ind"] == 10.0
    assert pens["tov_diff_pace"] == 100.0
    assert pens["rest_diff_cap3"] == 100.0
    assert FEATURE_PENALTIES == pens


def test_home_zero_at_neutral_and_tov_missing_prior_flagged_by_none() -> None:
    neutral = _ex(1, date(2023, 10, 24), neutral=True)
    assert neutral.home_ind == 0.0
    assert feature_row(neutral, ("home_ind",))[0] == 0.0
    missing = _ex(2, date(2023, 10, 24))
    assert missing.tov_home_rate is None and missing.tov_away_rate is None
    # Both missing -> prior substitution cancels: differential exactly 0.
    assert feature_row(missing, ("tov_diff_pace",))[0] == pytest.approx(0.0)


def test_label_maturity_future_and_same_day_games_cannot_enter_fit() -> None:
    pool = _series(60)
    checkpoint = date(2024, 1, 1).toordinal()
    spec = ARM_SPECS[ARM_A]
    head = fit_head_v2(pool, checkpoint_ord=checkpoint, eval_season=2023, spec=spec)
    assert head.n_train < 60
    assert head.train_max_known_ord is not None and head.train_max_known_ord < checkpoint
    # Game played the day before the checkpoint has known_ord == checkpoint: excluded.
    same_day = _ex(9999, date(2023, 12, 31), margin=999.0, netdiff=999.0)
    head2 = fit_head_v2(pool + [same_day], checkpoint_ord=checkpoint, eval_season=2023, spec=spec)
    assert head2.n_train == head.n_train
    assert head2.coefficient("netdiff_slots") == pytest.approx(head.coefficient("netdiff_slots"))
    # Future season cannot enter either.
    future = _ex(8888, date(2024, 10, 22), season=2024, margin=999.0, netdiff=999.0)
    head3 = fit_head_v2(pool + [future], checkpoint_ord=checkpoint, eval_season=2023, spec=spec)
    assert head3.n_train == head.n_train


def test_ridge_recovers_linear_truth_and_fallback_labelled() -> None:
    pool = _series(80)
    checkpoint = date(2024, 3, 1).toordinal()
    head = fit_head_v2(pool, checkpoint_ord=checkpoint, eval_season=2023, spec=ARM_SPECS[ARM_B])
    assert not head.fallback
    assert head.coefficient("netdiff_slots") == pytest.approx(0.9, abs=0.05)
    # b2b_home truth is +0.5 but the predeclared penalty 100 on a sparse binary
    # column shrinks it hard toward zero; sign and shrinkage are the contract.
    assert 0.0 < head.coefficient("b2b_home") < 0.5
    # Tiny pool -> labelled possession-form fallback.
    tiny = fit_head_v2(pool[:5], checkpoint_ord=checkpoint, eval_season=2023, spec=ARM_SPECS[ARM_A])
    assert tiny.fallback and tiny.n_train == 5
    assert tiny.coefficient("home_ind") == pytest.approx(0.0)
    assert tiny.coefficient("netdiff_slots") == pytest.approx(1.0, abs=0.02)


def test_platt_calibration_earlier_season_oof_only() -> None:
    # Deterministic-ish won from margin_hat sign with noise-free separation.
    pool = _series(80, season=2022, start=date(2022, 10, 18), gid0=500)
    eval_pool = _series(40, season=2023, start=date(2023, 10, 24), gid0=2000)
    oof = [
        OOFRecord(e.game_id, e.season, e.known_ord, float(e.margin), float(0.9 * e.netdiff_slots))
        for e in pool
    ]
    # Same-season (2023) OOF records must never enter a 2023 calibration.
    same_season = [
        OOFRecord(e.game_id, e.season, e.known_ord, float(-e.margin), float(50.0))
        for e in eval_pool
    ]
    head = fit_head_v2(
        pool + eval_pool,
        checkpoint_ord=date(2024, 2, 1).toordinal(),
        eval_season=2023,
        spec=ARM_SPECS[ARM_C],
        oof_records=oof + same_season,
        min_calibration=30,
    )
    assert not head.cal_fallback
    assert head.cal_n == len(oof)
    assert head.cal_beta > 0
    # Direct Platt unit check: steeper-than-identity truth recovers beta > 1-ish.
    hat = np.array([-8.0, -4.0, -2.0, -1.0, 1.0, 2.0, 4.0, 8.0] * 10)
    won = hat > 0
    alpha, beta = fit_platt(hat, won, sigma=10.0)
    assert math.isfinite(alpha) and beta > 0


def test_walk_forward_future_mutation_cannot_change_earlier_preds() -> None:
    s2022 = _series(70, season=2022, start=date(2022, 10, 18), gid0=500)
    s2023 = _series(70, season=2023, start=date(2023, 10, 24), gid0=2000)
    scores = score_all_seasons(s2022 + s2023)
    before = {a: scores[a][2022].pred.copy() for a in scores}
    mutated = [
        _ex(e.game_id, e.day, season=e.season, margin=999.0, netdiff=e.netdiff_slots)
        if e.season == 2023
        else e
        for e in s2022 + s2023
    ]
    scores2 = score_all_seasons(mutated)
    for a in before:
        np.testing.assert_allclose(scores2[a][2022].pred, before[a])
    # 2023 gets calibrated arm-b/c probs once an earlier-season pool exists
    # (calibration may still fall back at the very first 2023 checkpoint).
    assert np.isfinite(scores[ARM_C][2023].prob).all()
    metrics = arm_metrics_v2(
        scores[ARM_C][2023].margin, scores[ARM_C][2023].pred, scores[ARM_C][2023].prob
    )
    assert metrics["n"] == 70
    assert metrics["margin_rmse"] is not None and metrics["margin_rmse"] < 5.0
    assert metrics["win_log_loss"] is not None and metrics["win_log_loss"] < 0.69


def test_availability_view_pluggable_and_withheld_when_absent() -> None:
    day = date(2023, 10, 24)
    provider = MappingAvailabilityMinutes({("1610612738", 2023, day.isoformat()): {1: 240.0}})
    assert provider.project("1610612738", 2023, day) == {1: 240.0}
    assert provider.project("1610612747", 2023, day) is None  # withheld, never parity-filled
    # Arm (d) spec is the (c) feature set on the availability view.
    assert ARM_SPECS[ARM_D].features == ARM_SPECS[ARM_C].features
    assert ARM_SPECS[ARM_D].minutes_view == "availability"
    # Pure39 provider delegates to project_minutes with the parity name.
    pure = Pure39Minutes(index=object())
    assert pure.name == "pure39"
    # Scoring the availability spec over synthetic examples works when the
    # caller built those examples from availability minutes.
    pool = _series(50)
    scored = score_all_seasons(pool, specs={ARM_D: ARM_SPECS[ARM_D]})
    assert np.isfinite(scored[ARM_D][2023].pred).all()


def _context_row(game_id: str, team: int, opp: int, home: bool, **kw: object) -> dict[str, object]:
    base: dict[str, object] = {
        "game_id": game_id,
        "game_date": "2023-10-24",
        "season": 2023,
        "team_id": team,
        "opponent_id": opp,
        "designated_home": home,
        "neutral_site": False,
        "city": "Cleveland",
        "venue_elevation_city_ft": None,
        "denver_or_salt_lake": False,
        "rest_days": 2.0,
        "b2b": False,
        "travel_miles": 0.0,
        "timezone_change_hours": 0.0,
    }
    base.update(kw)
    return base


def test_context_pairing_neutral_altitude_travel() -> None:
    rows = [
        _context_row(
            "0022300001",
            1610612747,
            1610612738,
            False,
            travel_miles=1000.0,
            rest_days=1.0,
            b2b=True,
            timezone_change_hours=-3.0,
        ),
        _context_row("0022300001", 1610612738, 1610612747, True, rest_days=3.0),
        _context_row(
            "0022300002",
            1610612747,
            1610612738,
            False,
            neutral_site=True,
            city="Denver",
            denver_or_salt_lake=True,
            venue_elevation_city_ft=5280.0,
        ),
        _context_row(
            "0022300002",
            1610612738,
            1610612747,
            True,
            neutral_site=True,
            city="Denver",
            denver_or_salt_lake=True,
            venue_elevation_city_ft=5280.0,
        ),
        _context_row("0022300003", 1610612747, 1610612738, False),
        _context_row(
            "0022300003",
            1610612738,
            1610612747,
            True,
            city="Denver",
            denver_or_salt_lake=True,
            venue_elevation_city_ft=5280.0,
        ),
    ]
    ctx = build_context_by_game(rows)
    g1 = ctx[22300001]
    assert g1.designated_home_id == "1610612738"
    assert g1.designated_away_id == "1610612747"
    assert not g1.neutral and g1.b2b_away and not g1.b2b_home
    assert g1.travel_miles_away == pytest.approx(1000.0)
    assert g1.tz_shift_away == pytest.approx(-3.0)
    assert g1.altitude_flag == 0.0
    # Neutral-site Denver game: no altitude flag (home term also zero downstream).
    assert ctx[22300002].neutral and ctx[22300002].altitude_flag == 0.0
    assert ctx[22300003].altitude_flag == 1.0
    # Type sanity for the frozen dataclass the builder consumes.
    assert isinstance(g1, GameContextV2)


def test_context_orientation_crosscheck_fail_closed() -> None:
    ctx = GameContextV2(
        neutral=False,
        rest_home=2.0,
        rest_away=1.0,
        b2b_home=False,
        b2b_away=True,
        travel_miles_home=0.0,
        travel_miles_away=500.0,
        tz_shift_away=-3.0,
        altitude_flag=0.0,
        designated_home_id="1610612738",
        designated_away_id="1610612747",
    )
    _assert_context_orientation(  # exact match passes silently
        ctx, home_team="1610612738", away_team="1610612747", game_id=22300001
    )
    with pytest.raises(ValueError, match="orientation mismatch"):
        _assert_context_orientation(
            ctx, home_team="1610612747", away_team="1610612738", game_id=22300001
        )
    with pytest.raises(ValueError, match="orientation mismatch"):
        _assert_context_orientation(
            ctx, home_team="1610612738", away_team="1610612766", game_id=22300001
        )


def _ratings_csv(path: Path, *, leak: bool = False, blank_fit: bool = False) -> None:
    from bil.models.m12_impact import RATING_FIELDNAMES

    rows = []
    for fold, season, origin in (
        ("history_2020", 2020, "2020-12-01"),
        ("gold_2023_24", 2023, "2023-10-24"),
    ):
        rows.append(
            {
                "player_id": 1,
                "origin_date": origin,
                "as_of_date": origin,
                "season_start_year": season,
                "team_id_at_origin": "1610612738",
                "team_source": "synthetic",
                "off_per100": 1.0,
                "def_per100": -1.0,
                "net_per100": 0.0,
                "o_impact": 1.0,
                "d_impact": -1.0,
                "total_impact": 0.0,
                "prior_off_per100": 0.5,
                "prior_def_per100": -0.5,
                "residual_off_per100": 0.5,
                "residual_def_per100": -0.5,
                "uncertainty_off_per100": 1.0,
                "uncertainty_def_per100": 1.0,
                "uncertainty_net_per100": 1.0,
                "scoring_intercept_per100": 110.0,
                "exposure_off_before_origin": 100.0,
                "exposure_def_before_origin": 100.0,
                "residual_exposure_off": 10.0,
                "residual_exposure_def": 10.0,
                "prior_appearances": 5,
                "fallback_status": "supported",
                "skills_fallback_any_included": "False",
                "in_prior_evidence_universe": "True",
                "appearing_on_origin_date": "False",
                "residual_fit_through": "" if blank_fit else (origin if leak else "2020-04-10"),
                "arm_status": "synthetic",
                "fold_label": fold,
                "exploratory_pre_cutoff": "False",
                "evidence_label": "synthetic",
            }
        )
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=RATING_FIELDNAMES)
        writer.writeheader()
        writer.writerows(rows)


def test_ratings_source_sha_fold_map_and_leak_guard(tmp_path: Path) -> None:
    good = tmp_path / "ratings.csv"
    _ratings_csv(good)
    source = load_ratings_source(good)
    assert source.seasons == [2020, 2023]
    assert source.fold_by_season == {2020: "history_2020", 2023: "gold_2023_24"}
    table = source.table_for(2023, date(2023, 10, 24))
    assert table is not None and not table[1]
    stale = source.table_for(2023, date(2023, 10, 31))
    assert stale is not None and stale[1]  # strictly-earlier fallback, flagged
    assert source.table_for(2023, date(2023, 10, 1)) is None  # never a later origin
    with pytest.raises(ValueError, match="sha256 mismatch"):
        load_ratings_source(good, expected_sha256="0" * 64)
    bad = tmp_path / "leaky.csv"
    _ratings_csv(bad, leak=True)
    with pytest.raises(ValueError, match="residual_fit_through"):
        load_ratings_source(bad)
    blank = tmp_path / "blank.csv"
    _ratings_csv(blank, blank_fit=True)
    with pytest.raises(ValueError, match="blank residual_fit_through"):
        load_ratings_source(blank)
    dup = tmp_path / "dup.csv"
    lines = good.read_text(encoding="utf-8").splitlines()
    dup.write_text("\n".join([*lines, lines[1]]) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="duplicate ratings row"):
        load_ratings_source(dup)


def test_ratings_shared_fold_spanning_two_seasons(tmp_path: Path) -> None:
    base = tmp_path / "ratings.csv"
    _ratings_csv(base)
    lines = base.read_text(encoding="utf-8").splitlines()
    shared = tmp_path / "shared_fold.csv"
    shared.write_text(
        "\n".join([lines[0], lines[1], lines[2].replace("gold_2023_24", "history_2020")]) + "\n",
        encoding="utf-8",
    )
    source = load_ratings_source(shared)
    assert source.seasons == [2020, 2023]
    assert source.fold_by_season == {2020: "history_2020", 2023: "history_2020"}
    assert source.season_by_fold == {"history_2020": (2020, 2023)}
    assert source.table_for(2023, date(2023, 10, 24)) is not None
    # Same (fold, origin) carrying two seasons fails closed.
    parts = lines[1].split(",")
    parts[3] = "2023"  # season_start_year column, same fold + origin as lines[1]
    conflict = tmp_path / "conflict.csv"
    conflict.write_text("\n".join([lines[0], lines[1], ",".join(parts)]) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="multiple seasons"):
        load_ratings_source(conflict)


def test_pace_csv_loader(tmp_path: Path) -> None:
    path = tmp_path / "pace.csv"
    path.write_text(
        "game_id,pace_rolling_team,pace_candidate\n22300001,101.5,100.25\n22300002,99.0,\n",
        encoding="utf-8",
    )
    pace = load_pace_csv_v2(path)
    assert pace[22300001].rolling_team == pytest.approx(101.5)
    assert pace[22300001].candidate == pytest.approx(100.25)
    assert pace[22300002].rolling_team == pytest.approx(99.0)
    assert pace[22300002].candidate is None  # candidate stays optional
    empty = tmp_path / "pace_empty.csv"
    empty.write_text(
        "game_id,pace_rolling_team,pace_candidate\n22300003,,99.0\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="empty pace_rolling_team"):
        load_pace_csv_v2(empty)  # fail-closed: never a silent 100.0 default


def test_dev_panel_unavailable_without_dev_ratings() -> None:
    examples = _series(10, season=2023)
    result = dev_panel_evaluation(examples, {ARM_A: {}})
    assert result["available"] is False
    assert result["seasons_present_in_examples"] == [2023]


def test_dev_panel_config_gate_and_pre2021_selection() -> None:
    pool: list[GameExampleV2] = []
    for season, start, gid0 in (
        (2018, date(2018, 10, 16), 100),
        (2019, date(2019, 10, 22), 1100),
        (2020, date(2020, 10, 20), 2100),
        (2021, date(2021, 10, 19), 3100),
        (2022, date(2022, 10, 18), 4100),
    ):
        pool.extend(_series(30, season=season, start=start, gid0=gid0))
    preds = {
        arm: {e.game_id: 0.0 for e in pool if e.season in (2021, 2022)}
        for arm in (ARM_A, ARM_B, ARM_C)
    }
    # Dev seasons present but no explicit config source -> fail closed, no defaults.
    gated = dev_panel_evaluation(pool, preds, draws=10)
    assert gated["available"] is False
    assert gated["reason"] == "dev_panel_config_not_supplied_pre2021_selection_required"
    # Explicit pre-2021 selection (#637 #39 grid on 2018-2020) unlocks a claim-bearing panel.
    selected = dev_panel_evaluation(pool, preds, draws=10, use_pre2021_selected_config=True)
    assert selected["available"] is True
    assert selected["claim_bearing"] is True
    assert "select_prior_config" in selected["panel_config_source"]
    assert "2018" in selected["panel_config_source"]
    assert selected["panel_config"]["prior_half_life"] in (30.0, 60.0, 120.0, 240.0)
    assert selected["panel_config"]["prior_ridge"] in (1.0, 4.0, 16.0)
    assert selected["panel_selection_scores_pre2021"]


def test_head_for_season_y_uses_only_earlier_seasons_matured_games() -> None:
    """Core-4 warm-start rule: season-<Y matured games only at Y's first checkpoint."""
    s2020 = _series(70, season=2020, start=date(2020, 10, 20), gid0=100)
    s2021 = _series(70, season=2021, start=date(2021, 10, 19), gid0=1100)
    s2022 = _series(70, season=2022, start=date(2022, 10, 18), gid0=2100)
    pool = s2020 + s2021 + s2022
    checkpoint = date(2022, 10, 18).toordinal()  # first 2022 game day
    spec = ARM_SPECS[ARM_A]
    eligible = eligible_pool(pool, checkpoint_ord=checkpoint, eval_season=2022)
    assert eligible and all(e.season < 2022 for e in eligible)
    assert len(eligible) == 140  # every 2020+2021 game is matured by Oct 2022
    head = fit_head_v2(pool, checkpoint_ord=checkpoint, eval_season=2022, spec=spec)
    assert head.n_train == 140
    assert head.train_max_known_ord is not None and head.train_max_known_ord < checkpoint
    # Mutating every 2022 outcome (and adding not-yet-matured games) cannot move the head.
    mutated = [
        _ex(e.game_id, e.day, season=e.season, margin=999.0, netdiff=e.netdiff_slots)
        if e.season == 2022
        else e
        for e in pool
    ]
    mutated += [
        _ex(9901, date(2022, 10, 17), season=2021, margin=999.0, netdiff=999.0),
        _ex(9902, date(2022, 10, 25), season=2022, margin=999.0, netdiff=999.0),
    ]
    head2 = fit_head_v2(mutated, checkpoint_ord=checkpoint, eval_season=2022, spec=spec)
    assert head2.n_train == head.n_train
    assert head2.coefficient("netdiff_slots") == pytest.approx(head.coefficient("netdiff_slots"))
    assert head2.intercept == pytest.approx(head.intercept)
    # Walk-forward ledger agrees: first 2022 checkpoint of every arm trains on 140 games.
    scores = score_all_seasons(pool)
    for arm in (ARM_A, ARM_B, ARM_C):
        first = scores[arm][2022].checkpoints[0]
        assert first["n_train"] == 140
        assert first["checkpoint_before_ok"] is True


def test_extended_loader_label_and_missing_pin_skip(tmp_path: Path) -> None:
    assert _box_season_label(2012) == "2012-13"
    assert _box_season_label(2017) == "2017-18"
    assert _box_season_label(2025) == "2025-26"
    # 1999 has no BOX_PINS pin: recorded and skipped without touching the data tree.
    games, logs, info = load_extended_games_and_logs(tmp_path, [1999])
    assert games == [] and logs == {}
    assert info["seasons_without_box_pin"] == [1998, 1999]
    assert info["seasons_loaded_games"] == []


def test_arm_metrics_probability_fields() -> None:
    margin = np.array([10.0, -5.0, 3.0, -2.0])
    pred = np.array([8.0, -4.0, 2.0, -1.0])
    prob = np.array([0.7, 0.4, 0.55, 0.45])
    metrics = arm_metrics_v2(margin, pred, prob)
    assert metrics["margin_rmse"] == pytest.approx(float(np.sqrt(np.mean((pred - margin) ** 2))))
    assert 0.0 < float(metrics["win_brier"]) < 0.5
    assert metrics["reliability_slope_in_slice_diagnostic"]["label"].endswith("never_decides")
