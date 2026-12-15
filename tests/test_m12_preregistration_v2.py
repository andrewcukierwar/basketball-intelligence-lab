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
CANDIDATE_696 = "17443834f95ecbd7788bc1707867ab7984809e606a5fea485a964a9c8e79ed9c"
NOW = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)
FIRST_TIP = datetime(2027, 1, 4, 19, 0, tzinfo=ET)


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


def _denominator(window_count: int = 701) -> dict[str, Any]:
    return {
        "label": "synthetic",
        "pin_kind": "synthetic",
        "pin_sha256": "a" * 64,
        "schedule_sha256": "b" * 64,
        "window_count": window_count,
        "nonempty_weeks": 14,
        "first_tip": FIRST_TIP.isoformat(),
    }


def _freeze(**overrides: Any) -> dict[str, Any]:
    kwargs: dict[str, Any] = {
        "now": NOW,
        "epm_v2_digest": CANDIDATE_696,
        "denominator": _denominator(),
        "baseline_denominator": _denominator(),
        "repin_present": True,
        "first_tip": FIRST_TIP,
        "module_sha256": "e" * 64,
    }
    kwargs.update(overrides)
    return mp.build_freeze_manifest(**kwargs)


# --- registered constants -------------------------------------------------------


def test_window_and_gates_registered() -> None:
    assert mp.WINDOW_START.weekday() == 0  # Monday
    assert mp.WINDOW_END.weekday() == 6  # Sunday
    assert mp.WINDOW_WEEKS == 14
    assert mp.MIN_NONEMPTY_WEEKS_V2 == 13
    assert mp.MIN_PAIRED_GAMES == 500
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
    table = mp.build_power_table(701)
    adopted = next(a for a in table["anchors"] if a["binding"])
    row701 = next(r for r in adopted["by_n"] if r["n_games"] == 701)
    assert row701["required_games_ci_only_at_1pct"] == 1627
    assert row701["se_delta_rmse"] == pytest.approx(sd / (2 * rmse * math.sqrt(701)), rel=1e-9)
    # power at the 1% effect is below 80% on the pinned window (honesty anchor)
    eff1 = next(e for e in row701["effects"] if e["effect_label"] == "one_percent_relative")
    assert eff1["effect_points"] == pytest.approx(0.139345, abs=1e-6)
    assert eff1["power_joint_gate_one_control"] == pytest.approx(
        _phi((eff1["effect_points"] - row701["gate_g_points"]) / row701["se_delta_rmse"]), rel=1e-9
    )
    assert eff1["power_joint_gate_one_control"] < 0.80
    darko = next(a for a in table["anchors"] if a["anchor"] == "empirical_darko_649")
    assert darko["sd_paired_sqerr_diff"] == 54.704
    assert not darko["binding"]


def test_minutes_power_hand_values() -> None:
    se_dev = (-0.9957 - (-1.6321)) / (2 * Z975)
    assert mp.minutes_se_dev() == pytest.approx(se_dev, rel=1e-12)
    assert mp.minutes_se_at(500) == pytest.approx(se_dev * math.sqrt(26 / 500), rel=1e-12)
    table = mp.build_minutes_power(701)
    row = next(r for r in table["by_n"] if r["n_games"] == 701)
    assert row["mde80_ci_only_min_per_game"] == pytest.approx(
        (Z975 + Z80) * se_dev * math.sqrt(26 / 701), rel=1e-9
    )
    assert row["mde80_ci_only_min_per_game"] == pytest.approx(0.0876, abs=5e-4)
    eff = next(e for e in row["effects"] if e["effect_min_per_game"] == 0.25)
    assert eff["power_ci_only"] > 0.999


def test_logloss_safeguard_only() -> None:
    block = mp.logloss_power_block()
    assert block["status"] == "safeguard_only_not_powered"
    assert "ROOT/data/processed" in block["reason"]


# --- gates: floors, demotion, zero-control no-go, intersection-union ------------


def test_control_retention_floor_and_demotion() -> None:
    full = {arm: 701 for arm in mp.LEAN_ARMS}
    ret = mp.control_retention(full, 701)
    assert ret["retained_primary_controls"] == list(mp.LEAN_ARMS)
    assert not ret["zero_primary_controls"]
    # 665/701 = 94.9% < 95% floor -> demoted; 666/701 >= 95% -> primary
    ret2 = mp.control_retention({"ei_daily": 665, "darko_dpm": 666, "epm_v2": 701}, 701)
    assert ret2["arms"]["ei_daily"]["disposition"] == "diagnostic_demoted_below_floor"
    assert ret2["retained_primary_controls"] == ["darko_dpm", "epm_v2"]
    with pytest.raises(ValueError):
        mp.control_retention({"xpm": 10}, 701)
    with pytest.raises(ValueError):
        mp.control_retention({"ei_daily": 702}, 701)


def test_zero_controls_is_no_claim() -> None:
    ret = mp.control_retention({arm: 100 for arm in mp.LEAN_ARMS}, 701)
    assert ret["zero_primary_controls"]
    assert ret["readiness"] == "no_claim_zero_primary_controls"
    gates = mp.evaluate_gates(
        n_nonempty_weeks=14,
        n_paired_scored=701,
        denominator=701,
        coverage_by_arm={arm: 100 for arm in mp.LEAN_ARMS},
    )
    assert gates["gates"]["has_primary_control"] is False
    assert gates["all_gates_pass"] is False


def test_evaluate_gates_boundaries() -> None:
    full = {arm: 701 for arm in mp.LEAN_ARMS}
    ok = mp.evaluate_gates(
        n_nonempty_weeks=13, n_paired_scored=666, denominator=701, coverage_by_arm=full
    )
    assert ok["all_gates_pass"] is True
    assert ok["paired_fraction"] == pytest.approx(666 / 701)
    short_weeks = mp.evaluate_gates(
        n_nonempty_weeks=12, n_paired_scored=701, denominator=701, coverage_by_arm=full
    )
    assert short_weeks["gates"]["nonempty_weeks_ge_13"] is False
    few_games = mp.evaluate_gates(
        n_nonempty_weeks=14, n_paired_scored=499, denominator=701, coverage_by_arm=full
    )
    assert few_games["gates"]["paired_games_ge_500"] is False
    low_frac = mp.evaluate_gates(
        n_nonempty_weeks=14, n_paired_scored=665, denominator=701, coverage_by_arm=full
    )
    assert low_frac["gates"]["paired_fraction_ge_95pct"] is False


def test_intersection_union_all_controls() -> None:
    assert mp.challenger_passes_all_controls({"ei_daily": True, "darko_dpm": True})
    assert not mp.challenger_passes_all_controls({"ei_daily": True, "darko_dpm": False})
    assert not mp.challenger_passes_all_controls({})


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
    for bad in (["closing_spread"], ["home_spread"], ["moneyline_home"], ["market_odds"]):
        with pytest.raises(ValueError):
            mp.validate_no_market_fields(bad)
    with pytest.raises(ValueError):
        mp.validate_features(["closing_spread_feature"])  # imported #572 rejection list
    source = Path(mp.__file__).read_text(encoding="utf-8")
    assert "from bil.data.market_eval" not in source
    assert "import bil.data.market_eval" not in source


# --- schedule window/diff (pure) --------------------------------------------------


def _rows() -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for i in range(14):
        day = mp.WINDOW_START + timedelta(days=7 * i)
        rows.append(
            {
                "game_id": f"0022600{i:03d}",
                "game_date": day,
                "start_time": datetime(day.year, day.month, day.day, 19, 0, tzinfo=ET),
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
            "game_date": date(2027, 1, 3),
            "start_time": datetime(2027, 1, 3, 19, 0, tzinfo=ET),
            "home_team_id": "1610612738",
            "away_team_id": "1610612739",
            "neutral_site": False,
        }
    )
    return rows


def test_window_filter_and_weeks() -> None:
    games = mp.window_games(_rows())
    assert len(games) == 14
    assert mp.nonempty_week_count(_rows()) == 14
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
        _freeze(challenger_verdict=_verdict(), verdict_file_sha256="f" * 64)
    )
    assert sealed["status"] == "enrollable"
    assert sealed["scope"] == "challenger_vs_lean_controls"
    assert sealed["challenger"]["verdict"]["ratings_sha256"] == "d" * 64
    result = mp.verify_freeze_manifest(sealed, current_module_sha256="e" * 64)
    assert result["status"] == "enrollable"


def test_freeze_controls_only_scope_and_dry_run_label() -> None:
    sealed = mp.seal_freeze_manifest(_freeze(repin_present=False, allow_missing_repin=True))
    assert sealed["status"] == "dry_run_not_enrollable"
    assert sealed["scope"] == "controls_only_diagnostic"
    failed = mp.seal_freeze_manifest(
        _freeze(
            challenger_verdict=_verdict(
                dev_gate_passed=False,
                core_config_sha256=None,
                game_config_sha256=None,
                ratings_sha256=None,
            )
        )
    )
    assert failed["scope"] == "controls_only_diagnostic"


def test_freeze_refusals() -> None:
    with pytest.raises(mp.FreezeRefused):
        _freeze(repin_present=False, allow_missing_repin=False)
    with pytest.raises(mp.FreezeRefused):  # at first tip exactly
        _freeze(now=FIRST_TIP.astimezone(UTC))
    with pytest.raises(mp.FreezeRefused):  # after first tip
        _freeze(now=FIRST_TIP.astimezone(UTC) + timedelta(minutes=1))
    with pytest.raises(mp.FreezeRefused):  # placeholder cannot enroll
        _freeze(epm_v2_digest="PENDING-calendar-fix")
    with pytest.raises(ValueError):  # naive clock
        _freeze(now=datetime(2026, 12, 15, 12, 0))
    with pytest.raises(ValueError):  # malformed verdict fails closed
        _freeze(challenger_verdict=_verdict(core_config_sha256=None))
    with pytest.raises(ValueError):  # malformed digest
        _freeze(epm_v2_digest="not-a-digest")
    # one minute before the tip with a re-pin is still freezeable
    ok = _freeze(now=FIRST_TIP.astimezone(UTC) - timedelta(minutes=1))
    assert ok["status"] == "enrollable"


def test_epm_digest_classification() -> None:
    assert mp.epm_digest_classification(CANDIDATE_696)["kind"] == "candidate_696_pending_review"
    assert mp.epm_digest_classification("PENDING-x")["kind"] == "placeholder"
    assert mp.epm_digest_classification(mp.EPM_V2_DIGEST_679_CANDIDATE)["kind"] == (
        "candidate_679_superseded_provisional"
    )
    with pytest.raises(ValueError):
        mp.epm_digest_classification("nope")


def test_verify_detects_tampering() -> None:
    sealed = mp.seal_freeze_manifest(_freeze(repin_present=False, allow_missing_repin=True))
    tampered = dict(sealed)
    tampered["gates"] = {**sealed["gates"], "min_paired_games": 1}
    with pytest.raises(ValueError):
        mp.verify_freeze_manifest(tampered)  # digest mismatch (not resealed)
    resealed = mp.seal_freeze_manifest(tampered)
    with pytest.raises(ValueError):
        mp.verify_freeze_manifest(resealed)  # constant mismatch despite reseal
    forged = mp.seal_freeze_manifest(
        {**sealed, "status": "enrollable", "manifest_sha256": sealed["manifest_sha256"]}
    )
    with pytest.raises(ValueError):
        mp.verify_freeze_manifest(forged)  # enrollable without re-pin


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


def test_cli_power_freeze_verify_exclusive(tmp_path: Path) -> None:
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
    assert payload["power_margin_rmse"]["n_pinned_window"] == 14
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
        CANDIDATE_696,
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
    assert mp.main(["verify", "--manifest", str(tmp_path / "dry" / "manifest.json")]) == 0
    assert mp.main(freeze_args) == 2  # refuse overwrite


def test_cli_freeze_refuses_at_and_after_first_tip(tmp_path: Path) -> None:
    pytest.importorskip("duckdb")
    denom = tmp_path / "denom2"
    _write_schedule_dir(denom, _rows())
    for now in ("2027-01-04T19:00:00-05:00", "2027-01-05T00:00:00-05:00"):
        out = tmp_path / f"out-{now[:10]}-{now[11:13]}"
        assert (
            mp.main(
                [
                    "freeze",
                    "--denominator-dir",
                    str(denom),
                    "--epm-v2-digest",
                    CANDIDATE_696,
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
    assert pin["pin_kind"] == "enrollment_eve_repin"
    assert pin["counts"]["window_count"] == 14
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
    repo_out = Path(mp.__file__).resolve().parents[3] / "tmp-out-680-should-not-exist"
    assert (
        mp.main(
            [
                "freeze",
                "--denominator-dir",
                str(denom),
                "--epm-v2-digest",
                CANDIDATE_696,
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
