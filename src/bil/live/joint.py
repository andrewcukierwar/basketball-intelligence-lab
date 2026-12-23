"""BIL-Joint for one day, split so that a new injury report does not refit the ratings (#865).

``prepare`` does the slow part once a night: the player ratings, which read no injury report.
``refresh`` puts them on the newest minutes and refits only the game head, in seconds. Together
they give exactly the forecasts of ``bil_joint_run.build`` (docs/research/m12-live-runner.md).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path
from typing import Any

from bil.evaluation import bil_joint_run as joint
from bil.evaluation import bil_xrapm_daily as daily
from bil.evaluation import bil_xrapm_pure_run as weekly
from bil.evaluation import m12_frontier as fr
from bil.evaluation import m12_live_season as live
from bil.evaluation import m12_strength as st
from bil.evaluation.sub13_baseline import Forecast
from bil.models import bil_xrapm_pure as model
from bil.models import sub13_v4 as v4


@dataclass(frozen=True)
class Prepared:
    days: st.Inputs
    snapshots: Mapping[int, model.Snapshot]
    spreads: Mapping[date, Mapping[int, float]]


def prepare(shared: fr.Shared, data: Path, ratings: Path, panel: Path, output: Path) -> Prepared:
    """Ratings for every game day; writes them to ``output``. ``data`` must be isolated."""
    weekly.refuse_outside_ratings(data)
    got: dict[str, Any] = {}
    _, days = daily.capture(shared, data, ratings, panel, got)
    shots = got["xpts_by_yr"]
    if {y for y, m in shots.items() if m} != set(v4.AUDITED_SHOT_SHA256) & set(shots):
        raise ValueError("a season with shot data has no shots")
    snapshots = joint.rate(days, shots, data, panel)
    if min(day - s.evidence_day for day, s in snapshots.items()) < 1:
        raise ValueError("a rating uses a possession from its own day")
    joint.write_ratings(snapshots, output)
    return Prepared(days, snapshots, live.net_spreads(output))


def refresh(p: Prepared, shared: fr.Shared) -> dict[str, dict[int, Forecast]]:
    """Forecasts with ``shared``'s minutes on the prepared ratings."""
    new = {**p.days.minutes, **shared.minutes}
    kalman = weekly.kalman_games(replace(p.days, minutes=new), p.snapshots)
    arm = {weekly.KALMAN: model.side_features(kalman)[0]}
    made = weekly.forecast(shared, arm, {weekly.KALMAN: 1.0}, kalman)
    return {"joint": made, "joint_context": live.adjusted(shared, made, p.spreads)}
