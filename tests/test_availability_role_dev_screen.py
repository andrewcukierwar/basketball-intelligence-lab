"""#543 §5 dev-screen pure-helper tests (no private data required)."""

from datetime import date, timedelta

import pytest

from bil.models.availability_role_dev_screen import (
    CATEGORY_ACTIVE,
    CATEGORY_NO_POSITIVE_B,
    CATEGORY_THIN_SUPPORT,
    CATEGORY_UNDEFINED_SHARE,
    CATEGORY_ZERO_ELIGIBLE,
    BoxGame,
    BoxIndex002,
    BoxWindow,
    CohortGame,
    HistoryWindow,
    _DatedContribs,
    evaluate_transition,
    snapshot_history,
    time_remaining_bin,
    vacancy_bin,
    window_contributions,
)
from bil.models.availability_role_minutes import StintRecord


def test_bins_at_edges():
    assert vacancy_bin(14.9) == "[0,15)"
    assert vacancy_bin(15.0) == "[15,25)"
    assert vacancy_bin(24.9) == "[15,25)"
    assert vacancy_bin(25.0) == "[25,inf)"
    assert time_remaining_bin(5, 2_880_000) == "[0,12)"  # OT goes to the <12 bin
    assert time_remaining_bin(4, 36 * 60_000) == "[12,24)"  # exactly 12 remaining
    assert time_remaining_bin(4, 24 * 60_000) == "[24,48]"  # exactly 24 remaining
    assert time_remaining_bin(1, 0) == "[24,48]"
    assert time_remaining_bin(1, 44 * 60_000) == "[0,12)"


def test_evaluate_active_recomputes_entirely_on_e():
    baseline = {1: 30.0, 2: 20.0, 3: 20.0, 4: 20.0, 5: 20.0, 6: 20.0, 7: 110.0}
    # x=1 sent 10 to 6, 10 to 7, and 100 outside E (player 99): N=120 but the
    # shares renormalize only over E={6,7}.
    history = snapshot_history([(1, 6, 10.0), (1, 7, 10.0), (1, 99, 100.0)], {1: 30.0})
    score = evaluate_transition(
        out_players=(1,),
        in_players=(6,),
        pre_lineup=(1, 2, 3, 4, 5),
        baseline=baseline,
        history=history,
        period=1,
        start_elapsed_ms=1_800_000,
    )
    assert score.category == CATEGORY_ACTIVE
    # u = W + 10q with q=(.5,.5) on E -> s=(.5,.5); target is 1 on 6.
    assert score.candidate_mae == pytest.approx(0.5)
    assert score.proportional_mae is not None and score.proportional_mae > 0
    assert score.vacancy_mean == pytest.approx(30.0)
    assert score.time_bin == "[12,24)"


def test_evaluate_funnel_categories():
    baseline = {1: 30.0, 2: 20.0, 3: 20.0, 4: 20.0, 5: 20.0, 6: 20.0, 7: 110.0}
    history = snapshot_history([(1, 6, 30.0)], {1: 30.0})
    common = dict(pre_lineup=(1, 2, 3, 4, 5), period=1, start_elapsed_ms=0)
    # Entrant 8 has no positive baseline: not in E -> zero eligible target.
    score = evaluate_transition(
        out_players=(1,), in_players=(8,), baseline=baseline, history=history, **common
    )
    assert score.category == CATEGORY_ZERO_ELIGIBLE
    # Leaver without positive b (all x require positive b), entrant in E.
    score = evaluate_transition(
        out_players=(9,), in_players=(6,), baseline=baseline, history=history, **common
    )
    assert score.category == CATEGORY_NO_POSITIVE_B
    # Thin support for a positive-b leaver.
    thin = snapshot_history([(1, 6, 5.0)], {1: 30.0})
    score = evaluate_transition(
        out_players=(1,), in_players=(6,), baseline=baseline, history=thin, **common
    )
    assert score.category == CATEGORY_THIN_SUPPORT
    # Support exists but every receiver lies outside E: share undefined on E.
    outside = snapshot_history([(1, 99, 25.0)], {1: 30.0})
    score = evaluate_transition(
        out_players=(1,), in_players=(6,), baseline=baseline, history=outside, **common
    )
    assert score.category == CATEGORY_UNDEFINED_SHARE


def _game(game_id, day, observed, home_before, home_after):
    stints = (
        StintRecord(game_id, 1, 1, 1, 0, home_before, (21, 22, 23, 24, 25)),
        StintRecord(game_id, 1, 2, 1, 600_000, home_after, (21, 22, 23, 24, 25)),
    )
    return CohortGame(game_id, day, 2024, "H", "A", observed, stints)


def test_window_clock_and_future_leakage_invariance():
    base = (1, 2, 3, 4, 5)
    after = (1, 2, 3, 4, 6)
    old = _game("0020000001", date(2023, 10, 20), date(2023, 10, 20), base, after)
    recent = _game("0020000002", date(2024, 10, 20), date(2024, 10, 20), base, after)
    future = _game("0020000003", date(2024, 12, 1), date(2024, 12, 1), base, after)
    unobserved = _game("0020000004", date(2024, 10, 25), date(2024, 11, 5), base, after)
    dev_date = date(2024, 11, 1)
    before = window_contributions([old, recent], team="H", dev_date=dev_date)
    # >=365d old contributions expire; future/unobserved games cannot leak in.
    after_append = window_contributions(
        [old, recent, future, unobserved], team="H", dev_date=dev_date
    )
    assert before == after_append == [(5, 6, 1.0)]
    # Sliding window agrees with the pure window on the same games.
    dated = []
    for game in (old, recent, future, unobserved):
        dated.append(_DatedContribs(game.game_date, game.observed_date, ((5, 6, 1.0),)))
    window = HistoryWindow(dated)
    assert window.snapshot(dev_date) == {(5, 6): 1.0}


def test_dev_baseline_proxy_prev_season_and_traded_omission():
    def box(day, game_id, minutes, season=2024):
        return BoxGame(game_id, day, season, "H", minutes)

    games = []
    start = date(2024, 10, 22)
    for i in range(10):
        games.append(box(start + timedelta(days=i), f"0022400{i:03d}", {1: 20.0, 2: 20.0}))
    box_index = BoxIndex002.build(
        [
            *games,
            # Player 2's latest positive appearance is for another team.
            BoxGame("0022400999", start + timedelta(days=11), 2024, "A", {2: 10.0}),
            # Previous-season-only games for the season-start fallback.
            BoxGame("0022300001", date(2024, 4, 10), 2023, "H", {3: 30.0}),
        ]
    )
    day = start + timedelta(days=12)
    current = box_index.dev_baseline(season_start=2024, team="H", day=day)
    assert set(current) == {1}  # player 2 omitted: most recent appearance elsewhere
    assert current[1] == pytest.approx(240.0)
    fallback = box_index.dev_baseline(season_start=2024, team="NEVER", day=day)
    assert fallback == {}
    prev = box_index.dev_baseline(season_start=2024, team="H", day=date(2024, 10, 22))
    # At the opener no current-season games exist yet: prev-season last-10 (one
    # game here) supplies player 3, rescaled to 240.
    assert prev == {3: pytest.approx(240.0)}


def test_box_window_matches_historical_bbar():
    games = [
        BoxGame("0022400001", date(2024, 10, 22), 2024, "H", {1: 40.0, 2: 10.0}),
        BoxGame("0022400002", date(2024, 10, 24), 2024, "H", {1: 20.0}),
        BoxGame("0022500001", date(2025, 10, 22), 2025, "H", {1: 5.0}),
    ]
    index = BoxIndex002.build(games)
    window = BoxWindow(games)
    for day in (date(2024, 10, 25), date(2025, 10, 23)):
        expected = index.historical_bbar(team="H", day=day)
        got = window.snapshot(day)
        assert got.keys() == expected.keys()
        for player, value in expected.items():
            assert got[player] == pytest.approx(value)
