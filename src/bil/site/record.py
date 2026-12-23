"""The Track Record page (#873): forecasts against final scores, next to simple baselines.

Forecasts come from two places and are never mixed silently. ``sealed`` ones were written before
tip-off by the live runner, and an outside service may have signed the time. ``rebuilt`` ones were made later from information dated before each
game (#864). Both are scored the same way and counted apart.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence, Set
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

import numpy as np
from numpy.typing import NDArray

BINS = ((0.0, 0.2), (0.2, 0.35), (0.35, 0.5), (0.5, 0.65), (0.65, 0.8), (0.8, 1.0))
EDGE_SEASONS = 3
#: days up to and including the last game day; ``None`` is the whole season (#899)
WINDOWS: dict[str, int | None] = {"week": 7, "month": 30, "season": None}


@dataclass(frozen=True)
class Final:
    """One finished game. Margins are home minus away."""

    game: str
    season: int
    day: date
    home: str
    away: str
    neutral: bool
    margin: float


Made = Mapping[str, tuple[float, float]]  # game -> expected margin, home win probability


def home_edge(games: Sequence[Final], season: int) -> dict[str, tuple[float, float]]:
    """Every home team by the same margin: the average of the three seasons before."""
    past = [g for g in games if season - EDGE_SEASONS <= g.season < season and not g.neutral]
    if not past:
        raise ValueError("no earlier seasons for the home edge")
    edge = float(np.mean([g.margin for g in past]))
    share = float(np.mean([g.margin > 0 for g in past]))
    return {g.game: (0.0, 0.5) if g.neutral else (edge, share) for g in games if g.season == season}


def elo(games: Sequence[Final], season: int) -> dict[str, tuple[float, float]]:
    """FiveThirtyEight's published Elo recipe, untuned: results only, no players or injuries."""
    rating: dict[str, float] = {}
    out, last = {}, 0
    ordered = sorted(games, key=lambda g: (g.day, g.game))
    at = 0
    while at < len(ordered):
        today = [g for g in ordered[at:at + 40] if g.day == ordered[at].day]  # fmt: skip
        at += len(today)
        if today[0].season != last:
            rating = {t: 0.75 * r + 0.25 * 1505 for t, r in rating.items()}
            last = today[0].season
        moves = []
        for g in today:
            gap = rating.get(g.home, 1500.0) - rating.get(g.away, 1500.0) + 100 * (not g.neutral)
            chance = 1 / (1 + 10 ** (-gap / 400))
            if g.season == season:
                out[g.game] = (gap / 28, chance)
            won = g.margin > 0
            size = (abs(g.margin) + 3) ** 0.8 / (7.5 + 0.006 * (gap if won else -gap))
            moves.append((g, 20 * size * (won - chance)))
        for g, move in moves:
            rating[g.home] = rating.get(g.home, 1500.0) + move
            rating[g.away] = rating.get(g.away, 1500.0) - move
    return out


def _rmse(error: NDArray[np.float64]) -> float:
    return float(np.sqrt(np.mean(error**2)))


def _loss(chance: NDArray[np.float64], won: NDArray[np.bool_]) -> NDArray[np.float64]:
    return -np.log(np.where(won, chance, 1 - chance))


DIGITS = {"rmse": 3, "mae": 3, "log_loss": 4, "brier": 4, "winners": 4}


def score(games: Sequence[Final], made: Made, digits: Mapping[str, int] = DIGITS) -> dict[str, Any]:
    """The scores that ``digits`` names, each rounded once."""
    margin = np.array([g.margin for g in games])
    expected, chance = np.array([made[g.game] for g in games]).T
    won = margin > 0
    found = {
        "rmse": _rmse(expected - margin),
        "mae": float(np.abs(expected - margin).mean()),
        "log_loss": float(_loss(chance, won).mean()),
        "brier": float(((chance - won) ** 2).mean()),
        "winners": float(((chance > 0.5) == won).mean()),
    }
    return {k: round(found[k], n) for k, n in digits.items()}


def within(days: Mapping[str, date], name: str) -> list[str]:
    """The games of one window, given every game's day."""
    length = WINDOWS[name]
    if length is None or not days:
        return list(days)
    after = max(days.values()) - timedelta(days=length)
    return [game for game, day in days.items() if day > after]


def windows(games: Sequence[Final], made: Mapping[str, Made], digits: Mapping[str, int] = DIGITS) -> dict[str, Any]:  # noqa: E501  # fmt: skip
    """Every forecaster's scores in each window, all on the same games."""
    out = {}
    for name in WINDOWS:
        inside = set(within({g.game: g.day for g in games}, name))
        held = [g for g in games if g.game in inside]
        rows = []
        for key, forecasts in made.items() if held else ():
            right = sum((forecasts[g.game][1] > 0.5) == (g.margin > 0) for g in held)
            rows.append({"key": key, **score(held, forecasts, digits), "right": right})
        out[name] = {
            "games": len(held), "first": min(g.day for g in held).isoformat() if held else None,
            "last": max(g.day for g in held).isoformat() if held else None, "rows": rows,
        }  # fmt: skip
    return out


def calibration(games: Sequence[Final], made: Made) -> list[dict[str, Any]]:
    """Forecast against actual home win rates. ``low`` and ``high`` bound the actual rate at 95%."""
    chance = np.array([made[g.game][1] for g in games])
    won = np.array([g.margin > 0 for g in games])
    out = []
    for low, high in BINS:
        inside = (chance >= low) & ((chance < high) | (high == 1.0))
        n = int(inside.sum())
        if not n:
            continue
        rate, z = float(won[inside].mean()), 1.96  # Wilson's interval
        middle = (rate + z * z / (2 * n)) / (1 + z * z / n)
        half = z * np.sqrt(rate * (1 - rate) / n + z * z / (4 * n * n)) / (1 + z * z / n)
        out.append({
            "from": low, "to": high, "games": n, "forecast": round(float(chance[inside].mean()), 4),
            "actual": round(rate, 4), "low": round(float(middle - half), 4),
            "high": round(float(middle + half), 4),
        })  # fmt: skip
    return out


def running(games: Sequence[Final], made: Mapping[str, Made]) -> list[dict[str, Any]]:
    """Each forecaster's RMSE and log loss over all games up to the end of each day."""
    ordered = sorted(games, key=lambda g: (g.day, g.game))
    margin = np.array([g.margin for g in ordered])
    ends = [i for i, g in enumerate(ordered) if i + 1 == len(ordered) or ordered[i + 1].day > g.day]
    count = np.arange(1, len(ordered) + 1)
    out: list[dict[str, Any]] = [
        {"day": ordered[i].day.isoformat(), "games": i + 1, "rmse": {}, "log_loss": {}} for i in ends
    ]  # fmt: skip
    for name, forecasts in made.items():
        expected, chance = np.array([forecasts[g.game] for g in ordered]).T
        rmse = np.sqrt(np.cumsum((expected - margin) ** 2) / count)
        loss = np.cumsum(_loss(chance, margin > 0)) / count
        for row, i in zip(out, ends, strict=True):
            row["rmse"][name], row["log_loss"][name] = round(rmse[i], 3), round(loss[i], 4)
    return out


def forecasters(
    games: Sequence[Final], season: int, model: Made, joint: Made | None = None
) -> dict[str, Made]:
    """``joint`` is BIL-Joint, when the site's model is another one."""
    second = {} if joint is None else {"joint": joint}
    return {"jalen": model, **second, "elo": elo(games, season), "home": home_edge(games, season)}


def track_record(
    games: Sequence[Final], season: int, rebuilt: Made, sealed: Made, played: int,
    signed: Set[str] = frozenset(), joint: Made | None = None,
) -> dict[str, Any]:  # fmt: skip
    """The whole page. A sealed forecast replaces the rebuilt one of the same game.

    ``signed`` are the sealed ones with an outside service's time from before tip-off.
    """
    done = sorted((g for g in games if g.season == season), key=lambda g: (g.day, g.game))
    model = {**rebuilt, **sealed}
    missing = [g.game for g in done if g.game not in model]
    if missing:
        raise ValueError(f"finished games without a forecast: {missing[:3]}")
    arms = forecasters(games, season, model, joint)
    live = [g for g in done if g.game in sealed]
    return {
        "season": season, "games": len(done), "played": played, "sealed": len(live), "signed": sum(g.game in signed for g in live),
        "first": done[0].day.isoformat() if done else None,
        "last": done[-1].day.isoformat() if done else None,
        "rows": [{"key": k, **score(done, v)} for k, v in arms.items()] if done else [],
        "sealed_rows": [{"key": k, **score(live, v)} for k, v in arms.items()] if live else [],
        "windows": windows(done, arms),
        "calibration": calibration(done, model) if done else [],
        "running": running(done, arms) if done else [],
        "log": [
            {"game_id": g.game, "date": g.day.isoformat(), "home": g.home, "away": g.away,
             "margin": round(model[g.game][0], 1), "chance": round(model[g.game][1], 3),
             "actual": int(g.margin), "sealed": g.game in sealed,
             "signed": g.game in signed}
            for g in reversed(done)
        ],
    }  # fmt: skip
