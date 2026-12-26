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
    assert after(tip, *starts, Event(20, 5, 300, "period_start")).ball is None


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
    t.add(shot(3, 680, AWAY, (2, 3)))
    assert t.score == (2, 3) and t.doubt is None
    corrected = after(first, shot(2, 690, HOME, (10, 9)), shot(3, 680, AWAY, (10, 11)))
    assert corrected.score == (10, 11)
    with pytest.raises(inplay.Broken):
        after(first, shot(2, 710, HOME, (4, 0)))


def ending(*events: Event) -> Tracker:
    """A game that was 99-99 with ten seconds left."""
    t = Tracker(period=4, left=10.0, score=(99, 99))
    for e in events:
        t.add(e)
    return t


def test_a_game_ends_only_on_a_score_that_the_plays_explain() -> None:
    winner = shot(1, 1.0, HOME, (101, 99), period=4)
    end = Event(2, 4, 0.0, "final", score=(101, 99))
    t = ending(winner, end, end, Event(3, 4, 0.0, "other"))  # said twice is no harm
    assert t.over and t.score == (101, 99)
    unconfirmed = shot(1, 1.0, HOME, (111, 99), period=4)
    for bad in (
        (unconfirmed, Event(2, 4, 0.0, "final", score=(111, 99))),
        (winner, Event(2, 4, 0.0, "final", score=(101, 98))),
        (Event(2, 4, 0.0, "final", score=(99, 99)),),
        (winner, Event(2, 4, 1.0, "final", score=(101, 99))),
        (winner, end, shot(3, 0.0, AWAY, (101, 101), period=4)),
        (winner, Event(2, 5, 300.0, "period_start")),
        (Event(2, 6, 300.0, "period_start"),),
        (Event(2, 4, 721.0, "other"),),
    ):
        with pytest.raises(inplay.Broken):
            ending(*bad)
    with pytest.raises(inplay.Broken):
        after(winner.__class__(1, 1, 0.0, "final", score=(0, 0)))
    assert ending(Event(2, 5, 300.0, "period_start")).period == 5


def test_only_the_scoring_team_gains() -> None:
    assert after(shot(1, 700, HOME, (2, 2))).doubt == (2, 2)
    assert after(shot(1, 700, HOME, (0, 2))).doubt == (0, 2)
    assert after(shot(1, 700, HOME, (3, 0))).score == (3, 0)
    assert after(shot(1, 700, HOME, (4, 0))).doubt == (4, 0)


def test_a_basket_adds_what_it_is_worth() -> None:
    def last(kind: str, points: int, team: int | None = US) -> Tracker:
        made = action(5, "PT11M42.00S", kind, subType="1 of 1", teamId=team, shotResult="Made", scoreHome=str(points))  # noqa: E501  # fmt: skip
        return after(*feed.events([*game()[:2], made], US, THEM))

    for kind, points in (("2pt", 2), ("3pt", 3), ("freethrow", 1)):
        assert last(kind, points).score == (points, 0)
        for wrong in {1, 2, 3, 4} - {points}:
            t = last(kind, wrong)
            assert (t.score, t.doubt) == ((0, 0), (wrong, 0))
        for team in (None, 0, 99):  # nobody knows who scored, but the value still counts
            assert last(kind, points, team).score == (points, 0)
            for wrong in {0, 1, 2, 3} - {points}:
                assert last(kind, wrong, team).doubt == (wrong, 0)


def test_the_bonus_begins_with_the_right_foul() -> None:
    def fouls(n: int, period: int, left: float) -> tuple[bool, bool]:
        s = Tracker(period=period, left=left)
        for i in range(n):
            s.add(Event(i, period, left, "foul", AWAY, team_foul=True))
        return inplay.bonus(s.state())

    assert [fouls(n, 1, 300.0)[0] for n in (3, 4)] == [False, True]
    assert [fouls(n, 5, 200.0)[0] for n in (2, 3)] == [False, True]
    assert [fouls(1, 2, left)[0] for left in (120.1, 120.0)] == [False, True]
    assert fouls(4, 1, 300.0)[1] is False


def test_a_foul_on_a_made_shot_gives_the_ball_back() -> None:
    foul = Event(3, 1, 700, "foul", AWAY, team_foul=True)
    t = after(shot(2, 700, HOME, (2, 0)), foul)
    assert t.ball == HOME
    t.add(Event(4, 1, 700, "free_throw", HOME, (3, 0)))
    assert t.ball == AWAY
    # A foul later on, after the clock moved, is another possession.
    assert (
        after(shot(2, 700, HOME, (2, 0)), Event(3, 1, 690, "foul", AWAY, team_foul=True)).ball
        == AWAY
    )


def test_a_check_counts_each_minute_once() -> None:
    rows = list(inplay.timeline(
        [Event(1, 1, 720, "period_start"), Event(2, 1, 719, "other"), Event(3, 1, 660, "other"),
         Event(4, 1, 0, "other"), Event(5, 2, 720, "period_start")], 4.0, 226.0, FIT))  # fmt: skip
    assert [r["number"] for r in inplay.marks(rows)] == [1, 3, 5]
    assert [inplay.part(r["state"]) for r in inplay.marks(rows)] == ["First quarter"] * 2 + [
        "Second quarter"
    ]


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


GAME, OTHER = "0022600500", "0022600501"
FINAL = [
    *game(),
    action(700, "PT00M00.00S", "game", subType="end", period=4, scoreHome="3", scoreAway="1"),
]


def ended() -> list[dict[str, Any]]:
    """A whole game, with every period's start."""
    starts = [
        action(100 + p, "PT12M00.00S", "period", subType="start", period=p) for p in (2, 3, 4)
    ]
    return [*game(), *starts, FINAL[-1]]


class Rig:
    """A watcher, its clock and its feed."""

    def __init__(self, root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.now = START
        self.day, self.ids = START.date(), [GAME]
        self.root = root

        class Held:
            day = property(lambda _: self.day)

            def table(_, __: str) -> list[dict[str, Any]]:  # noqa: N805
                return [{"game_id": i, "home_team_id": US, "away_team_id": THEM, "margin": 4.0, "total": 226.0} for i in self.ids]  # noqa: E501  # fmt: skip

        monkeypatch.setattr(watch.Edition, "open", lambda _: Held())
        (root / "live").mkdir()
        (root / "feed").mkdir()
        self.export(START.date(), [GAME])
        self.start()

    def start(self) -> None:
        self.w = watch.Watch(self.root / "live", self.root / "feed", lambda: self.now)

    def export(self, day: Any, ids: list[str]) -> None:
        self.day, self.ids = day, ids
        (self.root / "live/latest.json").write_text(json.dumps([str(day), ids]))

    def save(self, actions: Any, seconds: float, game_id: str = GAME, about: str = "") -> None:
        """Save a file ``seconds`` after the start."""
        path = self.w.feed / f"{game_id}.json"
        body = {"game": {"gameId": about or game_id, "actions": actions}}
        path.write_text(actions if isinstance(actions, str) else json.dumps(body))
        at = (START + timedelta(seconds=seconds)).timestamp()
        os.utime(path, (at, at))
        self.now = START + timedelta(seconds=seconds + 2)

    def send(self, actions: Any, seconds: float, game_id: str = GAME, about: str = "") -> Any:
        self.save(actions, seconds, game_id, about)
        self.w.look()
        return self.page()["games"].get(game_id)

    def page(self) -> dict[str, Any]:
        found: dict[str, Any] = json.loads((self.w.folder / "now.json").read_text())
        return found

    def log(self, day: str = "2026-12-22", game_id: str = GAME) -> Path:
        return self.w.folder / day / f"{game_id}.jsonl"


@pytest.fixture
def rig(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Rig:
    return Rig(tmp_path, monkeypatch)


def test_the_watcher(rig: Rig) -> None:
    assert rig.w.look() == 0 and rig.page()["games"] == {}  # no file yet
    assert rig.send("{half a fi", 100) is None
    assert GAME in rig.page()["unread"]
    row = rig.send(game()[:3], 105)
    assert (row["home"], row["away"], row["problem"], row["ball"]) == (3, 0, None, "away")
    assert row["points"][-1][:3] == [18.0, 3, 0] and rig.page()["unread"] == {}
    # The same actions again are news that the feed lives, not a new forecast.
    again = rig.send(game()[:3], 200)
    assert again["received"] > row["received"]
    assert (again["made"], again["revision"]) == (row["made"], row["revision"])
    # Nonsense, another game's file or an older file leave the last good forecast in place.
    for n, bad in enumerate(("{", [*game()[:3], action(14, "PT11M59.00S", "turnover", teamId=US)], game()[:2], [], [3])):  # fmt: skip  # noqa: E501
        held = rig.send(bad, 201 + n)
        assert (held["home"], held["win"]) == (3, row["win"])
        assert held["problem"] and inplay.status(held, rig.now, rig.now) == "held"
    assert rig.send(game()[:3], 210, about=OTHER)["problem"]
    row = rig.send(ended(), 7100)
    assert row["over"] and row["win"] == 1.0 and row["problem"] is None
    lines = watch.records(rig.log())
    assert [x["number"] for x in lines] == [7, 700] and "points" not in lines[0]
    assert row["points"][-1][:4] == [2880.0, 3, 1, 1.0]
    found = watch.score(rig.w.folder)
    assert found["games"] == 1 and found["parts"][0]["part"] == "First quarter"
    assert found["our_seconds"]["p50"] == 2.0 and found["feed_seconds"]["p50"] > 0
    assert watch.score(rig.w.folder, {GAME: (3, 2)})["unconfirmed"] == 1
    assert watch.score(rig.w.folder, {GAME: (3, 1)})["confirmed"] is True


def test_how_far_a_live_forecast_can_be_trusted() -> None:
    row = {"problem": None, "over": False, "received": START.isoformat(), "happened": START.isoformat(),
           "period": 1, "left": 500.0}  # fmt: skip

    def status(checked: float, now: float, **more: Any) -> str:
        at = [START + timedelta(seconds=n) for n in (checked, now)]
        return inplay.status(row | more, at[0], at[1])

    assert status(30, 30) == "live"
    assert status(10, 90) == status(90, 90) == "delayed"  # the watcher or the feed died
    # A feed that is saved again and again without a new play is not called live for long.
    fresh = {"received": (START + timedelta(seconds=400)).isoformat()}
    assert status(400, 400, **fresh) == "quiet"
    assert status(400, 400, **fresh, left=0.0) == "live"  # a break
    fresh = {"received": (START + timedelta(seconds=900)).isoformat()}
    assert status(900, 900, **fresh, left=0.0) == "quiet"
    assert status(900, 900, **fresh, left=0.0, period=2) == "live"  # half-time
    assert status(400, 400, **fresh, problem="x", over=True) == "held"
    assert status(0, 9000, over=True) == "final"
    assert inplay.status(None, START, START) == "waiting"


def test_a_correction_with_the_same_number_counts(rig: Rig) -> None:
    first = rig.send(game()[:3], 100)
    fixed = game()[:3]
    fixed[2] |= {"actionType": "2pt", "scoreHome": "2", "edited": "2026-12-22T00:01:50Z"}
    second = rig.send(fixed, 120)
    assert (second["number"], second["home"]) == (first["number"], 2)
    assert second["revision"] != first["revision"] and len(watch.records(rig.log())) == 2
    assert rig.send(game()[:3], 130)["home"] == 2  # the old file again, saved later
    # The old file again, when a later play is the newest thing in both.
    late = [a | ({"scoreHome": "2"} if a["scoreHome"] == "3" else {}) for a in game()]
    late[2] |= {"actionType": "2pt", "edited": "2026-12-22T00:01:50Z"}
    assert rig.send(late, 140)["home"] == 2
    back = rig.send(game(), 150)
    assert back["home"] == 2 and inplay.status(back, rig.now, rig.now) == "held"
    more = sorted([*game(), action(8, "PT11M35.00S", "timeout")], key=lambda a: a["orderNumber"])
    held, said = rig.send(more, 155), len(watch.records(rig.log()))  # and with a line put in
    assert held["home"] == 2 and held["problem"] and held["points"][-1][1] == 2
    # A line at the end needs no newer time.
    late.append(action(14, "PT11M20.00S", "timeout") | {"timeActual": late[-1]["timeActual"]})
    row = rig.send(late, 158)
    assert row["problem"] is None and len(watch.records(rig.log())) == said + 1
    rig.start()
    assert rig.send(game(), 160)["problem"] and rig.send(late, 170)["problem"] is None
    # Also after the end.
    assert rig.send(ended(), 7100)["home"] == 3
    last = [
        {**a, "scoreAway": "2" if a["actionNumber"] == 700 else a["scoreAway"]} for a in ended()
    ]
    last[5] |= {"shotResult": "Made", "scoreAway": "2", "edited": "2026-12-22T01:59:00Z"}
    row = rig.send(last, 7200)
    assert row["over"] and (row["home"], row["away"], row["problem"]) == (3, 2, None)
    assert rig.send(last[:-1], 7300)["over"]  # an ended game stays ended


def test_same_version_final_with_earlier_edit_finishes_game(rig: Rig) -> None:
    """ESPN can edit an earlier play and append End Game at the same wallclock (#940)."""
    starts = [
        action(100 + p, "PT12M00.00S", "period", subType="start", period=p) for p in (2, 3, 4)
    ]
    near_end = [
        *game(),
        *starts,
        action(
            699,
            "PT00M00.00S",
            "other",
            subType="End Period",
            period=4,
            scoreHome="3",
            scoreAway="1",
        ),
    ]
    before = rig.send(near_end, 7000)
    assert not before["over"] and before["problem"] is None

    # Edit an earlier play and append game/end with the EXACT SAME timeActual (no edited field).
    final_same_ver = [dict(a) for a in near_end]
    final_same_ver[6] = {**final_same_ver[6], "subType": "offensive"}  # earlier edit
    end_act = {
        **action(700, "PT00M00.00S", "game", subType="end", period=4, scoreHome="3", scoreAway="1"),
        "timeActual": near_end[-1]["timeActual"],
    }
    final_same_ver.append(end_act)
    done = rig.send(final_same_ver, 7015)
    assert done["over"] and done["problem"] is None and (done["home"], done["away"]) == (3, 1)

    # A strictly older version must still be rejected even if it carries game/end.
    rig2_actions = [dict(a) for a in near_end]
    older_end = {
        **end_act,
        "timeActual": near_end[-2]["timeActual"],
    }
    rig2_actions[-1] = older_end
    # Send on a fresh game where seen > older version
    rig.export(START.date(), [GAME, OTHER])
    assert not rig.send(near_end, 7020, OTHER)["over"]
    stale = rig.send([*near_end[:-1], older_end], 7030, OTHER)
    assert not stale["over"] and stale["problem"] and "older file" in stale["problem"]


def test_a_restarted_watcher_goes_on(rig: Rig) -> None:
    first = rig.send(game()[:5], 100)
    line = json.loads(rig.log().read_text())
    line["before"] |= {"margin": -20.0, "total": 200.0}
    rig.log().write_text(json.dumps(line) + "\n" + '{"game": "00226')  # and a crash in a line
    rig.start()
    (rig.w.feed / f"{GAME}.json").rename(rig.root / "away.json")
    rig.w.look()
    held = rig.page()["games"][GAME]  # the feed's file is gone, the forecast is not
    assert held["home"] == 3 and held["points"] == []
    assert rig.send(game()[:3], 110)["problem"]  # older than before the restart
    row = rig.send(game(), 200)
    assert row["problem"] is None and row["win"] < first["win"] - 0.2  # the old pregame forecast
    assert [r["events"] for r in watch.records(rig.log())] == [5, 7]


def test_one_bad_file_does_not_stop_another_game(rig: Rig) -> None:
    rig.export(START.date(), [GAME, OTHER])
    for bad in ("[]", '{"game": 3}', "\udcff", json.dumps({"game": {"gameId": GAME, "actions": [{"clock": 1}]}})):  # noqa: E501  # fmt: skip
        (rig.w.feed / f"{GAME}.json").write_bytes(bad.encode("utf-8", "surrogateescape"))
        rig.save(game()[:3], 100, OTHER)
        rig.w.look()
        assert rig.page()["games"][OTHER]["home"] == 3
        assert GAME not in rig.page()["games"]


def test_times_need_a_time_zone(rig: Rig) -> None:
    rig.export(START.date(), [GAME, OTHER])
    bare = [a | {"timeActual": a["timeActual"].removesuffix("Z")} for a in game()[:3]]
    rig.save(game()[:3], 100, OTHER)
    assert rig.send(bare, 100) is None and "time zone" in rig.page()["unread"][GAME]
    assert rig.page()["games"][OTHER]["home"] == 3
    assert rig.send(game()[:3], 110)["problem"] is None


def test_a_forecast_that_cannot_be_logged_is_tried_again(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    def full(*_: object) -> None:
        raise OSError("no space left")

    with monkeypatch.context() as m:
        m.setattr(watch, "_append", full)
        assert rig.send(game()[:3], 100) is None
    rig.w.look()
    assert rig.page()["games"][GAME]["home"] == 3 and len(watch.records(rig.log())) == 1


@pytest.mark.parametrize("restart", [False, True])
def test_a_game_that_runs_past_a_new_day_is_followed_to_its_end(rig: Rig, restart: bool) -> None:
    rig.send(game()[:3], 100)
    rig.export(START.date() + timedelta(days=1), [OTHER])
    rig.w.look()
    if restart:
        rig.start()
    rig.save(ended(), 7100)
    rig.w.look()
    assert rig.page()["day"] == "2026-12-23" and rig.page()["games"] == {}
    assert watch.records(rig.log())[-1]["over"]
    rig.w.look()
    assert list(rig.w.games) == [OTHER]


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


def test_the_page_lists_replayed_games() -> None:
    export = {"game_id": GAME, "home": "NYK", "away": "BOS", "tip_utc": "2026-12-22T00:00:00+00:00",
              "home_win_probability": 0.6, "margin": 4.0, "total": 226.0}  # fmt: skip
    held = {"points": [[0.0, 0, 0, 0.6, 4.0, 226.0], [2880.0, 101, 99, 1.0, 2.0, 200.0]], "low": 0.6, "swings": 0.4}  # noqa: E501  # fmt: skip
    night = {"games": {"a": held}, "check": {}, "skipped": {}}
    finals = [{"game_id": i, "date": "2026-12-21", "home": 1, "away": 2, "margin": m} for i, m in (("a", 2), ("c", 1))]  # noqa: E501  # fmt: skip
    page, pages = tonight.page([export], night, finals, {1: "NYK", 2: "BOS"})
    assert [r["id"] for r in page["replays"]] == ["a"] == list(pages) and page["played"] == 2
    assert page["games"][0]["first_half"]["lead"] > 0.5
    finals[0]["margin"] = 5
    with pytest.raises(ValueError):
        tonight.page([export], night, finals, {1: "NYK", 2: "BOS"})


def _capture(folder: Path, games: dict[str, tuple[int, int]], cut: str = "") -> None:
    """Every quarter the home team scores 2 and the away team misses. ``cut`` stops in the fourth."""
    starts = "(720, 'period', 'start', '', NULL, NULL)", "(715, 'jump_ball', '', 'v', NULL, NULL)"
    # A period's last row can carry a wrong score.
    plays = [(q, n, v) for q in (1, 2, 3, 4) for n, v in enumerate((
        *(starts if q == 1 else starts[:1]), f"(600, 'made_shot', '', 'h', '{2 * q}', '0')",
        "(580, 'missed_shot', '', 'v', NULL, NULL)", "(0, 'period', 'end', '', '99', '99')",
    ))]  # fmt: skip
    values = ", ".join(f"({q * 10 + n}, {q}, {v[1:]}" for q, n, v in plays)
    ten = ", ".join(f"{100 * (s == 'away') + n} AS {s}_player_{n}" for s in ("home", "away") for n in range(1, 6))  # noqa: E501  # fmt: skip
    listed = "(VALUES " + ", ".join(f"('{g}', {h}, {a})" for g, (h, a) in games.items()) + ") g(game_id, home_pts, away_pts)"  # noqa: E501  # fmt: skip
    with duckdb.connect() as db:
        for name, query in {
            "pbp": f"""SELECT game_id, 2027 AS season, v.*, false AS is_foul, false AS is_offensive_foul,
                false AS is_technical, '' AS foul_class, NULL::INT AS ft_number, NULL::INT AS ft_attempts,
                '' AS ft_kind, '' AS description, 1 AS possession_number, 101 AS off_player_1 FROM {listed},
                (VALUES {values}) v(order_index, period, seconds_remaining, event_type, sub_type, location,
                score_home, score_away) WHERE NOT (game_id = '{cut}' AND order_index > 42)""",
            "lineups": f"SELECT game_id, order_index, 0 AS action_number, 1 AS period, 2027 AS season, {ten} "
            f"FROM {listed}, range(60) t(order_index)",
            "player_logs": f"SELECT game_id, '2026-12-21' AS game_date FROM {listed}",
            "schedule": f"SELECT * FROM {listed}",
        }.items():
            db.execute(f"COPY ({query}) TO '{folder}/{name}.parquet' (FORMAT parquet)")


def test_the_nights_replays(tmp_path: Path) -> None:
    """From the captured tables. A jump ball names the first jumper, so its side is not used."""
    good, unforecast, early, short = (f"002260000{n}" for n in (1, 2, 3, 4))
    _capture(tmp_path, {good: (8, 0), unforecast: (8, 0), early: (8, 0), short: (10, 0)}, early)
    before = {str(int(g)): [3.0, 0.6] for g in (good, early, short)}
    totals = {g: 220.0 for g in (good, early, short)}
    made = replay.build(tmp_path, before, totals, FIT)
    assert made["skipped"] == {
        unforecast: "no forecast from before the game", early: "events stop early", short: "events miss points",
    }  # fmt: skip
    assert list(made["games"]) == [good]
    chart = made["games"][good]["points"]
    assert chart[-1][:4] == [2880.0, 8, 0, 1.0] and chart[0][0] == 0
    assert made["games"][good]["low"] == min(p[3] for p in chart)
    assert {p["part"] for p in made["check"]["parts"]} <= set(inplay.PARTS)
    # The check holds only the game in the chart: at most one state a minute.
    alone = replay.build(tmp_path, before, {good: 220.0}, FIT)
    assert alone["check"] == made["check"]


def test_a_season_of_the_fit_is_not_checked(tmp_path: Path) -> None:
    _capture(tmp_path, {"0022500001": (8, 0)})
    with pytest.raises(ValueError, match="fitted on this season"):
        replay.build(tmp_path, {"22500001": [3.0, 0.6]}, {"0022500001": 220.0}, FIT)
