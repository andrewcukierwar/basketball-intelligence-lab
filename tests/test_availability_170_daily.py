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


def _sdv_store(tmp_path: Path, runs: list[tuple[str, str, bool, bytes]]) -> Path:
    """Synthetic capture store: (run_stamp, observed_utc, ok, object_bytes) per run."""
    import json as _json

    store = tmp_path / "store"
    for stamp, observed, ok, payload in runs:
        digest = sha256(payload).hexdigest()
        relpath = f"objects/{digest[:2]}/{digest}.parquet"
        obj = store / relpath
        obj.parent.mkdir(parents=True, exist_ok=True)
        obj.write_bytes(payload)
        run_dir = store / "captures" / "postgame_github" / stamp
        run_dir.mkdir(parents=True, exist_ok=True)
        (run_dir / "manifest.json").write_text(
            _json.dumps(
                {
                    "entries": [
                        {
                            "key": "sdv_nba_rosters",
                            "ok": ok,
                            "url": "https://example.invalid/rosters_2027.parquet",
                            "observed_utc": observed,
                            "object_relpath": relpath,
                            "sha256": digest,
                        }
                    ]
                }
            ),
            encoding="utf-8",
        )
    return store


def test_sdv_roster_selection_is_strictly_pre_origin(tmp_path: Path) -> None:
    import json as _json

    store = _sdv_store(
        tmp_path,
        [
            ("20261213T083005Z", "2026-12-13T08:30:00Z", True, b"roster-dec13"),
            ("20261214T083005Z", "2026-12-14T08:30:00Z", True, b"roster-dec14"),
            # Captured after the cutoff (a replay must never see it) and a failed run.
            ("20261215T083005Z", "2026-12-15T08:30:00Z", True, b"roster-dec15"),
            ("20261214T210000Z", "2026-12-14T21:00:00Z", False, b"roster-failed"),
        ],
    )
    cutoff = datetime(2026, 12, 14, 23, 30, tzinfo=UTC)
    selection = daily.select_sdv_roster(store, before=cutoff, season_end_year=2027)
    assert selection is not None
    assert selection.observed_at == datetime(2026, 12, 14, 8, 30, tzinfo=UTC)
    assert selection.object_path.read_bytes() == b"roster-dec14"
    # observed == cutoff is not strictly earlier.
    assert (
        daily.select_sdv_roster(
            store, before=datetime(2026, 12, 14, 8, 30, tzinfo=UTC), season_end_year=2027
        )
        is not None
    )  # falls back to the Dec-13 capture
    picked = daily.select_sdv_roster(
        store, before=datetime(2026, 12, 14, 8, 30, tzinfo=UTC), season_end_year=2027
    )
    assert picked is not None and picked.object_path.read_bytes() == b"roster-dec13"
    # Wrong season never qualifies; absent store is a clean None.
    assert daily.select_sdv_roster(store, before=cutoff, season_end_year=2026) is None
    assert daily.select_sdv_roster(tmp_path / "absent", before=cutoff, season_end_year=2027) is None
    # Corrupting the selected object fails closed.
    manifest = store / "captures/postgame_github/20261214T083005Z/manifest.json"
    entry = _json.loads(manifest.read_text(encoding="utf-8"))["entries"][0]
    (store / entry["object_relpath"]).write_bytes(b"tampered")
    with pytest.raises(ValueError, match="corrupt SDV roster object"):
        daily.select_sdv_roster(store, before=cutoff, season_end_year=2027)


def test_sdv_roster_snapshot_builds_from_parquet(tmp_path: Path) -> None:
    duckdb = pytest.importorskip("duckdb")
    parquet = tmp_path / "rosters.parquet"
    rows = [(i, 111, f"Player{i} Home") for i in range(1, 14)] + [
        (100 + i, 222, f"Player{i} Away") for i in range(1, 14)
    ]
    conn = duckdb.connect()
    conn.execute("CREATE TABLE r (player_id BIGINT, team_id BIGINT, player VARCHAR)")
    conn.executemany("INSERT INTO r VALUES (?, ?, ?)", rows)
    conn.execute(f"COPY r TO '{parquet}' (FORMAT PARQUET)")
    conn.close()
    from bil.data.pragmatic_roster import build_snapshot_from_sdv_parquet

    observed = datetime(2026, 12, 14, 8, 30, tzinfo=UTC)
    built = build_snapshot_from_sdv_parquet(parquet, observed_at=observed, effective_at=observed)
    assert len(built.snapshot.members) == 26
    assert built.snapshot.complete_teams == frozenset({"111", "222"})
    assert built.snapshot.available_at == observed


def _live_feed_tree(
    root: Path, feed_date: str, *, status: str = "exact", pin_ok: bool = True
) -> Path:
    import json as _json

    dated = root / feed_date
    crosswalk = dated / "crosswalk"
    crosswalk.mkdir(parents=True, exist_ok=True)
    payload = f"player-logs-{feed_date}".encode()
    (crosswalk / "player_game_logs.parquet").write_bytes(payload)
    digest = sha256(payload).hexdigest() if pin_ok else "0" * 64
    (dated / "receipt.json").write_text(
        _json.dumps(
            {
                "outputs": {"crosswalk/player_game_logs.parquet": {"sha256": digest}},
                "crosswalk_assert": {"player_status_counts": {status: 3}},
            }
        ),
        encoding="utf-8",
    )
    (crosswalk / "crosswalk_manifest.json").write_text(
        _json.dumps({"clocks": {"available_at_utc": f"{feed_date}T08:30:11Z"}}),
        encoding="utf-8",
    )
    return dated


def test_live_feed_selection_and_fail_closed_validation(tmp_path: Path) -> None:
    root = tmp_path / "live-feed-v1"
    _live_feed_tree(root, "2026-12-13")
    _live_feed_tree(root, "2026-12-14")
    _live_feed_tree(root, "2026-12-20")  # future-dated: never eligible for Dec 14
    selection = daily.select_live_feed(root, day=date(2026, 12, 14))
    assert selection is not None
    assert selection.feed_date == date(2026, 12, 14)
    assert selection.available_at == datetime(2026, 12, 14, 8, 30, 11, tzinfo=UTC)
    assert daily.select_live_feed(root, day=date(2026, 12, 1)) is None
    with pytest.raises(FileNotFoundError, match="live-feed root not found"):
        daily.select_live_feed(tmp_path / "absent", day=date(2026, 12, 14))
    bad_pin = tmp_path / "feed-bad-pin"
    _live_feed_tree(bad_pin, "2026-12-14", pin_ok=False)
    with pytest.raises(ValueError, match="SHA-256 pin mismatch"):
        daily.select_live_feed(bad_pin, day=date(2026, 12, 14))
    bad_status = tmp_path / "feed-bad-status"
    _live_feed_tree(bad_status, "2026-12-14", status="fuzzy")
    with pytest.raises(ValueError, match="not all-exact"):
        daily.select_live_feed(bad_status, day=date(2026, 12, 14))


def test_games_are_decided_earliest_origin_first(tmp_path: Path) -> None:
    later = _game(game_id="0022600300", scheduled_tip=TIP + timedelta(minutes=2))
    result = daily.process_games(
        [later, _game()],
        [],
        _snapshot(),
        [],
        _captures(),
        day=DAY,
        output_root=tmp_path,
        clock=lambda: ORIGIN + timedelta(minutes=3),
        timestamp_receipts=False,
    )
    assert list(result["decisions"]) == ["0022600299", "0022600300"]
    assert result["counts"] == {"sealed": 2}


def test_empty_captures_never_seal_a_degraded_forecast(tmp_path: Path) -> None:
    result = daily.process_games(
        [_game()],
        [],
        _snapshot(),
        [],
        [],
        day=DAY,
        output_root=tmp_path,
        clock=lambda: IN_WINDOW,
        timestamp_receipts=False,
    )
    record = result["decisions"]["0022600299"]
    assert record["status"] == "error" and "no box captures" in record["detail"]
    assert not (tmp_path / DAY.isoformat() / "0022600299").exists()


def test_slow_tsa_cannot_consume_the_freeze_window_B1(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """B1 regression: receipt retries run only after sealing, under a time budget."""
    now = [ORIGIN + timedelta(minutes=2)]
    attempts: list[str] = []

    def slow_fail(_directory: Any, *_a: Any, **_k: Any) -> Any:
        attempts.append("attempt")
        now[0] = now[0] + timedelta(seconds=70)  # modeled 3x20s timeouts + openssl
        raise ReceiptError("synthetic TSA outage")

    monkeypatch.setattr(rfc3161_receipts, "timestamp_with_fallback", slow_fail)
    games = [_game()]
    for k in range(1, 6):  # five receipt-less already-sealed games, earlier origins
        gid = f"002260028{k}"
        sealed_dir = tmp_path / DAY.isoformat() / gid
        sealed_dir.mkdir(parents=True)
        (sealed_dir / "forecast.json").write_text("{}\n", encoding="utf-8")
        games.append(_game(game_id=gid, scheduled_tip=TIP - timedelta(minutes=30 * k)))
    result = daily.process_games(
        games,
        [],
        _snapshot(),
        [],
        _captures(),
        day=DAY,
        output_root=tmp_path,
        clock=lambda: now[0],
        timestamp_receipts=True,
        timestamp_budget_seconds=120.0,
    )
    due = result["decisions"]["0022600299"]
    assert due["status"] == "sealed"  # sealed before any TSA attempt consumed time
    assert (tmp_path / DAY.isoformat() / "0022600299" / "forecast.json").exists()
    assert due["tsa_status"] == "budget_exhausted"
    assert len(attempts) == 2  # budget stopped the pass: starts at 0s/70s, third at 140s
    assert result["counts"]["sealed"] == 1


def test_feed_captures_after_origin_never_seal_degraded_B2(tmp_path: Path) -> None:
    """B2 regression: current-season captures stamped after origin -> error, no seal."""
    previous = BoxGameCapture(
        2025,
        "0022500030",
        ORIGIN - timedelta(hours=12),
        "c" * 64,
        (_line("0022500030", 1, "h", 30), _line("0022500030", 3, "a", 25)),
    )
    future_current = BoxGameCapture(
        2026,
        "0022600290",
        ORIGIN + timedelta(hours=2),
        "d" * 64,
        (_line("0022600290", 1, "h", 30), _line("0022600290", 3, "a", 25)),
    )
    result = daily.process_games(
        [_game()],
        [],
        _snapshot(),
        [],
        [previous, future_current],
        day=DAY,
        output_root=tmp_path,
        clock=lambda: IN_WINDOW,
        timestamp_receipts=False,
    )
    record = result["decisions"]["0022600299"]
    assert record["status"] == "error"
    assert "none is visible at the origin" in record["detail"]
    assert not (tmp_path / DAY.isoformat() / "0022600299").exists()


def test_live_feed_walks_back_past_newer_clock(tmp_path: Path) -> None:
    root = tmp_path / "live-feed-v1"
    _live_feed_tree(root, "2026-12-13")
    _live_feed_tree(root, "2026-12-14")
    picked = daily.select_live_feed(
        root,
        day=date(2026, 12, 14),
        earliest_origin=datetime(2026, 12, 13, 12, 0, tzinfo=UTC),
    )
    assert picked is not None and picked.feed_date == date(2026, 12, 13)
    assert (
        daily.select_live_feed(
            root,
            day=date(2026, 12, 14),
            earliest_origin=datetime(2026, 12, 12, 12, 0, tzinfo=UTC),
        )
        is None
    )


def test_empty_target_dir_is_error_not_already_sealed(tmp_path: Path) -> None:
    (tmp_path / DAY.isoformat() / "0022600299").mkdir(parents=True)
    result = _process(tmp_path, now=IN_WINDOW)
    record = result["decisions"]["0022600299"]
    assert record["status"] == "error"
    assert "without forecast.json" in record["detail"]


def test_deadline_expiring_during_build_is_missed_origin(tmp_path: Path) -> None:
    ticks = iter([ORIGIN + timedelta(minutes=1)] * 2 + [ORIGIN + timedelta(minutes=6)])
    result = daily.process_games(
        [_game()],
        [],
        _snapshot(),
        [],
        _captures(),
        day=DAY,
        output_root=tmp_path,
        clock=lambda: next(ticks, ORIGIN + timedelta(minutes=6)),
        timestamp_receipts=False,
    )
    record = result["decisions"]["0022600299"]
    assert record["status"] == "missed_origin"
    assert not (tmp_path / DAY.isoformat() / "0022600299").exists()


def test_funnel_provenance_survives_idle_runs(tmp_path: Path) -> None:
    record = {"game_id": "g1", "status": "sealed"}
    daily._merge_funnel(
        tmp_path,
        DAY,
        run_record={"started_at": "t0"},
        decisions={"g1": record},
        provenance={"box": {"source": "live-feed"}, "roster_source_used": "sdv-postgame-github"},
    )
    funnel = daily._merge_funnel(
        tmp_path,
        DAY,
        run_record={"started_at": "t1"},
        decisions={"g1": record},
        provenance={"box": {"source": "not-loaded"}, "roster_source_used": None},
    )
    assert funnel["provenance"]["box"]["source"] == "live-feed"
    assert funnel["provenance"]["roster_source_used"] == "sdv-postgame-github"
    assert funnel["run_count"] == 2


def test_verify_enforces_signed_time_window(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import json as _json

    sealed_dir = tmp_path / DAY.isoformat() / "0022600299"
    sealed_dir.mkdir(parents=True)
    frozen = ORIGIN + timedelta(minutes=2)
    (sealed_dir / "forecast.json").write_text(
        _json.dumps(
            {
                "origin": ORIGIN.isoformat(),
                "generated_at": frozen.isoformat(),
                "frozen_at": frozen.isoformat(),
            }
        ),
        encoding="utf-8",
    )
    (sealed_dir / "forecast.tsr").write_bytes(b"synthetic")

    def fake_ok(*_a: Any, **_k: Any) -> Any:
        return frozen + timedelta(minutes=1), "freetsa"

    monkeypatch.setattr(daily.rfc3161_receipts, "verify_sealed_receipt", fake_ok)
    ok = daily.verify_sealed_day(tmp_path, DAY)
    assert ok["verified"] == 1 and ok["results"][0]["window_ok"] is True

    def fake_late(*_a: Any, **_k: Any) -> Any:
        return frozen + timedelta(hours=48), "freetsa"

    monkeypatch.setattr(daily.rfc3161_receipts, "verify_sealed_receipt", fake_late)
    late = daily.verify_sealed_day(tmp_path, DAY)
    result = late["results"][0]
    assert late["verified"] == 0 and result["chain_ok"] is True and result["window_ok"] is False


def test_run_daily_skips_box_load_when_nothing_due(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    future = _game(scheduled_tip=TIP + timedelta(days=1))
    monkeypatch.setattr(daily, "load_availability_day_games", lambda *_a, **_k: ([future], []))
    monkeypatch.setattr(daily, "_load_bill_mill_day_snapshot", lambda *_a, **_k: None)
    monkeypatch.setattr(daily, "load_sdv_roster_snapshot", lambda *_a, **_k: None)
    monkeypatch.setattr(daily, "load_local_capture_movements", lambda *_a, **_k: ([], []))

    def boom(*_a: Any, **_k: Any) -> Any:
        raise AssertionError("box captures must not load when nothing is due")

    monkeypatch.setattr(daily, "_resolve_box_captures", boom)
    summary = daily.run_daily(
        availability_root=tmp_path / "avail",
        store=tmp_path / "store",
        output_root=tmp_path / "out",
        now=IN_WINDOW - timedelta(minutes=10),
        ei_ratings=None,
        bill_mill_dir=tmp_path / "bill-mill",
        box_prev_dir=tmp_path / "prev",
        box_dir=tmp_path / "curr",
        timestamp_receipts=False,
    )
    assert summary["counts"] == {"pending_future_origin": 1}
