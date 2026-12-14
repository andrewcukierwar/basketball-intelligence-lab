"""Issue #637 chronological panels (synthetic, hand-computed where stated)."""

from __future__ import annotations

from dataclasses import fields
from datetime import date, timedelta

import numpy as np
import pytest

from bil.evaluation.m12_panels import (
    B2B_CONTROL,
    DEV_CUTOFF,
    PRIOR_ONLY,
    CandidateArm,
    ForecastGame,
    HistoryGame,
    PanelConfig,
    PowerSeries,
    analytic_illustration,
    build_panel,
    holm_family,
    is_disrupted,
    paired_bootstrap,
    score_panel,
    simulate_joint_passage,
)

TEAMS = ("A", "B", "C", "D")


def _game(
    gid: str,
    day: date,
    *,
    season: int | None = None,
    home: str = "A",
    away: str = "B",
    neutral: bool = False,
    b2b_home: bool = False,
    b2b_away: bool = False,
) -> ForecastGame:
    s = season if season is not None else (day.year if day.month >= 7 else day.year - 1)
    return ForecastGame(gid, s, day, home, away, neutral, b2b_home, b2b_away)


def _history(n_weeks: int = 12, *, start: date = date(2021, 9, 1), margin_fn=None):
    """Weekly history games in 2021 season (eval fold 2021 needs history too)."""
    out = []
    for w in range(n_weeks):
        day = start + timedelta(days=7 * w)
        for j, (h, a) in enumerate((("A", "B"), ("C", "D"))):
            m = 10.0 + j if margin_fn is None else margin_fn(w, j)
            out.append(
                HistoryGame(
                    _game(f"H{w}{j}", day + timedelta(days=j), season=2021, home=h, away=a),
                    float(m),
                )
            )
    return out


def _eval_games(n_weeks: int = 4, *, start: date = date(2021, 11, 22)):
    out = []
    for w in range(n_weeks):
        day = start + timedelta(days=7 * w)
        out.append(_game(f"E{w}0", day, season=2021, home="A", away="C"))
        out.append(_game(f"E{w}1", day + timedelta(days=1), season=2021, home="D", away="B"))
    return out


def _labels(games, value: float = 6.0):
    return {g.game_id: value for g in games}


# --- alignment / fail-closed ----------------------------------------------------------------


def test_duplicate_eval_keys_fail_closed() -> None:
    games = _eval_games(2)
    with pytest.raises(ValueError, match="duplicate eval"):
        build_panel(_history(), [*games, games[0]], eval_labels=_labels(games))


def test_history_eval_overlap_fails_closed() -> None:
    hist = _history()
    games = _eval_games(1)
    overlap = HistoryGame(games[0], 5.0)
    with pytest.raises(ValueError, match="overlap"):
        build_panel([*hist, overlap], games, eval_labels=_labels(games))


def test_unexpected_candidate_or_label_keys_fail_closed() -> None:
    games = _eval_games(2)
    bad_arm = CandidateArm("cand", {games[0].game_id: 1.0, "ZZZ": 2.0}, snapshot_verified=True)
    with pytest.raises(ValueError, match="unexpected keys"):
        build_panel(_history(), games, eval_labels=_labels(games), candidate_arms=[bad_arm])
    with pytest.raises(ValueError, match="unexpected keys"):
        build_panel(_history(), games, eval_labels={**_labels(games), "ZZZ": 1.0})


def test_dev_boundary_and_fold_fail_closed() -> None:
    late = _game("LATE", DEV_CUTOFF, season=2022)
    with pytest.raises(ValueError, match="boundary"):
        build_panel(_history(), [late], eval_labels={"LATE": 3.0})
    old = _game("OLD", date(2020, 12, 25), season=2020)
    with pytest.raises(ValueError, match="not a dev fold"):
        build_panel(_history(), [old], eval_labels={"OLD": 3.0})


def test_forecast_rows_carry_no_outcome_fields() -> None:
    names = {f.name for f in fields(ForecastGame)}
    assert not names & {"margin", "home_score", "points", "actual_minutes", "lineup"}
    assert "margin" not in {
        f.name
        for f in fields(
            __import__("bil.evaluation.m12_panels", fromlist=["ForecastRow"]).ForecastRow
        )
    }


# --- eligibility withholding ------------------------------------------------------------------


def test_unsupported_ancestor_withheld_and_counted_never_backfilled() -> None:
    games = _eval_games(3)
    arm = CandidateArm(
        "late_fit_arm",
        {g.game_id: 1.0 for g in games},
        ancestor_fit_through=date(2021, 12, 1),  # after the first origins
    )
    panel = build_panel(_history(), games, eval_labels=_labels(games), candidate_arms=[arm])
    cell = [c for c in panel.eligibility if c.arm == "late_fit_arm"][0]
    assert cell.status == "withheld"
    assert 0 < cell.n_supported < cell.n_games
    early = [r for r in panel.rows if r.day <= date(2021, 12, 1)]
    assert all("late_fit_arm" not in r.preds for r in early)
    assert all(any(a == "late_fit_arm" for a, _ in r.withheld) for r in early)
    ledger = [e for e in panel.ledger if e["arm"] == "late_fit_arm" and e["status"] == "withheld"]
    assert len(ledger) == cell.n_games - cell.n_supported


def test_unverifiable_ancestor_withheld_entirely() -> None:
    games = _eval_games(2)
    arm = CandidateArm("mystery", {g.game_id: 1.0 for g in games})
    panel = build_panel(_history(), games, eval_labels=_labels(games), candidate_arms=[arm])
    assert all("mystery" not in r.preds for r in panel.rows)
    assert [c for c in panel.eligibility if c.arm == "mystery"][0].reason == (
        "ancestor_fit_through_unverifiable"
    )


def test_missing_prediction_withheld_per_game() -> None:
    games = _eval_games(3)
    arm = CandidateArm("partial", {games[0].game_id: 1.0}, ancestor_fit_through=date(2021, 1, 1))
    panel = build_panel(_history(), games, eval_labels=_labels(games), candidate_arms=[arm])
    assert panel.rows[0].preds["partial"] == pytest.approx(1.0)
    assert all("partial" not in r.preds for r in panel.rows[1:])


def test_expected_keys_retained_with_reasons() -> None:
    games = _eval_games(2)
    panel = build_panel(
        _history(),
        games,
        eval_labels=_labels(games),
        expected_game_ids=[g.game_id for g in games] + ["MISSING1"],
        missing_expected_reasons={"MISSING1": "unorientable_or_unlabeled_in_loader"},
    )
    missing = [e for e in panel.ledger if e["game_id"] == "MISSING1"]
    assert missing and all(e["status"] == "not_in_panel" for e in missing)
    assert {e["reason"] for e in missing} == {"unorientable_or_unlabeled_in_loader"}


# --- neutral / disrupted ------------------------------------------------------------------------


def test_neutral_site_gets_no_home_term() -> None:
    games = _eval_games(3)
    neutral = ForecastGame(
        "N0", 2021, games[0].day, games[0].home_team, games[0].away_team, neutral_site=True
    )
    swapped = [neutral, *games[1:]]
    p_neutral = build_panel(_history(), swapped, eval_labels=_labels(swapped))
    p_plain = build_panel(_history(), games, eval_labels=_labels(games))
    assert p_plain.rows[0].preds[PRIOR_ONLY] != pytest.approx(p_neutral.rows[0].preds[PRIOR_ONLY])
    # x_prior identical (same teams/day/history); difference is exactly the home coef term.
    assert p_neutral.rows[0].neutral_site is True


def test_disrupted_definition_and_sensitivity_switch() -> None:
    assert is_disrupted(2020, date(2021, 1, 1))
    assert is_disrupted(2019, date(2020, 8, 1))
    assert not is_disrupted(2019, date(2020, 2, 1))
    assert not is_disrupted(2021, date(2022, 1, 1))
    start = date(2019, 10, 22)
    hist = []
    for w in range(70):  # spans 2019-20 restart and the 2020-21 season
        day = start + timedelta(days=7 * w)
        hist.append(HistoryGame(_game(f"D{w}", day), 8.0))
    games = _eval_games(3)
    base = build_panel(hist, games, eval_labels=_labels(games))
    sens = build_panel(
        hist,
        games,
        eval_labels=_labels(games),
        config=PanelConfig(exclude_disrupted_from_fit=True),
    )
    assert base.checkpoints[0]["n_pool_disrupted"] >= 0
    assert sens.checkpoints[0]["n_pool_disrupted"] == 0
    # Pool sizes differ once disrupted games would otherwise enter.
    assert any(
        b["n_pool"] != s["n_pool"] for b, s in zip(base.checkpoints, sens.checkpoints, strict=True)
    )


# --- chronology: mutation invariance ---------------------------------------------------------------


def test_future_margin_mutation_leaves_earlier_forecasts_identical() -> None:
    games = _eval_games(4)
    labels = _labels(games)
    base = build_panel(_history(), games, eval_labels=labels)
    mutated = dict(labels)
    mutated[games[-1].game_id] = 999.0
    alt = build_panel(_history(), games, eval_labels=mutated)
    assert [r.preds for r in base.rows] == [r.preds for r in alt.rows]
    assert base.checkpoints == alt.checkpoints
    # Mutating the second-last label may change only the last game's forecast
    # (a matured earlier label legitimately expands later history).
    mutated2 = dict(labels)
    mutated2[games[-2].game_id] = -999.0
    alt2 = build_panel(_history(), games, eval_labels=mutated2)
    for rb, ra in zip(base.rows[:-1], alt2.rows[:-1], strict=True):
        assert rb.preds == ra.preds


def test_own_label_mutation_does_not_change_own_forecast() -> None:
    games = _eval_games(3)
    labels = _labels(games)
    labels[games[0].game_id] = 123.0
    panel = build_panel(_history(), games, eval_labels=labels)
    plain = build_panel(_history(), games, eval_labels=_labels(games))
    assert panel.rows[0].preds == plain.rows[0].preds


def test_row_order_permutation_invariance() -> None:
    games = _eval_games(3)
    hist = _history()
    a = build_panel(hist, games, eval_labels=_labels(games))
    b = build_panel(hist[::-1], games[::-1], eval_labels=_labels(games))
    assert [r.game_id for r in a.rows] == [r.game_id for r in b.rows]
    for ra, rb in zip(a.rows, b.rows, strict=True):
        assert ra.preds == rb.preds


def test_weekly_fit_uses_only_matured_pool() -> None:
    games = _eval_games(4)
    labels = _labels(games)
    panel = build_panel(_history(), games, eval_labels=labels)
    for cp in panel.checkpoints:
        assert cp["pool_max_known_before_checkpoint"] is True
    # Mutating a late in-fold label changes only later checkpoints' pools, not week-1 preds.
    mutated = dict(labels)
    mutated[games[-1].game_id] = 500.0
    alt = build_panel(_history(), games, eval_labels=mutated)
    assert panel.rows[0].preds == alt.rows[0].preds
    assert panel.checkpoints[0]["prior"] == alt.checkpoints[0]["prior"]


# --- controls shape ------------------------------------------------------------------------------------


def test_controls_present_and_fallback_labelled_when_pool_thin() -> None:
    games = _eval_games(2)
    panel = build_panel([], games, eval_labels=_labels(games))
    assert all(PRIOR_ONLY in r.preds and B2B_CONTROL in r.preds for r in panel.rows)
    assert panel.checkpoints[0]["prior"]["fallback"] is True
    scored = score_panel(panel, _labels(games), draws=200)
    assert scored["pooled"]["arms"][PRIOR_ONLY]["n_fallback"] >= 1


def test_b2b_control_differs_from_prior_only_and_scores() -> None:
    hist = _history(16)
    games = []
    start = date(2021, 11, 22)
    for w in range(6):
        day = start + timedelta(days=7 * w)
        games.append(_game(f"B{w}", day, season=2021, home="A", away="C", b2b_home=(w % 2 == 0)))
    labels = {g.game_id: (12.0 if g.b2b_home else 4.0) for g in games}
    panel = build_panel(hist, games, eval_labels=labels)
    scored = score_panel(panel, labels, draws=500)
    pooled = scored["pooled"]
    assert pooled["arms"][B2B_CONTROL]["rmse"] <= pooled["arms"][PRIOR_ONLY]["rmse"] + 1e-9
    assert pooled["arms"][PRIOR_ONLY]["n_scored"] == len(games)


# --- bootstrap nominal recovery ---------------------------------------------------------------------------


def _null_panel(n_weeks: int = 30, per_week: int = 8, seed: int = 7):
    rng = np.random.default_rng(seed)
    y, pa, pb, weeks = [], [], [], []
    for w in range(n_weeks):
        for _i in range(per_week):
            err = rng.normal(0, 13)
            y.append(err + 2.0)
            pa.append(2.0 + rng.normal(0, 0.5))
            pb.append(2.0 + rng.normal(0, 0.5))  # exchangeable with pa under null
            weeks.append(w)
    return (
        np.array(y),
        np.array(pa),
        np.array(pb),
        np.array(weeks, dtype=np.int64),
    )


def test_bootstrap_null_ci_contains_zero_and_width_sane() -> None:
    y, pa, pb, weeks = _null_panel()
    out = paired_bootstrap(y, pa, pb, weeks, draws=2000, seed=535, cluster="week")
    assert out["ci95"] is not None
    assert out["ci95"][0] <= 0.0 <= out["ci95"][1]
    assert out["n_clusters"] == 30


def test_bootstrap_recovers_nominal_coverage_on_synthetic_null() -> None:
    covered = 0
    reps = 60
    for s in range(reps):
        y, pa, pb, weeks = _null_panel(seed=1000 + s)
        out = paired_bootstrap(y, pa, pb, weeks, draws=500, seed=535, cluster="week")
        assert out["ci95"] is not None
        covered += int(out["ci95"][0] <= 0.0 <= out["ci95"][1])
    rate = covered / reps
    assert 0.80 <= rate <= 1.0, rate


def test_bootstrap_known_effect_sign() -> None:
    rng = np.random.default_rng(3)
    n = 400
    y = rng.normal(0, 13, n)
    cand = y + rng.normal(0, 2, n)  # near-perfect candidate
    ctrl = rng.normal(0, 2, n)  # weak control
    weeks = np.arange(n) // 16
    out = paired_bootstrap(y, cand, ctrl, weeks.astype(np.int64), draws=1000, seed=535)
    assert out["delta_rmse"] < -5
    assert out["ci95"] is not None and out["ci95"][1] < 0


def test_holm_family_known_values() -> None:
    out = holm_family({"a": 0.01, "b": 0.04, "c": 0.20})
    assert out["a"]["p_holm"] == pytest.approx(0.03)
    assert out["a"]["reject05"] is True
    assert out["c"]["reject05"] is False


# --- power simulator known values ---------------------------------------------------------------------------


def _power_series(seed: int = 11, n_weeks: int = 50, per_week: int = 49) -> PowerSeries:
    rng = np.random.default_rng(seed)
    n = n_weeks * per_week
    y = rng.normal(2, 13.9, n)
    p_a = y + rng.normal(0, 13.9, n)
    p_b = p_a + rng.normal(0, 1.5, n)  # highly correlated controls
    p_proxy = p_a + rng.normal(0, 3.0, n)  # distinct real proxy series
    weeks = np.repeat(np.arange(n_weeks), per_week).astype(np.int64)
    slice_mask = np.zeros(n, dtype=bool)
    slice_mask[::5] = True
    return PowerSeries(y, p_a, p_b, weeks, slice_mask, pred_proxy=p_proxy)


def test_power_zero_effect_low_and_huge_effect_high() -> None:
    series = _power_series()
    null = simulate_joint_passage(series, effect_a=0.0, n_weeks=52, draws=300, seed=535)
    assert null["joint_passage_rate"] < 0.10
    huge = simulate_joint_passage(series, effect_a=1.5, n_weeks=52, draws=300, seed=535)
    assert huge["joint_passage_rate"] > 0.90


def test_power_structure_gates_are_deterministic() -> None:
    series = _power_series()
    low_cov = simulate_joint_passage(series, effect_a=1.5, n_weeks=52, draws=50, coverage=0.90)
    assert low_cov["joint_passage_rate"] == 0.0
    assert low_cov["structure_gate_ok"] is False
    few_weeks = simulate_joint_passage(series, effect_a=1.5, n_weeks=10, draws=50)
    assert few_weeks["joint_passage_rate"] == 0.0


def test_power_monotone_in_effect_and_weeks() -> None:
    series = _power_series()
    small = simulate_joint_passage(series, effect_a=0.1, n_weeks=26, draws=300, seed=535)
    big = simulate_joint_passage(series, effect_a=0.3, n_weeks=52, draws=300, seed=535)
    assert big["joint_passage_rate"] >= small["joint_passage_rate"]


def test_analytic_illustration_matches_roadmap_formula() -> None:
    # #572 anchor: sd 55.90, RMSE 13.934, n=1230 -> s=0.0572, 80% one-control ~=0.187.
    out = analytic_illustration(55.90, 13.934, 55.90, 13.934, 1230)
    side = out["control_a"]
    assert side["se_delta_rmse"] == pytest.approx(0.0572, abs=1e-3)
    assert side["req_effect_80pct_one_control"] == pytest.approx(0.187, abs=2e-3)
    assert side["req_effect_90pct_one_control"] == pytest.approx(0.213, abs=2e-3)
    assert out["req_effect_80pct_joint_union_bound"] == pytest.approx(
        side["req_effect_90pct_one_control"]
    )


def test_refuse_overwrite_of_evidence(tmp_path) -> None:
    from bil.evaluation.m12_panels import run_evidence

    target = tmp_path / "evidence.json"
    target.write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="Refusing to overwrite"):
        run_evidence(data_root=tmp_path, fixture_dir=None, output=target)
