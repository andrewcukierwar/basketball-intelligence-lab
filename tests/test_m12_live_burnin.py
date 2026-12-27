"""Issue #704 live burn-in checker fixtures (synthetic only; no real data)."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from bil.evaluation import m12_live_burnin as burnin

ET = ZoneInfo("America/New_York")
DAY = date(2026, 12, 15)
TIP1 = datetime(2026, 12, 15, 20, 0, tzinfo=ET)  # CLE home vs SAS away
TIP2 = datetime(2026, 12, 15, 20, 0, tzinfo=ET)  # same tip: BOS home vs MIA away
TIP3 = datetime(2026, 12, 15, 23, 0, tzinfo=ET)  # POR home vs DEN away
NOW = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)
SECRET_SPREAD = 987654.321
SECRET_DETAIL = "SECRET-MARKET-DETAIL-XYZ"


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _store_object(store: Path, payload: bytes) -> str:
    digest = hashlib.sha256(payload).hexdigest()
    dest = store / "objects" / digest[:2] / f"{digest}.json"
    dest.parent.mkdir(parents=True, exist_ok=True)
    if not dest.exists():
        dest.write_bytes(payload)
    return str(dest.relative_to(store))


def _schedule_rows() -> list[dict[str, Any]]:
    return [
        {
            "game_id": "0022600366",
            "game_date": DAY,
            "start_time": TIP1,
            "home_team_id": "1610612739",  # CLE
            "away_team_id": "1610612759",  # SAS
        },
        {
            "game_id": "0022600367",
            "game_date": DAY,
            "start_time": TIP2,
            "home_team_id": "1610612738",  # BOS
            "away_team_id": "1610612748",  # MIA
        },
        {
            "game_id": "0022600368",
            "game_date": DAY,
            "start_time": TIP3,
            "home_team_id": "1610612757",  # POR
            "away_team_id": "1610612743",  # DEN
        },
        {  # non-regular must be excluded
            "game_id": "0042600001",
            "game_date": DAY,
            "start_time": TIP1,
            "home_team_id": "1610612739",
            "away_team_id": "1610612759",
        },
    ]


def _scoreboard_payload() -> bytes:
    payload = {
        "events": [
            {
                "id": "E1",
                "date": TIP1.astimezone(UTC).isoformat().replace("+00:00", "Z"),
                "competitions": [
                    {
                        "competitors": [
                            {"homeAway": "home", "team": {"id": "5", "abbreviation": "CLE"}},
                            {"homeAway": "away", "team": {"id": "24", "abbreviation": "SA"}},
                        ]
                    }
                ],
            },
            {
                "id": "E2",
                "date": TIP2.astimezone(UTC).isoformat().replace("+00:00", "Z"),
                "competitions": [
                    {
                        "competitors": [
                            {"homeAway": "home", "team": {"id": "2", "abbreviation": "BOS"}},
                            {"homeAway": "away", "team": {"id": "14", "abbreviation": "MIA"}},
                        ]
                    }
                ],
            },
            {
                "id": "E3",
                "date": TIP3.astimezone(UTC).isoformat().replace("+00:00", "Z"),
                "competitions": [
                    {
                        "competitors": [
                            {"homeAway": "home", "team": {"id": "22", "abbreviation": "POR"}},
                            {"homeAway": "away", "team": {"id": "7", "abbreviation": "DEN"}},
                        ]
                    }
                ],
            },
        ]
    }
    return (json.dumps(payload) + "\n").encode()


def _write_lineup_manifest(
    store: Path,
    stamp: str,
    captured: datetime,
    observed: dict[str, datetime],
    *,
    with_scoreboard: bool = True,
) -> None:
    entries: list[dict[str, Any]] = []
    if with_scoreboard:
        entries.append(
            {
                "key": "espn_scoreboard",
                "ok": True,
                "object_relpath": _store_object(store, _scoreboard_payload()),
                "observed_utc": captured.isoformat().replace("+00:00", "Z"),
            }
        )
    manifest = {
        "version": "local-capture-adr-0051-v1",
        "job": "pregame-lineups",
        "captured_utc": captured.isoformat().replace("+00:00", "Z"),
        "window_minutes": 90,
        "wanted_events": sorted(observed),
        "lineup_rows": 0,
        "lineup_rows_object": None,
        "lineup_observed_utc_by_event": {
            event: when.isoformat().replace("+00:00", "Z") for event, when in observed.items()
        },
        "starter_rows": 0,
        "entries": entries,
        "failures": [],
        "market_eval": None,
    }
    path = store / "captures" / "pregame-lineups" / stamp / "manifest.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(manifest) + "\n", encoding="utf-8")


def _write_market_capture(
    store: Path, stamp: str, captured: datetime, rows: list[dict[str, Any]]
) -> None:
    rows_bytes = (json.dumps(rows, indent=2, sort_keys=True) + "\n").encode()
    manifest = {
        "version": "market-eval-adr-0051-v1",
        "use": "evaluation_only_never_training",
        "captured_at": captured.isoformat().replace("+00:00", "Z"),
        "payload_sha256": hashlib.sha256(_scoreboard_payload()).hexdigest(),
        "payload_object": _store_object(store, _scoreboard_payload()),
        "rows_sha256": hashlib.sha256(rows_bytes).hexdigest(),
        "rows_object": _store_object(store, rows_bytes),
        "accepted": len(rows),
        "rejected": [],
    }
    path = store / "captures" / stamp / "manifest.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(manifest) + "\n", encoding="utf-8")


def _market_row(
    event: str, tip: datetime, captured: datetime, home: str, away: str
) -> dict[str, Any]:
    return {
        "espn_event_id": event,
        "espn_home_team_id": home,
        "espn_away_team_id": away,
        "provider": "FixtureBook",
        "details": SECRET_DETAIL,
        "spread": SECRET_SPREAD,
        "home_spread": -SECRET_SPREAD,
        "spread_basis": "details",
        "over_under": 222.5,
        "moneyline_home": -10000,
        "moneyline_away": 9999,
        "scheduled_tip_at": tip.astimezone(UTC).isoformat().replace("+00:00", "Z"),
        "captured_at": captured.isoformat().replace("+00:00", "Z"),
    }


def _fixture_stores(tmp_path: Path) -> tuple[Path, Path, Path]:
    capture_store = tmp_path / "captures"
    eval_store = tmp_path / "market-eval-store"
    sealer_root = tmp_path / "sealed-live"
    # Lineup: E1 twice before tip, E2 once before tip, E3 only after its tip.
    _write_lineup_manifest(
        capture_store,
        "20261215T180000Z",
        TIP1 - timedelta(hours=2),
        {"E1": TIP1 - timedelta(hours=2), "E2": TIP2 - timedelta(hours=2)},
    )
    _write_lineup_manifest(
        capture_store,
        "20261215T190000Z",
        TIP1 - timedelta(minutes=30),
        {"E1": TIP1 - timedelta(minutes=30), "E3": TIP3 + timedelta(minutes=5)},
        with_scoreboard=False,
    )
    # Market: E1 twice pre-tip, E2 once pre-tip, E3 post-tip row (must not count).
    _write_market_capture(
        eval_store,
        "20261215T170000Z",
        TIP1 - timedelta(hours=3),
        [_market_row("E1", TIP1, TIP1 - timedelta(hours=3), "5", "24")],
    )
    _write_market_capture(
        eval_store,
        "20261215T185959Z",
        TIP1 - timedelta(minutes=31),
        [
            _market_row("E1", TIP1, TIP1 - timedelta(minutes=31), "5", "24"),
            _market_row("E2", TIP2, TIP1 - timedelta(minutes=31), "2", "14"),
            _market_row("E3", TIP3, TIP3 + timedelta(minutes=5), "22", "7"),
        ],
    )
    # Sealer funnel + payload for g1 only.
    day_dir = sealer_root / DAY.isoformat()
    (day_dir / "0022600366").mkdir(parents=True)
    genuine_payload = {
        "game_id": "0022600366",
        "origin": (TIP1 - timedelta(minutes=30)).isoformat(),
        "generated_at": (TIP1 - timedelta(minutes=29)).isoformat(),
        "frozen_at": (TIP1 - timedelta(minutes=28)).isoformat(),
    }
    (day_dir / "0022600366" / "forecast.json").write_text(
        json.dumps(genuine_payload) + "\n", encoding="utf-8"
    )
    funnel = {
        "date": DAY.isoformat(),
        "games": {
            "0022600366": {"status": "sealed"},
            "0022600367": {"status": "missed_origin"},
            "0022600368": {"status": "pending_future_origin"},
        },
    }
    (day_dir / "funnel.json").write_text(json.dumps(funnel) + "\n", encoding="utf-8")
    return capture_store, eval_store, sealer_root


def _stub_verify(ok_g1: bool = True, *, chain_ok: Any = True, window_ok: Any = True):
    def verify(root: Path, day: date) -> dict[str, Any]:
        return {
            "date": day.isoformat(),
            "sealed": 1,
            "verified": 1 if ok_g1 else 0,
            "results": [
                {
                    "game_id": "0022600366",
                    "ok": ok_g1,
                    "chain_ok": chain_ok,
                    "window_ok": window_ok,
                    "tsa_id": "fixture-tsa",
                    "signed_at": (TIP1 - timedelta(minutes=25)).isoformat(),
                    "reason": None if ok_g1 else "window violation",
                }
            ],
        }

    return verify


def _lean_payload() -> dict[str, Any]:
    return {
        "version": "m12-lean-qualification-v1",
        "issue": 679,
        "budgets": {"measured_peak_rss_mib": 3000.0, "measured_wall_seconds": 42.0},
        "dates": {
            DAY.isoformat(): {
                "date": DAY.isoformat(),
                "wall_seconds": 3.5,
                "arms": {
                    "ei_daily": {
                        "status": "conditionally_ready",
                        "conditions": ["producer_working_tree_not_clean"],
                        "blocker": None,
                        "wall_seconds": 0.5,
                        "process_peak_rss_mib_at_attempt": 500.0,
                    },
                    "darko_dpm": {
                        "status": "qualified",
                        "conditions": [],
                        "blocker": None,
                        "wall_seconds": 1.0,
                        "process_peak_rss_mib_at_attempt": 900.0,
                    },
                    "epm_v2": {
                        "status": "qualified",
                        "conditions": [],
                        "blocker": None,
                        "wall_seconds": 2.0,
                        "process_peak_rss_mib_at_attempt": 3000.0,
                    },
                },
            }
        },
    }


def _build(tmp_path: Path, **overrides: Any) -> dict[str, Any]:
    capture_store, eval_store, sealer_root = _fixture_stores(tmp_path)
    kwargs: dict[str, Any] = {
        "day": DAY,
        "schedule_rows": _schedule_rows(),
        "schedule_label": "fixture",
        "sealer_root": sealer_root,
        "capture_store": capture_store,
        "eval_store": eval_store,
        "lean_root": tmp_path / "lean-daily-empty",
        "verify_fn": _stub_verify(),
        "lean_payload": _lean_payload(),
        "lean_path_label": "fixture-evidence.json",
        "now": NOW,
    }
    kwargs.update(overrides)
    return burnin.build_day_report(**kwargs)


def test_day_report_statuses_receipts_and_gate_math(tmp_path: Path) -> None:
    report = _build(tmp_path)
    assert report["counts"]["scheduled"] == 3  # 004 row excluded
    by_id = {g["game_id"]: g for g in report["games"]}
    assert by_id["0022600366"]["sealer_status"] == "sealed_on_time"
    assert by_id["0022600366"]["sealed_on_time_with_verified_receipt"] is True
    assert by_id["0022600366"]["receipt"]["status"] == "verified"
    assert by_id["0022600367"]["sealer_status"] == "missed_origin"
    assert by_id["0022600367"]["sealed_on_time_with_verified_receipt"] is False
    assert by_id["0022600368"]["sealer_status"] == "pending"
    assert report["counts"]["sealed_on_time_with_verified_receipt"] == 1
    assert report["counts"]["lineup_present"] == 2
    assert report["counts"]["market_present"] == 2
    # Same-tip collision resolved by scoreboard teams for E1/E2.
    assert by_id["0022600366"]["lineup"]["count"] == 2
    assert by_id["0022600366"]["lineup"]["join_status"] == "tip+teams"
    assert by_id["0022600367"]["lineup"]["present"] is True
    assert by_id["0022600367"]["lineup"]["count"] == 1
    assert by_id["0022600366"]["market"]["count"] == 2
    assert by_id["0022600367"]["market"]["count"] == 1
    # Post-tip-only captures never count for g3.
    assert by_id["0022600368"]["lineup"]["present"] is False
    assert by_id["0022600368"]["market"]["present"] is False
    # Lean block + EPM headroom vs 4 GiB guard.
    assert report["lean"]["arms"]["epm_v2"]["status"] == "qualified"
    assert report["lean"]["arms"]["ei_daily"]["conditions"] == ["producer_working_tree_not_clean"]
    assert report["lean"]["epm_v2"]["headroom_mib"] == 1096.0


def test_market_values_never_emitted(tmp_path: Path) -> None:
    report = _build(tmp_path)
    text = json.dumps(report)
    assert SECRET_DETAIL not in text
    assert str(SECRET_SPREAD) not in text
    assert "222.5" not in text
    assert "-10000" not in text
    forbidden = {
        "spread",
        "home_spread",
        "over_under",
        "moneyline_home",
        "moneyline_away",
        "details",
        "provider",
        "spread_basis",
    }

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            assert not (set(node) & forbidden)
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(report)


def test_chain_ok_window_failed_is_not_sealed_verified(tmp_path: Path) -> None:
    report = _build(tmp_path, verify_fn=_stub_verify(ok_g1=False, chain_ok=True, window_ok=False))
    game = report["games"][0]
    assert game["receipt"]["status"] == "chain_verified_window_failed"
    assert game["sealed_on_time_with_verified_receipt"] is False
    assert report["counts"]["sealed_on_time_with_verified_receipt"] == 0


def test_absent_funnel_and_no_lean_evidence_are_recorded(tmp_path: Path) -> None:
    capture_store, eval_store, sealer_root = _fixture_stores(tmp_path)
    report = burnin.build_day_report(
        day=DAY,
        schedule_rows=_schedule_rows(),
        sealer_root=tmp_path / "sealer-absent",
        capture_store=capture_store,
        eval_store=eval_store,
        lean_root=tmp_path / "lean-absent",
        verify_fn=lambda root, day: {"results": []},
        now=NOW,
    )
    assert report["funnel_present"] is False
    assert {g["sealer_status"] for g in report["games"]} == {"absent"}
    assert report["lean"]["status"] == "no_evidence_for_date"
    assert report["lean"]["epm_v2"]["headroom_mib"] is None
    assert sealer_root.is_dir()  # fixture sanity only


def test_ambiguous_tip_collision_without_teams_counts_nowhere(tmp_path: Path) -> None:
    games = burnin.scheduled_games_for_day(_schedule_rows(), DAY)
    event_info = {
        "EX": {
            "tip": TIP1.astimezone(UTC),
            "home_abbr": None,
            "away_abbr": None,
        }
    }
    mapping = burnin.map_events_to_games(event_info, games)
    assert mapping["EX"] == {"game_id": None, "method": "ambiguous"}


def test_exclusive_create_refuses_overwrite_and_inside_repo(tmp_path: Path) -> None:
    report = _build(tmp_path)
    out_root = tmp_path / "out"
    written = burnin.write_day_report(out_root, report)
    assert written.is_file()
    with pytest.raises(ValueError, match="overwrite"):
        burnin.write_day_report(out_root, report)
    repo_root = Path(__file__).resolve().parents[1]
    with pytest.raises(ValueError, match="outside the repository"):
        burnin.write_day_report(repo_root / "burnin-out-must-not-exist", report)
    assert not (repo_root / "burnin-out-must-not-exist").exists()


def _minimal_day_report(
    day: date, outcomes: list[bool], *, lineup: int = 0, epm_peak: float | None = None
) -> dict[str, Any]:
    games = []
    for index, sealed in enumerate(outcomes):
        games.append(
            {
                "game_id": f"0022600{index:03d}",
                "scheduled_tip_utc": datetime(2026, 12, 16, 20, 0, tzinfo=ET)
                .astimezone(UTC)
                .isoformat(),
                "home_team_id": "1610612739",
                "away_team_id": "1610612759",
                "sealer_status": "sealed_on_time" if sealed else "missed_origin",
                "receipt": {
                    "ok": sealed,
                    "binding": {"status": "bound" if sealed else "absent", "ok": sealed},
                },
                "sealed_on_time_with_verified_receipt": sealed,
                "lineup": {"present": index < lineup},
                "market": {"present": False},
            }
        )
    arms: dict[str, Any] = {}
    for arm in burnin.LEAN_ARMS:
        arms[arm] = {
            "status": "qualified" if epm_peak is not None else "absent_from_evidence",
            "conditions": [],
            "blocker": None,
            "wall_seconds": 1.0,
            "process_peak_rss_mib_at_attempt": epm_peak if arm == "epm_v2" else 100.0,
        }
    return {
        "version": burnin.VERSION,
        "issue": burnin.ISSUE,
        "date": day.isoformat(),
        "games": games,
        "counts": burnin._recomputed_counts(games),
        "lean": {
            "status": "recorded" if epm_peak is not None else "no_evidence_for_date",
            "arms": arms,
            "epm_v2": {
                "peak_rss_mib": epm_peak,
                "guard_mib": burnin.EPM_RSS_GUARD_MIB,
                "headroom_mib": (
                    burnin.EPM_RSS_GUARD_MIB - epm_peak if epm_peak is not None else None
                ),
            },
        },
    }


def test_summary_gate_boundary_and_aggregation(tmp_path: Path) -> None:
    day1 = date(2026, 12, 16)
    day2 = date(2026, 12, 17)
    reports = [
        _minimal_day_report(day1, [True] * 19 + [False], lineup=10, epm_peak=2000.0),
        _minimal_day_report(day2, [True] * 20, lineup=20, epm_peak=3500.0),
    ]
    summary = burnin.summarize_reports(reports, start=day1, end=day2)
    assert summary["scheduled"] == 40
    assert summary["sealed_on_time_with_verified_receipt"] == 39
    assert summary["sealed_fraction"] == pytest.approx(0.975)
    assert summary["gate"]["pass"] is True
    assert summary["lineup_fraction"] == pytest.approx(30 / 40)
    assert summary["epm_v2"]["max_peak_rss_mib"] == 3500.0
    assert summary["epm_v2"]["headroom_mib"] == 596.0
    assert summary["lean_verdict_counts"]["epm_v2"] == {"qualified": 2}
    assert "| 2026-12-16 |" in summary["markdown"]
    assert "PASS" in summary["markdown"]
    # Exactly 95% passes; below fails.
    exact = burnin.summarize_reports(
        [_minimal_day_report(day1, [True] * 19 + [False])], start=day1, end=day1
    )
    assert exact["gate"]["pass"] is True
    below = burnin.summarize_reports(
        [_minimal_day_report(day1, [True] * 18 + [False] * 2)], start=day1, end=day1
    )
    assert below["gate"]["pass"] is False
    empty = burnin.summarize_reports([_minimal_day_report(day1, [])], start=day1, end=day1)
    assert empty["gate"]["pass"] is False
    assert empty["sealed_fraction"] is None


def _write_schedule_parquet(path: Path, day: date, game_ids: list[str]) -> Path:
    duckdb = pytest.importorskip("duckdb")
    path.parent.mkdir(parents=True, exist_ok=True)
    with duckdb.connect() as connection:
        connection.execute(
            "CREATE TABLE sched (game_id VARCHAR, game_date DATE, start_time TIMESTAMPTZ, "
            "home_team_id VARCHAR, away_team_id VARCHAR, neutral_site BOOLEAN)"
        )
        for gid in game_ids:
            connection.execute(
                "INSERT INTO sched VALUES (?, ?, ?, '1610612739', '1610612759', false)",
                [gid, day, datetime(2026, 12, 16, 20, 0, tzinfo=ET)],
            )
        connection.execute("COPY sched TO ? (FORMAT PARQUET)", [str(path)])
    return path


def _stub_fresh_ok(monkeypatch: pytest.MonkeyPatch, ok_ids: set[str]) -> None:
    monkeypatch.setattr(
        burnin,
        "_fresh_receipt_ok",
        lambda root, day, *args, **kwargs: {gid: gid in ok_ids for gid in ok_ids},
    )


def test_summary_cli_exit_codes_and_recompute(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    out_root = tmp_path / "burnin-out"
    day1 = date(2026, 12, 16)
    report = _minimal_day_report(day1, [True] * 19 + [False], epm_peak=1000.0)
    game_ids = [g["game_id"] for g in report["games"]]
    schedule = _write_schedule_parquet(tmp_path / "schedule.parquet", day1, game_ids)
    _stub_fresh_ok(monkeypatch, set(game_ids[:19]))
    assert burnin.write_day_report(out_root, report)  # type: ignore[arg-type]
    args = [
        "summary",
        "--start",
        day1.isoformat(),
        "--end",
        day1.isoformat(),
        "--out-root",
        str(out_root),
        "--schedule",
        str(schedule),
        "--sealer-root",
        str(tmp_path / "sealed"),
    ]
    rc = burnin.main(args)
    assert rc == 0
    summary_path = out_root / "summary" / f"{day1.isoformat()}_{day1.isoformat()}.json"
    assert summary_path.is_file()
    # Exclusive-create: a second identical summary run refuses (exit 2).
    assert burnin.main(args) == 2


def test_summary_cli_gate_failure_exit_3(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    out_root = tmp_path / "burnin-out-fail"
    day1 = date(2026, 12, 16)
    report = _minimal_day_report(day1, [True] * 5 + [False] * 5)
    game_ids = [g["game_id"] for g in report["games"]]
    schedule = _write_schedule_parquet(tmp_path / "schedule.parquet", day1, game_ids)
    _stub_fresh_ok(monkeypatch, set(game_ids[:5]))
    burnin.write_day_report(out_root, report)  # type: ignore[arg-type]
    rc = burnin.main(
        [
            "summary",
            "--start",
            day1.isoformat(),
            "--end",
            day1.isoformat(),
            "--out-root",
            str(out_root),
            "--schedule",
            str(schedule),
            "--sealer-root",
            str(tmp_path / "sealed"),
        ]
    )
    assert rc == 3


# --- Review r1 regressions ------------------------------------------------------


def test_b1_flipped_stored_boolean_never_passes_gate() -> None:
    day1 = date(2026, 12, 16)
    forged = _minimal_day_report(day1, [False])
    forged["games"][0]["sealed_on_time_with_verified_receipt"] = True  # reviewer attack 1
    with pytest.raises(ValueError, match="inconsistent"):
        burnin.summarize_reports([forged], start=day1, end=day1)
    # Even with counts also forged to match, re-derivation from
    # sealer_status + receipt.ok (both false here) fails the gate.
    forged2 = _minimal_day_report(day1, [False])
    forged2["games"][0]["sealed_on_time_with_verified_receipt"] = True
    forged2["counts"]["sealed_on_time_with_verified_receipt"] = 1
    with pytest.raises(ValueError, match="inconsistent"):
        burnin.summarize_reports([forged2], start=day1, end=day1)


def test_b1_duplicate_game_ids_rejected() -> None:
    day1 = date(2026, 12, 16)
    forged = _minimal_day_report(day1, [True] * 19)
    forged["games"] = [forged["games"][0]] * 19  # reviewer attack 3
    with pytest.raises(ValueError, match="duplicate"):
        burnin.summarize_reports([forged], start=day1, end=day1)


def test_b1_inconsistent_counts_rejected(tmp_path: Path) -> None:
    day1 = date(2026, 12, 16)
    forged = _minimal_day_report(day1, [True])
    forged["counts"]["scheduled"] = 999
    path = tmp_path / "day.json"
    path.write_text(json.dumps(forged), encoding="utf-8")
    with pytest.raises(ValueError, match="inconsistent"):
        burnin.load_day_report(path, expected_date=day1)


def test_b1_fresh_receipt_reverification_overrides_stored_ok() -> None:
    day1 = date(2026, 12, 16)
    report = _minimal_day_report(day1, [True])
    # Stored receipt.ok=True, but fresh re-verification says no.
    summary = burnin.summarize_reports(
        [report],
        start=day1,
        end=day1,
        expected_games_by_day={day1.isoformat(): [report["games"][0]["game_id"]]},
        fresh_receipt_ok_by_day={day1.isoformat(): {report["games"][0]["game_id"]: False}},
    )
    assert summary["sealed_on_time_with_verified_receipt"] == 0
    assert summary["gate"]["pass"] is False


def test_b1_summary_cli_rejects_missing_and_extra_games(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    day1 = date(2026, 12, 16)
    all_ids = ["0022600001", "0022600002", "0022600003"]
    schedule = _write_schedule_parquet(tmp_path / "schedule.parquet", day1, all_ids)
    _stub_fresh_ok(monkeypatch, set(all_ids))

    def run_with(report_games: list[dict[str, Any]], label: str) -> int:
        out_root = tmp_path / label
        report = _minimal_day_report(day1, [True] * len(report_games))
        report["games"] = report_games
        report["counts"] = burnin._recomputed_counts(report_games)
        burnin.write_day_report(out_root, report)  # type: ignore[arg-type]
        return burnin.main(
            [
                "summary",
                "--start",
                day1.isoformat(),
                "--end",
                day1.isoformat(),
                "--out-root",
                str(out_root),
                "--schedule",
                str(schedule),
                "--sealer-root",
                str(tmp_path / "sealed"),
            ]
        )

    full = _minimal_day_report(day1, [True] * 3)["games"]
    # Missing: day file lists 1 of 3 scheduled games (reviewer attack 2).
    assert run_with(full[:1], "out-missing") == 2
    # Extra: day file lists a game absent from the schedule.
    extra = full + [{**full[0], "game_id": "0022699999"}]
    assert run_with(extra, "out-extra") == 2


def test_b2_corrupt_schedule_exits_2_for_day_and_summary(tmp_path: Path) -> None:
    bad = tmp_path / "not-a-parquet.parquet"
    bad.write_text("this is not parquet\n", encoding="utf-8")
    day_args = [
        "day",
        "--date",
        DAY.isoformat(),
        "--out-root",
        str(tmp_path / "out-day"),
        "--schedule",
        str(bad),
    ]
    assert burnin.main(day_args) == 2
    summary_args = [
        "summary",
        "--start",
        DAY.isoformat(),
        "--end",
        DAY.isoformat(),
        "--out-root",
        str(tmp_path / "out-summary"),
        "--schedule",
        str(bad),
    ]
    assert burnin.main(summary_args) == 2


def test_b2_unexpected_exception_exits_2(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(path: Path) -> Any:
        raise RuntimeError("duckdb exploded")

    monkeypatch.setattr(burnin, "_load_rows", boom)
    rc = burnin.main(
        [
            "day",
            "--date",
            DAY.isoformat(),
            "--out-root",
            str(tmp_path / "out"),
            "--schedule",
            str(tmp_path / "schedule.parquet"),
        ]
    )
    assert rc == 2


def test_b3_unique_tip_team_mismatch_never_joins() -> None:
    games = burnin.scheduled_games_for_day(_schedule_rows(), DAY)
    # g3 is POR(home)/DEN(away) at TIP3; event claims CLE/SA at same tip.
    event_info = {"EX": {"tip": TIP3.astimezone(UTC), "home_abbr": "CLE", "away_abbr": "SA"}}
    mapping = burnin.map_events_to_games(event_info, games)
    assert mapping["EX"] == {"game_id": None, "method": "team_mismatch"}
    # One known mismatched side also vetoes.
    one_side = {"EX": {"tip": TIP3.astimezone(UTC), "home_abbr": "CLE", "away_abbr": None}}
    assert burnin.map_events_to_games(one_side, games)["EX"]["method"] == "team_mismatch"
    # Matching teams at a unique tip still join.
    ok = {"EX": {"tip": TIP3.astimezone(UTC), "home_abbr": "POR", "away_abbr": "DEN"}}
    assert burnin.map_events_to_games(ok, games)["EX"] == {
        "game_id": "0022600368",
        "method": "tip_unique",
    }


def test_b3_wrong_teams_event_counts_nowhere_in_day_report(tmp_path: Path) -> None:
    capture_store = tmp_path / "captures-wrong"
    eval_store = tmp_path / "eval-wrong"
    payload = {
        "events": [
            {
                "id": "EWRONG",
                "date": TIP3.astimezone(UTC).isoformat().replace("+00:00", "Z"),
                "competitions": [
                    {
                        "competitors": [
                            {"homeAway": "home", "team": {"id": "5", "abbreviation": "CLE"}},
                            {"homeAway": "away", "team": {"id": "24", "abbreviation": "SA"}},
                        ]
                    }
                ],
            }
        ]
    }
    payload_bytes = (json.dumps(payload) + "\n").encode()
    stamp = "20261215T220000Z"
    manifest = {
        "version": "local-capture-adr-0051-v1",
        "job": "pregame-lineups",
        "captured_utc": (TIP3 - timedelta(hours=1)).isoformat().replace("+00:00", "Z"),
        "lineup_observed_utc_by_event": {
            "EWRONG": (TIP3 - timedelta(hours=1)).isoformat().replace("+00:00", "Z")
        },
        "lineup_rows": 0,
        "lineup_rows_object": None,
        "entries": [
            {
                "key": "espn_scoreboard",
                "ok": True,
                "object_relpath": _store_object(capture_store, payload_bytes),
            }
        ],
    }
    mpath = capture_store / "captures" / "pregame-lineups" / stamp / "manifest.json"
    mpath.parent.mkdir(parents=True)
    mpath.write_text(json.dumps(manifest) + "\n", encoding="utf-8")
    _write_market_capture(
        eval_store,
        stamp,
        TIP3 - timedelta(hours=1),
        [_market_row("EWRONG", TIP3, TIP3 - timedelta(hours=1), "5", "24")],
    )
    report = burnin.build_day_report(
        day=DAY,
        schedule_rows=_schedule_rows(),
        sealer_root=tmp_path / "sealed-empty",
        capture_store=capture_store,
        eval_store=eval_store,
        lean_root=tmp_path / "lean-empty",
        verify_fn=lambda root, day: {"results": []},
        now=NOW,
    )
    game3 = {g["game_id"]: g for g in report["games"]}["0022600368"]
    assert game3["lineup"]["present"] is False
    assert game3["market"]["present"] is False
    assert report["captures"]["team_mismatch_event_ids"] == ["EWRONG"]


def test_r2_unmappable_abbreviation_never_joins_unique_tip() -> None:
    games = burnin.scheduled_games_for_day(_schedule_rows(), DAY)
    event_info = {"EX": {"tip": TIP3.astimezone(UTC), "home_abbr": "ZZZ", "away_abbr": "QQQ"}}
    assert burnin.map_events_to_games(event_info, games)["EX"] == {
        "game_id": None,
        "method": "team_mismatch",
    }


def test_b4_eleven_dir_receipt_replay_counts_only_genuine_game(tmp_path: Path) -> None:
    # Review r2 B4: one genuine payload byte-copied into all 11 dirs.
    # The stub verify models #678's directory-keyed verifier, which
    # passes byte-identical copies (chain + self-consistent window);
    # burn-in's payload binding must still credit only the genuine game.
    day = date(2026, 12, 14)
    base_tip = datetime(2026, 12, 14, 19, 0, tzinfo=ET)
    rows: list[dict[str, Any]] = []
    game_ids: list[str] = []
    for index in range(11):
        gid = f"0022600{400 + index:03d}"
        game_ids.append(gid)
        rows.append(
            {
                "game_id": gid,
                "game_date": day,
                "start_time": base_tip + timedelta(minutes=30 * index),
                "home_team_id": "1610612739",
                "away_team_id": "1610612759",
            }
        )
    sealer_root = tmp_path / "sealed-live"
    genuine = {
        "game_id": game_ids[0],
        "origin": (base_tip - timedelta(minutes=30)).isoformat(),
        "generated_at": (base_tip - timedelta(minutes=29)).isoformat(),
        "frozen_at": (base_tip - timedelta(minutes=28)).isoformat(),
    }
    genuine_bytes = (json.dumps(genuine) + "\n").encode()
    funnel_games: dict[str, Any] = {}
    for gid in game_ids:
        game_dir = sealer_root / day.isoformat() / gid
        game_dir.mkdir(parents=True)
        (game_dir / "forecast.json").write_bytes(genuine_bytes)  # replayed copies
        funnel_games[gid] = {"status": "sealed"}
    (sealer_root / day.isoformat() / "funnel.json").write_text(
        json.dumps({"date": day.isoformat(), "games": funnel_games}) + "\n", encoding="utf-8"
    )

    def stub_verify_all_ok(root: Path, verify_day: date) -> dict[str, Any]:
        return {
            "results": [
                {"game_id": gid, "ok": True, "chain_ok": True, "window_ok": True}
                for gid in game_ids
            ]
        }

    report = burnin.build_day_report(
        day=day,
        schedule_rows=rows,
        sealer_root=sealer_root,
        capture_store=tmp_path / "captures-empty",
        eval_store=tmp_path / "eval-empty",
        lean_root=tmp_path / "lean-empty",
        verify_fn=stub_verify_all_ok,
        now=NOW,
    )
    assert report["counts"]["scheduled"] == 11
    assert report["counts"]["sealed_on_time_with_verified_receipt"] == 1
    by_id = {g["game_id"]: g for g in report["games"]}
    assert by_id[game_ids[0]]["receipt"]["binding"]["status"] == "bound"
    assert by_id[game_ids[0]]["sealed_on_time_with_verified_receipt"] is True
    for gid in game_ids[1:]:
        assert by_id[gid]["receipt"]["binding"]["status"] == "receipt_game_mismatch"
        assert by_id[gid]["receipt"]["binding"]["reason"] == "game_id_mismatch"
        assert by_id[gid]["sealed_on_time_with_verified_receipt"] is False
    # Summary fresh path applies the same binding.
    schedule_games = burnin.scheduled_games_for_day(rows, day)
    fresh = burnin._fresh_receipt_ok(
        sealer_root, day, schedule_games=schedule_games, verify_fn=stub_verify_all_ok
    )
    assert fresh == {game_ids[0]: True, **{gid: False for gid in game_ids[1:]}}
    summary = burnin.summarize_reports(
        [report],
        start=day,
        end=day,
        expected_games_by_day={day.isoformat(): game_ids},
        expected_schedule_by_day={day.isoformat(): schedule_games},
        fresh_receipt_ok_by_day={day.isoformat(): fresh},
    )
    assert summary["sealed_on_time_with_verified_receipt"] == 1
    assert summary["gate"]["pass"] is False


def test_b4_origin_mismatch_is_not_countable(tmp_path: Path) -> None:
    sealer_root = tmp_path / "sealed-origin"
    game_dir = sealer_root / DAY.isoformat() / "0022600366"
    game_dir.mkdir(parents=True)
    # Right game_id, but origin is not tip-30m (it is some other game's).
    payload = {
        "game_id": "0022600366",
        "origin": (TIP3 - timedelta(minutes=30)).isoformat(),
        "generated_at": (TIP3 - timedelta(minutes=29)).isoformat(),
        "frozen_at": (TIP3 - timedelta(minutes=28)).isoformat(),
    }
    (game_dir / "forecast.json").write_text(json.dumps(payload) + "\n", encoding="utf-8")
    binding = burnin._payload_binding(sealer_root, DAY, "0022600366", TIP1 - timedelta(minutes=30))
    assert binding["status"] == "receipt_game_mismatch"
    assert binding["reason"] == "origin_mismatch"
    assert binding["ok"] is False


def test_r2_summarize_refuses_partial_maps_and_out_of_range_reports() -> None:
    day1 = date(2026, 12, 16)
    day2 = date(2026, 12, 17)
    reports = [_minimal_day_report(day1, [True]), _minimal_day_report(day2, [True])]
    with pytest.raises(ValueError, match="partial"):
        burnin.summarize_reports(
            reports,
            start=day1,
            end=day2,
            expected_games_by_day={day1.isoformat(): ["0022600000"]},
        )
    with pytest.raises(ValueError, match="partial"):
        burnin.summarize_reports(
            reports,
            start=day1,
            end=day2,
            fresh_receipt_ok_by_day={day1.isoformat(): {"0022600000": True}},
        )
    with pytest.raises(ValueError, match="outside"):
        burnin.summarize_reports(
            [_minimal_day_report(date(2026, 12, 15), [True])], start=day1, end=day1
        )
    with pytest.raises(ValueError, match="cover"):
        burnin.summarize_reports(reports[:1], start=day1, end=day2)


def test_r2_summary_crosscheck_binds_tip_and_teams() -> None:
    day1 = date(2026, 12, 16)
    report = _minimal_day_report(day1, [True])
    schedule_game = {
        **report["games"][0],
        "scheduled_tip_utc": datetime(2026, 12, 16, 21, 0, tzinfo=ET).astimezone(UTC).isoformat(),
    }
    with pytest.raises(ValueError, match="tip differs"):
        burnin.summarize_reports(
            [report],
            start=day1,
            end=day1,
            expected_schedule_by_day={day1.isoformat(): [schedule_game]},
        )
    swapped = {**report["games"][0], "home_team_id": "1610612759", "away_team_id": "1610612739"}
    with pytest.raises(ValueError, match="teams differ"):
        burnin.summarize_reports(
            [report],
            start=day1,
            end=day1,
            expected_schedule_by_day={day1.isoformat(): [swapped]},
        )


def test_team_table_parity_with_crosswalk_source() -> None:
    duckdb = pytest.importorskip("duckdb")
    del duckdb
    from bil.data.espn_box_crosswalk import ESPN_TO_NBA_TRICODE, NBA_TEAM_IDS

    assert burnin.NBA_TEAM_IDS == NBA_TEAM_IDS
    assert burnin.ESPN_TO_NBA_TRICODE == ESPN_TO_NBA_TRICODE


def test_module_source_respects_market_store_lineage_guard() -> None:
    source = Path(burnin.__file__).read_text(encoding="utf-8")
    assert "market" + "_eval" not in source
    assert "market" + "-eval" not in source


def _enroll_script_text() -> str:
    path = Path(__file__).resolve().parents[1] / "scripts" / "m12_enroll_freeze.sh"
    return path.read_text(encoding="utf-8")


def test_enroll_script_epm_recompute_uses_explicit_repo_root() -> None:
    text = _enroll_script_text()
    assert "--repo-root" in text
    # Recompute must receive an explicit repo_root (data-bearing ROOT),
    # never the cwd/worktree default which has no data/ and returns empty.
    assert "recompute_epm_final_digest(Path(sys.argv[1]))" in text
    assert '"$repo_root"' in text
    # Candidate fallback is gated behind the explicit flag, dry-run only.
    assert "--allow-candidate-digest" in text
    assert "allow_candidate_digest" in text
    assert "FAILED_EMPTY" in text  # loud status.txt recording on empty recompute


def test_enroll_script_empty_burnin_range_fatal_non_dry_only() -> None:
    text = _enroll_script_text()
    assert 'burnin_start="2026-12-21"' in text
    assert "FATAL_EMPTY_OR_ABSENT_RANGE" in text
    assert "SKIPPED_EMPTY_RANGE_dry_run_only" in text
    assert "burnin_summary_file" in text  # absent-summary assertion after rc=0


def test_enroll_script_io_boundary_and_repin_location() -> None:
    text = _enroll_script_text()
    # Re-pin lives under the SSD run dir and freeze/verify point there.
    assert 'repin_dir="$run_dir/repin"' in text
    assert text.count("--repin-dir") >= 2
    assert "intended 2026-12-31" in text or "intended_2026-12-31" in text
    assert "nothing" in text.lower() and "ROOT/data" in text
    # The script creates only the SSD run dir (exclusive final mkdir);
    # it never mkdirs under data_root.
    assert 'mkdir "$run_dir"' in text
    assert 'mkdir -p "$run_dir"' not in text
    assert "mkdir" not in "".join(line for line in text.splitlines() if "data_root" in line)


def test_enroll_script_bash_syntax() -> None:
    import shutil
    import subprocess

    bash = shutil.which("bash")
    if bash is None:
        pytest.skip("bash not available")
    path = Path(__file__).resolve().parents[1] / "scripts" / "m12_enroll_freeze.sh"
    result = subprocess.run([bash, "-n", str(path)], capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr


def test_load_day_report_rejects_wrong_version(tmp_path: Path) -> None:
    bad = tmp_path / DAY.isoformat() / "x.json"
    bad.parent.mkdir(parents=True)
    bad.write_text(
        json.dumps({"version": "nope", "issue": 1, "date": DAY.isoformat(), "games": []}),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="version/issue"):
        burnin.load_day_report(bad, expected_date=DAY)
