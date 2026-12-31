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
