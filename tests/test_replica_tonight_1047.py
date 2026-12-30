from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from scipy import sparse

sys.path.insert(0, str(Path(__file__).parents[1] / "scripts"))

import m15_replica_games27 as games  # noqa: E402
import m15_replica_gaps as gaps  # noqa: E402
import m15_replica_tonight as tonight  # noqa: E402

from bil.models import spm_1038 as sp  # noqa: E402


def possessions(players: int, seed: int) -> sp.Mixed:
    """Two sides of two players at a time; the last player has none."""
    rng = np.random.default_rng(seed)
    r = sp.Mixed(players, 300.0)
    x = np.zeros((400, sp.CONTEXT + 2 * players))
    x[:, 0] = 1
    for row in x:
        five = rng.choice(players - 1, 4, replace=False)
        row[sp.CONTEXT + five[:2]], row[sp.CONTEXT + players + five[2:]] = 1, -1
    r.add(sparse.csr_matrix(x), rng.uniform(1, 9, 400), rng.normal(size=(400, 3)))
    return r


@pytest.mark.parametrize(("pull", "thin"), [(300.0, 0.0), (900.0, 4.0)])
def test_a_change_goes_through_as_a_new_solution_would(pull: float, thin: float) -> None:
    r, n = possessions(9, 5), 9
    rng = np.random.default_rng(1)
    mu, change = rng.normal(size=(2 * n, 2)), rng.normal(size=(2 * n, 3))
    mix = (-1.0, 1.0, 1.0)

    def solved(prior: np.ndarray) -> np.ndarray:
        return r.solve(prior, pull, pull, thin, [mix])[sp.CONTEXT :, 0]

    rating, got = tonight.settled(r, mu, change, pull, thin, mix)
    for j in range(2):
        np.testing.assert_allclose(rating[:, j], solved(mu[:, j]), atol=1e-7)
    for j in range(3):
        again = solved(mu[:, 0] + change[:, j]) - solved(mu[:, 0])
        np.testing.assert_allclose(got[:, j], again, atol=1e-7)
    # Nobody has seen the last one, so he keeps all of it; the others keep a part
    np.testing.assert_allclose(got[[n - 1, 2 * n - 1]], change[[n - 1, 2 * n - 1]])
    seen = np.r_[: n - 1, n : 2 * n - 1]
    assert np.abs(got[seen]).sum() < 0.9 * np.abs(change[seen]).sum()
    _, more = tonight.settled(r, mu, change, 50 * pull, thin, mix)
    assert np.abs(more - change).max() < np.abs(got - change).max() / 5


def test_one_players_change_moves_others() -> None:
    r, change = possessions(9, 5), np.zeros((18, 1))
    change[0] = 1.0
    got = tonight.settled(r, np.zeros((18, 1)), change, 300.0, 0.0, (1.0, 0.0, 0.0))[1][:, 0]
    assert 0 < got[0] < 1 and np.abs(got[1:8]).max() > 1e-3


def test_errors_are_compared_on_the_same_days() -> None:
    rng = np.random.default_rng(3)
    day = pd.Series(np.repeat(np.arange(60), 8))
    b = pd.Series(rng.normal(0, 13, 480))
    same = games.apart(b, b, day)
    assert same == {"difference": 0.0, "low": 0.0, "high": 0.0}
    worse = games.apart(1.1 * b, b, day)
    assert worse["difference"] == pytest.approx(0.1 * np.sqrt((b**2).mean()))
    assert 0 < worse["low"] < worse["difference"] < worse["high"]


def test_teams_that_repeat_a_gap_are_told_from_chance() -> None:
    rng = np.random.default_rng(4)
    home = rng.integers(0, 30, 4000)
    away = (home + rng.integers(1, 30, 4000)) % 30
    own, noise = rng.normal(0, 0.8, 30), rng.normal(0, 1, 4000)
    assert gaps.persistent(noise, home, away) < 0.05
    assert gaps.persistent(own[home] - own[away] + noise, home, away) == pytest.approx(
        own.std(ddof=1) * 30 / 29, abs=0.06
    )


def test_weights_use_only_the_chosen_games() -> None:
    rng = np.random.default_rng(5)
    x, on = rng.normal(size=(400, 2)), np.arange(400) < 300
    y = x @ [2.0, -1.0] + rng.normal(0, 0.1, 400)
    y[~on] = np.nan
    w, se = gaps.fitted(x, y, on)
    np.testing.assert_allclose(w, [2, -1], atol=5 * se.max())
    np.testing.assert_allclose(se, 0.1 / np.sqrt(300), rtol=0.2)


IDS = np.array([10, 20, 30, 40, 50, 60])


class Replayed:
    """Stands for the replay on day 5, after possessions of earlier days."""

    def __init__(self, r: dict[str, np.ndarray], x: np.ndarray) -> None:
        self.r, self.x, self.ids, self.rapm = r, x, IDS, possessions(7, 2)
        self.number = np.searchsorted(IDS, r["player"])

    def days(self) -> list[tuple[int, int]]:
        return [(2027, 5)]


def night(folder: Path, patch: pytest.MonkeyPatch, plays_for: int = 3, late: float = 9.0) -> pd.DataFrame:  # fmt: skip
    """Two games on day 5, teams 1-2 and 3-4, forecast from their lists.

    Player 50 is on the lists of teams 1 and 3 and then ``plays_for`` one of them. Player 60 appears for
    team 1 without being on a list. ``late`` is what the list of the second game says about player 50.
    """
    who = [(100, 1, 10, 30.0), (100, 1, 50, 6.0), (100, 2, 20, 30.0), (200, 3, 30, 30.0), (200, 3, 50, late), (200, 4, 40, 30.0)]  # fmt: skip
    t = pd.DataFrame(who, columns=["game", "team_id", "player_id", "m"]).query("m > 0")
    then = {1: (100, 2), 3: (200, 4)}[plays_for]
    old = {"player": IDS, "game": np.full(6, 90), "opponent": np.full(6, 9), "day": np.full(6, 3)}
    new = {"player": IDS, "game": np.array([100, 100, 200, 200, then[0], 100]),
           "opponent": np.array([2, 1, 4, 3, then[1], 2]), "day": np.full(6, 5)}  # fmt: skip
    r = {k: np.r_[old[k], new[k]] for k in old}
    order = np.lexsort((r["day"], r["player"]))
    r = {k: v[order] for k, v in r.items()}
    # What a row holds of his past, by player and day, and what an opponent does, by team
    x = np.column_stack([r["player"] / 10.0, r["day"] - 4.0])
    e = tonight.entries(t, r)
    worth = r["opponent"][e.like] / 10.0
    e.assign(season=2027, plain_o=worth, plain_d=-worth).to_parquet(folder / "lists.parquet")
    settings = {"offense": (300.0, 300.0, 0.0), "defense": (300.0, 900.0, 4.0)}
    patch.setattr(tonight.fid, "chosen", lambda *_, **__: (np.array([1.0, 0.5]), np.array([0.3, -1.0]), settings))  # fmt: skip
    patch.setattr(tonight.fid.rp, "Replay", lambda *_: Replayed(r, x))
    patch.setattr(tonight.sp, "targets", tonight.sp.targets, raising=False)
    tonight.through((folder, folder, folder, folder, (1.0,), 2027, 2024))
    made = pd.read_parquet(folder / "through-2027.parquet").set_index(["game", "player_id"])
    return made[["rating_o 1", "rating_d 1", "left_o 1", "left_d 1"]]


def test_where_a_player_then_played_does_not_matter(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    one, other = night(tmp_path, monkeypatch, 3), night(tmp_path, monkeypatch, 1)
    pd.testing.assert_frame_equal(one, other)
    assert len(one) == 6 and one.loc[(100, 50), "left_o 1"] != one.loc[(200, 50), "left_o 1"]


def test_the_list_of_another_game_does_not_matter(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    one, other = night(tmp_path, monkeypatch), night(tmp_path, monkeypatch, late=0.0)
    pd.testing.assert_frame_equal(one.loc[[100]], other.loc[[100]])
    assert not np.allclose(one.loc[(200, 30)], other.loc[(200, 30)])  # his own game's list counts


def test_only_the_games_own_list_makes_a_row_of_the_day_known() -> None:
    player, day = np.repeat([10, 20, 30], 2), np.tile([3, 5], 3)
    key = player * 100_000 + day
    spot, known = tonight.standing(np.array([10, 20, 30, 40]), key, player, 5, np.array([0]), np.array([1]))  # fmt: skip
    assert spot[:3].tolist() == [1, 2, 4] and known.tolist() == [True, True, True, False]
    spot, known = tonight.standing(np.array([10, 20]), key, player, 3, np.array([1]), np.array([2]))  # fmt: skip
    assert known.tolist() == [False, True] and spot[1] == 2


def test_repeated_gaps_show_on_other_days() -> None:
    rng = np.random.default_rng(6)
    home = rng.integers(0, 30, 2000)
    away = (home + rng.integers(1, 30, 2000)) % 30
    day, own, noise = np.repeat(np.arange(200), 10), rng.normal(0, 1, 30), rng.normal(0, 1, 2000)
    assert gaps.repeated(own[home] - own[away] + noise, home, away, day, 20) > 0.9
    assert abs(gaps.repeated(noise, home, away, day, 100)) < 0.3
