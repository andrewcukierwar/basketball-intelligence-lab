"""Synthetic #724 cases. No live roots, signed receipts or network required."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from bil.evaluation import m12_burnin_feasibility as feasibility
from bil.evaluation.m12_live_burnin import ET

TIP = datetime(2026, 12, 16, 19, tzinfo=ET)
DEADLINE = TIP - timedelta(minutes=25)
EPSILON = timedelta(microseconds=1)


def _row(number: int, tip: datetime = TIP) -> dict[str, object]:
    return {"game_id": f"002{number:07d}", "game_date": tip.date(), "start_time": tip}


def test_full_schedule_keeps_elapsed_games_including_stale_pending_and_missing_days(tmp_path):
    rows = [_row(i, TIP + timedelta(days=int(i >= 28) * 14)) for i in range(114)]
    rows.extend(
        [
            _row(114, TIP - timedelta(days=1)),
            _row(115, TIP + timedelta(days=15)),
            {**_row(116), "game_id": "0040000116"},
        ]
    )
    day = tmp_path / TIP.date().isoformat()
    day.mkdir()
    (day / "funnel.json").write_text(
        json.dumps(
            {
                "games": {
                    rows[0]["game_id"]: {"status": "pending_future_origin"},
                    rows[1]["game_id"]: {"status": "already_sealed"},
                }
            }
        )
    )
    result = feasibility.assess(rows, tmp_path, TIP + timedelta(days=3))
    assert result["scheduled"] == 114
    assert result["required"] == 109
    assert result["miss_budget"] == 5
    assert result["verified"] == 0
    assert result["missed"] == 28
    assert result["maximum_achievable"] == result["remaining"] == 86
    assert result["maximum_fraction"] == pytest.approx(86 / 114)
    assert result["gate_reachable"] is False
    assert len(result["days"]) == 15
    assert result["days"][-1]["scheduled"] == 86


def test_exactly_95_percent_still_possible_at_inclusive_cutoff(tmp_path):
    rows = [_row(i, TIP + timedelta(hours=i)) for i in range(2)]
    rows += [_row(i, TIP + timedelta(days=1)) for i in range(2, 20)]
    second = DEADLINE + timedelta(hours=1)
    at = feasibility.assess(rows, tmp_path, second.astimezone(UTC))
    assert at["missed"] == 1 and at["maximum_fraction"] == 0.95
    assert at["gate_reachable"] is True and at["unreachable_after_et"] is None
    after = feasibility.assess(rows, tmp_path, second + EPSILON)
    assert after["missed"] == 2 and after["gate_reachable"] is False
    assert after["unreachable_after_et"] == second.isoformat()


def _seal(root: Path) -> Path:
    game_id = str(_row(1)["game_id"])
    directory = root / TIP.date().isoformat() / game_id
    directory.mkdir(parents=True)
    (directory.parent / "funnel.json").write_text(
        json.dumps({"games": {game_id: {"status": "sealed"}}})
    )
    (directory / "forecast.json").write_text(
        json.dumps(
            {
                "game_id": game_id,
                "origin": (TIP - timedelta(minutes=30)).isoformat(),
                "generated_at": DEADLINE.isoformat(),
                "frozen_at": DEADLINE.isoformat(),
            }
        )
    )
    return directory


def test_existing_bound_seal_can_still_receive_a_receipt_but_never_counts_early(tmp_path):
    directory = _seal(tmp_path)
    expiry = DEADLINE + timedelta(hours=24)
    at = feasibility.assess([_row(1)], tmp_path, expiry)
    assert at["verified"] == 0 and at["awaiting_receipt"] == at["maximum_achievable"] == 1
    after = feasibility.assess([_row(1)], tmp_path, expiry + EPSILON)
    assert after["maximum_achievable"] == 0
    assert after["unreachable_after_et"] == expiry.isoformat()
    (directory / "forecast.tsr").write_bytes(b"invalid")
    unresolved = feasibility.assess([_row(1)], tmp_path, TIP)
    assert unresolved["missed"] == unresolved["verified"] == 0
    assert unresolved["unresolved"] == unresolved["maximum_achievable"] == 1


def test_receipt_requires_game_binding_and_must_predate_observation(tmp_path):
    directory = _seal(tmp_path)

    def verified(_root, day):
        return {"results": [{"game_id": directory.name, "ok": True, "signed_at": TIP.isoformat()}]}

    with pytest.raises(ValueError, match="after observation"):
        feasibility.assess([_row(1)], tmp_path, TIP - EPSILON, verify_fn=verified)
    assert feasibility.assess([_row(1)], tmp_path, TIP, verify_fn=verified)["verified"] == 1
    mismatch = _row(1, TIP + timedelta(minutes=1))
    assert feasibility.assess([mismatch], tmp_path, TIP, verify_fn=verified)["missed"] == 1


def test_invalid_denominators_and_clocks_fail_closed(tmp_path, capsys):
    with pytest.raises(ValueError, match="empty"):
        feasibility.assess([], tmp_path, TIP)
    with pytest.raises(ValueError, match="duplicate"):
        feasibility.assess([_row(1), _row(1, TIP + timedelta(days=1))], tmp_path, TIP)
    with pytest.raises(ValueError, match="timezone"):
        feasibility.assess([_row(1)], tmp_path, TIP.replace(tzinfo=None))
    with pytest.raises(ValueError, match="missing sealer root"):
        feasibility.assess([_row(1)], tmp_path / "wrong", TIP)
    (tmp_path / "pin.json").write_text("{}")
    assert feasibility.main(["--denominator-dir", str(tmp_path)]) == 2
    assert "original Dec 14" in capsys.readouterr().err


def test_stale_funnel_does_not_prove_an_irrecoverable_miss(tmp_path):
    directory = _seal(tmp_path)
    (directory.parent / "funnel.json").write_text('{"games": {}}')

    def verified(_root, day):
        return {"results": [{"game_id": directory.name, "ok": True, "signed_at": TIP.isoformat()}]}

    result = feasibility.assess([_row(1)], tmp_path, TIP + timedelta(days=2), verify_fn=verified)
    assert result["verified"] == result["missed"] == 0
    assert result["unresolved"] == 1
