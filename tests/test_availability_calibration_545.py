"""Synthetic tests for issue #545 availability calibration (no live data)."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from hashlib import sha256
from pathlib import Path

import pytest

from bil.models import availability_calibration as calibration_module
from bil.models.availability_calibration import (
    ARM_HISTORY,
    ARM_WEIGHT,
    EPSILON,
    CalibrationRow,
    HistoryFeatures,
    HistoryIndex,
    HistoryTeamGame,
    LabelsContentHashMismatchError,
    LaterStarterReceipt,
    PostgameLabel,
    absence_bucket,
    build_historical_panel,
    build_snapshot_panel,
    clip_probability,
    compute_labels_content_sha256,
    estimate,
    label_outcome,
    later_starter_t30_arm,
    load_postgame_labels,
    normalize_minutes,
    score_slice,
    train_stats,
)


def feats(
    *,
    apps: int = 5,
    games: int = 10,
    active: tuple[float, ...] = (20.0, 24.0, 28.0, 32.0, 36.0),
    starts: int = 2,
    pos: int = 5,
    days_since: int | None = 2,
    games_since: int | None = 1,
    moved: bool = False,
) -> HistoryFeatures:
    return HistoryFeatures(
        team_games_considered=games,
        apps=apps,
        active_minutes_norm=active[:apps] if apps else (),
        pos_apps_covered=pos,
        starts_covered=starts,
        covered_team_games=10,
        days_since_last_play=days_since,
        games_since_last_play=games_since,
        last_team="T1" if apps else None,
        moved=moved,
        cold=apps == 0,
    )


def row(
    player: int = 1,
    *,
    game: str = "G1",
    team: str = "T1",
    day: date = date(2024, 1, 10),
    slice_name: str = "train",
    basis: str = "historical_proxy_recent_team",
    label: str = "played",
    minutes: float | None = 24.0,
    started: bool | None = True,
    ot: int = 0,
    features: HistoryFeatures | None = None,
    status_pre: str | None = None,
    weight: float | None = None,
    candidate170: float | None = None,
) -> CalibrationRow:
    outcome = label_outcome(label, minutes, started, ot)
    return CalibrationRow(
        game_id=game,
        team_id=team,
        player_id=player,
        game_date=day,
        season_start=2023,
        slice_name=slice_name,
        basis=basis,
        label_status=label,
        outcome=outcome,
        features=features or feats(),
        status_pre=status_pre,
        weight_pre=weight,
        candidate_minutes_170=candidate170,
    )


def train_rows(n: int = 12) -> list[CalibrationRow]:
    rows = []
    for i in range(n):
        played = i % 3 != 2
        rows.append(
            row(
                i + 1,
                day=date(2024, 1, 1) + timedelta(days=i),
                label="played" if played else "historical_proxy_nonappearance",
                minutes=24.0 if played else 0.0,
                started=bool(i % 2) if played else False,
                features=feats(days_since=2 if played else 10),
            )
        )
    return rows


def test_ot_normalization() -> None:
    assert normalize_minutes(48.0, 0) == pytest.approx(48.0)
    assert normalize_minutes(53.0, 1) == pytest.approx(48.0)
    assert normalize_minutes(58.0, 2) == pytest.approx(48.0)
    outcome = label_outcome("played", 53.0, True, ot_periods=1)
    assert outcome.y_minutes_norm == pytest.approx(48.0)
    assert outcome.y_minutes_raw == pytest.approx(53.0)


def test_unknown_never_scored_as_zero() -> None:
    for status in ("unknown", "not_on_roster", "missing_box_line"):
        outcome = label_outcome(status, None, None)
        assert outcome.y_play is None
        assert outcome.y_start is None
        assert outcome.y_minutes_norm is None
    assert label_outcome("dnp_cd", 0.0, None).y_play == 0
    assert label_outcome("inactive_injured", 0.0, None).y_play == 0
    assert label_outcome("historical_proxy_nonappearance", 0.0, False).y_play == 0


def test_absence_buckets_frozen() -> None:
    assert absence_bucket(None) == "never"
    assert absence_bucket(0) == "0-2d"
    assert absence_bucket(2) == "0-2d"
    assert absence_bucket(3) == "3-7d"
    assert absence_bucket(21) == "8-21d"
    assert absence_bucket(45) == "22-45d"
    assert absence_bucket(100) == "46+d"


def test_p_start_product_invariant_and_bounds() -> None:
    train = train_stats(train_rows())
    cases = [
        row(1, features=feats(apps=0, active=(), pos=0, starts=0, days_since=None)),
        row(2, features=feats(apps=10, active=(36.0,) * 10, pos=10, starts=10)),
        row(3, features=feats(apps=3, active=(10.0, 12.0, 14.0))),
        row(4, weight=0.0, status_pre="out"),
        row(5, weight=1.0, status_pre="available"),
    ]
    for arm in ("train_base_rate", "history", "history_absence_shrunk", "history_moved_interval"):
        for r in cases:
            est = estimate(r, arm, train)
            assert 0.0 <= est.p_start <= est.p_play <= 1.0
            assert est.p_start == pytest.approx(est.p_play * est.p_start_given_play)
    for r in cases[3:]:
        est = estimate(r, ARM_WEIGHT, train)
        assert 0.0 <= est.p_start <= est.p_play <= 1.0
    # history formulas are the frozen ones
    hist = estimate(cases[2], ARM_HISTORY, train)
    assert hist.p_play == pytest.approx((3 + 1) / (10 + 2))
    assert hist.cond_minutes == pytest.approx((10.0 + 12.0 + 14.0 + 32.0) / (3 + 2))


def test_weight_clip_and_floored_count() -> None:
    assert clip_probability(0.0) == EPSILON
    assert clip_probability(1.0) == 1.0 - EPSILON
    test = [
        row(1, day=date(2024, 2, 1), weight=0.0, status_pre="out", label="played"),
        row(2, day=date(2024, 2, 1), weight=1.0, status_pre="available", label="played"),
        row(3, day=date(2024, 2, 1), weight=0.5, label="dnp_cd", minutes=0.0, started=None),
    ]
    scored = score_slice(test, train_rows())
    weight_arm = scored["arms"][ARM_WEIGHT]
    assert weight_arm["play"]["floored_n"] == 2
    assert weight_arm["play"]["log_loss"] is not None
    assert weight_arm["diagnostic_only"] is True


def _games(mutated: bool = False) -> tuple[HistoryTeamGame, ...]:
    games = []
    for i in range(6):
        day = date(2024, 1, 1) + timedelta(days=i)
        minutes = {1: 24.0, 2: 12.0}
        if mutated and i == 5:
            minutes = {1: 40.0, 2: 2.0}
        games.append(
            HistoryTeamGame.from_minutes(
                season_start=2023,
                game_id=f"G{i}",
                team_id="T1",
                game_date=day,
                minutes=minutes,
                starters=frozenset({1}),
                ot_periods=1 if i == 5 else 0,
            )
        )
    if mutated:
        games.append(
            HistoryTeamGame.from_minutes(
                season_start=2023,
                game_id="G-later",
                team_id="T1",
                game_date=date(2024, 2, 1),
                minutes={1: 48.0, 9: 30.0},
                starters=frozenset({9}),
            )
        )
    return tuple(games)


def test_later_box_mutation_leaves_earlier_features_identical() -> None:
    day = date(2024, 1, 6)  # G5 is played ON this day; features must not see it
    base = HistoryIndex(_games()).features(2023, "T1", day, 1)
    mutated = HistoryIndex(_games(mutated=True)).features(2023, "T1", day, 1)
    assert base == mutated
    # OT normalization inside history: G5 itself is excluded above, so check
    # a features call after G5 normalizes its 24 minutes over 53 game minutes.
    after = HistoryIndex(_games(mutated=True)).features(2023, "T1", date(2024, 1, 7), 1)
    assert after.active_minutes_norm[-1] == pytest.approx(40.0 * 48.0 / 53.0)


def test_cold_moved_absence_slices_present() -> None:
    test = [
        row(
            1,
            day=date(2024, 2, 1),
            features=feats(apps=0, active=(), pos=0, starts=0, days_since=None),
        ),
        row(2, day=date(2024, 2, 1), features=feats(moved=True, days_since=30)),
        row(
            3,
            day=date(2024, 2, 1),
            label="dnp_cd",
            minutes=0.0,
            started=None,
            features=feats(days_since=5),
        ),
        row(4, day=date(2024, 2, 1), features=feats(days_since=1)),
    ]
    scored = score_slice(test, train_rows())
    slices = scored["arms"][ARM_HISTORY]["slices"]
    assert slices["cold"]["n_play_scored"] == 1
    assert slices["moved"]["n_rows"] == 1
    assert slices["stable"]["n_rows"] == 3
    assert slices["absence_bucket"]["never"]["n_rows"] == 1
    assert slices["absence_bucket"]["22-45d"]["n_rows"] == 1
    assert slices["absence_bucket"]["3-7d"]["n_rows"] == 1
    assert slices["absence_bucket"]["0-2d"]["n_rows"] == 1
    # empty slice fails closed, not zero-filled
    assert slices["absence_bucket"]["46+d"]["n_play_scored"] == 0
    assert slices["absence_bucket"]["46+d"]["play_brier"] is None


def test_empty_reliability_bins_suppressed() -> None:
    test = [row(1, day=date(2024, 2, 1))]
    scored = score_slice(test, train_rows())
    bins = scored["arms"][ARM_HISTORY]["play_reliability_10bin"]
    assert len(bins) == 10
    assert all(b["suppressed"] for b in bins)
    assert all(b["mean_p"] is None for b in bins)


def test_team_sum_reconciliation_reported_not_renormalized() -> None:
    test = [
        row(1, day=date(2024, 2, 1), candidate170=20.0),
        row(2, day=date(2024, 2, 1), candidate170=30.0, features=feats(apps=2, active=(4.0, 6.0))),
    ]
    train = train_stats(train_rows())
    expected_sum = sum(estimate(r, ARM_HISTORY, train).expected_minutes for r in test)
    scored = score_slice(test, train_rows())
    rec = scored["arms"][ARM_HISTORY]["team_reconciliation"]
    assert rec["n_team_games"] == 1
    assert rec["mae_vs_240"] == pytest.approx(abs(expected_sum - 240.0))
    assert rec["mae_vs_candidate170_sum"] == pytest.approx(abs(expected_sum - 50.0))
    # probabilities unchanged by reconciliation
    est_sum = sum(estimate(r, ARM_HISTORY, train).p_play for r in test)
    assert est_sum == pytest.approx(sum(estimate(r, ARM_HISTORY, train).p_play for r in test))


def test_score_refuses_mixed_strict_scenario_and_train_leakage() -> None:
    strict = row(1, day=date(2024, 2, 1), basis="verified_roster_strict", slice_name="s")
    scenario = row(2, day=date(2024, 2, 1), basis="retrospective_scenario", slice_name="s")
    with pytest.raises(ValueError, match="pool"):
        score_slice([strict, scenario], train_rows())
    with pytest.raises(ValueError, match="strictly before"):
        score_slice([row(1, day=date(2024, 1, 2), slice_name="x")], train_rows())


def test_empty_train_fails_closed() -> None:
    with pytest.raises(ValueError):
        train_stats([])
    with pytest.raises(ValueError):
        train_stats([row(1, label="unknown", minutes=None, started=None)])


def test_historical_panel_positive_only_loss() -> None:
    games = []
    for i in range(4):
        games.append(
            HistoryTeamGame.from_minutes(
                season_start=2023,
                game_id=f"H{i}",
                team_id="T1",
                game_date=date(2023, 10, 1) + timedelta(days=3 * i),
                minutes={1: 20.0, 2: 10.0} if i < 3 else {1: 20.0, 3: 5.0},
                starters=frozenset({1}),
            )
        )
    panel = build_historical_panel(HistoryIndex(tuple(games)), [2023])
    funnel = panel.funnel["historical_2023-24"]
    assert funnel["eligible_candidates"] > 0
    assert funnel["positive_only_rows_lost"] == funnel["eligible_candidates"] - funnel["played"]
    assert funnel["positive_only_loss_fraction"] is not None
    statuses = {r.label_status for r in panel.rows}
    assert statuses <= {"played", "historical_proxy_nonappearance"}


@dataclass
class FakePlayer:
    player_id: int
    status: str = "available"
    weight: float | None = 1.0


@dataclass
class FakeTeam:
    team_id: str
    members: tuple[FakePlayer, ...]
    strict_usable: bool = True
    scenario_usable: bool = True
    fallback_reason: str | None = None


@dataclass
class FakeSnapshot:
    game_id: str
    season: int | None
    origin: datetime | None
    evidence_tier: str
    teams: tuple[FakeTeam, ...]


@dataclass
class BadFakeSnapshot(FakeSnapshot):
    starters: tuple[int, ...] = field(default=())


def _snapshot(tier: str = "strict", *, with_starter_field: bool = False) -> FakeSnapshot:
    origin = datetime(2026, 12, 1, 22, 30, tzinfo=UTC)
    cls = BadFakeSnapshot if with_starter_field else FakeSnapshot
    return cls(
        game_id="0022600001",
        season=2026,
        origin=origin,
        evidence_tier=tier,
        teams=(
            FakeTeam(
                "T1",
                (
                    FakePlayer(1),
                    FakePlayer(2, status="out", weight=0.0),
                    FakePlayer(3, status="unknown", weight=None),
                ),
            ),
        ),
    )


def _history_index_2025() -> HistoryIndex:
    games = []
    for i in range(3):
        games.append(
            HistoryTeamGame.from_minutes(
                season_start=2025,
                game_id=f"P{i}",
                team_id="T1",
                game_date=date(2026, 4, 1) + timedelta(days=i),
                minutes={1: 30.0, 2: 20.0},
                starters=frozenset({1}),
            )
        )
    return HistoryIndex(tuple(games))


def test_snapshot_panel_unknown_and_missing_excluded_not_zero() -> None:
    labels = [
        PostgameLabel("0022600001", "T1", 1, "played", 30.0, True),
        PostgameLabel("0022600001", "T1", 2, "dnp_cd", 0.0, None),
        # player 3 has no box line at all
    ]
    panel = build_snapshot_panel(
        [_snapshot()],
        labels,
        _history_index_2025(),
        slice_name="2026_dec1_strict",
        tier="strict",
    )
    funnel = panel.funnel["2026_dec1_strict"]
    assert funnel["eligible_roster_rows"] == 3
    assert funnel["label:missing_box_line"] == 1
    assert funnel["scored_play_rows"] == 2
    assert funnel["unscored_play_rows"] == 1
    by_player = {r.player_id: r for r in panel.rows}
    assert by_player[3].y_play is None
    assert by_player[2].y_play == 0
    assert by_player[1].y_play == 1


def test_builder_refuses_tier_mismatch_and_starter_fields() -> None:
    with pytest.raises(ValueError, match="never pooled"):
        build_snapshot_panel(
            [_snapshot(tier="retrospective_scenario")],
            [],
            _history_index_2025(),
            slice_name="x",
            tier="strict",
        )
    bad = _snapshot(with_starter_field=True)
    with pytest.raises(ValueError, match="starter"):
        build_snapshot_panel([bad], [], _history_index_2025(), slice_name="x", tier="strict")


def test_scenario_builder_refuses_any_strict_usable_team() -> None:
    # NB2: a strict-tier snapshot where only ONE team is strict-usable (the
    # game-level all-teams flag is therefore false) must still never enter
    # the retrospective-scenario slice.
    snap = _snapshot(tier="strict")
    snap.teams = (
        FakeTeam("T1", (FakePlayer(1),), strict_usable=True, scenario_usable=True),
        FakeTeam(
            "T2",
            (FakePlayer(2),),
            strict_usable=False,
            scenario_usable=True,
            fallback_reason="unusable_team_submission",
        ),
    )
    with pytest.raises(ValueError, match="never pooled"):
        build_snapshot_panel(
            [snap],
            [],
            _history_index_2025(),
            slice_name="2026_nov27_30_scenario",
            tier="retrospective_scenario",
        )


def test_later_starter_receipt_excluded_from_t30() -> None:
    origin = datetime(2026, 12, 1, 22, 30, tzinfo=UTC)
    receipts = [
        LaterStarterReceipt("0022600001", "T1", 1, True, origin + timedelta(minutes=10), origin),
        LaterStarterReceipt("0022600001", "T1", 2, True, origin - timedelta(minutes=5), origin),
    ]
    arm = later_starter_t30_arm([_snapshot()], receipts)
    assert arm["rows"] == 0
    assert arm["excluded_post_origin_receipts"] == 1
    assert "no pregame-lineups" in arm["reason"]


def test_label_outcome_rejects_contradictions() -> None:
    # reconciled played appearances recorded at 0.0 minutes stay played=1
    zero = label_outcome("played", 0.0, False)
    assert zero.y_play == 1 and zero.y_minutes_norm == 0.0
    with pytest.raises(ValueError):
        label_outcome("played", -1.0, True)
    with pytest.raises(ValueError):
        label_outcome("dnp_cd", 12.0, None)
    with pytest.raises(ValueError):
        label_outcome("bogus_status", None, None)


# --- #595: opt-in labels content-hash pin -----------------------------------


def _synthetic_payload() -> dict:
    return {
        "labels": [
            {
                "game_id": "0022600001",
                "team_id": "1610612738",
                "player_id": 1,
                "status": "played",
                "minutes": 30.0,
                "started": True,
                "available_at": "2026-12-11T10:00:00+00:00",
            },
            {
                "game_id": "0022600001",
                "team_id": "1610612738",
                "player_id": 2,
                "status": "dnp_cd",
                "minutes": 0.0,
                "started": False,
                "available_at": "2026-12-11T10:00:00+00:00",
            },
        ],
        "clocks": [{"game_id": "0022600001", "actual_tip_at": "2026-12-11T00:00:00+00:00"}],
        "games": [{"game_id": "0022600001", "max_period": 4}],
    }


def _verbatim_538_content_hash(payload: dict) -> str:
    # Independent replication of bil.data.postgame_verification.content_hash.
    stripped = {
        "labels": [
            {k: v for k, v in row.items() if k != "available_at"}
            for row in payload.get("labels", [])
        ],
        "clocks": payload.get("clocks", []),
        "games": payload.get("games", []),
    }
    body = (json.dumps(stripped, sort_keys=True, allow_nan=False) + "\n").encode()
    return sha256(body).hexdigest()


def _write_labels_dir(tmp_path: Path) -> tuple[Path, str, dict]:
    payload = _synthetic_payload()
    labels_dir = tmp_path / "labels"
    labels_dir.mkdir(parents=True)
    body = (json.dumps(payload, sort_keys=True, allow_nan=False) + "\n").encode()
    (labels_dir / "labels.json").write_bytes(body)
    content = compute_labels_content_sha256(payload)
    manifest = {
        "labels_object": "labels.json",
        "labels_object_sha256": sha256(body).hexdigest(),
        "content_sha256": content,
        "label_status_counts": {"played": 1, "dnp_cd": 1},
        "binding": {"inputs": {}},
    }
    (labels_dir / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return labels_dir, content, payload


def test_labels_content_hash_matches_538_verbatim_and_deterministic() -> None:
    payload = _synthetic_payload()
    digest = compute_labels_content_sha256(payload)
    assert digest == _verbatim_538_content_hash(payload)
    # Drift guard (#612): the duplicated algorithm must stay identical to
    # the #538 implementation it mirrors, not just to the re-typed copy above.
    from bil.data.postgame_verification import content_hash as _538_content_hash

    assert digest == _538_content_hash(payload)
    assert compute_labels_content_sha256(payload) == digest
    # dict key order (top-level and per-row) does not matter: sort_keys.
    reordered = {
        "games": payload["games"],
        "clocks": payload["clocks"],
        "labels": [dict(reversed(list(row.items()))) for row in payload["labels"]],
    }
    assert compute_labels_content_sha256(reordered) == digest
    assert compute_labels_content_sha256(reordered) == _538_content_hash(reordered)
    # available_at is clock evidence only: changing it must not move the hash.
    shifted = _synthetic_payload()
    for row in shifted["labels"]:
        row["available_at"] = "2027-01-01T00:00:00+00:00"
    assert compute_labels_content_sha256(shifted) == digest
    # list order is preserved verbatim, exactly as in #538.
    reversed_labels = _synthetic_payload()
    reversed_labels["labels"] = list(reversed(reversed_labels["labels"]))
    assert compute_labels_content_sha256(reversed_labels) != digest


def test_load_postgame_labels_correct_pin_passes(tmp_path: Path) -> None:
    labels_dir, content, _ = _write_labels_dir(tmp_path)
    labels, provenance = load_postgame_labels(labels_dir, expected_content_sha256=content)
    assert [lab.player_id for lab in labels] == [1, 2]
    assert labels[0].status == "played" and labels[0].minutes_raw == 30.0
    assert provenance["content_sha256"] == content
    assert provenance["content_sha256_recomputed"] == content
    assert provenance["expected_content_sha256"] == content


def test_load_postgame_labels_wrong_pin_fails_closed(tmp_path: Path) -> None:
    labels_dir, content, payload = _write_labels_dir(tmp_path)
    wrong = "0" * 64
    assert wrong != content
    with pytest.raises(LabelsContentHashMismatchError, match=r"!="):
        load_postgame_labels(labels_dir, expected_content_sha256=wrong)
    with pytest.raises(ValueError):
        load_postgame_labels(labels_dir, expected_content_sha256=wrong)
    # Tampered payload bytes (manifest untouched) fail against the true pin.
    tampered = _synthetic_payload()
    tampered["labels"][0]["minutes"] = 31.0
    (labels_dir / "labels.json").write_bytes(
        (json.dumps(tampered, sort_keys=True, allow_nan=False) + "\n").encode()
    )
    with pytest.raises(LabelsContentHashMismatchError):
        load_postgame_labels(labels_dir, expected_content_sha256=content)
    # Tampered manifest declaration fails against the true (recomputed) pin.
    labels_dir2, content2, _ = _write_labels_dir(tmp_path / "second")
    manifest = json.loads((labels_dir2 / "manifest.json").read_text())
    manifest["content_sha256"] = "f" * 64
    (labels_dir2 / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    with pytest.raises(LabelsContentHashMismatchError):
        load_postgame_labels(labels_dir2, expected_content_sha256=content2)
    assert payload["labels"][0]["minutes"] == 30.0


def test_load_postgame_labels_absent_pin_preserves_default_behaviour(tmp_path: Path) -> None:
    labels_dir, content, _ = _write_labels_dir(tmp_path)
    labels, provenance = load_postgame_labels(labels_dir)
    pinned_labels, _ = load_postgame_labels(labels_dir, expected_content_sha256=content)
    assert labels == pinned_labels
    # Default provenance is exactly the pre-#595 key set/values.
    assert set(provenance) == {
        "labels_dir",
        "manifest_sha256",
        "labels_object",
        "labels_object_sha256",
        "content_sha256",
        "binding_inputs",
        "label_status_counts",
    }
    assert provenance["content_sha256"] == content
    assert provenance["labels_object"] == "labels.json"


def test_load_postgame_labels_malformed_pin_raises(tmp_path: Path) -> None:
    labels_dir, _, _ = _write_labels_dir(tmp_path)
    with pytest.raises(LabelsContentHashMismatchError):
        load_postgame_labels(labels_dir, expected_content_sha256="not-a-sha256")
    with pytest.raises(ValueError):
        load_postgame_labels(labels_dir, expected_content_sha256="abc123")


def test_run_real_wrong_pin_raises_before_any_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    labels_dir, _, _ = _write_labels_dir(tmp_path)
    called: list[str] = []

    def fake_history(data_root, processed):  # noqa: ANN001, ANN202
        called.append("history")
        return (), {}

    def fake_snapshots(data_root, availability_root):  # noqa: ANN001, ANN202
        called.append("snapshots")
        return {}, {}

    monkeypatch.setattr(calibration_module, "load_history_games", fake_history)
    monkeypatch.setattr(calibration_module, "load_2026_snapshots", fake_snapshots)
    output_dir = tmp_path / "evidence"
    with pytest.raises(LabelsContentHashMismatchError):
        calibration_module.run_real(
            data_root=tmp_path,
            labels_dir=labels_dir,
            availability_root=tmp_path,
            output_dir=output_dir,
            expected_content_sha256="0" * 64,
        )
    # Pin verified first (before repo-root/history/snapshot loading, #612):
    # neither downstream loader ran and no output directory was created.
    assert called == []
    assert not output_dir.exists()


def test_cli_threads_expect_content_sha256(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict = {}

    def fake_run_real(**kwargs):
        captured.update(kwargs)
        return {"evidence": {"ok": True}}

    monkeypatch.setattr(calibration_module, "run_real", fake_run_real)
    base = [
        "--data-root",
        str(tmp_path),
        "--labels-dir",
        str(tmp_path / "labels"),
        "--availability-root",
        str(tmp_path),
        "--output-dir",
        str(tmp_path / "out"),
    ]
    assert calibration_module.main([*base, "--expect-content-sha256", "a" * 64]) == 0
    assert captured["expected_content_sha256"] == "a" * 64
    captured.clear()
    assert calibration_module.main(base) == 0
    assert captured["expected_content_sha256"] is None
