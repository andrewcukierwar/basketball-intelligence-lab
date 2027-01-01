import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import m15_epm_daily_extra as extra
import m15_epm_daily_inputs as inputs

GAME = 22_500_001
HOME, AWAY = list(range(2001, 2006)), list(range(3001, 3006))


def play(q: int, clock: str, person: int, team: int, home: int, away: int, **k: object) -> dict[str, object]:  # fmt: skip
    offense = HOME if q % 2 else AWAY
    seats = dict(zip(extra.SEATS, offense + (AWAY if q % 2 else HOME), strict=True))
    row: dict[str, object] = {
        "possession_number": q, "period": 1, "clock": clock, "person_id": person, "team_id": team,
        "points_total": 0, "score_home": str(home), "score_away": str(away), "event_type": "other",
        "shot_value": 0, "is_made_shot": False, "is_missed_shot": False, "is_free_throw": False,
        "ft_kind": None,
    }  # fmt: skip
    return row | seats | k


def write(tmp_path: Path, game: int = GAME, **k: object) -> Path:
    made = {"is_made_shot": True, "shot_value": 2, "points_total": 2}
    free = {"is_free_throw": True, "points_total": 1}
    plays = [
        play(1, "PT12M00.00S", 2001, 10, 2, 0, **made),
        play(2, "PT11M40.00S", 3001, 20, 2, 0, is_missed_shot=True, shot_value=3),
        play(3, "PT11M20.00S", 2002, 10, 3, 0, **free, ft_kind="technical"),
        play(3, "PT11M20.00S", 2003, 10, 4, 0, **free, ft_kind="shooting"),
        play(4, "PT11M00.00S", 3002, 20, 4, 3, **made | {"shot_value": 3, "points_total": 3}),
    ]
    d = pd.DataFrame(plays).assign(game_id=f"{game:010d}", order_index=range(len(plays)), **k)
    path = tmp_path / f"{game}.parquet"
    d.to_parquet(path)
    return path


def test_possessions_from_plays(tmp_path: Path) -> None:
    p = extra.panel([write(tmp_path)], [GAME])
    assert p["ot"].tolist() == [10, 20, 10, 20] and p["dt"].tolist() == [20, 10, 20, 10]
    # The technical free throw is nobody's possession
    assert p["Y"][:, 0].tolist() == [200, 0, 100, 300]
    np.testing.assert_allclose(p["Y"][:, 1], [200, 106.5, 76, 106.5])
    assert p["ctx"][:, 0].tolist() == [1, -1, 1, -1]
    # The margin before each possession, for the team that has it
    assert p["ctx"][:, 1].tolist() == [0, -2, 2, -3]
    np.testing.assert_allclose(np.bincount(p["idx"], p["base"]), 1)
    assert p["off"][0].tolist() == HOME and p["defn"][0].tolist() == AWAY


def test_a_game_with_an_unknown_player_on_the_floor_is_left_out(tmp_path: Path) -> None:
    other = GAME + 1
    files = [write(tmp_path), write(tmp_path, other, def_player_5=None)]
    assert set(extra.panel(files, [GAME, other])["gid"]) == {GAME}


def test_games_are_added_dropped_and_checked(tmp_path: Path) -> None:
    other = GAME + 1
    p = extra.panel([write(tmp_path), write(tmp_path, other)], [GAME, other])
    a, b = extra.without(p, [other]), extra.without(p, [GAME])
    assert set(b["gid"]) == {other} and b["idx"].min() == 0
    again = extra.extended(a, b)
    for k in p:
        np.testing.assert_array_equal(again[k], p[k])
    # Six points were scored without the technical one: fine; twenty: broken; a game not held: missing
    box = {GAME: 7.0, other: 20.0, GAME + 2: 200.0, GAME - 100_000: 200.0}
    assert extra.broken(p, box, 2025) == [other, GAME + 2]


def test_plus_minus_shows_who_was_on_the_floor(tmp_path: Path) -> None:
    p = extra.panel([write(tmp_path)], [GAME])
    who = [GAME * inputs.GAME + i for i in HOME + AWAY]
    right = pd.Series([0.0] * 10, index=who)
    assert extra.misplaced(p, right).loc[GAME] == 0
    right.iloc[0] = 5
    np.testing.assert_allclose(extra.misplaced(p, right).loc[GAME], 0.5)


def test_a_possession_belongs_to_the_five_who_decided_it(tmp_path: Path) -> None:
    sub = {extra.SEATS[0]: 2009}
    plays = [
        play(1, "PT12M00.00S", 2001, 10, 0, 0, is_missed_shot=True, shot_value=2),
        play(1, "PT11M50.00S", 2002, 10, 2, 0, is_made_shot=True, shot_value=2, points_total=2, **sub),
        play(3, "PT11M30.00S", 3001, 20, 2, 0),  # the foul, before the same man comes in
        play(3, "PT11M30.00S", 2003, 10, 3, 0, is_free_throw=True, points_total=1, ft_kind="shooting", **sub),
    ]  # fmt: skip
    path = tmp_path / "plays.parquet"
    pd.DataFrame(plays).assign(game_id=f"{GAME:010d}", order_index=range(4)).to_parquet(path)
    p = extra.panel([path], [GAME])
    assert p["off"][:, 0].tolist() == [2009, 2001] and p["base"].tolist() == [1, 1]
    assert p["split"].tolist() == [True, True]


def test_the_canonical_tables_say_who_decided(tmp_path: Path) -> None:
    p = extra.panel([write(tmp_path)], [GAME])
    # The first possession had two lineups, each credited with half
    fresh = [2009, *HOME[1:]]
    half = {k: np.concatenate([p[k][:1], p[k]]) for k in extra.LINES if k != "ft"}
    half["base"][:2], half["off"][1] = 0.5, fresh
    p |= half | {"ft": half["base"]}
    game = f"{GAME:010d}"
    ends = [2, 3, 4, 5]
    tables = {
        "event": {"game_id": game, "seq": range(1, 6), "period": 1, "elapsed_ms": range(5)},
        "possession": {"game_id": game, "possession_seq": range(4), "end_seq": ends, "status": "accepted",
                       "offense_team_id": ["10", "20", "10", "20"], "end_reason": "made_shot"},
        "score_allocation": {"game_id": [game], "possession_seq": [2], "seq": [4], "credited_stint_seq": [2],
                             "possession_reason": ["control_possession"]},
        "stint": {"game_id": game, "stint_seq": [1, 2], "start_seq": [1, 2], "home_lineup_id": ["a", "b"],
                  "away_lineup_id": "c"},
        "lineup": {"game_id": game, "lineup_id": ["a", "b", "c"], "team_id": ["10", "10", "20"],
                   "player_ids": [list(map(str, k)) for k in (HOME, fresh, AWAY)]},
    }  # fmt: skip
    for name, columns in tables.items():
        pd.DataFrame(columns).to_parquet(tmp_path / f"{name}.parquet")
    q = extra.decided(p, tmp_path)
    assert q["idx"].tolist() == [0, 1, 2, 3] and q["base"].tolist() == [1, 1, 1, 1]
    assert q["off"][0].tolist() == fresh and q["defn"][0].tolist() == AWAY
    assert q["off"][2].tolist() == HOME  # one lineup held the floor throughout


def test_an_and_one_is_two_possessions() -> None:
    # Basket; basket and free throw, made or missed; two free throws; turnover
    points, fta, ftm, empty = [2, 3, 2, 2, 0], [0, 1, 1, 2, 0], [0, 1, 0, 2, 0], [0, 0, 0, 0, 1]
    a, b, c, e = (np.array(k, float) for k in (points, fta, ftm, empty))
    shots = np.array([1, 1, 1, 0, 0.0])
    y = np.zeros((5, 7))
    y[:, 0], y[:, 4] = 100 * a, -110 * e
    y[:, 5], y[:, 6] = 110 * (shots + 0.44 * b + e - 1), 100 * (c - 1.1 * 0.44 * b)
    assert extra.and_ones(y).tolist() == [False, True, True, False, False]
    p = {"gid": np.arange(5), "Y": y, "idx": np.arange(5), "base": np.ones(5), "ft": np.ones(5)}
    split = np.array([True, True, False, False, False])
    old, new = extra.twice(p, split, 2005), extra.twice(p, split, 2018)
    assert old["idx"].tolist() == [0, 1, 2, 3, 4, 5, 6] and old["base"].sum() == 7
    assert old["Y"][:, 0].tolist() == [200, 150, 100, 200, 0, 150, 100]
    # Lately only the one during which somebody came in
    assert new["Y"][:, 0].tolist() == [200, 150, 200, 200, 0, 150]
