"""Playing out a season: standings, bracket, lottery, awards (#801)."""

from dataclasses import replace
from datetime import date
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("scipy")
pytest.importorskip("duckdb")

import duckdb

from bil.evaluation import m13_season as study
from bil.live import season as live
from bil.models import season_awards as awards
from bil.models import season_sim as sim

K = sim.Settings(1.0, 2.0, 2.0, 12.0, 1.5, 0.5, 6.0, 0.5, late_home=3.0)
FIRST = sim.FIRST_TEAM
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


def test_absences_last_and_can_reach_the_playoffs() -> None:
    s = league(np.zeros(30))
    out = np.arange(300) < 2
    s = replace(s, out_now=out, share=np.where(out, 0.5, s.share))
    s = replace(s, share=np.where(np.arange(300) == 1, 0.05, s.share))
    k = replace(K, lasting=0.8)
    here = sim.absences(s, k, 6000, np.random.default_rng(4))
    mean = here.mean(0)
    season = mean[:, : s.weeks].mean(1)
    assert season[0] == pytest.approx(0.5, abs=0.05) and season[1] == pytest.approx(0.05, abs=0.03)
    assert mean[0, 0] < 0.3 < 0.6 < mean[0, s.weeks - 1]
    assert mean[1, -1] < 0.2  # someone who hardly comes back is not back for the playoffs
    assert season[5] == pytest.approx(0.85, abs=0.03)
    # Out this week makes out next week likelier, and that fades.
    gone = ~here[:, 5]
    near, far = (gone[:, 1:] & gone[:, :-1]).mean(), (gone[:, 9:] & gone[:, :-9]).mean()
    assert near > far + 0.03 and far > gone.mean() ** 2


def test_games_to_play_follow_the_schedule() -> None:
    s = league(np.zeros(30))
    o = sim.simulate(replace(s, share=np.full(300, 0.98)), K, 1000, 1)
    assert o.games.max() == 58 and 54 < o.games.mean() <= 58
    with pytest.raises(ValueError, match="multiple"):
        sim.simulate(s, K, 1500, 1)


def test_open_games_go_to_teams_that_miss_some() -> None:
    home = np.repeat(np.arange(15), 4)
    away = home + 15
    rng = np.random.default_rng(1)
    assert len(sim.fill(home, away, 4, rng)) == 0
    more = sim.fill(home, away, 6, rng)
    assert (np.bincount(more.ravel(), minlength=30) == 2).all()
    assert (more[:, 0] != more[:, 1]).all()
    for bad in (3, 7):
        with pytest.raises(ValueError, match="schedule"):
            sim.fill(home, away, bad, rng)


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
           "defense": np.ones(3), "games": np.array([25.0, 25, 25]),
           "counted": np.array([25.0, 25, 10])}  # fmt: skip
    left = np.tile([50.0, 30.0, 50.0], (500, 1))
    p = awards.forecast(
        "mvp", np.ones(3), now, now, left, np.full((500, 3), 50.0), 64.0, rng.normal(size=(500, 3)),
        np.ones(3, bool),
    )  # fmt: skip
    assert p.sum() == pytest.approx(1) and p[1] == p[2] == 0  # too few games, too few full ones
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
        pace, count, won = study.so_far(g, cut)
        made.append((s.done.tolist(), s.left.tolist(), pace.tolist(), study.tired(g).tolist()))
        assert ahead.tolist() == [False, False, True] and s.out_now.tolist() == [True]
    assert made[0] == made[1]
    assert made[0][0] == [[0, 1, 1], [1, 2, 0]] and made[0][1] == [[2, 1, 0]]
    assert made[0][3] == [0, -1, 0]  # team 1 hosts on a second night
    assert count.tolist()[:3] == [1, 2, 1] and won.tolist()[:3] == [1, 0, 1]


def test_cup_games_are_unknown_before_the_group_stage_ends() -> None:
    g = games() | {"game_id": np.array(["0022300001", "0022301201", "0022301230"])}
    assert study.hidden(g, 2023, date(2023, 12, 1)).tolist() == [False, True, True]
    assert not study.hidden(g, 2023, date(2023, 12, 22)).any()
    assert not study.hidden(g, 2022, date(2022, 12, 1)).any()
    # A known game's rest edge cannot depend on who plays in an unknown one the night before.
    pair = {"day": np.array(["2023-12-12", "2023-12-13"], dtype="datetime64[D]"),
            "home": np.array([0, 0]), "away": np.array([1, 2])}  # fmt: skip
    assert study.tired(pair).tolist() == [0, -1]
    assert study.rested(pair, np.array([True, False])).tolist() == [0, 0]


def test_only_those_who_played_the_cup_final_get_a_game_for_it() -> None:
    db = duckdb.connect()
    lines = "CREATE TABLE {} AS SELECT * FROM (VALUES {}) t(season, day, player_id, m)"
    rows = ", ".join(f"(2026, DATE '2026-11-0{d}', {p}, {m})"
                     for d, m in ((1, 30), (2, 16), (3, 17), (4, 18)) for p in (1, 2, 3))  # fmt: skip
    db.execute(lines.format("logs", rows))
    db.execute(
        lines.format("finals", "(2026, DATE '2026-12-11', 1, 25), (2026, DATE '2026-12-11', 2, 9)")
    )
    f = {"player_id": np.array([1.0, 2.0, 3.0]), "team_id": np.array([5.0, 5.0, 5.0])}
    assert study.full_games(db, f, 2026, date(2026, 12, 22)).tolist() == [4, 3, 3]
    assert study.full_games(db, f, 2026, date(2026, 12, 11)).tolist() == [3, 3, 3]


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
        x = np.column_stack([np.ones(len(home)), rng.normal(size=len(home))])
        gone = rng.normal(0, 4, (30, 15))  # points lost to absences, before scaling
        level_now = sides @ level + gone[home, week] - gone[away, week]
        y = x @ [2.0, 1.0] + 0.8 * level_now + sides @ off + rng.normal(0, 12, len(home))
        spread = 16.0 * (sides @ sides.T) * (week[:, None] == week)
        rows.append(study.Design(x, sides @ level, y, week, sides, spread))
    right = np.array([np.log(12), np.log(3), np.log(0.01), 0.8])
    loss, beta = study.likelihood(right, rows)
    assert beta == pytest.approx([2.0, 1.0], abs=0.6)
    for other in ([np.log(9), np.log(3), 0.8], [np.log(12), np.log(0.5), 0.8],
                  [np.log(12), np.log(9), 0.8], [np.log(12), np.log(3), 0.3],
                  [np.log(12), np.log(3), 1.6]):  # fmt: skip
        assert study.likelihood(np.array([*other[:2], np.log(0.01), other[2]]), rows)[0] > loss


def test_the_fit_and_the_simulator_agree_on_who_is_missing() -> None:
    s = league(np.zeros(30))
    s = replace(s, rating=np.tile([6.0, 3, 1, 0, 0, 0, -1, -1, -2, -2], 30))
    k = replace(study.UNIT, streaky=6.0, lasting=0.5)
    one = sim.strengths(s, k, sim.absences(s, k, 4000, np.random.default_rng(1)))[:, 0, :12]
    k = replace(k, scale=0.6)
    two = sim.strengths(s, k, sim.absences(s, k, 4000, np.random.default_rng(1)))[:, 0, :12]
    assert np.cov(two.T) == pytest.approx(0.36 * np.cov(one.T))


def test_todays_schedule(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Postponed games come back, open games get teams, and rest uses the real order."""
    rows = []
    for d in range(4):
        for t in range(15):
            a, b = (t, t + 15) if d % 2 else (t + 15, t)
            rows.append((f"00226{d:02d}{t:03d}", f"2026-12-{20 + d}", a, b, 100 if d < 2 else None))
    rows[0] = (*rows[0][:4], None)  # postponed on the 20th
    rows[-1] = (*rows[-1][:2], -FIRST, -FIRST, None)  # no teams yet
    file = tmp_path / "schedule.parquet"
    with duckdb.connect() as db:
        db.execute("CREATE TABLE s (game_id VARCHAR, game_date VARCHAR, home_team_id BIGINT, "
                   "away_team_id BIGINT, home_pts BIGINT, away_pts BIGINT)")  # fmt: skip
        db.executemany("INSERT INTO s VALUES (?, ?, ?, ?, ?, 90)",
                       [(i, d, FIRST + h, FIRST + a, p) for i, d, h, a, p in rows])  # fmt: skip
        db.execute("UPDATE s SET away_pts = NULL WHERE home_pts IS NULL")
        db.execute(f"COPY s TO '{file}' (FORMAT parquet)")
    monkeypatch.setattr(live.awards, "SEASON", 4)
    g, rest = live.schedule(tmp_path, date(2026, 12, 22))
    assert (np.bincount(np.r_[g["home"], g["away"]], minlength=30) == 4).all()
    moved = np.flatnonzero(g["game_id"] == "0022600000")[0]
    assert str(g["day"][moved]) == "2026-12-22" and rest[moved] == 0
    assert g["game_id"][-1] == "unknown" and rest[-1] == 0
    assert (rest[1:] == 0).all()  # both teams play every day, so neither has the edge
