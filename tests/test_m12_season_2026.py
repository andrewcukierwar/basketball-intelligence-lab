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


def test_v10_ignores_box_scores_from_before_a_players_first_possession(monkeypatch: Any) -> None:
    # season, day known, game, player, stats. Player 7's first usable possession is known on day 20.
    events = [(2025, 5, 1, 7, ()), (2026, 15, 2, 7, ()), (2026, 20, 3, 7, ()), (2026, 15, 2, 8, ())]
    monkeypatch.setattr(live.sub13_v8, "_load_panel_blocks_v8", lambda: ([], {}, {7: 20, 8: 9}))
    monkeypatch.setattr(live.sub13_xrapm, "_load_player_events", lambda: events)
    dropped: list[Any] = []
    with live.dated_box_scores(dropped):
        live.sub13_v8._load_panel_blocks_v8()  # type: ignore[call-arg]
        kept = live.sub13_xrapm._load_player_events()  # type: ignore[call-arg]
    assert kept == [events[0], events[2], events[3]] and len(dropped) == 1
    assert live.sub13_xrapm._load_player_events() == events  # type: ignore[call-arg]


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
    monkeypatch.setattr(live, "input_hashes", lambda _: {"x": "1"})
    assert run.check_freeze(SimpleNamespace()) == manifest  # type: ignore[arg-type]
    monkeypatch.setattr(run.weekly, "source_tree", lambda: "b")
    with pytest.raises(ValueError, match="source_tree"):
        run.check_freeze(SimpleNamespace())  # type: ignore[arg-type]


def test_seal_needs_one_consistent_build(tmp_path: Path, monkeypatch: Any) -> None:
    manifest = {"source_tree": "a", "inputs": {"x": "1"}}
    monkeypatch.setattr(run, "manifest_hash", lambda: "m")
    made: dict[str, str] = {}
    for stage in live.STAGES:
        for name in live.WRITES[stage]:
            (tmp_path / name).write_text(name)
            made[name] = run.sha256_file(tmp_path / name)
        receipt = {
            "stage": stage,
            **manifest,
            "read": {f: made[f] for f in live.READS[stage]},
            "files": {f: made[f] for f in live.WRITES[stage]},
            "checks": {},
        }
        (tmp_path / f"{stage}-receipt.json").write_text(json.dumps(receipt))
    sealed = run.seal(tmp_path, manifest)
    assert sealed["files"] == made
    with pytest.raises(ValueError, match="different source_tree"):
        run.seal(tmp_path, {**manifest, "source_tree": "b"})
    pure = (tmp_path / "pure-receipt.json").read_text()
    (tmp_path / "pure-receipt.json").write_text((tmp_path / "joint-receipt.json").read_text())
    with pytest.raises(ValueError, match="pure receipt"):
        run.seal(tmp_path, manifest)
    (tmp_path / "pure-receipt.json").write_text(pure)
    short = {**sealed, "files": {k: v for k, v in made.items() if k != "pure.json"}}
    monkeypatch.setattr(run.weekly, "committed", lambda _: json.dumps(short).encode())
    with pytest.raises(ValueError, match="does not cover"):
        run.check_seal(tmp_path)
    monkeypatch.setattr(run.weekly, "committed", lambda _: json.dumps(sealed).encode())
    assert run.check_seal(tmp_path) == sealed
    (tmp_path / "joint.json").write_text("changed")
    with pytest.raises(ValueError, match="joint.json"):
        run.check_seal(tmp_path)
    receipt = json.loads((tmp_path / "v10-receipt.json").read_text())
    receipt["read"]["shared.pkl"] = "other"
    (tmp_path / "v10-receipt.json").write_text(json.dumps(receipt))
    with pytest.raises(ValueError, match="another build"):
        run.seal(tmp_path, manifest)


def test_totals_must_cover_every_game_after_the_warm_up() -> None:
    pool = [SimpleNamespace(game_id_str=i, season=s) for i, s in
            (("a", 2017), ("b", 2018), ("c", 2018), ("d", 2026))]  # fmt: skip
    shared: Any = SimpleNamespace(pool=pool)
    both = {"c": 220.0, "d": 221.0}
    assert run.totals_cohort(shared, {"full": both, "scorers": both}) == pool[2:]
    with pytest.raises(ValueError, match="different games"):
        run.totals_cohort(shared, {"full": both, "scorers": {"c": 220.0}})
    with pytest.raises(ValueError, match="missing after"):
        run.totals_cohort(shared, {"full": {"c": 1.0}, "scorers": {"c": 1.0}})


def test_overfitting_flags_compare_rmse_gains_over_plain() -> None:
    def one(delta: float, low: float) -> dict[str, Any]:
        cell = {"delta_rmse": delta, "ci95": [low, 1.0]}
        return {"paired": {f"{k}_minus_plain": cell for k in run.CANDIDATES}}

    early = {"2018": one(-0.3, -1), "2019": one(-0.1, -1)}
    fine = run.overfitting(one(-0.2, -1), early)["joint"]
    assert not fine["below_every_earlier_season"] and not fine["clearly_worse_than_plain"]
    bad = run.overfitting(one(0.2, 0.1), early)["joint"]
    assert bad["below_every_earlier_season"] and bad["clearly_worse_than_plain"]
    assert bad["gain"] == -0.2 and bad["earlier_gains"]["2018"] == 0.3


def test_movement_measures_lines_moving_toward_the_model() -> None:
    opened = np.zeros(6)
    model = np.array([2.0, -2.0, 4.0, -4.0, 2.0, 0.0])
    closed = np.array([1.0, -1.0, 2.0, -2.0, 0.0, 1.0])
    got = market.movement(model, opened, closed, np.array([1, 1, 2, 2, 3, 3]))
    assert got["signed"]["value"] == pytest.approx(6 / 5)  # the unmoved game counts
    assert got["slope"]["value"] == pytest.approx(20 / 44)
    assert got["toward"]["value"] == 1.0 and got["toward"]["total"] == 4
    json.dumps(got, allow_nan=False)
    same = market.movement(opened, opened, closed, np.arange(6))
    assert same["signed"] == {"value": None, "ci95": None, "total": 0.0}
