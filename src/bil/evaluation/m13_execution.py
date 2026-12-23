"""Offline checks against market prices: fair odds, line movement, and stake sizes (#804).

**Evaluation only.** No other module may import this one, and nothing here may feed a forecast. It
places no bets and names no source: callers pass files. Three parts:

* ``benchmark`` scores forecasts of player stats against prices for the same questions. **No
  approved source of such prices exists**, so it has only run on made-up quotes.
* ``movement`` asks whether opening spreads move toward a forecast by the close.
* ``stakes`` sizes several bets at once from joint draws, by expected log growth.

``python -m bil.evaluation.m13_execution --run DIR --lines FILE --games FILE --output DIR`` runs the
second part on sealed forecasts and #671's stored lines. ``--games`` is #785's table of games.
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from math import isfinite
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray
from scipy.optimize import brentq, minimize  # type: ignore[import-untyped]

FloatArray = NDArray[np.float64]
USUAL = 1.9091  # decimal price of the usual -110, for lines stored without a price
LINES_SHA256 = "322bfd8c37090024a49de1aaf0093e94724795f133e14a33ad5e7d0bfb4467e7"
LIMITS = (0.0, 1.0, 2.0, 4.0)  # points between a forecast and a line
SMALL = 0.5  # points of line-up change, home less away. Changes on both sides cancel out.
#: When a quote was taken. The middle two need quotes with a clock.
MOMENTS = ("open", "before news", "after news", "close")


class Refused(ValueError):
    pass


# --- prices ----------------------------------------------------------------------------------


def fair(prices: Sequence[float], method: str = "power") -> FloatArray:
    """Chances implied by decimal prices of every outcome of one bet, without the margin.

    ``power`` raises each implied chance to the same power until they add up to 1, which takes more
    margin from long shots. ``share`` divides them by their sum.
    """
    raw = 1 / np.asarray(prices, dtype=np.float64)
    if len(raw) < 2 or not np.isfinite(raw).all() or (raw >= 1).any() or (raw <= 0).any():
        raise Refused("every outcome needs a decimal price above 1")
    if raw.sum() < 1:
        raise Refused("the implied chances add up to less than 1")
    if method == "share":
        return np.asarray(raw / raw.sum())
    if method != "power":
        raise ValueError(method)
    k = brentq(lambda k: float((raw**k).sum()) - 1, 1.0, 50.0)
    return np.asarray(raw**k)


@dataclass(frozen=True)
class Quote:
    """One book's two-sided price for one stat line. Times are when the price was seen."""

    game: str
    player: int
    stat: str
    line: float
    over: float
    under: float
    seen: datetime
    tip: datetime
    book: str


def check(q: Quote) -> None:
    """Refuse a quote that could not have been used, or that says nothing."""
    if q.seen.tzinfo is None or q.tip.tzinfo is None:
        raise Refused("a time has no timezone")
    if q.seen >= q.tip:
        raise Refused("the price was seen after tip-off")
    if not isfinite(q.line) or q.line < 0 or (2 * q.line) % 1:
        raise Refused("the line is not a whole or half number")
    fair((q.over, q.under))


def moment(q: Quote, news: datetime | None, first: datetime, last: datetime) -> str:
    """Whether a quote is the first, the last, or came before or after the injury news."""
    if q.seen == last:
        return "close"
    if q.seen == first:
        return "open"
    return "after news" if news and q.seen >= news else "before news"


def benchmark(
    quotes: Sequence[Quote], over: FloatArray, push: FloatArray, stats: FloatArray,
    forecast_made: Sequence[datetime],
) -> dict[str, Any]:  # fmt: skip
    """Our chances against the price's, on the same questions.

    ``over`` and ``push`` are our chances that the stat ends above the line and exactly on it, as
    #800's draws give them. A question counts only if the forecast was made no later than the quote
    was seen. Players who did not play (``nan``) are left out. Log loss and Brier score compare the
    chance of the over if there is no push, on questions without one, since a price says nothing
    about pushes. ``return_per_unit`` bets one unit, returned at a push, wherever the forecast says
    that the offered price is worth it.
    """
    if not len(quotes) == len(over) == len(push) == len(stats) == len(forecast_made):
        raise ValueError("one chance, result and time for each quote")
    kept = []
    refused: dict[str, int] = {}
    for i, q in enumerate(quotes):
        try:
            check(q)
            if forecast_made[i].tzinfo is None:
                raise Refused("a time has no timezone")
            if forecast_made[i] > q.seen:
                raise Refused("the forecast is newer than the price")
            if not (
                over[i] >= 0 and push[i] >= 0 and over[i] + push[i] <= 1 + 1e-9 and push[i] < 1
            ):
                raise Refused("the chances are not chances")
            if q.line % 1 and push[i] > 0:
                raise Refused("a half-point line cannot push")
        except Refused as error:
            refused[str(error)] = refused.get(str(error), 0) + 1
            continue
        if np.isfinite(stats[i]):
            kept.append(i)
    if not kept:
        return {"questions": 0, "refused": refused}
    result = np.sign([stats[i] - quotes[i].line for i in kept])
    p = np.column_stack([over[kept], np.maximum(1 - over[kept] - push[kept], 0)])
    prices = np.array([[quotes[i].over, quotes[i].under] for i in kept])
    settled = result != 0
    y = (result[settled] > 0).astype(np.float64)
    ours = np.clip(p[:, 0] / p.sum(1), 1e-4, 1 - 1e-4)[settled]
    theirs = np.array([fair(q)[0] for q in prices])[settled]
    gain = p * (prices - 1) - p[:, ::-1]
    side = gain.argmax(1)
    bet = gain.max(1) > 0
    mine = result * np.where(side == 0, 1, -1)
    paid = np.where(mine > 0, prices[np.arange(len(side)), side] - 1, mine)[bet]
    score = {
        "log_loss": _loss(y, ours), "market_log_loss": _loss(y, theirs),
        "brier": float(((ours - y) ** 2).mean()), "market_brier": float(((theirs - y) ** 2).mean()),
    } if len(y) else {}  # fmt: skip
    return {
        "questions": len(kept), "pushes": int((~settled).sum()), "refused": refused, **score,
        "overround": float(((1 / prices).sum(1) - 1).mean()), "bets": int(bet.sum()),
        "return_per_unit": float(paid.mean()) if bet.any() else None,
    }  # fmt: skip


def _loss(y: FloatArray, p: FloatArray) -> float:
    return float(-(y * np.log(p) + (1 - y) * np.log(1 - p)).mean())


# --- line movement ----------------------------------------------------------------------------


def resampled(
    parts: FloatArray, week: NDArray[np.int64], ratio: Any, draws: int = 5000
) -> list[float]:
    """A 95% interval of ``ratio(sums)``, where ``sums`` adds up ``parts`` over resampled weeks."""
    _, at = np.unique(week, return_inverse=True)
    sums = np.zeros((len(np.unique(week)), parts.shape[1]))
    np.add.at(sums, at, parts)
    rng = np.random.default_rng(804)
    picks = rng.integers(0, len(sums), (draws, len(sums)))
    values = np.array([ratio(sums[p].sum(0)) for p in picks])
    return [float(v) for v in np.nanquantile(values, (0.025, 0.975))]


def _share(s: FloatArray) -> float:
    return float(s[0] / s[1]) if s[1] else float("nan")


def bets(
    forecast: FloatArray, line: FloatArray, closed: FloatArray, margin: FloatArray, week: NDArray[np.int64],
    limits: Sequence[float] = LIMITS,
) -> list[dict[str, Any]]:  # fmt: skip
    """One unit at ``line`` on the side the forecast prefers, wherever they differ by over a limit.

    ``closing_value`` is how many points the line then moves our way. ``won`` leaves out pushes. At
    the usual price a bet must win 52.4% to break even.
    """
    out = []
    gap = forecast - line
    for limit in limits:
        m = np.abs(gap) > limit
        if not m.any():
            continue
        side = np.sign(gap[m])
        value, result = side * (closed[m] - line[m]), side * (margin[m] - line[m])
        push, moved = result == 0, value != 0
        paid = np.where(push, 0.0, np.where(result > 0, USUAL - 1, -1.0))
        one = np.ones(len(value))
        out.append({
            "gap_over": limit, "games": int(m.sum()), "closing_value": float(value.mean()),
            "closing_value_95": resampled(np.column_stack([value, one]), week[m], _share),
            "moved_our_way": float((value[moved] > 0).mean()) if moved.any() else None,
            "won": float((result[~push] > 0).mean()) if not push.all() else None,
            "return_per_unit": float(paid.mean()),
            "return_95": resampled(np.column_stack([paid, one]), week[m], _share),
        })  # fmt: skip
    return out


def movement(
    forecast: FloatArray, opened: FloatArray, closed: FloatArray, margin: FloatArray, week: NDArray[np.int64],
) -> dict[str, Any]:  # fmt: skip
    """All in points for the home team. ``slope`` is the part of our gap that the line closes.

    ``slope`` is a regression through zero, not the mean share of each gap. A forecast that knows more
    than the opening line, such as who is hurt, gains here without any skill.
    """
    gap, move = forecast - opened, closed - opened
    parts = np.column_stack([gap * move, gap * gap])
    return {
        "games": len(gap), "slope": _share(parts.sum(0)), "slope_95": resampled(parts, week, _share),
        "rmse": {n: float(np.sqrt(((v - margin) ** 2).mean()))
                 for n, v in (("open", opened), ("forecast", forecast), ("close", closed))},
        "at_open": bets(forecast, opened, closed, margin, week),
        "at_close": bets(forecast, closed, closed, margin, week),
    }  # fmt: skip


# --- stake sizes ------------------------------------------------------------------------------


def stakes(
    outcomes: FloatArray, prices: Sequence[float], fraction: float = 0.25, most: float = 0.1
) -> FloatArray:
    """Shares of the bankroll for bets placed together: ``fraction`` of the full Kelly stakes.

    ``outcomes`` is draws x bets: 1 won, 0 lost, ``nan`` returned. The full stakes maximize the mean
    log growth over the draws, so bets that win together get less. ``most`` caps the sum staked.
    """
    price = np.asarray(prices, dtype=np.float64)
    if outcomes.ndim != 2 or outcomes.shape[1] != len(price) or not len(outcomes):
        raise ValueError("draws of each bet, and one price per bet")
    if not np.isfinite(price).all() or (price <= 1).any():
        raise ValueError("a decimal price is above 1")
    if not 0 < fraction <= 1 or not 0 < most <= 1:
        raise ValueError("fraction and most are shares")
    if not np.isin(outcomes[~np.isnan(outcomes)], (0.0, 1.0)).all():
        raise ValueError("an outcome is 1, 0 or nan")
    back = np.where(np.isnan(outcomes), 0.0, outcomes * price - 1)
    n = len(price)

    def cost(w: FloatArray) -> tuple[float, FloatArray]:
        wealth = np.maximum(1 + back @ w, 1e-9)
        return -float(np.log(wealth).mean()), -(back / wealth[:, None]).mean(0)

    found = minimize(
        cost, np.full(n, 1e-3 / n), jac=True, method="SLSQP", bounds=[(0, 1)] * n,
        constraints={"type": "ineq", "fun": lambda w: 0.999 - w.sum(), "jac": lambda w: -np.ones(n)},
        options={"ftol": 1e-12, "maxiter": 500},
    )  # fmt: skip
    if not found.success:
        raise ArithmeticError(found.message)
    w = np.clip(found.x, 0, 1) * fraction
    w[np.isnan(outcomes).all(0)] = 0.0  # never settled, so any stake is as good as none
    w[w < 1e-6] = 0.0
    return np.asarray(w * min(1.0, most / max(w.sum(), 1e-12)))


def unlinked(outcomes: FloatArray, seed: int = 804) -> FloatArray:
    """The same bets with each one's draws shuffled, as if they had nothing to do with each other."""
    rng = np.random.default_rng(seed)
    return np.column_stack([rng.permutation(c) for c in outcomes.T])


def cautious(outcomes: FloatArray, prices: Sequence[float], **how: float) -> FloatArray:
    """For each bet, the smaller stake with and without the simulator's links between bets.

    #800 found that links between different players are not shown to be right.
    """
    linked, apart = (stakes(o, prices, **how) for o in (outcomes, unlinked(outcomes)))
    return np.minimum(linked, apart)


# --- the study --------------------------------------------------------------------------------


@dataclass(frozen=True)
class Line:
    value: float  # points for the home team
    seen: datetime | None
    source: str


def timing(seen: datetime | None, origin: datetime, tip: datetime) -> str:
    """Whether a closing line was seen between the forecast and the real tip-off."""
    if seen is None:
        return "no clock"
    if seen < origin:
        return "before the forecast"
    return "after tip-off" if seen >= tip else "in time"


def lines(path: Path) -> dict[str, dict[int, Line]]:
    """Home spreads of record by phase, in points for the home team."""
    import duckdb

    with duckdb.connect() as db:
        rows = db.execute(
            "SELECT phase, game_id, -value, quote_clock_utc, source_id FROM read_parquet(?) WHERE segment = 'regular' "
            "AND market = 'spread' AND isfinite(value)", [str(path)],
        ).fetchall()  # fmt: skip
    out: dict[str, dict[int, Line]] = {"open": {}, "close": {}}
    for phase, game, value, seen, source in rows:
        if int(game) in out[phase]:
            raise Refused("two lines of record for one game")
        out[phase][int(game)] = Line(float(value), _clock(seen) if seen else None, str(source))
    return out


def _clock(text: str) -> datetime:
    at = datetime.fromisoformat(text.replace("Z", "+00:00"))
    if at.tzinfo is None:
        raise Refused("a time has no timezone")
    return at


def main() -> None:
    from bil.data.pilot_sources import sha256_file
    from bil.evaluation.sub13_development import private_output, write

    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("run", "lines", "games", "output"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    a = parser.parse_args()
    private_output(a.output)
    record = json.loads((a.run / "results.json").read_text())
    if sha256_file(a.run / "predictions.json") != record["predictions_sha256"]:
        raise Refused("the sealed forecasts changed")
    if sha256_file(a.lines) != LINES_SHA256:
        raise Refused("not #671's lines")
    saved: Mapping[str, Mapping[str, Sequence[float]]] = json.loads((a.run / "predictions.json").read_text())  # noqa: E501  # fmt: skip
    held = lines(a.lines)
    games = [
        g for g in _games(a.games)
        if g["id"] in held["open"] and g["id"] in held["close"] and str(g["id"]) in saved["v10"]
    ]  # fmt: skip
    if len({g["id"] for g in games}) < len(games):
        raise Refused("a game is listed twice")
    for g in games:
        g["timing"] = timing(held["close"][g["id"]].seen, g["origin"], g["tip"])
    out: dict[str, Any] = {
        "label": "retrospective_exposed", "evaluation_only": True, "games": len(games),
        "inputs": {"predictions": record["predictions_sha256"], "lines": LINES_SHA256, "games": sha256_file(a.games)},
        "closing_times": dict(Counter(g["timing"] for g in games)),
        "sources": dict(Counter(" to ".join(held[k][g["id"]].source for k in ("open", "close")) for g in games)),
    }  # fmt: skip
    print(json.dumps({k: out[k] for k in ("closing_times", "sources")}))
    parts = {str(y): [g for g in games if g["season"] == y] for y in sorted({g["season"] for g in games})}  # noqa: E501  # fmt: skip
    parts["all"] = games
    parts["small net line-up change"] = [g for g in games if abs(g["news"]) < SMALL]
    parts["closing line in time"] = [g for g in games if g["timing"] == "in time"]
    for arm in ("v10", "joint_context"):
        out[arm] = {name: _part(mine, saved[arm], held) for name, mine in parts.items()}
    a.output.mkdir(parents=True)
    write(a.output / "results.json", out)
    for arm in ("v10", "joint_context"):
        for name, r in out[arm].items():
            print(arm, name, r["games"], "slope", _short([r["slope"], *r["slope_95"]]), r["rmse"])
            for where in ("at_open", "at_close"):
                for b in r[where]:
                    print("  ", where, b["gap_over"], b["games"], _short([b["closing_value"], b["won"], b["return_per_unit"], *b["return_95"]]))  # noqa: E501  # fmt: skip


def _short(values: Sequence[float]) -> list[float]:
    return [round(v, 3) for v in values]


def _games(path: Path) -> list[dict[str, Any]]:
    held = json.loads(path.read_text())
    rows = held["games"] if isinstance(held, dict) else held
    return [
        {"id": int(r["game_id"]), "season": int(r["season"]), "margin": float(r["margin"]), "news": float(r["news"]),
         "origin": _clock(r["origin"]), "tip": _clock(r["tip_at"]),
         "week": (d := date.fromisoformat(r["game_date"])).toordinal() - d.weekday()}
        for r in rows
    ]  # fmt: skip


def _part(
    games: Sequence[Mapping[str, Any]], made: Mapping[str, Sequence[float]],
    held: Mapping[str, Mapping[int, Line]],
) -> dict[str, Any]:  # fmt: skip
    return movement(
        np.array([made[str(g["id"])][0] for g in games]),
        np.array([held["open"][g["id"]].value for g in games]),
        np.array([held["close"][g["id"]].value for g in games]),
        np.array([g["margin"] for g in games]),
        np.array([g["week"] for g in games], dtype=np.int64),
    )


if __name__ == "__main__":
    main()
