"""Forecasts during a game (#803): the state, the feed, the watcher and the replays."""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
import pytest

from bil.evaluation import m12_live
from bil.evaluation.m12_live_states import STATE
from bil.live import feed, replay, watch
from bil.site import inplay, tonight
from bil.site.inplay import AWAY, HOME, Event, Tracker

US, THEM = 1610612752, 1610612738
FIT = inplay.load()
START = datetime(2026, 12, 22, 0, 0, tzinfo=UTC)


def test_the_state_is_the_one_the_model_was_fitted_on() -> None:
    """``features`` is a copy of #796's columns, one state at a time."""
    rng = np.random.default_rng(803)
    n = 300
    period = rng.integers(1, 7, n).astype(float)
    left = np.where(
        period <= 4, (4 - period) * 720 + rng.uniform(0, 720, n), rng.uniform(0, 300, n)
    )
    state = np.column_stack([
        np.zeros(n), period, left, rng.integers(-30, 31, n), rng.integers(0, 260, n), rng.integers(-1, 2, n),
        *(rng.integers(0, 8, n) for _ in range(2)), *(rng.integers(0, 3, n) for _ in range(2)),
        np.zeros(n),
    ]).astype(float)  # fmt: skip
    assert tuple(STATE[1:10]) == tuple(Tracker().state())
    table = {
        "state": state, "game": np.array([[1, 2026, 1, 1, 1, 4.5, 228.0]]), "quarters": np.zeros((1, 5, 2)),
        "plan": np.zeros((1, 2, 5, 2)), "rating": np.zeros((n, 10, 2)), "fouls": np.zeros((n, 10)),
    }  # fmt: skip
    theirs = m12_live.columns(table, m12_live.Games.load(table))
    for i in range(n):
        s = dict(zip(STATE[1:10], state[i, 1:10], strict=True))
        for name, value in inplay.features(s, 4.5, 228.0).items():
            assert value == pytest.approx(theirs[name][i]), name


def after(*events: Event) -> Tracker:
    t = Tracker()
    for e in events:
        t.add(e)
    return t


def shot(n: int, left: float, side: int, score: tuple[int, int], period: int = 1) -> Event:
    return Event(n, period, left, "made_shot", side, score)


def test_who_has_the_ball() -> None:
    tip = Event(1, 1, 720, "jump_ball", HOME)
    assert after(tip).ball == HOME
    assert after(tip, shot(2, 700, HOME, (2, 0))).ball == AWAY
    miss = Event(3, 1, 690, "missed_shot", AWAY)
    assert after(tip, miss).ball == AWAY
    assert after(tip, miss, Event(4, 1, 688, "rebound", HOME)).ball == HOME
    assert after(tip, Event(3, 1, 690, "turnover", HOME)).ball == AWAY
    assert after(tip, Event(3, 1, 690, "free_throw", HOME, (1, 0), keeps_ball=True)).ball == HOME
    # The tip's loser starts the second and third quarters, its winner the fourth.
    starts = [Event(9 + p, p, 720, "period_start") for p in (2, 3, 4)]
    assert [after(tip, *starts[: n + 1]).ball for n in range(3)] == [AWAY, AWAY, HOME]
    assert after(tip, Event(20, 5, 300, "period_start")).ball is None


def test_fouls_start_again_each_period() -> None:
    fouls = [Event(n, 1, 200 - 30 * n, "foul", HOME, team_foul=True) for n in range(1, 5)]
    t = after(*fouls)
    assert (t.fouls, t.late) == ([4, 0], [2, 0])
    assert inplay.bonus(t.state()) == (False, True)
    assert inplay.bonus(
        after(
            *fouls[:2],
        ).state()
    ) == (False, False)
    t.add(Event(9, 2, 720, "period_start"))
    assert (t.fouls, t.late) == ([0, 0], [0, 0])


def test_a_wrong_score_is_held_until_confirmed() -> None:
    first = shot(1, 700, HOME, (2, 0))
    wrong = shot(2, 690, AWAY, (2, 52))
    t = after(first, wrong)
    assert t.score == (2, 0) and t.doubt == (2, 52)
    t.add(shot(3, 680, AWAY, (2, 4)))
    assert t.score == (2, 4) and t.doubt is None
    corrected = after(first, shot(2, 690, HOME, (10, 9)), shot(3, 680, AWAY, (10, 11)))
    assert corrected.score == (10, 11)
    with pytest.raises(inplay.Broken):
        after(first, shot(2, 710, HOME, (4, 0)))


def test_forecast_before_during_and_after() -> None:
    start = inplay.forecast(Tracker().state(), 6.0, 226.0, FIT)
    assert start["win"] == pytest.approx(0.68, abs=0.05)
    assert start["margin"] == pytest.approx(6.0, abs=1) and start["total"] == pytest.approx(
        226, abs=3
    )
    late = Tracker(period=4, left=5.0, score=(110, 100), ball=HOME)
    made = inplay.forecast(late.state(), 6.0, 226.0, FIT)
    assert made["win"] > 0.99 and made["total_low"] >= 210
    late.over = True
    assert inplay.row(late, 6.0, 226.0, FIT)["win"] == 1.0
    halves = inplay.pregame(6.0, 226.0, FIT)
    quarter, half = halves["first_quarter"], halves["first_half"]
    assert 0 < quarter["margin"] < half["margin"] < 6
    assert 50 < quarter["total"] < 62 < half["total"] < 120


def action(n: int, clock: str, kind: str, **more: Any) -> dict[str, Any]:
    return {"actionNumber": n, "orderNumber": n * 10000, "clock": clock, "period": 1, "actionType": kind,
            "scoreHome": "0", "scoreAway": "0", "possession": 0,
            "timeActual": (START + timedelta(seconds=n * 10)).isoformat().replace("+00:00", "Z"), **more}  # fmt: skip


def game() -> list[dict[str, Any]]:
    return [
        action(2, "PT12M00.00S", "period", subType="start"),
        action(4, "PT11M55.00S", "jumpball", subType="recovered", teamId=THEM, possession=US),
        action(7, "PT11M42.00S", "3pt", subType="Jump Shot", teamId=US, possession=US, shotResult="Made", scoreHome="3"),
        action(9, "PT11M30.00S", "foul", subType="personal", descriptor="shooting", teamId=US, scoreHome="3"),
        action(11, "PT11M30.00S", "freethrow", subType="1 of 2", teamId=THEM, shotResult="Made", scoreHome="3", scoreAway="1"),
        action(12, "PT11M30.00S", "freethrow", subType="2 of 2", teamId=THEM, shotResult="Missed", scoreHome="3", scoreAway="1"),
        action(13, "PT11M28.00S", "rebound", subType="defensive", teamId=US, scoreHome="3", scoreAway="1"),
    ]  # fmt: skip


def test_the_live_format() -> None:
    made = feed.events(game()[::-1], US, THEM)  # whatever the order in the file
    assert [e.kind for e in made] == [
        "period_start", "jump_ball", "made_shot", "foul", "free_throw", "free_throw", "rebound",
    ]  # fmt: skip
    assert made[1].side == HOME and made[2].score == (3, 0) and made[3].team_foul
    assert [e.keeps_ball for e in made[4:6]] == [True, True] and made[5].score is None
    t = after(*made)
    assert (t.score, t.ball, t.fouls, t.left) == ((3, 1), HOME, [1, 0], 688.0)
    for extra, foul in (({"descriptor": "double"}, False), ({"subType": "offensive"}, False),
                        ({"subType": "technical"}, False), ({"descriptor": "loose ball"}, True)):  # fmt: skip
        a = {**game()[3], **extra}
        assert feed.event(a, US, THEM).team_foul is foul
    technical = action(20, "PT05M00.00S", "freethrow", subType="1 of 1", descriptor="technical", shotResult="Made")  # fmt: skip
    assert feed.event(technical, US, THEM).keeps_ball
    # A line added a little out of place takes the clock above it. A big step back is refused.
    slip = [*game(), action(14, "PT11M30.00S", "violation")]
    assert feed.events(slip, US, THEM)[-1].left == 688.0
    with pytest.raises(inplay.Broken):
        after(*feed.events([*game(), action(14, "PT11M55.00S", "violation")], US, THEM))


@pytest.fixture
def watcher(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> watch.Watch:
    class Held:
        day = START.date()

        def table(self, _: str) -> list[dict[str, Any]]:
            return [{"game_id": "0022600500", "home_team_id": US, "away_team_id": THEM, "margin": 4.0, "total": 226.0}]  # noqa: E501  # fmt: skip

    monkeypatch.setattr(watch.Edition, "open", lambda _: Held())
    (tmp_path / "live").mkdir()
    (tmp_path / "live/latest.json").write_text("{}")
    (tmp_path / "feed").mkdir()
    return watch.Watch(tmp_path / "live", tmp_path / "feed")


def send(w: watch.Watch, actions: Any, at: datetime, game_id: str = "0022600500") -> dict[str, Any]:
    path = w.feed / "0022600500.json"
    path.write_text(
        actions
        if isinstance(actions, str)
        else json.dumps({"game": {"gameId": game_id, "actions": actions}})
    )
    os.utime(path, (at.timestamp(), at.timestamp()))
    w.look(at + timedelta(seconds=2))
    found: dict[str, Any] = json.loads((w.folder / "now.json").read_text())
    return found["games"].get("0022600500")  # type: ignore[no-any-return]


def test_the_watcher(watcher: watch.Watch) -> None:
    w, at = watcher, START + timedelta(minutes=3)
    assert w.look(at) == 0  # no file yet
    assert send(w, "{half a fi", at) is None
    row = send(w, game()[:3], at + timedelta(seconds=5))
    assert (row["home"], row["away"], row["problem"], row["ball"]) == (3, 0, None, "away")
    status = inplay.status
    checked, heard = at + timedelta(seconds=7), at + timedelta(seconds=5)
    assert status(row, checked, heard + timedelta(seconds=30)) == "live"
    assert status(row, checked, heard + timedelta(seconds=90)) == "delayed"  # the watcher died
    later = heard + timedelta(seconds=90)
    assert status(row, later, later) == "delayed"  # the feed died
    assert status(None, later, later) == "waiting"
    # The same actions again are news that the feed lives, not a new forecast.
    row = send(w, game()[:3], later)
    assert status(row, later, later) == "live"
    # Nonsense, another game's file or an older file leave the last good forecast in place.
    for n, bad in enumerate(("{", [*game()[:3], action(14, "PT11M59.00S", "turnover", teamId=US)], game()[:2])):  # fmt: skip
        held = send(w, bad, later + timedelta(seconds=n + 1))
        assert (held["home"], held["win"]) == (3, row["win"])
        assert held["problem"] and status(held, later, later) == "held"
    assert send(w, game()[:3], later + timedelta(seconds=5), "0022600501")["problem"]
    end = [
        *game(),
        action(700, "PT00M00.00S", "game", subType="end", period=4, scoreHome="3", scoreAway="1"),
    ]
    row = send(w, end, later + timedelta(minutes=5))
    assert row["over"] and row["win"] == 1.0 and row["problem"] is None
    assert status(row, later, later + timedelta(days=1)) == "final"
    lines = [
        json.loads(x) for x in (w.folder / "2026-12-22/0022600500.jsonl").read_text().splitlines()
    ]
    assert [x["number"] for x in lines] == [7, 700]
    chart = json.loads((w.folder / "2026-12-22/0022600500.json").read_text())["points"]
    assert chart[-1][:4] == [2880.0, 3, 1, 1.0]
    found = watch.score(w.folder)
    assert found["games"] == 1 and found["parts"][0]["part"] == "First quarter"
    assert found["our_seconds"]["p50"] == 2.0 and found["feed_seconds"]["p50"] > 0


def test_a_restarted_watcher_keeps_the_forecast_from_before_the_game(watcher: watch.Watch) -> None:
    first = send(watcher, game()[:3], START + timedelta(minutes=1))
    log = watcher.folder / "2026-12-22/0022600500.jsonl"
    line = json.loads(log.read_text())
    log.write_text(json.dumps(line | {"before": {"margin": -20.0, "total": 200.0}}) + "\n")
    again = watch.Watch(watcher.live, watcher.feed)
    assert send(again, game()[:3], START + timedelta(minutes=2))["win"] < first["win"] - 0.2


def test_chart_points_and_the_report() -> None:
    t = Tracker(period=4, left=200.0, score=(100, 99))
    rows = []
    for n in range(40):
        t.left = 200.0 - n
        rows.append(inplay.row(t, 0.0, 220.0, FIT))
    assert len(replay.points(rows)) == 40  # a close finish keeps every moment
    t.score = (100, 60)
    slow = []
    for n in range(40):
        t.left = 200.0 - n
        slow.append(inplay.row(t, 0.0, 220.0, FIT))
    chart = replay.points(slow)
    assert len(chart) == 5 and chart[-1][0] == 2880 - 161 and chart[-1][3] < 1
    made = replay.report([("First quarter", 0.75, True), ("First quarter", 0.75, False), ("Overtime", 1.0, True)])  # fmt: skip
    assert [p["part"] for p in made["parts"]] == ["First quarter", "Overtime"]
    assert made["groups"][0] == {"states": 2, "forecast": 0.75, "happened": 0.5}
    assert made["parts"][0]["brier"] == pytest.approx((0.0625 + 0.5625) / 2, abs=1e-4)


def test_the_page_drops_games_whose_events_miss_points() -> None:
    export = {"game_id": "0022600500", "home": "NYK", "away": "BOS", "tip_utc": "2026-12-22T00:00:00+00:00",
              "home_win_probability": 0.6, "margin": 4.0, "total": 226.0}  # fmt: skip
    held = {"points": [[0.0, 0, 0, 0.6, 4.0, 226.0], [2880.0, 101, 99, 1.0, 2.0, 200.0]], "low": 0.6, "swings": 0.4}  # fmt: skip
    night = {"games": {"a": held, "b": held}, "check": {}, "skipped": []}
    finals = [
        {"game_id": i, "date": "2026-12-21", "home": 1, "away": 2, "margin": m} for i, m in (("a", 2), ("b", 5), ("c", 1))
    ]  # fmt: skip
    page, pages = tonight.page([export], night, finals, {1: "NYK", 2: "BOS"})
    assert [r["id"] for r in page["replays"]] == ["a"] == list(pages) and page["played"] == 3
    assert page["games"][0]["first_half"]["lead"] > 0.5


def test_the_nights_replays(tmp_path: Path) -> None:
    """From the captured tables. A jump ball names the first jumper, so its side is not used."""
    ends = "(720, 'period', 'start', '', NULL, NULL)", "(715, 'jump_ball', '', 'v', NULL, NULL)"
    # Every quarter: the home team scores 2 and the away team misses. The last row's score is wrong.
    plays = [(q, n, v) for q in (1, 2, 3, 4) for n, v in enumerate((
        *(ends if q == 1 else ends[:1]), f"(600, 'made_shot', '', 'h', '{2 * q}', '0')",
        "(580, 'missed_shot', '', 'v', NULL, NULL)", "(0, 'period', 'end', '', '99', '99')",
    ))]  # fmt: skip
    values = ", ".join(f"({q * 10 + n}, {q}, {v[1:]}" for q, n, v in plays)
    ten = ", ".join(f"{100 * (s == 'away') + n} AS {s}_player_{n}" for s in ("home", "away") for n in range(1, 6))  # fmt: skip
    games = "(VALUES ('0022600001'), ('0022600002')) g(game_id)"
    with duckdb.connect() as db:
        for name, query in {
            "pbp": f"""SELECT game_id, 2027 AS season, *, false AS is_foul, false AS is_offensive_foul,
                false AS is_technical, '' AS foul_class, NULL::INT AS ft_number, NULL::INT AS ft_attempts,
                '' AS ft_kind, '' AS description, 1 AS possession_number, 101 AS off_player_1 FROM {games},
                (VALUES {values}) v(order_index, period, seconds_remaining, event_type, sub_type, location,
                score_home, score_away)""",
            "lineups": f"SELECT game_id, order_index, 0 AS action_number, 1 AS period, 2027 AS season, {ten} "
            f"FROM {games}, range(60) t(order_index)",
            "player_logs": f"SELECT game_id, '2026-12-21' AS game_date FROM {games}",
        }.items():
            db.execute(f"COPY ({query}) TO '{tmp_path}/{name}.parquet' (FORMAT parquet)")
    made = replay.build(tmp_path, {"22600001": [3.0, 0.6]}, {"0022600001": 220.0}, FIT)
    assert made["skipped"] == ["0022600002"]  # no forecast from before it
    chart = made["games"]["0022600001"]["points"]
    assert chart[-1][:4] == [2880.0, 8, 0, 1.0] and chart[0][0] == 0
    assert made["games"]["0022600001"]["low"] == min(p[3] for p in chart)
    assert {p["part"] for p in made["check"]["parts"]} <= set(inplay.PARTS)
