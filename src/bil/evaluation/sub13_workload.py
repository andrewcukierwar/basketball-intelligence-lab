"""Forecast before grading. Player-union errors weighted equally across team-games (#727)."""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Mapping, Sequence
from itertools import chain
from statistics import fmean
from typing import Any

from bil.data.sub13_reports import Report
from bil.evaluation.sub13_baseline import DEV
from bil.models.m12_direct_margin_v2 import GameExampleV2
from bil.models.sub13_minutes import ARMS, Arm, Workload, project
from bil.models.team_outcomes import BoxIndex, oracle_minutes

Pair = tuple[Workload, Workload]
Panel = Mapping[int, Pair]


def workloads(
    games: Sequence[GameExampleV2], index: BoxIndex, reports: Mapping[int, Report]
) -> dict[int, Pair]:
    result: dict[int, Pair] = {}
    for g in games:
        report = reports.get(g.game_id)
        if report and report.teams != (g.away_team, g.home_team):
            raise ValueError(f"orientation mismatch at {g.game_id}")
        if g.game_id in result:
            raise ValueError("duplicate workload game")
        result[g.game_id] = (
            project(index, g.season, g.home_team, g.day, report),
            project(index, g.season, g.away_team, g.day, report),
        )
    return result


def supported(pair: Pair) -> bool:
    return all(side.reason == "reported" for side in pair)


def heavy(pair: Pair) -> bool:
    return sum(side.lost for side in pair) >= 30


def minute_errors(
    side: Workload, actual: Mapping[int, float]
) -> dict[Arm, tuple[float, float, float]]:
    if not actual or not math.isclose(sum(actual.values()), 240) or set(side.minutes) != set(ARMS):
        raise ValueError("missing actual or workload arm")
    union = set(actual).union(*side.minutes.values())
    result: dict[Arm, tuple[float, float, float]] = {}
    for name, minutes in side.minutes.items():
        if not math.isclose(sum(minutes.values()), 240) or min(minutes.values()) < 0:
            raise ValueError("invalid projected minutes")
        errors = [minutes.get(p, 0) - actual.get(p, 0) for p in sorted(union)]
        result[name] = (
            fmean(abs(x) for x in errors),
            fmean(x * x for x in errors),
            math.fsum(minutes.get(p, 0) for p, m in actual.items() if m > 0) / 240,
        )
    return result


def summarize(games: Sequence[GameExampleV2], panel: Panel, index: BoxIndex) -> dict[str, Any]:
    sides = list(chain.from_iterable(panel[g.game_id] for g in games))
    losses = [
        minute_errors(side, oracle_minutes(index, g.game_id_str, team))
        for g in games
        for side, team in zip(panel[g.game_id], (g.home_team, g.away_team), strict=True)
    ]
    summary: dict[str, Any] = {
        "games": len(games),
        "both": sum(supported(panel[g.game_id]) for g in games),
        "team_reasons": dict(Counter(s.reason for s in sides)),
        "unmatched": sum(s.unmatched for s in sides),
    }
    if losses:
        summary["arms"] = {
            arm: {
                "mae": fmean(x[arm][0] for x in losses),
                "rmse": math.sqrt(fmean(x[arm][1] for x in losses)),
                "participant_share": fmean(x[arm][2] for x in losses),
            }
            for arm in ARMS
        }
    return summary


def minute_report(games: Sequence[GameExampleV2], panel: Panel, index: BoxIndex) -> dict[str, Any]:
    scopes = {
        str(s): [g for g in games if g.season == s] for s in sorted({g.season for g in games})
    }
    scopes.update(
        pooled=list(games),
        heavy=[g for g in games if heavy(panel[g.game_id])],
        unsupported=[g for g in games if not supported(panel[g.game_id])],
    )
    return {k: summarize(rows, panel, index) for k, rows in scopes.items()}


def select_minutes(development: Mapping[str, Any]) -> Arm:
    if set(development) != {"2021", "2022", "pooled", "heavy", "unsupported"}:
        raise ValueError("expected only the two development seasons")
    eligible = [
        a
        for a in ARMS[1:]
        if all(
            development[str(year)]["arms"][a]["mae"]
            < development[str(year)]["arms"]["pure39"]["mae"]
            for year in DEV
        )
    ]
    return min(
        eligible, key=lambda arm: float(development["pooled"]["arms"][arm]["mae"]), default="pure39"
    )
