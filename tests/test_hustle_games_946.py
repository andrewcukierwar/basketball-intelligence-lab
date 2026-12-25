"""Hustle box scores by game (#946)."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import duckdb
import pytest

from bil.data import hustle_games_946 as hg
from bil.data import stats_mirror as sm

ZERO = dict.fromkeys((c for c in hg.COLUMNS if c != "pts"), 0)


def feed(game: str, player: int, team: int = 1, **values: int) -> dict[str, Any]:
    return {"game_id": game, "season_end": 2019, "team_id": team, "player_id": player, "played_ms": 600_000,
            "pts": 2, **ZERO, **values}  # fmt: skip


def table(db: duckdb.DuckDBPyConnection, name: str, rows: list[dict[str, Any]]) -> None:
    names = list(rows[0])
    lines = ", ".join(
        "(" + ", ".join("NULL" if r[n] is None else repr(r[n]) for n in names) + ")" for r in rows
    )
    db.execute(f"CREATE TABLE {name} AS SELECT * FROM (VALUES {lines}) t({', '.join(names)})")


FULL = {"contested_shots": 3, "contested_shots_2pt": 3, "deflections": 1, "screen_assists": 1, "screen_ast_pts": 2,
        "loose_balls_recovered": 1, "off_loose_balls_recovered": 1, "box_outs": 2, "def_boxouts": 2}  # fmt: skip


@pytest.fixture
def db() -> Iterator[duckdb.DuckDBPyConnection]:
    with duckdb.connect() as db:
        # Game a has everything; in game b only deflections and a loose ball without its kind
        table(db, "hustle", [feed("0021800001", 7, **FULL), feed("0021800002", 7, deflections=2, loose_balls_recovered=1),
                             feed("0021800002", 8, team=2, deflections=1)])  # fmt: skip
        played = [("0021800001", 7, 1, 600_000), ("0021800001", 9, 2, 90_000), ("0021800001", 5, 2, 0),
                  ("0021800002", 7, 1, 600_000), ("0021800002", 8, 2, 600_000)]  # fmt: skip
        table(db, "box", [{"game_id": g, "player_id": p, "team_id": t, "points": 2, "played_ms": ms, "blocks": 0,
                           "steals": 0} for g, p, t, ms in played])  # fmt: skip
        table(db, "schedule", [{"game_id": g, "game_date": "2018-10-16", "home_team_id": 1, "away_team_id": 2}
                               for g in ("0021800001", "0021800002")])  # fmt: skip
        yield db


def test_no_row_is_zero_and_an_empty_category_is_unknown(db: duckdb.DuckDBPyConnection) -> None:
    hg.prepare(db, "hustle", "box", "schedule")
    got = {
        (g[-1], p): rest
        for g, p, *rest in db.execute(
            "SELECT game_id, person_id, hus_no_row, hus_deflections, hus_contested_shots, hus_charges_drawn,"
            " hus_loose_balls_recovered_total, hus_loose_balls_recovered_offensive, hus_box_outs, is_home,"
            " opponent_team_id FROM filled"
        ).fetchall()
    }
    assert got == {
        ("1", 7): [False, 1, 3, 0, 1, 1, 2, True, 2],
        ("1", 9): [True, 0, 0, 0, 0, 0, 0, False, 1],  # played, but had no event
        ("2", 7): [False, 2, None, None, 1, None, None, True, 2],
        ("2", 8): [False, 1, None, None, 0, None, None, False, 1],
    }
    told = hg.reconcile(db, "hustle", "box")
    assert (told["games_not_in_table"], told["minutes_differ"], told["points_differ"]) == (0, 0, 0)
    assert told["rows_without_feed_row"] == 1


def tracking(
    db: duckdb.DuckDBPyConnection, received: str | None = None, people: tuple[int, ...] = (7, 9, 5)
) -> None:  # noqa: E501
    hus = {f"hus_{n}": None for n in ("seconds", *hg.COLUMNS.values(), "comment", "sha256")}
    table(db, "tracking", [{"game_id": "0021800001", "person_id": p, "team_id": 1 if p == 7 else 2, "trk_seconds": 600,
                            **hus, "hus_received_utc": received} for p in people])  # fmt: skip


def test_merging_fills_the_tracking_rows_and_adds_games_without_tracking(
    db: duckdb.DuckDBPyConnection,
) -> None:  # noqa: E501
    hg.prepare(db, "hustle", "box", "schedule")
    tracking(db)
    hg.merge(db, "tracking")
    got = db.execute(
        "SELECT game_id[-1:], person_id, trk_seconds, hus_deflections, hus_no_row, hus_received_utc"
        " FROM merged ORDER BY ALL"
    ).fetchall()
    assert got == [
        ("1", 5, 600, None, None, None),  # did not play
        ("1", 7, 600, 1.0, False, None),
        ("1", 9, 600, 0.0, True, None),
        ("2", 7, None, 2.0, False, None),
        ("2", 8, None, 1.0, False, None),
    ]


def test_merging_leaves_every_other_column_as_it_was(db: duckdb.DuckDBPyConnection) -> None:
    hg.prepare(db, "hustle", "box", "schedule")
    tracking(db)
    hg.merge(db, "tracking")
    others = "game_id, person_id, team_id, trk_seconds, hus_comment, hus_sha256, hus_received_utc"
    changed = db.execute(
        f"SELECT {others} FROM tracking EXCEPT ALL SELECT {others} FROM merged"
    ).fetchall()
    assert changed == []


def test_merging_refuses_what_does_not_fit(db: duckdb.DuckDBPyConnection) -> None:
    hg.prepare(db, "hustle", "box", "schedule")
    tracking(db, people=(7,))
    with pytest.raises(hg.HustleError, match="1 players of tracked games"):
        hg.merge(db, "tracking")
    db.execute("DROP TABLE tracking; DROP TABLE merged")
    tracking(db, received="2026-12-25T00:00:00Z")
    with pytest.raises(hg.HustleError, match="already"):
        hg.merge(db, "tracking")


def test_the_largest_difference_to_a_seasons_totals_is_told(db: duckdb.DuckDBPyConnection) -> None:
    total = ZERO | FULL | {"deflections": 4, "loose_balls_recovered": 2}
    table(
        db,
        "season",
        [{"season_end": 2019, "season_type": "regular-season", "player_id": 7, **total}],
    )
    got = hg.season_check(db, "hustle", "season")
    assert got == {"2019 regular-season": ["deflections", 0.25]}


def test_a_file_gives_its_players_and_must_hold_its_own_game() -> None:
    head = ["GAME_ID", "TEAM_ID", "PLAYER_ID", "MINUTES", *sm.HUSTLE]
    line = ["0021800001", 1, 7, "10:30", *([1.0] * len(sm.HUSTLE))]
    sets = [{"name": "TeamStats", "headers": ["GAME_ID"], "rowSet": [["x"]]},
            {"name": "PlayerStats", "headers": head, "rowSet": [line]}]  # fmt: skip
    (row,) = sm.hustle_rows("2019/0021800001.json", {"resultSets": sets})
    assert (row["played_ms"], row["deflections"], row["season_end"]) == (630_000, 1, 2019)
    with pytest.raises(sm.MirrorError, match="holds game"):
        list(sm.hustle_rows("2019/0021800002.json", {"resultSets": sets}))


def test_a_listed_player_without_a_second_stays_and_a_lost_row_shows() -> None:
    with duckdb.connect() as db:
        table(
            db, "hustle", [feed("0021800001", 7, **FULL), feed("0021800001", 5, team=2, box_outs=1)]
        )
        table(db, "box", [{"game_id": "0021800001", "player_id": p, "team_id": t, "points": 2, "played_ms": ms,
                           "blocks": 0, "steals": 0} for p, t, ms in ((7, 1, 600_000), (5, 2, 0), (6, 2, 0))])  # fmt: skip
        table(db, "schedule", [{"game_id": "0021800001", "game_date": "2018-10-16", "home_team_id": 1, "away_team_id": 2}])  # noqa: E501  # fmt: skip
        hg.prepare(db, "hustle", "box", "schedule")
        got = db.execute(
            "SELECT person_id, hus_seconds, hus_box_outs, hus_no_row FROM filled ORDER BY 1"
        ).fetchall()
        assert got == [(5, 0, 1.0, False), (7, 600, 2.0, False)]  # 6 did not play


@pytest.mark.parametrize(
    ("season", "lacking", "loose", "outs"),
    [
        (2026, {}, 0.0, 0.0),  # rare by now: a true 0
        (2019, {}, None, None),
        (2026, {"deflections": 0}, None, None),  # something failed that night
    ],
)
def test_a_rare_category_can_be_a_true_zero(
    season: int, lacking: dict[str, int], loose: float | None, outs: float | None
) -> None:  # noqa: E501
    values = {"contested_shots": 3, "deflections": 2, "screen_assists": 1} | lacking
    with duckdb.connect() as db:
        table(db, "hustle", [feed("0021800001", 7, **values) | {"season_end": season}])
        table(db, "box", [{"game_id": "0021800001", "player_id": 7, "team_id": 1, "points": 2, "played_ms": 600_000,
                           "blocks": 0, "steals": 0}])  # fmt: skip
        table(db, "schedule", [{"game_id": "0021800001", "game_date": "2018-10-16", "home_team_id": 1, "away_team_id": 2}])  # noqa: E501  # fmt: skip
        hg.prepare(db, "hustle", "box", "schedule")
        got = db.execute(
            "SELECT hus_loose_balls_recovered_total, hus_box_outs, hus_charges_drawn FROM filled"
        ).fetchall()  # noqa: E501
        assert got == [(loose, outs, 0.0)]
