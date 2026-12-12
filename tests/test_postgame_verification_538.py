"""Issue #538: receipt binding, clock pinning, reconciliation, falsification."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path

import duckdb
import pytest

from bil.data.local_capture import write_immutable_object
from bil.data.postgame_verification import (
    ArchiveMismatchError,
    StaleCrosswalkError,
    build_postgame_labels,
    content_hash,
    label_fingerprints,
    main,
    pin_game_clocks,
    reconcile_games,
    reproduce_archived_crosswalk,
    strict_grading_assessment,
    verify_revision_binding,
)

HOME_NBA, AWAY_NBA = "1610612738", "1610612747"
SCHEDULED = datetime(2026, 11, 6, 0, 0, tzinfo=UTC)  # 19:00 ET on 2026-11-05


def _write_parquet(db: duckdb.DuckDBPyConnection, file: Path, query: str) -> None:
    db.execute(f"copy ({query}) to ? (format parquet)", [str(file)])


def _fixture(tmp_path: Path, name: str, *, corrected: bool = False) -> tuple[Path, Path, Path]:
    """One admitted OT game (G1) plus one ambiguous-identity game (G2)."""
    root = tmp_path / name
    store, crosswalk = root / "store", root / "crosswalk"
    store.mkdir(parents=True)
    crosswalk.mkdir()
    home_minutes = [100.0, 90.0, 75.0] if corrected else [100.0, 100.0, 65.0]

    def pbox_row(game, team, athlete, dnp, reason, starter, minutes, sched):
        reason_sql = reason.replace("'", "''")
        minutes_sql = "null" if minutes is None else str(minutes)
        return (
            f"select {game} as game_id, 2 as season_type, date '2026-11-05' as game_date,"
            f" timestamptz '{sched.isoformat()}' as game_date_time, {team} as team_id,"
            f" {athlete} as athlete_id, {str(dnp).lower()} as did_not_play,"
            f" '{reason_sql}' as reason, {str(starter).lower()} as starter,"
            f" {minutes_sql} as minutes"
        )

    rows = [
        pbox_row(101, 2, 31, False, "", True, home_minutes[0], SCHEDULED),
        pbox_row(101, 2, 32, False, "", True, home_minutes[1], SCHEDULED),
        pbox_row(101, 2, 33, False, "", False, home_minutes[2], SCHEDULED),
        pbox_row(101, 2, 34, True, "COACH'S DECISION", False, None, SCHEDULED),
        pbox_row(101, 13, 41, False, "", True, 132.5, SCHEDULED),
        pbox_row(101, 13, 42, False, "", False, 132.5, SCHEDULED),
        pbox_row(101, 13, 43, True, "ILLNESS", False, None, SCHEDULED),
        pbox_row(101, 13, 44, True, "SUSPENDED BY LEAGUE", False, None, SCHEDULED),
        pbox_row(102, 2, 51, False, "", False, 30.0, SCHEDULED + timedelta(days=1)),
    ]
    tables: dict[str, str] = {
        "player_box": " union all ".join(rows),
        "team_box": (
            "select 101 as game_id, 2 as season_type,"
            f" timestamptz '{SCHEDULED.isoformat()}' as game_date_time"
            " union all select 102, 2,"
            f" timestamptz '{(SCHEDULED + timedelta(days=1)).isoformat()}'"
        ),
        "pbp": (
            "select '0022600001' as game_id, 1.0 as period, 12.0 as msg_type, 2.0 as event_num,"
            f" 0.0 as secs_game, timestamptz '{(SCHEDULED + timedelta(minutes=12)).isoformat()}' as time_actual"
            " union all select '0022600001', 1.0, 10.0, 4.0, 0.0,"
            f" timestamptz '{(SCHEDULED + timedelta(minutes=12, milliseconds=10)).isoformat()}'"
            " union all select '0022600001', 1.0, 2.0, 7.0, 13.0,"
            f" timestamptz '{(SCHEDULED + timedelta(minutes=12, seconds=20)).isoformat()}'"
            " union all select '0022600001', 5.0, 13.0, 899.0, 3180.0,"
            f" timestamptz '{(SCHEDULED + timedelta(hours=2, minutes=45, milliseconds=-10)).isoformat()}'"
            " union all select '0022600001', 5.0, 93.0, 900.0, 3180.0,"
            f" timestamptz '{(SCHEDULED + timedelta(hours=2, minutes=45)).isoformat()}'"
            " union all select '0022600002', 1.0, 12.0, 2.0, 0.0,"
            f" timestamptz '{(SCHEDULED + timedelta(days=1, minutes=9)).isoformat()}'"
        ),
        "rosters": (
            "select 101 as player_id, 1610612738 as team_id"
            " union all select 102, 1610612738 union all select 103, 1610612738"
            " union all select 104, 1610612738"
            " union all select 201, 1610612747 union all select 202, 1610612747"
            " union all select 203, 1610612747"
        ),
        "lineup": "select 1 as dummy",
    }
    objects: dict[str, str] = {}
    entries: list[dict[str, object]] = []
    key_files = {
        "sdv_espn_player_box": "player_box",
        "sdv_espn_team_box": "team_box",
        "bentes_pbp_regular": "pbp",
        "sdv_nba_rosters": "rosters",
        "bentes_lineup_stats_regular": "lineup",
    }
    with duckdb.connect() as db:
        for key, table in key_files.items():
            file = root / f"{table}.parquet"
            _write_parquet(db, file, tables[table])
            digest, path, _ = write_immutable_object(store, file.read_bytes(), ext="parquet")
            objects[key] = digest
            entries.append(
                {
                    "key": key,
                    "ok": True,
                    "sha256": digest,
                    "object_relpath": str(path.relative_to(store)),
                    "observed_utc": "2026-11-06T08:00:00Z",
                }
            )
        # Player-made team minutes per side: home sums to the corrected/original
        # total, away to 265 (OT: 5 players x 53 minutes).
        home_total = sum(home_minutes)
        crosswalk_tables = {
            "game_crosswalk": (
                "select '0022600001' as nba_game_id, '101' as espn_game_id,"
                " date '2026-11-05' as game_date, '1610612738' as home_team_id,"
                " '1610612747' as away_team_id, '2' as espn_home_team_id,"
                " '13' as espn_away_team_id, 5 as max_period, 53.0 as game_length_min,"
                " 110 as bentes_home_pts, 110 as espn_home_pts, 105 as bentes_away_pts,"
                f" 105 as espn_away_pts, {home_total} as espn_home_player_min_sum,"
                " 265.0 as espn_away_player_min_sum, 0 as box_total_mismatches,"
                " 0 as unresolved_played_rows, 'exact' as match_status, true as admitted"
                " union all select '0022600002', '102', date '2026-11-06',"
                " '1610612738', '1610612747', '2', '13', 4, 48.0, 100, 100, 99, 99,"
                " null, null, null, 1, 'player_identity_conflict', false"
            ),
            "player_crosswalk": (
                "select '31' as espn_athlete_id, '101' as nba_player_id, 'exact' as match_status"
                " union all select '32', '102', 'exact' union all select '33', '103', 'exact'"
                " union all select '34', '104', 'exact' union all select '41', '201', 'exact'"
                " union all select '42', '202', 'exact' union all select '43', '203', 'exact'"
                " union all select '44', '204', 'exact'"
                " union all select '51', null, 'ambiguous'"
            ),
            "player_game_logs": (
                "select '0022600001' as game_id, '101' as player_id,"
                f" '{HOME_NBA}' as team_id, {home_minutes[0]} as min, 10 as pts"
                f" union all select '0022600001', '102', '{HOME_NBA}', {home_minutes[1]}, 12"
                f" union all select '0022600001', '103', '{HOME_NBA}', {home_minutes[2]}, 8"
                f" union all select '0022600001', '201', '{AWAY_NBA}', 132.5, 20"
                f" union all select '0022600001', '202', '{AWAY_NBA}', 132.5, 18"
            ),
            "team_game_logs": (
                "select '0022600001' as game_id, '1610612738' as team_id, 110 as pts"
                " union all select '0022600001', '1610612747', 105"
            ),
        }
        outputs = {}
        for table, query in crosswalk_tables.items():
            file = crosswalk / f"{table}.parquet"
            _write_parquet(db, file, query)
            outputs[file.name] = {
                "sha256": sha256(file.read_bytes()).hexdigest(),
                "rows": db.execute("select count(*) from read_parquet(?)", [str(file)]).fetchone()[
                    0
                ],
            }

    receipt = root / "receipt.json"
    receipt.write_text(
        json.dumps({"job": "postgame_github", "season_end_year": 2027, "entries": entries})
    )
    (crosswalk / "crosswalk_manifest.json").write_text(
        json.dumps(
            {
                "issue": "#303",
                "version": "espn-box-crosswalk-issue-303-v1",
                "season_end_year": 2027,
                "built_utc": "2026-11-06T10:00:00Z",
                "inputs": {key: {"sha256": digest} for key, digest in objects.items()},
                "outputs": outputs,
            }
        )
    )
    return store, receipt, crosswalk


def test_integration_ot_roster_missing_ambiguous_and_unknown_finalized(tmp_path: Path):
    store, receipt, crosswalk = _fixture(tmp_path, "v1")
    # Evidenced projected roster keyed by game/team/player: participant 101
    # is rostered in the captured snapshot but missing from the projection.
    projected = {
        "0022600001": {
            HOME_NBA: [102, 103, 104],
            AWAY_NBA: [201, 202, 203],
        }
    }
    payload, summary = build_postgame_labels(store, receipt, crosswalk, projected_roster=projected)

    labels = {(r["game_id"], r["player_id"]): r for r in payload["labels"]}
    # OT game: played labels reconcile to 265 team minutes per side.
    assert labels[("0022600001", 101)]["status"] == "played"
    # In the captured roster, but missing from the projected roster: the
    # two joins are distinct and neither relabels a played participant.
    assert labels[("0022600001", 101)]["missing_from_captured_roster"] is False
    assert labels[("0022600001", 101)]["missing_from_projected_roster"] is True
    assert labels[("0022600001", 102)]["missing_from_projected_roster"] is False
    assert labels[("0022600001", 204)]["missing_from_projected_roster"] is True
    assert summary["played_missing_from_projected_roster"] == 1
    assert summary["nonparticipant_missing_from_projected_roster"] == 1
    assert summary["projected_roster_evidenced_labels"] == 8
    assert labels[("0022600001", 102)]["missing_from_captured_roster"] is False
    # Explicit nonparticipants keep their distinct #489 classes, never invented.
    assert labels[("0022600001", 104)]["status"] == "dnp_cd"
    assert labels[("0022600001", 203)]["status"] == "inactive_injured"
    assert labels[("0022600001", 204)]["status"] == "unknown"
    # Explicit didNotPlay row: 0.0 is box evidence, unlike a missing row (G2),
    # which produces no label at all.
    assert labels[("0022600001", 204)]["minutes"] == 0.0
    # Ambiguous identity game is quarantined: no labels, no zero-minute invention.
    assert all(r["game_id"] != "0022600002" for r in payload["labels"])
    assert summary["player_crosswalk_status_counts"] == {"ambiguous": 1, "exact": 8}
    assert summary["scheduled_games"] == 2
    assert summary["captured_games"] == 2
    assert summary["matched_games"] == 1
    assert summary["quarantined_games"] == 1
    assert summary["quarantine_reasons"] == {"builder_not_admitted:player_identity_conflict": 1}
    assert summary["coverage_loss_quarantined_over_captured"] == 0.5
    assert summary["overtime_matched_games"] == 1
    # Builder-rejected box rows never reach the ledger; counted separately.
    assert summary["builder_rejected_box_rows"] == 1
    assert summary["box_athletes_by_crosswalk_status"] == {"ambiguous": 1, "exact": 8}
    assert summary["ambiguous_identity_athletes"] == 1
    # Strict-grading gate is explicit per game; retrospective labels remain.
    assert summary["strict_grading_eligible_games"] == 1
    assert summary["withheld_from_strict_grading_games"] == 1
    assert summary["content_sha256"] == content_hash(payload)

    clocks = {c["game_id"]: c for c in payload["clocks"]}
    g1 = clocks["0022600001"]
    assert g1["scheduled_tip_at"] == "2026-11-06T00:00:00+00:00"
    # Authoritative tip is the opening jump ball; feed start is separate.
    assert g1["feed_start_at"] == "2026-11-06T00:12:00+00:00"
    assert g1["actual_tip_at"] == "2026-11-06T00:12:00.010000+00:00"
    assert g1["actual_tip_provenance"]["msg_type"] == 10
    assert g1["actual_tip_provenance"]["basis"].startswith("opening_jump_ball")
    assert g1["finalized_at"] == "2026-11-06T02:45:00+00:00"
    assert g1["finalized_provenance"]["msg_type"] == 93
    assert g1["final_period_end_at"] == "2026-11-06T02:44:59.990000+00:00"
    g2 = clocks["0022600002"]
    # No opening jump ball: feed start stays a diagnostic, tip stays unknown.
    assert g2["actual_tip_at"] is None
    assert g2["actual_tip_reason"] == "opening_jump_ball_missing"
    assert g2["feed_start_at"] is not None
    assert g2["finalized_at"] is None
    assert g2["finalized_reason"] == "game_end_event_missing"
    assert summary["unknown_actual_tip_games"] == 1
    assert summary["unknown_finalized_games"] == 1
    assert summary["unknown_feed_start_games"] == 0

    games = {g["game_id"]: g for g in payload["games"]}
    assert games["0022600001"]["expected_team_minutes"] == 265.0
    assert games["0022600001"]["home_final"] == 110
    assert games["0022600001"]["finalized_at"] == "2026-11-06T02:45:00+00:00"
    assert games["0022600001"]["strict_grading_eligible"] is True
    assert games["0022600001"]["strict_grading_reasons"] == []
    assert games["0022600002"]["strict_grading_eligible"] is False
    assert games["0022600002"]["strict_grading_reasons"] == [
        "game_quarantined:builder_not_admitted:player_identity_conflict",
        "unknown_actual_tip:opening_jump_ball_missing",
        "unknown_finalized:game_end_event_missing",
    ]
    # Retrospective labels for the matched game are kept regardless.
    assert sum(1 for r in payload["labels"] if r["game_id"] == "0022600001") == 8


def test_stale_crosswalk_rejected_and_corrected_box_supersedes(tmp_path: Path):
    store1, receipt1, xwalk1 = _fixture(tmp_path, "orig")
    store2, receipt2, xwalk2 = _fixture(tmp_path, "corrected", corrected=True)

    binding = verify_revision_binding(store1, receipt1, xwalk1)
    assert binding["output_rows"]["game_crosswalk"] == 2

    # The corrected receipt's bytes do not match the v1 crosswalk pins.
    with pytest.raises(StaleCrosswalkError, match="stale crosswalk"):
        verify_revision_binding(store2, receipt2, xwalk1)

    # Same-basis label fingerprints: identical labels -> not revised;
    # corrected minutes -> revised (DNP-inclusive basis).
    orig_payload, _ = build_postgame_labels(store1, receipt1, xwalk1)
    override = label_fingerprints(orig_payload["labels"])
    _, same_summary = build_postgame_labels(
        store1, receipt1, xwalk1, prior_fingerprints_override=override
    )
    assert same_summary["revised_games"] == 0
    assert same_summary["prior_fingerprint_basis"] == "supplied_appearance_labels"

    corrected_payload, summary = build_postgame_labels(
        store2,
        receipt2,
        xwalk2,
        prior_crosswalk=xwalk1,
        prior_fingerprints_override=override,
    )
    minutes = {
        r["player_id"]: r["minutes"]
        for r in corrected_payload["labels"]
        if r["game_id"] == "0022600001" and r["status"] == "played"
    }
    assert minutes[102] == 90.0 and minutes[103] == 75.0  # corrected box wins
    games = {g["game_id"]: g for g in corrected_payload["games"]}
    assert games["0022600001"]["revised_vs_prior"] is True
    assert games["0022600001"]["new_vs_prior"] is False
    assert summary["revised_games"] == 1
    assert summary["new_games_vs_prior"] == 0


def test_deterministic_replay_and_archive_reproduction(tmp_path: Path):
    store, receipt, crosswalk = _fixture(tmp_path, "v1")
    first, first_summary = build_postgame_labels(store, receipt, crosswalk)
    second, _ = build_postgame_labels(store, receipt, crosswalk)
    encode = lambda p: json.dumps(p, sort_keys=True, allow_nan=False)  # noqa: E731
    assert sha256(encode(first).encode()).hexdigest() == sha256(encode(second).encode()).hexdigest()

    # From-scratch replay: a rebuilt crosswalk carries a later built_utc,
    # which changes true available_at (never overridden) and hence the
    # pinned-run payload hash — but the clock-independent content hash
    # must reproduce exactly.
    manifest_file = crosswalk / "crosswalk_manifest.json"
    metadata = json.loads(manifest_file.read_text())
    metadata["built_utc"] = "2026-11-07T10:00:00Z"
    manifest_file.write_text(json.dumps(metadata))
    rebuilt, rebuilt_summary = build_postgame_labels(store, receipt, crosswalk)
    assert encode(rebuilt) != encode(first)
    assert rebuilt["labels"][0]["available_at"] == "2026-11-07T10:00:00+00:00"
    assert rebuilt_summary["content_sha256"] == first_summary["content_sha256"]
    assert content_hash(rebuilt) == content_hash(first)

    computed = reproduce_archived_crosswalk(
        crosswalk,
        expected={
            "game_rows": 2,
            "admitted_games": 1,
            "exact_games": 1,
            "overtime_games": 1,
            "player_log_rows": 5,
            "team_log_rows": 2,
            "player_crosswalk_rows": 9,
            "exact_player_crosswalk_rows": 8,
        },
    )
    assert computed["admitted_games"] == 1
    with pytest.raises(ArchiveMismatchError, match="reproduction mismatch"):
        reproduce_archived_crosswalk(crosswalk, expected={"admitted_games": 303})


def test_strict_grading_and_label_fingerprint_units():
    matched = {"disposition": "matched", "reason": None}
    pinned_clock = {
        "actual_tip_at": "2026-11-06T00:12:00+00:00",
        "actual_tip_reason": None,
        "finalized_at": "2026-11-06T02:45:00+00:00",
        "finalized_reason": None,
    }
    assert strict_grading_assessment(matched, pinned_clock) == (True, [])
    unknown_tip = {
        **pinned_clock,
        "actual_tip_at": None,
        "actual_tip_reason": "opening_jump_ball_missing",
    }
    eligible, reasons = strict_grading_assessment(matched, unknown_tip)
    assert eligible is False
    assert reasons == ["unknown_actual_tip:opening_jump_ball_missing"]
    eligible, reasons = strict_grading_assessment(
        {"disposition": "quarantined", "reason": "score_conflict_recomputed"}, pinned_clock
    )
    assert eligible is False and reasons == ["game_quarantined:score_conflict_recomputed"]

    def lab(reason: str) -> dict[str, object]:
        return {
            "game_id": "0022600001",
            "player_id": 104,
            "team_id": 1610612738,
            "status": "unknown",
            "minutes": 0.0,
            "started": None,
            "postgame_reason": reason,
            "postgame_severity": "unknown",
            "available_at": "2026-11-06T10:00:00+00:00",
        }

    # DNP-only corrections change the label fingerprint; clock changes don't.
    assert label_fingerprints([lab("SUSPENDED BY LEAGUE")]) != label_fingerprints([lab("ILLNESS")])
    shifted = lab("SUSPENDED BY LEAGUE")
    shifted["available_at"] = "2026-11-08T10:00:00+00:00"
    assert label_fingerprints([lab("SUSPENDED BY LEAGUE")]) == label_fingerprints([shifted])


def test_pin_game_clocks_missing_nba_id_keeps_distinct_null_entries():
    games = [
        {"nba_game_id": None, "espn_game_id": "901", "game_date": "2026-11-05", "max_period": 4},
        {"nba_game_id": None, "espn_game_id": "902", "game_date": "2026-11-05", "max_period": 4},
    ]
    pins = pin_game_clocks(
        games,
        {"901": [SCHEDULED], "902": [SCHEDULED]},
        {},
        {},
        {},
        {},
        pbp_sha256="a" * 64,
        espn_box_sha256s={},
    )
    assert [p["game_id"] for p in pins] == [None, None]
    assert [p["espn_game_id"] for p in pins] == ["901", "902"]
    assert all(p["actual_tip_reason"] == "opening_jump_ball_missing" for p in pins)


def test_cli_requires_prior_path_when_archive_check_requested(tmp_path: Path, capsys):
    output = tmp_path / "out"
    with pytest.raises(SystemExit) as error:
        main(["store", "receipt", "current", str(output), "--require-archived-prior"])
    assert error.value.code == 2
    assert "--require-archived-prior requires --prior-crosswalk" in capsys.readouterr().err
    assert not output.exists()


def test_cli_writes_immutable_payload_with_hashes(tmp_path: Path):
    store, receipt, crosswalk = _fixture(tmp_path, "v1")
    out = tmp_path / "out538"
    assert main([str(store), str(receipt), str(crosswalk), str(out)]) == 0
    manifest = json.loads((out / "manifest.json").read_text())
    payload_file = out / manifest["labels_object"]
    assert sha256(payload_file.read_bytes()).hexdigest() == manifest["labels_object_sha256"]
    assert manifest["label_status_counts"]["played"] == 5
    assert manifest["content_sha256"] == content_hash(json.loads(payload_file.read_text()))
    # No projected roster evidenced: flags are null, counts are None.
    assert manifest["played_missing_from_projected_roster"] is None

    # Enforced archived-prior reproduction rejects a synthetic prior whose
    # digests are not the pinned archived #303 bytes.
    with pytest.raises(ArchiveMismatchError, match="archived (input|output) digest mismatch"):
        main(
            [
                str(store),
                str(receipt),
                str(crosswalk),
                str(tmp_path / "out538b"),
                "--prior-crosswalk",
                str(crosswalk),
                "--require-archived-prior",
            ]
        )


def _game(**changes: object) -> dict[str, object]:
    base: dict[str, object] = {
        "nba_game_id": "0022600001",
        "espn_game_id": "101",
        "game_date": "2026-11-05",
        "max_period": 4,
    }
    base.update(changes)
    return base


def _row(event_num: float, moment: datetime, period: float = 1.0) -> dict[str, object]:
    return {"event_num": event_num, "period": period, "time_actual": moment}


def _pin(
    jumps: list[dict[str, object]],
    feed: list[dict[str, object]],
    ends: list[dict[str, object]],
    period_ends: list[dict[str, object]],
    *,
    live: datetime | None = None,
    latest_other: datetime | None = None,
) -> dict[str, object]:
    gid = "0022600001"
    [pin] = pin_game_clocks(
        [_game()],
        {"101": [SCHEDULED]},
        {gid: jumps} if jumps else {},
        {gid: feed} if feed else {},
        {gid: ends} if ends else {},
        {gid: period_ends} if period_ends else {},
        earliest_live_by_game={gid: live} if live is not None else {},
        latest_other_by_game={gid: latest_other} if latest_other is not None else {},
        pbp_sha256="a" * 64,
        espn_box_sha256s={},
    )
    return pin


TIP = SCHEDULED + timedelta(minutes=12)
END = SCHEDULED + timedelta(hours=2, minutes=45)


def _happy() -> tuple[
    list[dict[str, object]],
    list[dict[str, object]],
    list[dict[str, object]],
    list[dict[str, object]],
]:
    return (
        [_row(4.0, TIP + timedelta(milliseconds=10))],
        [_row(2.0, TIP)],
        [_row(900.0, END, period=4.0)],
        [_row(899.0, END - timedelta(milliseconds=10), period=4.0)],
    )


def test_clock_pinning_never_substitutes_scheduled_or_feed_start():
    jumps, feed, ends, period_ends = _happy()
    # No opening jump ball: feed start and scheduled tip stay separate fields.
    pin = _pin([], feed, ends, period_ends, live=TIP + timedelta(seconds=20))
    assert pin["actual_tip_at"] is None
    assert pin["actual_tip_reason"] == "opening_jump_ball_missing"
    assert pin["feed_start_at"] == TIP.isoformat().replace("+00:00", "+00:00")
    assert pin["scheduled_tip_at"] is not None

    # Duplicate opening jumps are ambiguous evidence.
    pin = _pin(jumps + jumps, feed, ends, period_ends)
    assert pin["actual_tip_reason"] == "opening_jump_ball_multiple"

    # Implausibly late jump (wrong-game join) is quarantined, not pinned.
    late = SCHEDULED + timedelta(hours=5)
    pin = _pin(
        [_row(4.0, late)],
        [_row(2.0, late)],
        [_row(900.0, late + timedelta(hours=2), period=4.0)],
        [_row(899.0, late + timedelta(hours=2), period=4.0)],
    )
    assert pin["actual_tip_at"] is None
    assert pin["actual_tip_reason"] == "actual_tip_implausibly_after_scheduled"

    # Happy path pins the jump ball, corroborated by the feed marker.
    pin = _pin(*_happy(), live=TIP + timedelta(seconds=20), latest_other=END)
    assert pin["actual_tip_at"] == (TIP + timedelta(milliseconds=10)).isoformat()
    assert pin["finalized_at"] == END.isoformat()


def test_clock_pinning_rejects_contradictory_markers():
    jumps, feed, ends, period_ends = _happy()
    live = TIP + timedelta(seconds=20)

    # Jump ball 19s after the feed marker (missing opening sequence).
    pin = _pin([_row(4.0, TIP + timedelta(seconds=19))], feed, ends, period_ends, live=live)
    assert pin["actual_tip_reason"] == "jump_ball_period_start_gap_too_large"

    # Live action before the jump ball contradicts the tip.
    pin = _pin(jumps, feed, ends, period_ends, live=TIP - timedelta(seconds=5))
    assert pin["actual_tip_reason"] == "live_action_before_jump_ball"

    # Jump ball before the period-start feed marker by > tolerance.
    pin = _pin([_row(4.0, TIP - timedelta(seconds=2))], feed, ends, period_ends, live=live)
    assert pin["actual_tip_reason"] == "jump_ball_before_period_start_marker"

    # Events timestamped after the Game End marker contradict finalization.
    pin = _pin(*_happy(), live=live, latest_other=END + timedelta(minutes=11))
    assert pin["finalized_at"] is None
    assert pin["finalized_reason"] == "events_after_game_end_marker"

    # Game End marker disagreeing with final period end is untrusted.
    pin = _pin(
        jumps,
        feed,
        ends,
        [_row(899.0, END - timedelta(seconds=30), period=4.0)],
        live=live,
        latest_other=END,
    )
    assert pin["finalized_reason"] == "game_end_marker_disagrees_with_final_period_end"

    # Game End marker in the wrong period is untrusted.
    pin = _pin(
        jumps,
        feed,
        [_row(900.0, END, period=3.0)],
        period_ends,
        live=live,
        latest_other=END,
    )
    assert pin["finalized_reason"] == "game_end_marker_wrong_period"


def test_reconcile_recomputes_scores_and_ot_minutes():
    game = {
        "nba_game_id": "0022600001",
        "espn_game_id": "101",
        "home_team_id": HOME_NBA,
        "away_team_id": AWAY_NBA,
        "max_period": 5,
        "game_length_min": 53.0,
        "bentes_home_pts": 110,
        "espn_home_pts": 110,
        "bentes_away_pts": 105,
        "espn_away_pts": 105,
        "espn_home_player_min_sum": 265.0,
        "espn_away_player_min_sum": 265.0,
        "box_total_mismatches": 0,
        "unresolved_played_rows": 0,
        "match_status": "exact",
        "admitted": True,
    }
    team_logs = [
        {"game_id": "0022600001", "team_id": HOME_NBA, "pts": 110},
        {"game_id": "0022600001", "team_id": AWAY_NBA, "pts": 105},
    ]
    labels = [
        {"game_id": "0022600001", "team_id": HOME_NBA, "status": "played", "minutes": 265.0},
        {"game_id": "0022600001", "team_id": AWAY_NBA, "status": "played", "minutes": 265.0},
    ]
    [game_row] = reconcile_games([game], team_logs, labels)
    assert game_row["disposition"] == "matched"
    assert game_row["expected_team_minutes"] == 265.0

    bad_score = dict(game, espn_home_pts=111)
    [game_row] = reconcile_games([bad_score], team_logs, labels)
    assert game_row["reason"] == "score_conflict_recomputed"

    short_labels = [dict(labels[0], minutes=240.0), labels[1]]
    [game_row] = reconcile_games([game], team_logs, short_labels)
    assert game_row["reason"] == "minutes_conflict_recomputed"
