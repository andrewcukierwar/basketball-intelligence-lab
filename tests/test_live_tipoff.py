"""Forecasts with announced starting fives: what is accepted, learned and kept (#915)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from bil.evaluation.sub13_baseline import Forecast
from bil.live import tipoff as t

HOME, AWAY = "1610612737", "1610612738"
GAME = "0022600423"
TIP = datetime(2026, 12, 24, 0, 0, tzinfo=UTC)
NOW = TIP - timedelta(minutes=20)
FIVES = {HOME: [1, 2, 3, 4, 5], AWAY: [11, 12, 13, 14, 15]}
SLATE = [{"game_id": GAME, "home": HOME, "away": AWAY, "tip": TIP.isoformat()}]


def lineups(folder: Path, games: Any, observed: datetime = NOW, inactive: Any = None) -> t.Lineups:
    folder.mkdir(exist_ok=True)
    path = folder / "2026-12-23.json"
    body: dict[str, Any] = {
        "observed_utc": observed.isoformat(),
        "source": "test",
        "games": games,
    }
    if inactive is not None:
        body["inactive"] = inactive
    path.write_text(json.dumps(body))
    return t.Lineups.read(path)


@pytest.mark.parametrize(
    "sent",
    [
        None, {}, {HOME: [1, 2, 3, 4, 5]}, {**FIVES, AWAY: [11, 12, 13, 14]},
        {**FIVES, AWAY: [11, 12, 13, 14, 14]}, {**FIVES, AWAY: [1, 12, 13, 14, 15]},
        {**FIVES, "1610612739": [21, 22, 23, 24, 25]}, {**FIVES, AWAY: ["x", 12, 13, 14, 15]},
        [1, 2], "five", {**FIVES, HOME: "12345"}, {**FIVES, HOME: [0, 2, 3, 4, 5]},
        {**FIVES, HOME: [True, 2, 3, 4, 5]}, {**FIVES, HOME: [1.5, 2, 3, 4, 5]},
    ],
)  # fmt: skip
def test_anything_but_two_fives_is_refused(sent: Any) -> None:
    assert t.fives(sent, HOME, AWAY) is None


def test_two_fives_are_taken() -> None:
    assert t.fives(FIVES, HOME, AWAY) == {k: tuple(v) for k, v in FIVES.items()}


def test_only_games_about_to_start_are_forecast(tmp_path: Path) -> None:
    sent = lineups(tmp_path, {GAME: FIVES})
    assert t.usable(SLATE, sent, NOW)[0].keys() == {GAME}
    late = [{**SLATE[0], "tip": (NOW + timedelta(hours=2)).isoformat()}]
    assert t.usable(late, sent, NOW) == ({}, {GAME: "it is too early"})
    begun = [{**SLATE[0], "tip": NOW.isoformat()}]
    assert t.usable(begun, sent, NOW) == ({}, {GAME: "it has started"})
    assert t.usable(SLATE, lineups(tmp_path, {}), NOW)[1] == {
        GAME: "no five starters for both teams"
    }


@pytest.mark.parametrize("age", [timedelta(minutes=21), timedelta(minutes=-1)])
def test_old_or_future_lineups_are_refused(tmp_path: Path, age: timedelta) -> None:
    with pytest.raises(t.TipoffError, match="observed at"):
        t.usable(SLATE, lineups(tmp_path, {GAME: FIVES}, NOW - age), NOW)


def test_a_broken_file_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "x.json"
    for text in ("", "[]", "{}", '{"observed_utc": "2026-12-23", "source": "s", "games": {}}'):
        path.write_text(text)
        with pytest.raises(t.TipoffError):
            t.Lineups.read(path)
    with pytest.raises(t.TipoffError):
        t.Lineups.read(tmp_path / "missing.json")


def panel(days: list[int], bench: int | None = None) -> dict[str, Any]:
    """One game a day. Later possessions, listed first, bring in player 6 and take out 1."""
    n = len(days)
    first = np.array([[1, 2, 3, 4, 5]] * n)
    if bench is not None:
        first[bench] = [2, 3, 4, 5, 6]
    later = np.array([[2, 3, 4, 5, 6]] * n)
    other = np.tile([11, 12, 13, 14, 15], (2 * n, 1))
    return {
        "known_ord": np.repeat(days, 2), "game_code": np.repeat(np.arange(n) + 100, 2),
        "regular": np.ones(2 * n, bool), "possession_seq": np.tile([9, 1], n),
        "offense_team": np.repeat(HOME, 2 * n), "defense_team": np.repeat(AWAY, 2 * n),
        "seg_possession": np.arange(2 * n),
        "seg_offense": np.stack([later, first], 1).reshape(-1, 5), "seg_defense": other,
    }  # fmt: skip


def test_the_first_possession_names_the_starters() -> None:
    games = t.started(panel([10, 11]), before=11)
    assert [(d, g, team) for d, g, team, *_ in games] == [(10, 100, HOME), (10, 100, AWAY)]
    assert games[0][3:] == ({1, 2, 3, 4, 5}, {1, 2, 3, 4, 5, 6})


def test_the_odds_come_from_games_before_the_day(tmp_path: Path) -> None:
    path = tmp_path / "2026-27.npz"
    np.savez(path, **panel([10, 11, 12, 13], bench=3))
    minutes = {(100 + i, HOME): {1: 34.0, 6: 10.0} for i in range(4)}
    before, after = (t.taught([path], minutes, date.fromordinal(d)) for d in (13, 14))
    assert (before.played, before.left_off) == (3, 6)
    assert after.left_off == 7 and after.played == 3  # the regular starter never came in


@dataclass(frozen=True)
class Shared:
    minutes: dict[tuple[int, str], dict[int, float]]


@pytest.fixture
def live(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """One finished pass, and a model whose margin is player 1's minutes."""
    folder = tmp_path / "runs/pass"
    (folder / t.PANELS).mkdir(parents=True)
    (folder / "season/extension.json").write_text(json.dumps({"slate": {"games": SLATE}}))
    (folder / "done.json").write_text(json.dumps({"no_games": False}))
    (folder / "shared.pkl").write_bytes(b"shared")
    np.savez(folder / t.PANELS / "2026-27.npz", **panel([10, 11, 12, 13]))
    minutes = {(int(GAME), HOME): {1: 40.0, 2: 200.0}, (int(GAME), AWAY): {11: 240.0}}
    shared = Shared(minutes | {(100 + i, HOME): {1: 34.0} for i in range(4)})
    monkeypatch.setattr(t, "newest_pass", lambda *_: (folder, folder))
    monkeypatch.setattr(t.live, "load", lambda p: shared if p.name == "shared.pkl" else None)

    def refresh(_: Any, s: Shared) -> Any:
        return {"m": {int(GAME): Forecast(s.minutes[int(GAME), HOME][1], 0.5)}}

    monkeypatch.setattr(t.joint, "refresh", refresh)
    config = SimpleNamespace(model="m", output=tmp_path)
    return SimpleNamespace(config=config, lineups=tmp_path / "lineups", shared=shared)


def test_a_receipt_holds_both_forecasts_and_is_written_once(live: SimpleNamespace) -> None:
    lineups(live.lineups, {GAME: {**FIVES, HOME: [2, 3, 4, 5, 6]}})
    before = json.dumps({str(k): v for k, v in live.shared.minutes.items()})
    found = t.run(live.config, live.lineups, NOW, lambda: NOW + timedelta(minutes=1))
    (name,) = found["written"]
    path = live.config.output / "tipoff/2026-12-23" / name
    row = json.loads(path.read_text())
    assert row["t30"]["margin"] == 40 and row["tipoff"]["margin"] < 40  # left off the five
    assert sum(row["minutes"][HOME].values()) == pytest.approx(240, abs=0.01)
    assert row["fives"][HOME] == [2, 3, 4, 5, 6]
    assert datetime.fromisoformat(row["made_utc"]) < TIP
    assert json.dumps({str(k): v for k, v in live.shared.minutes.items()}) == before
    again = t.run(live.config, live.lineups, NOW, lambda: NOW + timedelta(minutes=2))
    assert again["written"] == [] and len(list(path.parent.iterdir())) == 1


def test_fives_that_change_back_are_written_again(live: SimpleNamespace) -> None:
    for minute, first in enumerate((1, 6, 1)):
        lineups(live.lineups, {GAME: {**FIVES, HOME: [first, 2, 3, 4, 5]}})
        at = NOW + timedelta(minutes=minute)
        assert len(t.run(live.config, live.lineups, at, lambda at=at: at)["written"]) == 1
    last = max((live.config.output / "tipoff/2026-12-23").iterdir())
    assert json.loads(last.read_text())["fives"][HOME] == [1, 2, 3, 4, 5]


def test_a_forecast_that_is_ready_after_tip_is_dropped(live: SimpleNamespace) -> None:
    lineups(live.lineups, {GAME: FIVES})
    times = iter([*[TIP - timedelta(seconds=1)] * 2, TIP])  # tip comes while the receipt is written
    found = t.run(live.config, live.lineups, NOW, lambda: next(times))
    assert found["written"] == [] and GAME in found["skipped"]
    assert list((live.config.output / "tipoff/2026-12-23").iterdir()) == []


def test_no_usable_game_costs_nothing(
    live: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    lineups(live.lineups, {GAME: {HOME: [1, 2, 3, 4, 5]}})
    monkeypatch.setattr(t.live, "load", lambda _: pytest.fail("the pass was loaded"))
    assert t.run(live.config, live.lineups, NOW)["written"] == []
    live.config.model = "v10"
    with pytest.raises(t.TipoffError, match="v10"):
        t.run(live.config, live.lineups, NOW)


def test_lineups_that_grow_old_while_forecasting_are_dropped(live: SimpleNamespace) -> None:
    lineups(live.lineups, {GAME: FIVES}, NOW - t.FRESH + timedelta(seconds=5))
    found = t.run(live.config, live.lineups, NOW, lambda: NOW + timedelta(seconds=14))
    assert found["written"] == [] and "old" in found["skipped"][GAME]


def test_a_quiet_day_differs_from_a_damaged_pass(live: SimpleNamespace) -> None:
    lineups(live.lineups, {GAME: FIVES})
    (live.config.output / "runs/pass/season/extension.json").unlink()
    with pytest.raises(t.TipoffError, match="cannot be read"):
        t.run(live.config, live.lineups, NOW)
    (live.config.output / "runs/pass/done.json").write_text(json.dumps({"no_games": True}))
    assert t.run(live.config, live.lineups, NOW) == {"written": [], "skipped": {}}


def test_a_forecast_known_to_be_late_writes_nothing(live: SimpleNamespace) -> None:
    lineups(live.lineups, {GAME: FIVES})
    assert t.run(live.config, live.lineups, NOW, lambda: TIP)["written"] == []
    assert not (live.config.output / "tipoff").exists()


def test_the_two_commands_share_one_lock(tmp_path: Path) -> None:
    with t.alone(tmp_path), pytest.raises(t.TipoffError, match="running"), t.alone(tmp_path):
        pass


@pytest.mark.parametrize(
    "sent",
    [
        [9],
        {"1610612739": [9]},
        {HOME: "bad"},
        {HOME: [0]},
        {HOME: [True]},
        {HOME: [1]},  # overlaps home starter
        {HOME: [11]},  # overlaps away starter
        {HOME: [9], AWAY: [9]},  # duplicate across teams
    ],
)
def test_malformed_or_conflicting_inactives_are_refused(sent: Any) -> None:
    both = {k: tuple(v) for k, v in FIVES.items()}
    assert t.inactives(sent, HOME, AWAY, both) is None


def test_inactive_players_are_zeroed_and_tracked_in_receipts(live: SimpleNamespace) -> None:
    both = {**FIVES, HOME: [2, 3, 4, 5, 6]}
    lineups(live.lineups, {GAME: both}, inactive={GAME: {HOME: [1], AWAY: [29]}})
    found = t.run(live.config, live.lineups, NOW, lambda: NOW + timedelta(minutes=1))
    (name,) = found["written"]
    row = json.loads((live.config.output / "tipoff/2026-12-23" / name).read_text())
    assert row["t30"]["margin"] == 40.0 and row["tipoff"]["margin"] == 0.0
    assert row["minutes"][HOME]["1"] == 0.0
    assert sum(row["minutes"][HOME].values()) == pytest.approx(240, abs=0.01)
    assert row["inactive"] == {HOME: [1], AWAY: [29]}

    # Repeating identical fives + inactive list writes no duplicate receipt.
    assert (
        t.run(live.config, live.lineups, NOW, lambda: NOW + timedelta(minutes=2))["written"] == []
    )

    # Changing only the inactive list writes a new receipt.
    lineups(live.lineups, {GAME: both}, inactive={GAME: {HOME: [1, 7], AWAY: [29]}})
    updated = t.run(live.config, live.lineups, NOW, lambda: NOW + timedelta(minutes=3))
    assert len(updated["written"]) == 1

    # A malformed inactive entry skips only that game instead of crashing.
    lineups(live.lineups, {GAME: both}, inactive={GAME: {HOME: [2]}})
    bad = t.run(live.config, live.lineups, NOW, lambda: NOW + timedelta(minutes=4))
    assert bad["written"] == [] and "inactive" in bad["skipped"][GAME]
