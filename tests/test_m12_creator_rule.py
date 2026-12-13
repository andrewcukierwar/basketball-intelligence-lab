"""Issue #609 count-based creator-rule fixtures (synthetic, FS-free)."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import pytest

from bil.models.m12_creator_rule import (
    ARMS,
    CreatorPlayerInput,
    CreatorRuleRow,
    CreatorSlateInput,
    allocate_creator_slate,
    creator_inputs_from_559_slate,
    paired_delta,
    recent_creation_profile,
    run_evidence,
    score_rows,
    select_count_creator,
    select_per_minute_creator,
)
from bil.models.m12_rebound_assist import (
    RebAstHistory,
    TeamOpportunityBudgets,
)
from bil.models.m12_rebound_assist import (
    SlateInput as RebSlateInput,
)
from bil.models.m12_rebound_assist import (
    SlatePlayerInput as RebSlatePlayerInput,
)
from bil.models.m12_rebound_assist import (
    allocate_slate as reb_allocate_slate,
)

DAY0 = date(2024, 1, 1)


def cplayer(pid: int, **overrides: object) -> CreatorPlayerInput:
    base: dict[str, object] = dict(
        player_id=pid,
        minutes=24.0,
        p_play_proxy=0.9,
        handler_rate_per_min=0.20,
        recent_ast_tov_per_game=4.8,
        opportunity_counts=(1.0, 4.0, 5.0, 2.0, 1.0),
        old_role_counts=(1.0, 4.0, 5.0, 2.0, 1.0),
        raw_ast_weight=2.0,
        raw_tov_weight=1.0,
        teammate_makes_cap=30.0,
    )
    base.update(overrides)
    return CreatorPlayerInput(**base)  # type: ignore[arg-type]


def cslate(players: tuple[CreatorPlayerInput, ...], **overrides: object) -> CreatorSlateInput:
    base: dict[str, object] = dict(
        game_id="0022400001",
        team_id="T1",
        basis="unconditional",
        game_date=DAY0,
        players=players,
    )
    base.update(overrides)
    return CreatorSlateInput(**base)  # type: ignore[arg-type]


def absent_creator_slate() -> CreatorSlateInput:
    # Creator pid10: highest load (0.60*12=7.2) but p=0.4 -> scenario-absent.
    creator = cplayer(
        10,
        minutes=12.0,
        p_play_proxy=0.4,
        handler_rate_per_min=0.60,
        recent_ast_tov_per_game=7.2,
        opportunity_counts=(0.5, 1.0, 1.5, 3.0, 1.5),
        old_role_counts=(0.5, 1.0, 1.5, 0.0, 0.0),
        raw_ast_weight=3.0,
        raw_tov_weight=1.5,
    )
    # Eligible recipients B(11)/C(12) with raw weights 2:1 (ast) and 1:0.5 (tov).
    recv_b = cplayer(
        11,
        minutes=30.0,
        handler_rate_per_min=0.20,
        opportunity_counts=(1.0, 4.0, 5.0, 2.0, 1.0),
        raw_ast_weight=2.0,
        raw_tov_weight=1.0,
    )
    recv_c = cplayer(
        12,
        minutes=20.0,
        handler_rate_per_min=0.15,
        opportunity_counts=(0.5, 2.0, 2.5, 1.0, 0.5),
        old_role_counts=(0.5, 2.0, 2.5, 1.0, 0.5),
        raw_ast_weight=1.0,
        raw_tov_weight=0.5,
    )
    # Non-creator scenario-absent pid13: variant must leave exactly untouched.
    absent_other = cplayer(
        13,
        minutes=10.0,
        p_play_proxy=0.2,
        handler_rate_per_min=0.10,
        opportunity_counts=(0.2, 0.8, 1.0, 0.8, 0.4),
        old_role_counts=(0.2, 0.8, 1.0, 0.0, 0.0),
        raw_ast_weight=0.8,
        raw_tov_weight=0.4,
    )
    zero = cplayer(
        14,
        minutes=0.0,
        p_play_proxy=0.0,
        handler_rate_per_min=0.90,
        recent_ast_tov_per_game=None,
        opportunity_counts=(0.0, 0.0, 0.0, 0.0, 0.0),
        old_role_counts=(0.0, 0.0, 0.0, 0.0, 0.0),
        raw_ast_weight=0.0,
        raw_tov_weight=0.0,
        teammate_makes_cap=0.0,
    )
    return cslate((creator, recv_b, recv_c, absent_other, zero))


def test_count_creator_selects_high_load_not_high_per_minute_fringe():
    # Fringe: highest per-minute rate (1.0/min) but 2 projected minutes -> load 2,
    # and a high recent per-game count (3.0 in 3-minute cameos).
    fringe = cplayer(
        3, minutes=2.0, p_play_proxy=0.2, handler_rate_per_min=1.0, recent_ast_tov_per_game=3.0
    )
    # Starter handler: lower rate, 30 projected minutes -> load 6.
    starter = cplayer(
        1, minutes=30.0, p_play_proxy=0.9, handler_rate_per_min=0.20, recent_ast_tov_per_game=6.0
    )
    bench = cplayer(2, minutes=15.0, handler_rate_per_min=0.30, recent_ast_tov_per_game=4.5)
    players = (fringe, starter, bench)
    assert select_per_minute_creator(players) == 0  # fringe wins the #559 rule
    assert select_count_creator(players) == 1  # starter wins the count-based rule
    assert players[1].creation_load == pytest.approx(6.0)
    assert players[0].creation_load == pytest.approx(2.0)
    # Zero-minute players never enter either selection pool.
    zero = cplayer(9, minutes=0.0, handler_rate_per_min=99.0, recent_ast_tov_per_game=99.0)
    assert select_count_creator((zero, starter)) == 1


def test_creation_load_tie_breaks_to_smallest_player_id():
    a = cplayer(7, minutes=20.0, handler_rate_per_min=0.30)
    b = cplayer(4, minutes=30.0, handler_rate_per_min=0.20)  # both load 6.0
    assert select_count_creator((a, b)) == 1  # player 4 wins the tie


def test_creator_absent_redistribution_conservation_and_others_untouched():
    alloc = allocate_creator_slate(absent_creator_slate())
    assert alloc.count_creator_id == 10
    assert alloc.count_creator_absent
    assert alloc.old_creator_id == 10
    by_id = {r.player_id: r for r in alloc.rows}
    # Creator zeroed on the new arm only; rebounds unchanged everywhere.
    new_creator = by_id[10].counts_by_arm["count_creator_alloc"]
    assert new_creator[3] == 0.0 and new_creator[4] == 0.0
    assert new_creator[:3] == by_id[10].counts_by_arm["opportunity_alloc"][:3]
    # Creator share (ast 3.0, tov 1.5) split 2:1 / 1:0.5 over recipients B/C.
    assert by_id[11].counts_by_arm["count_creator_alloc"][3] == pytest.approx(4.0)
    assert by_id[12].counts_by_arm["count_creator_alloc"][3] == pytest.approx(2.0)
    assert by_id[11].counts_by_arm["count_creator_alloc"][4] == pytest.approx(2.0)
    assert by_id[12].counts_by_arm["count_creator_alloc"][4] == pytest.approx(1.0)
    # Exact conservation of player sums (no cap binds here).
    for j in (3, 4):
        new_sum = sum(r.counts_by_arm["count_creator_alloc"][j] for r in alloc.rows)
        opp_sum = sum(r.counts_by_arm["opportunity_alloc"][j] for r in alloc.rows)
        assert new_sum == pytest.approx(opp_sum, abs=1e-9)
    # Non-creator scenario-absent player untouched; zero-minute player zero.
    assert (
        by_id[13].counts_by_arm["count_creator_alloc"]
        == by_id[13].counts_by_arm["opportunity_alloc"]
    )
    assert all(v == 0.0 for v in by_id[14].counts_by_arm["count_creator_alloc"])
    # Rebounds identical to opportunity arm for every player.
    for row in alloc.rows:
        assert (
            row.counts_by_arm["count_creator_alloc"][:3]
            == row.counts_by_arm["opportunity_alloc"][:3]
        )


def test_assist_cap_shortfall_goes_to_residual_not_over_cap():
    players = list(absent_creator_slate().players)
    # Cap recipient B at opp ast (2.0) + 0.5 headroom only.
    capped_b = cplayer(
        11,
        minutes=30.0,
        handler_rate_per_min=0.20,
        opportunity_counts=(1.0, 4.0, 5.0, 2.0, 1.0),
        raw_ast_weight=2.0,
        raw_tov_weight=1.0,
        teammate_makes_cap=2.5,
    )
    players[1] = capped_b
    # Cap recipient C likewise (opp 1.0 + 0.5 headroom) so total headroom (1.0)
    # is below the creator share (3.0) and a shortfall must go to the residual.
    players[2] = cplayer(
        12,
        minutes=20.0,
        handler_rate_per_min=0.15,
        opportunity_counts=(0.5, 2.0, 2.5, 1.0, 0.5),
        old_role_counts=(0.5, 2.0, 2.5, 1.0, 0.5),
        raw_ast_weight=1.0,
        raw_tov_weight=0.5,
        teammate_makes_cap=1.5,
    )
    alloc = allocate_creator_slate(cslate(tuple(players)))
    by_id = {r.player_id: r for r in alloc.rows}
    assert by_id[11].counts_by_arm["count_creator_alloc"][3] == pytest.approx(2.5)
    assert by_id[12].counts_by_arm["count_creator_alloc"][3] == pytest.approx(1.5)
    assert alloc.assist_unallocated_shortfall == pytest.approx(2.0)
    assert alloc.assist_unallocated_shortfall > 0
    assert "count_creator:assists_cap_shortfall_to_residual" in alloc.flags
    new_sum = sum(r.counts_by_arm["count_creator_alloc"][3] for r in alloc.rows)
    opp_sum = sum(r.counts_by_arm["opportunity_alloc"][3] for r in alloc.rows)
    assert new_sum + alloc.assist_unallocated_shortfall == pytest.approx(opp_sum, abs=1e-9)
    # Turnovers still conserve exactly (no cap).
    assert sum(r.counts_by_arm["count_creator_alloc"][4] for r in alloc.rows) == pytest.approx(
        sum(r.counts_by_arm["opportunity_alloc"][4] for r in alloc.rows), abs=1e-9
    )


def test_creator_present_is_exact_noop_vs_opportunity():
    # Load leader pid1 (0.60 x 30 = 18.0) is eligible; pid2 is absent.
    present = cslate(
        (
            cplayer(1, minutes=30.0, p_play_proxy=0.9, handler_rate_per_min=0.60),
            cplayer(2, minutes=20.0, p_play_proxy=0.2, handler_rate_per_min=0.30),
        )
    )
    alloc = allocate_creator_slate(present)
    assert alloc.count_creator_id == 1
    assert not alloc.count_creator_absent
    for row in alloc.rows:
        assert row.counts_by_arm["count_creator_alloc"] == row.counts_by_arm["opportunity_alloc"]
    assert not any("scenario_absent" in f for f in alloc.flags)


def test_future_mutation_invariance_profile_and_allocation():
    hist = [
        RebAstHistory(
            DAY0 - timedelta(days=d),
            7,
            "T1",
            30.0,
            None,
            None,
            None,
            5.0,
            2.0,
            None,
            None,
            None,
            None,
        )
        for d in (3, 2, 1)
    ]
    before = recent_creation_profile(hist, DAY0, league_rate=0.25)
    future = hist + [
        RebAstHistory(
            DAY0 + timedelta(days=30),
            7,
            "T1",
            30.0,
            None,
            None,
            None,
            99.0,
            99.0,
            None,
            None,
            None,
            None,
        ),
        RebAstHistory(DAY0, 7, "T1", 30.0, None, None, None, 50.0, 50.0, None, None, None, None),
    ]
    after = recent_creation_profile(future, DAY0, league_rate=0.25)
    assert after == before
    assert before.rate_per_min == pytest.approx(7.0 / 30.0)
    assert before.per_game == pytest.approx(7.0)
    # Load equivalence: per_game * projected / mean recent minutes per game.
    assert before.per_game * 20.0 / 30.0 == pytest.approx(before.rate_per_min * 20.0)

    first = allocate_creator_slate(absent_creator_slate())
    allocate_creator_slate(cslate((cplayer(99),), game_id="0022400009"))
    again = allocate_creator_slate(absent_creator_slate())
    assert [r.counts_by_arm for r in again.rows] == [r.counts_by_arm for r in first.rows]
    assert again.flags == first.flags


def _reb_player(pid: int, **overrides: object) -> RebSlatePlayerInput:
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
    return RebSlatePlayerInput(**base)  # type: ignore[arg-type]


def test_adapter_from_559_slate_old_arm_vs_new_arm_contrast():
    # #559 slate: fringe pid3 has the highest per-minute handler rate and is
    # scenario-absent; non-creator absent pid4 also exists. The #559 role arm
    # zeroes BOTH absent players (B2), the #609 arm zeroes only the creator
    # it selects -- here the count creator is pid2 (0.5/min x 24 = 12 load,
    # eligible), so the new arm is a no-op while the old arm still fires.
    budgets = TeamOpportunityBudgets(
        oreb_opp=40.0,
        dreb_opp=60.0,
        oreb_total=12.0,
        dreb_total=35.0,
        tov_total=14.0,
        fgm_total=40.0,
        assisted_share=0.6,
    )
    slate559 = RebSlateInput(
        game_id="0022400001",
        team_id="T1",
        opp_team_id="T2",
        season_start_year=2024,
        game_date=DAY0,
        origin_iso="2024-01-01T00:00:00-05:00",
        basis="unconditional",
        pace48=100.0,
        budgets=budgets,
        players=(
            _reb_player(1),
            _reb_player(2, handler_rate_per_min=0.50, ast_rate=0.50),
            _reb_player(3, minutes=2.0, p_play_proxy=0.2, handler_rate_per_min=1.0),
            _reb_player(4, p_play_proxy=0.1, handler_rate_per_min=0.10),
        ),
    )
    alloc559 = reb_allocate_slate(slate559)
    assert alloc559.creator_id == 3 and alloc559.creator_scenario_absent
    slate609 = creator_inputs_from_559_slate(slate559, alloc559)
    alloc = allocate_creator_slate(slate609)
    # Old per-minute creator replicates #559 exactly through the adapter.
    assert alloc.old_creator_id == 3 and alloc.old_creator_absent
    # Count creator: pid2 load 12.0 highest, eligible -> present -> no-op.
    assert alloc.count_creator_id == 2 and not alloc.count_creator_absent
    by_id = {r.player_id: r for r in alloc.rows}
    for pid in (1, 2, 3, 4):
        assert (
            by_id[pid].counts_by_arm["count_creator_alloc"]
            == by_id[pid].counts_by_arm["opportunity_alloc"]
        )
    # ...while the imported #559 role arm zeroes both absent players (B2).
    assert by_id[3].counts_by_arm["role_change_alloc"][3] == 0.0
    assert by_id[4].counts_by_arm["role_change_alloc"][3] == 0.0
    assert set(alloc.rows[0].counts_by_arm) == set(ARMS)


def test_invalid_inputs_fail_closed_and_profile_fallback():
    with pytest.raises(ValueError, match="duplicate player"):
        cslate((cplayer(1), cplayer(1)))
    with pytest.raises(ValueError, match="nonnegative"):
        cplayer(1, raw_ast_weight=-1.0)
    empty = recent_creation_profile([], DAY0, league_rate=0.25)
    assert empty.rate_per_min == pytest.approx(0.25)
    assert empty.league_fallback and empty.per_game is None


def _make_609_row(pid: int, *, creator_present: bool = True, **overrides: object) -> CreatorRuleRow:
    if creator_present:
        slate = cslate(
            (
                cplayer(pid, minutes=30.0, handler_rate_per_min=0.60),
                cplayer(pid + 100, minutes=20.0, handler_rate_per_min=0.20),
            )
        )
    else:
        slate = absent_creator_slate()
    alloc = allocate_creator_slate(slate)
    mine = next(r for r in alloc.rows if r.player_id == pid)
    from bil.models.m12_rebound_assist import TeamCategories

    team = TeamCategories(3.0, 6.0, 0.9, 0.1)
    base: dict[str, object] = dict(
        game_id=slate.game_id,
        season_start_year=2024,
        game_date=DAY0,
        origin_iso="2024-01-01T00:00:00-05:00",
        team_id="T1",
        opp_team_id="T2",
        player_id=pid,
        eligibility_basis="historical_proxy_recent_team",
        basis="unconditional",
        minutes_basis=30.0 if creator_present else 30.0,
        conditional_minutes=30.0,
        expected_minutes=30.0,
        p_play_proxy=0.9,
        pace48=100.0,
        counts_by_arm=dict(mine.counts_by_arm),
        team_by_arm={arm: team for arm in ARMS},
        actuals=(2.0, 5.0, 7.0, 4.0, 2.0),
        actual_minutes=30.0,
        appeared=True,
        participated=True,
        actual_basis="appeared",
        count_creator_id=alloc.count_creator_id,
        count_creator_absent=alloc.count_creator_absent,
    )
    base.update(overrides)
    return CreatorRuleRow(**base)  # type: ignore[arg-type]


def test_scorer_paired_present_slice_zero_and_rebounds_identity():
    rows = [
        _make_609_row(300 + i, game_id=f"002240001{i}", game_date=DAY0 + timedelta(days=7 * i))
        for i in range(3)
    ]
    scores = score_rows(rows, sample="historical_proxy_all")
    assert scores["count_creator_alloc"]["assists"]["n"] == 3
    present = paired_delta(
        rows,
        sample="historical_proxy_all",
        candidate="count_creator_alloc",
        control="opportunity_alloc",
        stat="assists",
        draws=10,
    )
    assert present["delta_mae"] == pytest.approx(0.0, abs=1e-12)
    reb = paired_delta(
        rows,
        sample="historical_proxy_all",
        candidate="count_creator_alloc",
        control="opportunity_alloc",
        stat="rebounds",
        draws=10,
    )
    assert reb["delta_mae"] == pytest.approx(0.0, abs=1e-12)


def _patch_light_build(monkeypatch: pytest.MonkeyPatch) -> None:
    """Stub the pinned-data build/scoring so accepted CLI paths write fast."""
    import bil.models.m12_creator_rule as mcr

    def fake_build(_data_root: Path) -> mcr.BuildResult:
        return mcr.BuildResult(
            conditional_rows=(),
            unconditional_rows=(),
            coverage={},
            digests={},
            creator_population={},
        )

    monkeypatch.setattr(mcr, "build_creator_rows", fake_build)
    monkeypatch.setattr(mcr, "score_sets", lambda *_a, **_k: {})


def test_cli_refuses_inside_repo_and_overwrite(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    repo_root = Path(__file__).resolve().parents[1]
    monkeypatch.chdir(repo_root)
    inside = repo_root / "m12-609-inside-repo-test.json"
    try:
        with pytest.raises(ValueError, match="outside the repository"):
            run_evidence(tmp_path, inside)
        assert not inside.exists()
    finally:
        inside.unlink(missing_ok=True)
    _patch_light_build(monkeypatch)
    out = tmp_path / "ev.json"
    run_evidence(tmp_path, out)
    assert out.exists()
    with pytest.raises(FileExistsError, match="refusing to overwrite"):
        run_evidence(tmp_path, out)


def test_cli_accepts_tmp_output_from_tmp_cwd(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    _patch_light_build(monkeypatch)
    monkeypatch.chdir(tmp_path)
    out = tmp_path / "ev.json"
    run_evidence(tmp_path, out)
    assert out.exists()
