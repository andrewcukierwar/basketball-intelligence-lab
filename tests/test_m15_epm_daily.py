import sys
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import m15_epm_daily as run
import m15_epm_daily_inputs as inputs
import m15_epm_daily_wide as wide


def day(text: str) -> int:
    return (pd.Timestamp(text) - pd.Timestamp("1990-01-01")).days


def test_a_date_without_games_repeats_the_last_one_with_some(tmp_path: Path) -> None:
    listed = [day(d) for d in ("2025-04-13", "2025-04-14", "2025-04-15", "2025-04-17")]
    pd.DataFrame({"nba_id": 1, "day": listed}).to_parquet(tmp_path / "exports.parquet")
    data = SimpleNamespace(out=tmp_path, days=np.array([day("2025-04-13"), day("2025-04-19")]))
    # April 15 and 16 are play-in days, whose games are not in our data
    want = [day(d) for d in ("2025-04-13", "2025-04-13", "2025-04-15", "2025-04-16")]
    assert run.load_exports(data).run.tolist() == want  # type: ignore[arg-type]


def test_counts_take_the_box_scores_unit_season_by_season() -> None:
    season = np.array([2025, 2025, 2026, 2026, 2027])
    got = inputs.to_box(np.array([2.0, 4, 1, 1, 0]), np.array([1.0, 2, 2, np.nan, 3]), season)
    np.testing.assert_allclose(got, [1, 2, 1, 1, 0])


def test_the_first_round_reads_no_rating() -> None:
    for side in (run.OFFENSE, run.DEFENSE):
        first = run.names(side, 0)
        assert not {c.split("@")[0] for c in first} & set(run.RATED)
        assert run.names(side, 1) == list(side)


def test_this_season_teaches_nothing() -> None:
    assert inputs.LAST not in run.TAUGHT


def test_a_season_starts_on_opening_night() -> None:
    data = SimpleNamespace(opening=pd.Series({2026: 100, 2027: 400}))
    got = run.Data.season_of(data, np.array([100, 399, 400]))  # type: ignore[arg-type]
    assert got.tolist() == [2026, 2026, 2027]
    assert run.opening(data, 400) == 1.0  # type: ignore[arg-type]
    assert run.opening(data, 425) == 0.5  # type: ignore[arg-type]


def test_a_skill_ignores_wild_listings_and_holds_its_players_out() -> None:
    rng = np.random.default_rng(0)
    x, fold = rng.normal(size=(2000, 2)), np.arange(2000) % run.FOLDS
    of = np.arange(2000) // 100
    y = x @ [2.0, -1.0] + of
    wild = np.arange(0, 2000, 97)
    y[wild] += 40 * np.sign(x[wild, 0])
    plain = run.ridge(run.within(x, of, np.ones(2000)), y - 0.0, run.SKILL_PULL, np.ones(2000))
    b, left_out = run.robust(x, y, of, np.ones(2000), fold)
    assert abs(b - [2, -1]).max() < abs(plain - [2, -1]).max() / 2
    # A player's own listing does not move what is said of them
    changed = y.copy()
    changed[0] += 5
    again = run.robust(x, changed, of, np.ones(2000), fold)[1]
    assert abs(again[0] - left_out[0]) < 0.2


def test_true_shooting_comes_from_its_pieces() -> None:
    f = {"p_fg2a_100": 10.0, "p_fg3a_100": 5.0, "p_fta_100": 5.0, "p_fg2pct": 0.5,
         "p_fg3pct": 0.4, "p_ftpct": 0.8}  # fmt: skip
    got = run.shooting({k: np.array([v]) for k, v in f.items()})
    np.testing.assert_allclose(got, 20 / (2 * (15 + 0.44 * 5)))


def test_curves_bend_the_tails_and_multiply_each_pair_once() -> None:
    z = np.array([[2.0, -3.0]])
    got = wide.curves(z, np.array([0.0]), [])
    np.testing.assert_allclose(got["products"], [[4, -6, 9, 8, -27]])
    np.testing.assert_allclose(got["curves"], [[2, -3, 1, 0, 0, 2, 2, -3, 1, 1, 1]])


def test_a_player_nobody_has_seen_reads_as_the_league(tmp_path: Path) -> None:
    np.savez(tmp_path / "wide-own.npz", rate=np.array([[115.0, 0.5]]), per=np.array([1.0, 0.1]))
    kept = np.zeros((2, 4))
    kept[1] = [2 * 1e9, 1e9, 1.0 * 1e9, 1e9]
    data = SimpleNamespace(out=tmp_path, sums=lambda name: kept)
    got = wide.read(data, "own", np.array([0, 1]), 0)
    np.testing.assert_allclose(got[0], 0)
    np.testing.assert_allclose(got[1], [-113, 0.5] * len(wide.MEMORIES), rtol=1e-4)


def test_feeds_count_recorded_games_in_one_unit() -> None:
    game, season = np.array([1, 1, 2, 3, 4]), np.array([0, 0, 0, 1, 1])
    charges, contests = np.array([1.0, 0, 0, 0, 2]), np.array([3.0, 2, 4, 0, 5])
    held = wide.recorded(charges, contests, game, season)
    assert held.tolist() == [True, True, True, False, True]
    got = wide.one_unit(charges, held * 10.0, season, season == 0)
    np.testing.assert_allclose(got, [1, 0, 0, 0, 1 / 3])
    assert wide.camel("trk_defended_at_rim_field_goals_made") == "defendedAtRimFieldGoalsMade"


def test_company_leaves_the_player_out(tmp_path: Path) -> None:
    ids = np.arange(1, 11)
    np.save(tmp_path / "profile-keys.npy", ids * 100_000 + 5)
    np.save(tmp_path / "profiles.npy", ids[:, None].astype(float))
    np.savez(tmp_path / "2025.npz", idx=[0], base=[2.0], Y=[[3.0]], day=[inputs.EPOCH + 5],
             off=ids[None, :5], defn=ids[None, 5:])  # fmt: skip
    who, x = wide.lineups((str(tmp_path), tmp_path, 2026, np.array([0.0])))
    assert (who // 100_000).tolist() == ids.tolist()
    # Offense: opponents, teammates; defense: the same; results; possessions of each side
    np.testing.assert_allclose(x[0], [2 * 8, 2 * 14 / 4, 0, 0, 6, 0, 2, 0])
    np.testing.assert_allclose(x[9], [0, 0, 2 * 3, 2 * 30 / 4, 0, 6, 0, 2])


def test_a_change_drops_what_a_player_always_misses_by() -> None:
    rng = np.random.default_rng(1)
    n, fold = 3000, np.arange(3000) % run.FOLDS
    of = np.arange(n) // 100
    x, before = rng.normal(size=(n, 1)), rng.normal(size=(n, 1))
    own = 3 * x[:, 0] + rng.normal(size=n)  # lasting, and tied to today's input
    y, y_before = 2 * x[:, 0] + own, 2 * before[:, 0] + own
    w = np.ones(n)
    apart = run.robust(x, y, of, w, fold)[0][0]
    along = run.robust(x, y, of, w, fold, (before, y_before, np.ones(n, bool)))[0][0]
    assert abs(along - 2) < abs(apart - 2) / 2


def schedule() -> SimpleNamespace:
    """Teams 1 and 2 meet on days 10 and 14; team 1 plays team 3 on day 15."""
    s = pd.DataFrame({"team": [1, 1, 1], "day": [10, 14, 15], "opponent": [2, 2, 3],
                      "home": [True, False, True], "number": [1, 2, 3], "again": [False, False, True]})  # fmt: skip
    return SimpleNamespace(schedule={1: s}, again={100_015}, team_of=lambda ids, day: np.ones(len(ids), int))  # fmt: skip


def test_skills_are_made_for_the_teams_next_game() -> None:
    data, ids = schedule(), np.zeros(5, int)
    day = np.array([10, 11, 15, 16, 200])
    # After the last game they stay as they were the day after it, for as long as a season's break
    assert run.meant_for(data, ids, day).tolist() == [10, 14, 15, 16, 200]  # type: ignore[arg-type]
    home, opponent, number, again, theirs = run.next_game(data, ids, day)  # type: ignore[arg-type]
    assert home.tolist() == [1, 0, 1, 0.5, 0.5]
    assert opponent.tolist() == [2, 2, 3, -1, -1]
    assert number.tolist() == [1, 2, 3, 41, 41]
    assert again.tolist() == [0, 0, 1, 0, 0] and not theirs.any()


def test_a_waived_player_stands_still_until_he_signs_again(tmp_path: Path) -> None:
    start = pd.Timestamp("1990-01-01")
    spells = pd.DataFrame(
        [(1, 100, 150, "waived"), (1, 170, None, "open"), (2, 100, 150, "traded"),
         (2, 150, None, "open"), (3, 100, 109, "ten days"), (4, 100, 150, "waived")],
        columns=["player_id", "first", "last", "ended"],
    )  # fmt: skip
    for c in ("first", "last"):
        spells[c] = [None if pd.isna(d) else (start + pd.Timedelta(days=d)).date() for d in spells[c]]  # fmt: skip
    path = tmp_path / "spells.parquet"
    spells.to_parquet(path)
    data = run.Data.__new__(run.Data)
    data.src = {"contracts": str(path)}
    data.opening = pd.Series({2020: 90, 2021: 300})
    ids = np.array([1, 1, 1, 1, 2, 3, 4, 5])
    day = np.array([140, 160, 170, 171, 160, 120, 310, 160])
    # 4 was waived in the season before; 5 is not in the ledger
    assert data.still(ids, day).tolist() == [140, 150, 150, 171, 160, 109, 310, 160]
    data = run.Data.__new__(run.Data)
    data.src = {}
    assert data.still(ids, day) is day


def test_a_team_is_rated_for_whom_it_met() -> None:
    # Team 3 only met the strong team 1, team 4 only team 2, which lost to it; both lost by as much
    games = [(1, 2, 10), (1, 3, 8), (4, 2, -8)] * 8
    rows = []
    for i, (a, b, margin) in enumerate(games):
        rows += [(a, b, i, 100 + margin), (b, a, i, 100 - margin)]
    team, other, day, points = (np.array(c) for c in zip(*rows, strict=True))
    n = len(team)
    r = {"team": team, "day": day, "opponent": other, "season": np.full(n, 2020), "home": np.full(n, 0.5)}  # fmt: skip
    zero = {"n_two_pct": points / 2, "n_three_pct": np.zeros(n), "n_ft_pct": np.zeros(n)}
    data = SimpleNamespace(
        t=SimpleNamespace(r=r, n=zero.get, off=np.full(n, 500.0)),
        league_rates=lambda x, d: np.ones((len(d), 1)),
    )
    form = run.Data.__dict__["form"].func(data)
    teams, last = np.array([1, 2, 3, 4, 9]), np.full(5, 99)
    now = run.rating(form, teams, last, np.full(5, 2020))
    net = now[:, 0] - now[:, 1]
    assert net[0] > net[2] > net[3] + 4 and net[4] == 0
    # Nothing is known before the first game, and a new season starts where the last one ended
    assert not run.rating(form, teams, np.zeros(5, int), np.full(5, 2020)).any()
    np.testing.assert_allclose(run.rating(form, teams, last, np.full(5, 2021)), now)


def test_an_untaught_season_starts_at_the_usual_level_of_offense() -> None:
    rows = [(i, 1000 * (y - 2024) + t, y, 10.0 * (1 + i), float(i))
            for y in (2025, 2026, 2027) for t in (0, 10, 20) for i in range(3)]  # fmt: skip
    d = pd.DataFrame(rows, columns=["nba_id", "day", "season", "mp", "o"]).assign(
        run=lambda x: x.day
    )
    d.loc[d.season == 2027, "o"] += 0.4
    exports = d.assign(oepm=d.o + (d.day % 1000) / 100)[["nba_id", "day", "oepm"]]
    add = run.settled(d, exports[exports.day < 3000], 2027).reshape(3, 3)
    # Ours is 0.4 above at first; the usual path then rises by 0.1 a date, and all dates so far count
    np.testing.assert_allclose(
        add, run.SETTLED * np.array([-0.4, -0.35, -0.3])[:, None] + np.zeros(3)
    )


def test_an_idle_players_skills_read_no_game_after_their_date(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked: list[np.ndarray] = []

    def look(width: int) -> Callable[..., np.ndarray]:
        def seen(*a: object) -> np.ndarray:
            asked.append(np.asarray(a[-2] if width == 3 else a[2]))
            return np.zeros((2, len(run.STATS) if width == 1 else 2))

        return seen

    monkeypatch.setattr(run, "strength", look(2))
    monkeypatch.setattr(run, "rating", look(3))
    monkeypatch.setattr(run, "met", look(1))
    traits = {f"t{i}": [0.0, 0.0] for i in range(12)}
    data = SimpleNamespace(
        g=SimpleNamespace(last=lambda ids, day: np.zeros(2, int), day=np.array([5])),
        team_of=lambda ids, day: np.ones(2, int), form=None, before=slice(None),
        people=pd.DataFrame(traits | {"first": 2020, "born": 0.0}, index=[0, 1]),
        season_of=lambda day: np.full(2, 2020), sums=lambda k: np.ones((1, 60)),
        stat={s: (None, None, 1.0) for s in run.STATS}, league={s: 1.0 for s in run.STATS},
        shots=np.ones((1, 8)),
    )  # fmt: skip
    z = np.zeros(2)
    v = run.person(data, np.array([0, 1]), np.array([10, 10]), z, z, z, z, z, np.array([14, 6]))  # type: ignore[arg-type]
    assert [a.tolist() for a in asked] == [[10, 6]] * 4
    assert v["day"].tolist() == [10, 6] and v["gap"].tolist() == [9.0, 1.0]
