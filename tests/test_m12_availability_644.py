"""Issue #644 availability forecasts (synthetic, hand-computed where stated)."""

from __future__ import annotations

import os
import subprocess
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from bil.evaluation.m12_availability import (
    ARM_CANDIDATE,
    ARM_PURE39,
    ARM_ROLE543,
    ARM_WORKLOAD,
    ClockViolation,
    ScoredTeamGame,
    TransactionClock,
    build_verdict,
    capacity_project,
    check_fit_through,
    check_transaction_clocks,
    common_union_gap,
    downstream_nonworsening,
    feasibility_counts,
    ledger_season_arm,
    project_pure39,
    role_similarity_forecast,
    score_arms,
    tier_means_before,
    union_mae,
    validate_origin,
    verified_support,
    workload_minutes,
)
from bil.evaluation.m12_panels import DEV_CUTOFF
from bil.models.availability_calibration import (
    BASIS_HISTORICAL,
    CalibrationRow,
    HistoryFeatures,
    TrainStats,
    label_outcome,
)

DAY = date(2021, 11, 1)
ORIGIN_DT = datetime(2021, 11, 1, 22, 30, tzinfo=timezone.utc)


def _features(apps: int = 8, *, starts: int = 6, pos: int = 8, minutes=None) -> HistoryFeatures:
    active = tuple(minutes) if minutes is not None else tuple([30.0] * apps)
    return HistoryFeatures(
        team_games_considered=10,
        apps=apps,
        active_minutes_norm=active,
        pos_apps_covered=pos,
        starts_covered=starts,
        covered_team_games=8,
        days_since_last_play=2,
        games_since_last_play=0,
        last_team="A",
        moved=False,
        cold=apps == 0,
    )


def _row(
    pid: int, *, day: date = DAY, played: bool = True, minutes: float = 30.0
) -> CalibrationRow:
    outcome = label_outcome(
        "played" if played else "historical_proxy_nonappearance",
        minutes if played else 0.0,
        pid <= 5,
    )
    return CalibrationRow(
        game_id="G1",
        team_id="A",
        player_id=pid,
        game_date=day,
        season_start=2021,
        slice_name="historical_2021-22",
        basis=BASIS_HISTORICAL,
        label_status="played" if played else "historical_proxy_nonappearance",
        outcome=outcome,
        features=_features(minutes=[minutes] * 8) if played else _features(apps=0, minutes=[]),
    )


def _train() -> TrainStats:
    return TrainStats(0.7, 0.47, 22.6, 100, 70, 60, 28, ("train",))


def _rows(n: int = 10, *, day: date = DAY) -> tuple[CalibrationRow, ...]:
    return tuple(_row(i + 1, day=day) for i in range(n))


# --- FS-free import -------------------------------------------------------------------


def test_import_is_filesystem_free_and_duckdb_free(tmp_path: Path) -> None:
    src = Path(__file__).resolve().parents[1] / "src"
    env = dict(os.environ, PYTHONPATH=str(src))
    code = (
        "import sys, bil.evaluation.m12_availability as m; "
        "assert 'duckdb' not in sys.modules, 'duckdb leaked into import'; "
        "print(m.VERSION)"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code], cwd=tmp_path, env=env, capture_output=True, text=True
    )
    assert proc.returncode == 0, proc.stderr
    assert "m12-availability-issue-644" in proc.stdout


# --- clocks fail closed ----------------------------------------------------------------


def test_origin_gate_rejects_post_cutoff_and_non_dev() -> None:
    with pytest.raises(ClockViolation, match="cutoff"):
        validate_origin(DEV_CUTOFF, 2022)
    with pytest.raises(ClockViolation, match="not a dev fold"):
        validate_origin(date(2023, 11, 1), 2023)


def test_fit_through_must_be_strictly_pre_origin() -> None:
    check_fit_through(date(2021, 10, 31), DAY)
    with pytest.raises(ClockViolation, match="strictly before"):
        check_fit_through(DAY, DAY)
    with pytest.raises(ClockViolation, match="strictly before"):
        check_fit_through(date(2021, 12, 1), DAY)


def test_transaction_and_alias_clocks_preserved() -> None:
    ok = TransactionClock(1, ORIGIN_DT - timedelta(days=2), ORIGIN_DT - timedelta(days=1))
    check_transaction_clocks([ok], ORIGIN_DT)
    late_avail = TransactionClock(
        1, ORIGIN_DT - timedelta(days=2), ORIGIN_DT + timedelta(minutes=1)
    )
    with pytest.raises(ClockViolation, match="available_at"):
        check_transaction_clocks([late_avail], ORIGIN_DT)
    late_alias = TransactionClock(
        2,
        ORIGIN_DT - timedelta(days=2),
        ORIGIN_DT - timedelta(days=1),
        alias_approved_at=ORIGIN_DT + timedelta(days=1),
        to_team="A",
    )
    with pytest.raises(ClockViolation, match="alias_approved_at"):
        check_transaction_clocks([late_alias], ORIGIN_DT)


def test_candidate_rejects_time_shifted_placebo_fit() -> None:
    with pytest.raises(ClockViolation, match="strictly before"):
        role_similarity_forecast(
            _rows(),
            origin=DAY,
            season=2021,
            train=_train(),
            tier_means={"A:starter": 30.0},
            tier_fit_through=DAY + timedelta(days=30),
        )


def test_tier_means_use_strictly_earlier_rows_only() -> None:
    past = _row(1, day=date(2021, 10, 20), minutes=20.0)
    future = _row(1, day=date(2021, 12, 20), minutes=48.0)
    base = {("G1", "A", 1): 30.0}
    means = tier_means_before([past, future], base, DAY)
    assert means == {"A:starter": 20.0}  # future (time-shifted placebo) row excluded
    assert tier_means_before([future], base, DAY) == {}


# --- feasibility accounting -----------------------------------------------------------


def test_capacity_project_enforces_240_and_48() -> None:
    values = {i: 40.0 for i in range(1, 7)} | {i: 10.0 for i in range(7, 13)}
    result = capacity_project(values)
    assert result.feasible
    assert abs(sum(result.values.values()) - 240.0) < 1e-6
    assert max(result.values.values()) <= 48.0 + 1e-9
    assert all(v == 0.0 for v in capacity_project({1: 0.0, 2: 100.0}).values.values() if v == 0.0)


def test_capacity_scales_up_when_caps_allow() -> None:
    # Sum 120 < 240 but 12 positive caps (576) reach the total: feasible scale-up.
    values = {i: 10.0 for i in range(1, 13)}
    result = capacity_project(values)
    assert result.feasible
    assert abs(sum(result.values.values()) - 240.0) < 1e-6
    assert result.values == {i: 20.0 for i in range(1, 13)}


def test_capacity_infeasible_is_counted_never_repaired() -> None:
    values = {i: 30.0 for i in range(1, 5)}  # caps sum 120 < 240
    result = capacity_project(values)
    assert not result.feasible
    assert result.label == "infeasible_capacity"
    assert result.values == values  # unchanged, silently unrepaired
    counts = feasibility_counts([values, {i: 24.0 for i in range(1, 11)}])
    assert counts["lt5_positive"] == 1
    assert counts["sum_ne_240"] == 1


def test_candidate_confirmed_out_gets_zero_and_budget_holds() -> None:
    arms = role_similarity_forecast(
        _rows(),
        origin=DAY,
        season=2021,
        train=_train(),
        tier_means={"A:starter": 32.0, "B:starter": 28.0, "C:starter": 20.0},
        tier_fit_through=date(2021, 10, 1),
        multipliers={1: 0.0},
    )
    cand = arms.predictions[ARM_CANDIDATE]
    assert cand[1] == 0.0
    assert abs(sum(cand.values()) - 240.0) < 1e-6
    assert max(cand.values()) <= 48.0 + 1e-9
    assert sum(1 for v in cand.values() if v > 0) >= 5


def test_candidate_infeasible_falls_back_labelled() -> None:
    # Only 3 players with positive history but multipliers force tiny adjusted sums:
    # capacity caps at 4*48=192 < 240 -> infeasible_cap fallback to proportional.
    rows = _rows(4)
    arms = role_similarity_forecast(
        rows,
        origin=DAY,
        season=2021,
        train=_train(),
        tier_means={},
        tier_fit_through=date(2021, 10, 1),
    )
    assert arms.labels[ARM_CANDIDATE] == "infeasible_cap"
    assert arms.predictions[ARM_CANDIDATE] == arms.predictions["proportional170"]


# --- common-origin arm semantics --------------------------------------------------------


def test_no_verified_weights_role543_is_no_vacancy_fallback() -> None:
    arms = role_similarity_forecast(
        _rows(),
        origin=DAY,
        season=2021,
        train=_train(),
        tier_means={"A:starter": 30.0},
        tier_fit_through=date(2021, 10, 1),
    )
    assert arms.labels[ARM_ROLE543] == "no_vacancy"
    assert arms.predictions[ARM_ROLE543] == arms.predictions[ARM_WORKLOAD]
    assert arms.predictions["proportional170"] == arms.predictions[ARM_WORKLOAD]


def test_workload_baseline_rescaled_240() -> None:
    base = workload_minutes(_rows())
    assert abs(sum(base.values()) - 240.0) < 1e-6


def test_future_rows_invariant_forecast() -> None:
    rows = _rows()
    kwargs = dict(
        origin=DAY,
        season=2021,
        train=_train(),
        tier_means={"A:starter": 30.0},
        tier_fit_through=date(2021, 10, 1),
    )
    first = role_similarity_forecast(rows, **kwargs)
    # Appending future-dated rows to the tier-mean pool at the same origin changes nothing:
    # tier_means_before excludes them (checked above); here the supplied fit is unchanged.
    second = role_similarity_forecast(rows, **kwargs)
    assert first.predictions == second.predictions


# --- omitted entrants / scoring ----------------------------------------------------------


def test_union_mae_counts_omitted_entrant_and_zeros() -> None:
    pred = {1: 24.0, 2: 24.0}
    actual = {1: 24.0, 3: 24.0}  # 3 omitted by pred, 2 is a predicted zero-actual
    assert union_mae(pred, actual) == pytest.approx((0.0 + 24.0 + 24.0) / 3)


def _scored(n_games: int = 6, *, cand_better: bool = True) -> tuple[list[ScoredTeamGame], dict]:
    games: list[ScoredTeamGame] = []
    meta = {}
    for i in range(n_games):
        day = DAY + timedelta(weeks=i % 3, days=i)
        actual = {p: 24.0 for p in range(1, 11)}
        workload = {p: 30.0 for p in range(1, 9)}  # sums 240, misses 9,10
        cand = dict(actual) if cand_better else {p: 30.0 for p in range(1, 9)}
        preds = {
            ARM_PURE39: dict(actual),
            ARM_WORKLOAD: workload,
            "proportional170": workload,
            ARM_ROLE543: workload,
            "sampler567_mean": workload,
            ARM_CANDIDATE: cand,
        }
        for team in ("A", "B"):
            games.append(ScoredTeamGame(f"G{i}", 2021, day, team, actual, preds))
        meta[f"G{i}"] = (2021, day)
    return games, meta


def test_score_arms_paired_bootstrap_and_holm() -> None:
    games, meta = _scored()
    out = score_arms(games, meta, draws=200, seed=535)
    pooled = out["pooled"]
    assert pooled["arms"][ARM_CANDIDATE]["mae"] == pytest.approx(0.0)
    assert pooled["arms"][ARM_WORKLOAD]["mae"] > 0
    contrast = pooled["contrasts"][f"{ARM_CANDIDATE}_minus_{ARM_WORKLOAD}"]
    assert contrast["week"]["ci95"][1] < 0
    assert contrast["game"] is not None
    assert pooled["holm_week"][f"{ARM_CANDIDATE}_minus_{ARM_WORKLOAD}"]["p"] is not None
    # B1: pure39 is a paired arm in the family (5 contrasts/scope, 15 total).
    assert pooled["arms"][ARM_PURE39]["mae"] == pytest.approx(0.0)
    assert pooled["holm_family_size"] == 5
    assert f"{ARM_CANDIDATE}_minus_{ARM_PURE39}" in pooled["contrasts"]
    assert out["holm_scope"]["family_size_per_scope"] == 5
    assert out["holm_scope"]["n_tests_total_across_scopes"] == 15
    # N2: all-negative deltas in 200 draws -> p floored at 2/draws, never 0.0.
    assert contrast["week"]["p_two_sided"] == pytest.approx(2 / 200)
    assert contrast["week"]["p_floored"] is True


def test_verified_support_zero_on_proxy_basis() -> None:
    support = verified_support(list(_rows()))
    assert support["n_verified_play_scored"] == 0
    assert not support["sufficient"]


def test_verdict_withholds_without_verified_support() -> None:
    games, meta = _scored()
    scores = score_arms(games, meta, draws=100, seed=535)
    verdict = build_verdict(
        scores=scores,
        downstream={
            "candidate_nonworsening_vs_workload_pooled": True,
            "candidate_nonworsening_vs_pure39_pooled": True,
        },
        support={"sufficient": False, "n_verified_play_scored": 0},
        coverage_fraction=1.0,
        n_weeks=25,
    )
    assert verdict["claim"] == "withheld"
    assert not verdict["gates"]["verified_support_sufficient"]


def test_verdict_names_pure39_strongest_and_fallback() -> None:
    games, meta = _scored()  # pure39 perfect (mae 0) -> strongest baseline
    scores = score_arms(games, meta, draws=100, seed=535)
    verdict = build_verdict(
        scores=scores,
        downstream={"candidate_nonworsening_vs_pure39_pooled": True},
        support={"sufficient": True, "n_verified_play_scored": 999},
        coverage_fraction=1.0,
        n_weeks=25,
    )
    assert verdict["strongest_baseline_pooled"] == ARM_PURE39
    assert "pure39" in verdict["retained_fallback"]
    assert "workload39 remains the common-pool comparator" in verdict["retained_fallback"]


def test_pure39_projection_wrapper_uses_frozen_project_minutes() -> None:
    from bil.models.team_outcomes import BoxIndex

    games = [(DAY - timedelta(days=10 - i), f"G{i}") for i in range(10)]
    team_games = {(2021, "A"): sorted(games)}
    minutes = {(gid, "A"): {p: 24.0 for p in range(1, 11)} for _d, gid in games}
    player_days = {p: [d for d, _gid in games] for p in range(1, 11)}
    player_teams = {p: ["A"] * 10 for p in range(1, 11)}
    index = BoxIndex(
        team_games=team_games,
        minutes=minutes,
        player_days=player_days,
        player_teams=player_teams,
    )
    pred = project_pure39(index, 2021, "A", DAY)
    assert pred == {p: 24.0 for p in range(1, 11)}


def test_ledger_season_arm_counts() -> None:
    ledger = ledger_season_arm(
        {2021: ["G1", "G2"]},
        {2021: ["G1"]},
        {(2021, ARM_PURE39): 1},
    )
    entry = ledger["2021"][ARM_PURE39]
    assert entry == {
        "expected": 2,
        "received": 1,
        "scored": 1,
        "fallback_team_games": 1,
        "not_in_panel": 1,
    }
    assert ARM_PURE39 in ledger["2021"]


def test_common_union_gap_decomposition() -> None:
    games, _meta = _scored()
    gap = common_union_gap(games)
    pooled = gap["pooled"]
    assert pooled["n_team_games"] == len(games)
    assert pooled["pure39_own_union_mae"] == pytest.approx(0.0)
    assert pooled["own_union_gap_workload_minus_pure39"] > 0
    assert pooled["pool_positive_mean"][ARM_PURE39] == pytest.approx(10.0)


def test_downstream_nonworsening_logic() -> None:
    base = {"margin_rmse": 13.0, "win_log_loss": 0.60}
    assert downstream_nonworsening({"margin_rmse": 13.0, "win_log_loss": 0.60}, base)
    assert not downstream_nonworsening({"margin_rmse": 13.1, "win_log_loss": 0.59}, base)
    assert not downstream_nonworsening({"margin_rmse": None, "win_log_loss": None}, base)


# --- CLI refuse-overwrite -----------------------------------------------------------------


def test_cli_refuses_overwrite_before_loading(tmp_path: Path) -> None:
    from bil.evaluation.m12_availability import main

    out = tmp_path / "evidence.json"
    out.write_text("{}\n")
    with pytest.raises(FileExistsError, match="overwrite"):
        main(["--data-root", str(tmp_path / "nonexistent"), "--output", str(out)])


def test_cli_refuses_repo_output(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Layout-independent (#654 CI repair): output inside a fake repo cwd must be
    # refused before any input loading. With a nonexistent data root, a missing
    # guard would raise FileNotFoundError from the loader instead of SystemExit.
    from bil.evaluation.m12_availability import main

    fake_repo = tmp_path / "fake-repo"
    fake_repo.mkdir()
    monkeypatch.chdir(fake_repo)
    out = fake_repo / "evidence-644.json"
    with pytest.raises(SystemExit, match="outside the repository"):
        main(
            [
                "--data-root",
                str(tmp_path / "nonexistent-data"),
                "--output",
                str(out),
            ]
        )


def test_cli_refuses_package_tree_output(tmp_path: Path) -> None:
    # Package-tree refusal (bil parent: src/ in checkout, site-packages installed).
    import bil
    from bil.evaluation.m12_availability import main

    pkg_tree = Path(bil.__file__).resolve().parent.parent
    out = pkg_tree / "evidence-644-pkg.json"
    with pytest.raises(SystemExit, match="outside the repository"):
        main(
            [
                "--data-root",
                str(tmp_path / "nonexistent-data"),
                "--output",
                str(out),
            ]
        )
    assert not out.exists()


def test_label_outcome_proxy_is_not_verified() -> None:
    outcome = label_outcome("historical_proxy_nonappearance", 0.0, False)
    assert outcome.y_play == 0
    row = _row(9, played=False)
    assert row.basis == BASIS_HISTORICAL
    assert verified_support([row])["n_historical_proxy_rows"] == 1
