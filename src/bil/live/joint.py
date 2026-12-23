"""BIL-Joint for one day, split so that a new injury report does not refit the ratings (#865).

``prepare`` does the slow part once a night: the player ratings, which read no injury report.
It continues last night's filter where it can (``bil.live.resume``).
``refresh`` puts them on the newest minutes and refits only the game head, in seconds. Together
they give exactly the forecasts of ``bil_joint_run.build`` (docs/research/m12-live-runner.md).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
import pyarrow as pa  # type: ignore[import-untyped]
import pyarrow.parquet as pq  # type: ignore[import-untyped]

from bil.evaluation import bil_joint_run as joint
from bil.evaluation import bil_xrapm_daily as daily
from bil.evaluation import bil_xrapm_pure_run as weekly
from bil.evaluation import m12_frontier as fr
from bil.evaluation import m12_live_season as live
from bil.evaluation import m12_strength as st
from bil.evaluation.sub13_baseline import Forecast
from bil.live import explain, resume
from bil.models import bil_joint
from bil.models import bil_xrapm_pure as model
from bil.models import sub13_v4 as v4
from bil.models import sub13_xrapm as xr


@dataclass(frozen=True)
class Prepared:
    days: st.Inputs
    snapshots: Mapping[int, model.Snapshot]
    spreads: Mapping[date, Mapping[int, float]]


def rate(
    days: st.Inputs, shots: Mapping[int, Mapping[tuple[int, int], float]], data: Path, panel: Path,
    saved: resume.Saved | None,
) -> tuple[dict[int, model.Snapshot], resume.Saved, int | None, explain.Table]:  # fmt: skip
    """``bil_joint_run.rate``, but the filter may continue from ``saved``.

    Also returns the parts of the newest day's ratings.
    """
    wanted = [(w.season, w.cutoff) for w in days.weeks]
    last = max(y for y, _ in wanted)
    listed, seasons = model.panel_seasons(panel, last)
    logs = model.load_box_logs(data, last)
    players = np.union1d(listed, logs.player)
    blocks = [
        b
        for y in sorted(seasons)
        for b in bil_joint.season_blocks(y, seasons.pop(y), players, shots.get(y, {}))
    ]
    steps = sorted({(b.season, b.week) for b in blocks} | set(wanted), key=lambda d: d[1])
    if len({d for _, d in steps}) != len(steps):
        raise ValueError("one day belongs to two seasons")
    birth, draft, *_ = xr._load_auxiliary_priors(data, last)
    running = model.stream_box_prior(
        blocks, model.stream_box_features(logs, players, steps, birth, draft)
    )
    xspm = joint.carried(joint.xspm_table(days, players), steps, {d: y for y, d in steps})
    prior = bil_joint.mixed_prior(running, xspm, bil_joint.SETTINGS.xspm)
    shot_seasons = [y for y, m in shots.items() if m]
    made, kept, after = resume.ratings(blocks, prior, players, wanted, shot_seasons, saved)
    season, today = max(wanted, key=lambda w: w[1])
    ((_, _, features),) = model.stream_box_features(logs, players, [(season, today)], birth, draft)
    offense, defense = (bil_joint.SETTINGS.filter.shrink * p for p in prior[today])
    parts = explain.table(made[today], features.astype(float), (offense, defense), players)
    return made, kept, after, parts


def prepare(
    shared: fr.Shared, data: Path, ratings: Path, panel: Path, output: Path,
    saved: resume.Saved | None = None,
) -> tuple[Prepared, resume.Saved, int | None]:  # fmt: skip
    """Ratings for every game day; writes them to ``output``. ``data`` must be isolated.

    Also returns the filter state to pass in tomorrow, and the day this run continued after.
    """
    weekly.refuse_outside_ratings(data)
    got: dict[str, Any] = {}
    _, days = daily.capture(shared, data, ratings, panel, got)
    shots = got["xpts_by_yr"]
    if {y for y, m in shots.items() if m} != set(v4.AUDITED_SHOT_SHA256) & set(shots):
        raise ValueError("a season with shot data has no shots")
    snapshots, kept, after, parts = rate(days, shots, data, panel, saved)
    if min(day - s.evidence_day for day, s in snapshots.items()) < 1:
        raise ValueError("a rating uses a possession from its own day")
    joint.write_ratings(snapshots, output)
    for name, rows in (("parts", parts), ("debuts", explain.debuts(kept.entered))):
        pq.write_table(pa.table(rows), output.with_name(f"{name}.parquet"))
    return Prepared(days, snapshots, live.net_spreads(output)), kept, after


def refresh(p: Prepared, shared: fr.Shared) -> dict[str, dict[int, Forecast]]:
    """Forecasts with ``shared``'s minutes on the prepared ratings."""
    new = {**p.days.minutes, **shared.minutes}
    kalman = weekly.kalman_games(replace(p.days, minutes=new), p.snapshots)
    arm = {weekly.KALMAN: model.side_features(kalman)[0]}
    made = weekly.forecast(shared, arm, {weekly.KALMAN: 1.0}, kalman)
    return {"joint": made, "joint_context": live.adjusted(shared, made, p.spreads)}
