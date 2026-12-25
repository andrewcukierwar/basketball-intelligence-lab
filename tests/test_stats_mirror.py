"""Tests of the pinned NBA Stats mirror tables (#936)."""

from __future__ import annotations

import pytest

from bil.data import stats_mirror as sm
from bil.data.stats_mirror import _minutes_ms


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("34:15", 2_055_000),
        ("0:07.5", 7_500),
        ("21", 1_260_000),
        ("", 0),
        (None, 0),
        ("0-45", None),
    ],
)
def test_minutes(text: str | None, expected: int | None) -> None:
    assert _minutes_ms(text) == expected


def test_unfilled_tracking_and_impossible_matchups_are_marked() -> None:
    def game(box: str, line: dict[str, object]) -> dict[str, object]:
        player = {"personId": 7, "firstName": "A", "familyName": "B", "statistics": line}
        return {box: {"homeTeam": {"teamId": 1, "players": [player]}, "awayTeam": None}}

    def track(distance: float) -> dict[str, object]:
        line = {"minutes": "30:00", "distance": distance, "touches": 5, "speedPercentage": 1}
        return game("boxScorePlayerTrack", line)

    (full,) = sm.tracking_rows("2027/0022600001.json", track(2.5))
    (blank,) = sm.tracking_rows("2027/0022600001.json", track(0.0))
    assert full["filled"] and full["played_ms"] == 1_800_000 and full["touches"] == 5
    assert not blank["filled"] and "speed_percentage" not in full

    def guarded(minutes: str) -> dict[str, object]:
        return game("boxScoreDefensive", {"matchupMinutes": minutes, "partialPossessions": 9.5})

    (good,) = sm.defense_rows("2026/0022500001.json", guarded("11:30"))
    (bad,) = sm.defense_rows("2027/0022600001.json", guarded("3403:35"))
    assert (
        good["plausible"] and good["matchup_ms"] == 690_000 and good["partial_possessions"] == 9.5
    )
    assert not bad["plausible"]


def test_season_dashboards_keep_totals_only() -> None:
    table = {
        "name": "HustleStatsPlayer",
        "headers": ["PLAYER_ID", "DEFLECTIONS"],
        "rowSet": [[7, 3]],
    }
    payload = {"resultSets": [table]}
    (row,) = sm.season_rows("2025/regular-season_totals.json", payload)
    assert row == {
        "season_end": 2025,
        "season_type": "regular-season",
        "player_id": 7,
        "deflections": 3,
    }
    assert not list(sm.season_rows("2025/regular-season_pergame.json", payload))


def test_the_schedule_dates_games_by_the_eastern_day() -> None:
    teams = {"homeTeam": {"teamId": 1}, "awayTeam": {"teamId": 2}}
    game = {"gameId": "0012500008", "gameDateEst": "2025-10-02T00:00:00Z",
            "gameDateTimeUTC": "2025-10-03T01:00:00Z", "gameStatus": 3, **teams}  # fmt: skip
    payload = {"leagueSchedule": {"gameDates": [{"games": []}, {"games": [game]}]}}
    [row] = sm.schedule_rows("2026.json", payload)
    assert (row["game_id"], row["season_end"], row["game_date"]) == ("0012500008", 2026, "2025-10-02")  # noqa: E501  # fmt: skip
