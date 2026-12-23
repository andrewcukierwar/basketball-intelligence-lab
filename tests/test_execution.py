"""Offline price checks (#804), on made-up numbers only."""

from __future__ import annotations

import ast
from datetime import UTC, datetime, timedelta
from math import log
from pathlib import Path

import duckdb
import numpy as np
import pytest

from bil.evaluation import m13_execution as ex

SRC = Path(__file__).resolve().parents[1] / "src/bil"
TIP = datetime(2026, 1, 5, 0, 0, tzinfo=UTC)


def quote(**more: object) -> ex.Quote:
    base = {"game": "g", "player": 1, "stat": "pts", "line": 20.5, "over": 1.9091, "under": 1.9091,
            "seen": TIP - timedelta(hours=2), "tip": TIP, "book": "x"}  # fmt: skip
    return ex.Quote(**{**base, **more})  # type: ignore[arg-type]


def test_nothing_else_may_import_it() -> None:
    """Prices must not reach a forecast, so no module may use this one."""
    for path in SRC.rglob("*.py"):
        if path.name == "m13_execution.py":
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import | ast.ImportFrom):
                names = [getattr(node, "module", None) or "", *(a.name for a in node.names)]
                assert not any("m13_execution" in n for n in names), path
    web = (p for p in (SRC.parents[1] / "web").rglob("*.py") if not {".venv", "node_modules"} & set(p.parts))  # noqa: E501  # fmt: skip
    assert not any("m13_execution" in p.read_text(encoding="utf-8") for p in web)


def test_fair_chances() -> None:
    assert ex.fair((1.9091, 1.9091)) == pytest.approx([0.5, 0.5])
    for method in ("power", "share"):
        assert ex.fair((1.2, 4.5), method).sum() == pytest.approx(1)
    assert ex.fair((1.2, 4.5))[1] < ex.fair((1.2, 4.5), "share")[1] < 1 / 4.5
    for bad in ((1.9,), (2.2, 2.2), (1.0, 5.0), (float("nan"), 2.0)):
        with pytest.raises(ex.Refused):
            ex.fair(bad)


def test_quotes_that_could_not_be_used() -> None:
    ex.check(quote())
    for bad in (
        {"seen": TIP},
        {"seen": TIP.replace(tzinfo=None)},
        {"line": 20.3},
        {"line": -1.0},
        {"over": 1.0},
    ):
        with pytest.raises(ex.Refused):
            ex.check(quote(**bad))
    first, last = TIP - timedelta(hours=9), TIP - timedelta(minutes=1)
    news = TIP - timedelta(hours=3)
    seen = [first, TIP - timedelta(hours=5), TIP - timedelta(hours=2), last]
    assert tuple(ex.moment(quote(seen=t), news, first, last) for t in seen) == ex.MOMENTS
    assert ex.moment(quote(), None, first, last) == "before news"


def test_a_benchmark_knows_the_better_forecast_and_the_cost() -> None:
    rng = np.random.default_rng(804)
    n = 6000
    real = rng.uniform(0.35, 0.65, n)
    stats = np.where(rng.random(n) < real, 25.0, 15.0)
    early = [TIP - timedelta(hours=3)] * n
    quotes = [quote()] * n  # every price says 50%
    never = np.zeros(n)
    good = ex.benchmark(quotes, real, never, stats, early)
    assert good["log_loss"] < good["market_log_loss"] == pytest.approx(log(2))
    assert good["overround"] == pytest.approx(0.0476, abs=1e-3)
    assert 0 < good["bets"] < n and good["return_per_unit"] > 0
    # Knowing nothing extra, every bet loses about the margin.
    noise = ex.benchmark(quotes, rng.permutation(real), never, stats, early)
    assert noise["return_per_unit"] == pytest.approx(-0.045, abs=0.04)
    # Later forecasts are refused. Pushes and absent players are not questions.
    late = ex.benchmark(quotes[:3], real[:3], never[:3], stats[:3], [TIP - timedelta(hours=1)] * 3)
    assert late == {"questions": 0, "refused": {"the forecast is newer than the price": 3}}
    for over, push in ((np.nan, 0.0), (1.2, 0.0), (0.5, 0.6), (0.5, 0.1)):
        bad = ex.benchmark([quote()], np.array([over]), np.array([push]), stats[:1], early[:1])
        assert bad["questions"] == 0 and len(bad["refused"]) == 1
    bare = [early[0].replace(tzinfo=None)]
    assert ex.benchmark(quotes[:1], real[:1], never[:1], stats[:1], bare)["questions"] == 0
    with pytest.raises(ValueError):
        ex.benchmark(quotes[:2], real[:2], never[:2], stats[:1], early[:2])


def test_a_push_gives_the_stake_back() -> None:
    """49% over, 10% push and 41% under make the over worth 0.49 * 0.91 - 0.41 = +0.036."""
    q = [quote(line=20.0, over=1.91, under=1.91)] * 4
    early = [TIP - timedelta(hours=3)] * 4
    stats = np.array([21.0, 19.0, 20.0, np.nan])
    made = ex.benchmark(q, np.full(4, 0.49), np.full(4, 0.10), stats, early)
    assert (made["questions"], made["pushes"], made["bets"]) == (3, 1, 3)
    assert made["return_per_unit"] == pytest.approx((0.91 - 1 + 0) / 3)
    p = 0.49 / 0.90
    assert made["log_loss"] == pytest.approx(-(log(p) + log(1 - p)) / 2)
    # Without the chance of a push, either side is a losing bet.
    assert ex.benchmark(q, np.full(4, 0.49), np.zeros(4), stats, early)["bets"] == 0
    assert ex.benchmark(q, np.full(4, 0.45), np.full(4, 0.10), stats, early)["bets"] == 0


def test_stored_lines_are_read_for_the_home_team(tmp_path: Path) -> None:
    rows = [
        ("open", "0022500001", -5.0, None),
        ("close", "0022500001", -7.0, "2026-01-05T00:00:00Z"),
    ]
    values = ", ".join(
        f"('{p}', '{g}', {v}, {repr(c) if c else 'NULL'}, 's')" for p, g, v, c in rows
    )
    with duckdb.connect() as db:
        db.execute(f"""COPY (SELECT *, 'regular' AS segment, 'spread' AS market FROM (VALUES {values})
            t(phase, game_id, value, quote_clock_utc, source_id)) TO '{tmp_path}/l.parquet' (FORMAT parquet)""")
    held = ex.lines(tmp_path / "l.parquet")
    opened, closed = held["open"][22500001], held["close"][22500001]
    assert (opened.value, opened.seen, closed.value, closed.seen) == (5.0, None, 7.0, TIP)
    # The home team is favored by 5 and we say 8: a win by 6, a push at 5 and a loss at 4.
    for margin, paid in ((6.0, ex.USUAL - 1), (5.0, 0.0), (4.0, -1.0)):
        one = [np.array([v]) for v in (8.0, opened.value, closed.value, margin)]
        bet = ex.bets(*one, np.array([1]))[0]
        assert (bet["return_per_unit"], bet["closing_value"]) == (pytest.approx(paid), 2.0)


def test_when_a_closing_line_was_seen() -> None:
    origin = TIP - timedelta(minutes=30)
    for minutes, want in ((-31, "before the forecast"), (-30, "in time"), (-1, "in time"), (0, "after tip-off")):  # noqa: E501  # fmt: skip
        assert ex.timing(TIP + timedelta(minutes=minutes), origin, TIP) == want
    assert ex.timing(None, origin, TIP) == "no clock"


def test_ranges_come_from_whole_weeks() -> None:
    """Every week is all good or all bad, so the range is far wider than for single games."""
    week = np.repeat(np.arange(20), 50)
    value = np.where(week % 2, 1.0, -1.0)
    parts = np.column_stack([value, np.ones(1000)])
    low, high = ex.resampled(parts, week, ex._share)
    alone = ex.resampled(parts, np.arange(1000), ex._share)
    assert high - low > 4 * (alone[1] - alone[0])


def test_line_movement() -> None:
    rng = np.random.default_rng(1)
    n = 4000
    opened = rng.normal(0, 6, n)
    truth = opened + rng.normal(0, 3, n)
    week = np.arange(n) // 50
    closed = opened + 0.4 * (truth - opened)
    margin = truth + rng.normal(0, 12, n)
    knows = ex.movement(truth, opened, closed, margin, week)
    assert knows["slope"] == pytest.approx(0.4) and knows["slope_95"] == pytest.approx([0.4, 0.4])
    assert knows["rmse"]["forecast"] < knows["rmse"]["close"] < knows["rmse"]["open"]
    first, *_, last = knows["at_open"]
    assert first["moved_our_way"] == 1.0 and last["closing_value"] > first["closing_value"] > 0
    assert last["won"] > 0.55 and last["games"] < first["games"]
    assert knows["at_close"][0]["closing_value"] == 0  # a bet at the close cannot gain from it
    blind = ex.movement(opened + rng.normal(0, 3, n), opened, closed, margin, week)
    low, high = blind["slope_95"]
    assert low < 0 < high and blind["at_open"][0]["return_per_unit"] < 0


def test_stakes_match_the_textbook_and_shrink_when_bets_win_together() -> None:
    rng = np.random.default_rng(2)
    n = 200_000
    one = (np.arange(n) < 0.55 * n).astype(float)[:, None]
    full = ex.stakes(one, [2.0], fraction=1.0, most=1.0)
    assert full[0] == pytest.approx(0.10, abs=1e-3)  # p - (1 - p) at even money
    assert ex.stakes(one, [2.0])[0] == pytest.approx(0.025, abs=1e-3)
    assert ex.stakes(one, [1.7])[0] == 0  # a losing price
    same = np.repeat(one, 2, axis=1)
    apart = np.column_stack([one[:, 0], rng.permutation(one[:, 0])])
    how = {"fraction": 1.0, "most": 1.0}
    assert ex.stakes(same, [2.0, 2.0], **how).sum() == pytest.approx(0.10, abs=2e-3)
    assert ex.stakes(apart, [2.0, 2.0], **how).sum() == pytest.approx(0.20, abs=5e-3)
    assert ex.cautious(same, [2.0, 2.0], **how).sum() == pytest.approx(0.10, abs=2e-3)
    # Bets that cover each other would get more with the links, and do not.
    cover = np.column_stack([one[:, 0], np.roll(one[:, 0], int(0.45 * n))])
    assert ex.stakes(cover, [2.0, 2.0], **how).sum() > 0.25
    assert ex.cautious(cover, [2.0, 2.0], **how).sum() == pytest.approx(0.20, abs=5e-3)
    assert ex.stakes(cover, [2.0, 2.0], fraction=1.0, most=0.05).sum() == pytest.approx(0.05)
    pushed = np.where(rng.random((n, 1)) < 0.5, np.nan, one)
    assert ex.stakes(pushed, [2.0], **how)[0] == pytest.approx(0.10, abs=5e-3)
    assert ex.stakes(np.full((10, 2), np.nan), [2.0, 2.0]).tolist() == [0.0, 0.0]
    for bad in (
        (one, [1.0]),
        (one, [2.0, 2.0]),
        (one * 2, [2.0]),
        (one, [float("nan")]),
        (one[:0], [2.0]),
    ):
        with pytest.raises(ValueError):
            ex.stakes(*bad)
