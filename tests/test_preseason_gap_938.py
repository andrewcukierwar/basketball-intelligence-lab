"""Preseason box scores from the unlicensed copy (#938)."""

from __future__ import annotations

from typing import Any

import pytest

from bil.data import preseason_gap_938 as gap


def _row(game: str, team: str, player: int, kind: str) -> dict[str, Any]:
    row: dict[str, Any] = dict.fromkeys(gap.FIELDS.values(), 1)
    return row | {
        "game_id": game, "team": team, "player_id": player, "season_type": kind, "minutes": 12.0,
    }  # fmt: skip


def _month() -> tuple[list[dict[str, Any]], dict[tuple[str, int], int]]:
    rows = [_row("0021900001", f"T{i}", i, "regular") for i in range(30)]
    return rows, {("0021900001", i): 100 + i for i in range(30)}


def test_only_nba_teams_preseason_games_are_kept() -> None:
    rows, known = _month()
    rows += [_row("0011900001", t, 7, "preseason") for t in ("T3", "ADL")]
    made = gap.lines(rows, gap.teams(rows, known), 2020)
    assert [(r["game_id"], r["team_id"], r["played_ms"]) for r in made] == [
        ("0011900001", 103, 720_000)
    ]


@pytest.mark.parametrize("problem", ["two ids", "a team missing"])
def test_teams_must_match_one_to_one(problem: str) -> None:
    rows, known = _month()
    if problem == "two ids":
        rows.append(_row("0021900001", "T3", 4, "regular"))
    else:
        rows.pop()
    with pytest.raises(ValueError, match="one to one"):
        gap.teams(rows, known)
