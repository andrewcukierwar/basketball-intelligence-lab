"""Playing out a season: standings, bracket, lottery, awards (#801)."""

from dataclasses import replace
from datetime import date

import numpy as np
import pytest

pytest.importorskip("scipy")
pytest.importorskip("duckdb")

from bil.evaluation import m13_season as study
from bil.models import season_awards as awards
from bil.models import season_sim as sim

K = sim.Settings(1.0, 2.0, 2.0, 12.0, 1.5, 0.5, 3.0, late_home=3.0)
EAST = np.flatnonzero(sim.CONFERENCE == 0)


def league(level: np.ndarray, games_done: int = 0) -> sim.Season:
    """Every team hosts every other once; ten players a team, one spare on the bench."""
    pairs = [(h, a) for h in range(30) for a in range(30) if h != a]
    done = [(h, a, h < a) for h, a in pairs[:games_done]]
    left = [(i % 12, h, a) for i, (h, a) in enumerate(pairs[games_done:])]
    team = np.repeat(np.arange(30), 10)
    return sim.Season(
        team=team, rating=np.zeros(300), minutes=np.full(300, 24.0), share=np.full(300, 0.85),
        out_now=np.zeros(300, dtype=bool), extra=level,
        done=np.array(done, dtype=np.int64).reshape(-1, 3), left=np.array(left),
        edge=np.full(len(left), K.home),
    )  # fmt: skip


def test_the_league_is_whole() -> None:
    assert np.bincount(sim.DIVISION).tolist() == [5] * 6
    assert np.bincount(sim.CONFERENCE).tolist() == [15, 15]


def test_a_season_adds_up() -> None:
    o = sim.simulate(league(np.linspace(-8, 8, 30), 100), K, 2000, 1)
    assert (o.wins.sum(1) == 870).all()
    assert (np.sort(o.seed[:, EAST], axis=1) == np.arange(1, 16)).all()
    counts = [(o.reached >= r).sum(1) for r in range(5)]
    assert all((c == n).all() for c, n in zip(counts, (16, 8, 4, 2, 1), strict=True))
    assert (np.sort(o.pick, axis=1)[:, -16:] == np.arange(1, 17)).all()
    assert (np.sort(o.pick, axis=1)[:, :14] == 0).all()
    assert (o.seed[(o.reached >= 0)] <= 10).all()
    title = (o.reached == 4).mean(0)
    assert title[-1] > 0.2 > title[:10].max()
    again = sim.simulate(league(np.linspace(-8, 8, 30), 100), K, 2000, 1)
    assert np.array_equal(o.wins, again.wins) and np.array_equal(o.pick, again.pick)


def test_equal_teams_have_equal_chances() -> None:
    o = sim.simulate(league(np.zeros(30)), K, 6000, 2)
    assert (o.reached == 4).mean(0) == pytest.approx(1 / 30, abs=0.012)
    assert (o.seed[:, EAST] == 1).mean(0) == pytest.approx(1 / 15, abs=0.02)


def test_ties_go_to_the_team_that_won_their_games() -> None:
    wins = np.arange(30)[None].repeat(200, 0)
    a, b = EAST[:2]
    wins[:, a] = wins[:, b] = 60
    beat = np.zeros((200, 30, 30), dtype=np.int64)
    beat[:, b, a], beat[:, a, b] = 3, 1
    place = sim.seeds(wins, beat, np.random.default_rng(0))
    assert (place[:, b] == 1).all() and (place[:, a] == 2).all()
    beat[:] = 0  # never met: a coin
    place = sim.seeds(wins, beat, np.random.default_rng(0))
    same = sim.DIVISION[a] == sim.DIVISION[b]
    assert same or 0.3 < (place[:, a] == 1).mean() < 0.7


def test_the_lottery_follows_the_balls_and_the_floor() -> None:
    draws = 40000
    seed = np.zeros((draws, 30), dtype=np.int64)
    for c in (0, 1):
        seed[:, np.flatnonzero(sim.CONFERENCE == c)] = np.arange(1, 16)
    wins = 60 - 3 * seed + (sim.CONFERENCE == 1)  # the East's last is worst, then the West's
    lost = np.tile([np.flatnonzero((seed[0] == 7) & (sim.CONFERENCE == c))[0] for c in (0, 1)],
                   (draws, 1))  # fmt: skip
    pick = sim.lottery(seed, wins, lost, np.random.default_rng(3))
    first = (pick == 1).mean(0) * 37
    order = np.argsort(wins[0])
    assert first[order[:3]] == pytest.approx(2, abs=0.2)
    assert first[order[3:10]] == pytest.approx(3, abs=0.2)
    assert first[(seed[0] == 9) | (seed[0] == 10)] == pytest.approx(2, abs=0.2)
    assert first[lost[0]] == pytest.approx(1, abs=0.2)
    assert pick[:, order[:3]].max() == 12 and pick[:, order[3:10]].max() == 16
    assert (np.sort(pick, axis=1)[:, -16:] == np.arange(1, 17)).all()


def test_a_player_out_now_comes_back_later() -> None:
    s = league(np.zeros(30))
    out = s.out_now.copy()
    out[0] = True
    s = replace(s, out_now=out, share=np.where(np.arange(300) == 0, 0.5, s.share))
    here = sim.absences(s, K, 4000, np.random.default_rng(4)).mean(0)
    assert here[0, 0] < 0.2 < 0.8 < here[0, s.weeks - 1]
    assert here[0, : s.weeks].mean() == pytest.approx(0.5, abs=0.04)
    assert here[5] == pytest.approx(0.85, abs=0.03)


def test_playoff_minutes_go_to_the_best() -> None:
    minutes = np.array([36.0, 34, 32, 30, 28, 26, 22, 18, 14, 10, 0])
    usual, late = sim.share_out(minutes, 1.0), sim.share_out(minutes, 2.0)
    assert usual.sum() == pytest.approx(240) and late.sum() == pytest.approx(240)
    assert late.max() <= 44 and late[0] > usual[0] and late[9] < usual[9] and late[10] == 0
    few = sim.share_out(np.array([40.0, 30, 20, 10, 5, 5]), 2.0)
    assert few.max() == 44 and few.sum() <= 240


def test_award_votes() -> None:
    rng = np.random.default_rng(5)
    seasons = []
    for _ in range(300):
        facts = {"production": rng.normal(20, 6, 40), "games": rng.uniform(30, 82, 40)}
        value = awards.points("roy", facts, np.array([2.0, 0.5]))
        seasons.append((facts, np.ones(40, bool), int(np.argmax(value + rng.gumbel(size=40)))))
    assert awards.fit("roy", seasons) == pytest.approx([2.0, 0.5], abs=0.35)
    now = {"production": np.array([30.0, 29, 20]), "stops": np.ones(3), "net": np.ones(3),
           "defense": np.ones(3), "games": np.array([25.0, 25, 25])}  # fmt: skip
    left = np.tile([50.0, 30.0, 50.0], (500, 1))
    p = awards.forecast(
        "mvp", np.ones(3), now, now, left, np.full((500, 3), 50.0), 64.0, rng.normal(size=(500, 3)),
        np.ones(3, bool),
    )  # fmt: skip
    assert p.sum() == pytest.approx(1) and p[1] == 0 and p[0] > 0.8
    assert awards.shares(np.zeros(3), np.zeros(3, bool)).tolist() == [0, 0, 0]


def games() -> dict[str, np.ndarray]:
    """Three games, one of them after the cut."""
    return {
        "day": np.array(["2025-12-01", "2025-12-02", "2026-01-05"], dtype="datetime64[D]"),
        "home": np.array([0, 1, 1]), "away": np.array([1, 2, 0]),
        "hp": np.array([110, 100, 200]), "ap": np.array([100, 104, 1]),
        "kind": np.array(["2", "2", "2"]), "game_id": np.array(["a", "b", "c"]),
    }  # fmt: skip


def test_the_morning_does_not_know_later_games() -> None:
    f = {
        "team_id": np.array([sim.FIRST_TEAM]),
        "player_id": np.array([7.0]),
        "streak": np.array([2.0]),
    }
    cut = date(2025, 12, 22)
    made = []
    for last in (200, 0):
        g = games()
        g["hp"][2] = last
        s, ahead = study.start(f, np.array([30.0]), np.array([0.5]), {7: 3.0}, g, cut, True)
        pace, count = study.so_far(g, cut)
        made.append((s.done.tolist(), s.left.tolist(), pace.tolist(), study.tired(g).tolist()))
        assert ahead.tolist() == [False, False, True] and s.out_now.tolist() == [True]
    assert made[0] == made[1]
    assert made[0][0] == [[0, 1, 1], [1, 2, 0]] and made[0][1] == [[2, 1, 0]]
    assert made[0][3] == [0, -1, 0]  # team 1 hosts on a second night
    assert count.tolist()[:3] == [1, 2, 1]


def test_scores() -> None:
    draws = np.random.default_rng(6).normal(50, 5, (20000, 1)).astype(int)
    truth = np.array([53.0])
    brute = np.abs(draws - truth).mean() - 0.5 * np.abs(draws[:10000] - draws[10000:]).mean()
    assert study.crps(draws, truth)[0] == pytest.approx(brute, abs=0.05)


def test_the_likelihood_finds_the_settings() -> None:
    rng = np.random.default_rng(7)
    rows = []
    for _ in range(4):
        n = 600
        home, away = rng.integers(0, 30, n), rng.integers(0, 30, n)
        keep = home != away
        home, away = home[keep], away[keep]
        week = np.sort(rng.integers(0, 15, len(home)))
        level, off = rng.normal(0, 5, 30), rng.normal(0, 3, 30)
        sides = np.zeros((len(home), 30))
        sides[np.arange(len(home)), home], sides[np.arange(len(home)), away] = 1, -1
        x = np.column_stack([np.ones(len(home)), np.zeros(len(home)) + rng.normal(size=len(home)),
                             sides @ level])  # fmt: skip
        y = x @ [2.0, 1.0, 0.8] + sides @ off + rng.normal(0, 12, len(home))
        rows.append(study.Design(x, y, week, sides, np.zeros((len(home), len(home)))))
    right = np.array([np.log(12), np.log(3), np.log(0.01), 0.0])
    loss, beta = study.likelihood(right, rows)
    assert beta == pytest.approx([2.0, 1.0, 0.8], abs=0.6)
    for other in ([np.log(9), np.log(3)], [np.log(12), np.log(0.5)], [np.log(12), np.log(9)]):
        assert study.likelihood(np.array([*other, np.log(0.01), 0.0]), rows)[0] > loss
