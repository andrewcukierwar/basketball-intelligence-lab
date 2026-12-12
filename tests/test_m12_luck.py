"""Issue #547 shooting-luck target fixtures (synthetic, hand-computed)."""

from __future__ import annotations

from datetime import date, timedelta

import numpy as np
import pytest

from bil.models.m12_luck import (
    ARM_ORDER,
    AttemptInput,
    LuckConfig,
    SeasonData,
    _season_targets,
    arm_metrics,
    arm_targets,
    assign_hats,
    audit_ft_ordinals,
    build_fractional_design,
    check_season_boundary,
    choose_for_548,
    fit_and_predict,
    ft_trip_status,
    known_day,
    monday_week,
    padded_rate,
    paired_contrast,
    prior_pools,
    quarantine_excess_makes,
    resolve_attempt_possession,
    summarize_slice,
    two_stage_rate,
    validate_segment_shares,
)

DAY = date(2021, 10, 19)


def att(
    shooter: str | None,
    cls: str,
    made: bool,
    day: date = DAY,
    *,
    season_type: str = "regular",
    poss: int = 0,
    stable: bool = False,
    seq: int = 0,
) -> AttemptInput:
    return AttemptInput(
        shooter_id=shooter,
        shot_class=cls,
        made=made,
        known_day=day,
        season_type=season_type,
        possession_index=poss,
        on_stable=stable,
        seq=seq,
    )


def test_padded_and_two_stage_hand_computed() -> None:
    assert padded_rate(8, 10, 0.5, 10.0) == pytest.approx((8 + 5) / 20)
    # prior shooter 8/10 toward league 0.4 with X=10 -> 12/20=0.6; this 3/5 -> (3+6)/15
    assert two_stage_rate(3, 5, 8, 10, 0.4, 10.0) == pytest.approx(0.6)
    with pytest.raises(ValueError):
        padded_rate(11, 10, 0.5, 10.0)


def test_historical_x_priors_preserved() -> None:
    cfg = LuckConfig()
    assert cfg.x_priors == {"ft": 24.11, "fg3": 242.61, "fg2": 127.33}
    assert cfg.offense_ridge == 4000.0
    assert cfg.defense_ridge == 8000.0
    assert cfg.temporal_days == 730
    assert cfg.recenter_window_days == 30
    assert cfg.recenter_min_attempts == 500


def test_assign_hats_strictly_earlier_only() -> None:
    # Shooter A: two makes on DAY, then a attempt next day. Same-day attempts
    # never count toward each other; X=10 for a hand check via config override.
    cfg = LuckConfig(x_priors={"ft": 10.0, "fg3": 10.0, "fg2": 10.0}, recenter_min_attempts=10**9)
    rows = [
        att("A", "ft", True, DAY),
        att("A", "ft", True, DAY),
        att("A", "ft", False, DAY + timedelta(days=1)),
        att("B", "ft", True, DAY + timedelta(days=1)),  # no prior history
    ]
    hats = assign_hats(
        rows,
        prior_shooter_counts={("A", "ft"): (8, 10)},
        prior_league_rates={"ft": 0.4},
        config=cfg,
    )
    # p_prior(A) = (8+4)/20 = 0.6. Day-1 attempts: this=(0,0) -> p_raw 0.6.
    assert hats[0].p_raw == pytest.approx(0.6)
    assert hats[1].p_raw == pytest.approx(0.6)
    assert hats[0].this_tries == 0 and hats[1].this_tries == 0
    # Day 2: this=(2,2) -> (2 + 10*0.6)/12 = 8/12.
    assert hats[2].this_tries == 2
    assert hats[2].p_raw == pytest.approx(8 / 12)
    # B falls back through prior league: (0 + 10*0.4)/10 then (0+10*0.4)/10 = 0.4.
    assert hats[3].p_raw == pytest.approx(0.4)
    assert hats[3].prior_tries == 0


def test_future_mutation_cannot_change_earlier_hats() -> None:
    cfg = LuckConfig(recenter_min_attempts=10**9)
    base = [att("A", "fg3", True, DAY), att("A", "fg3", False, DAY + timedelta(days=2))]
    mutated = base + [att("A", "fg3", True, DAY + timedelta(days=10)) for _ in range(5)]
    league = {"fg3": 0.35}
    h1 = assign_hats(base, prior_shooter_counts={}, prior_league_rates=league, config=cfg)
    h2 = assign_hats(mutated, prior_shooter_counts={}, prior_league_rates=league, config=cfg)
    assert [h.p_raw for h in h1] == [h.p_raw for h in h2[: len(h1)]]


def test_assign_hats_stable_only_estimation_predicts_all() -> None:
    # Stable-estimation diagnostic: only on-stable attempts enter shooter
    # updates (and, with stable priors, the two-stage padding), but every
    # admitted attempt still receives a prediction.
    cfg = LuckConfig(x_priors={"ft": 10.0, "fg3": 10.0, "fg2": 10.0}, recenter_min_attempts=10**9)
    rows = [
        att("A", "ft", True, DAY, stable=True),
        att("A", "ft", False, DAY + timedelta(days=1)),  # mixed: not estimation
        att("A", "ft", False, DAY + timedelta(days=2)),  # mixed: prediction target
    ]
    mask = [r.on_stable for r in rows]
    hats = assign_hats(
        rows,
        prior_shooter_counts={("A", "ft"): (8, 10)},  # stable-only prior pool
        prior_league_rates={"ft": 0.4},
        config=cfg,
        estimation_mask=mask,
    )
    # p_prior = (8+4)/20 = 0.6. Day-3 attempt: stable-only this=(1,1) -> (1+6)/11.
    assert hats[2].this_tries == 1
    assert hats[2].p_raw == pytest.approx(7 / 11)
    # Full-pool estimation would count the mixed miss: this=(1,2) -> (1+6)/12.
    hats_full = assign_hats(
        rows,
        prior_shooter_counts={("A", "ft"): (8, 10)},
        prior_league_rates={"ft": 0.4},
        config=cfg,
    )
    assert hats_full[2].this_tries == 2
    assert hats_full[2].p_raw == pytest.approx(7 / 12)
    with pytest.raises(ValueError):
        assign_hats(
            rows,
            prior_shooter_counts={},
            prior_league_rates={"ft": 0.4},
            config=cfg,
            estimation_mask=[True],
        )


def test_recenter_trailing_window_hand_computed() -> None:
    # 600 regular attempts on DAY (all missed, p_raw ~0.35 league fallback),
    # then one attempt next day: delta = (0 - mean p_raw) over the 600.
    cfg = LuckConfig(recenter_window_days=30, recenter_min_attempts=500)
    rows = [att(None if i % 2 else "S", "fg3", False, DAY) for i in range(600)]
    # shooter S rows share this-season counts; use shooter None via alternate:
    rows = [att(None, "fg3", False, DAY) for _ in range(600)]
    rows.append(att(None, "fg3", True, DAY + timedelta(days=1)))
    hats = assign_hats(rows, prior_shooter_counts={}, prior_league_rates={"fg3": 0.35}, config=cfg)
    assert hats[0].p_hat == pytest.approx(0.35)  # no earlier day -> no delta
    # Trailing: realized 0/600, mean p_raw 0.35 -> delta -0.35 -> clip floor? p_raw=0.35 -> 0.0 -> clip 0.001
    assert hats[-1].p_raw == pytest.approx(0.35)
    assert hats[-1].p_hat == pytest.approx(0.001)


def test_season_boundary_enforced_on_loaded_days() -> None:
    ok = check_season_boundary(
        date(2021, 6, 1), date(2021, 10, 19), prior_label="2020-21", target_label="2021-22"
    )
    assert ok == {
        "prior_max_known_day": "2021-06-01",
        "target_min_known_day": "2021-10-19",
    }
    # A late prior-season observation on/after the target's first day leaks.
    with pytest.raises(ValueError, match="season boundary leak"):
        check_season_boundary(
            date(2021, 10, 19), date(2021, 10, 19), prior_label="2020-21", target_label="2021-22"
        )
    with pytest.raises(ValueError, match="season boundary leak"):
        check_season_boundary(
            date(2021, 11, 1), date(2021, 10, 19), prior_label="2020-21", target_label="2021-22"
        )
    assert (
        check_season_boundary(None, DAY, prior_label="none", target_label="2021-22")[
            "prior_max_known_day"
        ]
        is None
    )


def test_recenter_window_ends_at_last_earlier_regular_date() -> None:
    # 600 missed regular attempts on DAY, then a playoff attempt 40 days
    # later. The window ends at DAY (most recent earlier regular date, not
    # D-1): delta = (0 - 0.35) applies despite the 40-day gap and playoffs.
    cfg = LuckConfig(recenter_window_days=30, recenter_min_attempts=500)
    rows = [att(None, "fg3", False, DAY) for _ in range(600)]
    rows.append(att(None, "fg3", True, DAY + timedelta(days=40), season_type="playoffs"))
    hats = assign_hats(rows, prior_shooter_counts={}, prior_league_rates={"fg3": 0.35}, config=cfg)
    assert hats[-1].p_raw == pytest.approx(0.35)
    assert hats[-1].p_hat == pytest.approx(0.001)


def test_recenter_gate_below_min_attempts_no_delta() -> None:
    cfg = LuckConfig(recenter_min_attempts=500)
    rows = [att(None, "fg3", False, DAY) for _ in range(499)]
    rows.append(att(None, "fg3", True, DAY + timedelta(days=1)))
    hats = assign_hats(rows, prior_shooter_counts={}, prior_league_rates={"fg3": 0.35}, config=cfg)
    assert hats[-1].p_hat == pytest.approx(hats[-1].p_raw)


def test_prior_pools_counts_only_given_attempts() -> None:
    rows = [
        att("A", "ft", True),
        att("A", "ft", False),
        att(None, "ft", True),
        att("A", "fg3", False),
    ]
    shooter, league = prior_pools(rows)
    assert shooter[("A", "ft")] == (1, 2)
    assert league["ft"] == pytest.approx(2 / 3)
    assert league["fg2"] is None


def test_ownership_made_credited_miss_physical() -> None:
    phys = ("0022100001", 1, 7)
    cred = ("0022100001", 1, 9)
    assert resolve_attempt_possession(1, phys, cred) == (cred, "made_credited")
    assert resolve_attempt_possession(0, phys, cred) == (phys, "miss_physical")
    assert resolve_attempt_possession(2, phys, None) == (None, "made_without_control_credit")
    assert resolve_attempt_possession(0, None, cred) == (None, "miss_without_physical_possession")


def test_ft_ordinal_status_and_audit() -> None:
    assert ft_trip_status(1, 2) == "nonfinal"
    assert ft_trip_status(2, 2) == "final"
    assert ft_trip_status(None, None) == "unknown"
    with pytest.raises(ValueError):
        ft_trip_status(3, 2)
    counts = audit_ft_ordinals([("ft", 1, 2), ("ft", 2, 2), ("ft_technical", None, None)])
    assert counts == {"ft/final": 1, "ft/nonfinal": 1, "ft_technical/unknown": 1}


def test_arm_targets_isolate_2p_weight() -> None:
    out = arm_targets(control_points=1.0, d_ft=0.1, d_fg3=0.2, d_fg2=0.3)
    assert out["raw"] == pytest.approx(1.0)
    assert out["ft3p"] == pytest.approx(1.0 + 0.1 + 0.6)
    assert out["ft3p_2p25"] == pytest.approx(out["ft3p"] + 0.25 * 2 * 0.3)
    assert out["ft3p_2p50"] == pytest.approx(out["ft3p"] + 0.50 * 2 * 0.3)
    # arm_targets covers the four full-pool arms; the stable-estimation
    # diagnostic arm is built from its own swings in _season_targets.
    assert list(out) == ["raw", "ft3p", "ft3p_2p25", "ft3p_2p50"]
    assert "ft3p_stableest" in ARM_ORDER


def test_quarantine_excess_makes_keeps_misses_and_coverage() -> None:
    control = np.array([0.0, 3.0])
    poss = np.array([0, 0, 1, 1, 1])
    seq = np.array([1, 2, 3, 4, 5])
    made = np.array([True, True, True, True, False])
    values = np.array([1.0, 3.0, 3.0, 1.0, 2.0])
    keep = quarantine_excess_makes(control, poss, seq, made, values)
    # Possession 0 has zero control: both makes are uncounted -> quarantined.
    # Possession 1: the 3P exactly covers control; the later FT exceeds it.
    # The miss is always kept.
    assert keep.tolist() == [False, False, True, False, True]


def _season_with(control_points: int, attempts: list[AttemptInput], *, excess: int) -> SeasonData:
    return SeasonData(
        label="2021-22",
        year=2021,
        manifest_sha256="x",
        pilot_manifest_sha256="y",
        row_manifest_sha256="z",
        audit={
            "_poss_meta": [{"control_points": control_points}],
            "points_reconciliation": {"excess_points": excess},
        },
        n_possessions=1,
        admitted=attempts,
    )


def test_season_targets_quarantine_no_negative_swing() -> None:
    # Made 3P on a zero-control possession: swing quarantined, target stays 0
    # (never the negative 3*(0.35-1) swing for uncounted points).
    season = _season_with(0, [att("A", "fg3", True, DAY, seq=5)], excess=3)
    _, targets = _season_targets(
        season,
        prior_shooter_counts={},
        prior_league_rates={"fg3": 0.35},
        stable_prior_shooter_counts={},
        stable_prior_league_rates={"fg3": 0.35},
        config=LuckConfig(),
    )
    assert targets["raw"][0] == pytest.approx(0.0)
    assert targets["ft3p"][0] == pytest.approx(0.0)
    assert targets["ft3p_stableest"][0] == pytest.approx(0.0)
    # Same make counted in control: swing applies, 3 + 3*(0.35-1) = 1.05.
    counted = _season_with(3, [att("A", "fg3", True, DAY, seq=5)], excess=0)
    _, targets2 = _season_targets(
        counted,
        prior_shooter_counts={},
        prior_league_rates={"fg3": 0.35},
        stable_prior_shooter_counts={},
        stable_prior_league_rates={"fg3": 0.35},
        config=LuckConfig(),
    )
    assert targets2["ft3p"][0] == pytest.approx(1.05)


def test_paired_contrast_all_metric_intervals_match_arm_metrics() -> None:
    rng = np.random.default_rng(7)
    y = rng.normal(100.0, 20.0, 80)
    cand = y + rng.normal(2.0, 8.0, 80)  # biased, tighter
    ctrl = y + rng.normal(0.0, 12.0, 80)
    codes = np.repeat(np.arange(8), 10)
    out = paired_contrast(y, cand, ctrl, codes, game_codes=codes, draws=300)
    mc, mr = arm_metrics(y, cand), arm_metrics(y, ctrl)
    assert out["delta_mse"] == pytest.approx(mc["mse"] - mr["mse"])
    assert out["delta_mean_error"] == pytest.approx(
        mc["mean_error_pred_minus_actual"] - mr["mean_error_pred_minus_actual"]
    )
    assert out["delta_level_free_mse"] == pytest.approx(mc["level_free_mse"] - mr["level_free_mse"])
    assert out["delta_calibrated_mse_in_slice_diagnostic"] == pytest.approx(
        mc["calibrated_mse_in_slice_diagnostic"]["mse"]
        - mr["calibrated_mse_in_slice_diagnostic"]["mse"]
    )
    for key in (
        "week_ci95",
        "delta_mean_error_week_ci95",
        "delta_level_free_week_ci95",
        "delta_calibrated_week_ci95_in_slice_diagnostic",
        "whole_game_ci95",
        "delta_level_free_whole_game_ci95",
    ):
        ci = out[key]
        assert ci is not None and ci[0] < ci[1]


def test_known_day_and_monday_week() -> None:
    assert known_day(date(2021, 10, 19), date(2021, 10, 20)) == date(2021, 10, 20)
    assert monday_week(date(2021, 10, 20)) == date(2021, 10, 18)  # Wednesday -> Monday


def test_validate_segment_shares() -> None:
    idx = np.array([0, 0, 1])
    validate_segment_shares(idx, np.array([0.25, 0.75, 1.0]), 2)
    with pytest.raises(ValueError):
        validate_segment_shares(idx, np.array([0.25, 0.5, 1.0]), 2)


def test_fractional_design_and_fit_predict() -> None:
    players = tuple(range(1, 21))
    # Two possessions, single segment each: off 1-5 vs def 6-10, etc.
    seg_poss = np.array([0, 1])
    shares = np.array([1.0, 1.0])
    off = np.array([[1, 2, 3, 4, 5], [6, 7, 8, 9, 10]])
    dfn = np.array([[6, 7, 8, 9, 10], [1, 2, 3, 4, 5]])
    design = build_fractional_design(seg_poss, shares, off, dfn, players, 2)
    assert design.shape == (2, 1 + 40)
    assert np.allclose(np.asarray(design[:, 0].todense()).ravel(), 1.0)
    # Fractional two-segment possession summing to one is accepted.
    seg2 = np.array([0, 0])
    shares2 = np.array([0.4, 0.6])
    off2 = np.array([[1, 2, 3, 4, 5], [1, 2, 3, 4, 6]])
    dfn2 = np.array([[6, 7, 8, 9, 10], [7, 8, 9, 10, 11]])
    design2 = build_fractional_design(seg2, shares2, off2, dfn2, players, 1)
    row = design2.tocsr()
    # Player 1 offense exposure 1.0; player 6 offense only in segment 2: 0.6.
    assert row[0, 1] == pytest.approx(1.0)
    assert row[0, 6] == pytest.approx(0.6)
    # Fit/predict smoke on a larger synthetic panel.
    rng = np.random.default_rng(0)
    n_train, n_score = 300, 50
    ids = tuple(range(1, 31))

    def panel(n: int, offset: int) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        poss = np.repeat(np.arange(n), 1)
        drawn = np.array([rng.choice(ids, size=10, replace=False) for _ in range(n)])
        return poss, np.ones(n), drawn[:, :5], drawn[:, 5:]

    tr_poss, tr_share, tr_off, tr_def = panel(n_train, 0)
    sc_poss, sc_share, sc_off, sc_def = panel(n_score, 0)
    y = 100.0 + rng.normal(0, 5, n_train)
    train_m = build_fractional_design(tr_poss, tr_share, tr_off, tr_def, ids, n_train)
    score_m = build_fractional_design(sc_poss, sc_share, sc_off, sc_def, ids, n_score)
    pred = fit_and_predict(
        train_m, ids, y, score_m, LuckConfig(offense_ridge=100.0, defense_ridge=100.0)
    )
    assert pred.shape == (n_score,)
    assert np.all(np.isfinite(pred))


def test_arm_metrics_level_free_and_calibrated() -> None:
    y = np.array([100.0, 100.0, 100.0, 100.0])
    pred = np.array([110.0, 110.0, 110.0, 110.0])  # pure level bias +10
    m = arm_metrics(y, pred)
    assert m["mse"] == pytest.approx(100.0)
    assert m["mean_error_pred_minus_actual"] == pytest.approx(10.0)
    assert m["level_free_mse"] == pytest.approx(0.0)


def test_paired_contrast_and_slice_smoke() -> None:
    y = np.full(40, 100.0)
    raw = np.full(40, 104.0)
    better = np.full(40, 101.0)
    weeks = ["2021-10-18"] * 20 + ["2021-10-25"] * 20
    games = list(range(40))
    out = paired_contrast(
        y, better, raw, np.array([0] * 20 + [1] * 20), game_codes=np.arange(40), draws=200
    )
    assert out["delta_mse"] == pytest.approx(1.0 - 16.0)
    assert out["week_ci95"] is not None and out["week_ci95"][1] < 0
    summary = summarize_slice(
        y,
        {
            "raw": raw,
            "ft3p": better,
            "ft3p_2p25": better,
            "ft3p_2p50": raw,
            "ft3p_stableest": better,
        },
        weeks,
        games,
        draws=200,
    )
    assert "ft3p_stableest_minus_ft3p" in summary["contrasts"]
    assert summary["arms"]["raw"]["mse"] == pytest.approx(16.0)
    assert summary["contrasts"]["ft3p_minus_raw"]["delta_mse"] == pytest.approx(-15.0)


def _slice(delta: float, level_free_delta: float, *, ci_hi: float = -0.1) -> dict:
    return {
        "arms": {
            "raw": {"level_free_mse": 100.0},
            "ft3p": {"level_free_mse": 100.0 + level_free_delta},
            "ft3p_2p25": {"level_free_mse": 90.0},
            "ft3p_2p50": {"level_free_mse": 80.0},
            "ft3p_stableest": {"level_free_mse": 95.0},
        },
        "contrasts": {
            "ft3p_minus_raw": {"delta_mse": delta, "week_ci95": [-0.5, ci_hi]},
            "ft3p_2p25_minus_ft3p": {"delta_mse": delta, "week_ci95": [-0.5, ci_hi]},
            "ft3p_2p25_minus_raw": {"delta_mse": delta, "week_ci95": [-0.5, ci_hi]},
            "ft3p_2p50_minus_ft3p_2p25": {"delta_mse": delta, "week_ci95": [-0.5, ci_hi]},
            "ft3p_2p50_minus_ft3p": {"delta_mse": delta, "week_ci95": [-0.5, ci_hi]},
        },
    }


def test_choose_for_548_rule() -> None:
    # Dev-only basis: Gold/Silver failing must not block, Gold/Silver passing
    # must not rescue. Inspected cohorts are descriptive only.
    good = {
        "gold_pooled": _slice(1.0, 1.0),
        "dev_pooled": _slice(-1.0, -1.0),
        "silver_2025_26": _slice(1.0, 1.0),
    }
    assert choose_for_548(good)["choice_for_548"] == "ft3p_2p50"
    assert choose_for_548(good)["basis"] == "dev_pooled_regular_only"

    # Dev passes for ft3p/2p25 but the 2P50 step interval crosses zero on dev.
    mixed = {
        "gold_pooled": _slice(-1.0, -1.0),
        "dev_pooled": _slice(-1.0, -1.0),
        "silver_2025_26": _slice(-1.0, -1.0),
    }
    mixed["dev_pooled"]["contrasts"]["ft3p_2p50_minus_ft3p_2p25"]["week_ci95"] = [-0.5, 0.2]
    assert choose_for_548(mixed)["choice_for_548"] == "ft3p_2p25"

    # Dev interval crosses zero even though Gold/Silver look great -> raw.
    dev_fails = {
        "gold_pooled": _slice(-1.0, -1.0),
        "dev_pooled": _slice(-1.0, -1.0, ci_hi=0.2),
        "silver_2025_26": _slice(-1.0, -1.0),
    }
    assert choose_for_548(dev_fails)["choice_for_548"] == "raw"

    # Dev level-free delta positive: gain is level-only on dev -> raw.
    level_only = {
        "gold_pooled": _slice(-1.0, -1.0),
        "dev_pooled": _slice(-1.0, 1.0),
        "silver_2025_26": _slice(-1.0, -1.0),
    }
    assert choose_for_548(level_only)["choice_for_548"] == "raw"

    # FT/3P passes on dev, 2P step fails on dev -> w2=0 (Silver irrelevant).
    no2p = {
        "gold_pooled": _slice(-1.0, -1.0),
        "dev_pooled": _slice(-1.0, -1.0),
        "silver_2025_26": _slice(-1.0, -1.0),
    }
    no2p["dev_pooled"]["contrasts"]["ft3p_2p25_minus_ft3p"]["delta_mse"] = 0.5
    assert choose_for_548(no2p)["choice_for_548"] == "ft3p"


@pytest.mark.parametrize(
    "missing", ["possession_segment", "attempt_ledger", "score_ledger", "stint_ledger"]
)
def test_unlisted_split_input_rejected_before_read(tmp_path, missing):
    import json
    from types import SimpleNamespace

    from bil.models.m12_luck import SPLIT_TABLES, _load_season

    source = SimpleNamespace(label="2022-23", pilot_manifest_sha256="p", row_manifest_sha256="r")
    d = tmp_path / source.label
    d.mkdir()
    (d / "manifest.json").write_text(
        json.dumps(
            dict(
                pilot_manifest_sha256="p",
                row_manifest_sha256="r",
                output_sha256={t: "a" * 64 for t in SPLIT_TABLES if t != missing},
            )
        )
    )
    with pytest.raises(ValueError, match="required output hashes"):
        _load_season(tmp_path, tmp_path, source, store_possessions=True, ft_evidence=None)
