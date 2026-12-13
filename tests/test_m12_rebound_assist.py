"""Issue #559 rebound/assist allocation fixtures (synthetic, FS-free)."""

from __future__ import annotations

from collections import Counter
from datetime import date, timedelta
from pathlib import Path

import pytest

from bil.models.m12_rebound_assist import (
    ARMS,
    STAT_NAMES,
    RebAstHistory,
    ReboundAssistRow,
    SlateInput,
    SlatePlayerInput,
    TeamCategories,
    TeamOpportunityBudgets,
    _accumulate_team_categories,
    _clip_team_category,
    _count_slate_basis_flags,
    _positive_window_from_prior,
    _team_category_means,
    allocate_slate,
    assisted_share_from_sums,
    paired_delta,
    recent_reb_ast_profile,
    run_evidence,
    score_rows,
    slice_scores,
    tail_diagnostics,
)

DAY0 = date(2024, 1, 1)


def budgets(**overrides: object) -> TeamOpportunityBudgets:
    base: dict[str, object] = dict(
        oreb_opp=40.0,
        dreb_opp=60.0,
        oreb_total=12.0,
        dreb_total=35.0,
        tov_total=14.0,
        fgm_total=40.0,
        assisted_share=0.6,
    )
    base.update(overrides)
    return TeamOpportunityBudgets(**base)  # type: ignore[arg-type]


def player(pid: int, **overrides: object) -> SlatePlayerInput:
    base: dict[str, object] = dict(
        player_id=pid,
        minutes=24.0,
        p_play_proxy=0.9,
        neutral_counts=(1.0, 4.0, 5.0, 3.0, 1.0),
        oreb_rate=0.10,
        dreb_rate=0.20,
        tov_rate=0.14,
        ast_rate=0.30,
        makes_proj=5.0,
        handler_rate_per_min=0.20,
    )
    base.update(overrides)
    return SlatePlayerInput(**base)  # type: ignore[arg-type]


def slate(players: tuple[SlatePlayerInput, ...], **overrides: object) -> SlateInput:
    base: dict[str, object] = dict(
        game_id="0022400001",
        team_id="T1",
        opp_team_id="T2",
        season_start_year=2024,
        game_date=DAY0,
        origin_iso="2024-01-01T00:00:00-05:00",
        basis="unconditional",
        pace48=100.0,
        budgets=budgets(),
        players=players,
    )
    base.update(overrides)
    return SlateInput(**base)  # type: ignore[arg-type]


def simple_slate() -> SlateInput:
    return slate(
        (
            player(1),
            player(2, ast_rate=0.50, tov_rate=0.20, handler_rate_per_min=0.50),
            # fringe creator: highest handler rate but scenario-absent
            player(3, p_play_proxy=0.2, handler_rate_per_min=1.0),
            player(4, minutes=0.0),
        )
    )


def test_reconciliation_identities_per_stat_exact():
    alloc = allocate_slate(simple_slate())
    b = budgets()
    assert set(alloc.rows[0].counts_by_arm) == set(ARMS)
    for arm in ("budget_scaled_neutral", "opportunity_alloc", "role_change_alloc"):
        team = alloc.team_by_arm[arm]
        sums = [sum(r.counts_by_arm[arm][j] for r in alloc.rows) for j in range(5)]
        assert sums[0] + (team.oreb_team or 0.0) == pytest.approx(b.oreb_total, abs=1e-9)
        assert sums[1] + (team.dreb_team or 0.0) == pytest.approx(b.dreb_total, abs=1e-9)
        assert sums[2] == pytest.approx(sums[0] + sums[1], abs=1e-9)
        assert sums[4] + (team.tov_team or 0.0) == pytest.approx(b.tov_total, abs=1e-9)
        assert sums[3] + (team.assist_residual or 0.0) == pytest.approx(
            b.assist_allocable, abs=1e-9
        )
        for row in alloc.rows:
            c = row.counts_by_arm[arm]
            assert c[2] == pytest.approx(c[0] + c[1], abs=1e-12)
            assert all(v >= 0 for v in c)
    # neutral baseline is the supplied direct-rate reference (no budget claim)
    assert alloc.team_by_arm["neutral_baseline"].oreb_team is None
    assert alloc.rows[0].counts_by_arm["neutral_baseline"] == (1.0, 4.0, 5.0, 3.0, 1.0)


def test_team_category_absorbs_shortfall_and_scaling_caps_excess():
    # low rates: raw sums below budgets -> team categories absorb the rest
    low = slate((player(1, oreb_rate=0.01, dreb_rate=0.01, tov_rate=0.01, ast_rate=0.01),))
    alloc = allocate_slate(low)
    team = alloc.team_by_arm["opportunity_alloc"]
    assert (team.oreb_team or 0) > 0
    assert (team.dreb_team or 0) > 0
    assert (team.tov_team or 0) > 0
    assert (team.assist_residual or 0) > 0
    # hand check: oreb raw = 0.01 * 40 * 24/48 = 0.2; team = 12 - 0.2
    assert alloc.rows[0].counts_by_arm["opportunity_alloc"][0] == pytest.approx(0.2)
    assert team.oreb_team == pytest.approx(11.8)
    # huge rates: raw sums over budgets -> scaled down, team category zero
    high = slate(
        (
            player(1, oreb_rate=1.0, dreb_rate=1.0, tov_rate=1.0),
            player(2, oreb_rate=1.0, dreb_rate=1.0, tov_rate=1.0),
        )
    )
    alloc_high = allocate_slate(high)
    team_high = alloc_high.team_by_arm["opportunity_alloc"]
    assert team_high.oreb_team == 0.0 and team_high.dreb_team == 0.0 and team_high.tov_team == 0.0
    assert "opportunity_alloc:oreb_raw_over_budget_scaled" in alloc_high.flags
    assert sum(r.counts_by_arm["opportunity_alloc"][0] for r in alloc_high.rows) == pytest.approx(
        12.0
    )


def test_two_bigs_split_rebounds_by_opportunities_faced():
    # two bigs, same minutes: oreb split proportional to per-opportunity rates
    big_a = player(1, minutes=30.0, oreb_rate=0.30, dreb_rate=0.10)
    big_b = player(2, minutes=30.0, oreb_rate=0.10, dreb_rate=0.30)
    guard = player(3, minutes=30.0, oreb_rate=0.0, dreb_rate=0.0, tov_rate=0.0, ast_rate=0.0)
    alloc = allocate_slate(slate((big_a, big_b, guard)))
    by_id = {r.player_id: r.counts_by_arm["opportunity_alloc"] for r in alloc.rows}
    # raw oreb: A 0.3*40*30/48=7.5, B 2.5 -> sum 10 <= 12, no scaling
    assert by_id[1][0] == pytest.approx(7.5)
    assert by_id[2][0] == pytest.approx(2.5)
    # raw dreb: A 0.1*60*30/48=3.75, B 11.25
    assert by_id[1][1] == pytest.approx(3.75)
    assert by_id[2][1] == pytest.approx(11.25)
    # rebounds <= total opportunities (100) and identity
    assert by_id[1][2] == pytest.approx(11.25)
    assert by_id[1][2] <= 100.0


def test_self_assist_exclusion_and_teammate_cap():
    # player 1 makes all projected FGs -> teammate makes zero -> assists zero
    scorer = player(1, makes_proj=40.0, ast_rate=1.0)
    mate = player(2, makes_proj=0.0, ast_rate=0.5)
    alloc = allocate_slate(slate((scorer, mate)))
    by_id = {r.player_id: r.counts_by_arm["opportunity_alloc"] for r in alloc.rows}
    assert by_id[1][3] == 0.0
    # mate can assist scorer's makes: raw = 0.5 * 40 * 24/48 = 10 <= allocable 24
    assert by_id[2][3] == pytest.approx(10.0)
    for arm in ("budget_scaled_neutral", "opportunity_alloc", "role_change_alloc"):
        for row in alloc.rows:
            assert row.counts_by_arm[arm][3] <= 40.0 + 1e-9


def test_no_eligible_assister_zero_with_flag():
    # nobody with an assist rate: assists exactly zero, residual absorbs allocable
    alloc = allocate_slate(slate((player(1, ast_rate=0.0), player(2, ast_rate=0.0))))
    assert "assists:no_eligible_assister_zero" in alloc.flags
    for row in alloc.rows:
        assert row.counts_by_arm["opportunity_alloc"][3] == 0.0
    assert alloc.team_by_arm["opportunity_alloc"].assist_residual == pytest.approx(24.0)


def test_complete_absence_all_zero_slate():
    alloc = allocate_slate(
        slate(
            (player(1, minutes=0.0), player(2, minutes=0.0)),
            budgets=budgets(),
        )
    )
    assert alloc.creator_id is None
    for row in alloc.rows:
        for arm in ("budget_scaled_neutral", "opportunity_alloc", "role_change_alloc"):
            assert all(v == 0.0 for v in row.counts_by_arm[arm])
    team = alloc.team_by_arm["opportunity_alloc"]
    assert team.oreb_team == pytest.approx(12.0)
    assert team.dreb_team == pytest.approx(35.0)
    assert team.tov_team == pytest.approx(14.0)
    assert team.assist_residual == pytest.approx(24.0)
    # zero-budget slate is also all-zero and reconciles trivially
    zero = allocate_slate(
        slate(
            (player(1),),
            budgets=budgets(
                oreb_opp=0.0,
                dreb_opp=0.0,
                oreb_total=0.0,
                dreb_total=0.0,
                tov_total=0.0,
                fgm_total=0.0,
            ),
        )
    )
    assert all(v == 0.0 for v in zero.rows[0].counts_by_arm["opportunity_alloc"])


def test_creator_absence_redistribution_conservation():
    alloc = allocate_slate(simple_slate())
    assert alloc.creator_id == 3
    assert alloc.creator_scenario_absent
    by_id = {r.player_id: r for r in alloc.rows}
    # absent creator: exactly zero assists/turnovers on the role arm only
    assert by_id[3].counts_by_arm["opportunity_alloc"][3] > 0
    assert by_id[3].counts_by_arm["role_change_alloc"][3] == 0.0
    assert by_id[3].counts_by_arm["role_change_alloc"][4] == 0.0
    # conservation: role ast/tov player sums+categories equal the same budgets
    for j, team_value, budget in (
        (3, alloc.team_by_arm["role_change_alloc"].assist_residual, 24.0),
        (4, alloc.team_by_arm["role_change_alloc"].tov_team, 14.0),
    ):
        role_sum = sum(r.counts_by_arm["role_change_alloc"][j] for r in alloc.rows)
        opp_sum = sum(r.counts_by_arm["opportunity_alloc"][j] for r in alloc.rows)
        assert role_sum + (team_value or 0.0) == pytest.approx(budget, abs=1e-9)
        assert role_sum == pytest.approx(opp_sum, abs=1e-9)  # same player totals
    # remaining handlers gain the creator's shares
    assert (
        by_id[1].counts_by_arm["role_change_alloc"][3]
        > by_id[1].counts_by_arm["opportunity_alloc"][3]
    )
    # rebounds unchanged by the role step
    for row in alloc.rows:
        assert row.counts_by_arm["role_change_alloc"][2] == pytest.approx(
            row.counts_by_arm["opportunity_alloc"][2]
        )
    # inactive player zero everywhere on allocation arms
    for arm in ("budget_scaled_neutral", "opportunity_alloc", "role_change_alloc"):
        assert all(v == 0.0 for v in by_id[4].counts_by_arm[arm])


def test_role_arm_equals_opportunity_when_creator_present():
    alloc = allocate_slate(slate((player(1), player(2, handler_rate_per_min=0.9))))
    assert not alloc.creator_scenario_absent
    for row in alloc.rows:
        assert row.counts_by_arm["role_change_alloc"] == row.counts_by_arm["opportunity_alloc"]


def test_budget_scaled_neutral_isolated_level_step():
    alloc = allocate_slate(simple_slate())
    # scaled arm player sums equal opportunity sums for oreb/dreb/tov
    for j in (0, 1, 4):
        scaled_sum = sum(r.counts_by_arm["budget_scaled_neutral"][j] for r in alloc.rows)
        opp_sum = sum(r.counts_by_arm["opportunity_alloc"][j] for r in alloc.rows)
        assert scaled_sum == pytest.approx(opp_sum, abs=1e-9)
    # assists: scaled sum <= opportunity sum (caps, no redistribution)
    scaled_ast = sum(r.counts_by_arm["budget_scaled_neutral"][3] for r in alloc.rows)
    opp_ast = sum(r.counts_by_arm["opportunity_alloc"][3] for r in alloc.rows)
    assert scaled_ast <= opp_ast + 1e-9


def test_future_mutation_invariance_allocation_and_profile():
    first = allocate_slate(simple_slate())
    later = slate(
        (player(9),),
        game_id="0022400002",
        game_date=DAY0 + timedelta(days=7),
        budgets=budgets(oreb_total=20.0),
    )
    allocate_slate(later)
    again = allocate_slate(simple_slate())
    assert again.rows[0].counts_by_arm == first.rows[0].counts_by_arm
    assert again.flags == first.flags

    hist = [
        RebAstHistory(
            DAY0 - timedelta(days=d), 7, "T1", 30.0, 60.0, 3.0, 5.0, 4.0, 1.0, 6.0, 60.0, 55.0, 40.0
        )
        for d in (3, 2, 1)
    ]
    before = recent_reb_ast_profile(hist, DAY0, league_rates=(0.05, 0.20, 0.14, 0.25))
    future = hist + [
        RebAstHistory(
            DAY0 + timedelta(days=30),
            7,
            "T1",
            30.0,
            60.0,
            99.0,
            99.0,
            99.0,
            99.0,
            99.0,
            1.0,
            1.0,
            1.0,
        )
    ]
    after = recent_reb_ast_profile(future, DAY0, league_rates=(0.05, 0.20, 0.14, 0.25))
    assert after == before


def hist_row(days_ago: int, **overrides: object) -> RebAstHistory:
    base: dict[str, object] = dict(
        game_date=DAY0 - timedelta(days=days_ago),
        player_id=7,
        team_id="T1",
        minutes=30.0,
        possessions=60.0,
        oreb=3.0,
        dreb=6.0,
        ast=5.0,
        tov=2.0,
        fgm=6.0,
        team_oreb_opp=60.0,
        team_dreb_opp=60.0,
        team_fgm=40.0,
    )
    base.update(overrides)
    return RebAstHistory(**base)  # type: ignore[arg-type]


def test_recent_profile_hand_computed_shrinkage_and_fallback():
    hist = [hist_row(2), hist_row(1), hist_row(0, oreb=99.0)]  # origin excluded
    prof = recent_reb_ast_profile(hist, DAY0, league_rates=(0.05, 0.20, 0.14, 0.25))
    # oreb exposure: 2 * 60 * 30/48 = 75; rate = (6 + 50*0.05)/(75+50)
    assert prof.oreb_rate == pytest.approx((6 + 2.5) / 125)
    # tov exposure: 120 poss; rate = (4 + 50*0.14)/(120+50)
    assert prof.tov_rate == pytest.approx((4 + 7.0) / 170)
    # ast exposure: 2 * (40-6) * 30/48 = 42.5; rate = (10 + 50*0.25)/(42.5+50)
    assert prof.ast_rate == pytest.approx((10 + 12.5) / 92.5)
    assert not any(prof.league_fallback)
    empty = recent_reb_ast_profile([], DAY0, league_rates=(0.05, 0.20, 0.14, 0.25))
    assert empty.oreb_rate == pytest.approx(0.05)
    assert all(empty.league_fallback)


def test_assisted_share_shrinkage():
    share, fallback = assisted_share_from_sums(50.0, 100.0, 0.60, shrink_k=100.0)
    assert share == pytest.approx((50 + 60) / 200)
    assert not fallback
    share2, fallback2 = assisted_share_from_sums(0.0, 0.0, 0.60)
    assert share2 == pytest.approx(0.60) and fallback2


def test_invalid_inputs_fail_closed():
    with pytest.raises(ValueError, match="duplicate player"):
        slate((player(1), player(1)))
    with pytest.raises(ValueError, match="exceed rebound"):
        budgets(oreb_total=50.0, oreb_opp=40.0)
    with pytest.raises(ValueError, match="must lie in \\[0, 1\\]"):
        player(1, oreb_rate=1.5)


def make_row(pid: int, **overrides: object) -> ReboundAssistRow:
    row_basis = str(overrides.get("basis", "unconditional"))
    alloc = allocate_slate(
        slate(
            (player(pid), player(pid + 100, minutes=20.0)),
            basis=row_basis,
        )
    )
    mine = alloc.rows[0]
    base: dict[str, object] = dict(
        game_id="0022400001",
        season_start_year=2024,
        game_date=DAY0,
        origin_iso="2024-01-01T00:00:00-05:00",
        team_id="T1",
        opp_team_id="T2",
        player_id=pid,
        eligibility_basis="historical_proxy_recent_team",
        basis=row_basis,
        minutes_basis=24.0,
        conditional_minutes=30.0,
        expected_minutes=24.0,
        p_play_proxy=0.9,
        pace48=100.0,
        budgets=budgets(),
        makes_proj=5.0,
        counts_by_arm=dict(mine.counts_by_arm),
        team_by_arm=dict(alloc.team_by_arm),
        actuals=(2.0, 5.0, 7.0, 4.0, 2.0),
        actual_minutes=24.0,
        appeared=True,
        participated=True,
        actual_basis="appeared",
    )
    base.update(overrides)
    return ReboundAssistRow(**base)  # type: ignore[arg-type]


def test_sample_separation_and_guards():
    played = make_row(1)
    cond_twin = make_row(1, basis="conditional", minutes_basis=30.0)
    nonapp = make_row(
        2,
        appeared=False,
        participated=False,
        actual_minutes=0.0,
        actuals=(0.0,) * 5,
        actual_basis="proxy_nonappearance",
    )
    proxy = score_rows([played, nonapp], sample="historical_proxy_all")
    assert proxy["opportunity_alloc"]["rebounds"]["n"] == 2
    assert proxy["neutral_baseline"]["turnovers"]["n"] == 2
    cond = score_rows([cond_twin], sample="conditional_on_playing")
    assert cond["opportunity_alloc"]["assists"]["n"] == 1
    with pytest.raises(ValueError, match="unconditional-basis|eligibility_basis"):
        score_rows([played, cond_twin], sample="historical_proxy_all")
    with pytest.raises(ValueError, match="duplicate"):
        score_rows([played, played], sample="historical_proxy_all")


def test_paired_steps_and_tail_smoke():
    rows = []
    for i in range(5):
        rows.append(
            make_row(
                300 + i,
                game_id=f"002240001{i}",
                game_date=DAY0 + timedelta(days=7 * i),
                origin_iso=f"2024-01-{1 + 7 * i:02d}T00:00:00-05:00",
            )
        )
    share_step = paired_delta(
        rows,
        sample="historical_proxy_all",
        candidate="opportunity_alloc",
        control="budget_scaled_neutral",
        stat="rebounds",
        draws=20,
    )
    assert share_step["n"] == 5
    # role step is exactly zero for rebounds by construction
    role_step = paired_delta(
        rows,
        sample="historical_proxy_all",
        candidate="role_change_alloc",
        control="opportunity_alloc",
        stat="rebounds",
        draws=10,
    )
    assert role_step["delta_mae"] == pytest.approx(0.0, abs=1e-12)
    tail = tail_diagnostics(rows, sample="historical_proxy_all")
    assert tail["opportunity_alloc"]["rebounds"]["n"] == 5
    assert tail["opportunity_alloc"]["rebounds"]["frac_zero_actual"] >= 0.0
    assert tail["opportunity_alloc"]["assists"]["threshold_ge"] == 8


def test_team_category_means_are_per_basis_not_summed():
    # B1 fixture: conditional and unconditional accumulators stay separate,
    # each divided by its own slate-basis count (never summed over surfaces).
    sums: dict[str, dict[str, float]] = {}
    counts: Counter[str] = Counter()
    for basis, values, reps in (
        ("conditional", (0.6, 0.5, 0.02, 0.005), 2),
        ("unconditional", (3.0, 6.0, 0.9, 0.06), 3),
    ):
        for _ in range(reps):
            _accumulate_team_categories(sums, basis, TeamCategories(*values))  # type: ignore[arg-type]
            counts[basis] += 1
    means = _team_category_means(sums, counts)
    assert means["conditional"]["oreb_team"] == pytest.approx(0.6)
    assert means["conditional"]["tov_team"] == pytest.approx(0.02)
    assert means["unconditional"]["oreb_team"] == pytest.approx(3.0)
    assert means["unconditional"]["dreb_team"] == pytest.approx(6.0)
    assert means["unconditional"] != means["conditional"]


def test_flag_counter_counts_once_per_slate_basis():
    # NB1 fixture: distinct flags counted once per slate-basis, however many
    # player rows carry them; a second slate-basis counts its own occurrence.
    counter: Counter[str] = Counter()
    _count_slate_basis_flags(counter, {"a", "b", "b"})
    _count_slate_basis_flags(counter, {"a"})
    assert counter["a"] == 2
    assert counter["b"] == 1


def test_positive_window_matches_557_filter_then_window():
    # NB2 fixture: zero-minute appearances inside the span must not shrink
    # the window (#557: filter positive minutes, then last 10).
    prior = [hist_row(days_ago=d, minutes=(0.0 if d == 3 else 30.0)) for d in range(12, 0, -1)]
    window = _positive_window_from_prior(prior, games=10)
    assert len(window) == 10
    assert all(r.minutes > 0 for r in window)
    # oldest positive appearance (11 days ago) is included; the zero-minute
    # appearance 3 days ago is excluded without displacing anyone else.
    assert window[0].game_date == DAY0 - timedelta(days=11)
    assert DAY0 - timedelta(days=3) not in [r.game_date for r in window]


def test_team_category_tiny_negative_clipped_material_raises():
    flags: list[str] = []
    assert _clip_team_category(-1e-14, flags, "x") == 0.0
    assert flags == ["team_category:x_tiny_negative_clipped"]
    with pytest.raises(RuntimeError, match="materially negative"):
        _clip_team_category(-5.0, [], "x")


def _patch_light_build(monkeypatch: pytest.MonkeyPatch) -> None:
    """Stub the pinned-data build/scoring so accepted CLI paths write fast."""
    import bil.models.m12_rebound_assist as mra

    def fake_build(_data_root: Path) -> mra.BuildResult:
        return mra.BuildResult(
            conditional_rows=(),
            unconditional_rows=(),
            coverage={},
            digests={},
            budget_diagnostics={},
        )

    monkeypatch.setattr(mra, "build_allocations", fake_build)
    monkeypatch.setattr(mra, "score_sets", lambda *_a, **_k: {})


def test_cli_refuses_inside_repo_from_repo_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    repo_root = Path(__file__).resolve().parents[1]
    monkeypatch.chdir(repo_root)
    inside = repo_root / "m12-559-inside-repo-test.json"
    try:
        with pytest.raises(ValueError, match="outside the repository"):
            run_evidence(tmp_path, inside)
        assert not inside.exists()
    finally:
        inside.unlink(missing_ok=True)


def test_cli_refuses_repo_root_output_from_subdir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    repo_root = Path(__file__).resolve().parents[1]
    monkeypatch.chdir(repo_root / "docs")
    inside = repo_root / "m12-559-inside-repo-test.json"
    try:
        with pytest.raises(ValueError, match="outside the repository"):
            run_evidence(tmp_path, inside)
        assert not inside.exists()
    finally:
        inside.unlink(missing_ok=True)


def test_cli_accepts_tmp_output_from_tmp_cwd(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    _patch_light_build(monkeypatch)
    monkeypatch.chdir(tmp_path)
    out = tmp_path / "ev.json"
    run_evidence(tmp_path, out)
    assert out.exists()


def test_cli_accepts_tmp_output_from_repo_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    _patch_light_build(monkeypatch)
    repo_root = Path(__file__).resolve().parents[1]
    monkeypatch.chdir(repo_root)
    out = tmp_path / "ev.json"
    run_evidence(tmp_path, out)
    assert out.exists()


def test_slice_minutes_bands_and_trade():
    rows = [
        make_row(1, minutes_basis=30.0),
        make_row(2, minutes_basis=15.0, trade_first_game=True),
        make_row(3, minutes_basis=5.0),
    ]
    slices = slice_scores(rows, sample="historical_proxy_all")
    assert slices["minutes_band"]["regular_ge25"]["opportunity_alloc"]["rebounds"]["n"] == 1
    assert slices["minutes_band"]["rotation_10_to_25"]["opportunity_alloc"]["rebounds"]["n"] == 1
    assert slices["minutes_band"]["bench_lt10"]["opportunity_alloc"]["rebounds"]["n"] == 1
    assert slices["trade_first_game"]["trade_first_game"]["opportunity_alloc"]["assists"]["n"] == 1
    assert set(STAT_NAMES) == {"oreb", "dreb", "rebounds", "assists", "turnovers"}
    assert TeamCategories(1.0, 2.0, 3.0, 4.0).oreb_team == 1.0
