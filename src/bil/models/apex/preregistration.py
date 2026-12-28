"""APEX 2027 prospective pre-registration manifest builder & offline verifier (2027-01-01..04-11).

Additive, standalone prospective protocol for APEX (`apex-m16-v3`) running alongside M12 v2
(ADR-0080) over the identical unexposed regular-season (``002``) window:

  - Window: 2027-01-01 (Fri) .. 2027-04-11 (Sun) ET (15 Monday–Sunday weeks, 725 regular-season
    ``002`` games pinned in ``data/processed/2026-27/schedule-denominator-v1/2026-12-14``).
  - First enrolled tip: 2027-01-01 17:00 ET (2027-01-01T22:00:00Z, game 0022600486).
  - Re-pin rules imported directly from ``bil.evaluation.m12_preregistration_v2`` (read-only):
    enrollment-eve re-pin must carry ``pin_kind == "enrollment_eve"``, ``pinned_at_utc`` in
    ``[2026-12-29 ET, first tip)``, verified RFC 3161 receipt strictly after the baseline pin
    and before first tip, and a distinct pin hash from the baseline.
  - Decision rule (version 2, ADR-0146): each APEX arm must have a lower RMSE than JALEN v1 on the
    same games, and its 95% interval must exclude a loss larger than ``NON_INFERIORITY``. Version 1
    asked for a gain of 1%, which a trial of this length almost never shows.
  - Scope disclosure: pins the tracked APEX, live-CLI, JALEN v1 control and signing modules and the
    upstream builders of minutes, ratings and enrichment. The timer that runs them
    (``apex_upstream/live.py``) is covered by the git commit only.
  - Strictly market-free: zero market fields enter any forecast arm; closing spreads/totals/ML
    are scored strictly post-window as an eval-only diagnostic under ADR-0084.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
from dataclasses import asdict
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import duckdb

from bil.evaluation import rfc3161_receipts
from bil.evaluation.m12_preregistration import (
    ALPHA,
    MAX_ABS_MEAN_MARGIN_ERROR,
    MIN_PAIRED_COVERAGE,
)
from bil.evaluation.m12_preregistration_v2 import (
    REPIN_EARLIEST,
    REPIN_PIN_KIND,
    validate_repin_record,
)
from bil.models.apex.config import (
    APEX_VERSION,
    DIAG_CLIP_Z,
    DIAG_RIDGE,
    ENSEMBLE_RS_WEIGHTS,
    FOUR_FACTOR_RULES,
    H4_PENALTIES,
    H4_PLAYER_RATE_NAMES,
    H4_RECURSION,
    PLAYOFF_WIN_LOGIT_SCALE,
    PRIOR_PENALTIES,
    RS_LOGIT_SHIFT,
    SPREAD_MULTIPLIER,
    TOTALS_HL_DAYS,
    TOTALS_PO_WEIGHT,
    TOTALS_WEIGHTS,
)
from bil.models.m12_frozen_candidate import (
    BOOTSTRAP_DRAWS,
    BOOTSTRAP_SEED,
    PRIMARY_METRIC,
)

ET = ZoneInfo("America/New_York")
APEX_PREREG_VERSION = "apex-preregistration-2027-v2"
WINDOW_START_ET = "2027-01-01"
WINDOW_END_ET = "2027-04-11"
FIRST_ENROLLED_TIP_UTC = datetime(2027, 1, 1, 22, 0, 0, tzinfo=UTC)  # 2027-01-01 17:00 ET
EXPECTED_BASELINE_GAMES = 725
EXPECTED_BASELINE_WEEKS = 15
MIN_NONEMPTY_WEEKS = 13
MIN_PAIRED_GAMES = 500
DEFAULT_LAST_INSPECTED_GAME_DATE = "2026-12-26"

# The largest loss against JALEN v1 that the upper end of the 95% interval may still allow. H2 is half
# of the blend, so the same difference between the two models is twice as large for H2 alone.
NON_INFERIORITY = {
    "apex_ens_v1": {"rmse_points": 0.05, "log_loss": 0.005},
    "apex_h2": {"rmse_points": 0.10, "log_loss": 0.010},
}

# Tracked modules & scripts participating in APEX forecasts, JALEN v1 control, T-0 & signing.
PINNED_APEX_MODULES: tuple[str, ...] = (
    "src/bil/models/apex/__init__.py",
    "src/bil/models/apex/config.py",
    "src/bil/models/apex/head.py",
    "src/bil/models/apex/history.py",
    "src/bil/models/apex/playoffs.py",
    "src/bil/models/apex/preregistration.py",
    "src/bil/models/apex/ratings.py",
    "src/bil/models/apex/runner.py",
    "src/bil/models/apex/tipoff.py",
    "src/bil/models/apex/totals.py",
    "scripts/apex_daily_run.py",
    "scripts/apex_enroll_freeze.sh",
    "src/bil/models/starting_fives.py",
    "src/bil/models/bil_joint.py",
    "src/bil/models/bil_joint_context.py",
    "src/bil/models/bil_xrapm_pure.py",
    "src/bil/live/joint.py",
    "src/bil/live/tipoff.py",
    "src/bil/evaluation/rfc3161_receipts.py",
    "src/bil/models/apex_upstream/coaches.py",
    "src/bil/models/apex_upstream/config.py",
    "src/bil/models/apex_upstream/daily.py",
    "src/bil/models/apex_upstream/features.py",
    "src/bil/models/apex_upstream/minutes.py",
    "src/bil/models/apex_upstream/ratings.py",
    "src/bil/models/apex_upstream/sources.py",
)


def _canonical_json_bytes(obj: Any) -> bytes:
    return (json.dumps(obj, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8")


def _sha256_file(path: Path) -> str:
    return rfc3161_receipts.sha256_file(path)


def _git_provenance(repo_root: Path) -> dict[str, Any]:
    if not (repo_root / ".git").exists():
        return {"commit": None, "clean": False, "source": "absent"}
    head = subprocess.run(
        ["git", "-C", str(repo_root), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    porcelain = subprocess.run(
        ["git", "-C", str(repo_root), "status", "--porcelain", "--untracked-files=no"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    return {"commit": head, "clean": porcelain == "", "source": "git"}


def _verify_denominator_pin(
    pin_dir: Path,
    *,
    require_tsa: bool = True,
    enforce_window_gates: bool = True,
    expected_games: int | None = None,
    expected_weeks: int | None = None,
) -> tuple[dict[str, Any], set[str], datetime | None]:
    """Verify schedule denominator directory (pin.json, schedule.parquet, optional RFC 3161)."""
    pin_path = pin_dir / "pin.json"
    sched_path = pin_dir / "schedule.parquet"
    if not pin_path.is_file() or not sched_path.is_file():
        raise ValueError(f"Denominator dir missing pin.json or schedule.parquet: {pin_dir}")

    pin = json.loads(pin_path.read_text(encoding="utf-8"))
    sched_sha = _sha256_file(sched_path)
    recorded_sha = str(pin.get("files", {}).get("schedule.parquet", ""))
    if sched_sha != recorded_sha:
        raise ValueError(
            f"Denominator schedule.parquet SHA-256 mismatch in {pin_dir}: "
            f"{sched_sha} != {recorded_sha}"
        )

    pin_tsa_info: dict[str, Any] = {"verified": False}
    signed_at_dt: datetime | None = None
    tsr_path = pin_dir / "pin.tsr"
    if tsr_path.is_file():
        signed_at_dt, authority = rfc3161_receipts.verify_receipt(tsr_path, pin_path)
        pin_tsa_info = {
            "verified": True,
            "authority": authority,
            "signed_at_utc": signed_at_dt.isoformat(),
        }
    elif require_tsa:
        raise ValueError(f"Denominator pin missing RFC 3161 receipt: {tsr_path}")

    con = duckdb.connect()
    rows = con.execute(
        f"""
        SELECT lpad(game_id::VARCHAR, 10, '0') AS gid, CAST(game_date AS DATE) AS gd
        FROM read_parquet('{sched_path}')
        WHERE lpad(game_id::VARCHAR, 10, '0') LIKE '002%'
          AND CAST(game_date AS DATE) BETWEEN DATE '{WINDOW_START_ET}' AND DATE '{WINDOW_END_ET}'
        ORDER BY gd, gid
        """
    ).fetchall()
    con.close()
    gids = [str(r[0]) for r in rows]
    weeks = len({(r[1].toordinal() - 1) // 7 for r in rows})

    if enforce_window_gates:
        if len(gids) < MIN_PAIRED_GAMES:
            raise ValueError(
                f"Denominator window has only {len(gids)} games (< MIN_PAIRED_GAMES={MIN_PAIRED_GAMES})"
            )
        if weeks < MIN_NONEMPTY_WEEKS:
            raise ValueError(
                f"Denominator window has only {weeks} weeks (< MIN_NONEMPTY_WEEKS={MIN_NONEMPTY_WEEKS})"
            )
        if expected_games is not None and len(gids) != expected_games:
            raise ValueError(
                f"Baseline denominator game count mismatch: {len(gids)} != expected {expected_games}"
            )
        if expected_weeks is not None and weeks != expected_weeks:
            raise ValueError(
                f"Baseline denominator week count mismatch: {weeks} != expected {expected_weeks}"
            )

    info = {
        "dir": str(pin_dir),
        "pin_kind": pin.get("pin_kind"),
        "pinned_at_utc": pin.get("pinned_at_utc"),
        "pin_sha256": _sha256_file(pin_path),
        "schedule_sha256": sched_sha,
        "window_games": len(gids),
        "window_weeks": weeks,
        "first_game_id": gids[0] if gids else None,
        "last_game_id": gids[-1] if gids else None,
        "tsa": pin_tsa_info,
    }
    return info, set(gids), signed_at_dt


def _validate_eve_repin(
    repin_dir: Path,
    base_dir: Path,
    base_pin: dict[str, Any],
    base_gids: set[str],
    base_signed_at: datetime | None,
    *,
    require_tsa: bool,
    enforce_window_gates: bool,
) -> dict[str, Any]:
    """Fail-closed enrollment-eve re-pin validation delegating to M12 v2's ``validate_repin_record``."""
    if repin_dir.resolve() == base_dir.resolve():
        raise ValueError("repin_dir must differ from baseline denominator_dir")
    rp_info, rp_gids, rp_signed_at = _verify_denominator_pin(
        repin_dir,
        require_tsa=require_tsa,
        enforce_window_gates=enforce_window_gates,
    )
    record = {
        "pin_kind": rp_info["pin_kind"],
        "pinned_at_utc": rp_info["pinned_at_utc"],
        "signed_at": rp_signed_at.isoformat() if rp_signed_at is not None else None,
        "tsa_id": rp_info["tsa"].get("authority"),
        "receipt_verified": rp_info["tsa"].get("verified", False),
        "pin_sha256": rp_info["pin_sha256"],
        "schedule_sha256": rp_info["schedule_sha256"],
        "window_count": rp_info["window_games"],
        "nonempty_weeks": rp_info["window_weeks"],
    }
    try:
        validate_repin_record(
            record,
            baseline_pin_sha256=str(base_pin["pin_sha256"]),
            baseline_signed_at=base_signed_at,
            first_tip=FIRST_ENROLLED_TIP_UTC,
        )
    except Exception as err:
        raise ValueError(f"Invalid enrollment-eve re-pin: {err}") from err

    rp_info["diff_vs_baseline"] = {
        "added_games": sorted(rp_gids - base_gids),
        "removed_games": sorted(base_gids - rp_gids),
        "common_games": len(rp_gids & base_gids),
    }
    rp_info["repin_rules"] = {
        "required_pin_kind": REPIN_PIN_KIND,
        "repin_earliest_et": REPIN_EARLIEST.isoformat(),
    }
    return rp_info


def _module_hashes(repo_root: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    for rel in PINNED_APEX_MODULES:
        p = repo_root / rel
        if not p.is_file():
            raise FileNotFoundError(f"Required pinned module missing: {p}")
        out[rel] = _sha256_file(p)
    return out


def build_manifest(
    repo_root: Path,
    denominator_dir: Path,
    *,
    repin_dir: Path | None = None,
    dry_run: bool = False,
    now_utc: datetime | None = None,
    require_pin_tsa: bool = True,
    enforce_window_gates: bool = True,
    last_inspected_game_date: str = DEFAULT_LAST_INSPECTED_GAME_DATE,
) -> dict[str, Any]:
    """Build the canonical APEX 2027 prospective pre-registration manifest dictionary."""
    now = datetime.now(UTC) if now_utc is None else now_utc
    if now.tzinfo is None:
        raise ValueError("now_utc must be timezone-aware")
    if now >= FIRST_ENROLLED_TIP_UTC:
        raise ValueError(
            f"Refusing freeze at/after first enrolled tip: "
            f"{now.isoformat()} >= {FIRST_ENROLLED_TIP_UTC.isoformat()}"
        )
    try:
        inspected_d = date.fromisoformat(last_inspected_game_date)
    except ValueError as err:
        raise ValueError(
            f"Invalid last_inspected_game_date {last_inspected_game_date!r}; expected YYYY-MM-DD"
        ) from err
    win_start_d = date.fromisoformat(WINDOW_START_ET)
    if inspected_d >= win_start_d:
        raise ValueError(
            f"last_inspected_game_date ({last_inspected_game_date}) must precede "
            f"window start ({WINDOW_START_ET})"
        )

    git_info = _git_provenance(repo_root)
    if not dry_run and not git_info["clean"]:
        raise ValueError(
            "Refusing non-dry prospective freeze on dirty git tree; commit all changes first"
        )

    base_pin, base_gids, base_signed_at = _verify_denominator_pin(
        denominator_dir,
        require_tsa=require_pin_tsa,
        enforce_window_gates=enforce_window_gates,
        expected_games=EXPECTED_BASELINE_GAMES if enforce_window_gates else None,
        expected_weeks=EXPECTED_BASELINE_WEEKS if enforce_window_gates else None,
    )
    repin_info = (
        _validate_eve_repin(
            repin_dir,
            denominator_dir,
            base_pin,
            base_gids,
            base_signed_at,
            require_tsa=require_pin_tsa,
            enforce_window_gates=enforce_window_gates,
        )
        if repin_dir is not None
        else None
    )

    if dry_run:
        status = "dry_run_not_enrollable"
    elif repin_info is not None:
        status = "enrollable_prospective_frozen"
    else:
        status = "spec_frozen_awaiting_eve_repin"

    return {
        "protocol_version": APEX_PREREG_VERSION,
        "apex_version": APEX_VERSION,
        "status": status,
        "created_at_utc": now.isoformat(),
        "last_inspected_game_date": last_inspected_game_date,
        "window": {
            "start_et": WINDOW_START_ET,
            "end_et": WINDOW_END_ET,
            "first_enrolled_tip_utc": FIRST_ENROLLED_TIP_UTC.isoformat(),
            "game_id_prefix": "002",
            "fixed_stopping": True,
            "scored_once_after_the_window": True,
            "monitoring": "read-only checks of coverage, clocks and failures; no outcome changes a model",
        },
        "gates": {
            "min_nonempty_weeks": MIN_NONEMPTY_WEEKS,
            "min_paired_games": MIN_PAIRED_GAMES,
        },
        "warnings": {"paired_coverage_below": MIN_PAIRED_COVERAGE},
        "primary_inference": {
            "primary_metric": PRIMARY_METRIC,
            "design": "non_inferiority_with_a_better_point_estimate",
            "control": "jalen_v1",
            "clock": "T-30_pregame",
            "rule": (
                "RMSE difference below 0, upper end of its 95% interval below rmse_points, and "
                "upper end of the 95% interval of the log-loss difference below log_loss"
            ),
            "non_inferiority_margins": NON_INFERIORITY,
            "order": ["apex_ens_v1", "apex_h2"],
            "order_rule": "a pass of a later arm counts only if every earlier arm passed",
            "alpha": ALPHA,
            "cluster_unit": "monday_sunday_week",
            "bootstrap_draws": BOOTSTRAP_DRAWS,
            "bootstrap_seed": BOOTSTRAP_SEED,
            "safeguards": {
                "max_abs_mean_margin_error": MAX_ABS_MEAN_MARGIN_ERROR,
            },
            "reported_without_a_gate": ["home_win_bias", "calibration", "market_lines"],
        },
        "registered_arms": {
            "primary_rs_margin": {
                "name": "apex_ens_v1",
                "formula": "0.50 * apex_h2 + 0.50 * jalen_v1",
                "primary_clock": "T-30_pregame",
                "secondary_clock": "T-0_confirmed_lineups",
            },
            "standalone_rs_margin": {
                "name": "apex_h2",
                "primary_clock": "T-30_pregame",
                "secondary_clock": "T-0_confirmed_lineups",
            },
            "incumbent_control": {
                "name": "jalen_v1_joint_context",
                "clocks": ["T-30_pregame", "T-0_confirmed_lineups"],
            },
            "rs_totals": {
                "name": "apex_totals_v3",
                "formula": "0.75 * h4_physics + 0.25 * h2_total",
                "control": "m12_totals_full",
            },
            "closing_line_diagnostic": {
                "policy": "ADR-0084 eval-only closing spread/total/moneyline",
                "decision_weight": 0.0,
                "structurally_barred_from_features": True,
            },
        },
        "retraining_policy": {
            "code_and_hyperparameters": "frozen_at_manifest_sha256",
            "no_human_or_spec_changes_from_window_outcomes": True,
            "scheduled_causal_rolling_updates": {
                "h2_daily_ratings": "strictly_prior_dates_only",
                "h4_weekly_totals_head": "strictly_prior_days_before_monday_cutoff",
                "fives_starter_history": "strictly_prior_dates_only",
            },
        },
        "upstream_dependency_boundary": {
            "tracked_in_manifest": (
                "APEX modules, live CLI/wrapper, starting_fives, core JALEN v1 model modules "
                "(bil_joint, bil_joint_context, bil_xrapm_pure, live/joint, live/tipoff), "
                "rfc3161_receipts, and the upstream builders of minutes, ratings and enrichment "
                "(26 files)"
            ),
            "covered_by_git_commit_not_individually_pinned": [
                "transitive evaluation helpers imported by bil/live/joint.py",
                "the timer src/bil/models/apex_upstream/live.py and the receipt rule",
                "source builders in src/bil/data (stats_mirror, hustle_games_946, shot_clock_946, "
                "stint_split_ftaware)",
                "M12 Totals control modules (src/bil/evaluation/m12_totals.py, m12_totals_v2.py)",
            ],
            "external_upstream_tables": [
                "minutes_v2",
                "ratings_apex_daily",
                "team_apex_daily",
                "enrich_v2",
            ],
            "note": (
                "The tables are built every day by src/bil/models/apex_upstream; each bundle's "
                "upstream.json records its inputs and builder digests."
            ),
        },
        "frozen_hyperparameters": {
            "spread_multiplier": SPREAD_MULTIPLIER,
            "diag_ridge": DIAG_RIDGE,
            "diag_clip_z": DIAG_CLIP_Z,
            "ensemble_rs_weights": list(ENSEMBLE_RS_WEIGHTS),
            "totals_weights": list(TOTALS_WEIGHTS),
            "totals_hl_days": TOTALS_HL_DAYS,
            "totals_po_weight": TOTALS_PO_WEIGHT,
            "rs_logit_shift": RS_LOGIT_SHIFT,
            "playoff_win_logit_scale": PLAYOFF_WIN_LOGIT_SCALE,
            "four_factor_rules": asdict(FOUR_FACTOR_RULES),
            "h4_recursion": asdict(H4_RECURSION),
            "h4_player_rate_names": list(H4_PLAYER_RATE_NAMES),
            "h4_penalties": list(H4_PENALTIES),
            "prior_penalties": {k: list(v) for k, v in PRIOR_PENALTIES.items()},
        },
        "git": git_info,
        "code_sha256": _module_hashes(repo_root),
        "denominator_baseline": base_pin,
        "denominator_eve_repin": repin_info,
    }


def freeze(
    repo_root: Path,
    denominator_dir: Path,
    out_dir: Path,
    *,
    repin_dir: Path | None = None,
    dry_run: bool = False,
    no_tsa: bool = False,
    now_utc: datetime | None = None,
    enforce_window_gates: bool = True,
    last_inspected_game_date: str = DEFAULT_LAST_INSPECTED_GAME_DATE,
) -> dict[str, Any]:
    """Write canonical freeze manifest outside ``repo_root`` with RFC 3161 timestamp."""
    if not dry_run and no_tsa:
        raise ValueError("--no-tsa is forbidden for non-dry freezes")
    if not dry_run and now_utc is not None:
        raise ValueError("--now override is allowed only in --dry-run / tests")
    if not dry_run and not enforce_window_gates:
        raise ValueError("enforce_window_gates=False is allowed only in --dry-run / tests")

    resolved_repo = repo_root.resolve()
    resolved_out = out_dir.resolve()
    try:
        resolved_out.relative_to(resolved_repo)
        raise ValueError(f"Freeze out_dir must live outside repo_root: {resolved_out}")
    except ValueError as err:
        if "outside repo_root" in str(err):
            raise

    manifest = build_manifest(
        repo_root,
        denominator_dir,
        repin_dir=repin_dir,
        dry_run=dry_run,
        now_utc=now_utc,
        require_pin_tsa=not no_tsa,
        enforce_window_gates=enforce_window_gates,
        last_inspected_game_date=last_inspected_game_date,
    )

    out_dir.parent.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(exist_ok=False)  # exclusive-create: refuse to overwrite an existing freeze!

    m_path = out_dir / "manifest.json"
    raw = _canonical_json_bytes(manifest)
    m_path.write_bytes(raw)
    m_sha = hashlib.sha256(raw).hexdigest()
    (out_dir / "manifest.sha256").write_text(f"{m_sha}  manifest.json\n", encoding="utf-8")

    receipt: dict[str, Any] = {
        "protocol_version": APEX_PREREG_VERSION,
        "status": manifest["status"],
        "manifest_sha256": m_sha,
        "created_at_utc": manifest["created_at_utc"],
        "tsa": None,
    }
    if not no_tsa:
        signed_at, authority, _ = rfc3161_receipts.timestamp_with_fallback(out_dir, m_path)
        if signed_at >= FIRST_ENROLLED_TIP_UTC:
            raise ValueError(
                f"RFC 3161 timestamp arrived at/after first tip: {signed_at.isoformat()}"
            )
        receipt["tsa"] = {
            "authority": authority,
            "signed_at_utc": signed_at.isoformat(),
            "tsr_sha256": _sha256_file(out_dir / "manifest.tsr"),
        }
    (out_dir / "freeze-receipt.json").write_bytes(_canonical_json_bytes(receipt))
    return receipt


def verify(
    freeze_dir: Path,
    repo_root: Path,
    *,
    allow_no_tsa: bool = False,
    enforce_window_gates: bool = True,
) -> dict[str, Any]:
    """Fail-closed offline verification of an APEX prospective pre-registration freeze."""
    m_path = freeze_dir / "manifest.json"
    r_path = freeze_dir / "freeze-receipt.json"
    s_path = freeze_dir / "manifest.sha256"
    for req in (m_path, r_path, s_path):
        if not req.is_file():
            raise ValueError(f"Freeze directory missing required file: {req}")

    raw = m_path.read_bytes()
    actual_sha = hashlib.sha256(raw).hexdigest()
    manifest = json.loads(raw.decode("utf-8"))
    receipt = json.loads(r_path.read_text(encoding="utf-8"))

    if receipt.get("manifest_sha256") != actual_sha:
        raise ValueError("freeze-receipt.json manifest_sha256 mismatch")
    sha_line = s_path.read_text(encoding="utf-8").strip().split()[0]
    if sha_line != actual_sha:
        raise ValueError("manifest.sha256 digest mismatch")

    created_at = datetime.fromisoformat(str(manifest["created_at_utc"]))
    if created_at >= FIRST_ENROLLED_TIP_UTC:
        raise ValueError("Manifest created_at_utc is at/after first enrolled tip")

    tsr_path = freeze_dir / "manifest.tsr"
    tsa_verified = False
    tsa_authority = None
    signed_at_iso = None
    if tsr_path.is_file():
        signed_at, authority = rfc3161_receipts.verify_receipt(tsr_path, m_path)
        if signed_at < created_at - timedelta(minutes=5):
            raise ValueError(
                f"RFC 3161 signed_at ({signed_at.isoformat()}) precedes created_at "
                f"({created_at.isoformat()})"
            )
        if signed_at > created_at + timedelta(hours=24):
            raise ValueError("RFC 3161 signed_at exceeds created_at + 24h")
        if signed_at >= FIRST_ENROLLED_TIP_UTC:
            raise ValueError("RFC 3161 signed_at is at/after first enrolled tip")
        tsa_verified = True
        tsa_authority = authority
        signed_at_iso = signed_at.isoformat()
    elif not allow_no_tsa:
        raise ValueError(f"Missing required RFC 3161 receipt: {tsr_path}")

    base_dir = Path(manifest["denominator_baseline"]["dir"])
    reloaded, base_gids, base_signed_at = _verify_denominator_pin(
        base_dir,
        require_tsa=not allow_no_tsa,
        enforce_window_gates=enforce_window_gates,
        expected_games=EXPECTED_BASELINE_GAMES if enforce_window_gates else None,
        expected_weeks=EXPECTED_BASELINE_WEEKS if enforce_window_gates else None,
    )
    if reloaded["schedule_sha256"] != manifest["denominator_baseline"]["schedule_sha256"]:
        raise ValueError("Baseline schedule denominator SHA-256 drifted")
    if reloaded["window_games"] != manifest["denominator_baseline"]["window_games"]:
        raise ValueError("Baseline schedule denominator game count drifted")

    if manifest.get("denominator_eve_repin") is not None:
        rp_dir = Path(manifest["denominator_eve_repin"]["dir"])
        re_repin = _validate_eve_repin(
            rp_dir,
            base_dir,
            reloaded,
            base_gids,
            base_signed_at,
            require_tsa=not allow_no_tsa,
            enforce_window_gates=enforce_window_gates,
        )
        if re_repin["schedule_sha256"] != manifest["denominator_eve_repin"]["schedule_sha256"]:
            raise ValueError("Enrollment-eve re-pin schedule SHA-256 drifted")

    current_hashes = _module_hashes(repo_root)
    if set(manifest["code_sha256"]) != set(current_hashes):
        missing = sorted(set(current_hashes) - set(manifest["code_sha256"]))
        extra = sorted(set(manifest["code_sha256"]) - set(current_hashes))
        raise ValueError(f"Pinned code module set drifted: missing={missing}, extra={extra}")
    drifted = [k for k, v in manifest["code_sha256"].items() if current_hashes.get(k) != v]
    if drifted:
        raise ValueError(f"Pinned code modules drifted since freeze: {drifted}")

    return {
        "ok": True,
        "protocol_version": manifest["protocol_version"],
        "apex_version": manifest["apex_version"],
        "status": manifest["status"],
        "manifest_sha256": actual_sha,
        "window_games": reloaded["window_games"],
        "window_weeks": reloaded["window_weeks"],
        "pinned_modules_verified": len(manifest["code_sha256"]),
        "tsa_verified": tsa_verified,
        "tsa_authority": tsa_authority,
        "signed_at_utc": signed_at_iso,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="APEX 2027 prospective pre-registration CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_f = sub.add_parser("freeze")
    p_f.add_argument("--repo-root", type=Path, required=True)
    p_f.add_argument("--denominator-dir", type=Path, required=True)
    p_f.add_argument("--out-dir", type=Path, required=True)
    p_f.add_argument("--repin-dir", type=Path, default=None)
    p_f.add_argument("--dry-run", action="store_true")
    p_f.add_argument("--no-tsa", action="store_true")
    p_f.add_argument("--last-inspected-date", default=DEFAULT_LAST_INSPECTED_GAME_DATE)

    p_v = sub.add_parser("verify")
    p_v.add_argument("--freeze-dir", type=Path, required=True)
    p_v.add_argument("--repo-root", type=Path, required=True)
    p_v.add_argument("--allow-no-tsa", action="store_true")

    args = parser.parse_args(argv)
    if args.cmd == "freeze":
        res = freeze(
            repo_root=args.repo_root,
            denominator_dir=args.denominator_dir,
            out_dir=args.out_dir,
            repin_dir=args.repin_dir,
            dry_run=args.dry_run,
            no_tsa=args.no_tsa,
            last_inspected_game_date=args.last_inspected_date,
        )
    else:
        res = verify(
            freeze_dir=args.freeze_dir,
            repo_root=args.repo_root,
            allow_no_tsa=args.allow_no_tsa,
        )
    print(json.dumps(res, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
