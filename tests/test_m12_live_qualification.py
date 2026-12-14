import json
import os
import subprocess
import sys
from datetime import date
from pathlib import Path

import numpy as np
import pytest

from bil.evaluation import m12_live_qualification as live
from bil.evaluation import m12_qualify as q
from bil.evaluation.m11_ratings import DailyRatings, RatingSnapshot
from bil.models.team_outcomes import BoxIndex, Game

RESEARCH = Path(__file__).resolve().parents[1] / "docs" / "research"
GAME_DAY = date(2023, 11, 1)
PRIOR_DAY = date(2023, 10, 30)
HOME_PLAYERS = (1, 2, 3, 4, 5)
AWAY_PLAYERS = (6, 7, 8, 9, 10)
HEADS = {
    "arm_a": {"a": 1.0, "b": 1.0, "sigma": 12.0},
    "arm_b": {"a": 2.0, "b": 0.5, "sigma": 12.0},
}
FROZEN_EI_PIN = "b3cf2c9c3ff540d9ba0dbe3ea831dbeaf65aaed37132fdc13d856fa0c0829d65"


def _freeze() -> dict:
    return json.loads((RESEARCH / "m11-final-freeze.json").read_text())


def _report() -> dict:
    return json.loads((RESEARCH / "m11-final-benchmark.json").read_text())


def _snapshot(model: str, config: str = "a" * 64) -> RatingSnapshot:
    ids = np.array(sorted((*HOME_PLAYERS, *AWAY_PLAYERS)), dtype=np.int64)
    # Distinct totals per player (o = 0.3 * player_id) so a minutes shift moves raw.
    return RatingSnapshot(
        model,
        config,
        GAME_DAY,
        2023,
        ids,
        ids.astype(np.float64) * 0.3,
        np.zeros(ids.size),
        cold=(0.25, -0.25),
    )


def _adapter(model: str) -> DailyRatings:
    snap = _snapshot(model)
    return DailyRatings(model, snap.config_hash, {(2023, snap.as_of_date): snap})


def _index() -> BoxIndex:
    home = {player: 40.0 for player in HOME_PLAYERS}
    away = {player: 48.0 for player in AWAY_PLAYERS}
    return BoxIndex(
        team_games={(2023, "AAA"): [(PRIOR_DAY, "g0")], (2023, "BBB"): [(PRIOR_DAY, "g0")]},
        minutes={("g0", "AAA"): home, ("g0", "BBB"): away},
        player_days={p: [PRIOR_DAY] for p in (*HOME_PLAYERS, *AWAY_PLAYERS)},
        player_teams={p: ["AAA"] for p in HOME_PLAYERS} | {p: ["BBB"] for p in AWAY_PLAYERS},
    )


def _games() -> tuple[Game, ...]:
    return (Game("0022300001", 2023, GAME_DAY, False, "AAA", "BBB", ("AAA", "BBB"), 6.0),)


def _coverage() -> dict:
    return {
        "arms": {
            arm: {
                "max_season": 2025,
                "as_of_min": "2021-10-19",
                "as_of_max": "2026-04-12",
                "live_2026_refresh": (
                    {"origins": [{"origin": "2026-11-15", "rows": 744}]}
                    if arm == "ei_daily"
                    else {}
                ),
            }
            for arm in q.ARMS
        }
    }


def test_live_inventory_extends_541_with_ten_rows_and_blockers() -> None:
    inventory = q.build_arm_inventory(_freeze(), _report())
    rows = live.build_live_inventory(inventory, _coverage())
    assert [row["arm"] for row in rows] == list(q.ARMS)
    by_arm = {row["arm"]: row for row in rows}
    for item, row in zip(inventory, rows, strict=True):
        # #541 fields embedded verbatim, never a divergent copy.
        base = item.record()
        for key, value in base.items():
            assert row[key] == value
        assert row["source_rights"]["adr0051_posture"]
        assert row["source_rights"]["admitted_as_gold_or_silver"] is False
        assert row["as_of_availability"]["snapshot_clock"] == item.refresh_clock
        assert row["as_of_availability"]["coverage_end_season"] == 2025
        assert row["config_identity"]["frozen_config_hash"] == item.config_hash
        assert row["expected_latency_memory"]["status"] == "unknown"
        assert row["expected_latency_memory"]["measured_wall_seconds"] is None
        assert any("identity_crosswalk" in g or item.arm == "ei_daily" for g in row["parity_gaps"])
        assert any(g.startswith("export_format:") for g in row["parity_gaps"])
        blocker = row["producer_blocker"]
        assert blocker["owner_module"] == item.producer_module
        assert blocker["missing_piece"] == item.live_transform_needed
        assert blocker["next_step"]
        assert row["prerequisites_missing"] == [item.live_transform_needed]
    ei = by_arm["ei_daily"]
    assert ei["config_identity"]["live_config_digest"] == q.EI_REFRESH_CONFIG_ID_PIN
    assert ei["config_identity"]["digest_equal_to_frozen_pin"] is False
    assert ei["source_rights"]["tier_if_live"] == "silver_preliminary"
    assert ei["source_rights"]["permitted_live_private"] is True
    for arm, row in by_arm.items():
        if arm != "ei_daily":
            assert row["config_identity"]["live_config_digest"] is None
            assert row["config_identity"]["identity_status"] == "no_live_identity"
            assert row["source_rights"]["permitted_live_private"] is None


def test_live_inventory_measured_latency_passthrough() -> None:
    inventory = q.build_arm_inventory(_freeze())
    rows = live.build_live_inventory(
        inventory,
        _coverage(),
        {
            "arc": {
                "status": "measured",
                "measured_wall_seconds": 1.5,
                "measured_peak_rss_mib": 10.0,
            }
        },
    )
    arc = next(row for row in rows if row["arm"] == "arc")
    assert arc["expected_latency_memory"]["measured_wall_seconds"] == 1.5
    # Freeze-only inventory keeps explicit None report fields (extended, not invented).
    assert arc["intercept"] is None


def _addendum_config() -> dict:
    return {
        "models": {"ei": {"window": "W2", "offense_ridge": 8000.0, "defense_ridge": 8000.0}},
        "spm_fit_sha256": "c" * 64,
    }


def _refresh_manifest(*, offense_ridge: float = 8000.0) -> dict:
    return {
        "config": {"window": "W2", "offense_ridge": offense_ridge, "defense_ridge": 8000.0},
        "parents": {
            "addendum_sha256": "a" * 64,
            "spm_fit_id": "spm-fit-id",
            "spm_manifest_sha256": "b" * 64,
        },
        "version": "origin-refresh-issue-145-v4",
        "eligibility": {"spm_origin": "contiguous@2023-06-13", "cutoff": "2026-11-15"},
        "inputs": {"spm_fit": "c" * 64},
    }


def _frozen_payload() -> dict:
    return live.frozen_ei_payload(
        _addendum_config(),
        addendum_sha256="a" * 64,
        spm_manifest_sha256="b" * 64,
        spm_origin="contiguous@2023-06-13",
        version_label="m9.6-archive:m9-darko-dpm-validation-v2",
    )


def test_ei_equivalence_equivalent_fixture() -> None:
    manifest = _refresh_manifest()
    pin = q.ei_refresh_config_id([manifest])
    result = live.ei_equivalence(_frozen_payload(), [manifest], pin)
    assert result["equivalent_to_frozen_pin"] is True
    assert result["can_enroll_as_frozen_pin_arm"] is True
    assert result["fields_match"] is True
    assert result["identity_equivalent"] is True
    assert result["verdict"] == "equivalent"
    rows = {row["field"]: row for row in result["diff_table"]}
    assert rows["window"]["status"] == "match"
    assert rows["offense_ridge"]["status"] == "match"
    assert rows["spm_origin"]["refresh_value"] == "contiguous@2023-06-13"


def test_ei_equivalence_unequivalent_ridge_fixture() -> None:
    manifest = _refresh_manifest(offense_ridge=4000.0)
    result = live.ei_equivalence(_frozen_payload(), [manifest], FROZEN_EI_PIN)
    assert result["equivalent_to_frozen_pin"] is False
    assert result["fields_match"] is False
    assert result["verdict"] == "not_equivalent"
    rows = {row["field"]: row for row in result["diff_table"]}
    assert rows["offense_ridge"]["status"] == "mismatch"
    assert rows["offense_ridge"]["frozen_value"] == 8000.0
    assert rows["offense_ridge"]["refresh_value"] == 4000.0
    assert rows["defense_ridge"]["status"] == "match"


def test_ei_equivalence_real_shape_fields_match_identity_incommensurable() -> None:
    # Mirrors the real #304 payload vs the shared M9.6 archive pin: every method field
    # matches, but the frozen pin is an archive-file hash in another hash domain.
    manifest = _refresh_manifest()
    result = live.ei_equivalence(_frozen_payload(), [manifest], FROZEN_EI_PIN)
    assert result["fields_match"] is True
    assert result["identity_equivalent"] is False
    assert result["equivalent_to_frozen_pin"] is False
    assert result["can_enroll_as_frozen_pin_arm"] is False
    assert result["verdict"] == "method_fields_match_identity_not_equivalent"
    rows = {row["field"]: row for row in result["diff_table"]}
    assert rows["config_identity_digest"]["status"] == "incommensurable"
    assert rows["config_identity_digest"]["frozen_value"] == FROZEN_EI_PIN
    assert rows["config_identity_digest"]["refresh_value"] == q.ei_refresh_config_id([manifest])
    assert rows["version"]["status"] == "mismatch"


def test_minutes_variant_perturbation_deterministic_and_consumed_digests() -> None:
    adapters = {"arm_a": _adapter("arm_a"), "arm_b": _adapter("arm_b")}
    result = live.minutes_variant_assessment(
        adapters,
        _games(),
        _index(),
        100.0,
        heads=HEADS,
        weights=[0.0, 0.5, 0.5],
        members=["arm_a", "arm_b"],
    )
    assert result["supplied_reproduces_game_raw_all_arms"] is True
    assert result["all_arms_changed_under_perturbation"] is True
    assert result["deterministic_rerun_all_arms"] is True
    assert result["amount"] == 5.0
    assert result["donor"] != result["recipient"]
    consumed = result["consumed_parameters"]
    assert consumed["heads_check"]["status"] == "verified_equal"
    assert consumed["heads_check"]["identical"] is True
    assert consumed["weights_check"]["status"] == "verified_equal"
    assert consumed["members_check"]["status"] == "verified_equal"
    assert consumed["preprocessing_check"]["status"] == "verified_equal"
    assert consumed["consumed_parameters_verified_identical"] is True
    assert consumed["membership_arms_equal"] is True
    assert consumed["supplied_baseline_matches_frozen_consumed"] is True
    assert result["ensemble_changed_under_perturbation"] is True
    for arm in adapters:
        per_arm = result["per_arm"][arm]
        assert per_arm["baseline_max_abs_diff_vs_game_raw"] <= 1e-9
        assert per_arm["perturbed_changed"] is True
        assert abs(per_arm["perturbed_raw_change"][0]) > 0
        assert per_arm["variant_calibrated_margin"] != per_arm["baseline_calibrated_margin"]


def test_consumed_digest_mutation_fails_and_unchecked_labelled() -> None:
    # A writer routing through DIFFERENT heads/members must fail the consumed check.
    raws = {"arm_a": [1.0], "arm_b": [2.0]}
    honest = live.apply_frozen_heads(
        raws, heads=HEADS, weights=[0.0, 0.5, 0.5], members=["arm_a", "arm_b"]
    )
    tampered_heads = {arm: dict(head) for arm, head in HEADS.items()}
    tampered_heads["arm_a"]["b"] = 9.0
    mutated = live.apply_frozen_heads(
        raws, heads=tampered_heads, weights=[0.0, 0.5, 0.5], members=["arm_a", "arm_b"]
    )
    assert honest["consumed_digests"]["heads_sha256"] != mutated["consumed_digests"]["heads_sha256"]
    comparison = live.compare_consumed_digests(
        honest["consumed_digests"],
        mutated["consumed_digests"],
        heads_applicable=True,
        weights_applicable=True,
        members_applicable=True,
    )
    assert comparison["heads_check"]["status"] == "mismatch"
    assert comparison["consumed_parameters_verified_identical"] is False
    swapped_members = live.apply_frozen_heads(
        raws, heads=HEADS, weights=[0.0, 0.5, 0.5], members=["arm_b", "arm_a"]
    )
    member_comparison = live.compare_consumed_digests(
        honest["consumed_digests"],
        swapped_members["consumed_digests"],
        heads_applicable=True,
        weights_applicable=True,
        members_applicable=True,
    )
    assert member_comparison["members_check"]["status"] == "mismatch"
    # EI-style single-arm run: weights check is labelled not_checked, never None == None.
    adapters = {"arm_a": _adapter("arm_a")}
    result = live.minutes_variant_assessment(
        adapters,
        _games(),
        _index(),
        100.0,
        heads={"arm_a": HEADS["arm_a"]},
        weights_not_applicable_reason="single-arm diagnostic: ensemble weights n/a",
    )
    checks = result["consumed_parameters"]
    assert checks["heads_check"]["status"] == "verified_equal"
    assert checks["weights_check"]["status"] == "not_checked"
    assert checks["weights_check"]["identical"] is None
    assert "single-arm" in checks["weights_check"]["reason"]
    assert result["baseline_ensemble_prediction"] is None


def test_minutes_perturbation_and_supplied_validation() -> None:
    adapters = {"arm_a": _adapter("arm_a")}
    baseline = q.common_projected_minutes(_index(), _games())
    with pytest.raises(ValueError, match="donor"):
        live.perturb_minutes(
            baseline, game_id="0022300001", team="AAA", donor=1, recipient=2, amount=9999.0
        )
    with pytest.raises(ValueError, match="keys mismatch"):
        live.supplied_game_raw(_games(), adapters["arm_a"], 100.0, {})
    with pytest.raises(ValueError, match="positive"):
        live.perturb_minutes(
            baseline, game_id="0022300001", team="AAA", donor=1, recipient=2, amount=-1.0
        )


def _grader_fixture():
    adapters = {"arm_a": _adapter("arm_a"), "arm_b": _adapter("arm_b")}
    games = _games()
    baseline = q.common_projected_minutes(_index(), games)
    writer_raws = {
        arm: live.supplied_game_raw(games, adapter, 100.0, baseline)[0].tolist()
        for arm, adapter in adapters.items()
    }
    snapshots = {arm: snapshot for arm, snapshot in ((_s(arm)) for arm in adapters)}
    return adapters, games, baseline, writer_raws, snapshots


def _s(arm: str) -> tuple[str, RatingSnapshot]:
    return arm, _snapshot(arm)


def test_independent_grader_pass_and_mismatch_detection() -> None:
    _adapters, games, baseline, writer_raws, snapshots = _grader_fixture()
    clean = live.independent_grader(games, 100.0, snapshots, baseline, writer_raws)
    assert clean["status"] == "pass", clean["mismatches"]
    assert clean["budget_violations"] == []
    # Tampered writer raw margin must fail re-derivation.
    bad_raws = {arm: list(raws) for arm, raws in writer_raws.items()}
    bad_raws["arm_b"][0] += 1.0
    bad = live.independent_grader(games, 100.0, snapshots, baseline, bad_raws)
    assert bad["status"] == "fail"
    assert bad["per_arm"]["arm_b"]["max_abs_diff_vs_writer"] > 1e-8
    # Tampered minutes break the 240 team budget.
    broken = {key: dict(slot) for key, slot in baseline.items()}
    first_player = min(broken["0022300001", "AAA"])
    broken["0022300001", "AAA"][first_player] -= 10.0
    over = live.independent_grader(games, 100.0, snapshots, broken, writer_raws)
    assert over["status"] == "fail"
    assert over["budget_violations"]
    # Sanity: grader IDs are plain SHA-256 hex (independent recomputation anchor).
    games_ids = [
        gid for row in clean["per_arm"].values() for gid in row["grader_input_ids"].values()
    ]
    assert games_ids and all(
        len(i) == 64 and all(c in "0123456789abcdef" for c in i) for i in games_ids
    )


def test_failure_case_accounting() -> None:
    counts = {
        "admitted": 11,
        "missing": 1,
        "duplicate": 1,
        "invalid_correction": 1,
        "unverifiable": 1,
    }
    result = live.failure_case_accounting(counts, 15, restart_verified=True)
    assert result["all_games_accounted"] is True
    assert result["cases_present"]["revision"] is True
    assert result["cases_present"]["restart"] is True
    assert result["cases_present"]["lost_receipt"] is True
    assert result["cases_present"]["duplicate"] is True
    assert result["cases_present"]["missing"] is True
    assert result["cases_present"]["earlier_tip"] is False
    assert result["missing_cases"] == ["earlier_tip"]
    short = live.failure_case_accounting({"admitted": 3}, 15)
    assert short["all_games_accounted"] is False
    assert short["accounted_games"] == 3
    assert set(live.FAILURE_CASES) == {
        "revision",
        "restart",
        "lost_receipt",
        "earlier_tip",
        "duplicate",
        "missing",
    }


def test_budget_assessment_fixtures() -> None:
    within = live.budget_assessment(
        cold_refresh_seconds=10.0, seal_seconds=20.0, peak_rss_mib_value=1024.0
    )
    assert within["within_all_budgets"] is True
    assert within["cold_refresh_seconds"]["within_budget"] is True
    assert within["seal_seconds_remaining_with_slack"] == 280.0
    over_rss = live.budget_assessment(
        cold_refresh_seconds=10.0, seal_seconds=20.0, peak_rss_mib_value=5000.0
    )
    assert over_rss["within_all_budgets"] is False
    assert over_rss["peak_rss_gib"]["within_budget"] is False
    over_cold = live.budget_assessment(
        cold_refresh_seconds=121.0, seal_seconds=20.0, peak_rss_mib_value=1024.0
    )
    assert over_cold["within_all_budgets"] is False
    assert over_cold["cold_refresh_seconds"]["budget"] == 120.0
    missing = live.budget_assessment(
        cold_refresh_seconds=None, seal_seconds=None, peak_rss_mib_value=None
    )
    assert missing["within_all_budgets"] is False


def test_readiness_verdicts_nine_blocked_ei_identity() -> None:
    inventory = q.build_arm_inventory(_freeze(), _report())
    rows = live.build_live_inventory(inventory, _coverage())
    attempts = {
        "ei_daily": {
            "clean_build": {"status": "success"},
            # Adapter-load only (snapshot success, game attempt failed): recorded,
            # not a gate — EI still blocks on identity regardless.
            "next_day_adapter_load": {"adapter_load_status": "success", "readiness_gate": False},
        }
    }
    ei = {
        "equivalent_to_frozen_pin": False,
        "fields_match": True,
        "refresh_config_id": "d" * 64,
        "frozen_pin": FROZEN_EI_PIN,
    }
    budgets = {"within_all_budgets": True}
    verdicts = live.readiness_verdicts(rows, attempts, ei, budgets, grader_pass=True)
    assert verdicts["ei_daily"]["verdict"] == "blocked_identity"
    assert verdicts["ei_daily"]["diagnostic_status"] == "conditional_diagnostic_only"
    assert verdicts["ei_daily"]["owner"]
    assert verdicts["ei_daily"]["blocker"]
    for arm in q.ARMS:
        if arm != "ei_daily":
            assert verdicts[arm]["verdict"] == "blocked_missing_producer", arm
            assert verdicts[arm]["owner"]
            assert verdicts[arm]["blocker"]
    overall = live.overall_verdict(verdicts)
    assert overall["full_reference_qualified"] is False
    assert overall["qualified_arms"] == []


def test_readiness_all_qualified_synthetic_logic() -> None:
    rows = [
        {
            "arm": arm,
            "live_producer_2026_27": True,
            "source_rights": {"permitted_live_private": True},
            "producer_blocker": {"owner_module": "mod.x", "missing_piece": ""},
        }
        for arm in q.ARMS
    ]
    attempts = {
        arm: {
            "clean_build": {"status": "success"},
            # Failing next-day load must NOT gate: it is adapter-load evidence only.
            "next_day_adapter_load": {"adapter_load_status": "failure", "readiness_gate": False},
        }
        for arm in q.ARMS
    }
    ei = {"equivalent_to_frozen_pin": True, "fields_match": True}
    verdicts = live.readiness_verdicts(
        rows, attempts, ei, {"within_all_budgets": True}, grader_pass=True
    )
    assert all(row["verdict"] == "qualified" for row in verdicts.values())
    assert live.overall_verdict(verdicts)["full_reference_qualified"] is True


def test_evidence_write_refuse_overwrite_and_inside_repo(tmp_path: Path) -> None:
    payload = {"version": live.VERSION, "issue": live.ISSUE, "x": 1}
    out = tmp_path / "evidence.json"
    live.write_evidence(payload, out)
    loaded = live.read_evidence(out)
    assert loaded["x"] == 1
    with pytest.raises(ValueError, match="Refusing to overwrite"):
        live.write_evidence(payload, out)
    inside = RESEARCH.parent.parent / "live-qualification-inside.json"
    assert not inside.exists()
    with pytest.raises(ValueError, match="outside the repository"):
        live.write_evidence(payload, inside)
    assert not inside.exists()
    tampered = json.loads(out.read_text())
    tampered["x"] = 2
    tampered_path = tmp_path / "tampered.json"
    tampered_path.write_text(json.dumps(tampered))
    with pytest.raises(ValueError, match="canonical digest"):
        live.read_evidence(tampered_path)


def test_m96_archive_origin_sourced_from_file(tmp_path: Path) -> None:
    archive = {
        "version": "m9-darko-dpm-validation-v2",
        "protocol": {"final_target_origin": "contiguous@2020-01-01"},
    }
    path = tmp_path / "archive.json"
    path.write_text(json.dumps(archive))
    origin, version = live.m96_archive_origin_and_version(path)
    assert origin == "contiguous@2020-01-01"
    assert version == "m9-darko-dpm-validation-v2"
    # Changing the archive value changes the frozen payload fed to the equivalence test.
    payload = live.frozen_ei_payload(
        _addendum_config(),
        addendum_sha256="a" * 64,
        spm_manifest_sha256="b" * 64,
        spm_origin=origin,
        version_label=f"m9.6-archive:{version}",
    )
    assert payload["spm_origin"] == "contiguous@2020-01-01"
    result = live.ei_equivalence(payload, [_refresh_manifest()], FROZEN_EI_PIN)
    rows = {row["field"]: row for row in result["diff_table"]}
    assert rows["spm_origin"]["status"] == "mismatch"
    assert rows["spm_origin"]["frozen_value"] == "contiguous@2020-01-01"
    with pytest.raises(ValueError, match="frozen pin"):
        live.m96_archive_origin_and_version(path, "0" * 64)


def test_ei_parity_gaps_reflect_live_writer() -> None:
    inventory = q.build_arm_inventory(_freeze(), _report())
    rows = live.build_live_inventory(inventory, _coverage())
    ei = next(row for row in rows if row["arm"] == "ei_daily")
    joined = " ".join(ei["parity_gaps"])
    assert "live #304 ratings.csv writer exists" in joined
    assert "live 2026 origins exist" in joined
    assert "live writer absent" not in joined
    assert "no season-2026 rows" not in joined
    arc = next(row for row in rows if row["arm"] == "arc")
    assert any("no season-2026 rows" in gap for gap in arc["parity_gaps"])


def test_independent_input_pin_matches_writer_for_all_15_games() -> None:
    from datetime import UTC, datetime

    from bil.evaluation.m12_delivery import input_pin as writer_input_pin
    from bil.evaluation.m12_rehearsal import controls_for, slate

    plan = slate(datetime(2026, 12, 2, 23, 0, tzinfo=UTC))
    assert len(plan.games) == 15
    for game in plan.games:
        snapshot, forecast = controls_for(game)
        assert live.independent_input_pin(snapshot, forecast) == writer_input_pin(
            game, snapshot, forecast
        ), game.game_id


def test_recover_by_slot_after_lost_caller_receipt(tmp_path: Path) -> None:
    from dataclasses import replace as dc_replace
    from datetime import UTC, datetime, timedelta

    from bil.evaluation.m12_delivery import Evidence, counts, make_bundle, read_delivery
    from bil.evaluation.m12_rehearsal import candidate, controls_for, slate
    from bil.evaluation.m12_witness import initialize, recover, submit

    root = tmp_path / "witness"
    public = initialize(root)
    start = datetime.now(UTC) + timedelta(seconds=2)
    plan = slate(start, size=2)
    denominator = submit(root, "denominator", plan.payload())
    measurements = max(0.0, (start - datetime.now(UTC)).total_seconds())
    import time as _time

    _time.sleep(measurements)
    deliveries: dict[str, list[bytes]] = {}
    evidence: dict[str, Evidence] = {}
    for game in plan.games:
        snapshot, projection = controls_for(game)
        projection = dc_replace(projection, generated_at=datetime.now(UTC))
        payload = make_bundle(plan, denominator, game, snapshot, projection, candidate(projection))
        deliveries[game.game_id] = [submit(root, game.game_id, payload)]
        evidence[game.game_id] = Evidence(
            game,
            live.independent_input_pin(snapshot, projection),
            game.scheduled_tip + timedelta(minutes=7),
        )
    # Caller loses the sealed bytes entirely; recover by slot from the witness.
    lost_key = plan.games[0].game_id
    original = deliveries[lost_key][0]
    del deliveries[lost_key]
    assert counts(read_delivery(public, plan, denominator, deliveries, evidence)) == {
        "missing": 1,
        "admitted": 1,
    }
    recovered = recover(root, public, lost_key)
    assert recovered == original
    deliveries[lost_key] = [recovered]
    assert counts(read_delivery(public, plan, denominator, deliveries, evidence)) == {"admitted": 2}


def test_valid_correction_admitted_and_recoverable(tmp_path: Path) -> None:
    # Deterministic #540 clock pattern (as in tests/test_m12_delivery.py): a valid
    # same-ID correction known before both origins is admitted, and the sealed bytes
    # are recoverable by slot after the caller drops them.
    from dataclasses import replace as dc_replace
    from datetime import UTC, datetime, timedelta
    from unittest.mock import patch

    from bil.evaluation import m12_witness as witness
    from bil.evaluation.m12_delivery import Evidence, make_bundle, read_delivery
    from bil.evaluation.m12_rehearsal import candidate, controls_for, slate

    start = datetime(2026, 12, 2, 23, 0, tzinfo=UTC)
    plan = slate(start, size=1)
    game = plan.games[0]
    root = tmp_path / "witness"
    public = witness.initialize(root)

    def seal(_root: Path, slot: str, payload: bytes, at: datetime) -> bytes:
        with patch.object(witness, "datetime") as clock:
            clock.now.return_value = at
            return witness._accept(root, slot, payload)

    denominator = seal(root, "denominator", plan.payload(), start - timedelta(hours=1))
    corrected = dc_replace(
        game,
        scheduled_tip=game.scheduled_tip + timedelta(minutes=10),
        schedule_sha256="d" * 64,
        schedule_available_at=start - timedelta(minutes=10),
    )
    generated = start + timedelta(minutes=10)
    snapshot, control = controls_for(corrected)
    payload = make_bundle(
        plan,
        denominator,
        corrected,
        snapshot,
        dc_replace(control, generated_at=generated),
        candidate(control),
    )
    raw = seal(root, game.game_id, payload, generated)
    evidence = Evidence(
        corrected,
        live.independent_input_pin(snapshot, control),
        game.scheduled_tip + timedelta(minutes=17),
    )
    result = read_delivery(
        public, plan, denominator, {game.game_id: [raw]}, {game.game_id: evidence}
    )
    assert result[game.game_id].reason == "admitted"
    assert witness.recover(root, public, game.game_id) == raw


def test_import_is_filesystem_free_from_empty_cwd(tmp_path: Path) -> None:
    src = Path(__file__).resolve().parents[1] / "src"
    env = {**os.environ, "PYTHONPATH": str(src)}
    proc = subprocess.run(
        [sys.executable, "-c", "import bil.evaluation.m12_live_qualification; print('ok')"],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert "ok" in proc.stdout
