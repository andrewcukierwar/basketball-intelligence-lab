"""Pages of finished seasons (#926), on two made-up games."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
import pytest

from bil.site import library, profiles, scale, seasons, source

A, B = 1610612737, 1610612738
COUNTED = "fgm fga fg3m fg3a ftm fta reb ast stl blk tov pf".split()


def _logs(path: Path) -> None:
    """Players 7 and 8 play for A, 9 and 10 for B. The second game names no home team."""
    rows = [
        (game, day, team, home, who, minutes, points)
        for game, day, flags in (("0022500001", "2025-10-21", (True, False)),
                                 ("0022500002", "2025-10-23", (None, None)))
        for team, home, pair in zip((A, B), flags, ((7, 8), (9, 10)), strict=True)
        for who, minutes, points in zip(pair, (30.0, 10.0), (20, 5 if team == A else 1), strict=True)
    ]  # fmt: skip
    rows.append(("0012500001", "2025-10-05", A, True, 7, 30.0, 99))  # preseason
    with duckdb.connect() as db:
        db.execute("CREATE TABLE t (game_id VARCHAR, game_date DATE, team_id VARCHAR, home BOOLEAN, "
                   "player_id VARCHAR, min DOUBLE, pts INTEGER)")  # fmt: skip
        db.executemany("INSERT INTO t VALUES (?, ?, ?, ?, ?, ?, ?)", rows)
        extra = ", ".join(f"4 AS {k}" for k in COUNTED)
        rates = ", ".join(f"0.1 AS {k}" for k in ("usg_pct", "ast_pct", "oreb_pct", "dreb_pct"))
        db.execute(
            f"COPY (SELECT *, 60 AS poss, {extra}, {rates} FROM t) TO '{path}' (FORMAT parquet)"
        )


def _ratings(path: Path) -> None:
    with duckdb.connect() as db:
        db.execute(
            "COPY (SELECT DATE '2025-10-20' + CAST(d AS INTEGER) AS before_games_on, p AS player_id, "
            "(d + p - 7)::DOUBLE AS offense, 1.0::DOUBLE AS defense, (d + p - 6)::DOUBLE AS net, "
            "0.8::DOUBLE AS offense_sd, 0.6::DOUBLE AS defense_sd, 1.0::DOUBLE AS net_sd "
            "FROM (VALUES (1), (3), (400)) a(d), (VALUES (7), (8), (9), (10)) b(p) "
            f"WHERE NOT (p = 8 AND d = 1)) TO '{path}' (FORMAT parquet)"
        )


@pytest.fixture
def held(tmp_path: Path) -> seasons.Season:
    _logs(tmp_path / "logs.parquet")
    _ratings(tmp_path / "ratings.parquet")
    days, ratings = seasons.ratings(tmp_path / "ratings.parquet", 2025)
    past: dict[str, Any] = {f"z_{k}": np.zeros(1) for k in library.STYLE}
    past |= {"season": np.array([2025]), "player_id": np.array([9]), "age": np.array([25.0]),
             "net": np.array([1.0]), "name": np.array(["Nine"])}  # fmt: skip
    shelf = profiles.Library(past, {"player_id": np.array([], dtype=int)}, 2025)
    clubs = {A: {"abbreviation": "AAA", "name": "A"}, B: {"abbreviation": "BBB", "name": "B"}}
    return seasons.Season(2025, tmp_path / "logs.parquet", {7: "Seven", 8: "Eight", 9: "Nine"},
                          {7: "2000-02-01"}, {7: 78.0}, {7: "G"}, clubs, days, ratings, shelf, 0.03)  # fmt: skip


def test_a_season_ends_with_its_last_morning(held: seasons.Season) -> None:
    assert held.days == [date(2025, 10, 21), date(2025, 10, 23)]  # not the season after
    games, _, sums = seasons.happened(held)
    listed, people = seasons.players(held, sums)
    assert [p["name"] for p in listed] == ["Nine", "Eight", "Seven"]  # 10 has no name
    seven, eight = listed[2], listed[1]
    assert seven["net"] == round(scale.net(3.0, 1.0), 2)
    assert seven["projection"] == round(scale.net(1.0, 1.0), 2)
    assert eight["projection"] is None  # no rating on opening night
    assert (seven["games"], seven["minutes"]) == (2, 60)  # no preseason
    assert seven["war"] == round((scale.net(3.0, 1.0) + 1.5 * scale.EVEN) * 1.2 * 0.03, 2)
    assert people[7]["age"] == pytest.approx(26, abs=0.01) and people[7]["height"] == "6-6"
    assert people[9]["types"] and not people[7]["types"]  # too few minutes for a style
    [first, second] = games
    assert (first["home"], first["margin"], first["neutral"]) == (A, 4, False)
    assert (second["home"], second["neutral"]) == (A, True)
    lines = seasons.stat_lines(listed, sums)["players"]
    assert [p["id"] for p in lines] == [9, 7]  # 8 plays 10 minutes a game
    assert lines[1]["rates"]["pts"] * lines[1]["minutes"] / 36 == pytest.approx(20)
    moves = seasons.movers(held, [p | {"minutes": 500} for p in listed])
    assert moves["players"] == 2 and moves["up"][0]["change"] == pytest.approx(1.86)


def test_teams_have_their_results(held: seasons.Season) -> None:
    games, logs, sums = seasons.happened(held)
    listed, _ = seasons.players(held, sums)
    empty = {"seg_possession": np.zeros(0, int), "seg_share": np.zeros(0), "regular": np.ones(2, bool),
             "y_pp100": np.zeros(2), "game_code": np.array([1, 1]), "offense_team": np.array(["a", "b"]),
             "defense_team": np.array(["b", "a"]), "seg_offense": np.zeros((0, 5), int),
             "seg_defense": np.zeros((0, 5), int)}  # fmt: skip
    page = seasons.team_pages(held, listed, games, logs, empty)
    a = next(t for t in page["teams"] if t["abbreviation"] == "AAA")
    assert (a["wins"], a["losses"], a["margin"]) == (2, 0, 4.0)
    assert [g["where"] for g in a["games"]] == ["neutral", "home"]
    assert (page["games"], page["possession_games"]) == (2, 1)


def test_the_nearest_listing_gives_a_position() -> None:
    known = {2017: {1: "G", 2: "F"}, 2020: {1: "F"}, 2026: {1: "C"}}
    assert seasons.spots(known, 2019) == {1: "F", 2: "F"}


def test_a_season_without_ratings_is_an_error(tmp_path: Path) -> None:
    _ratings(tmp_path / "r.parquet")
    with pytest.raises(source.SourceError):
        seasons.ratings(tmp_path / "r.parquet", 2001)
