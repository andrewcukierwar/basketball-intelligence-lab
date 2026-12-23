"""BIL-Joint live, night after night, against its batch build on a small made-up season (#865).

Possessions, the running box prior, the filter, its saved state, team ratings on projected
minutes and their features are the real code on both sides. Stand-ins replace the reading of
pinned files, v10's box prior and the final regression, which both sides share.
"""

from __future__ import annotations

import math
import pickle
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest
from test_bil_joint import shots, three
from test_bil_xrapm_pure import MONDAY, PLAYERS, box

from bil.evaluation import bil_joint_run as batch
from bil.evaluation import bil_xrapm_daily as daily
from bil.evaluation import bil_xrapm_pure_run as weekly
from bil.evaluation import m12_live_season as live
from bil.evaluation import m12_strength as st
from bil.evaluation.sub13_baseline import Forecast
from bil.live import joint
from bil.models import bil_xrapm_pure as model
from bil.models import sub13_v4 as v4
from bil.models import sub13_xrapm as xr

SHOTS = max(v4.AUDITED_SHOT_SHA256)  # the last season with shot data
DAYS = [(SHOTS, MONDAY + n) for n in (0, 2, 4)] + [(SHOTS + 1, MONDAY + 366 + n) for n in (0, 1, 3)]
HOME, AWAY = str(model.FIRST_TEAM_ID), str(model.FIRST_TEAM_ID + 1)
PATHS = (Path("data"), Path("ratings"), Path("panel"))


class World:
    """What is known on the morning of day ``n``. ``other`` changes that day's own box scores."""

    def __init__(self, n: int, other: bool = False) -> None:
        self.n, self.past, self.rated = n, DAYS[:n], DAYS[1 : n + 1]
        logs = box([d for _, d in DAYS[: n + 1]])
        if other:
            logs.values[logs.day == DAYS[n][1]] *= 3.0
        self.logs = logs

    def shared(self, minutes: float) -> Any:
        held = {(g, t): {int(p): minutes / 6 + i for i, p in enumerate(who)}
                for g in range(1, self.n + 1)
                for t, who in ((HOME, PLAYERS[:12]), (AWAY, PLAYERS[12:]))}  # fmt: skip
        return SimpleNamespace(minutes=held)

    def seasons(self) -> dict[int, dict[str, Any]]:
        out = {}
        for season in sorted({y for y, _ in self.past}):
            days = [d for y, d in self.past if y == season]
            each = [three(season, [d], d % 97) for d in days]  # a day never depends on a later one
            out[season] = {k: np.concatenate([z[k] for z in each]) if np.ndim(each[0][k]) else each[0][k]  # noqa: E501
                           for k in each[0] if not k.startswith("seg_possession")}  # fmt: skip
            sizes = np.cumsum([0, *(len(z["known_ord"]) for z in each)])
            out[season]["seg_possession"] = np.concatenate(
                [z["seg_possession"] + s for z, s in zip(each, sizes, strict=False)]
            )
            out[season]["possession_seq"] = np.arange(sizes[-1])
        return out

    def inputs(self, shared: Any) -> st.Inputs:
        rng = np.random.default_rng(8)
        priors = {d: tuple((rng.normal(size=24), rng.normal(size=24)) for _ in range(3)) for _, d in DAYS}  # noqa: E501  # fmt: skip
        weeks = tuple(st.Week(y, d, (i,), np.arange(24), priors[d])
                      for i, (y, d) in enumerate(self.rated, 1))  # fmt: skip
        sides = {i: (HOME, AWAY) for i in range(1, self.n + 1)}
        return st.Inputs(PLAYERS, (HOME, AWAY), (), (), (), weeks, dict(shared.minutes), sides, {})


@pytest.fixture
def now(monkeypatch: pytest.MonkeyPatch) -> dict[str, World]:
    held: dict[str, World] = {}

    def capture(shared: Any, data: Path, ratings: Path, panel: Path, got: dict[str, Any]) -> Any:
        seasons = held["world"].seasons()
        got["xpts_by_yr"] = {y: {(1, 1): 0.0} for y in v4.AUDITED_SHOT_SHA256}
        got["xpts_by_yr"] |= {y: shots(z) if y == SHOTS else {} for y, z in seasons.items()}
        return None, held["world"].inputs(shared)

    def forecast(shared: Any, arms: Any, weights: Any, sides: Any) -> dict[int, Forecast]:
        net, tilt, product = model.side_features(sides)
        mixed = {g: sum(w * arms[k][g] for k, w in weights.items()) for g in sides}
        made = {g: mixed[g] + net[g] / 3 + tilt[g] / 7 + product[g] for g in sides}
        return {g: Forecast(m, 1 / (1 + math.exp(-m / 12))) for g, m in made.items()}

    def adjusted(shared: Any, made: Any, spreads: Any) -> dict[int, Forecast]:
        wide = {i: sum(spreads[day].values()) for i, day in enumerate(sorted(spreads), 1)}
        return {g: Forecast(f.margin + wide[g], f.probability) for g, f in made.items()}

    monkeypatch.setattr(weekly, "refuse_outside_ratings", lambda data: None)
    monkeypatch.setattr(daily, "capture", capture)
    monkeypatch.setattr(daily, "solve_season", lambda days, year: None)
    nothing = {k: dict.fromkeys(range(1, len(DAYS)), 0.0) for k in weekly.XRAPM}
    flat = {g: (0.0, 0.0, 0.0, 0.0) for g in range(1, len(DAYS))}
    monkeypatch.setattr(weekly, "xrapm_games", lambda days, made: (
        {g: flat[g] for w in days.weeks for g in w.games}, nothing
    ))  # fmt: skip
    monkeypatch.setattr(weekly, "forecast", forecast)
    monkeypatch.setattr(live, "adjusted", adjusted)
    monkeypatch.setattr(model, "panel_seasons", lambda panel, last: (PLAYERS, held["world"].seasons()))  # noqa: E501  # fmt: skip
    monkeypatch.setattr(model, "load_box_logs", lambda data, last: held["world"].logs)
    monkeypatch.setattr(xr, "_load_auxiliary_priors", lambda data, last: ({}, {}))
    return held


def whole(shared: Any, folder: Path) -> dict[str, dict[int, Forecast]]:
    """#864's batch path: refit everything on ``shared``."""
    folder.mkdir()
    built = batch.build(shared, *PATHS)
    batch.write_ratings(built.ratings, folder / "ratings.parquet")
    base = built.forecasts[batch.CANDIDATE]
    spreads = live.net_spreads(folder / "ratings.parquet")
    return {"joint": base, "joint_context": live.adjusted(shared, base, spreads)}


def close(a: dict[str, dict[int, Forecast]], b: dict[str, dict[int, Forecast]]) -> None:
    assert a.keys() == b.keys()
    for arm in a:
        assert a[arm].keys() == b[arm].keys()
        for g, f in a[arm].items():
            assert abs(f.margin - b[arm][g].margin) < 1e-9
            assert abs(f.probability - b[arm][g].probability) < 1e-9


def night(world: World, folder: Path, saved: Any = None) -> tuple[joint.Prepared, Any, int | None]:
    folder.mkdir()
    ready, kept, after = joint.prepare(world.shared(20.0), *PATHS, folder / "r.parquet", saved)
    return ready, pickle.loads(pickle.dumps(kept)), after


def test_each_night_and_each_refresh_equal_a_batch_build(tmp_path: Path, now: dict[str, World]) -> None:  # noqa: E501  # fmt: skip
    """Nights continue one another across a new season; the evening's minutes are different."""
    saved = None
    for n in range(1, len(DAYS)):
        world = now["world"] = World(n)
        ready, saved, after = night(world, tmp_path / f"live{n}", saved)
        assert after == (DAYS[n - 2][1] if n > 1 else None)
        morning, evening = world.shared(20.0), world.shared(9.0)
        close(joint.refresh(ready, morning), whole(morning, tmp_path / f"batch{n}"))
        close(joint.refresh(ready, evening), whole(evening, tmp_path / f"late{n}"))
        assert joint.refresh(ready, evening) != joint.refresh(ready, morning)


def test_the_days_own_box_scores_do_not_matter(tmp_path: Path, now: dict[str, World]) -> None:
    n = len(DAYS) - 1
    now["world"] = World(n - 1)
    saved = night(now["world"], tmp_path / "before")[1]
    made = []
    for other in (False, True):
        world = now["world"] = World(n, other)
        ready, _, after = night(world, tmp_path / f"live{other}", saved)
        assert after == DAYS[n - 2][1]
        made.append(joint.refresh(ready, world.shared(20.0)))
    assert made[0] == made[1]
    # The same box scores do matter once they are dated a day earlier.
    now["world"].logs.day[now["world"].logs.day == DAYS[n][1]] -= 1
    assert joint.refresh(night(now["world"], tmp_path / "moved")[0], world.shared(20.0)) != made[0]


def test_a_rating_that_saw_its_own_day_is_refused(tmp_path: Path, now: dict[str, World], monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: E501  # fmt: skip
    now["world"] = World(2)
    snapshots, kept, *_ = joint.rate(
        now["world"].inputs(now["world"].shared(20.0)), {}, PATHS[0], PATHS[2], None
    )
    day = max(snapshots)
    vars(snapshots[day])["evidence_day"] = day
    monkeypatch.setattr(joint, "rate", lambda *_: (snapshots, kept, None, None))
    with pytest.raises(ValueError, match="its own day"):
        joint.prepare(now["world"].shared(20.0), *PATHS, tmp_path / "r.parquet")
