"""Daily strict-rolling EI producer on the rebuilt 2026-27 live feed (#675).

Thin production wrapper around the #43 refresh engine
(``bil.refresh.refresh_origin``) exactly as the strict branch of
``bil.models.ei_2027_silver_refresh.run_2027_silver_ei_refresh`` builds it:
same frozen EI config (addendum W2 window, 8000/8000 ridges), same SPM
parent, same strict per-game captures via ``_strict_captures_for_season``,
but ``mode="strict_rolling"`` for ONE origin date ``D`` and no
retrospective rehearsal origins or operational drills.

Fail-closed properties:

- Production mode (the default) REFUSES a dirty working tree before any
  output is created. ``--rehearsal`` permits a dirty tree and records
  ``working_tree_clean=false`` in the producer manifest (the refresh
  manifest records git HEAD/cleanliness itself, via #43).
- The refresh config digest (``ei_refresh_config_id`` over the manifest
  config+parents+version that #43 will write) is derived BEFORE loading
  seasons or fitting. If it differs from the pinned lean-set identity
  ``EI_REFRESH_CONFIG_ID_PIN`` (``d68bcb1c...``, see ADR-0079) the run
  stops; the pin is never edited to make a run pass. The CLI exposes NO
  pin-override option: the ``expected_config_id`` Python parameter exists
  for synthetic tests/internal callers only, so a parent bump cannot be
  run under an unregistered identity from the command line (B1, #675 r1).
- Box-log file hashes are re-verified against the crosswalk manifest
  before the logs are loaded (NB1, #675 r1); the feed must be named
  explicitly (``--feed-dir`` or both explicit dirs) — there is no silent
  fallback to a stale feed (NB3, #675 r1).
- Output goes into a NEW directory (exclusive-create), by default
  ``data/processed/2026-27/ei-live-v1/<D>/``; the published artifact is
  ``<D>/<artifact_id>/`` under it, plus a ``producer_manifest.json``.
- After publishing, the origin is verified through
  ``bil.evaluation.m12_qualify.ei_refresh_adapter`` with the pinned
  expected config ID and through ``checked_snapshot``; any failure raises.

Honesty note on bulk captures: the 2026-27 feed is rebuilt from bulk
daily capture objects carrying one observation clock per object, so a
reconstructed origin whose cutoff precedes that clock records
``available_at_or_after_cutoff`` exclusions in its source resolution even
though ``prepare`` still reads only games dated strictly before the
origin. The producer manifest labels such origins
``strict_rolling_reconstruction_from_later_bulk_capture`` rather than a
genuine post-observation receipt. See
``docs/research/m12-v2-live-ei-issue-675.md``.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from bil.data.live_2027_reconciled import (
    load_reconciled_2027_season_load,
    verify_units_and_compare_historical,
)
from bil.data.live_silver_bridge import _write_json_atomic
from bil.data.pilot_sources import sha256_file
from bil.evaluation.eligibility import eastern_origin
from bil.evaluation.m11_ratings import checked_snapshot
from bil.evaluation.m12_qualify import (
    EI_REFRESH_CONFIG_ID_PIN,
    ei_refresh_adapter,
    ei_refresh_config_id,
)
from bil.features.box import Appearance
from bil.models.ei_2025_silver_replay import SILVER_2025_PIN, _load_silver_season
from bil.models.ei_2027_silver_refresh import (
    _build_analysis,
    _load_box_logs,
    _parse_utc,
    _strict_captures_for_season,
)
from bil.models.expected_impact import SPM_MANIFEST, SPM_RUN, WINDOW, spm_fit
from bil.models.expected_impact_outer import ADDENDUM, parse_config
from bil.models.rapm.multiseason import SEASON_PINS, load_season
from bil.models.spm_build import checked_file, read_json
from bil.refresh import VERSION as REFRESH_VERSION
from bil.refresh import Inputs, refresh_origin, season_of

VERSION = "ei-2027-live-issue-675-v1"
REPO_ROOT = Path(__file__).resolve().parents[3]
PRODUCER_MANIFEST = "producer_manifest.json"


class LiveEIError(RuntimeError):
    """The live EI producer cannot proceed or failed verification."""


def _repo_git(repo_root: Path) -> tuple[str, bool]:
    """Return ``(HEAD, working_tree_clean)`` for ``repo_root`` via git."""
    head = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
        cwd=repo_root,
    )
    if head.returncode != 0 or not head.stdout.strip():
        raise LiveEIError(f"git rev-parse HEAD failed in {repo_root}: {head.stderr.strip()}")
    status = subprocess.run(
        ["git", "status", "--porcelain"],
        capture_output=True,
        text=True,
        check=False,
        cwd=repo_root,
    )
    if status.returncode != 0:
        raise LiveEIError(f"git status failed in {repo_root}: {status.stderr.strip()}")
    return head.stdout.strip(), status.stdout.strip() == ""


def _ensure_output_allowed(output_dir: Path) -> Path:
    """Resolve ``output_dir`` and refuse in-repo paths outside ``data/``."""
    resolved = output_dir.resolve()
    try:
        relative = resolved.relative_to(REPO_ROOT)
    except ValueError:
        return resolved
    if relative.parts and relative.parts[0] == "data":
        return resolved
    raise LiveEIError(
        f"refusing output path inside the code tree outside data/: {resolved} "
        f"(repo root {REPO_ROOT}); pass a data/ path or an external directory"
    )


def _ei_config_and_parents(
    processed: Path,
) -> tuple[dict[str, Any], dict[str, str], Any, str]:
    """Frozen EI config + SPM parents, built exactly as #304 builds them.

    Returns ``(ei_config, parents, spm_fit, spm_fit_sha256)``.
    """
    addendum = parse_config(ADDENDUM.read_text(encoding="utf-8"))
    ei_raw = addendum["models"]["ei"]
    if ei_raw["window"] != WINDOW.name:
        raise LiveEIError(f"frozen EI window mismatch: {ei_raw['window']} != {WINDOW.name}")
    ei_config = {
        "window": WINDOW.name,
        "offense_ridge": float(ei_raw["offense_ridge"]),
        "defense_ridge": float(ei_raw["defense_ridge"]),
    }
    spm_dir = processed / "spm" / SPM_RUN
    checked_file(spm_dir / "manifest.json", SPM_MANIFEST)
    spm_path = checked_file(spm_dir / addendum["spm_fit"], addendum["spm_fit_sha256"])
    spm = spm_fit(read_json(spm_path))
    parents = {
        "spm_fit_id": spm.fit_id,
        "spm_manifest_sha256": SPM_MANIFEST,
        "addendum_sha256": sha256_file(ADDENDUM),
    }
    return ei_config, parents, spm, str(addendum["spm_fit_sha256"])


def _refresh_config_digest(config: Mapping[str, Any], parents: Mapping[str, str]) -> str:
    """Digest #43 will write into the origin manifest (config+parents+version)."""
    manifest = {"config": dict(config), "parents": dict(parents), "version": REFRESH_VERSION}
    return ei_refresh_config_id([manifest])


def _verify_box_log_hashes(
    crosswalk_dir: Path, crosswalk_manifest: Mapping[str, Any]
) -> dict[str, str]:
    """Re-hash the sound box-log files against the crosswalk manifest (NB1).

    ``load_reconciled_2027_season_load`` re-hashes the reconciled
    possessions, but the crosswalk box logs are loaded without any check
    in the #304 path. Fail closed if either file is missing, unlisted, or
    its digest differs from the manifest pin.
    """
    outputs = crosswalk_manifest.get("outputs")
    verified: dict[str, str] = {}
    for name in ("player_game_logs.parquet", "team_game_logs.parquet"):
        record = outputs.get(name) if isinstance(outputs, Mapping) else None
        expected = record.get("sha256") if isinstance(record, Mapping) else None
        if not isinstance(expected, str) or not expected:
            raise LiveEIError(f"crosswalk manifest lists no sha256 for {name}")
        path = crosswalk_dir / name
        if not path.is_file():
            raise LiveEIError(f"missing crosswalk box log: {path}")
        actual = sha256_file(path)
        if actual != expected:
            raise LiveEIError(
                f"box-log SHA-256 mismatch for {path}: {actual} != manifest {expected}"
            )
        verified[name] = actual
    return verified


def verify_published_origin(
    origin_dir: Path,
    origin: date,
    *,
    expected_config_id: str = EI_REFRESH_CONFIG_ID_PIN,
) -> dict[str, Any]:
    """Load a published origin through the #541 adapter + ``checked_snapshot``."""
    adapter, provenance = ei_refresh_adapter([origin_dir], expected_config_id=expected_config_id)
    season = season_of(origin)
    snapshot = checked_snapshot(adapter, season, origin)
    return {
        "season": season,
        "as_of": snapshot.as_of_date.isoformat(),
        "players": int(snapshot.player_id.size),
        "config_id": adapter.config_hash,
        "provenance": provenance,
    }


def produce_live_ei_origin(
    origin: date,
    *,
    raw: Path,
    processed: Path,
    crosswalk_dir: Path,
    reconciled_dir: Path,
    output_dir: Path,
    rehearsal: bool = False,
    expected_config_id: str = EI_REFRESH_CONFIG_ID_PIN,
    feed_dir: Path | None = None,
) -> dict[str, Any]:
    """Publish one strict-rolling EI origin; return the producer manifest.

    ``output_dir`` must not already exist (exclusive-create). Production
    mode refuses a dirty tree and a refresh-config digest that differs
    from ``expected_config_id``; both refusals happen before any output
    directory is created.
    """
    started = time.perf_counter()
    head, clean = _repo_git(REPO_ROOT)
    if not rehearsal and not clean:
        raise LiveEIError(
            "production mode requires a clean working tree "
            f"(HEAD {head}); commit first, or pass --rehearsal to record "
            "working_tree_clean=false explicitly"
        )
    ei_config, parents, spm, spm_fit_sha = _ei_config_and_parents(processed)
    derived_config_id = _refresh_config_digest(ei_config, parents)
    if derived_config_id != expected_config_id:
        raise LiveEIError(
            "EI refresh config digest drift: derived "
            f"{derived_config_id} != pinned lean-set identity {expected_config_id}; "
            "STOP - re-registration requires a new ADR before use (ADR-0079); "
            "the pin is never edited to make a run pass"
        )
    out = _ensure_output_allowed(output_dir)
    if out.exists():
        raise LiveEIError(f"output directory already exists (refusing overwrite): {out}")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.mkdir(parents=False, exist_ok=False)

    with TemporaryDirectory(prefix="bil-675-load-") as tmp_str:
        tmp = Path(tmp_str)
        load_2024 = load_season(processed, 2024, (2024,), tmp, SEASON_PINS)
        load_2025 = _load_silver_season(processed, 2025, SILVER_2025_PIN, tmp)
    load_2026 = load_reconciled_2027_season_load(reconciled_dir)
    units_check = verify_units_and_compare_historical(load_2026, load_2024)
    if not units_check["two_pt_reaches_200"]:
        raise LiveEIError(f"2-pt basket unit check failed: {units_check}")

    crosswalk_manifest = json.loads((crosswalk_dir / "crosswalk_manifest.json").read_text("utf-8"))
    reconciled_manifest = json.loads(
        (reconciled_dir / "reconciled_2026_27_manifest.json").read_text("utf-8")
    )
    box_log_sha256 = _verify_box_log_hashes(crosswalk_dir, crosswalk_manifest)
    live_box_sha = box_log_sha256["player_game_logs.parquet"]
    logs_2025 = _load_box_logs(raw / "2025-26" / "issue-133-r3-v1", 2025)
    logs_2026 = _load_box_logs(crosswalk_dir, 2026)
    live_poss_sha = str(
        reconciled_manifest["outputs"]["model_row_2026_27_reconciled.parquet"]["sha256"]
    )
    live_obs_str = str(
        crosswalk_manifest["clocks"]["available_at_utc"]
        or reconciled_manifest["inputs"]["bentes_possessions_regular"]["observed_utc"]
    )
    live_obs_dt = _parse_utc(live_obs_str)
    historical_digests = {
        "rows_2024": SEASON_PINS[2024].row_manifest_sha256,
        "rows_2025": SILVER_2025_PIN.row_manifest_sha256,
        "box_2025": sha256_file(raw / "2025-26" / "issue-133-r3-v1" / "player_game_logs.parquet"),
    }
    base_input_ids = {
        "rows": {
            "2024-25": historical_digests["rows_2024"],
            "2025": historical_digests["rows_2025"],
            "2026": live_poss_sha,
        },
        "box_logs": {
            "2025": historical_digests["box_2025"],
            "2026": live_box_sha,
        },
        "spm_fit": spm_fit_sha,
    }

    analysis = _build_analysis([load_2024, load_2025, load_2026])
    logs_map: dict[int, Sequence[Appearance]] = {2025: logs_2025, 2026: logs_2026}
    hist_ts = datetime(2026, 7, 1, 12, 0, tzinfo=UTC)
    strict_captures = _strict_captures_for_season(
        analysis,
        logs_map,
        historical_retrieved_at=hist_ts,
        live_retrieved_at=live_obs_dt,
        live_box_sha=live_box_sha,
        live_poss_sha=live_poss_sha,
        historical_digests=historical_digests,
    )
    inputs = Inputs(
        analysis=analysis,
        spm=spm,
        logs=logs_map,
        config=ei_config,
        input_ids=base_input_ids,
        parents=parents,
        seasons=(2026,),
        captures=strict_captures,
        mode="strict_rolling",
    )
    published = refresh_origin(out, origin, inputs)
    refresh_manifest = json.loads((published.path / "manifest.json").read_text("utf-8"))
    published_config_id = ei_refresh_config_id([refresh_manifest])
    if published_config_id != expected_config_id:
        raise LiveEIError(
            "published origin config digest drift: derived "
            f"{published_config_id} != pinned {expected_config_id}; STOP and "
            "report (ADR-0079 re-registration) rather than editing pins"
        )
    verification = verify_published_origin(
        published.path, origin, expected_config_id=expected_config_id
    )
    cutoff = eastern_origin(origin)
    capture_before_cutoff = live_obs_dt < cutoff
    receipt_class = (
        "strict_rolling_post_observation"
        if capture_before_cutoff
        else "strict_rolling_reconstruction_from_later_bulk_capture"
    )
    # NB2 (#675 r1): a reconstruction-class origin is never a production
    # trial receipt, even when produced without --rehearsal. The label is
    # carried three ways (receipt_class, eligibility flag, warning) because
    # the refresh artifact itself does not carry it.
    production_receipt_eligible = bool(
        not rehearsal and clean and receipt_class == "strict_rolling_post_observation"
    )
    receipt_warning = (
        None
        if production_receipt_eligible
        else "NOT a production trial receipt: rehearsal="
        f"{bool(rehearsal)}, working_tree_clean={bool(clean)}, "
        f"receipt_class={receipt_class} (capture_observed_utc={live_obs_str}, "
        f"origin_cutoff_utc={cutoff.isoformat().replace('+00:00', 'Z')})"
    )
    producer_manifest: dict[str, Any] = {
        "version": VERSION,
        "issue": "#675",
        "parent_issue": "#668",
        "built_utc": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "origin": origin.isoformat(),
        "mode": "strict_rolling",
        "rehearsal": bool(rehearsal),
        "receipt_class": receipt_class,
        "production_receipt_eligible": production_receipt_eligible,
        "receipt_warning": receipt_warning,
        "capture_before_cutoff": bool(capture_before_cutoff),
        "capture_observed_utc": live_obs_str,
        "origin_cutoff_utc": cutoff.isoformat().replace("+00:00", "Z"),
        "git": {
            "head": head,
            "working_tree_clean": bool(clean),
            "repo_root": str(REPO_ROOT),
        },
        "config_id": published_config_id,
        "expected_config_id": expected_config_id,
        "refresh_manifest_working_tree_clean": refresh_manifest.get("working_tree_clean"),
        "refresh_manifest_code_commit": refresh_manifest.get("code_commit"),
        "artifact_id": published.artifact_id,
        "artifact_dir": str(published.path),
        "artifact_created": bool(published.created),
        "ratings_sha256": sha256_file(published.path / "ratings.csv"),
        "feed_dir": str(feed_dir) if feed_dir is not None else None,
        "box_log_sha256": box_log_sha256,
        "crosswalk_dir": str(crosswalk_dir),
        "reconciled_dir": str(reconciled_dir),
        "live_max_game_date": (crosswalk_manifest.get("clocks") or {}).get("max_game_date"),
        "eligibility": refresh_manifest.get("eligibility"),
        "coverage": refresh_manifest.get("coverage"),
        "source_resolution": refresh_manifest.get("source_resolution"),
        "units_and_historical_loader_verification": units_check,
        "verification": {
            "adapter": "ei_refresh_adapter",
            "checked_snapshot": {
                "season": verification["season"],
                "as_of": verification["as_of"],
                "players": verification["players"],
            },
            "provenance": verification["provenance"],
        },
        "elapsed_seconds": round(time.perf_counter() - started, 3),
    }
    _write_json_atomic(out / PRODUCER_MANIFEST, producer_manifest)
    return producer_manifest


def _resolve_feed_dirs(
    args: argparse.Namespace,
) -> tuple[Path, Path, Path | None]:
    """Resolve (crosswalk_dir, reconciled_dir, feed_dir) from CLI options.

    NB3 (#675 r1): the feed must be named explicitly — ``--feed-dir`` or
    both ``--crosswalk-dir`` and ``--reconciled-dir``. There is deliberately
    NO fallback to the stale issue-303/304 directories: a December origin
    must never be silently fit on the pre-December feed.
    """
    feed_dir: Path | None = getattr(args, "feed_dir", None)
    crosswalk_dir: Path | None = getattr(args, "crosswalk_dir", None)
    reconciled_dir: Path | None = getattr(args, "reconciled_dir", None)
    if feed_dir is not None:
        crosswalk_dir = crosswalk_dir or (feed_dir / "crosswalk")
        reconciled_dir = reconciled_dir or (feed_dir / "reconciled")
    if crosswalk_dir is None or reconciled_dir is None:
        raise LiveEIError(
            "--feed-dir is required (or both --crosswalk-dir and "
            "--reconciled-dir); refusing to default to a stale feed"
        )
    return crosswalk_dir, reconciled_dir, feed_dir


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Daily strict-rolling EI producer on the live 2026-27 feed (#675)"
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    produce = subparsers.add_parser(
        "produce", help="Publish one strict-rolling EI origin (exclusive-create output)"
    )
    produce.add_argument("--origin", required=True, help="Origin date YYYY-MM-DD")
    produce.add_argument(
        "--raw", type=Path, default=REPO_ROOT / "data" / "raw", help="data/raw directory"
    )
    produce.add_argument(
        "--processed",
        type=Path,
        default=REPO_ROOT / "data" / "processed",
        help="data/processed directory",
    )
    produce.add_argument(
        "--feed-dir",
        type=Path,
        default=None,
        help="live-feed-v1/<capture-date> dir from bil.data.live_2027_feed rebuild "
        "(required unless both --crosswalk-dir and --reconciled-dir are given)",
    )
    produce.add_argument("--crosswalk-dir", type=Path, default=None)
    produce.add_argument("--reconciled-dir", type=Path, default=None)
    produce.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="New output directory (defaults to <processed>/2026-27/ei-live-v1/<origin>)",
    )
    produce.add_argument(
        "--rehearsal",
        action="store_true",
        help="Permit a dirty working tree (recorded in the producer manifest)",
    )
    # B1 (#675 r1): deliberately NO --expected-config-id CLI option. The
    # CLI always runs under EI_REFRESH_CONFIG_ID_PIN (ADR-0079); the
    # expected_config_id parameter of produce_live_ei_origin exists for
    # synthetic tests/internal callers only and is not operator-overridable.
    args = parser.parse_args(argv)
    if args.command == "produce":
        origin = date.fromisoformat(args.origin)
        try:
            crosswalk_dir, reconciled_dir, feed_dir = _resolve_feed_dirs(args)
        except LiveEIError as error:
            produce.error(str(error))
        output_dir = args.output_dir or (
            args.processed / "2026-27" / "ei-live-v1" / origin.isoformat()
        )
        manifest = produce_live_ei_origin(
            origin,
            raw=args.raw,
            processed=args.processed,
            crosswalk_dir=crosswalk_dir,
            reconciled_dir=reconciled_dir,
            output_dir=output_dir,
            rehearsal=bool(args.rehearsal),
            feed_dir=feed_dir,
        )
        print(
            json.dumps(
                {
                    "version": manifest["version"],
                    "origin": manifest["origin"],
                    "receipt_class": manifest["receipt_class"],
                    "production_receipt_eligible": manifest["production_receipt_eligible"],
                    "config_id": manifest["config_id"],
                    "artifact_id": manifest["artifact_id"],
                    "players": manifest["verification"]["checked_snapshot"]["players"],
                    "elapsed_seconds": manifest["elapsed_seconds"],
                    "git_working_tree_clean": manifest["git"]["working_tree_clean"],
                    "output_dir": str(output_dir.resolve()),
                },
                indent=2,
            )
        )
        return 0
    parser.error(f"unknown command {args.command!r}")  # pragma: no cover
    return 2  # pragma: no cover


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
