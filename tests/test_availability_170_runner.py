"""Offline unit tests for the #170 availability-aware minutes & matched EI benchmark runner."""

from __future__ import annotations

from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from bil.models.availability_170_runner import (
    evaluate_matched_ei_outcomes,
    load_frozen_ei_snapshot,
    paired_minutes_bootstrap,
)
from bil.models.availability_minutes import GameForecast, Pregame, TeamForecast
from bil.models.team_outcomes import Snapshot


def _fc(
    gid: str,
    home: str,
    away: str,
    h_base: dict[int, float],
    h_cand: dict[int, float],
    a_base: dict[int, float],
    a_cand: dict[int, float],
    cov: str = "availability",
) -> GameForecast:
    now = datetime(2026, 11, 28, 23, 30, tzinfo=UTC)
    return GameForecast(
        game_id=gid,
        origin=now,
        generated_at=now,
        schedule_sha256="a" * 64,
        roster_sha256=("b" * 64,),
        box_sha256=("c" * 64,),
        pdf_sha256="d" * 64,
        crosswalk_sha256="e" * 64,
        teams={
            home: TeamForecast(h_base, h_cand, cov, 0, 0),
            away: TeamForecast(a_base, a_cand, cov, 0, 0),
        },
    )


def test_load_frozen_ei_snapshot(tmp_path: Path) -> None:
    p = tmp_path / "ratings.csv"
    p.write_text(
        "as_of,player_id,prior_offense,prior_defense,deviation_offense,deviation_defense,"
        "rating_offense,rating_defense,rating_total,window_possessions,box_history,"
        "snapshot_id,spm_origin,artifact_version,cold_offense,cold_defense\n"
        "2026-11-15,101,1.0,0.5,0.2,0.1,1.2,0.6,1.8,5000,True,abc,orig,v2,-0.3,-0.1\n",
        encoding="utf-8",
    )
    snap = load_frozen_ei_snapshot(p)
    assert snap.as_of == date(2026, 11, 15)
    assert snap.total == {101: pytest.approx(1.8)}
    assert snap.cold == pytest.approx(-0.4)


def test_paired_minutes_bootstrap_and_matched_ei_outcomes() -> None:
    tip = datetime(2026, 11, 29, 0, 0, tzinfo=UTC)
    games = [
        Pregame(2026, "g1", "AWY@HOM", tip, tip, "a" * 64, "H", "A", "Home", "Away"),
        Pregame(2026, "g2", "HOM@AWY", tip, tip, "a" * 64, "A", "H", "Away", "Home"),
    ]
    # Player 1 (+4.0 EI) is OUT on g1; candidate zeroes player 1 and shifts minutes to player 2 (-1.0).
    fc1 = _fc(
        "g1",
        "H",
        "A",
        h_base={1: 120.0, 2: 120.0},
        h_cand={1: 0.0, 2: 240.0},
        a_base={3: 240.0},
        a_cand={3: 240.0},
    )
    fc2 = _fc(
        "g2",
        "A",
        "H",
        h_base={3: 240.0},
        h_cand={3: 240.0},
        a_base={1: 120.0, 2: 120.0},
        a_cand={1: 0.0, 2: 240.0},
    )
    actual_minutes = {
        ("g1", "H"): {2: 240.0},
        ("g1", "A"): {3: 240.0},
        ("g2", "A"): {3: 240.0},
        ("g2", "H"): {2: 240.0},
    }
    boot = paired_minutes_bootstrap([fc1, fc2], actual_minutes, draws=200, seed=7)
    assert boot["games"] == 2
    assert boot["delta_mae"] < 0.0
    assert boot["mae_ci95_game"][1] < 0.0

    snap = Snapshot(
        as_of=date(2026, 11, 15), total={1: 4.0, 2: -1.0, 3: 0.0}, cold=-0.4, snapshot_id="test"
    )
    # Without star player 1, H is worse than A; H loses g1 by 4 and loses g2 (at A) by 6.
    ei_res = evaluate_matched_ei_outcomes(
        games,
        {"g1": fc1, "g2": fc2},
        actual_minutes,
        {"g1": -4.0, "g2": 6.0},
        snap,
        pace=100.0,
        ei_calib={"a": 2.0, "b": 0.95, "sigma": 13.5},
    )
    assert ei_res["games"] == 2
    assert (
        ei_res["arms"]["ei_availability_minutes"]["margin_rmse"]
        < ei_res["arms"]["ei_baseline_minutes"]["margin_rmse"]
    )
    assert ei_res["arms"]["ei_oracle_realized_minutes_diagnostic"]["margin_rmse"] == pytest.approx(
        ei_res["arms"]["ei_availability_minutes"]["margin_rmse"]
    )
