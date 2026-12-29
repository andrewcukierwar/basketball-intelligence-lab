"""The player-game table of the skills challenger (#1031)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import duckdb
import numpy as np
import pyarrow as pa  # type: ignore[import-untyped]
import pytest

from bil.data import player_games as pg
from bil.data.stats_mirror import matchup_rows

HOME, AWAY = 1, 2
TEAMS = {HOME: range(101, 106), AWAY: range(201, 206)}
DAYS = ("2026-01-01", "2026-01-03", "2026-01-05")


def world(
    *, pair_poss: float = 20.0, shots: dict[tuple[int, int], int] | None = None, touches: int = 80
) -> duckdb.DuckDBPyConnection:
    """Three games of the same ten players. The first game has unknown lineups."""
    logs: list[dict[str, Any]] = []
    floor, track, effort, pairs = [], [], [], []
    for game, day in enumerate(DAYS, 1):
        for team, players in TEAMS.items():
            for p in players:
                fga = (shots or {}).get((game, p), 10)
                logs.append(
                    {"season_end": 2026, "game_date": day, "game_id": game, "team_id": team,
                     "player_id": p, "home": team == HOME, "is_playoffs": False, "m": 48.0, "pts": 0.0,
                     "fg3a": 4, "fg3m": 1, "fga": fga, "fgm": 4, "ftm": 2, "fta": 5, "oreb": 2,
                     "dreb": 6, "tov": 3, "ast": 5, "stl": 1, "blk": 1, "pf": 2}
                )  # fmt: skip
                if game > 1:
                    floor.append({"season_end": 2026, "game_id": game, "player_id": p,
                                  "off_poss": 100.0, "def_poss": 100.0})  # fmt: skip
                track.append(
                    {"game_id": game, "player_id": p, "distance": 3.0, "touches": touches, "passes": 60,
                     "second_assists": 0, "oreb_chances": 1, "dreb_chances": 9, "rim_fgm": 2,
                     "rim_fga": 5}
                )  # fmt: skip
                effort.append(
                    {"game_id": game, "player_id": p, "contested_shots": 4.0, "deflections": 0.0,
                     "screen_assists": 1.0, "box_outs": None}
                )  # fmt: skip
        for off, others in ((HOME, TEAMS[AWAY]), (AWAY, TEAMS[HOME])):
            pairs += [
                {"season_end": 2026, "game_id": game, "off_player_id": o, "def_player_id": d,
                 "possessions": pair_poss, "field_goals_attempted": 3, "field_goals_made": 2,
                 "threes_attempted": 1, "threes_made": 1, "turnovers": 1}
                for o in TEAMS[off] for d in others
            ]  # fmt: skip
    db = duckdb.connect()
    for name, rows in (("logs", logs), ("floor", floor), ("track", track), ("effort", effort),
                       ("pairs", pairs)):  # fmt: skip
        db.register("rows", pa.Table.from_pylist(rows))
        dated = " REPLACE (game_date::DATE AS game_date)" if name == "logs" else ""
        types = " REPLACE (box_outs::DOUBLE AS box_outs)" if name == "effort" else ""
        db.execute(f"CREATE TABLE {name} AS SELECT *{dated}{types} FROM rows")
        db.unregister("rows")
    return db


def one(db: duckdb.DuckDBPyConnection, columns: str, game: int = 2, player: int = 101) -> Any:
    return db.execute(
        f"SELECT {columns} FROM player_games WHERE game_id = {game} AND player_id = {player}"
    ).fetchall()[0]


def test_counts_and_opportunities() -> None:
    db = world()
    pg.assemble(db)
    assert db.execute("SELECT count(*) FROM player_games").fetchall() == [(30,)]
    assert one(db, "n_two_rate, d_two_rate, n_two_pct, d_two_pct") == (6, 100, 3, 6)
    # Blocks are measured against the twos of the other team while he plays: all 48 minutes here
    assert one(db, "n_blocks, d_blocks") == (1, 30)
    # Five opponents, 20 possessions each
    assert one(db, "n_guarded_two_pct, d_guarded_two_pct, d_guarded_usage") == (5, 10, 100)


def test_every_stat_reads_a_known_source() -> None:
    db = world()
    pg.assemble(db)
    held = {r[0] for r in db.execute("DESCRIBE player_games").fetchall()}
    assert {f"{k}_{s}" for s in pg.STATS for k in "nd"} <= held
    assert len(pg.STATS) == 30


def test_not_recorded_is_null_and_a_real_zero_stays() -> None:
    db = world()
    pg.assemble(db)
    assert one(db, "n_box_outs, d_box_outs") == (None, None)
    assert one(db, "n_deflections, d_deflections") == (0, 100)


def test_a_partly_recorded_game_is_null_only_where_it_failed() -> None:
    db = world(touches=20)
    pg.assemble(db)
    assert one(db, "n_touches, d_touches, n_passes") == (None, None, 60)


def test_a_player_the_cameras_missed_is_null() -> None:
    db = world()
    db.execute("UPDATE track SET touches = 0, distance = 0 WHERE player_id = 101")
    pg.assemble(db)
    assert one(db, "n_touches, n_rim_defended") == (None, None)
    assert one(db, "n_touches", player=102) == (80,)


def test_rebounds_never_exceed_chances() -> None:
    db = world()
    pg.assemble(db)
    assert one(db, "n_oreb_won, d_oreb_won, d_dreb_won, chances_raised") == (2, 2, 9, True)


def test_possessions_are_estimated_only_without_lineups() -> None:
    db = world()
    pg.assemble(db)
    assert one(db, "measured, off_poss") == (True, 100)
    # 10 shots, 5 free throws, 2 offensive rebounds and 3 turnovers for each of five players
    estimate = pg.COUNTED * 5 * (10 + 0.44 * 5 - 2 + 3)
    measured, possessions = one(db, "measured, off_poss", game=1)
    assert not measured
    assert possessions == pytest.approx(estimate)


@pytest.mark.parametrize(
    ("pair", "expected"), [(20.0, 100), (40.0, 100), (60.0, None), (5.0, None)]
)
def test_doubled_matchups_are_halved_and_impossible_ones_dropped(
    pair: float, expected: float | None
) -> None:
    db = world(pair_poss=pair)
    pg.assemble(db)
    poss, twos = one(db, "d_guarded_usage, d_guarded_two_pct")
    assert poss == (None if expected is None else pytest.approx(expected))
    # The shots of a doubled game are counted once already
    assert twos == (None if expected is None else 10)


def test_guarded_usage_knows_only_earlier_games() -> None:
    base, later = world(), world(shots={(2, 201): 40, (3, 201): 40})
    for db in (base, later):
        pg.assemble(db)
    usage = "n_guarded_usage"
    assert one(base, usage, game=2) == one(later, usage, game=2)
    assert one(base, usage, game=3)[0] < one(later, usage, game=3)[0]


def test_later_games_change_no_earlier_row() -> None:
    base, later = world(), world()
    later.execute("UPDATE logs SET fga = 30, tov = 9, oreb = 7 WHERE game_id = 3")
    later.execute("UPDATE track SET touches = 1, rim_fga = 40 WHERE game_id = 3")
    later.execute("UPDATE effort SET deflections = 9 WHERE game_id = 3")
    later.execute("UPDATE pairs SET possessions = 1, turnovers = 7 WHERE game_id = 3")
    later.execute("UPDATE floor SET off_poss = 50 WHERE game_id = 3")
    rows = []
    for db in (base, later):
        pg.assemble(db)
        rows.append(
            db.execute("FROM player_games WHERE game_id < 3 ORDER BY game_id, player_id").fetchall()
        )
    assert rows[0] == rows[1]


def test_a_new_layout_stops_the_build() -> None:
    db = duckdb.connect()
    db.execute("CREATE TABLE tracking AS SELECT true AS filled, 5 AS touches, NULL::INT AS passes")
    pg._need(db, "tracking", ["touches"], "filled")
    with pytest.raises(pg.PlayerGamesError, match="has no"):
        pg._need(db, "tracking", ["touches", "distance"], "filled")
    with pytest.raises(pg.PlayerGamesError, match="1 rows lack"):
        pg._need(db, "tracking", ["touches", "passes"], "filled")


def test_gaps_name_the_games_a_source_lacks() -> None:
    db = world()
    db.execute("DELETE FROM effort WHERE game_id = 2")
    pg.assemble(db)
    db.execute("""CREATE TABLE schedule AS SELECT * FROM (VALUES
        ('0022500001', 2026, '2026-01-04', 3), ('0022500002', 2026, '2026-01-06', 3),
        ('0062500001', 2026, '2026-01-04', 3), ('0022500003', 2026, '2026-01-04', 1))
        t(game_id, season_end, game_date, status)""")
    # The estimated possessions of game 1 are too few for its matchups, so those are dropped
    assert pg.gaps(db, 2026) == {
        "box_scores": [22500001], "possessions": [1], "tracking": [], "hustle": [2], "matchups": [1],
    }  # fmt: skip


def test_a_source_that_ends_during_the_season_stops_the_build() -> None:
    db = duckdb.connect()
    db.execute("""CREATE TABLE player_games AS SELECT 2026 AS season_end, i AS game_id,
        DATE '2026-01-01' + (i // 10)::INT AS game_date FROM range(100) t(i)""")
    pg.stop_if_broken(db, 2026, {"tracking": [*range(60), *range(85, 100)]})
    with pytest.raises(pg.PlayerGamesError, match="tracking lacks most"):
        pg.stop_if_broken(db, 2026, {"hustle": [], "tracking": list(range(84, 100))})
    db.execute("DELETE FROM player_games WHERE game_id >= 29")
    pg.stop_if_broken(db, 2026, {"tracking": list(range(29))})


def test_more_makes_than_attempts_stop_the_build() -> None:
    db = world()
    db.execute("UPDATE logs SET ftm = 9 WHERE game_id = 2 AND player_id = 101")
    with pytest.raises(pg.PlayerGamesError, match="ft_pct"):
        pg.assemble(db)


def panel(path: Path, share: list[float]) -> Path:
    lineup = np.arange(1, 6)
    np.savez(
        path, gid=np.array([7, 7]), idx=np.array([0, 0, 1]), base=np.array(share),
        off=np.stack([lineup, lineup + 1, lineup + 10]), defn=np.stack([lineup + 10, lineup + 10, lineup]),
    )  # fmt: skip
    return path


def test_possessions_split_between_lineups(tmp_path: Path) -> None:
    rows = pg.possessions(panel(tmp_path / "a.npz", [0.25, 0.75, 1.0]), 2026).to_pylist()
    got = {r["player_id"]: (r["off_poss"], r["def_poss"]) for r in rows}
    assert got[1] == (0.25, 1.0)  # off for the second lineup of the first possession
    assert got[2] == (1.0, 1.0)
    assert got[6] == (0.75, 0.0)
    assert got[11] == (1.0, 1.0)
    with pytest.raises(pg.PlayerGamesError, match="add up"):
        pg.possessions(panel(tmp_path / "b.npz", [0.25, 0.25, 1.0]), 2026)


def matchup(**changed: Any) -> dict[str, Any]:
    line: dict[str, Any] = {
        "partialPossessions": 2.2, "switchesOn": 0, "matchupFieldGoalsMade": 1,
        "matchupFieldGoalsAttempted": 3, "matchupThreePointersMade": 0,
        "matchupThreePointersAttempted": 1, "matchupFreeThrowsAttempted": 0, "matchupAssists": 0,
        "matchupTurnovers": 1, "matchupBlocks": 0, "shootingFouls": 0,
    }  # fmt: skip
    line |= changed
    player = {"personId": 101, "matchups": [{"personId": 201, "statistics": line}]}
    return {
        "boxScoreMatchups": {
            "homeTeam": {"teamId": 1, "players": [player]}, "awayTeam": {"teamId": 2, "players": []},
        }
    }  # fmt: skip


def test_matchup_rows_name_scorer_and_defender() -> None:
    (row,) = matchup_rows("2027/0022600001.json", matchup())
    assert (row["off_player_id"], row["def_player_id"]) == (101, 201)
    assert (row["off_team_id"], row["def_team_id"], row["season_end"]) == (1, 2, 2027)
    assert (row["possessions"], row["field_goals_attempted"], row["turnovers"]) == (2.2, 3, 1)


def test_matchup_rows_stop_on_a_missing_field_and_skip_empty_games() -> None:
    broken = matchup()
    line = broken["boxScoreMatchups"]["homeTeam"]["players"][0]["matchups"][0]["statistics"]
    del line["matchupTurnovers"]
    with pytest.raises(KeyError):
        list(matchup_rows("2027/0022600001.json", broken))
    assert list(matchup_rows("2017/0021600001.json", {"boxScoreMatchups": None})) == []
