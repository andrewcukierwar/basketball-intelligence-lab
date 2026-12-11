"""Prospective appearance ledger (#489): deterministic precedence, fail-closed unknowns."""

from __future__ import annotations

import pytest

from bil.data.appearance import (
    AppearanceEvidence,
    appearance_from_mappings,
    build_appearances,
    classify_appearance,
    contract_status,
)


def ev(**changes: object) -> AppearanceEvidence:
    base: dict[str, object] = {
        "game_id": "0022600001",
        "player_id": 101,
        "team_id": 1610612738,
        "roster_known": True,
        "on_roster": True,
    }
    base.update(changes)
    return AppearanceEvidence(**base)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "evidence,expected",
    [
        (ev(minutes=24.5), "played"),
        (ev(minutes=0.0), "dnp_cd"),
        (ev(minutes=None), "dnp_cd"),
        (
            ev(minutes=0.0, report_status="out", report_severity="minor_soft_tissue"),
            "inactive_injured",
        ),
        (ev(minutes=None, report_status="out"), "inactive_injured"),
        (ev(minutes=0.0, report_status="questionable"), "dnp_cd"),
        (ev(minutes=0.0, espn_inactive=True), "inactive_injured"),
        (ev(minutes=0.0, espn_inactive=False), "dnp_cd"),
        (ev(on_roster=False, minutes=None), "not_on_roster"),
        (ev(on_roster=False, report_status="out"), "not_on_roster"),
        (ev(roster_known=False, on_roster=False, minutes=None), "unknown"),
        (ev(roster_known=False, minutes=0.0), "unknown"),
        # Played wins over every other signal (same-day roster moves happen).
        (ev(minutes=3.0, on_roster=False, report_status="out"), "played"),
        (ev(minutes=3.0, roster_known=False), "played"),
    ],
)
def test_classify_appearance_precedence(evidence, expected):
    assert classify_appearance(evidence) == expected


def test_contract_status_mapping():
    assert contract_status("played") == "played"
    assert contract_status("dnp_cd") == "dnp"
    assert contract_status("inactive_injured") == "inactive"
    assert contract_status("not_on_roster") == "unknown"
    assert contract_status("unknown") == "unknown"


def test_build_appearances_carries_evidence_fields():
    rows = build_appearances(
        [
            ev(player_id=1, minutes=30.0, started=True),
            ev(player_id=2, minutes=0.0, report_status="out", report_severity="illness"),
        ]
    )
    assert rows[0]["status"] == "played" and rows[0]["started"] is True
    assert rows[1]["status"] == "inactive_injured"
    assert rows[1]["report_status"] == "out" and rows[1]["report_severity"] == "illness"


def test_appearance_from_mappings_absent_roster_evidence_is_unknown():
    unknown = appearance_from_mappings(
        game_id="0022600001",
        player_id=7,
        team_id=1610612738,
        roster_player_ids=None,
        box_minutes={7: 0.0},
        report={7: ("out", "minor_soft_tissue")},
    )
    assert unknown["status"] == "unknown"
    known = appearance_from_mappings(
        game_id="0022600001",
        player_id=7,
        team_id=1610612738,
        roster_player_ids=[7, 8],
        box_minutes={},
        report={7: ("out", "minor_soft_tissue")},
    )
    assert known["status"] == "inactive_injured"
    assert known["report_severity"] == "minor_soft_tissue"


def test_report_status_matching_is_case_insensitive():
    assert classify_appearance(ev(minutes=0.0, report_status=" Out ")) == "inactive_injured"


def test_invalid_minutes_raise():
    import math

    with pytest.raises(ValueError, match="invalid box minutes"):
        classify_appearance(ev(minutes=math.nan))
    with pytest.raises(ValueError, match="invalid box minutes"):
        classify_appearance(ev(minutes=-1.0))
    with pytest.raises(ValueError, match="invalid box minutes"):
        classify_appearance(ev(minutes=math.inf))
