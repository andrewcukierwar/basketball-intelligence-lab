"""Issue #645 talent simulator (synthetic, FS-free except CLI guards)."""

from __future__ import annotations

from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pytest

from bil.models import m12_talent_simulator as ts
from bil.models.m12_player_sim import PlayerSimConfig, simulate_player_games, synthetic_attribution
from bil.models.m12_simulation import (
    PlayerEffect,
    SimulationRates,
    expected_rotation_minutes,
    personnel_deltas,
    synthetic_game_input,
)
from bil.models.m12_team_counts import Rates


def _talent() -> ts.TalentGameInput:
    return ts.synthetic_talent_game()


def _attrib(talent: ts.TalentGameInput):  # type: ignore[no-untyped-def]
    return synthetic_attribution(talent.game)


# --- identity / decomposition -----------------------------------------------------


def test_neutral_identity_exact_both_skill_modes() -> None:
    talent = _talent()
    ref = dict(talent.reference_home)
    sampled = ts.sample_talent_effects(
        talent.game.home_effects, np.random.default_rng(3), "sampled"
    )
    for sampled_arg in (None, sampled):
        dec = ts.decompose_side(talent.game.home_effects, sampled_arg, ref, ref, ref)
        assert dec.expected_off == 0.0 and dec.draw_off == 0.0 and dec.talent_off == 0.0
        assert dec.total_off == 0.0 and dec.total_def == 0.0


def test_one_player_substitution_known_magnitude() -> None:
    talent = _talent()
    ref = dict(talent.reference_home)
    sub = dict(ref)
    moved = sub.pop(1)
    sub[12] = sub.get(12, 0.0) + moved
    dec = ts.decompose_side(talent.game.home_effects, None, ref, sub, sub)
    exact = (moved / 48.0) * (
        talent.game.home_effects[12].off_per100 - talent.game.home_effects[1].off_per100
    )
    assert dec.expected_off == pytest.approx(exact, rel=1e-12)
    assert dec.expected_off < 0.0  # creator (+8) -> bench (-1)
    assert dec.draw_off == 0.0 and dec.talent_off == 0.0


def test_forced_scratch_decomposition_and_zero_minutes() -> None:
    talent = _talent()
    ref = dict(talent.reference_home)
    scratch = dict(ref)
    creator_mins = scratch[1]
    scratch[1] = 0.0
    bench = list(range(6, 13))
    bench_total = sum(scratch[p] for p in bench)
    for pid in bench:
        scratch[pid] += creator_mins * scratch[pid] / bench_total
    dec = ts.decompose_side(talent.game.home_effects, None, ref, scratch, scratch)
    assert dec.expected_off < 0.0
    # End-to-end: scratched creator scores exactly zero on every draw.
    scratch_talent = ts.TalentGameInput(
        game=talent.game,
        reference_home=ref,
        reference_away=dict(talent.reference_away),
        today_home=scratch,
        today_away=dict(talent.reference_away),
    )
    result = ts.simulate_talent_games(
        scratch_talent,
        _attrib(talent),
        ts.TalentSimConfig(n_draws=200, seed=645, skill_mode="fixed", rotation_mode="expected"),
    )
    assert all(d.player_draw.line(0, 1).points == 0 for d in result.draws)
    assert all(d.player_draw.line(0, 1).minutes_regulation == 0.0 for d in result.draws)


def test_decomposition_counts_talent_once() -> None:
    talent = _talent()
    ref = dict(talent.reference_home)
    today = dict(ref)
    today[1] += 10.0
    today[2] -= 10.0
    fixed = talent.game.home_effects
    sampled = {
        pid: PlayerEffect(
            pid,
            e.off_per100 + (5.0 if pid == 1 else -3.0 if pid == 2 else 0.0),
            e.def_per100 - 2.0,
            e.off_uncertainty,
            e.def_uncertainty,
        )
        for pid, e in fixed.items()
    }
    # D = T != R: draw term vanishes; talent term is exactly (T-R)*(s-f)/48.
    dec = ts.decompose_side(fixed, sampled, ref, today, today)
    assert dec.draw_off == 0.0
    exact_talent_off = (10.0 / 48.0) * 5.0 + (-10.0 / 48.0) * (-3.0)
    assert dec.talent_off == pytest.approx(exact_talent_off, rel=1e-12, abs=1e-12)
    direct_off, direct_def = personnel_deltas(sampled, today, ref)
    assert dec.total_off == pytest.approx(direct_off, abs=1e-12)
    assert dec.total_def == pytest.approx(direct_def, abs=1e-12)


def test_decomposition_sum_randomised_vs_direct() -> None:
    rng = np.random.default_rng(645)
    for _trial in range(10):

        def rand_minutes() -> dict[int, float]:
            w = rng.random(12) + 0.05
            w = w * (240.0 / w.sum())
            return {pid: float(w[pid - 1]) for pid in range(1, 13)}

        fixed = {
            pid: PlayerEffect(pid, float(rng.normal(0, 3)), float(rng.normal(0, 3)), 1.5, 1.0)
            for pid in range(1, 13)
        }
        sampled = ts.sample_talent_effects(fixed, rng, "sampled")
        r_m, t_m, d_m = rand_minutes(), rand_minutes(), rand_minutes()
        dec = ts.decompose_side(fixed, sampled, r_m, t_m, d_m)
        direct_off, direct_def = personnel_deltas(sampled, d_m, r_m)
        assert dec.total_off == pytest.approx(direct_off, abs=1e-9)
        assert dec.total_def == pytest.approx(direct_def, abs=1e-9)


def test_minutes_sum_validation_fails_closed() -> None:
    talent = _talent()
    with pytest.raises(ts.TalentInputError, match="240"):
        ts.decompose_side(
            talent.game.home_effects, None, {1: 100.0}, talent.reference_home, talent.reference_home
        )


def test_integerise_and_expected_draw_counts() -> None:
    talent = _talent()
    ints = ts.integerise_minutes(talent.today_home)
    assert sum(ints.values()) == 240
    draw = ts.expected_rotation_draw(talent.today_home)
    assert draw.regulation_minutes == {pid: float(v) for pid, v in sorted(ints.items())}
    assert len(draw.lineups) == 48 and all(len(s) == 5 for s in draw.lineups)
    with pytest.raises(ts.TalentInputError):
        ts.expected_rotation_draw({1: 100.0, 2: 35.0, 3: 35.0, 4: 35.0, 5: 35.0})


# --- deterministic ladder ----------------------------------------------------------


def test_deterministic_identity_and_ladder_directions() -> None:
    talent = _talent()
    base = ts.deterministic_talent_points(talent, use_expected_personnel=False)
    from bil.models.m12_simulation import deterministic_game

    ref556 = deterministic_game(talent.game)
    assert base.home.points == ref556.home.points
    assert base.away.points == ref556.away.points
    home_up = ts.deterministic_talent_points(talent, home_pp100=10.0, use_expected_personnel=False)
    assert home_up.home.points > base.home.points
    assert home_up.away.points == pytest.approx(base.away.points, rel=1e-12)
    league_up = ts.deterministic_talent_points(
        talent, league_pp100=10.0, use_expected_personnel=False
    )
    assert league_up.total > base.total
    recent_up = ts.deterministic_talent_points(
        talent, recent_home_pp100=10.0, use_expected_personnel=False
    )
    assert recent_up.home.points > base.home.points


def test_expected_personnel_moves_deterministic_points() -> None:
    talent = _talent()
    today = dict(talent.today_home)
    today[1] += 2.0
    today[12] -= 2.0
    moved = ts.TalentGameInput(
        game=talent.game,
        reference_home=dict(talent.reference_home),
        reference_away=dict(talent.reference_away),
        today_home=today,
        today_away=dict(talent.today_away),
    )
    with_personnel = ts.deterministic_talent_points(moved, use_expected_personnel=True)
    without = ts.deterministic_talent_points(moved, use_expected_personnel=False)
    # today[1] (creator, off +8) gained minutes from player 12 (off -1): home points rise.
    assert with_personnel.home.points > without.home.points


# --- one generator: reconciliation, bit-identity, pairing --------------------------


def test_every_draw_reconciled_sampled_and_fixed() -> None:
    talent = _talent()
    attrib = _attrib(talent)
    for skill in ("fixed", "sampled"):
        result = ts.simulate_talent_games(
            talent,
            attrib,
            ts.TalentSimConfig(n_draws=200, seed=645, skill_mode=skill),  # type: ignore[arg-type]
        )
        assert result.n_failed == 0
        for draw in result.draws:
            draw.validate()


def test_bitidentical_to_569_fixed_skill() -> None:
    talent = _talent()
    attrib = _attrib(talent)
    ours = ts.simulate_talent_games(
        talent, attrib, ts.TalentSimConfig(n_draws=300, seed=569, skill_mode="fixed")
    )
    theirs = simulate_player_games(talent.game, attrib, PlayerSimConfig(n_draws=300, seed=569))
    assert ours.n_failed == theirs.n_failed
    assert any(d.ot_periods > 0 for d in ours.draws)
    for o, r in zip(ours.draws, theirs.draws, strict=True):
        assert o.player_draw.home == r.home
        assert o.player_draw.away == r.away
        assert o.home_points == r.home_points
        assert o.ot_periods == r.ot_periods
        assert o.player_draw.pace_draw == r.pace_draw
        for side in (0, 1):
            for pid in attrib.pools()[side]:
                assert o.player_draw.line(side, pid).points == r.line(side, pid).points


def test_paired_stream_determinism_and_crn_minutes() -> None:
    talent = _talent()
    attrib = _attrib(talent)
    cfg = ts.TalentSimConfig(n_draws=200, seed=645, skill_mode="fixed")
    first = ts.simulate_talent_games(talent, attrib, cfg)
    second = ts.simulate_talent_games(talent, attrib, cfg)
    assert [d.margin for d in first.draws] == [d.margin for d in second.draws]
    sampled = ts.simulate_talent_games(talent, attrib, replace(cfg, skill_mode="sampled"))
    # Rotation minutes pair draw-by-draw across skill arms (CRN).
    for o, s in zip(first.draws, sampled.draws, strict=True):
        for pid in attrib.pools()[0]:
            assert (
                o.player_draw.line(0, pid).minutes_regulation
                == s.player_draw.line(0, pid).minutes_regulation
            )
    assert first.draws[0].player_draw.pace_draw == sampled.draws[0].player_draw.pace_draw


def test_illegal_draw_rejected_and_partial_failures_counted() -> None:
    talent = _talent()
    attrib = _attrib(talent)
    result = ts.simulate_talent_games(talent, attrib, ts.TalentSimConfig(n_draws=200, seed=645))
    tampered = replace(
        result.draws[0],
        player_draw=replace(
            result.draws[0].player_draw, home_points=result.draws[0].home_points + 1
        ),
    )
    with pytest.raises(Exception):  # noqa: B017 - typed reconciliation failure
        tampered.validate()
    # OT cap 0: tied-regulation draws fail and are counted, successes kept.
    capped = ts.simulate_talent_games(
        talent, attrib, ts.TalentSimConfig(n_draws=1000, seed=645, max_ot_periods=0)
    )
    assert 0 < capped.n_failed < capped.n_requested
    assert dict(capped.failure_counts)["NonterminatingSequenceError"] == capped.n_failed
    for draw in capped.draws:
        draw.validate()


def test_nonterminating_all_fail_raises_typed() -> None:
    talent = _talent()
    rates = SimulationRates.from_team_rates(
        Rates(
            three_share=0.0,
            made_two_per_fga=0.25,
            made_three_per_fga=0.0,
            turnovers_per_possession=0.0,
            free_throws_per_fga=0.0,
            ft_conversion=0.5,
            separate_trips_per_fga=0.0,
            and_ones_per_fga=0.0,
            continuation=1.0,
        ),
        tov_live_share=0.5,
    )
    bad = replace(talent.game, home_rates=rates, away_rates=rates)
    bad_talent = ts.TalentGameInput(
        game=bad,
        reference_home=dict(talent.reference_home),
        reference_away=dict(talent.reference_away),
        today_home=dict(talent.today_home),
        today_away=dict(talent.today_away),
    )
    with pytest.raises(ts.TalentSimError, match="all 20 talent draws failed"):
        ts.simulate_talent_games(
            bad_talent, _attrib(talent), ts.TalentSimConfig(n_draws=20, max_attempts_per_trip=3)
        )


def test_identity_gates_pass() -> None:
    gates = ts.run_identity_gates(n_draws=200, seed=645)
    assert gates["passed"] is True
    assert all(c["passed"] for c in gates["checks"])


# --- clocks / export parsing ---------------------------------------------------------


def test_fail_closed_dates() -> None:
    with pytest.raises(ts.TalentClockError):
        ts.validate_dev_origin(date(2023, 7, 1), 2022)
    with pytest.raises(ts.TalentClockError):
        ts.validate_dev_origin(date(2024, 1, 1), 2023)
    with pytest.raises(ts.TalentClockError):
        ts.validate_rating_clock(
            rating_origin=date(2022, 1, 10),
            residual_fit_through=date(2022, 1, 9),
            game_origin=date(2022, 1, 9),
            season=2022,
        )


def _rating(pid: int, origin: date, *, fit: date) -> ts.TalentRating:
    return ts.TalentRating(
        player_id=pid,
        origin_date=origin,
        residual_fit_through=fit,
        off_per100=3.0,
        def_per100=-1.0,
        off_uncertainty=2.0,
        def_uncertainty=1.0,
        team_id_at_origin="1610612747",
        fallback_status="supported",
        skills={"skill_fga_per_36": 18.0, "skill_fg3_share": 0.4, "skill_fta_per_36": 5.0},
    )


def test_effects_at_origin_fallback_zero_and_clock() -> None:
    by_date = {date(2021, 10, 19): {1: _rating(1, date(2021, 10, 19), fit=date(2021, 5, 16))}}
    effects, ratings, origin, n_fb = ts.effects_at_origin(
        by_date, game_origin=date(2021, 10, 20), season=2021, player_ids=[1, 999]
    )
    assert origin == date(2021, 10, 19)
    assert effects[1].off_per100 == 3.0 and effects[1].off_uncertainty == 2.0
    assert effects[999].off_per100 == 0.0 and effects[999].off_uncertainty == 0.0
    assert ratings[999] is None and n_fb == 1
    # A rating dated after the game must never be selected.
    future = {date(2021, 12, 1): {1: _rating(1, date(2021, 12, 1), fit=date(2021, 5, 16))}}
    effects2, _r2, origin2, n_fb2 = ts.effects_at_origin(
        future, game_origin=date(2021, 11, 1), season=2021, player_ids=[1]
    )
    assert origin2 is None and n_fb2 == 1 and effects2[1].off_per100 == 0.0


def test_rating_row_clock_and_shares_fallback() -> None:
    row = {
        "player_id": "7",
        "origin_date": "2021-10-19",
        "residual_fit_through": "2021-10-19",
        "off_per100": "1.0",
        "def_per100": "0.0",
        "uncertainty_off_per100": "1.0",
        "uncertainty_def_per100": "1.0",
        "team_id_at_origin": "1",
        "fallback_status": "supported",
    }
    with pytest.raises(ts.TalentClockError):
        ts.rating_from_export_row(row)
    fallback = ts.shares_from_rating(7, None)
    assert fallback.shot2_weight == 1.0 and fallback.tov_weight == 1.0
    rating = _rating(7, date(2021, 10, 19), fit=date(2021, 5, 16))
    shares = ts.shares_from_rating(7, rating)
    assert shares.shot2_weight == pytest.approx(18.0 * 0.6)
    assert shares.shot3_weight == pytest.approx(18.0 * 0.4)


# --- context increments ---------------------------------------------------------------


def _context_row(
    day: date, game: str, team: str, opp: str, home: bool, pts: float
) -> ts.TeamContextRow:
    return ts.TeamContextRow(
        game_id=game,
        season=2021,
        day=day,
        team_id=team,
        opp_team_id=opp,
        home=home,
        pts=pts,
        poss=100.0,
        fgm=40.0,
        fg3m=10.0,
        fga=80.0,
        minutes=48.0,
    )


def test_context_increments_zero_at_centred_history() -> None:
    rows: list[ts.TeamContextRow] = []
    base = date(2021, 10, 19)
    for i in range(20):
        day = base + timedelta(days=i)
        rows.append(_context_row(day, f"G{i}", "H", "A", True, 110.0))
        rows.append(_context_row(day, f"G{i}", "A", "H", False, 110.0))
    # Prior-season rows for league/recent centring.
    prior = date(2020, 11, 1)
    for i in range(20):
        day = prior + timedelta(days=i)
        rows.append(
            ts.TeamContextRow(
                game_id=f"P{i}",
                season=2020,
                day=day,
                team_id="H",
                opp_team_id="A",
                home=True,
                pts=110.0,
                poss=100.0,
                fgm=40.0,
                fg3m=10.0,
                fga=80.0,
                minutes=48.0,
            )
        )
        rows.append(
            ts.TeamContextRow(
                game_id=f"P{i}",
                season=2020,
                day=day,
                team_id="A",
                opp_team_id="H",
                home=False,
                pts=110.0,
                poss=100.0,
                fgm=40.0,
                fg3m=10.0,
                fga=80.0,
                minutes=48.0,
            )
        )
    out = ts.context_increments_at(
        rows, origin=base + timedelta(days=20), season=2021, home_team="H", away_team="A"
    )
    assert out["home_pp100"] == 0.0
    assert out["league_pp100"] == 0.0
    assert out["recent_home_pp100"] == 0.0
    assert out["recent_away_pp100"] == 0.0
    with pytest.raises(ts.TalentClockError):
        ts.context_increments_at(rows, origin=base, season=2021, home_team="H", away_team="A")


def test_context_home_increment_direction() -> None:
    rows: list[ts.TeamContextRow] = []
    base = date(2021, 10, 19)
    for i in range(30):
        day = base + timedelta(days=i)
        rows.append(_context_row(day, f"G{i}", "H", "A", True, 115.0))
        rows.append(_context_row(day, f"G{i}", "A", "H", False, 105.0))
    out = ts.context_increments_at(
        rows, origin=base + timedelta(days=30), season=2021, home_team="H", away_team="A"
    )
    assert out["home_pp100"] > 0.0


# --- scoring helpers -------------------------------------------------------------------


def test_energy_score_known_values() -> None:
    single = ts.energy_score(np.array([10.0]), np.array([0.0]), 13.0, 4.0)
    assert single == pytest.approx(5.0)  # dist((10,0),(13,4)) = 5, pairwise term 0
    two = ts.energy_score(np.array([0.0, 2.0]), np.array([0.0, 0.0]), 1.0, 0.0)
    assert two == pytest.approx(0.5)  # term1=1, pairwise mean=1 -> 1-0.5


def test_budget_gate_refuses_incredible_projection() -> None:
    assert ts.projected_seconds(10, 5, 100, 0.01) == pytest.approx(50.0)
    ts.require_budget_credible(100.0, mode="pilot")
    with pytest.raises(ts.TalentGateError, match="budget"):
        ts.require_budget_credible(1300.0, mode="pilot")
    with pytest.raises(ts.TalentGateError, match="budget"):
        ts.require_budget_credible(4000.0, mode="full")


# --- CLI guards --------------------------------------------------------------------------


def test_cli_refuses_overwrite_before_loading(tmp_path: Path) -> None:
    out = tmp_path / "evidence.json"
    out.write_text("{}\n", encoding="utf-8")
    with pytest.raises(FileExistsError, match="overwrite"):
        ts.main(["--output", str(out), "--synthetic-only"])


def test_cli_refuses_repo_and_package_outputs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_repo = tmp_path / "fake-repo"
    fake_repo.mkdir()
    monkeypatch.chdir(fake_repo)
    inside = fake_repo / "evidence-645.json"
    with pytest.raises(SystemExit, match="outside the repository"):
        ts.main(["--output", str(inside), "--data-root", str(tmp_path / "nonexistent")])
    assert not inside.exists()
    import bil

    monkeypatch.chdir(tmp_path)
    inside_pkg = Path(bil.__file__).resolve().parent / "should-not-exist-645.json"
    with pytest.raises(SystemExit, match="outside the repository"):
        ts.main(["--output", str(inside_pkg), "--data-root", str(tmp_path / "nonexistent")])
    assert not inside_pkg.exists()


def test_cli_full_mode_refuses_incredible_budget(tmp_path: Path) -> None:
    out = tmp_path / "full-refused.json"
    with pytest.raises(ts.TalentGateError, match="budget"):
        ts.main(
            [
                "--output",
                str(out),
                "--synthetic-only",
                "--mode",
                "full",
                "--draws-per-game",
                "10000000",
            ]
        )
    assert not out.exists()


def test_mcse_gate_refuses_low_draw_counts() -> None:
    assert ts.worst_case_win_mcse(625) == pytest.approx(0.02)
    ts.require_mcse_credible(625)
    with pytest.raises(ts.TalentGateError, match="MCSE"):
        ts.require_mcse_credible(624)
    with pytest.raises(ts.TalentGateError, match="MCSE"):
        ts.require_mcse_credible(100)


def test_cli_low_draw_runs_refused_both_modes(tmp_path: Path) -> None:
    full_out = tmp_path / "full-100.json"
    with pytest.raises(ts.TalentGateError, match="MCSE"):
        ts.main(
            [
                "--output",
                str(full_out),
                "--synthetic-only",
                "--mode",
                "full",
                "--draws-per-game",
                "100",
            ]
        )
    assert not full_out.exists()
    pilot_out = tmp_path / "pilot-30.json"
    with pytest.raises(ts.TalentGateError, match="MCSE"):
        ts.main(
            [
                "--output",
                str(pilot_out),
                "--synthetic-only",
                "--mode",
                "pilot",
                "--draws-per-game",
                "30",
            ]
        )
    assert not pilot_out.exists()


def test_advancement_requires_every_decision_gate() -> None:
    base = ts.build_verdict_645(
        pooled_week_ci95_upper=-0.1,
        fold_delta_rmse={2021: -0.2, 2022: -0.1},
        pooled_holm_reject=True,
        safety_rel_harm=0.0,
        coverage_fraction=1.0,
        weeks_by_fold={2021: 25, 2022: 25},
    )
    assert base["label"] == "advance_candidate_to_independent_reproduction"
    # Pooled pass but one fold worse: cannot advance.
    one_fold_worse = ts.build_verdict_645(
        pooled_week_ci95_upper=-0.1,
        fold_delta_rmse={2021: -0.2, 2022: 0.05},
        pooled_holm_reject=True,
        safety_rel_harm=0.0,
        coverage_fraction=1.0,
        weeks_by_fold={2021: 25, 2022: 25},
    )
    assert one_fold_worse["label"] != "advance_candidate_to_independent_reproduction"
    assert any("2022" in r for r in one_fold_worse["reasons"])
    # Holm non-rejection, missing safety, and harm all block.
    for kwargs in (
        {"pooled_holm_reject": False},
        {"safety_rel_harm": None},
        {"safety_rel_harm": 0.03},
        {"pooled_week_ci95_upper": 0.0},
        {"coverage_fraction": 0.9},
    ):
        merged = {
            "pooled_week_ci95_upper": -0.1,
            "fold_delta_rmse": {2021: -0.2, 2022: -0.1},
            "pooled_holm_reject": True,
            "safety_rel_harm": 0.0,
            "coverage_fraction": 1.0,
            "weeks_by_fold": {2021: 25, 2022: 25},
        }
        merged.update(kwargs)  # type: ignore[arg-type]
        verdict = ts.build_verdict_645(**merged)  # type: ignore[arg-type]
        assert verdict["label"] != "advance_candidate_to_independent_reproduction"


def test_synthetic_evidence_fallback_fields_explicit(tmp_path: Path) -> None:
    out = tmp_path / "synth-evidence.json"
    evidence = ts.run_evidence(
        data_root=None,
        talent_export=None,
        output=out,
        synthetic_only=True,
        draws_per_game=700,
        gate_draws=100,
    )
    panel = evidence["panel"]
    # Explicit per-arm totals present (computed zeros, not dropped).
    assert set(panel["failure_totals_by_arm"]) == set(ts.SIM_ARMS[:5])
    assert set(panel["fallback_counts_by_arm"]) == set(ts.SIM_ARMS[:5])
    assert all(v == 0 for v in panel["fallback_counts_by_arm"].values())
    # Per-game fallback fields distinguish not-computed (synthetic fixture).
    record = evidence["per_game"][0]
    assert record["fallback0_home_players"] is None
    assert record["rating_origin_home"] is None
    assert record["fallback0_status"] == "not_computed_synthetic_fixture_no_export_join"
    assert out.exists()


def test_synthetic_game_input_matches_568_fixture() -> None:
    # Guard against accidental drift from the #568 synthetic fixture shape.
    game = synthetic_game_input()
    talent = _talent()
    assert talent.game.game_id == game.game_id
    assert expected_rotation_minutes(game.home_rotation) == pytest.approx(
        dict(talent.reference_home)  # type: ignore[type-var]
    )
