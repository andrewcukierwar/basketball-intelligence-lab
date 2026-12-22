"""How rotations tighten in the playoffs (#793, part 5).

Protocol: docs/research/m12-horizons-protocol.md.
"""

from __future__ import annotations

from collections import defaultdict, deque
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
from numpy.typing import NDArray

from bil.evaluation.m12_horizon_inputs import Inputs
from bil.evaluation.m12_totals import mean_difference
from bil.evaluation.sub13_baseline import DEV, STRESS

FloatArray = NDArray[np.float64]
PLAYOFF_ARMS = ("flat", "tight", "round", "series")
POWERS = np.round(np.arange(0.8, 3.51, 0.1), 1)
BLENDS = (0.0, 0.5, 1.0, 2.0, 4.0, 8.0, 1e9)  # series games worth as much as the rule
TEAM_MINUTES, MOST = 240.0, 44.0
CANDIDATE_GAMES = 5


@dataclass(frozen=True)
class TeamGame:
    season: int
    round: int
    series: int
    number: int  # game of the series
    usual: FloatArray  # regular-season minutes per game of the likely players
    so_far: FloatArray  # their mean minutes in the series so far
    lately: FloatArray  # their mean minutes in the last five games
    real: FloatArray


def share_out(weight: FloatArray) -> FloatArray:
    """Scale to a team's 240 minutes with nobody above the cap."""
    out = np.zeros_like(weight)
    free = weight > 0
    left = TEAM_MINUTES
    while free.any():
        trial = weight * left / weight[free].sum()
        over = free & (trial > MOST)
        if not over.any():
            out[free] = trial[free]
            break
        out[over] = MOST
        left -= MOST * over.sum()
        free &= ~over
    return out


def rule(g: TeamGame, power: float, blend: float = 1e9) -> FloatArray:
    base = share_out(g.usual**power)
    if g.number > 1 and blend < 1e9:
        played = g.number - 1
        base = share_out((blend * base + played * g.so_far) / (blend + played))
    return base


def playoff_games(d: Inputs) -> list[TeamGame]:
    """Team games in order. Play-in games are excluded; overtime minutes are scaled to 240."""
    b = d.box
    minutes = b["values"][:, 0]
    regular: dict[tuple[int, int, int], list[float]] = defaultdict(list)
    team_games: dict[tuple[int, int], dict[int, float]] = {}
    order: list[tuple[int, int]] = []
    sides: dict[int, set[int]] = defaultdict(set)
    seasons: dict[int, int] = {}
    for i in range(minutes.size):
        season, game, team, player = (int(b[k][i]) for k in ("season", "game", "team", "player"))
        kind = game // 10**7
        if kind == 5:
            continue
        key = (game, team)
        if key not in team_games:
            team_games[key] = {}
            order.append(key)
        team_games[key][player] = float(minutes[i])
        sides[game].add(team)
        seasons[game] = season
        if kind == 2:
            regular[season, team, player].append(float(minutes[i]))
    usual = {k: float(np.mean(v)) for k, v in regular.items()}
    recent: dict[int, deque[dict[int, float]]] = defaultdict(lambda: deque(maxlen=CANDIDATE_GAMES))
    foes: dict[tuple[int, int], list[int]] = defaultdict(list)
    log: dict[tuple[int, int, int], list[dict[int, float]]] = defaultdict(list)
    out = []
    for game, team in order:
        season, who = seasons[game], team_games[game, team]
        total = sum(who.values())
        real = {p: m * TEAM_MINUTES / total for p, m in who.items()}
        if game // 10**7 == 4:
            foe = next(t for t in sides[game] if t != team)
            if foe not in foes[season, team]:
                foes[season, team].append(foe)
            stage = foes[season, team].index(foe) + 1
            before = log[season, team, foe]
            likely = sorted(p for p in set().union(*recent[team]) if (season, team, p) in usual)
            series = season * 10**6 + (min(team, foe) % 1000) * 1000 + max(team, foe) % 1000
            out.append(TeamGame(
                season, stage, series, len(before) + 1,
                np.array([usual[season, team, p] for p in likely]),
                np.array([np.mean([g.get(p, 0.0) for g in before]) if before else 0.0 for p in likely]),  # noqa: E501
                np.array([np.mean([g.get(p, 0.0) for g in recent[team]]) for p in likely]),
                np.array([real.get(p, 0.0) for p in likely]),
            ))  # fmt: skip
            before.append(real)
        recent[team].append(real)
    return out


def miss(g: TeamGame, forecast: FloatArray) -> float:
    return float(np.abs(forecast - g.real).sum())


def fit_rules(past: Sequence[TeamGame]) -> dict[str, Any]:
    """Powers and blend with the lowest average error on earlier postseasons."""
    table = np.array([[miss(g, rule(g, p)) / g.real.size for p in POWERS] for g in past])
    stage = np.array([min(g.round, 4) for g in past])
    overall = float(POWERS[int(np.argmin(table.sum(0)))])
    by_round = {k: float(POWERS[int(np.argmin(table[stage == k].sum(0)))]) for k in range(1, 5)}
    blends = [
        sum(miss(g, rule(g, by_round[min(g.round, 4)], b)) / g.real.size for g in past)
        for b in BLENDS
    ]
    return {"power": overall, "by_round": by_round, "blend": BLENDS[int(np.argmin(blends))]}


def playoff_report(d: Inputs) -> dict[str, Any]:
    games = playoff_games(d)
    cells: dict[str, dict[str, list[Any]]] = {}
    rules = {}
    for label, years in (("dev", DEV), ("stress", STRESS)):
        rows: dict[str, list[Any]] = defaultdict(list)
        for season in years:
            fit = fit_rules([g for g in games if g.season < season])
            rules[str(season)] = {**fit, "by_round": {str(k): v for k, v in fit["by_round"].items()}}  # noqa: E501  # fmt: skip
            for g in (g for g in games if g.season == season):
                own = fit["by_round"][min(g.round, 4)]
                forecasts = {"flat": rule(g, 1.0), "tight": rule(g, fit["power"]), "round": rule(g, own), "series": rule(g, own, fit["blend"])}  # noqa: E501  # fmt: skip
                for a, f in forecasts.items():
                    rows[a].append(miss(g, f) / g.real.size)
                rows["last_five"].append(miss(g, share_out(g.lately)) / g.real.size)
                top = np.argsort(-g.usual, kind="stable")[:5]
                bench = np.argsort(-g.usual, kind="stable")[8:]
                rows["series_id"].append(g.series)
                rows["starters"].append([g.usual[top].mean(), g.real[top].mean(), forecasts["series"][top].mean()])  # noqa: E501  # fmt: skip
                rows["bench"].append([share_out(g.usual)[bench].sum(), g.real[bench].sum(), forecasts["series"][bench].sum()])  # noqa: E501  # fmt: skip
        cells[label] = rows

    def gap(label: str, a: str, b: str) -> dict[str, Any]:
        rows = cells[label]
        return mean_difference(np.array(rows[a]) - np.array(rows[b]), np.array(rows["series_id"]))

    chosen, steps = "flat", {}
    for a in PLAYOFF_ARMS[1:]:
        steps[a] = {"against": chosen, **gap("dev", a, chosen)}
        if steps[a]["ci95"][1] < 0:
            chosen = a
    return {
        "chosen": chosen, "development_steps": steps, "rules": rules,
        "periods": {
            label: {
                "team_games": len(rows["flat"]),
                "mae": {a: float(np.mean(rows[a])) for a in (*PLAYOFF_ARMS, "last_five")},
                "steps": {a: gap(label, a, b) for a, b in zip(PLAYOFF_ARMS[1:], PLAYOFF_ARMS[:-1], strict=True)},  # noqa: E501
                "chosen_minus_flat": gap(label, chosen, "flat"),
                "chosen_minus_last_five": gap(label, chosen, "last_five"),
                "top_five_minutes": np.mean(rows["starters"], axis=0).tolist(),
                "ninth_man_on_minutes": np.mean(rows["bench"], axis=0).tolist(),
            }
            for label, rows in cells.items()
        },
    }  # fmt: skip
