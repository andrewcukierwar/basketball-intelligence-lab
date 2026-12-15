"""Synthetic tests for the #678 live #170 daily sealer. Fully offline: synthetic
games/roster/box parents only; no private data, no network, no TSA calls."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from typing import Any

import pytest

from bil.evaluation import rfc3161_receipts
from bil.evaluation.rfc3161_receipts import ReceiptError
from bil.features.box import Appearance
from bil.models import availability_170_daily as daily
from bil.models.availability_minutes import (
    BoxGameCapture,
    Member,
    Pregame,
    RosterSnapshot,
    box_at,
)

TIP = datetime.fromisoformat("2026-11-28T20:00:00-05:00")
ORIGIN = TIP - timedelta(minutes=30)
DAY = date(2026, 11, 28)
IN_WINDOW = ORIGIN + timedelta(minutes=2)


def _line(game: str, player: int, team: str, mins: int) -> Appearance:
    return Appearance.from_record(
        {
            "game_id": game,
            "player_id": player,
            "team_id": team,
            "opp_team_id": "opp",
            "game_date": "2026-11-27",
            "min": mins,
        }
    )


def _game(**overrides: Any) -> Pregame:
    fields: dict[str, Any] = {
        "season": 2026,
        "game_id": "0022600299",
        "matchup": "AAA@BBB",
        "scheduled_tip": TIP,
        "schedule_available_at": ORIGIN - timedelta(days=1),
        "schedule_sha256": "b" * 64,
        "home_id": "h",
        "away_id": "a",
        "home_report_name": "Home",
        "away_report_name": "Away",
    }
    fields.update(overrides)
    return Pregame(**fields)


def _snapshot() -> RosterSnapshot:
    return RosterSnapshot(
        ORIGIN - timedelta(days=3),
        ORIGIN - timedelta(days=2),
        "a" * 64,
        frozenset(("h", "a")),
        (
            Member(1, "h", "One, Test"),
            Member(2, "h", "Two, Test"),
            Member(3, "a", "Three, Test"),
            Member(4, "a", "Four, Test"),
        ),
    )


def _captures() -> list[BoxGameCapture]:
    game_id = "0022600290"
    return [
        BoxGameCapture(
            2026,
            game_id,
            ORIGIN - timedelta(hours=12),
            "c" * 64,
            (
                _line(game_id, 1, "h", 30),
                _line(game_id, 2, "h", 20),
                _line(game_id, 3, "a", 25),
                _line(game_id, 4, "a", 15),
            ),
        )
    ]


def _process(
    tmp_path: Path,
    *,
    now: datetime,
    game: Pregame | None = None,
    snapshot: RosterSnapshot | None = None,
    ei: daily.EiProvenance | None = None,
    timestamp: bool = False,
) -> dict[str, Any]:
    return daily.process_games(
        [game or _game()],
        [],
        snapshot if snapshot is not None else _snapshot(),
        [],
        _captures(),
        day=DAY,
        output_root=tmp_path,
        clock=lambda: now,
        ei=ei,
        timestamp_receipts=timestamp,
    )


def test_seals_in_window_and_rerun_is_idempotent(tmp_path: Path) -> None:
    result = _process(tmp_path, now=IN_WINDOW)
    record = result["decisions"]["0022600299"]
    assert record["status"] == "sealed"
    assert result["counts"] == {"sealed": 1}
    payload = tmp_path / DAY.isoformat() / "0022600299" / "forecast.json"
    raw = payload.read_bytes()
    assert sha256(raw).hexdigest() == record["forecast_sha256"]
    import json

    body = json.loads(raw)
    assert body["origin"] == ORIGIN.isoformat()
    assert body["generated_at"] == IN_WINDOW.isoformat()
    assert body["frozen_at"] == IN_WINDOW.isoformat()
    assert body["version"] == "availability-minutes-issue-170-v1"
    for team in ("h", "a"):
        assert sum(body["teams"][team]["baseline"].values()) == pytest.approx(240)

    again = _process(tmp_path, now=IN_WINDOW)
    assert again["decisions"]["0022600299"]["status"] == "already_sealed"
    assert again["decisions"]["0022600299"]["teams"]["h"]["coverage"] == "no_eligible_report"
    assert payload.read_bytes() == raw


def test_missed_origin_is_never_sealed_late(tmp_path: Path) -> None:
    result = _process(tmp_path, now=ORIGIN + timedelta(minutes=6))
    record = result["decisions"]["0022600299"]
    assert record["status"] == "missed_origin"
    assert not (tmp_path / DAY.isoformat() / "0022600299").exists()


def test_future_origin_is_pending(tmp_path: Path) -> None:
    result = _process(tmp_path, now=ORIGIN - timedelta(minutes=1))
    assert result["decisions"]["0022600299"]["status"] == "pending_future_origin"
    assert not (tmp_path / DAY.isoformat() / "0022600299").exists()


def test_late_schedule_is_funnelled_not_sealed(tmp_path: Path) -> None:
    game = _game(schedule_available_at=ORIGIN + timedelta(minutes=1))
    result = _process(tmp_path, now=IN_WINDOW, game=game)
    assert result["decisions"]["0022600299"]["status"] == "late_schedule"
    assert not (tmp_path / DAY.isoformat() / "0022600299").exists()


def test_missing_roster_and_non_predating_ei_block_sealing(tmp_path: Path) -> None:
    result = daily.process_games(
        [_game()],
        [],
        None,
        [],
        _captures(),
        day=DAY,
        output_root=tmp_path,
        clock=lambda: IN_WINDOW,
        timestamp_receipts=False,
    )
    assert result["decisions"]["0022600299"]["status"] == "no_roster_snapshot"

    stale = daily.EiProvenance("ratings.csv", "d" * 64, DAY, "snapshot")
    result = _process(tmp_path, now=IN_WINDOW, ei=stale)
    assert result["decisions"]["0022600299"]["status"] == "ei_not_predating_origin"
    assert not (tmp_path / DAY.isoformat() / "0022600299").exists()

    fresh = daily.EiProvenance("ratings.csv", "d" * 64, DAY - timedelta(days=1), "snapshot")
    result = _process(tmp_path, now=IN_WINDOW, ei=fresh)
    assert result["decisions"]["0022600299"]["status"] == "sealed"


def test_tsa_failure_keeps_the_sealed_forecast(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def down(*_args: Any, **_kwargs: Any) -> Any:
        raise ReceiptError("every pinned timestamp authority failed: synthetic")

    monkeypatch.setattr(rfc3161_receipts, "timestamp_with_fallback", down)
    result = _process(tmp_path, now=IN_WINDOW, timestamp=True)
    record = result["decisions"]["0022600299"]
    sealed_dir = tmp_path / DAY.isoformat() / "0022600299"
    assert record["status"] == "sealed" and record["tsa_status"] == "failed"
    assert (sealed_dir / "forecast.json").exists()
    assert not (sealed_dir / "forecast.tsr").exists()


def test_tsa_success_writes_a_receipt_sidecar(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    signed = datetime(2026, 11, 29, 0, 32, tzinfo=UTC)

    def fake(directory: Path, _manifest: Path, *_args: Any, **_kwargs: Any) -> Any:
        (directory / "forecast.tsr").write_bytes(b"synthetic-tsr")
        return (
            signed,
            "sectigo",
            [{"tsa_id": "freetsa", "ok": False}, {"tsa_id": "sectigo", "ok": True}],
        )

    monkeypatch.setattr(rfc3161_receipts, "timestamp_with_fallback", fake)
    result = _process(tmp_path, now=IN_WINDOW, timestamp=True)
    record = result["decisions"]["0022600299"]
    sealed_dir = tmp_path / DAY.isoformat() / "0022600299"
    assert record["tsa_status"] == "verified" and record["tsa_id"] == "sectigo"
    import json

    sidecar = json.loads((sealed_dir / "receipt.json").read_text(encoding="utf-8"))
    assert (
        sidecar["payload_sha256"] == sha256((sealed_dir / "forecast.json").read_bytes()).hexdigest()
    )
    assert sidecar["tsa_id"] == "sectigo"


def test_funnel_merges_runs_per_day(tmp_path: Path) -> None:
    record = {
        "game_id": "0022600299",
        "matchup": "AAA@BBB",
        "status": "pending_future_origin",
        "scheduled_tip": TIP.isoformat(),
        "origin": ORIGIN.isoformat(),
    }
    funnel = daily._merge_funnel(
        tmp_path,
        DAY,
        run_record={"started_at": IN_WINDOW.isoformat(), "counts": {}},
        decisions={"0022600299": record},
        provenance={"store": "x"},
    )
    record = {**record, "status": "sealed"}
    funnel = daily._merge_funnel(
        tmp_path,
        DAY,
        run_record={"started_at": IN_WINDOW.isoformat(), "counts": {}},
        decisions={"0022600299": record},
        provenance={"store": "x"},
    )
    assert funnel["run_count"] == 2
    assert funnel["games"]["0022600299"]["status"] == "sealed"
    assert funnel["counts"] == {"sealed": 1}
    assert (tmp_path / DAY.isoformat() / "funnel.json").exists()


def test_ei_provenance_record_is_json_serializable(tmp_path: Path) -> None:
    import json

    ratings = tmp_path / "ratings.csv"
    ratings.write_text(
        "as_of,player_id,prior_offense,prior_defense,deviation_offense,deviation_defense,"
        "rating_offense,rating_defense,rating_total,window_possessions,box_history,"
        "snapshot_id,spm_origin,artifact_version,cold_offense,cold_defense\n"
        "2026-11-15,101,1.0,0.5,0.2,0.1,1.2,0.6,1.8,5000,True,abc,orig,v2,-0.3,-0.1\n",
        encoding="utf-8",
    )
    ei = daily.load_ei_provenance(ratings)
    record = daily._ei_record(ei)
    assert record is not None and record["as_of"] == "2026-11-15"
    json.dumps({"ei_ratings": record})  # regression: date objects must not leak here
    assert daily._ei_record(None) is None


def test_output_root_inside_repo_is_refused(tmp_path: Path) -> None:
    repo_root = Path(daily.__file__).resolve().parents[3]
    with pytest.raises(ValueError, match="inside the repository"):
        daily.validate_output_root(repo_root / "out")
    assert daily.validate_output_root(tmp_path / "out") == (tmp_path / "out").resolve()


def test_parse_now_requires_a_timezone() -> None:
    with pytest.raises(ValueError, match="timezone"):
        daily._parse_now("2026-11-28T21:32:00")
    assert daily._parse_now("2026-11-28T21:32:00Z") == datetime(2026, 11, 28, 21, 32, tzinfo=UTC)


def test_season_rollover_and_verify_reporting(tmp_path: Path) -> None:
    assert daily.season_start_year(date(2026, 10, 20)) == 2026
    assert daily.season_start_year(date(2027, 2, 1)) == 2026
    sealed_dir = tmp_path / DAY.isoformat() / "0022600299"
    sealed_dir.mkdir(parents=True)
    (sealed_dir / "forecast.json").write_text("{}\n", encoding="utf-8")
    summary = daily.verify_sealed_day(tmp_path, DAY)
    assert summary["sealed"] == 1 and summary["verified"] == 0
    assert summary["results"][0]["ok"] is False
    # box_at at the origin sees only the earlier synthetic capture.
    assert box_at(_captures(), ORIGIN).source_sha256 == ("c" * 64,)
