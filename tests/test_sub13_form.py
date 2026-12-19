"""The #734 model may only use shooting lines after the labels mature."""

from dataclasses import replace
from datetime import date, timedelta

import numpy as np
import pytest

from bil.evaluation.sub13_baseline import Forecast
from bil.evaluation.sub13_form import conversion, corrections, form, surprise
from bil.evaluation.sub13_form_screen import gates, paired
from bil.evaluation.sub13_rotation import Game
from bil.features.box import Appearance


def game(i, day, season=2021, margin=3.0):
    d = date(season, 11, 1) + timedelta(days=day)
    return Game(i, str(i), season, d, "H", "A", False, float(margin), 1.0, 0.0, 100.0)


def shots(g, home=True, pid=None):
    return Appearance.from_record(
        {
            "game_id": f"{g.game_id:010d}",
            "game_date": g.day,
            "player_id": pid or ("1" if home else "2"),
            "team_id": g.home_team if home else g.away_team,
            "opp_team_id": g.away_team if home else g.home_team,
            "season_type": "regular",
            "min": 10,
            "pts": 3 if home else 0,
            "fg3a": 1,
            "fg3m": int(home),
            "ftm": 0,
            "fta": 0,
        }
    )


def test_conversion_uses_player_priors_and_only_strictly_matured_lines():
    games = [game(22100001 + i, i) for i in range(3)]
    boxes = [shots(g, h) for g in games for h in (False, True)]
    result = conversion(games, {2021: boxes})
    # Both have the same probability until the first box has matured.
    assert list(result.values()) == pytest.approx([3.0, 3.0, 3 * (1 - 1 / 301)])
    assert conversion(games, {2021: boxes[::-1]}) == result
    assert surprise((0, 0, 1, 2), (0, 0, 0, 0)) == pytest.approx(1 - 2 * 0.76)
    # A new shooter has no prior opportunity history, even on the same team.
    changed = [*boxes[:-1], replace(boxes[-1], player_id="9")]
    assert conversion(games, {2021: changed})[games[-1].game_id] > result[games[-1].game_id]


def test_carry_shooting_history_for_one_prior_season_only():
    games = [game(22100001, 0, 2019), game(22100002, 0, 2020), game(22100003, 0, 2022)]
    logs = {g.season: [shots(g), shots(g, False)] for g in games}
    assert list(conversion(games, logs).values()) == pytest.approx([3, 3 * (1 - 1 / 301), 3])
    with pytest.raises(ValueError, match="chronological"):
        conversion(games[::-1], logs)
    with pytest.raises(ValueError, match="development"):
        conversion([game(1, 0, 2023)], {})


def test_inconsistent_boxes_fail_the_screen():
    g = game(22100001, 0)
    h, a = shots(g), shots(g, False)
    for bad in (
        [h],
        [h, a, a],
        [replace(h, ftm=None), a],
        [replace(h, pts=5), a],
        [replace(h, team_id="X"), a],
        [replace(h, game_date=g.day + timedelta(days=1)), a],
    ):
        with pytest.raises(ValueError):
            conversion([g], {2021: bad})


def test_weighted_team_solve_has_right_sign_and_no_unmatured_inputs():
    games = [game(1, 0), game(2, 1), game(3, 2), replace(game(4, 2), home_team="A", away_team="H")]
    baseline = {g.game_id: Forecast(0, 0.5) for g in games}
    noise = {g.game_id: 3.0 for g in games}
    actual = form(games, baseline, noise)
    # Ridge with one difference row x, x'x = 2. Only game 1 has matured.
    w = 2 ** (-1 / 45)
    expected = 6 * w / (15 + 2 * w)
    np.testing.assert_allclose(actual[:, 0], [0, 0, expected, -expected])
    np.testing.assert_array_equal(actual[:, 1], 0)
    changed = [games[0], *(replace(g, margin=-30.0) for g in games[1:])]
    np.testing.assert_array_equal(form(changed, baseline, {**noise, 2: 1, 4: 2}), actual)
    with pytest.raises(ValueError, match="conversion"):
        form(games, baseline, {})
    with pytest.raises(ValueError, match="chronological"):
        form(games[::-1], baseline, noise)


def test_history_expires_and_a_new_team_is_zero():
    games = [game(1, 0), replace(game(2, 181), away_team="B"), game(3, 182)]
    baseline = {g.game_id: Forecast(0, 0.5) for g in games}
    x = form(games, baseline, {1: 0, 2: 0, 3: 0})
    assert x[1, 0] == pytest.approx(3 / 16 / (15 + 2 / 16))
    assert x[2, 0] == x[2, 1] == 0


def test_corrections_isolate_columns_and_freeze_within_week():
    games = [game(i, i) for i in range(50)]
    baseline = {g.game_id: Forecast(0, 0.5) for g in games}
    x = np.column_stack([np.ones(len(games)), np.zeros(len(games))])
    result = corrections(games, baseline, x)
    assert result["raw"][30].margin == 0
    assert result["adjusted"][35].margin == 0
    assert result["raw"][35].margin == pytest.approx((34 * 3) / (196 + 34))
    assert result["raw"][35].probability > 0.5
    # Day 34 has not matured on checkpoint day 35. The week through 41 is frozen.
    games[34] = replace(games[34], margin=-40)
    mutated = corrections(games, baseline, x)
    assert result["raw"][41] == mutated["raw"][41]
    assert result["raw"][42] != mutated["raw"][42]
    assert result["adjusted"] == mutated["adjusted"]
    with pytest.raises(ValueError, match="form"):
        corrections(games, baseline, x[:, 0])
    with pytest.raises(ValueError, match="development"):
        corrections([game(1, 0, 2023)], {1: baseline[1]}, np.ones((1, 2)))


def test_probabilities_only_use_previous_seasons_even_for_matured_outcomes():
    # Force the incremental signal to zero. Only a calibration leak could
    # make the new season's win fraction affect that season's forecasts.
    games = [game(i, i // 2, 2020, 3 if i % 10 in (0, 2, 4, 1, 3) else -3) for i in range(200)]
    games.extend(game(i, i - 200, 2021, 3) for i in range(200, 250))
    fc = {g.game_id: Forecast(-4.0 if g.game_id % 2 else 4.0, 0.5) for g in games}
    blank = np.zeros((len(games), 2))
    before = corrections(games, fc, blank)
    games[200:] = [replace(g, margin=-10) for g in games[200:]]
    after = corrections(games, fc, blank)
    assert before == after
    for a in before.values():
        assert a[248].probability == pytest.approx(0.6)
        assert a[249].probability == pytest.approx(0.4)


def test_paired_direction_and_selection_cannot_rescue_an_arm():
    games = [game(i, 7 * i) for i in range(4)]
    forecasts = {
        k: {g.game_id: Forecast(p, 0.5) for g in games}
        for k, p in (("rotation", 0.0), ("raw", 0.5), ("adjusted", 1.0))
    }
    stats = paired(games, forecasts)
    assert stats["adjusted_minus_raw"]["ci95"] == [-0.5, -0.5]
    assert stats["adjusted_minus_rotation"]["delta_rmse"] == -1
    adjusted = {
        "margin_rmse": 13.0,
        "win_log_loss": 0.6,
        "bias_pred_minus_actual": 0.0,
        "win_bias": 0.0,
    }
    pooled = {
        "adjusted": adjusted,
        "raw": {"margin_rmse": 13.02},
        "rotation": {"margin_rmse": 13.06, "win_log_loss": 0.6},
    }
    scores = {"pooled": pooled, "2021": pooled, "2022": pooled}
    assert all(gates(scores).values())
    for key, value in (
        ("margin_rmse", 13.011),
        ("win_bias", 0.03),
        ("win_log_loss", 0.602),
        ("bias_pred_minus_actual", -1.1),
    ):
        changed = {**pooled, "adjusted": {**adjusted, key: value}}
        assert not all(gates({**scores, "pooled": changed}).values())
    tied = {**pooled, "rotation": adjusted}
    assert not gates({**scores, "2022": tied})["both_seasons"]
    assert not gates({**scores, "pooled": {**pooled, "raw": adjusted}})["beat_raw"]
    with pytest.raises(ValueError):
        gates({**scores, "silver": pooled})
