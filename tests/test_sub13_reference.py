"""Synthetic, label-free checks for the matched-minutes ten-arm comparator."""

from dataclasses import replace
from datetime import date
from pathlib import Path

import numpy as np
import pytest

from bil.evaluation import m12_reference as ref
from bil.evaluation import sub13_reference as replay
from bil.evaluation.m11_ratings import DailyRatings, RatingSnapshot
from bil.models.team_outcomes import Game, Projection


@pytest.fixture
def case(monkeypatch):
    days = date(2023, 11, 2), date(2023, 11, 3)
    schedule = [
        Game("002", 2023, days[1], False, "B", "A", ("A", "B"), None),
        Game("001", 2023, days[0], False, "A", "B", ("A", "B"), None),
    ]
    teams = {"A": dict.fromkeys(range(1, 6), 48.0), "B": dict.fromkeys(range(6, 11), 48.0)}
    minutes = {(gid, team): dict(rot) for gid in (1, 2) for team, rot in teams.items()}
    rows = {
        "game_id": np.array([1, 3, 2]),
        "season": np.full(3, 2023),
        "day": np.array([days[0].toordinal(), 0, days[1].toordinal()]),
        "playoff": np.array([False, True, False]),
        "ensemble_all_projected": np.full(3, 7.0),
    }
    coef = [7.0]
    heads, adapters = {}, {}
    for i, arm in enumerate(ref.ARMS, 1):
        snapshots = {}
        for j, day in enumerate(days):
            snapshots[2023, day] = RatingSnapshot(
                arm,
                arm,
                day,
                2023,
                np.arange(1, 11),
                np.array([i + j - 1.0] + [0.0] * 9),
                np.array([1.0] + [0.0] * 9),
                game_cold=-2.0,
            )
        adapters[arm] = DailyRatings(arm, arm, snapshots)
        raw = np.array([i, 0, -(i + 1)]) * 90.0 / 100.0
        heads[arm] = {"a": 2.0, "b": 3.0, "sigma": 13.0}
        rows[f"projected_{arm}"] = 2.0 + 3.0 * raw
        coef.append(float(i))
        rows["ensemble_all_projected"] += i * raw
    manifest = {
        "weights": {"members": {"all": list(ref.ARMS)}, "game_weights": {"all": coef}},
        "pace": 90.0,
        "heads": {"projected": heads},
        "input_hashes": {"freeze": "fake"},
    }
    fixture = ref.ReferenceFixture({}, rows, manifest)
    monkeypatch.setattr(ref, "read_fixture", lambda _: fixture)
    monkeypatch.setattr(replay, "load_extended_games_and_logs", lambda *_: (schedule, {}, {}))
    monkeypatch.setattr(
        replay, "project_minutes", lambda _, year, team, day: Projection(teams[team], 1, False, 0)
    )
    monkeypatch.setattr(replay, "checked_file", lambda *_: None)
    monkeypatch.setattr(replay, "read_json", lambda _: {})
    monkeypatch.setattr(ref, "historical_record", lambda *_: None)
    monkeypatch.setattr(ref, "verify_export_files", lambda *_: None)
    monkeypatch.setattr(ref, "_adapters", lambda *_: adapters)
    return minutes, fixture


def test_same_and_changed_minutes_use_all_raw_signals_and_frozen_game_cold(case):
    minutes, fixture = case
    original = replay.matched_reference(Path(), Path(), minutes)
    # Arm i has weight i and a home advantage of i on game 1, then -(i + 1) on game 2.
    weighted = sum(i * i for i in range(1, 11))
    total_weight = sum(range(1, 11))
    assert original == {1: 7.0 + 0.9 * weighted, 2: 7.0 - 0.9 * (weighted + total_weight)}
    # Replace half of one slot with an unrated player. The other game must be unchanged.
    minutes[1, "A"].update({1: 24.0, 99: 24.0})
    result = replay.matched_reference(Path(), Path(), minutes)
    assert result[1] == pytest.approx(7.0 + 0.9 * (weighted / 2 - total_weight))
    assert result[2] == original[2]
    assert "margin" not in fixture.games


@pytest.mark.parametrize("column", ["projected_arc", "ensemble_all_projected"])
def test_rejects_per_game_drift_even_with_unchanged_column_mean(case, column):
    minutes, fixture = case
    fixture.games[column][[0, 2]] += [0.1, -0.1]
    with pytest.raises(ValueError, match="pure39 per-game"):
        replay.matched_reference(Path(), Path(), minutes)


def test_rejects_schedule_and_member_drift(case):
    minutes, fixture = case
    fixture.games["day"][0] += 1
    with pytest.raises(ValueError, match="keys differ"):
        replay.matched_reference(Path(), Path(), minutes)
    fixture.games["day"][0] -= 1
    fixture.manifest["weights"]["members"]["all"].reverse()
    with pytest.raises(ValueError, match="registered order"):
        replay.matched_reference(Path(), Path(), minutes)


@pytest.mark.parametrize("replacement", [None, (3, "A"), (1, "X"), ("1", "A"), (1.0, "A")])
def test_rejects_missing_extra_or_mistyped_team_keys(case, replacement):
    minutes, _ = case
    rotation = minutes.pop((1, "A"))
    if replacement is not None:
        minutes[replacement] = rotation
    with pytest.raises(ValueError, match="team minutes|game IDs"):
        replay.matched_reference(Path(), Path(), minutes)


def test_rejects_extra_minutes(case):
    minutes, _ = case
    minutes[3, "A"] = minutes[1, "A"]
    with pytest.raises(ValueError, match="team minutes"):
        replay.matched_reference(Path(), Path(), minutes)


@pytest.mark.parametrize(
    "bad",
    [
        {},
        {1: 239.0},
        {1: 241.0, 2: -1.0},
        {1: np.nan},
        {1: np.inf},
        {1: 239, 2: True},
        {"1": 240.0},
    ],
)
def test_rejects_invalid_rotations(case, bad):
    minutes, _ = case
    minutes[2, "B"] = bad
    with pytest.raises(ValueError, match="player IDs|summing to 240"):
        replay.matched_reference(Path(), Path(), minutes)


def test_rejects_future_rating_even_if_values_match(case):
    minutes, _ = case
    adapter = ref._adapters(Path(), {}, [2023])[ref.ARMS[-1]]
    key = min(adapter.days)
    adapter.days[key] = replace(adapter.days[key], as_of_date=date(2024, 1, 1))
    with pytest.raises(ValueError, match="clock mismatch"):
        replay.matched_reference(Path(), Path(), minutes)
