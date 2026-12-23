"""The #864 harness: season pinning, the reduced v10, the freeze and the fixed choice."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from bil.evaluation import bil_xrapm_pure_run as weekly
from bil.evaluation import m12_live_season as live
from bil.evaluation import m12_season_2026 as run
from bil.evaluation import m12_season_2026_market as market
from bil.evaluation.sub13_baseline import Forecast


def pair(low: float, high: float, loss: tuple[float, float] = (-0.1, 0.1)) -> dict[str, Any]:
    return {"ci95": [low, high], "log_loss": {"ci95": list(loss)}}


def now(**changed: Any) -> dict[str, Any]:
    names = ("joint_context_minus_joint", "joint_context_minus_v10", "joint_minus_v10")
    return {"paired": {n: changed.get(n, pair(-0.2, 0.2)) for n in names}}


def test_choice_keeps_the_preferred_model_unless_it_is_clearly_worse() -> None:
    assert run.choose(now())["selected"] == "joint_context"
    # A better point estimate for another model is not enough.
    assert run.choose(now(joint_context_minus_v10=pair(-0.01, 0.4)))["selected"] == "joint_context"
    worse = run.choose(now(joint_context_minus_joint=pair(0.01, 0.4)))
    assert worse["selected"] == "joint"
    by_loss = pair(-0.2, 0.2, (0.001, 0.01))
    both = run.choose(now(joint_context_minus_v10=by_loss, joint_minus_v10=by_loss))
    assert both["selected"] == "v10"
    assert both["beaten_by"]["joint_context"] == ["v10"]


def test_every_candidate_pair_the_choice_reads_is_scored() -> None:
    order = run.CANDIDATES
    wanted = {(a, b) for i, a in enumerate(order) for b in order[i + 1 :]}
    assert wanted <= set(run.CONTRASTS)


def test_same_dates_stop_on_the_same_calendar_day() -> None:
    games = [
        SimpleNamespace(season=2024, day=date(2024, 12, 21)),
        SimpleNamespace(season=2024, day=date(2024, 12, 22)),
        SimpleNamespace(season=2024, day=date(2025, 1, 2)),
        SimpleNamespace(season=2025, day=date(2025, 11, 1)),
    ]
    assert run.through(games, 2024, date(2026, 12, 21)) == games[:1]


def test_gap_fails_on_any_drift_or_nan(tmp_path: Path) -> None:
    path = tmp_path / "sealed.json"
    path.write_text(json.dumps({"joint": {"1": [3.0, 0.6]}}))
    assert live.gap({1: Forecast(3.0, 0.6), 2: Forecast(1.0, 0.5)}, path, "joint") == 0
    with pytest.raises(ValueError, match="misses its sealed"):
        live.gap({1: Forecast(3.001, 0.6)}, path, "joint")
    with pytest.raises(ValueError, match="misses its sealed"):
        live.within(float("nan"), "joint")


def test_reduced_v10_keeps_the_full_signal_for_earlier_seasons(monkeypatch: Any) -> None:
    games = [SimpleNamespace(game_id=i, season=s) for i, s in enumerate((2025, 2026))]
    shared = SimpleNamespace(pool=games, avail=games)
    slots = {k: np.zeros(2) for k in live.pure.FAMILY_ARMS["xrapm"]}
    suite = SimpleNamespace(slots=slots, ci_slots=np.zeros(2))
    monkeypatch.setattr(live.st, "signal", lambda *_: {0: 1.0, 1: 1.0})
    monkeypatch.setattr(live.pure, "net", lambda *_: {0: 2.0, 1: 2.0})
    monkeypatch.setattr(live.pure, "v10_head", lambda _s, _u, signal: signal)
    made: Any = live.without_core(shared, suite, {"epm": np.zeros(1)})  # type: ignore[arg-type]
    assert made == {"v10": {0: 1.0, 1: 2.0}, "v10_two_families": {0: 2.0, 1: 2.0}}
    with pytest.raises(ValueError, match="do not cover"):
        live.without_core(shared, suite, {"epm": np.zeros(0)})  # type: ignore[arg-type]


def test_isolated_folder_hides_outside_ratings(tmp_path: Path) -> None:
    data = tmp_path / "data"
    for name in (*weekly.OUTSIDE, "raw/box", "processed/rows"):
        (data / name).mkdir(parents=True)
    made = live.isolate(data, tmp_path / "isolated")
    assert (made / "raw/box").is_dir() and (made / "processed/rows").is_dir()
    assert not any((made / name).exists() for name in weekly.OUTSIDE)


def test_scoring_refuses_anything_changed_since_the_freeze(monkeypatch: Any) -> None:
    manifest = {"source_tree": "a", "protocol_sha256": "", "inputs": {"x": "1"}}
    protocol = (weekly.ROOT / run.PROTOCOL).read_bytes()
    manifest["protocol_sha256"] = run.sha256_file(weekly.ROOT / run.PROTOCOL)
    files = {run.MANIFEST: json.dumps(manifest).encode(), run.PROTOCOL: protocol}
    monkeypatch.setattr(run.weekly, "committed", files.__getitem__)
    monkeypatch.setattr(run.weekly, "source_tree", lambda: "a")
    monkeypatch.setattr(run, "input_hashes", lambda _: {"x": "1"})
    assert run.check_freeze(SimpleNamespace()) == manifest  # type: ignore[arg-type]
    monkeypatch.setattr(run.weekly, "source_tree", lambda: "b")
    with pytest.raises(ValueError, match="source_tree"):
        run.check_freeze(SimpleNamespace())  # type: ignore[arg-type]


def test_movement_measures_lines_moving_toward_the_model() -> None:
    opened = np.zeros(6)
    model = np.array([2.0, -2.0, 4.0, -4.0, 2.0, 0.0])
    closed = np.array([1.0, -1.0, 2.0, -2.0, 0.0, 1.0])
    got = market.movement(model, opened, closed, np.array([1, 1, 2, 2, 3, 3]))
    assert got["moved_games"] == 4 and got["toward"] == 1.0
    assert got["slope"] == pytest.approx(20 / 44)
