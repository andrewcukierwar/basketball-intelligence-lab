"""Eval-only closing-line store (#489): pre-tip guard, immutable receipts, segregation."""

from __future__ import annotations

import json
import stat
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from bil.data.market_eval import (
    load_market_lines,
    parse_scoreboard_lines,
    record_market_lines,
)

TIP = datetime(2026, 12, 1, 0, 30, tzinfo=UTC)


def _scoreboard(details: str = "BOS -5.5", spread: float = -5.5) -> bytes:
    payload = {
        "events": [
            {
                "id": "401859100",
                "date": "2026-12-01T00:30:00Z",
                "competitions": [
                    {
                        "competitors": [
                            {"homeAway": "home", "team": {"id": "2", "abbreviation": "BOS"}},
                            {"homeAway": "away", "team": {"id": "25", "abbreviation": "NYK"}},
                        ],
                        "odds": [
                            {
                                "provider": {"name": "DraftKings"},
                                "details": details,
                                "spread": spread,
                                "overUnder": 224.5,
                                "moneyline": {"home": -200, "away": 170},
                            }
                        ],
                    }
                ],
            }
        ]
    }
    return json.dumps(payload).encode()


def test_parse_home_spread_from_details_for_either_favorite():
    rows, tips = parse_scoreboard_lines(_scoreboard("BOS -5.5", -5.5))
    assert rows[0]["home_spread"] == -5.5 and rows[0]["spread_basis"] == "details"
    assert rows[0]["over_under"] == 224.5
    assert rows[0]["moneyline_home"] == -200 and rows[0]["moneyline_away"] == 170
    assert tips["401859100"] == TIP
    rows, _ = parse_scoreboard_lines(_scoreboard("NYK -3.5", -3.5))
    assert rows[0]["home_spread"] == 3.5 and rows[0]["spread_basis"] == "details"


def test_record_accepts_only_strictly_pre_tip(tmp_path: Path):
    before = record_market_lines(
        tmp_path / "market-eval", _scoreboard(), TIP - timedelta(minutes=1)
    )
    assert before["accepted"] == 1 and before["rejected"] == []
    assert before["use"] == "evaluation_only_never_training"
    for captured in (TIP, TIP + timedelta(minutes=5)):
        receipt = record_market_lines(tmp_path / "market-eval", _scoreboard(), captured)
        assert receipt["accepted"] == 0
        assert receipt["rejected"][0]["reason"] == "captured_at_not_before_tip"


def test_record_rejects_unknown_tip_and_naive_clock(tmp_path: Path):
    payload = json.dumps(
        {"events": [{"id": "x1", "competitions": [{"odds": [{"spread": -2.0}]}]}]}
    ).encode()
    receipt = record_market_lines(tmp_path / "market-eval", payload, TIP - timedelta(hours=2))
    assert receipt["rejected"][0]["reason"] == "unknown_tip"
    with pytest.raises(ValueError, match="timezone-aware"):
        record_market_lines(tmp_path / "market-eval", _scoreboard(), datetime(2026, 12, 1))


def test_explicit_tip_map_overrides_payload_date(tmp_path: Path):
    later_tip = TIP + timedelta(days=1)
    receipt = record_market_lines(
        tmp_path / "market-eval",
        _scoreboard(),
        TIP + timedelta(hours=1),
        tip_at_by_event={"401859100": later_tip},
    )
    assert receipt["accepted"] == 1


def test_round_trip_and_immutability(tmp_path: Path):
    store = tmp_path / "market-eval"
    receipt = record_market_lines(store, _scoreboard(), TIP - timedelta(minutes=30))
    rows_path = store / receipt["rows_object"]
    assert stat.S_IMODE(rows_path.stat().st_mode) == 0o444
    payload_path = store / receipt["payload_object"]
    assert stat.S_IMODE(payload_path.stat().st_mode) == 0o444
    loaded = load_market_lines(store)
    assert len(loaded) == 1
    assert loaded[0]["home_spread"] == -5.5
    assert loaded[0]["captured_at"] < loaded[0]["scheduled_tip_at"]
    # Re-recording identical bytes at the same instant dedups instead of overwriting.
    again = record_market_lines(store, _scoreboard(), TIP - timedelta(minutes=30))
    assert again["payload_created_new"] is False
    assert len(load_market_lines(store)) == 1


def test_unmatched_details_abbreviation_is_unavailable_not_guessed():
    rows, _tips = parse_scoreboard_lines(_scoreboard("ZZZ -3.5", -3.5))
    assert rows[0]["home_spread"] is None
    assert rows[0]["spread_basis"] == "unavailable"
    assert rows[0]["spread"] == -3.5  # raw field still recorded verbatim


def test_missing_details_never_sign_assumes_the_raw_spread():
    payload = json.dumps(
        {
            "events": [
                {
                    "id": "401859100",
                    "date": "2026-12-01T00:30:00Z",
                    "competitions": [
                        {
                            "competitors": [
                                {"homeAway": "home", "team": {"id": "2", "abbreviation": "BOS"}},
                                {"homeAway": "away", "team": {"id": "25", "abbreviation": "NYK"}},
                            ],
                            "odds": [{"provider": {"name": "DK"}, "spread": -3.5}],
                        }
                    ],
                }
            ]
        }
    ).encode()
    rows, _tips = parse_scoreboard_lines(payload)
    assert rows[0]["home_spread"] is None and rows[0]["spread_basis"] == "unavailable"


def test_load_refuses_tampered_market_receipts(tmp_path: Path):
    store = tmp_path / "market-eval"
    receipt = record_market_lines(store, _scoreboard(), TIP - timedelta(minutes=30))
    manifest_path = next((store / "captures").glob("*/manifest.json"))
    original = json.loads(manifest_path.read_bytes())
    manifest_path.chmod(0o644)

    def load_with(**changes: object) -> None:
        manifest_path.write_text(json.dumps({**original, **changes}))
        load_market_lines(store)

    with pytest.raises(ValueError, match="content-addressed"):
        load_with(rows_object=receipt["payload_object"])
    with pytest.raises(ValueError, match="row count"):
        load_with(accepted=original["accepted"] + 1)
    with pytest.raises(ValueError, match="clock"):
        load_with(captured_at=(TIP - timedelta(minutes=29)).isoformat())
