"""The skills package of the EPM replica, on made-up players (#1047)."""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("scipy")
pytest.importorskip("lightgbm")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import m15_skills_context as context

from bil.models import skills_1031 as sk
from bil.models import skills_1047 as sc

QUICK = {"popsize": 5, "maxiter": 6}


def league(players: int = 60, seasons: int = 4, games: int = 40, seed: int = 0) -> tuple[sk.Games, dict[str, np.ndarray]]:  # fmt: skip
    """Everybody plays every day; five to a side; home in half the games."""
    rng = np.random.default_rng(seed)
    day = np.concatenate([np.arange(games) * 3 + 365 * s for s in range(seasons)])
    p, t = (v.ravel() for v in np.meshgrid(np.arange(players), np.arange(len(day)), indexing="ij"))
    side = np.stack([rng.permutation(players) // 5 for _ in day])[t, p]
    g = sk.Games(p, day[t], t // games + 2001, np.zeros(len(p), dtype=bool), side ^ 1,
                 np.full(len(p), 100.0), np.full(len(p), 27.0), np.zeros((len(p), 1)))  # fmt: skip
    extra = {"team": t * 1000 + side, "home": side % 2, "rng": rng}
    return g, extra


def test_mates_leave_the_player_out_and_weigh_by_expected_minutes() -> None:
    e = sc.Lists(np.array([1, 1, 1, 2]), np.array([7, 8, 9, 7]), np.array([10.0, 20.0, 30.0, 5.0]))
    value = np.array([1.0, np.nan, 4.0, 9.0])
    # 7 and 9 were expected; 5 came without being expected; nobody was with 7 on side 2; side 3 is unknown
    got = sc.mates(e, value, np.array([1, 1, 1, 2, 3]), np.array([7, 9, 5, 7, 7]))
    np.testing.assert_allclose(got, [120 / 50, 10 / 30, 130 / 60, 0.0, 0.0])


def test_usual_context_uses_earlier_games_played_only() -> None:
    player, day = np.zeros(4, dtype=int), np.array([0, 60, 120, 120 + 60])
    x = np.array([[4.0], [8.0], [100.0], [0.0]])
    got = sc.usual(player, day, x, np.array([True, True, False, True]))[:, 0]
    np.testing.assert_allclose(got, [0, 2 / 3.5, (1 + 4) / (0.75 + 3), (0.5 + 2) / (0.375 + 3)])


def test_split_counts_both_parts_and_drops_what_cannot_be() -> None:
    twos, made = np.array([5.0, 4.0, 3.0, 0.0]), np.array([2.0, 3.0, 1.0, 0.0])
    seen = np.array([[3, 1, 5, 2], [3, 1, 3, 2], [1, 0, 1, 1], [0, 0, 0, 0]], dtype=float)
    got = sc.split(twos, made, seen)
    # The third differs by two shots; the second has more other makes than other shots
    np.testing.assert_allclose(got["other"], [2, np.nan, np.nan, 0])
    np.testing.assert_allclose(got["rim_made"], [1, np.nan, np.nan, 0])


def test_a_small_gain_in_a_draw_does_not_turn_the_sign() -> None:
    change, gain = np.array([1.0, 1.0, 1.0]), np.array([5.0, -1.0, 2.0])
    x, floor = context.drawn(change, gain, np.array([[0, 1, 2], [1, 1, 1], [0, 0, 0]]))
    np.testing.assert_allclose(x, [0.5, 0.5, 1.0, 0.2])
    assert floor == pytest.approx(1 / 3)
    with pytest.raises(ValueError, match="no unit"):
        context.drawn(change, -gain, np.array([[0, 1, 2]]))


def test_a_new_stat_has_no_slopes_yet() -> None:
    s = sk.Stat(np.ones(50), np.ones(50), False)
    got = sc.slopes(s, np.full(50, np.nan), np.ones((50, 2)), np.ones(50, dtype=bool))
    np.testing.assert_array_equal(got, 0)


@pytest.mark.parametrize("share", [False, True])
def test_slopes_are_recovered(share: bool) -> None:
    rng = np.random.default_rng(1)
    change = rng.normal(size=(60_000, 2)) * 0.3
    rate, d = np.full(60_000, 0.3), np.full(60_000, 6.0)
    move = change @ [0.1, -0.05]
    n = rng.binomial(6, rate + move) if share else rng.poisson(d * rate * np.exp(move))
    got = sc.slopes(sk.Stat(n.astype(float), d, share), rate, change, np.ones(60_000, dtype=bool))
    np.testing.assert_allclose(got, [0, 0.1, -0.05], atol=0.02)


def test_skill_is_that_of_an_average_place_and_related_skills_move_the_mean() -> None:
    g, x = league()
    rng = x["rng"]
    talent, shown = rng.normal(size=60), rng.normal(size=60)
    lean = 0.25 * talent + 0.05 * shown
    home = (x["home"] - 0.5)[:, None]
    d = np.full(len(g.player), 20.0)
    s = sk.Stat(rng.poisson(d * 0.3 * np.exp(lean[g.player] + 0.4 * home[:, 0])).astype(float), d, False)  # fmt: skip
    lg = sk.league(g, s)
    old = np.where(np.isnan(lg), np.nan, 0.3 * np.exp(0.9 * lean[g.player]))
    none = np.ones(len(lg))
    row, made = sc.season_of(g, s, lg, none, old, home, np.zeros_like(home), {"r": talent[g.player]}, 2004, **QUICK)  # fmt: skip
    assert made.slopes[1] == pytest.approx(0.4, abs=0.04)
    assert made.fit.mean[-1] == pytest.approx(0.25, abs=0.06)
    skill = np.log(made.neutral / 0.3)
    assert np.corrcoef(skill, lean[g.player[row]])[0, 1] > 0.95
    # A place is in the forecast of a game, not in the skill
    ratio = np.log(made.known / made.neutral)
    np.testing.assert_allclose(ratio, made.slopes[1] * home[row, 0], atol=1e-9)


def test_later_games_change_nothing_before_them() -> None:
    g, x = league(seed=3)
    rng = x["rng"]
    d = np.full(len(g.player), 20.0)
    n = rng.poisson(6.0, len(d)).astype(float)
    home = (x["home"] - 0.5)[:, None]
    cut = 365 * 3 + 60

    def run(n: np.ndarray) -> tuple[np.ndarray, sc.Made]:
        s = sk.Stat(n, d, False)
        lg = sk.league(g, s)
        opp = sk.opponent(g, s, lg)
        old = np.where(np.isnan(lg), np.nan, 0.3)
        return sc.season_of(g, s, lg, opp, old, home, np.zeros_like(home), {}, 2004, **QUICK)

    row, a = run(n)
    _, b = run(np.where(g.day >= cut, n * 5, n))
    early = g.day[row] <= cut
    assert early.any() and (~early).any()
    for k in ("neutral", "known", "control"):
        np.testing.assert_allclose(getattr(a, k)[early], getattr(b, k)[early], rtol=1e-9)
    assert not np.allclose(a.neutral[~early], b.neutral[~early])
