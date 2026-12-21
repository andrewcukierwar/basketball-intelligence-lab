"""Synthetic prospective clocks and common-player scoring for #735."""

from dataclasses import replace
from datetime import date, datetime, timedelta, timezone

import numpy as np
import pytest

from bil.data.sub13_reports import Report, _Block
from bil.evaluation import sub13_role as role
from bil.evaluation.sub13_role_screen import game_mae, gates, mean_interval, pool_coverage, verdict
from bil.evaluation.sub13_rotation import Game
from bil.evaluation.sub13_workload import workloads
from bil.models.team_outcomes import BoxIndex

MONDAY = date(2021, 11, 1)
CLOCK = datetime(2021, 11, 1, 20, tzinfo=timezone.utc)


def fixture(days=(0, 5, 6, 7, 8, 14)):
    games = []
    reports = {}
    index = BoxIndex()
    for j in [*range(-10, 0), *days]:
        i = 22100100 + j
        day = MONDAY + timedelta(days=j)
        key = f"{i:010d}"
        if j >= 0:
            games.append(Game(i, key, 2021, day, "H", "A", False, 5.0, 1.0, 1.0, 100))
        for name, first in (("H", 1), ("A", 101)):
            index.team_games.setdefault((2021, name), []).append((day, key))
            box = {p: 30.0 for p in range(first, first + 9)}
            if name == "H" and j in (-1, -2):
                del box[1]
            index.minutes[key, name] = box
            for p in box:
                index.player_days.setdefault(p, []).append(day)
                index.player_teams.setdefault(p, []).append(name)
        origin = CLOCK + timedelta(days=j)
        status = (
            ((1, "out"),) if j < 0 else ((2, "out"), (3, "out"), (4, "questionable"), (99, "out"))
        )
        reports[i] = Report(
            day, origin, origin, ("A", "H"), (_Block("missing_team"), _Block("reported", status))
        )
    return games, index, reports


def test_feature_history_distinguishes_prior_out_from_unlisted():
    games, index, reports = fixture()
    g = games[0]
    panel = workloads(games, index, reports)
    home = panel[g.game_id][0]
    t = role.features(g, "H", home, index, reports)
    assert t.players == (1, 4, 5, 6, 7, 8, 9)
    returning = t.inputs[0]
    assert returning.last == 0 and returning.trailing == 2
    assert returning.last_positive == pytest.approx(240 / 9)
    assert returning.participation3 == pytest.approx(1 / 3)
    assert returning.participation10 == 0.8
    assert returning.previous_report and returning.previous_out and returning.days == 3
    assert returning.reported_out == returning.reports == 10
    assert not returning.listed and returning.weight == 1
    assert t.inputs[1].weight == 0.5 and t.inputs[1].listed
    assert returning.remaining == 7 and returning.outs == 2
    # A report cannot pull a tenth player into the pregame roster.
    assert 99 not in home.minutes["pure39"]
    changed = dict(reports)
    del changed[g.game_id - 1]
    no_report = role.features(g, "H", home, index, changed).inputs[0]
    assert no_report.reports == 9 and not no_report.previous_out and not no_report.previous_report
    changed[g.game_id - 1] = replace(reports[g.game_id - 1], origin=CLOCK)
    with pytest.raises(ValueError, match="clock"):
        role.features(g, "H", home, index, changed)
    late = replace(reports[g.game_id], published=CLOCK + timedelta(seconds=1))
    with pytest.raises(ValueError, match="cutoff"):
        role.features(g, "H", home, index, {**reports, g.game_id: late})


def test_cap_thin_rotation_and_original_immutability():
    games, index, reports = fixture()
    g = games[0]
    side = workloads(games, index, reports)[g.game_id][0]
    t = role.features(g, "H", side, index, reports)
    original = dict(side.minutes["return"])
    delta = np.array([150, -60, 2, 3, 4, 5, 6], dtype=float)
    revised = role.reconcile(t, delta)
    assert revised is not None
    pred = revised.minutes["return"]
    assert pred[1] == 48 and min(pred.values()) > 0 and sum(pred.values()) == pytest.approx(240)
    assert not {2, 3, 4, 99}.intersection(pred)
    assert revised.lost == side.lost and side.minutes["return"] == original
    assert role.reconcile(t, np.full(len(delta), -100.0)) is None
    with pytest.raises(ValueError):
        role.reconcile(t, np.full(len(delta), float("nan")))


def test_checkpoint_labels_are_read_only_after_maturity(monkeypatch):
    games, index, reports = fixture()
    panel = workloads(games, index, reports)
    # Leave the unsupported side untouched even if every player on the
    # supported side is eligible for a model correction.
    calls = []

    class Spy:
        def __init__(self, **kwargs):
            assert not kwargs["early_stopping"] and kwargs["random_state"] == 535

        def fit(self, x, y):
            calls.append((x.shape, y.copy()))

        def predict(self, x):
            return np.arange(len(x), dtype=float) % 7

    monkeypatch.setattr(role, "HistGradientBoostingRegressor", Spy)
    monkeypatch.setattr(role, "MIN_ROWS", 1)
    forecast, counts = role.learn(games, index, reports, panel)
    # At the second Monday (D+7), only games D and D+5 have matured.
    assert [s[0][0] for s in calls] == [14, 35]
    assert (
        counts["2021"]
        == counts["pooled"]
        == {"warmup": 3, "predicted": 3, "unsupported": 6, "fits": 2}
    )
    assert all(forecast[g.game_id][1] == panel[g.game_id][1] for g in games)
    assert all(forecast[g.game_id] == panel[g.game_id] for g in games[:3])
    assert forecast[games[3].game_id] != panel[games[3].game_id]
    for g in games:
        assert 2 not in forecast[g.game_id][0].minutes["return"]
    # Change D+6 labels only. Keep precomputed forecasts fixed to check
    # which training labels the second and third fits see.
    index.minutes[games[2].game_id_str, "H"][1] = 130
    role.learn(games, index, reports, panel)
    np.testing.assert_array_equal(calls[0][1], calls[2][1])
    assert not np.array_equal(calls[1][1], calls[3][1])


def test_actual_fit_invariant_to_current_and_future_lines(monkeypatch):
    games, index, reports = fixture(tuple(range(35)))
    monkeypatch.setattr(role, "MIN_ROWS", 100)
    first = workloads(games, index, reports)
    before, counts = role.learn(games, index, reports, first)
    assert counts["pooled"]["fits"] > 0
    for g in games[26:]:
        index.minutes[g.game_id_str, "H"][1] = 0.5
    reports.pop(games[-1].game_id)
    later = workloads(games, index, reports)
    after, _ = role.learn(games, index, reports, later)
    assert all(before[g.game_id] == after[g.game_id] for g in games[:27])
    assert after[games[-1].game_id] == later[games[-1].game_id]
    assert any(before[g.game_id] != after[g.game_id] for g in games[27:])
    with pytest.raises(ValueError, match="ordered"):
        role.learn(games[::-1], index, reports, later)
    with pytest.raises(ValueError, match="complete"):
        role.learn(games, index, reports, {})


def test_common_union_and_unequal_week_sizes():
    games, index, reports = fixture((0, 1, 7))
    panel = workloads(games, index, reports)
    g = games[0]
    before = game_mae(g, panel, index)
    index.minutes[g.game_id_str, "H"][1111] = 90
    assert game_mae(g, panel, index) != before
    coverage = pool_coverage(games, panel, index)
    assert coverage["participant_games_outside_pool"] == coverage["team_games_missing_players"] == 1
    assert coverage["actual_minutes_outside_pool"] == pytest.approx(60)
    assert coverage["confirmed_out_player_games_supported"] == 6
    assert coverage["confirmed_out_pure39_minutes_supported"] == pytest.approx(
        sum(panel[row.game_id][0].lost for row in games)
    )
    delta = {g.game_id: x for g, x in zip(games, (-3.0, -3.0, 0.0), strict=True)}
    interval = mean_interval(games, delta)
    assert interval["delta_mae"] == -2 and interval["ci95"] == [-3, 0]
    with pytest.raises(ValueError):
        mean_interval(games[:2], delta)


def test_workload_success_cannot_rescue_failed_margin_or_vice_versa():
    minutes = {
        "arms": {
            "return": {"mae": 5.2, "rmse": 7.0, "participant_share": 0.92},
            "learned": {"mae": 5.0, "rmse": 6.9, "participant_share": 0.93},
        }
    }
    scores = {
        "rotation": {"margin_rmse": 13.18, "win_log_loss": 0.61},
        "learned": {
            "margin_rmse": 13.12,
            "win_log_loss": 0.611,
            "bias_pred_minus_actual": 0.7,
            "win_bias": 0.02,
        },
    }
    table = {k: minutes for k in ("2021", "2022", "pooled", "heavy", "unsupported")}
    model = {k: scores for k in ("2021", "2022", "pooled")}
    assert verdict(gates(table, model, -0.1)) == "consider_fresh_evaluation"
    assert verdict(gates(table, model, 0)) == "stop"
    for key, value in (
        ("margin_rmse", 13.14),
        ("win_log_loss", 0.612),
        ("win_bias", -0.03),
        ("bias_pred_minus_actual", 1.01),
    ):
        pooled = {**scores, "learned": {**scores["learned"], key: value}}
        assert verdict(gates(table, {**model, "pooled": pooled}, -0.01)) == "workload_only"
    for key, value in (("mae", 5.12), ("participant_share", 0.92), ("rmse", 7.0)):
        change = {**minutes["arms"]["learned"], key: value}
        table2 = {**table, "pooled": {"arms": {**minutes["arms"], "learned": change}}}
        assert verdict(gates(table2, model, -0.1)) == "stop"
    with pytest.raises(ValueError):
        gates(table, {**model, "silver": scores}, -0.1)
