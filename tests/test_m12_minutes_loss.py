from dataclasses import replace
from datetime import date, datetime, timedelta

import numpy as np
import pytest

from bil.evaluation.m12_minutes_loss import PairedGame, TeamPair, paired_minutes, team_losses

MON = date(2026, 11, 30)
P = {i: 30 for i in range(1, 9)}
R = {**P, 1: 20, 2: 40}
A = {i: 24 for i in range(11, 21)}
HOME = TeamPair("h", R, P, R)
AWAY = TeamPair("a", A, A, A)


def test_union_and_ot_include_omitted_and_dnp_exclude_shared_zero():
    # 265 = 53 x 5. Player 9 was omitted, 8 did not play and 10 only appears in role.
    actual = {**{i: 265 / 8 for i in range(1, 8)}, 9: 265 / 8, 8: 0, 11: 0}
    candidate = {**P, 8: 0, 10: 30, 11: 0}
    a, b = team_losses(TeamPair("h", actual, P, candidate))
    assert a == b
    assert a.players == 10
    assert a.mae == pytest.approx(6)
    assert a.mse == pytest.approx(180)
    assert a.minutes_on_participants == 210
    assert a.projected_nonparticipants == 1


def test_equal_team_then_game_including_fallback_and_uncapped_proportional():
    # 8 home and 10 away players. Team-weighted MAE is 1.25, row pooling gives 20/18.
    first = PairedGame("g1", MON, HOME, AWAY)
    fallback = {1: 60, **{i: 30 for i in range(2, 8)}}
    second = PairedGame("g2", MON, TeamPair("h", P, fallback, fallback), AWAY)
    score = paired_minutes([first, second])
    assert score.proportional.mae == pytest.approx((20 / 8 + 60 / 8) / 4)
    assert score.role.mae == pytest.approx((60 / 8) / 4)
    assert score.proportional.rmse == pytest.approx(((200 / 8 + 1800 / 8) / 4) ** 0.5)
    assert score.role.participant_fraction == 1
    assert score.delta_mae == -0.625
    assert score.week_interval == (-0.625, -0.625)
    assert score.game_interval == (-1.25, 0)


def test_unequal_weeks_and_game_clusters_match_direct_paired_resampling():
    games = []
    deltas = []
    for i in range(8):
        day = MON + timedelta(days=7 * i)
        for j in range(1 + i):
            x = {**P, 1: 30 - i, 2: 30 + i}
            games.append(
                PairedGame(
                    f"{i}-{j}",
                    day + timedelta(days=6 if j % 2 else 0),
                    replace(HOME, actual=x, role=x),
                    AWAY,
                )
            )
            deltas.append(-i / 8)
    score = paired_minutes(games)
    assert paired_minutes(games[::-1]) == score
    assert score.weeks == 8 and score.games == 36
    assert score.delta_mae == pytest.approx(np.mean(deltas))
    assert score.delta_mae != pytest.approx(np.mean([-i / 8 for i in range(8)]))
    draws = np.random.default_rng(170).choice(8, size=(10_000, 8))
    # Reference explicitly duplicates every sampled game once per week copy.
    samples = [np.mean([-i / 8 for i in draw for _ in range(i + 1)]) for draw in draws]
    assert score.week_interval == pytest.approx(np.quantile(samples, [0.025, 0.975]))
    game_samples = np.random.default_rng(170).choice(deltas, size=(10_000, 36)).mean(axis=1)
    assert score.game_interval == pytest.approx(np.quantile(game_samples, [0.025, 0.975]))


@pytest.mark.parametrize(
    "patch",
    [
        {"actual": {}},
        {"actual": {1: float("nan")}},
        {"role": {}},
        {"role": {1: 241, 2: -1}},
        {"proportional": {1: 239}},
        {"actual": {True: 240}},
    ],
)
def test_undefined_scores_raise(patch):
    with pytest.raises(ValueError):
        team_losses(replace(HOME, **patch))


def test_unpaired_and_duplicate_games_rejected():
    game = PairedGame("g", MON, HOME, AWAY)
    for seq in (
        [],
        [game, game],
        [replace(game, away=HOME)],
        [replace(game, eastern_date=datetime(2026, 11, 30))],
    ):
        with pytest.raises(ValueError):
            paired_minutes(seq)
