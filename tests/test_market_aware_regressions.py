from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from test_market_aware_corrections import TEAMS, _world

from bil.market_aware import contract as c
from bil.market_aware import regressions as r
from bil.market_aware import study

LEAN = {t: 2.0 * i - 7.0 for i, t in enumerate(TEAMS)}


def _ready(days: int) -> tuple[Any, Any, dict[str, Any]]:
    games, lines = _world(LEAN, {}, days=days)
    for g in games:
        g.update(rest=0.0, back_to_back=0.0, travel=0.0, altitude=0.0)
    quiet = (0.0, 0.0, 0.0)
    return games, lines, {g["game_id"]: {g["home"]: quiet, g["away"]: quiet} for g in games}


def test_history_views_by_hand() -> None:
    assert r.history([]) == dict.fromkeys(r.HISTORY, 0.0)
    out = r.history([4.0, 8.0])
    w = 0.5**0.1
    assert out["last_3"] == out["last_10"] == pytest.approx(12.0 / 7.0)
    assert out["lasting"] == pytest.approx((4.0 * w + 8.0) / (w + 1.0 + 5.0))
    assert out["fresh"] == pytest.approx((8.0 - 4.0 / 6.0) / 6.0)
    # A steady lean leaves little that is fresh; one surprise is mostly fresh.
    steady, jump = r.history([3.0] * 40), r.history([0.0] * 39 + [3.0])
    assert steady["lasting"] > 3 * abs(steady["fresh"])
    assert jump["fresh"] > 2 * jump["lasting"]


def test_a_game_without_a_line_keeps_its_place() -> None:
    gone = float("nan")
    out = r.history([6.0, gone, gone, gone])
    assert out["last_3"] == 0.0 and out["fresh"] == 0.0  # the old gap is not the last game's news
    w = 0.5**0.3
    assert out["lasting"] == pytest.approx(6.0 * w / (w + 5.0))
    assert r.history([gone] * 4) == dict.fromkeys(r.HISTORY, 0.0)


def test_features_are_antisymmetric_when_teams_swap() -> None:
    game = {
        "home_court": 0.0, "news": 2.0, "rest": 1.0, "back_to_back": -1.0, "travel": 0.0,
        "altitude": 0.0, "home_new": 0.2, "away_new": 0.05,
    }  # fmt: skip
    swap = {**game, "news": -2.0, "rest": -1.0, "back_to_back": 1.0, "home_new": 0.05, "away_new": 0.2}  # noqa: E501  # fmt: skip
    rng = np.random.default_rng(0)
    a = r.Team(list(rng.normal(1, 13, 12)), list(rng.normal(1, 2, 12)))
    b = r.Team(list(rng.normal(-1, 13, 20)), list(rng.normal(0, 2, 20)))
    first, second = (
        r.features(game, a, b, ((-4.0, 0.3, 1.0), (-6.0, 0.1, 0.0))),
        r.features(swap, b, a, ((-6.0, 0.1, 0.0), (-4.0, 0.3, 1.0))),
    )
    # Home court, travel and altitude describe the venue, so they are zero in this neutral game.
    assert first == pytest.approx(-second)
    # Equal injuries on both sides cancel in the net news but still count for each team.
    level = {**game, "news": 0.0}
    row = r.features(level, a, b, ((-8.0, 0.3, 0.0), (-8.0, 0.3, 0.0)))
    assert row[r.FEATURES.index("news")] == 0.0 != row[r.FEATURES.index("miss_x_news_size")]
    assert set(r.FEATURES) == set(r.ARMS["context"]) and len(set(r.FEATURES)) == len(r.FEATURES)


def test_no_forecast_moves_with_its_own_or_later_games() -> None:
    games, lines, quiet = _ready(80)
    cut = games[500]["game_date"]
    day = {g["game_id"]: g["game_date"] for g in games}
    other = [{**g, "margin": -g["margin"] - 30} if g["game_date"] >= cut else g for g in games]
    moved = [replace(x, home_spread=9.0) if day[x.game_id] >= cut else x for x in lines]
    a, b = r.build(games, lines, quiet), r.build(other, moved, quiet)
    held = np.array([g["game_date"] <= cut for g in games])
    assert np.array_equal(a[held], b[held]) and not np.array_equal(a, b)
    for trees in (False, True):
        base, again = r.walk(games, a, trees)[0], r.walk(other, b, trees)[0]
        assert all(again[i] == base[i] for i in base if day[i] <= cut)


def test_without_lines_both_matches_results() -> None:
    games, _, quiet = _ready(60)
    x = r.build(games, [], quiet)
    at = [r.FEATURES.index(n) for n in r.ARMS["results"]]
    both = [r.FEATURES.index(n) for n in r.ARMS["both"]]
    one, two = r.walk(games, x[:, at])[0], r.walk(games, x[:, both])[0]
    assert all(one[k][0] == pytest.approx(two[k][0]) for k in one)


def test_study_finds_a_miss_the_market_sees(tmp_path: Path) -> None:
    games, lines, quiet = _ready(80)
    path = tmp_path / "pure.json"
    pure = c.load_pure(path, c.seal_pure(path, study.pure_rows(games), model=c.SYNTHETIC))
    record = r.run(games, lines, quiet, pure, tmp_path / "market-aware")
    later = record["scores"]["later"]["paired"]
    assert later["both - v10"]["ci95"][1] < 0
    assert set(record["tests"]) == {
        "gaps_add_to_results", "both_improves_v10", "context_adds_to_both", "trees_add_to_context",
    }  # fmt: skip
    assert record["overfit"]["both"]["later"]["saved_on_new_games"] > 0
