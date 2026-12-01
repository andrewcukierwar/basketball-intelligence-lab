"""Synthetic unit tests for #239 historical Skills context schedule, state, and scorer."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import numpy as np
import pytest

from bil.data.pilot_sources import sha256_file
from bil.features.box import FEATURES, Appearance
from bil.models import skill_context_score
from bil.models.skill_context_hist import (
    ARMS,
    CODES,
    ScheduledTeamGame,
    SeasonContextState,
    calendar_progression,
    eval_arm_delta,
    fit_arm_adjustment,
)
from bil.models.skill_context_score import _bootstrap_ci, decide_context, verified_context


def _app(
    game_id: str,
    game_date: date,
    team_id: str,
    opp_team_id: str,
    player_id: str = "101",
    pts: int = 12,
) -> Appearance:
    return Appearance(
        game_id=game_id,
        player_id=player_id,
        team_id=team_id,
        opp_team_id=opp_team_id,
        season_type="regular",
        game_date=game_date,
        minutes_ms=24 * 60_000,
        fgm=5,
        fga=10,
        fg3m=1,
        fg3a=3,
        ftm=1,
        fta=2,
        pts=pts,
        oreb=1,
        dreb=4,
        ast=3,
        tov=2,
        stl=1,
        blk=1,
        pf=2,
    )


def test_season_context_state_refuses_same_day_and_future_queries() -> None:
    state = SeasonContextState(2023)
    d1 = date(2023, 10, 24)
    g1 = (
        ScheduledTeamGame(2023, "0022300001", d1, "regular", "1", "2", 1.0, True),
        ScheduledTeamGame(2023, "0022300001", d1, "regular", "2", "1", -1.0, True),
    )
    a1 = (_app("0022300001", d1, "1", "2", "101"), _app("0022300001", d1, "2", "1", "202"))
    # Before ingesting d1, querying d1 is valid (no prior games)
    cols, meta = state.features_for_day(d1, g1)
    assert meta["max_box_source_date"] is None
    assert np.all(cols[CODES[0]]["opp"] == 0.0)
    assert np.all(cols[CODES[0]]["rest_known"] == 0.0)

    state.ingest_day(d1, g1, a1)
    # Querying same day or earlier after ingest must raise
    with pytest.raises(ValueError, match="strictly after"):
        state.features_for_day(d1, g1)
    with pytest.raises(ValueError, match="strictly increasing"):
        state.ingest_day(d1, g1, a1)

    d2 = date(2023, 10, 25)
    g2 = (
        ScheduledTeamGame(2023, "0022300002", d2, "regular", "1", "2", -1.0, True),
        ScheduledTeamGame(2023, "0022300002", d2, "regular", "2", "1", 1.0, True),
    )
    cols2, meta2 = state.features_for_day(d2, g2)
    assert meta2["max_box_source_date"] == d1.isoformat()
    assert meta2["max_rest_source_date"] == d1.isoformat()
    assert np.all(cols2[CODES[0]]["b2b"] == 1.0)
    assert np.all(cols2[CODES[0]]["rest_days"] == 0.0)


def test_null_designation_maps_to_zero_after_standardization() -> None:
    feature = FEATURES[0]
    rng = np.random.default_rng(7)
    n = 200
    desig = np.where(np.arange(n) % 2 == 0, 1.0, -1.0)
    known = np.ones(n, dtype=np.bool_)
    known[:10] = False
    desig[:10] = 0.0
    offset = np.full(n, -1.0)
    exp = np.full(n, 10.0)
    num = np.clip(rng.binomial(10, 0.35 + 0.03 * desig * known), 0, 10).astype(np.float64)
    adj = fit_arm_adjustment(
        feature, ("designation",), {"designation": desig}, known, offset, num, exp
    )
    assert adj.success
    # Unknown designation row must get exactly beta0 (zero slope contribution)
    d_unknown = eval_arm_delta(
        adj, {"designation": np.array([0.0, 99.0])}, np.array([False, False], dtype=np.bool_)
    )
    assert np.allclose(d_unknown, adj.beta0)


def test_calendar_progression_bounds() -> None:
    assert calendar_progression(2023, date(2023, 10, 1)) == pytest.approx(0.0)
    assert calendar_progression(2023, date(2024, 6, 1)) == pytest.approx(1.0)


def test_bootstrap_ci_is_deterministic_and_decide_enforces_gate() -> None:
    n_rows = 30
    n_stats = len(FEATURES)
    n_pairs = len(skill_context_score.PAIRS)
    exp = np.ones((n_rows, n_stats), dtype=np.float64)
    diff = np.zeros((n_rows, n_stats, n_pairs), dtype=np.float64)
    diff[:, :, 0] = -0.002  # add_opp_minus_recal strongly favorable
    gids = np.arange(n_rows, dtype=np.int64)
    seasons = np.where(gids < 15, 2023, 2024).astype(np.int64)
    first = _bootstrap_ci(diff, exp, gids, seasons, 23900)
    second = _bootstrap_ci(diff, exp, gids, seasons, 23900)
    assert first == second
    assert first["available"] is True

    # Test decide_context gate thresholds
    support = {c: {"rows": 200, "games": 120, "players": 110, "weeks": 14} for c in CODES}
    reg_pooled = {
        "pairs": {
            "add_opp_minus_recal": {"normalized_pooled_delta": -1.5},
            "add_opp_minus_agnostic": {"normalized_pooled_delta": -0.8},
        },
        "bootstrap": {
            k: {
                "available": True,
                "pairs": {"add_opp_minus_recal": {"normalized_pooled_ci95": [-2.0, -0.5]}},
            }
            for k in ("game", "player", "week")
        },
    }
    reg_seasons = {
        "2023": {
            "pairs": {"add_opp_minus_recal": {"normalized_pooled_delta": -1.4}},
            "support_by_stat": support,
        },
        "2024": {
            "pairs": {"add_opp_minus_recal": {"normalized_pooled_delta": -1.6}},
            "support_by_stat": support,
        },
    }
    passed = decide_context(reg_pooled, reg_seasons)
    assert passed["verdict"] == "eligible_for_240"

    # If agnostic delta is non-negative, must retain agnostic skills
    bad_agnostic = {
        **reg_pooled,
        "pairs": {
            "add_opp_minus_recal": {"normalized_pooled_delta": -1.5},
            "add_opp_minus_agnostic": {"normalized_pooled_delta": 0.05},
        },
    }
    assert decide_context(bad_agnostic, reg_seasons)["verdict"] == "retain_agnostic_skills"


def test_verified_context_refuses_tampered_index(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        skill_context_score,
        "verify_protocol",
        lambda *_args, **_kwargs: {
            "head_commit": "0" * 40,
            "sha256": skill_context_score.PROTOCOL_PIN,
        },
    )
    idx = tmp_path / "index.json"
    idx.write_text(
        json.dumps(
            {
                "protocol": {"head_commit": "wrong"},
                "registration_sha256": "bad",
                "bundle_manifest_sha256": "bad",
                "bundle_results_sha256": "bad",
                "arms": list(ARMS),
                "codes": list(CODES),
                "seasons": {"2023": {}, "2024": {}},
            }
        ),
        encoding="utf-8",
    )
    pin = sha256_file(idx)
    with pytest.raises(ValueError, match="differs from registered #239 protocol"):
        verified_context(tmp_path, tmp_path, pin, "0" * 40)
