"""An expanding, development-only correction to unconditional Return minutes (#735)."""

from __future__ import annotations

import math
from collections import Counter, defaultdict, deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from itertools import groupby
from statistics import fmean
from typing import NamedTuple

import numpy as np
from numpy.typing import NDArray
from sklearn.ensemble import HistGradientBoostingRegressor  # type: ignore[import-untyped]
from threadpoolctl import threadpool_limits  # type: ignore[import-untyped]

from bil.data.sub13_reports import Report
from bil.evaluation.sub13_baseline import DEV
from bil.evaluation.sub13_rotation import Game
from bil.evaluation.sub13_workload import Pair, Panel
from bil.models.availability_minutes import WEIGHTS, _earlier
from bil.models.sub13_minutes import Workload, allocate
from bil.models.team_outcomes import BoxIndex, oracle_minutes

MIN_ROWS = 2000
Vector = NDArray[np.float64]


class Features(NamedTuple):
    pure39: float
    weighted: float
    projected: float
    ahead: int
    remaining: int
    outs: int
    lost: float
    largest: float
    listed: bool
    weight: float
    history: int
    last: float
    participation3: float
    participation10: float
    conditional: float
    last_positive: float
    trailing: int
    days: int
    previous_report: bool
    previous_out: bool
    reports: int
    reported_out: int


@dataclass(frozen=True)
class TeamRows:
    # Game, team and player IDs are joins only. Only Features enters the fit.
    game: Game
    team: str
    side: Workload
    players: tuple[int, ...]
    inputs: tuple[Features, ...]


def _statuses(report: Report, team: str) -> dict[int, str] | None:
    statuses = report.team_statuses(team)
    if statuses is None or (not statuses and report.unmatched(team)):
        return None
    if report.published is None or report.published > report.origin:
        raise ValueError("status outside its cutoff")
    return statuses


def features(
    game: Game,
    team: str,
    side: Workload,
    index: BoxIndex,
    reports: Mapping[int, Report],
) -> TeamRows:
    """Only for a supported team. Earlier appearances use the #727 pool exactly."""
    report = reports[game.game_id]
    status = _statuses(report, team)
    if side.reason != "reported" or status is None or report.day != game.day:
        raise ValueError("expected supported team and report")
    base = side.minutes["pure39"]
    projected = side.minutes["return"]
    outs = {p for p in base if status.get(p) == "out"}
    if projected.keys() != base.keys() - outs or len(projected) < 5:
        raise ValueError("Return changed the eligible player pool")

    history = _earlier(index, game.season, team, game.day) or _earlier(
        index, game.season - 1, team, game.day
    )
    boxes = []
    earlier = []
    for day, gid in history:
        prior = reports.get(int(gid))
        if prior and (prior.day != day or prior.origin >= report.origin):
            raise ValueError("invalid prior report date or clock")
        earlier.append(_statuses(prior, team) if prior else None)
        box = index.minutes[gid, team]
        total = math.fsum(box.values())
        if not math.isfinite(total) or total <= 0:
            raise ValueError("invalid historical workload")
        boxes.append({p: 240 * m / total for p, m in box.items()})

    players = tuple(sorted(projected))
    rows = []
    for p in players:
        observed = [b.get(p, 0.0) for b in boxes]
        active = [i for i, value in enumerate(observed) if value > 0]
        if not active:
            raise ValueError("player has no past workload")
        last = active[-1]
        rows.append(
            Features(
                base[p],
                side.minutes["weighted"][p],
                projected[p],
                sum(m > projected[p] for m in projected.values()),
                len(players),
                len(outs),
                side.lost,
                side.largest,
                p in status,
                WEIGHTS.get(status.get(p, ""), 1.0),
                len(history),
                observed[-1],
                fmean(m > 0 for m in observed[-3:]),
                len(active) / len(history),
                fmean(observed[i] for i in active[-5:]),
                observed[last],
                len(history) - 1 - last,
                min(60, (game.day - history[last][0]).days),
                earlier[-1] is not None,
                (earlier[-1] or {}).get(p) == "out",
                sum(x is not None for x in earlier),
                sum((x or {}).get(p) == "out" for x in earlier),
            )
        )
    return TeamRows(game, team, side, players, tuple(rows))


def reconcile(team: TeamRows, delta: Vector) -> Workload | None:
    """Use a separate panel, preserving all original vectors and absence features."""
    if delta.shape != (len(team.players),) or not np.isfinite(delta).all():
        raise ValueError("invalid workload adjustment")
    weights = {
        p: max(0.0, team.side.minutes["return"][p] + float(d))
        for p, d in zip(team.players, delta, strict=True)
    }
    projected = allocate(weights)
    if projected is None:
        return None
    # Reuse the existing #728 substitution and grading path on this new panel.
    return replace(team.side, minutes={**team.side.minutes, "return": projected})


def learn(
    games: Sequence[Game], index: BoxIndex, reports: Mapping[int, Report], panel: Panel
) -> tuple[dict[int, Pair], dict[str, dict[str, int]]]:
    """Only read training outcomes as their teams leave the maturity queue."""
    if (
        not games
        or len(games) != len(panel)
        or {g.game_id for g in games} != panel.keys()
        or any(g.season not in DEV for g in games)
        or any(a.day > b.day for a, b in zip(games, games[1:]))
    ):
        raise ValueError("expected ordered development games and complete panel")

    pending: deque[TeamRows] = deque()
    x: list[Features] = []
    y: list[float] = []
    changed: dict[tuple[int, str], Workload] = {}
    usage: dict[int, Counter[str]] = defaultdict(Counter)
    for _, group in groupby(games, key=lambda g: g.week_monday_ord):
        batch = list(group)
        counts = usage[batch[0].season]
        cutoff = batch[0].day.toordinal()
        while pending and pending[0].game.known_ord < cutoff:
            team = pending.popleft()
            actual = oracle_minutes(index, team.game.game_id_str, team.team)
            if not actual or not math.isclose(sum(actual.values()), 240):
                raise ValueError("invalid matured team label")
            x.extend(team.inputs)
            y.extend(actual.get(p, 0) - team.side.minutes["return"][p] for p in team.players)

        current = []
        for g in batch:
            for name, side in zip((g.home_team, g.away_team), panel[g.game_id], strict=True):
                if side.reason != "reported":
                    counts["unsupported"] += 1
                    continue
                current.append(features(g, name, side, index, reports))
        pending.extend(current)
        if not current or len(x) < MIN_ROWS:
            counts["warmup"] += len(current)
            continue

        model = HistGradientBoostingRegressor(
            loss="squared_error",
            max_iter=80,
            learning_rate=0.06,
            max_leaf_nodes=9,
            min_samples_leaf=50,
            l2_regularization=10,
            early_stopping=False,
            random_state=535,
        )
        with threadpool_limits(limits=2):
            model.fit(np.asarray(x, dtype=float), np.asarray(y))
            delta = model.predict(
                np.array([row for team in current for row in team.inputs], dtype=float)
            )
        counts["fits"] += 1
        offset = 0
        for team in current:
            end = offset + len(team.players)
            updated = reconcile(team, delta[offset:end])
            offset = end
            if updated is None:
                counts["thin"] += 1
            else:
                counts["predicted"] += 1
                changed[team.game.game_id, team.team] = updated
        if offset != len(delta):
            raise ValueError("unexpected prediction count")
    result = {
        g.game_id: (
            changed.get((g.game_id, g.home_team), panel[g.game_id][0]),
            changed.get((g.game_id, g.away_team), panel[g.game_id][1]),
        )
        for g in games
    }
    pooled: Counter[str] = Counter()
    for season in usage.values():
        pooled.update(season)
    return result, {**{str(y): dict(c) for y, c in usage.items()}, "pooled": dict(pooled)}
