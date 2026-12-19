"""#727 checks on synthetic prior boxes. No private data."""

from dataclasses import replace
from datetime import date, datetime, timedelta, timezone

import pytest

from bil.data.sub13_reports import Report, _Block
from bil.evaluation.sub13_workload import minute_errors, select_minutes, workloads
from bil.models.m12_direct_margin_v2 import GameExampleV2
from bil.models.sub13_minutes import ARMS, allocate, project, returning_weights
from bil.models.team_outcomes import BoxIndex

DAY = date(2023, 2, 1)
CLOCK = datetime(2023, 2, 1, 20, tzinfo=timezone.utc)
GAME = GameExampleV2(1, "0000000001", 2022, DAY, "H", "A", False, 3.0, 1.0, 1.0, 100.0)


def inputs():
    index = BoxIndex()
    for j in range(10):
        day = DAY - timedelta(days=10 - j)
        key = str(j)
        index.team_games.setdefault((2022, "H"), []).append((day, key))
        index.minutes[key, "H"] = {p: 30.0 for p in range(1, 9)}
        if j >= 5:
            del index.minutes[key, "H"][1]
            index.minutes[key, "H"][9] = 30.0
        for p in index.minutes[key, "H"]:
            index.player_days.setdefault(p, []).append(day)
            index.player_teams.setdefault(p, []).append("H")
    block = _Block(
        "reported", ((1, "available"), (2, "out"), (3, "questionable"), (100, "available")), 1
    )
    return index, Report(DAY, CLOCK, CLOCK, ("A", "H"), (block, block))


def test_return_and_absence():
    index, report = inputs()
    side = project(index, 2022, "H", DAY, report)
    assert side.lost == side.largest == 30
    assert side.unmatched == 1
    assert side.minutes["pure39"][1] == 15
    assert side.minutes["return"][1] > side.minutes["weighted"][1]
    for name in ARMS:
        m = side.minutes[name]
        assert sum(m.values()) == pytest.approx(240)
        assert 100 not in m
        if name != "pure39":
            assert 2 not in m
    assert side.minutes["weighted"][3] == pytest.approx(0.5 * side.minutes["weighted"][4])
    assert side.minutes["out"][3] == side.minutes["out"][4]


def test_trade_and_future_mutation():
    index, report = inputs()
    earlier = project(index, 2022, "H", DAY, report)
    for delta in [0, 1]:
        when = DAY + timedelta(days=delta)
        key = str(10 + delta)
        index.team_games[2022, "H"].append((when, key))
        index.minutes[key, "H"] = {100: 240.0}
        index.player_days[1].append(when)
        index.player_teams[1].append("A")
    assert earlier == project(index, 2022, "H", DAY, report)
    index.player_teams[1][4] = "A"
    assert all(1 not in m for m in project(index, 2022, "H", DAY, report).minutes.values())


def test_missing_and_bad_clock():
    index, report = inputs()
    for bad in (
        None,
        replace(report, day=DAY - timedelta(days=1)),
        replace(report, _blocks=(_Block("invalid"), _Block("invalid"))),
        replace(report, _blocks=(_Block("invalid"), _Block("reported", (), 2))),
        replace(
            report,
            _blocks=(_Block("invalid"), _Block("reported", tuple((i, "out") for i in range(1, 7)))),
        ),
    ):
        r = project(index, 2022, "H", DAY, bad)
        assert r.reason != "reported"
        assert all(m == r.minutes["pure39"] for m in r.minutes.values())
    with pytest.raises(ValueError, match="future"):
        project(index, 2022, "H", DAY, replace(report, published=CLOCK + timedelta(seconds=1)))
    with pytest.raises(ValueError, match="orientation"):
        workloads([GAME], index, {1: replace(report, teams=("H", "A"))})


def test_cap_and_feasibility():
    assert allocate({p: 10 for p in range(4)}) is None
    m = allocate({0: 250.0, 1: 70.0, 2: 6.0, 3: 2.0, 4: 1.0, 5: 1.0})
    assert m[0] == 48 and m[1] == 48 and sum(m.values()) == pytest.approx(240)
    with pytest.raises(ValueError):
        allocate({1: float("nan")})


def test_union_and_decision():
    index, report = inputs()
    side = project(index, 2022, "H", DAY, report)
    losses = minute_errors(side, {p: 30.0 for p in range(2, 10)})
    # Includes missed player one, and both 15-minute errors.
    assert losses["pure39"] == pytest.approx((30 / 9, 450 / 9, 225 / 240))

    def row(vals):
        return {"arms": {a: {"mae": v} for a, v in zip(ARMS, vals, strict=True)}}

    dev = {
        "2021": row([7, 5, 4, 3]),
        "2022": row([7, 5, 6, 8]),
        "pooled": row([7, 5, 5, 5.5]),
        "heavy": {},
        "unsupported": {},
    }
    assert select_minutes(dev) == "out"
    dev["2021"] = row([5, 5, 6, 7])
    assert select_minutes(dev) == "pure39"
    with pytest.raises(ValueError):
        select_minutes({**dev, "2023": {}})


def test_missing_one_recent_game_conditions_on_return_but_status_wins():
    index, report = inputs()
    # Player one sat for five, player nine has only just become a regular.
    unlisted = returning_weights(index, 2022, "H", DAY, {1: 15.0, 9: 15.0}, {})
    assert unlisted[1] == 0.75 * 30 + 0.25 * 15
    assert unlisted[9] == 0.75 * 30 * (0.5 * 0.5 + 0.5) + 0.25 * 15
    named = returning_weights(index, 2022, "H", DAY, {1: 15.0}, {1: "questionable"})
    assert named[1] == 0.5 * unlisted[1]
    assert project(index, 2022, "H", DAY, None).minutes["return"][1] == 15
    # Missing only game seven is inside the last-three window.
    index.minutes["7", "H"][10] = index.minutes["7", "H"].pop(4)
    assert returning_weights(index, 2022, "H", DAY, {4: 27.0}, {})[4] == 0.75 * 30 + 0.25 * 27
    assert returning_weights(index, 2022, "H", DAY, {4: 27.0}, {4: "out"})[4] == 0
    index.minutes["7", "H"].clear()
    with pytest.raises(ValueError, match="prior team minutes"):
        returning_weights(index, 2022, "H", DAY, {4: 27.0}, {})
