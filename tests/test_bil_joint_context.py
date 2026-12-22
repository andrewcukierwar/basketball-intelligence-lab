"""Stakes, projected role, as-of clock and seal checks (#868)."""

import json
import math
from collections import Counter, deque
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path

import pytest

from bil.data.game_context import EAST
from bil.evaluation import bil_joint_context_run as run
from bil.models import bil_joint_context as m

TEAMS = list(map(str, sorted(EAST)))
H, A = TEAMS[:2]


def test_last_game_coin_flip_and_play_in_boundary():
    # Nine teams are out of reach. Exactly one rival is level; a tie is split.
    wins = Counter({t: 55 for t in TEAMS[2:11]})
    wins[H] = wins[A] = 40
    played = Counter(dict.fromkeys(TEAMS, 81))
    # Rival finishes with either 40 or 41. P(top ten) goes from .25 to .75.
    assert m.pressure(H, 2021, wins, played) == pytest.approx(29 / 30 * math.sqrt(0.5))
    assert m.pressure(H, 2018, wins, played) == 0
    assert m.pressure(H, 2019, wins, played) == 0
    for t in TEAMS:
        played[t] -= 10
    assert m.pressure(H, 2020, wins, played) == pytest.approx(29 / 30 * math.sqrt(0.5))
    del played[A]
    with pytest.raises(ValueError):
        m.pressure(H, 2020, wins, played)


def test_rotation_is_minute_weighted_with_expiry_and_cold_fallback():
    minutes = {i: 30.0 for i in range(8)}
    history = {i: deque([(634, 42.0), (635, 20.0), (699, 30.0)]) for i in range(7)}
    uncertainty, extra = m.rotation(1000, minutes, {i: 1.4 for i in range(7)}, history)
    assert uncertainty == pytest.approx((7 * 1.4 + 1.8) / 8)
    assert extra == pytest.approx((7 * 5 + 18) / 8)
    with pytest.raises(ValueError):
        m.rotation(1000, {0: 30.0}, {0: 1.0}, history)
    with pytest.raises(ValueError):
        m.rotation(1000, minutes, {0: float("nan")}, history)


def game(i, day, home=H, away=A):
    return m.Game(
        i, str(i), 2022, date(2023, 1, 1) + timedelta(days=day), home, away, False, 4, 1, 1, 100
    )


def test_causal_replay_changes_only_after_maturity():
    # Play 80 games before the probe, with all 15 teams in the conference.
    games = [game(i, i) for i in range(80)]
    games = [replace(g, margin=4 if g.game_id % 2 else -4) for g in games]
    games.extend(game(100 + i, i, t, TEAMS[2 + (i + 1) % 13]) for i, t in enumerate(TEAMS[2:]))
    games.extend([game(199, 80), game(200, 81), game(201, 82)])
    minutes = {
        (g.game_id, t): {j: 30.0 for j in range(start, start + 8)}
        for g in games
        for t, start in ((g.home_team, 0), (g.away_team, 8))
    }
    spreads = {g.day: dict.fromkeys(range(16), 1.6) for g in games}
    base = m.adjustments(games, minutes, spreads)
    # Day 79's result and projection cannot affect day 80 (known_ord = 80).
    changed_games = [
        replace(g, margin=-g.margin) if g.game_id in (79, 199, 200, 201) else g for g in games
    ]
    changed_minutes = {**minutes, (79, H): {**minutes[79, H], 0: 15.0, 1: 45.0}}
    moved = m.adjustments(changed_games, changed_minutes, {**spreads, games[-1].day: {1: 2.0}})
    assert base[199] == moved[199]
    assert base[200].stakes != moved[200].stakes
    assert moved[200].workload < base[200].workload
    assert base[201].uncertainty != moved[201].uncertainty


def test_probability_and_decision_boundaries():
    assert m.shift_probability(0.31, 0) == pytest.approx(0.31)
    assert m.shift_probability(0.5, 1) == pytest.approx(1 - m.shift_probability(0.5, -1))
    assert m.shift_probability(0.5, 1) > 0.5
    diff = {"delta_rmse": -0.01, "ci95": [-0.02, 0.0]}
    arms = {"joint": {"win_log_loss": 0.6}, run.CANDIDATE: {"win_log_loss": 0.601}}
    card = {"arms": arms, "paired": {"joint_context_minus_joint": diff}}
    assert not run.decision(card)["beats_joint"]
    diff["ci95"][-1] = -0.001
    assert run.decision(card)["beats_joint"]
    arms[run.CANDIDATE]["win_log_loss"] = 0.60101
    assert not run.decision(card)["beats_joint"]


def test_stress_requires_exact_dev(tmp_path: Path, monkeypatch):
    raw = json.dumps(
        {"source_tree": "tree", "protocol_sha256": "pin", "predictions_sha256": "wrong"}
    ).encode()
    (tmp_path / "results.json").write_bytes(raw)
    (tmp_path / "predictions.json").write_text("{}")
    monkeypatch.setattr(run.weekly, "committed", lambda _: raw)
    for tree, pin in [("other", "pin"), ("tree", "other")]:
        with pytest.raises(ValueError, match="code or protocol"):
            run.check_dev(tmp_path, tree, pin)
    with pytest.raises(ValueError, match="predictions changed"):
        run.check_dev(tmp_path, "tree", "pin")
    (tmp_path / "results.json").write_bytes(raw + b" ")
    with pytest.raises(ValueError, match="committed"):
        run.check_dev(tmp_path, "tree", "pin")


def test_synthetic_stress_replay_checks_controls_and_seals(tmp_path: Path, monkeypatch):
    from argparse import Namespace

    games = [
        replace(game(10 * y + i, 0), season=y, day=date(y, 11, 1 + 7 * i), margin=(-8, 2, 5, -3)[i])
        for y in (2022, 2023, 2024, 2025)
        for i in range(4)
    ]
    minutes = {
        (g.game_id, t): dict.fromkeys(range(start, start + 8), 30.0)
        for g in games
        for t, start in ((H, 0), (A, 8))
    }
    shared = run.fr.Shared(games, games, minutes, {}, {}, {}, {}, {}, {}, {})
    spreads = {g.day: dict.fromkeys(range(16), 1.6) for g in games}
    preds = {g.game_id: run.Forecast(i % 3 - 1, 0.45 + 0.05 * (i % 3)) for i, g in enumerate(games)}
    rows = [
        {
            "game_id": i,
            "forecasts": dict.fromkeys(
                (*run.compare.CONTROLS, "candidate"), [f.margin, f.probability]
            ),
        }
        for i, f in preds.items()
        if i >= 20230
    ]
    cache = tmp_path / "cache"
    cache.touch()
    monkeypatch.setattr(run, "CACHE", run.digest(cache))
    monkeypatch.setattr(run.fr, "load_shared", lambda *_: shared)
    monkeypatch.setattr(run, "load_joint", lambda *_: ({k: preds for k in run.BASES}, spreads))
    monkeypatch.setattr(run.joint, "control_rows", lambda _: rows)
    monkeypatch.setattr(run.weekly, "source_tree", lambda: "tree")
    monkeypatch.setattr(run.weekly, "ROOT", tmp_path)
    monkeypatch.setattr(run, "PROTOCOL", "protocol")
    (tmp_path / "protocol").write_text("fixed")
    dev = tmp_path / "dev"
    pin = run.digest(tmp_path / "protocol")
    run.daily.seal(
        dev,
        {k: {i: f for i, f in preds.items() if i < 20230} for k in (*run.BASES, run.CANDIDATE)},
        {"source_tree": "tree", "protocol_sha256": pin},
        issue=868,
    )
    monkeypatch.setattr(
        run.weekly,
        "committed",
        lambda path: (
            dev / "results.json" if path == run.DEV_RECORD else tmp_path / path
        ).read_bytes(),
    )
    (tmp_path / "results.json").touch()
    args = Namespace(
        command="stress", dev=dev, output=tmp_path / "out", joint=tmp_path, cache=cache, sealed=None
    )
    last = rows.pop()
    with pytest.raises(ValueError, match="mismatched game keys"):
        run.run(args)
    assert not args.output.exists()
    rows.append(last)
    record = run.run(args)
    assert record["largest_change_to_dev_forecasts"] == record["v10_gap"] == 0
    assert len(record["gates"]) == 6
    assert not record["decision"]["beats_joint"]
    assert set(run.daily._sealed(args.output)[run.CANDIDATE]) == preds.keys()
