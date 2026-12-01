from __future__ import annotations

import json
import math
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Any

import pytest

from bil.evaluation.eligibility import ValidationError, digest
from bil.models.epm_calibration_registration import (
    ProspectivePin,
    verify_pretip_head,
    verify_pretip_parent,
)

ORIGIN = datetime.fromisoformat("2026-12-10T14:00:00+00:00")
PARENT = {
    "game_id": "synthetic-game",
    "schedule_sha256": "a" * 64,
    "origin_at": ORIGIN.isoformat(),
    "fit_as_of_at": (ORIGIN - timedelta(days=8)).isoformat(),
    "fit_outcomes_through_at": (ORIGIN - timedelta(days=9)).isoformat(),
    "inputs_known_through_at": ORIGIN.isoformat(),
    "generated_at": (ORIGIN + timedelta(minutes=2)).isoformat(),
    "raw_margin": -3.0,
}
CALIBRATION = {
    "labels_known_through_at": (ORIGIN - timedelta(days=6)).isoformat(),
    "fit_cutoff_at": (ORIGIN - timedelta(days=5)).isoformat(),
    "generated_at": (ORIGIN - timedelta(days=4)).isoformat(),
}


def encode(record: dict[str, Any]) -> bytes:
    return json.dumps(record, sort_keys=True, separators=(",", ":")).encode()


def example(
    parent_changes: dict[str, Any] | None = None,
    forecast_changes: dict[str, Any] | None = None,
    calibration_changes: dict[str, Any] | None = None,
) -> tuple[bytes, bytes, bytes, ProspectivePin]:
    parent = encode({**PARENT, **(parent_changes or {})})
    calibration = encode({**CALIBRATION, **(calibration_changes or {})})
    forecast = encode(
        {
            "game_id": PARENT["game_id"],
            "schedule_sha256": PARENT["schedule_sha256"],
            "origin_at": ORIGIN.isoformat(),
            "generated_at": (ORIGIN + timedelta(minutes=4)).isoformat(),
            "parent_sha256": digest(parent),
            "calibration_sha256": digest(calibration),
            **(forecast_changes or {}),
        }
    )
    pin = ProspectivePin(
        game_id=PARENT["game_id"],
        registered_at=ORIGIN - timedelta(days=2),
        origin_at=ORIGIN,
        deadline_at=ORIGIN + timedelta(hours=1),
        actual_tip_at=ORIGIN + timedelta(hours=2),
        witness_at=ORIGIN + timedelta(minutes=5),
        witness_sha256=digest(forecast),
        parent_sha256=digest(parent),
        calibration_sha256=digest(calibration),
        schedule_sha256=PARENT["schedule_sha256"],
    )
    return forecast, parent, calibration, pin


def test_verified_ancestry_accepts_deliberately_frozen_on_court_state() -> None:
    verify_pretip_parent(*example())


def test_stale_replacement_cannot_replace_registered_parent() -> None:
    _, _, _, pin = example()
    forecast, stale, calibration, replaced_pin = example(parent_changes={"raw_margin": -2.0})
    # A new valid forecast digest does not give the producer authority to re-pin its parent.
    with pytest.raises(ValidationError, match="Exact registered parent differs"):
        verify_pretip_parent(
            forecast, stale, calibration, replace(pin, witness_sha256=replaced_pin.witness_sha256)
        )


@pytest.mark.parametrize(
    ("parent_changes", "forecast_changes", "calibration_changes", "message"),
    [
        (
            {"origin_at": (ORIGIN - timedelta(days=1)).isoformat()},
            None,
            None,
            "share the registered origin",
        ),
        (
            {"fit_as_of_at": (ORIGIN + timedelta(seconds=1)).isoformat()},
            None,
            None,
            "ineligible fit or outcome",
        ),
        (
            {"fit_outcomes_through_at": PARENT["fit_as_of_at"]},
            None,
            None,
            "ineligible fit or outcome",
        ),
        (
            {"generated_at": (ORIGIN + timedelta(minutes=6)).isoformat()},
            None,
            None,
            "violates the pre-tip clocks",
        ),
        (
            None,
            None,
            {"generated_at": (ORIGIN + timedelta(days=1)).isoformat()},
            "fit or its labels were unavailable",
        ),
        (
            {"inputs_known_through_at": (ORIGIN + timedelta(seconds=1)).isoformat()},
            None,
            None,
            "inputs after the registered origin",
        ),
        (
            None,
            None,
            {"labels_known_through_at": CALIBRATION["fit_cutoff_at"]},
            "fit or its labels were unavailable",
        ),
        (None, {"parent_sha256": "0" * 64}, None, "does not name the registered ancestry"),
        (None, {"schedule_sha256": "0" * 64}, None, "do not match the registered target"),
    ],
)
def test_rehashed_invalid_ancestry_still_fails(
    parent_changes: dict[str, Any] | None,
    forecast_changes: dict[str, Any] | None,
    calibration_changes: dict[str, Any] | None,
    message: str,
) -> None:
    with pytest.raises(ValidationError, match=message):
        verify_pretip_parent(*example(parent_changes, forecast_changes, calibration_changes))


def test_exact_forecast_calibration_and_tip_are_verified() -> None:
    forecast, parent, calibration, pin = example()
    with pytest.raises(ValidationError, match="witnessed bytes"):
        verify_pretip_parent(forecast + b" ", parent, calibration, pin)
    with pytest.raises(ValidationError, match="Exact registered calibration differs"):
        verify_pretip_parent(forecast, parent, calibration + b" ", pin)
    with pytest.raises(ValidationError, match="violates the pre-tip clocks"):
        verify_pretip_parent(
            forecast, parent, calibration, replace(pin, actual_tip_at=pin.witness_at)
        )
    with pytest.raises(ValidationError, match="violates the pre-tip clocks"):
        verify_pretip_parent(
            forecast,
            parent,
            calibration,
            replace(pin, deadline_at=pin.witness_at - timedelta(seconds=1)),
        )


CALIBRATED_MARGIN = 1.25 - 3.0 * 1.125
FIT = {"ei": {"a": 1.25, "b": 1.125, "sigma": 13.5}}
HEAD = {
    "source": "ei",
    "margin": CALIBRATED_MARGIN,
    "home_win_prob": math.erfc(-CALIBRATED_MARGIN / (13.5 * math.sqrt(2))) / 2,
}


def test_witnessed_forecast_reproduces_the_registered_head() -> None:
    verify_pretip_head(
        *example(forecast_changes=HEAD, calibration_changes={"sources": FIT}), source="ei"
    )


@pytest.mark.parametrize(
    ("changes", "fit", "message"),
    [
        ({"margin": 0.0}, FIT, "do not reproduce"),
        ({"home_win_prob": 0.5}, FIT, "do not reproduce"),
        ({"home_win_prob": 0.0}, FIT, "do not reproduce"),
        ({"source": "team_rating"}, FIT, "another calibration source"),
        ({}, {"ei": {"a": 1.25, "b": 1.125, "sigma": 0}}, "sigma must be positive"),
        ({}, {"ei": {"a": True, "b": 1.125, "sigma": 13.5}}, "finite numeric"),
        ({}, {"team_rating": FIT["ei"]}, "lacks the registered head"),
    ],
)
def test_witness_digest_does_not_authorize_wrong_head_math(
    changes: dict[str, Any], fit: dict[str, Any], message: str
) -> None:
    # Each malformed product has a matching witness digest, parent and validated time chain.
    args = example(forecast_changes={**HEAD, **changes}, calibration_changes={"sources": fit})
    verify_pretip_parent(*args)
    with pytest.raises(ValidationError, match=message):
        verify_pretip_head(*args, source="ei")


@pytest.mark.parametrize(
    ("raw", "expected", "outside", "wrong_inside"),
    [
        (-200.0, 1e-12, 1e-100, 1.1e-12),
        (200.0, 1 - 1e-12, math.nextafter(1.0, 0.0), 1 - 1.1e-12),
    ],
)
def test_witnessed_head_checks_both_clipped_probability_tails(
    raw: float, expected: float, outside: float, wrong_inside: float
) -> None:
    fit = {"ei": {"a": 0.0, "b": 1.0, "sigma": 13.5}}
    forecast = {"source": "ei", "margin": raw, "home_win_prob": expected}
    verify_pretip_head(*example({"raw_margin": raw}, forecast, {"sources": fit}), source="ei")
    for incorrect in (outside, wrong_inside):
        args = example(
            {"raw_margin": raw}, {**forecast, "home_win_prob": incorrect}, {"sources": fit}
        )
        with pytest.raises(ValidationError, match="do not reproduce"):
            verify_pretip_head(*args, source="ei")
