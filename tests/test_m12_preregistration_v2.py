"""Issue #680 preregistration v2 fixtures (synthetic only; no real data files)."""

from __future__ import annotations

import hashlib
import json
import math
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from statistics import NormalDist
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from bil.evaluation import m12_preregistration_v2 as mp

ET = ZoneInfo("America/New_York")
Z975 = NormalDist().inv_cdf(0.975)
Z80 = NormalDist().inv_cdf(0.80)
FAKE_SHA = "a" * 64
HISTORICAL_696 = "17443834f95ecbd7788bc1707867ab7984809e606a5fea485a964a9c8e79ed9c"
CANDIDATE_697 = "20ff359459530aef0291ab6ec83b01edfd221f4dce4c671ee4d3e15885229d48"
NOW = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)
FIRST_TIP = datetime(2027, 1, 1, 17, 0, tzinfo=ET)


def _phi(x: float) -> float:
    return NormalDist().cdf(x)


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _verdict(**overrides: Any) -> dict[str, Any]:
    verdict: dict[str, Any] = {
        "dev_gate_passed": True,
        "core_config_sha256": "b" * 64,
        "game_config_sha256": "c" * 64,
        "ratings_sha256": "d" * 64,
        "evidence_paths": ["evidence/dev-gate.json"],
    }
    verdict.update(overrides)
    return verdict


BASE_SIGNED = datetime(2026, 12, 15, 6, 18, 45, tzinfo=UTC)


def _denominator(window_count: int = 725) -> dict[str, Any]:
    return {
        "label": "synthetic",
        "pin_kind": "synthetic",
        "pin_sha256": "a" * 64,
        "schedule_sha256": "b" * 64,
        "window_count": window_count,
        "nonempty_weeks": 15,
        "first_tip": FIRST_TIP.isoformat(),
        "signed_at": BASE_SIGNED.isoformat(),
        "tsa_id": "freetsa",
    }


def _repin_record(**overrides: Any) -> dict[str, Any]:
    record: dict[str, Any] = {
        "pin_kind": "enrollment_eve",
        "pinned_at_utc": "2026-12-31T15:00:00+00:00",
        "signed_at": "2026-12-31T15:05:00+00:00",
        "tsa_id": "freetsa",
        "receipt_verified": True,
        "pin_sha256": "c" * 64,
        "schedule_sha256": "d" * 64,
        "window_count": 725,
        "nonempty_weeks": 15,
        "first_tip": FIRST_TIP.isoformat(),
    }
    record.update(overrides)
    return record


def _freeze(**overrides: Any) -> dict[str, Any]:
    kwargs: dict[str, Any] = {
        "now": NOW,
        "epm_v2_digest": CANDIDATE_697,
        "epm_final_digest": None,
        "denominator": _denominator(),
        "baseline_denominator": _denominator(),
        "repin_record": _repin_record(),
        "first_tip": FIRST_TIP,
        "module_sha256": "e" * 64,
    }
    kwargs.update(overrides)
    return mp.build_freeze_manifest(**kwargs)


# --- registered constants -------------------------------------------------------


def test_window_and_gates_registered() -> None:
    assert mp.WINDOW_START == date(2027, 1, 1)
    assert mp.WINDOW_START.weekday() == 4  # Friday (New Year's Day 2027)
    assert mp.WINDOW_END.weekday() == 6  # Sunday
    assert mp.WINDOW_WEEKS == 15
    assert mp.MIN_NONEMPTY_WEEKS_V2 == 13
    assert mp.MIN_PAIRED_GAMES == 500
    assert mp.DENOMINATOR_2026_12_14_WINDOW_COUNT == 725
    assert mp.OVERLAP_44 == {
        "trial": "#44",
        "overlap_start": "2027-01-01",
        "overlap_end": "2027-01-15",
    }
    assert mp.REPIN_EARLIEST == datetime(2026, 12, 29, tzinfo=ET)
    assert mp.LAST_INSPECTED_GAME_DATE == "2026-12-14"


def test_lean_identity_constants() -> None:
    from bil.evaluation.m12_qualify import EI_REFRESH_CONFIG_ID_PIN

    assert mp.LEAN_ARMS == ("ei_daily", "darko_dpm", "epm_v2")  # must equal #679 LEAN_ARMS
    assert mp.EI_DAILY_DIGEST == EI_REFRESH_CONFIG_ID_PIN
    assert mp.EI_DAILY_DIGEST.startswith("d68bcb1c")
    assert mp.DARKO_DPM_DIGEST.startswith("7771916d6104")
    assert mp.EPM_V2_DIGEST is None  # NOT FINAL; required per-freeze parameter


# --- power: hand-computed known values -----------------------------------------


def test_adopted_anchor_sd_hand_derived() -> None:
    # #570 pooled-Gold: width/(2*z) * 2*RMSE*sqrt(n), the #572 delta method by hand.
    width = 0.23775875383873787 - 0.0790816409796614
    expected = (width / (2 * Z975)) * 2 * 13.934452356396376 * math.sqrt(2455)
    assert mp.ADOPTED_SD_D == pytest.approx(expected, rel=1e-12)
    assert mp.ADOPTED_SD_D == pytest.approx(55.896144, abs=1e-5)
    assert mp.BINDING_ANCHOR_NAME == "adopted_572_pooled_gold"  # 55.896 > darko 54.704


def test_se_and_mde_hand_values() -> None:
    sd, rmse, n = 55.89614438425411, 13.934452356396376, 500
    se_expected = sd / (2 * rmse * math.sqrt(n))
    assert mp.se_delta_rmse(sd, rmse, n) == pytest.approx(se_expected, rel=1e-12)
    assert se_expected == pytest.approx(0.089697, abs=1e-5)
    assert mp.mde_ci_only(sd, rmse, n) == pytest.approx((Z975 + Z80) * se_expected, rel=1e-9)
    # gate at n=500 is interval-dominated: 1.96*SE = 0.1758 > max(0.05, 0.1393)
    gate = max(0.05, 0.01 * rmse, Z975 * se_expected)
    assert mp.gate_threshold(rmse, se_expected) == pytest.approx(gate, rel=1e-12)
    assert mp.mde_joint_gate(sd, rmse, n) == pytest.approx(gate + Z80 * se_expected, rel=1e-9)
    assert mp.power_joint_gate(mp.mde_joint_gate(sd, rmse, n), se_expected, rmse) == pytest.approx(
        0.80, abs=1e-9
    )
    assert mp.power_ci_only(0.0, se_expected) == pytest.approx(0.025, abs=1e-9)
    assert mp.power_ci_only(mp.mde_ci_only(sd, rmse, n), se_expected) == pytest.approx(
        0.80, abs=1e-9
    )
    with pytest.raises(ValueError):
        mp.se_delta_rmse(0.0, rmse, n)
    with pytest.raises(ValueError):
        mp.se_delta_rmse(sd, rmse, 0)


def test_required_games_crosscheck_1627() -> None:
    sd, rmse, effect = 55.89614438425411, 13.934452356396376, 0.01 * 13.934452356396376
    expected = math.ceil(((Z975 + Z80) * sd / (2 * rmse * effect)) ** 2)
    assert expected == 1627  # #572 published required games at 1% for the adopted anchor
    table = mp.build_power_table(725)
    adopted = next(a for a in table["anchors"] if a["binding"])
    row725 = next(r for r in adopted["by_n"] if r["n_games"] == 725)
    assert row725["required_games_ci_only_at_1pct"] == 1627
    assert row725["se_delta_rmse"] == pytest.approx(sd / (2 * rmse * math.sqrt(725)), rel=1e-9)
    # power at the 1% effect is below 80% on the pinned window (honesty anchor)
    eff1 = next(e for e in row725["effects"] if e["effect_label"] == "one_percent_relative")
    assert eff1["effect_points"] == pytest.approx(0.139345, abs=1e-6)
    assert eff1["power_joint_gate_one_control"] == pytest.approx(
        _phi((eff1["effect_points"] - row725["gate_g_points"]) / row725["se_delta_rmse"]), rel=1e-9
    )
    assert eff1["power_joint_gate_one_control"] < 0.80
    darko = next(a for a in table["anchors"] if a["anchor"] == "empirical_darko_649")
    assert darko["sd_paired_sqerr_diff"] == 54.704
    assert not darko["binding"]


def test_minutes_power_hand_values() -> None:
    se_dev = (-0.9957 - (-1.6321)) / (2 * Z975)
    assert mp.minutes_se_dev() == pytest.approx(se_dev, rel=1e-12)
    assert mp.minutes_se_at(500) == pytest.approx(se_dev * math.sqrt(26 / 500), rel=1e-12)
    table = mp.build_minutes_power(725)
    row = next(r for r in table["by_n"] if r["n_games"] == 725)
    assert row["mde80_ci_only_min_per_game"] == pytest.approx(
        (Z975 + Z80) * se_dev * math.sqrt(26 / 725), rel=1e-9
    )
    assert row["mde80_ci_only_min_per_game"] == pytest.approx(0.0861, abs=5e-4)
    eff = next(e for e in row["effects"] if e["effect_min_per_game"] == 0.25)
    assert eff["power_ci_only"] > 0.999


def test_logloss_safeguard_only() -> None:
    block = mp.logloss_power_block()
    assert block["status"] == "safeguard_only_not_powered"
    assert "ROOT/data/processed" in block["reason"]


# --- gates: floors, demotion, zero-control no-go, intersection-union ------------


def test_control_retention_floor_and_demotion() -> None:
    full = {arm: 725 for arm in mp.LEAN_ARMS}
    ret = mp.control_retention(full, 725)
    assert ret["retained_primary_controls"] == list(mp.LEAN_ARMS)
    assert not ret["zero_primary_controls"]
    # 688/725 = 94.90% < 95% floor -> demoted; 689/725 = 95.03% >= 95% -> primary
    ret2 = mp.control_retention({"ei_daily": 688, "darko_dpm": 689, "epm_v2": 725}, 725)
    assert ret2["arms"]["ei_daily"]["disposition"] == "diagnostic_demoted_below_floor"
    assert ret2["retained_primary_controls"] == ["darko_dpm", "epm_v2"]
    with pytest.raises(ValueError):
        mp.control_retention({"xpm": 10}, 725)
    with pytest.raises(ValueError):
        mp.control_retention({"ei_daily": 726}, 725)


def test_zero_controls_is_no_claim() -> None:
    ret = mp.control_retention({arm: 100 for arm in mp.LEAN_ARMS}, 725)
    assert ret["zero_primary_controls"]
    assert ret["readiness"] == "no_claim_zero_primary_controls"
    gates = mp.evaluate_gates(
        n_nonempty_weeks=15,
        n_paired_scored=725,
        denominator=725,
        coverage_by_arm={arm: 100 for arm in mp.LEAN_ARMS},
    )
    assert gates["gates"]["has_primary_control"] is False
    assert gates["all_gates_pass"] is False


def test_evaluate_gates_boundaries() -> None:
    full = {arm: 725 for arm in mp.LEAN_ARMS}
    ok = mp.evaluate_gates(
        n_nonempty_weeks=13, n_paired_scored=689, denominator=725, coverage_by_arm=full
    )
    assert ok["all_gates_pass"] is True
    assert ok["paired_fraction"] == pytest.approx(689 / 725)
    short_weeks = mp.evaluate_gates(
        n_nonempty_weeks=12, n_paired_scored=725, denominator=725, coverage_by_arm=full
    )
    assert short_weeks["gates"]["nonempty_weeks_ge_13"] is False
    few_games = mp.evaluate_gates(
        n_nonempty_weeks=15, n_paired_scored=499, denominator=725, coverage_by_arm=full
    )
    assert few_games["gates"]["paired_games_ge_500"] is False
    low_frac = mp.evaluate_gates(
        n_nonempty_weeks=15, n_paired_scored=688, denominator=725, coverage_by_arm=full
    )
    assert low_frac["gates"]["paired_fraction_ge_95pct"] is False


def test_intersection_union_all_controls() -> None:
    assert mp.challenger_passes_all_controls({"ei_daily": True, "darko_dpm": True})
    assert not mp.challenger_passes_all_controls({"ei_daily": True, "darko_dpm": False})
    assert not mp.challenger_passes_all_controls({})
    # N3: an omitted retained control fails closed when the retained list is given
    retained = ["ei_daily", "darko_dpm", "epm_v2"]
    assert mp.challenger_passes_all_controls(
        {"ei_daily": True, "darko_dpm": True, "epm_v2": True}, retained
    )
    assert not mp.challenger_passes_all_controls({"ei_daily": True, "darko_dpm": True}, retained)


def test_gate_helper_consistency_n3() -> None:
    with pytest.raises(ValueError):  # non-integer sealed count must not truncate
        mp.control_retention({"ei_daily": 725.9}, 725)  # type: ignore[dict-item]
    with pytest.raises(ValueError):  # paired count above retained-arm intersection cap
        mp.evaluate_gates(
            n_nonempty_weeks=15,
            n_paired_scored=725,
            denominator=725,
            coverage_by_arm={"ei_daily": 710, "darko_dpm": 700, "epm_v2": 725},
        )


# --- challenger verdict validation ----------------------------------------------


def test_verdict_validation_fail_closed() -> None:
    assert mp.validate_challenger_verdict(_verdict())["dev_gate_passed"] is True
    assert mp.scope_from_verdict(mp.validate_challenger_verdict(_verdict())) == (
        "challenger_vs_lean_controls"
    )
    failed = mp.validate_challenger_verdict(
        _verdict(
            dev_gate_passed=False,
            core_config_sha256=None,
            game_config_sha256=None,
            ratings_sha256=None,
            evidence_paths=[],
        )
    )
    assert mp.scope_from_verdict(failed) == "controls_only_diagnostic"
    assert mp.scope_from_verdict(None) == "controls_only_diagnostic"
    with pytest.raises(ValueError):
        mp.validate_challenger_verdict(_verdict(core_config_sha256=None))  # passed but missing hash
    with pytest.raises(ValueError):
        mp.validate_challenger_verdict(_verdict(evidence_paths=[]))
    with pytest.raises(ValueError):
        mp.validate_challenger_verdict(_verdict(extra_field=1))
    with pytest.raises(ValueError):
        mp.validate_challenger_verdict(_verdict(dev_gate_passed=1))
    with pytest.raises(ValueError):
        mp.validate_challenger_verdict(_verdict(game_config_sha256="xyz"))
    with pytest.raises(ValueError):
        mp.validate_challenger_verdict("not-a-map")


# --- market diagnostic math + field rejection -----------------------------------


def test_market_diagnostic_math() -> None:
    assert mp.market_margin_forecast(-3.5, "details") == 3.5
    assert mp.market_margin_forecast(-3.5, "unavailable") is None
    assert mp.market_margin_forecast(None, "details") is None
    assert mp.american_implied_prob(-200) == pytest.approx(200 / 300)
    assert mp.american_implied_prob(170) == pytest.approx(100 / 270)
    # -200/+170 devig: (2/3) / (2/3 + 10/27) = 18/28
    assert mp.devig_home_prob(-200, 170) == pytest.approx(18 / 28)
    assert mp.devig_home_prob(-110, -110) == pytest.approx(0.5)
    with pytest.raises(ValueError):
        mp.american_implied_prob(0)


def test_market_fields_rejected_from_forecasts() -> None:
    assert mp.validate_no_market_fields(["margin_pred", "win_prob"]) == ("margin_pred", "win_prob")
    assert mp.validate_no_market_fields(
        ["baseline_margin", "home_team_id", "projected_minutes"]
    ) == (
        "baseline_margin",
        "home_team_id",
        "projected_minutes",
    )
    for bad in (["closing_spread"], ["home_spread"], ["moneyline_home"], ["market_odds"]):
        with pytest.raises(ValueError):
            mp.validate_no_market_fields(bad)
    # B6 normalization bypasses from review r1 must now be rejected
    for renamed in (
        ["homeSpread"],
        ["home_spread_pts"],
        ["my_spread_home"],
        ["overUnder"],
        ["xespn_event_id"],
        ["captured_at_x"],
        ["provider_name"],
        ["closing_line"],
        ["ml_home"],
        ["HomeSpread"],
        ["ML"],
        ["mL"],
    ):
        with pytest.raises(ValueError):
            mp.validate_no_market_fields(renamed)
    with pytest.raises(ValueError):
        mp.validate_features(["closing_spread_feature"])  # imported #572 rejection list
    source = Path(mp.__file__).read_text(encoding="utf-8")
    assert "from bil.data.market_eval" not in source
    assert "import bil.data.market_eval" not in source


# --- schedule window/diff (pure) --------------------------------------------------


def _rows() -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for i in range(15):
        day = mp.WINDOW_START + timedelta(days=7 * i)
        rows.append(
            {
                "game_id": f"0022600{i:03d}",
                "game_date": day,
                "start_time": datetime(day.year, day.month, day.day, 17, 0, tzinfo=ET),
                "home_team_id": "1610612738",
                "away_team_id": "1610612739",
                "neutral_site": False,
            }
        )
    rows.append(  # playoff prefix inside window: excluded
        {
            "game_id": "0042600001",
            "game_date": date(2027, 2, 1),
            "start_time": datetime(2027, 2, 1, 19, 0, tzinfo=ET),
            "home_team_id": "1610612738",
            "away_team_id": "1610612739",
            "neutral_site": False,
        }
    )
    rows.append(  # before window: excluded
        {
            "game_id": "0022600001",
            "game_date": date(2026, 12, 31),
            "start_time": datetime(2026, 12, 31, 19, 0, tzinfo=ET),
            "home_team_id": "1610612738",
            "away_team_id": "1610612739",
            "neutral_site": False,
        }
    )
    return rows


def test_window_filter_and_weeks() -> None:
    games = mp.window_games(_rows())
    assert len(games) == 15
    assert mp.nonempty_week_count(_rows()) == 15
    assert mp.first_window_tip(_rows()) == FIRST_TIP


def test_diff_schedules_detects_changes() -> None:
    old = _rows()
    new = [dict(r) for r in old]
    new[0]["home_team_id"] = "1610612740"  # orientation change
    new.append(  # rescheduled into window
        {
            "game_id": "0022699999",
            "game_date": date(2027, 3, 3),
            "start_time": datetime(2027, 3, 3, 19, 0, tzinfo=ET),
            "home_team_id": "1610612738",
            "away_team_id": "1610612739",
            "neutral_site": False,
        }
    )
    diff = mp.diff_schedules(old, new)
    assert diff["only_in_new"] == ["0022699999"]
    assert diff["changed"][0]["game_id"] == "0022600000"
    assert "home_team_id" in diff["changed"][0]["fields"]
    assert mp.diff_schedules(old, old)["window_identical"] is True


# --- freeze builder: status/scope/refusals ----------------------------------------


def test_freeze_enrollable_with_repin_and_passed_verdict() -> None:
    sealed = mp.seal_freeze_manifest(
        _freeze(
            epm_v2_digest="f" * 64,
            epm_final_digest="f" * 64,
            challenger_verdict=_verdict(),
            verdict_file_sha256="f" * 64,
            now=datetime(2026, 12, 31, 16, 0, tzinfo=UTC),
        )
    )
    assert sealed["status"] == "enrollable"
    assert sealed["scope"] == "challenger_vs_lean_controls"
    assert sealed["challenger"]["verdict"]["ratings_sha256"] == "d" * 64
    result = mp.verify_freeze_manifest(
        sealed,
        current_module_sha256="e" * 64,
        effective_denominator=_denominator(),
        baseline_denominator=_denominator(),
        epm_final_digest="f" * 64,
        tsa_signed_at=datetime(2026, 12, 31, 16, 1, tzinfo=UTC),
        tsa_id="freetsa",
        expected_verdict_file_sha256="f" * 64,
        disk_repin_record=_repin_record(),
    )
    assert result["status"] == "enrollable"


def test_freeze_controls_only_scope_and_dry_run_label() -> None:
    sealed = mp.seal_freeze_manifest(_freeze(repin_record=None, allow_missing_repin=True))
    assert sealed["status"] == "dry_run_not_enrollable"
    assert sealed["scope"] == "controls_only_diagnostic"
    failed = mp.seal_freeze_manifest(
        _freeze(
            repin_record=None,
            allow_missing_repin=True,
            challenger_verdict=_verdict(
                dev_gate_passed=False,
                core_config_sha256=None,
                game_config_sha256=None,
                ratings_sha256=None,
            ),
        )
    )
    assert failed["scope"] == "controls_only_diagnostic"


def test_freeze_refusals() -> None:
    # Enrollable-intent defaults: valid re-pin but NO final epm digest (module
    # unavailable on this branch) must refuse (B4 regression).
    with pytest.raises(mp.FreezeRefused):
        _freeze()
    with pytest.raises(mp.FreezeRefused):  # made-up digest is not final either
        _freeze(epm_v2_digest="f" * 64)
    with pytest.raises(mp.FreezeRefused):  # missing re-pin
        _freeze(repin_record=None, allow_missing_repin=False)
    with pytest.raises(mp.FreezeRefused):  # at first tip exactly
        _freeze(now=FIRST_TIP.astimezone(UTC), epm_v2_digest="f" * 64, epm_final_digest="f" * 64)
    with pytest.raises(mp.FreezeRefused):  # after first tip
        _freeze(
            now=FIRST_TIP.astimezone(UTC) + timedelta(minutes=1),
            epm_v2_digest="f" * 64,
            epm_final_digest="f" * 64,
        )
    with pytest.raises(mp.FreezeRefused):  # placeholder cannot enroll
        _freeze(epm_v2_digest="PENDING-calendar-fix")
    # B3 re-pin record attacks (each must refuse even with a final digest)
    final = {"epm_v2_digest": "f" * 64, "epm_final_digest": "f" * 64}
    for bad in (
        _repin_record(pin_kind="baseline_pin"),
        _repin_record(pinned_at_utc="2026-12-15T15:00:00+00:00"),
        _repin_record(pinned_at_utc="2026-12-28T23:59:59-05:00"),  # 1s before REPIN_EARLIEST
        _repin_record(signed_at=BASE_SIGNED.isoformat()),  # not after baseline
        _repin_record(signed_at="2027-01-01T17:00:00-05:00"),  # at first tip
        _repin_record(pin_sha256="a" * 64),  # equals baseline pin sha
        _repin_record(receipt_verified=False),
    ):
        with pytest.raises(mp.FreezeRefused):
            _freeze(repin_record=bad, **final)
    # exact REPIN_EARLIEST boundary (2026-12-29 00:00 ET) is accepted
    at_earliest = _freeze(
        repin_record=_repin_record(
            pinned_at_utc="2026-12-29T00:00:00-05:00",
            signed_at="2026-12-29T00:01:00-05:00",
        ),
        now=datetime(2026, 12, 29, 0, 2, tzinfo=ET),
        **final,
    )
    assert at_earliest["status"] == "enrollable"
    with pytest.raises(ValueError):  # naive clock
        _freeze(now=datetime(2026, 12, 15, 12, 0), repin_record=None, allow_missing_repin=True)
    with pytest.raises(ValueError):  # malformed verdict fails closed
        _freeze(challenger_verdict=_verdict(core_config_sha256=None))
    with pytest.raises(ValueError):  # malformed digest
        _freeze(epm_v2_digest="not-a-digest")
    # one minute before the tip with valid re-pin + final digest still freezes
    ok = _freeze(now=FIRST_TIP.astimezone(UTC) - timedelta(minutes=1), **final)
    assert ok["status"] == "enrollable"


def test_epm_digest_classification(tmp_path: Path) -> None:
    # #697: the ADR-0081 digest is the current candidate; the #696 value is
    # historical/superseded and neither is final without recomputation.
    assert mp.epm_digest_classification(CANDIDATE_697)["kind"] == "candidate_697_registered_adr0081"
    assert mp.epm_digest_classification(CANDIDATE_697)["final"] is False
    assert mp.epm_digest_classification(mp.EPM_V2_DIGEST_697_CANDIDATE)["kind"] == (
        "candidate_697_registered_adr0081"
    )
    assert mp.epm_digest_classification(HISTORICAL_696)["kind"] == (
        "candidate_696_superseded_historical"
    )
    assert (
        mp.epm_digest_classification(HISTORICAL_696, final_digest=CANDIDATE_697)["final"] is False
    )
    recomputed = mp.epm_digest_classification(CANDIDATE_697, final_digest=CANDIDATE_697)
    assert recomputed["kind"] == "final_registered_recomputed" and recomputed["final"] is True
    assert mp.epm_digest_classification("PENDING-x")["kind"] == "placeholder"
    assert mp.epm_digest_classification(mp.EPM_V2_DIGEST_679_CANDIDATE)["kind"] == (
        "candidate_679_superseded_provisional"
    )
    # B4: only equality with the recomputed final digest is final
    final = mp.epm_digest_classification("f" * 64, final_digest="f" * 64)
    assert final["kind"] == "final_registered_recomputed" and final["final"] is True
    assert mp.epm_digest_classification(CANDIDATE_697, final_digest="f" * 64)["final"] is False
    # Empty repo root lacks freeze/data inputs -> fail-closed None
    assert mp.recompute_epm_final_digest(repo_root=tmp_path) is None
    with pytest.raises(ValueError):
        mp.epm_digest_classification("nope")


def _verify_kwargs(**overrides: Any) -> dict[str, Any]:
    kwargs: dict[str, Any] = {
        "current_module_sha256": "e" * 64,
        "effective_denominator": _denominator(),
        "baseline_denominator": _denominator(),
        "epm_final_digest": None,
        "tsa_signed_at": NOW + timedelta(minutes=1),
        "tsa_id": "freetsa",
    }
    kwargs.update(overrides)
    return kwargs


def test_b7_forged_enrollable_needs_disk_repin() -> None:
    # Reviewer r2 attack, unmasked by the epm gate: a builder-produced
    # enrollable manifest carrying a fabricated (but valid-looking) re-pin
    # record, with the final digest supplied to verify. Verify must fail
    # without the disk-loaded record and with a mismatching one (B7); only a
    # matching disk record passes the pure layer.
    forged = mp.seal_freeze_manifest(
        _freeze(
            epm_v2_digest="f" * 64,
            epm_final_digest="f" * 64,
            now=datetime(2026, 12, 31, 16, 0, tzinfo=UTC),
        )
    )
    assert forged["status"] == "enrollable"
    kwargs = _verify_kwargs(
        epm_final_digest="f" * 64,
        tsa_signed_at=datetime(2026, 12, 31, 16, 5, tzinfo=UTC),
    )
    with pytest.raises(ValueError):  # no disk re-pin record supplied
        mp.verify_freeze_manifest(forged, **kwargs)
    with pytest.raises(ValueError):  # mismatching disk record (pin hash)
        mp.verify_freeze_manifest(
            forged, disk_repin_record=_repin_record(pin_sha256="0" * 64), **kwargs
        )
    with pytest.raises(ValueError):  # disk record signed after created_at (chronology)
        mp.verify_freeze_manifest(
            forged,
            disk_repin_record=_repin_record(signed_at="2026-12-31T17:00:00+00:00"),
            **kwargs,
        )
    ok = mp.verify_freeze_manifest(forged, disk_repin_record=_repin_record(), **kwargs)
    assert ok["status"] == "enrollable"
    # Builder-side chronology: freeze before the re-pin was signed is refused
    with pytest.raises(mp.FreezeRefused):
        _freeze(
            epm_v2_digest="f" * 64,
            epm_final_digest="f" * 64,
            now=datetime(2026, 12, 31, 14, 0, tzinfo=UTC),
        )


def test_verify_detects_tampering() -> None:
    import copy

    sealed = mp.seal_freeze_manifest(_freeze(repin_record=None, allow_missing_repin=True))
    assert mp.verify_freeze_manifest(sealed, **_verify_kwargs())["status"] == (
        "dry_run_not_enrollable"
    )
    # without disk-loaded denominator summaries verify fails closed (B1)
    with pytest.raises(ValueError):
        mp.verify_freeze_manifest(sealed)
    with pytest.raises(ValueError):
        mp.verify_freeze_manifest(sealed, current_module_sha256="e" * 64)

    def resealed(**mutate: Any) -> dict[str, Any]:
        payload = copy.deepcopy(sealed)
        for key, value in mutate.items():
            payload[key] = value
        return mp.seal_freeze_manifest(payload)

    # unresealed tamper: canonical digest mismatch
    tampered = dict(sealed)
    tampered["gates"] = {**sealed["gates"], "min_paired_games": 1}
    with pytest.raises(ValueError):
        mp.verify_freeze_manifest(tampered, **_verify_kwargs())
    # resealed tamper attacks (B2): every one must fail the rebuild-compare
    with pytest.raises(ValueError):  # gate drift
        mp.verify_freeze_manifest(
            resealed(gates={**sealed["gates"], "min_paired_games": 1}), **_verify_kwargs()
        )
    bad_safeguards = copy.deepcopy(sealed["primary"])
    bad_safeguards["safeguards"]["max_abs_mean_margin_error_points"] = 50.0
    with pytest.raises(ValueError):
        mp.verify_freeze_manifest(resealed(primary=bad_safeguards), **_verify_kwargs())
    bad_rel = copy.deepcopy(sealed["primary"])
    bad_rel["min_relative_improvement"] = 0.50
    with pytest.raises(ValueError):
        mp.verify_freeze_manifest(resealed(primary=bad_rel), **_verify_kwargs())
    bad_seed = copy.deepcopy(sealed["primary"])
    bad_seed["interval"]["seed"] = 999
    bad_seed["interval"]["draws"] = 10
    with pytest.raises(ValueError):
        mp.verify_freeze_manifest(resealed(primary=bad_seed), **_verify_kwargs())
    with pytest.raises(ValueError):  # created_at after first tip
        mp.verify_freeze_manifest(
            resealed(created_at_utc="2027-01-05T00:00:00+00:00"), **_verify_kwargs()
        )
    with pytest.raises(ValueError):  # first_tip moved
        mp.verify_freeze_manifest(
            resealed(first_enrolled_tip="2027-02-03T19:00:00-05:00"), **_verify_kwargs()
        )
    bad_effective = copy.deepcopy(sealed["denominator"]["effective"])
    bad_effective["pin_sha256"] = "0" * 64
    bad_denominator = {**sealed["denominator"], "effective": bad_effective}
    with pytest.raises(ValueError):  # pin drift vs disk summaries
        mp.verify_freeze_manifest(resealed(denominator=bad_denominator), **_verify_kwargs())
    bad_count = copy.deepcopy(sealed["denominator"]["effective"])
    bad_count["window_count"] = 600
    bad_denominator2 = {**sealed["denominator"], "effective": bad_count}
    with pytest.raises(ValueError):  # window count drift vs disk
        mp.verify_freeze_manifest(resealed(denominator=bad_denominator2), **_verify_kwargs())
    # forged enrollable (review attack): status flip + fabricated valid-looking
    # re-pin block, resealed. Must fail: epm digest is not final (B4) and the
    # rebuild with no allowance rejects it.
    forged_payload = copy.deepcopy(sealed)
    forged_payload["status"] = "enrollable"
    forged_payload["denominator"]["repin"] = {
        "present": True,
        "validated": True,
        "record": _repin_record(),
    }
    forged_payload["denominator"]["repin_present"] = True
    forged = mp.seal_freeze_manifest(forged_payload)
    with pytest.raises(ValueError):
        mp.verify_freeze_manifest(forged, **_verify_kwargs())
    with pytest.raises(ValueError):  # even claiming the candidate as final fails: supplied != final
        mp.verify_freeze_manifest(forged, **_verify_kwargs(epm_final_digest="f" * 64))
    # TSA time-window attacks (B5)
    with pytest.raises(ValueError):  # signed > created + 24h
        mp.verify_freeze_manifest(sealed, **_verify_kwargs(tsa_signed_at=NOW + timedelta(hours=25)))
    with pytest.raises(ValueError):  # signed before created
        mp.verify_freeze_manifest(
            sealed, **_verify_kwargs(tsa_signed_at=NOW - timedelta(minutes=5))
        )
    with pytest.raises(ValueError):  # signed at/after first tip
        mp.verify_freeze_manifest(sealed, **_verify_kwargs(tsa_signed_at=FIRST_TIP.astimezone(UTC)))


# --- CLI with synthetic parquet: exclusive-create, repin, freeze-time refusal ------


def _write_schedule_dir(directory: Path, rows: list[dict[str, Any]]) -> Path:
    duckdb = pytest.importorskip("duckdb")
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "schedule.parquet"
    con = duckdb.connect()
    con.execute(
        "CREATE TABLE s (game_id VARCHAR, game_date DATE, start_time TIMESTAMPTZ, "
        "home_team_id VARCHAR, away_team_id VARCHAR, neutral_site BOOLEAN)"
    )
    con.executemany(
        "INSERT INTO s VALUES (?, ?, ?, ?, ?, ?)",
        [
            (
                r["game_id"],
                r["game_date"],
                r["start_time"],
                r["home_team_id"],
                r["away_team_id"],
                r["neutral_site"],
            )
            for r in rows
        ],
    )
    con.execute("COPY s TO ? (FORMAT PARQUET)", [str(path)])
    con.close()
    pin = {"files": {"schedule.parquet": _sha(path)}}
    (directory / "pin.json").write_text(json.dumps(pin, indent=2, sort_keys=True) + "\n")
    return path


def test_cli_power_freeze_verify_exclusive(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pytest.importorskip("duckdb")
    denom = tmp_path / "denom"
    _write_schedule_dir(denom, _rows())
    assert (
        mp.main(
            [
                "power",
                "--schedule",
                str(denom / "schedule.parquet"),
                "--pin",
                str(denom / "pin.json"),
                "--out-dir",
                str(tmp_path / "power"),
            ]
        )
        == 0
    )
    payload = json.loads((tmp_path / "power" / "power.json").read_text())
    assert payload["power_margin_rmse"]["n_pinned_window"] == 15
    # exclusive-create: second write refused, file unchanged
    before = (tmp_path / "power" / "power.json").read_bytes()
    assert (
        mp.main(
            [
                "power",
                "--schedule",
                str(denom / "schedule.parquet"),
                "--out-dir",
                str(tmp_path / "power"),
            ]
        )
        == 2
    )
    assert (tmp_path / "power" / "power.json").read_bytes() == before

    freeze_args = [
        "freeze",
        "--denominator-dir",
        str(denom),
        "--epm-v2-digest",
        CANDIDATE_697,
        "--allow-missing-repin",
        "--no-tsa",
        "--now",
        "2026-12-15T12:00:00+00:00",
        "--out-dir",
        str(tmp_path / "dry"),
    ]
    assert mp.main(freeze_args) == 0
    manifest = json.loads((tmp_path / "dry" / "manifest.json").read_text())
    assert manifest["status"] == "dry_run_not_enrollable"
    assert manifest["scope"] == "controls_only_diagnostic"
    assert mp.main(freeze_args) == 2  # refuse overwrite
    verify_args = [
        "verify",
        "--manifest",
        str(tmp_path / "dry" / "manifest.json"),
        "--denominator-dir",
        str(denom),
    ]
    # B1: missing RFC3161 receipt must fail closed (nonzero), never skip
    assert mp.main(verify_args) == 2
    assert mp.main([*verify_args, "--receipt", str(tmp_path / "nope.tsr")]) == 2
    # With a (stubbed) verifiable receipt + matching sidecar, verify passes;
    # tampering the sidecar then fails the cross-check.
    import bil.evaluation.rfc3161_receipts as tsa_mod

    signed = NOW + timedelta(minutes=1)
    monkeypatch.setattr(tsa_mod, "verify_receipt", lambda receipt, target: (signed, "freetsa"))
    (tmp_path / "dry" / "manifest.tsr").write_bytes(b"dummy-tsr")
    sidecar_path = tmp_path / "dry" / "freeze-receipt.json"
    sidecar = json.loads(sidecar_path.read_text())
    sidecar["tsa_id"] = "freetsa"
    sidecar["signed_at"] = signed.isoformat()
    sidecar_path.write_text(json.dumps(sidecar, indent=2, sort_keys=True) + "\n")
    assert mp.main(verify_args) == 0
    sidecar["status"] = "enrollable"
    sidecar_path.write_text(json.dumps(sidecar, indent=2, sort_keys=True) + "\n")
    assert mp.main(verify_args) == 2


def test_cli_freeze_refuses_at_and_after_first_tip(tmp_path: Path) -> None:
    pytest.importorskip("duckdb")
    denom = tmp_path / "denom2"
    _write_schedule_dir(denom, _rows())
    for now in (
        "2027-01-01T17:00:00-05:00",
        "2027-01-02T00:00:00-05:00",
        "2026-12-15T12:00:00",  # naive --now must be refused, not coerced (B5)
    ):
        out = tmp_path / f"out-{now[:10]}-{now[11:13]}"
        assert (
            mp.main(
                [
                    "freeze",
                    "--denominator-dir",
                    str(denom),
                    "--epm-v2-digest",
                    CANDIDATE_697,
                    "--allow-missing-repin",
                    "--no-tsa",
                    "--now",
                    now,
                    "--out-dir",
                    str(out),
                ]
            )
            == 2
        )
        assert not (out / "manifest.json").exists()


def test_cli_epm_digest_is_required(tmp_path: Path) -> None:
    pytest.importorskip("duckdb")
    denom = tmp_path / "denom3"
    _write_schedule_dir(denom, _rows())
    with pytest.raises(SystemExit):
        mp.main(
            [
                "freeze",
                "--denominator-dir",
                str(denom),
                "--allow-missing-repin",
                "--no-tsa",
                "--out-dir",
                str(tmp_path / "x"),
            ]
        )


def test_cli_repin_and_check_denominator(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    pytest.importorskip("duckdb")
    denom = tmp_path / "denom4"
    _write_schedule_dir(denom, _rows())
    repin = tmp_path / "repin"
    assert (
        mp.main(
            [
                "repin",
                "--source-dir",
                str(denom),
                "--out-dir",
                str(repin),
                "--no-tsa",
            ]
        )
        == 0
    )
    pin = json.loads((repin / "pin.json").read_text())
    assert pin["pin_kind"] == "enrollment_eve"
    assert pin["counts"]["window_count"] == 15
    assert (
        mp.main(
            [
                "repin",
                "--source-dir",
                str(denom),
                "--out-dir",
                str(repin),
                "--no-tsa",
            ]
        )
        == 2
    )  # existing dir refused
    capsys.readouterr()  # drain repin stdout
    assert (
        mp.main(
            [
                "check-denominator",
                "--old-dir",
                str(denom),
                "--new-dir",
                str(repin),
            ]
        )
        == 0
    )
    out = json.loads(capsys.readouterr().out)
    assert out["diff"]["window_identical"] is True


def test_cli_refuses_repo_output(tmp_path: Path) -> None:
    pytest.importorskip("duckdb")
    denom = tmp_path / "denom5"
    _write_schedule_dir(denom, _rows())
    # Layout-independent: CI installs the package outside the checkout, so build a
    # fake repo root (pyproject.toml + src/bil) and target an output inside it.
    fake_repo = tmp_path / "fake-repo"
    (fake_repo / "src" / "bil").mkdir(parents=True)
    (fake_repo / "pyproject.toml").write_text("[project]\nname = 'x'\n")
    repo_out = fake_repo / "tmp-out-680-should-not-exist"
    assert (
        mp.main(
            [
                "freeze",
                "--denominator-dir",
                str(denom),
                "--epm-v2-digest",
                CANDIDATE_697,
                "--allow-missing-repin",
                "--no-tsa",
                "--now",
                "2026-12-15T12:00:00+00:00",
                "--out-dir",
                str(repo_out),
            ]
        )
        == 2
    )
    assert not repo_out.exists()


def test_cli_freeze_now_requires_dry_flag(tmp_path: Path) -> None:
    pytest.importorskip("duckdb")
    denom = tmp_path / "denom-now"
    _write_schedule_dir(denom, _rows())
    out = tmp_path / "now-out"
    assert (
        mp.main(
            [
                "freeze",
                "--denominator-dir",
                str(denom),
                "--epm-v2-digest",
                CANDIDATE_697,
                "--now",
                "2026-12-15T12:00:00+00:00",
                "--out-dir",
                str(out),
            ]
        )
        == 2
    )
    assert not (out / "manifest.json").exists()


def test_cli_freeze_rejects_baseline_as_repin(tmp_path: Path) -> None:
    pytest.importorskip("duckdb")
    denom = tmp_path / "denom-repin"
    _write_schedule_dir(denom, _rows())
    out = tmp_path / "repin-out"
    assert (
        mp.main(
            [
                "freeze",
                "--denominator-dir",
                str(denom),
                "--repin-dir",
                str(denom),
                "--epm-v2-digest",
                CANDIDATE_697,
                "--out-dir",
                str(out),
            ]
        )
        == 2
    )
    assert not (out / "manifest.json").exists()


def test_cli_verify_requires_denominator_arg(tmp_path: Path) -> None:
    pytest.importorskip("duckdb")
    denom = tmp_path / "denom-verify"
    _write_schedule_dir(denom, _rows())
    with pytest.raises(SystemExit):
        mp.main(["verify", "--manifest", str(denom / "schedule.parquet")])
