import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd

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
