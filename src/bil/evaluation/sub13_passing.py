"""A strictly lagged, nested passing comparison on fixed pregame rotations (#738)."""

from __future__ import annotations

import hashlib
import json
import math
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from itertools import groupby
from pathlib import Path
from statistics import median
from typing import NamedTuple

import duckdb
import numpy as np
from numpy.typing import NDArray

from bil.evaluation.sub13_baseline import DEV, Forecast, require_keys
from bil.evaluation.sub13_rotation import RIDGE, Game
from bil.evaluation.sub13_workload import Panel
from bil.features.box import Appearance
from bil.features.lagged_tracking import checked_asset, checked_assets
from bil.models import m12_direct_margin_v2 as v2
from bil.models.team_outcomes import BoxIndex, project_minutes

FIRST = 2014
PIN = "02fc966b8f5b860c7f67207f62c4e89f5f3312707d6036ac9f098ea64e365286"
ARMS = ("box", "volume", "secondary")
Matrix = NDArray[np.float64]
# Earliest regular dates independently read from #487's pinned schedules with
# lagged_tracking.season_opener. Never relax maturity if the first game drops out.
OPENERS = {
    2014: date(2014, 10, 28),
    2015: date(2015, 10, 27),
    2016: date(2016, 10, 25),
    2017: date(2017, 10, 17),
    2018: date(2018, 10, 16),
    2019: date(2019, 10, 22),
    2020: date(2020, 12, 22),
    2021: date(2021, 10, 19),
    2022: date(2022, 10, 18),
}


class Tracking(NamedTuple):
    player: int
    end_year: int
    stage: str
    mode: str
    minutes: float
    passes: int
    secondary: int


@dataclass(frozen=True)
class Prior:
    """Each season's league means and shrinkage are determined before its first tip."""

    target: int
    box: dict[int, float]
    tracked: dict[int, tuple[float, float]]
    observed: frozenset[int]
    audit: dict[str, float]


def prior(year: int, opener: date, boxes: Iterable[Appearance], rows: Iterable[Tracking]) -> Prior:
    """Use the season *ending* in year for projections *starting* in year."""
    if not FIRST <= year <= DEV[-1] or opener.year != year:
        raise ValueError("invalid target season")
    opener = min(opener, OPENERS[year])
    played: Counter[int] = Counter()
    assists: Counter[int] = Counter()
    seen = set()
    for line in boxes:
        if line.season_type == "playoffs" and line.game_id.startswith("004"):
            continue
        pid = int(line.player_id)
        key = (line.game_id, pid)
        if (
            line.season_type != "regular"
            or not line.game_id.startswith(f"002{(year - 1) % 100:02d}")
            or line.game_date + timedelta(days=1) >= opener
            or key in seen
            or pid <= 0
            or line.ast is None
            or line.ast < 0
            or line.minutes_ms < 0
        ):
            raise ValueError("invalid or unmatured prior box")
        seen.add(key)
        played[pid] += line.minutes_ms
        assists[pid] += line.ast
    if not sum(played.values()):
        raise ValueError("missing prior boxes")
    a = 60000 * sum(assists.values()) / sum(played.values())
    box = {
        p: 18 * (assists[p] - a * (ms / 60000)) / (ms / 60000 + 500)
        for p, ms in played.items()
        if ms > 0
    }
    observed = set()
    eligible = []
    minute_diffs = []
    unlinked = 0
    for row in rows:
        if row.stage == "Playoffs":
            continue
        if (
            row.stage != "Regular Season"
            or row.end_year != year
            or row.mode != "Totals"
            or not isinstance(row.player, int)
            or row.player <= 0
            or row.player in observed
            or not isinstance(row.minutes, (int, float))
            or not math.isfinite(row.minutes)
            or row.minutes <= 0
            or not isinstance(row.passes, int)
            or not isinstance(row.secondary, int)
            or not 0 <= row.secondary <= row.passes
        ):
            raise ValueError("invalid tracking total or season")
        observed.add(row.player)
        if row.player not in box:
            unlinked += int(row.passes >= 100)
            continue
        minute_diffs.append(abs(row.minutes - played[row.player] / 60000))
        if row.passes >= 100:
            eligible.append(row)
    if not eligible:
        raise ValueError("no eligible passing totals")
    passes = sum(r.passes for r in eligible)
    volume = passes / math.fsum(r.minutes for r in eligible)
    secondary = sum(r.secondary for r in eligible) / passes
    rates = {
        r.player: (
            36 * (r.passes - volume * r.minutes) / (r.minutes + 500) / 15,
            100 * (r.secondary - secondary * r.passes) / (r.passes + 500) / 0.5,
        )
        for r in eligible
    }
    audit = {
        "box_players": len(box),
        "tracking_players": len(observed),
        "joined": len(minute_diffs),
        "eligible": len(eligible),
        "at_least_100_passes_without_box": unlinked,
        "median_absolute_minutes_gap": median(minute_diffs),
        "max_absolute_minutes_gap": max(minute_diffs),
        "absolute_minutes_gap_over_five": sum(v > 5 for v in minute_diffs),
    }
    return Prior(year, box, rates, frozenset(observed), audit)


def load_priors(
    raw: Path, games: Sequence[Game], logs: Mapping[int, Sequence[Appearance]]
) -> tuple[dict[int, Prior], dict[str, str]]:
    """Check both the local receipt and the independent nine-file digest."""
    assets = checked_assets(raw, ("nba_stats_leaguedash",))
    names = {year: f"player_tracking_passing_{year}.parquet" for year in range(FIRST, DEV[-1] + 1)}
    hashes = {name: str(assets[name]["sha256"]) for name in names.values()}
    encoded = json.dumps(hashes, sort_keys=True, separators=(",", ":")).encode()
    if hashlib.sha256(encoded).hexdigest() != PIN:
        raise ValueError("passing manifest drift")
    priors = {}
    with duckdb.connect() as db:
        for year, name in names.items():
            path = checked_asset(raw, assets, name)
            rows = db.execute(
                "SELECT player_id, season, season_type, per_mode, min, passes_made, secondary_ast "
                "FROM read_parquet(?)",
                [str(path)],
            ).fetchall()
            opener = min(g.day for g in games if g.season == year)
            priors[year] = prior(year, opener, logs[year - 1], (Tracking(*r) for r in rows))
    return priors, hashes


def team_columns(rates: Prior, minutes: Mapping[int, float]) -> tuple[Matrix, dict[str, float]]:
    """Keep players without a history at the league mean. Never renormalize on support."""
    if not math.isclose(math.fsum(minutes.values()), 240) or min(minutes.values()) < 0:
        raise ValueError("invalid pregame minutes")
    x = np.zeros(3)
    mass = dict.fromkeys(("eligible", "no_box", "no_tracking", "low_passes"), 0.0)
    for pid in sorted(minutes):
        m = minutes[pid]
        if pid not in rates.box:
            mass["no_box"] += m
            continue
        x[0] += rates.box[pid] * m / 48
        if pid in rates.tracked:
            mass["eligible"] += m
            volume, secondary = rates.tracked[pid]
            x[1] += volume * m / 48
            x[2] += secondary * m / 48
        else:
            mass["low_passes" if pid in rates.observed else "no_tracking"] += m
    return x, mass


def design(
    games: Sequence[Game], index: BoxIndex, panel: Panel, priors: Mapping[int, Prior]
) -> tuple[Matrix, dict[str, dict[str, float]]]:
    if {g.game_id for g in games if g.season in DEV} != panel.keys():
        raise ValueError("incomplete Return panel")
    x = np.zeros((len(games), 3))
    usage: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    for i, g in enumerate(games):
        if g.season < FIRST:
            continue
        rates = priors[g.season]
        if g.season != rates.target or g.season > DEV[-1]:
            raise ValueError("prior from wrong season")
        for j, team in enumerate((g.home_team, g.away_team)):
            minutes = (
                panel[g.game_id][j].minutes["return"]
                if g.season in DEV
                else project_minutes(index, g.season, team, g.day).minutes
            )
            cols, mass = team_columns(rates, minutes)
            x[i] += cols if j == 0 else -cols
            if g.season in DEV:
                for label in (str(g.season), "pooled"):
                    for reason, amount in mass.items():
                        usage[label][reason] += amount
    for label, amounts in usage.items():
        total = 480 * sum(g.season in DEV and label in (str(g.season), "pooled") for g in games)
        if not math.isclose(math.fsum(amounts.values()), total):
            raise ValueError("unaccounted projected minutes")
        amounts["tracking_share"] = amounts["eligible"] / total
        amounts["box_share"] = 1 - amounts["no_box"] / total
    return x, {k: dict(v) for k, v in usage.items()}


def corrections(
    games: Sequence[Game], baseline: Mapping[int, Forecast], x: Matrix
) -> dict[str, dict[int, Forecast]]:
    """Nested regressions of earlier out-of-fold Rotation errors with fixed weekly fits."""
    require_keys(games, baseline)
    years = np.array([g.season for g in games])
    known = np.array([g.known_ord for g in games])
    if (
        years.max() > DEV[-1]
        or (np.diff(known) < 0).any()
        or (np.diff(years) < 0).any()
        or x.shape != (len(games), 3)
        or not np.isfinite(x).all()
    ):
        raise ValueError("expected ordered warm and development games with three finite columns")
    y = np.array([g.margin for g in games])
    base = np.array([baseline[g.game_id].margin for g in games], dtype=float)
    pred = np.tile(base[:, None], (1, 3))
    prob = np.array([[baseline[g.game_id].probability] * 3 for g in games], dtype=float)
    for (year, _), grp in groupby(
        range(len(games)), key=lambda i: (games[i].season, games[i].week_monday_ord)
    ):
        idx = list(grp)
        cutoff = games[idx[0]].day.toordinal()
        train = (years >= FIRST) & (known < cutoff)
        if train.sum() < 30:
            continue
        cal = (years < year) & (known < cutoff)
        for j in range(3):
            width = j + 1
            z = x[train, :width]
            beta = np.linalg.solve(z.T @ z + RIDGE * np.eye(width), z.T @ (y[train] - base[train]))
            pred[idx, j] += x[idx, :width] @ beta
            if cal.sum() < 200:
                prob[idx, j] = v2.win_prob_phi(pred[idx, j], v2.FALLBACK_SIGMA)
                continue
            intercept, slope = v2.fit_platt(pred[cal, j], y[cal] > 0, 14)
            if slope <= 0:
                raise ValueError("nonpositive Platt slope")
            prob[idx, j] = v2.platt_prob(pred[idx, j], 14, intercept, slope)
    return {
        arm: {
            g.game_id: Forecast(float(pred[i, j]), float(prob[i, j])) for i, g in enumerate(games)
        }
        for j, arm in enumerate(ARMS)
    }
