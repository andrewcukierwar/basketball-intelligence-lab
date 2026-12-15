"""Lean daily DARKO DPM producer for 2026-27 (#676, parent #668).

Reproduces the frozen M11 ``darko_dpm`` method (Documented: M9.6 archive
``darko/m9_dpm_validation_v2.json``, SHA-256 ``b3cf2c9c...``) as a daily
producer on the reconciled 2026-27 feed, without modifying any existing
darko module:

* Kalman params: final ``params_no_age`` pinned at ``DEV_END = 2023-07-01``
  (``validation._load_kalman_params``).
* Box DPM: refit exactly as the frozen final refit -- season-end snapshots
  2018-2022 under the final Kalman params, contiguous RAPM targets at
  ``contiguous@<2022 season-end cutoff>``, ``fit_box_dpm`` with the archived
  selected kind/hyperparams (gbdt_i150) and ``train_cutoff = DEV_END``.
* On-court: ``fit_dpm_as_of`` with the archived temporal config (H730) and
  ridges (6000/12000), possessions and box appearances strictly before the
  origin cutoff.

Live identity is a NEW digest computed over (box-fit params hash, Kalman
params, temporal config, ridges, version); the frozen pin ``b3cf2c9c...``
is never reused (it is the M9.6 archive-file hash, a different domain).

Outputs are canonical per-origin parquet directories (the
``bil.evaluation.m11_ratings.canonical_parquet`` contract) plus a manifest.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import duckdb
import numpy as np

from bil.data.live_2027_reconciled import load_reconciled_2027_season_load
from bil.data.pilot_sources import sha256_file
from bil.evaluation.m11_ratings import RatingSnapshot
from bil.features.box import Appearance
from bil.features.box_build import load_appearances
from bil.models.darko import validation
from bil.models.darko.aging import load_birthdates
from bil.models.darko.dpm import (
    BoxDPMFit,
    DPMSnapshot,
    KalmanSkillTracker,
    ModelKind,
    fit_box_dpm,
    fit_dpm_as_of,
)
from bil.models.darko.kalman_skills import StatKalmanParams
from bil.models.ei_2025_silver_replay import SILVER_2025_PIN, _load_silver_season
from bil.models.expected_impact_outer import ADDENDUM, parse_config
from bil.models.lebron.validation import DARKO_ARCHIVE, DARKO_ARCHIVE_SHA256
from bil.models.rapm.multiseason import (
    SEASON_PINS,
    TEMPORAL_BY_NAME,
    Analysis,
    Scenario,
    SeasonLoad,
    Temporal,
    assemble,
    build_matrix,
    load_season,
)
from bil.models.spm_build import checked_file

MODEL_ID = "darko_dpm"
LIVE_VERSION = "darko-live-2027-v1"
DEV_END = validation.DEV_END
GOLD_SEASONS_FOR_DARKO = (2021, 2022, 2023, 2024)
BOX_FIT_SEASONS = (2018, 2019, 2020, 2021, 2022)


@dataclass(frozen=True)
class FrozenSelection:
    """Hyperparameters read (and digest-verified) from the M9.6 archive."""

    archive_version: str
    archive_sha256: str
    box_kind: ModelKind
    box_hyperparams: dict[str, Any]
    temporal_name: str
    offense_ridge: float
    defense_ridge: float
    input_sha256: dict[str, str]


def _canonical_json(payload: Any) -> bytes:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode()


def _sha256_json(payload: Any) -> str:
    return hashlib.sha256(_canonical_json(payload)).hexdigest()


def kalman_params_payload(
    params: Mapping[str, StatKalmanParams],
) -> dict[str, dict[str, float | str]]:
    return {
        code: {
            "feature_code": p.feature_code,
            "prior_mean": float(p.prior_mean),
            "prior_var": float(p.prior_var),
            "obs_var": float(p.obs_var),
            "q_day": float(p.q_day),
            "q_off": float(p.q_off),
            "rho_off": float(p.rho_off),
            "w_ref": float(p.w_ref),
        }
        for code, p in sorted(params.items())
    }


def _tree_payload(node: Any) -> dict[str, Any]:
    return {
        "leaf_value": float(node.leaf_value),
        "feature": int(node.feature),
        "threshold": float(node.threshold),
        "left": None if node.left is None else _tree_payload(node.left),
        "right": None if node.right is None else _tree_payload(node.right),
    }


def _gbdt_payload(model: Any) -> dict[str, Any] | None:
    if model is None:
        return None
    return {
        "base_score": float(model.base_score),
        "learning_rate": float(model.learning_rate),
        "trees": [_tree_payload(t) for t in model.trees],
    }


def _ridge_payload(model: Any) -> dict[str, Any] | None:
    if model is None:
        return None
    return {
        "coef": [float(v) for v in np.asarray(model.coef, dtype=np.float64).tolist()],
        "intercept": float(model.intercept),
    }


def box_fit_payload(fit: BoxDPMFit) -> dict[str, Any]:
    return {
        "model_kind": fit.model_kind,
        "train_cutoff": fit.train_cutoff.isoformat(),
        "feature_names": list(fit.feature_names),
        "mean": [float(v) for v in fit.mean.tolist()],
        "scale": [float(v) for v in fit.scale.tolist()],
        "ridge_off": _ridge_payload(fit.ridge_off),
        "ridge_def": _ridge_payload(fit.ridge_def),
        "gbdt_off": _gbdt_payload(fit.gbdt_off),
        "gbdt_def": _gbdt_payload(fit.gbdt_def),
        "base_off_var": float(fit.base_off_var),
        "base_def_var": float(fit.base_def_var),
        "hyperparams": dict(sorted(fit.hyperparams.items())),
        "train_rows": int(fit.train_rows),
    }


def box_fit_params_hash(fit: BoxDPMFit) -> str:
    return _sha256_json(box_fit_payload(fit))


def temporal_payload(temporal: Temporal) -> dict[str, Any]:
    return {
        "name": temporal.name,
        "max_age_days": int(temporal.max_age_days),
        "half_life_days": None
        if temporal.half_life_days is None
        else float(temporal.half_life_days),
    }


def compute_config_hash(
    *,
    box_hash: str,
    kalman_params: Mapping[str, StatKalmanParams],
    temporal: Temporal,
    offense_ridge: float,
    defense_ridge: float,
    version: str = LIVE_VERSION,
) -> str:
    """NEW live config digest; never the frozen ``b3cf2c9c...`` archive hash."""
    payload = {
        "model_id": MODEL_ID,
        "version": version,
        "box_fit_params_hash": box_hash,
        "box_fit_train_cutoff": DEV_END.isoformat(),
        "kalman_params": kalman_params_payload(kalman_params),
        "kalman_train_cutoff": DEV_END.isoformat(),
        "temporal": temporal_payload(temporal),
        "offense_ridge": float(offense_ridge),
        "defense_ridge": float(defense_ridge),
    }
    digest = _sha256_json(payload)
    if digest == DARKO_ARCHIVE_SHA256:
        raise ValueError("live config hash collided with the frozen archive pin")
    return digest


def load_frozen_selection(
    processed: Path,
) -> tuple[FrozenSelection, dict[str, Path], dict[str, str]]:
    """Read the M9.6 archive under its frozen pin; verify its recorded inputs."""
    archive_path = checked_file(processed / DARKO_ARCHIVE, DARKO_ARCHIVE_SHA256)
    archive = json.loads(archive_path.read_text(encoding="utf-8"))
    box = archive["dev_selection"]["box_dpm"]
    tuning = archive["dev_selection"]["oncourt_and_calibration"]
    input_sha = {str(k): str(v) for k, v in archive["protocol"]["input_sha256"].items()}
    paths: dict[str, Path] = {}
    for rel in (validation.SKILLS_BENCH, validation.AGE_PARQUET, validation.TARGETS_CSV):
        path = processed / rel.relative_to("data/processed")
        checked_file(path, input_sha[path.name])
        paths[path.name] = path
    selection = FrozenSelection(
        archive_version=str(archive["version"]),
        archive_sha256=DARKO_ARCHIVE_SHA256,
        box_kind=str(box["selected_kind"]),  # type: ignore[arg-type]
        box_hyperparams=dict(box["selected_hyperparams"]),
        temporal_name=str(tuning["selected_temporal"]),
        offense_ridge=float(tuning["selected_penalties"]["offense_ridge"]),
        defense_ridge=float(tuning["selected_penalties"]["defense_ridge"]),
        input_sha256=input_sha,
    )
    if selection.box_kind not in ("ridge", "gbdt", "blend"):
        raise ValueError(f"unexpected frozen box kind {selection.box_kind!r}")
    return selection, paths, input_sha


def fit_frozen_box_fit(
    logs: Mapping[int, Sequence[Appearance]],
    kalman_params: Mapping[str, StatKalmanParams],
    birthdates: Mapping[str, date],
    targets_path: Path,
    selection: FrozenSelection,
) -> BoxDPMFit:
    """Final frozen refit: 2018-2022 season-end snapshots, archived hyperparams."""
    targets = validation._load_contiguous_targets(targets_path)
    snaps = validation._build_season_end_snapshots(logs, kalman_params, birthdates, BOX_FIT_SEASONS)
    origin = f"contiguous@{snaps[BOX_FIT_SEASONS[-1]].cutoff}"
    dataset = validation._assemble_box_dataset(
        targets[origin], BOX_FIT_SEASONS, snaps, kalman_params, birthdates
    )
    return fit_box_dpm(
        dataset[0],
        dataset[2],
        dataset[3],
        dataset[4],
        dataset[5],
        model_kind=selection.box_kind,
        train_cutoff=DEV_END,
        **selection.box_hyperparams,
    )


def assert_crosswalk_exact(crosswalk_dir: Path) -> dict[str, Any]:
    """Assert every player-crosswalk row is ``exact``; return counts and hashes.

    When ``crosswalk_manifest.json`` is present (both real bundles carry
    one), the player/team game-log SHA-256s — and the player-crosswalk
    SHA-256 when pinned — must match its ``outputs`` pins before any log
    is loaded (NB-2, review r1). Fails closed on any mismatch.
    """
    crosswalk_path = crosswalk_dir / "player_crosswalk.parquet"
    logs_path = crosswalk_dir / "player_game_logs.parquet"
    team_logs_path = crosswalk_dir / "team_game_logs.parquet"
    with duckdb.connect() as conn:
        rows = conn.execute(
            "SELECT CAST(match_status AS VARCHAR), count(*) FROM read_parquet(?) "
            "GROUP BY 1 ORDER BY 1",
            [str(crosswalk_path)],
        ).fetchall()
    counts = {str(k): int(v) for k, v in rows}
    if set(counts) != {"exact"}:
        raise ValueError(f"player crosswalk is not all-exact: {counts}")
    hashes = {
        "player_crosswalk_sha256": sha256_file(crosswalk_path),
        "player_game_logs_sha256": sha256_file(logs_path),
        "team_game_logs_sha256": sha256_file(team_logs_path),
    }
    manifest_path = crosswalk_dir / "crosswalk_manifest.json"
    if manifest_path.exists():
        outputs = json.loads(manifest_path.read_text(encoding="utf-8")).get("outputs", {})
        required = {
            "player_game_logs.parquet": hashes["player_game_logs_sha256"],
            "team_game_logs.parquet": hashes["team_game_logs_sha256"],
        }
        for name, actual in required.items():
            entry = outputs.get(name)
            if not isinstance(entry, dict) or entry.get("sha256") != actual:
                raise ValueError(
                    f"crosswalk manifest pin mismatch for {name}: "
                    f"manifest={None if entry is None else entry.get('sha256')} actual={actual}"
                )
        pinned = outputs.get("player_crosswalk.parquet")
        if pinned is not None and (
            not isinstance(pinned, dict)
            or pinned.get("sha256") != hashes["player_crosswalk_sha256"]
        ):
            raise ValueError("crosswalk manifest pin mismatch for player_crosswalk.parquet")
        hashes["crosswalk_manifest_sha256"] = sha256_file(manifest_path)
    return {**hashes, "match_status_counts": counts}


def resolve_feed_dirs(
    *,
    feed_dir: Path | None,
    reconciled_dir: Path | None,
    crosswalk_dir: Path | None,
) -> tuple[Path, Path]:
    """Resolve a #675 live-feed root (``reconciled/`` + ``crosswalk/``) or explicit dirs."""
    if feed_dir is not None:
        reconciled_dir = reconciled_dir or feed_dir / "reconciled"
        crosswalk_dir = crosswalk_dir or feed_dir / "crosswalk"
        for sub in (reconciled_dir, crosswalk_dir):
            if not sub.is_dir():
                raise ValueError(f"--feed-dir subdir does not exist: {sub}")
    if reconciled_dir is None or crosswalk_dir is None:
        raise ValueError("reconciled_dir and crosswalk_dir are required (or pass --feed-dir)")
    return reconciled_dir, crosswalk_dir


def reconciled_games_before(analysis: Analysis, cutoff: date, *, season: int = 2026) -> set[str]:
    """Reconciled-feed game IDs with possessions strictly before ``cutoff``."""
    rows = analysis.rows
    mask = (rows.season == season) & (rows.day < cutoff.toordinal())
    return {rows.game_ids[int(g)] for g in np.unique(rows.game[mask])}


def box_games_before(appearances: Sequence[Appearance], cutoff: date) -> set[str]:
    return {a.game_id for a in appearances if a.game_date < cutoff}


def assert_box_covers_reconciled(
    analysis: Analysis, logs_2026: Sequence[Appearance], cutoff: date
) -> None:
    """Fail closed if any pre-origin reconciled game lacks box appearances (NB-1).

    Guards against mismatched reconciled/crosswalk pairing (e.g. upgrading
    ``--reconciled-dir`` while forgetting ``--crosswalk-dir``).
    """
    missing = reconciled_games_before(analysis, cutoff) - box_games_before(logs_2026, cutoff)
    if missing:
        shown = sorted(missing)[:5]
        raise ValueError(
            f"box logs do not cover {len(missing)} pre-origin reconciled game(s) "
            f"before {cutoff.isoformat()} (crosswalk/reconciled pairing mismatch?): {shown}"
        )


def load_box_logs(directory: Path, season_start_year: int) -> list[Appearance]:
    with duckdb.connect() as conn:
        apps, _ = load_appearances(conn, directory, season_start_year=season_start_year)
    return apps


def build_analysis(loads: Sequence[SeasonLoad]) -> Analysis:
    rows = assemble(loads)
    design = build_matrix(rows.offense, rows.defense)
    return Analysis(rows, design, Scenario("primary", np.ones(len(rows), dtype=bool)), [], [])


def load_gold_darko_loads(processed: Path, temp: Path) -> list[SeasonLoad]:
    return [
        load_season(processed, s, GOLD_SEASONS_FOR_DARKO, temp, SEASON_PINS)
        for s in GOLD_SEASONS_FOR_DARKO
    ]


def load_loads_2026(processed: Path, reconciled_dir: Path, temp: Path) -> list[SeasonLoad]:
    """Frozen silver-benchmark loads (2021-2024 gold + 2025 silver) + 2026 reconciled.

    H730 has ``max_age_days=1825``, so truncating to EI's [2024, 2025, 2026]
    loads would alter the decayed tail; the frozen method's load set is kept.
    """
    return [
        *load_gold_darko_loads(processed, temp),
        _load_silver_season(processed, 2025, SILVER_2025_PIN, temp),
        load_reconciled_2027_season_load(reconciled_dir),
    ]


def load_loads_2025_silver(processed: Path, temp: Path) -> list[SeasonLoad]:
    """Exactly the validation silver-benchmark load set (parity replay)."""
    return [
        *load_gold_darko_loads(processed, temp),
        _load_silver_season(processed, 2025, SILVER_2025_PIN, temp),
    ]


def load_historical_logs(raw: Path) -> dict[int, list[Appearance]]:
    addendum = parse_config(ADDENDUM.read_text(encoding="utf-8"))
    logs, _games = validation._load_all_logs_and_games(raw, addendum)
    return logs


def season_of(day: date) -> int:
    return day.year if day.month >= 7 else day.year - 1


def snapshot_rows(
    snap: DPMSnapshot,
    *,
    season: int,
    config_hash: str,
    fit_through: date,
) -> dict[str, Any]:
    """Validate via ``RatingSnapshot`` and return canonical column arrays."""
    snapshot = RatingSnapshot(
        MODEL_ID,
        config_hash,
        snap.cutoff,
        season,
        np.asarray(snap.player_ids, dtype=np.int64),
        np.asarray(snap.offense, dtype=np.float64),
        np.asarray(snap.defense, dtype=np.float64),
        np.asarray(snap.total_std, dtype=np.float64),
    )
    if fit_through >= snap.cutoff:
        raise ValueError("fit_through must be strictly before as_of_date")
    return {
        "model_id": MODEL_ID,
        "config_hash": config_hash,
        "clock_type": "pregame",
        "season": int(season),
        "as_of_date": snap.cutoff,
        "fit_through": fit_through,
        "player_id": snapshot.player_id,
        "o_impact": snapshot.o_impact,
        "d_impact": snapshot.d_impact,
        "total_impact": snapshot.total_impact,
        "uncertainty_std": snapshot.uncertainty_std,
    }


def compute_fit_through(
    analysis: Analysis,
    all_apps: Sequence[Appearance],
    cutoff: date,
    temporal: Temporal,
) -> date:
    """Last date actually used: max(window possession day, box appearance day) < cutoff."""
    index, _weights = analysis.window(cutoff, temporal)
    poss_max = int(np.max(analysis.rows.day[index])) if index.size else 0
    app_max = max((a.game_date.toordinal() for a in all_apps if a.game_date < cutoff), default=0)
    return date.fromordinal(max(poss_max, app_max))


def fit_origin(
    *,
    analysis: Analysis,
    tracker: KalmanSkillTracker,
    all_apps: Sequence[Appearance],
    cutoff: date,
    season: int,
    box_fit: BoxDPMFit,
    kalman_params: Mapping[str, StatKalmanParams],
    birthdates: Mapping[str, date],
    temporal: Temporal,
    offense_ridge: float,
    defense_ridge: float,
    config_hash: str,
) -> tuple[DPMSnapshot, dict[str, Any]]:
    skill = tracker.advance_to(cutoff)
    snap = fit_dpm_as_of(
        analysis,
        cutoff=cutoff,
        skill_snapshot=skill,
        box_fit=box_fit,
        kalman_params=kalman_params,
        birthdates=birthdates,
        temporal=temporal,
        offense_ridge=offense_ridge,
        defense_ridge=defense_ridge,
        label=f"darko_live:{cutoff.isoformat()}",
    )
    fit_through = compute_fit_through(analysis, all_apps, cutoff, temporal)
    rows = snapshot_rows(snap, season=season, config_hash=config_hash, fit_through=fit_through)
    return snap, rows


def _repo_root() -> Path:
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / ".git").exists():
            return parent
    return here.parents[3]


def _git_info(repo: Path) -> dict[str, Any]:
    def _run(args: list[str]) -> str | None:
        try:
            out = subprocess.run(
                ["git", "-C", str(repo), *args],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
        except OSError:
            return None
        return out.stdout.strip() if out.returncode == 0 else None

    status = _run(["status", "--porcelain"])
    return {
        "head": _run(["rev-parse", "HEAD"]),
        "clean": status == "" if status is not None else False,
    }


def _check_output_root(output_root: Path) -> Path:
    resolved = output_root.resolve()
    repo = _repo_root().resolve()
    allowed_suffix = Path("data/processed/2026-27/darko-live-v1")
    if resolved.is_relative_to(repo) and not str(resolved).endswith(str(allowed_suffix)):
        raise ValueError(f"refusing output inside the code repo: {resolved}")
    return resolved


def write_origin(
    output_root: Path,
    cutoff: date,
    rows: Mapping[str, Any],
    manifest: Mapping[str, Any],
) -> Path:
    """Exclusive-create ``<output_root>/<origin>/{ratings.parquet,manifest.json}``."""
    root = _check_output_root(output_root)
    root.mkdir(parents=True, exist_ok=True)
    origin_dir = root / cutoff.isoformat()
    origin_dir.mkdir(parents=False, exist_ok=False)  # exclusive-create
    parquet_path = origin_dir / "ratings.parquet"
    with duckdb.connect() as conn:
        conn.execute(
            "CREATE TABLE ratings (model_id VARCHAR, config_hash VARCHAR, clock_type VARCHAR, "
            "season INTEGER, as_of_date DATE, fit_through DATE, player_id BIGINT, "
            "o_impact DOUBLE, d_impact DOUBLE, total_impact DOUBLE, uncertainty_std DOUBLE)"
        )
        # Insert via bound lists (one unnest per player-keyed column).
        args: list[Any] = [
            rows["model_id"],
            rows["config_hash"],
            rows["clock_type"],
            int(rows["season"]),
            rows["as_of_date"],
            rows["fit_through"],
            [int(v) for v in np.asarray(rows["player_id"]).tolist()],
            [float(v) for v in np.asarray(rows["o_impact"]).tolist()],
            [float(v) for v in np.asarray(rows["d_impact"]).tolist()],
            [float(v) for v in np.asarray(rows["total_impact"]).tolist()],
            [float(v) for v in np.asarray(rows["uncertainty_std"]).tolist()],
        ]
        conn.execute(
            "INSERT INTO ratings SELECT ?, ?, ?, ?, ?, ?, unnest(?), unnest(?), unnest(?), "
            "unnest(?), unnest(?)",
            args,
        )
        conn.execute(
            f"COPY ratings TO '{str(parquet_path).replace(chr(39), chr(39) * 2)}' (FORMAT parquet)"
        )
    with (origin_dir / "manifest.json").open("x", encoding="utf-8") as fh:
        fh.write(json.dumps(dict(manifest), indent=2, sort_keys=True) + "\n")
    return origin_dir


def produce_2026(
    *,
    raw: Path,
    processed: Path,
    crosswalk_dir: Path | None = None,
    reconciled_dir: Path | None = None,
    feed_dir: Path | None = None,
    output_root: Path,
    origins: Sequence[date],
    temp_dir: Path | None = None,
) -> dict[str, Any]:
    reconciled_dir, crosswalk_dir = resolve_feed_dirs(
        feed_dir=feed_dir, reconciled_dir=reconciled_dir, crosswalk_dir=crosswalk_dir
    )
    started = time.perf_counter()
    selection, input_paths, input_sha = load_frozen_selection(processed)
    kalman_params = validation._load_kalman_params(input_paths[validation.SKILLS_BENCH.name])
    birthdates = load_birthdates(input_paths[validation.AGE_PARQUET.name])
    temporal = TEMPORAL_BY_NAME[selection.temporal_name]

    crosswalk_info = assert_crosswalk_exact(crosswalk_dir)
    reconciled_manifest = json.loads(
        (reconciled_dir / "reconciled_2026_27_manifest.json").read_text(encoding="utf-8")
    )
    reconciled_rows = reconciled_dir / "model_row_2026_27_reconciled.parquet"
    reconciled_sha = sha256_file(reconciled_rows)
    expected_recon = reconciled_manifest["outputs"][reconciled_rows.name]["sha256"]
    if reconciled_sha != expected_recon:
        raise ValueError("reconciled rows SHA-256 mismatch with its manifest")

    logs = load_historical_logs(raw)
    logs_2026 = load_box_logs(crosswalk_dir, 2026)
    all_logs: dict[int, list[Appearance]] = {**logs, 2026: logs_2026}
    box_fit = fit_frozen_box_fit(
        all_logs,
        kalman_params,
        birthdates,
        input_paths[validation.TARGETS_CSV.name],
        selection,
    )
    box_hash = box_fit_params_hash(box_fit)
    config_hash = compute_config_hash(
        box_hash=box_hash,
        kalman_params=kalman_params,
        temporal=temporal,
        offense_ridge=selection.offense_ridge,
        defense_ridge=selection.defense_ridge,
    )

    def _loads(temp: Path) -> Analysis:
        return build_analysis(load_loads_2026(processed, reconciled_dir, temp))

    if temp_dir is not None:
        temp_dir.mkdir(parents=True, exist_ok=True)
        sandbox: Any = TemporaryDirectory(prefix="bil-676-load-", dir=str(temp_dir))
    else:
        sandbox = TemporaryDirectory(prefix="bil-676-load-")
    with sandbox as tmp:
        analysis = _loads(Path(tmp))
    all_apps = [a for s in sorted(all_logs) for a in all_logs[s]]
    tracker = KalmanSkillTracker(all_apps, kalman_params, birthdates)

    # NB-1 fail-closed pairing check for every origin, before any output.
    for cutoff in sorted(origins):
        assert_box_covers_reconciled(analysis, logs_2026, cutoff)

    git = _git_info(_repo_root())
    summaries: list[dict[str, Any]] = []
    for cutoff in sorted(origins):
        if season_of(cutoff) != 2026:
            raise ValueError(f"2026 producer requires a season-2026 origin, got {cutoff}")
        t0 = time.perf_counter()
        snap, rows = fit_origin(
            analysis=analysis,
            tracker=tracker,
            all_apps=all_apps,
            cutoff=cutoff,
            season=2026,
            box_fit=box_fit,
            kalman_params=kalman_params,
            birthdates=birthdates,
            temporal=temporal,
            offense_ridge=selection.offense_ridge,
            defense_ridge=selection.defense_ridge,
            config_hash=config_hash,
        )
        fit_seconds = time.perf_counter() - t0
        manifest: dict[str, Any] = {
            "model_id": MODEL_ID,
            "version": LIVE_VERSION,
            "config_hash": config_hash,
            "box_fit_params_hash": box_hash,
            "box_fit": {
                "model_kind": box_fit.model_kind,
                "train_cutoff": box_fit.train_cutoff.isoformat(),
                "train_rows": int(box_fit.train_rows),
                "hyperparams": dict(sorted(box_fit.hyperparams.items())),
            },
            "kalman_train_cutoff": DEV_END.isoformat(),
            "temporal": temporal_payload(temporal),
            "offense_ridge": selection.offense_ridge,
            "defense_ridge": selection.defense_ridge,
            "frozen_archive_sha256": selection.archive_sha256,
            "frozen_archive_version": selection.archive_version,
            "season": 2026,
            "as_of_date": cutoff.isoformat(),
            "fit_through": rows["fit_through"].isoformat(),
            "clock_type": "pregame",
            "players": int(np.asarray(rows["player_id"]).size),
            "inputs_sha256": {
                **{k: input_sha[k] for k in sorted(input_sha)},
                "reconciled_rows": reconciled_sha,
                "reconciled_manifest": sha256_file(
                    reconciled_dir / "reconciled_2026_27_manifest.json"
                ),
                **{k: v for k, v in crosswalk_info.items() if k.endswith("sha256")},
            },
            "reconciled_dir": str(reconciled_dir),
            "feed_dir": None if feed_dir is None else str(feed_dir),
            "crosswalk_match_status_counts": crosswalk_info["match_status_counts"],
            "git": git,
            "fit_seconds": round(fit_seconds, 3),
        }
        origin_dir = write_origin(output_root, cutoff, rows, manifest)
        summaries.append(
            {
                "origin": cutoff.isoformat(),
                "dir": str(origin_dir),
                "players": manifest["players"],
                "fit_through": manifest["fit_through"],
                "config_hash": config_hash,
                "ratings_sha256": sha256_file(origin_dir / "ratings.parquet"),
                "fit_seconds": round(fit_seconds, 3),
            }
        )
    return {
        "setup_and_fit_seconds": round(time.perf_counter() - started, 3),
        "origins": summaries,
        "config_hash": config_hash,
        "box_fit_params_hash": box_hash,
    }


def parity_check_2025(
    *,
    raw: Path,
    processed: Path,
    cache_path: Path,
    origins: Sequence[date],
    temp_dir: Path | None = None,
) -> dict[str, Any]:
    """Replay season-2025 origins through the producer path vs the frozen cache."""
    selection, input_paths, _sha = load_frozen_selection(processed)
    kalman_params = validation._load_kalman_params(input_paths[validation.SKILLS_BENCH.name])
    birthdates = load_birthdates(input_paths[validation.AGE_PARQUET.name])
    temporal = TEMPORAL_BY_NAME[selection.temporal_name]
    logs = load_historical_logs(raw)
    box_fit = fit_frozen_box_fit(
        logs, kalman_params, birthdates, input_paths[validation.TARGETS_CSV.name], selection
    )
    config_hash = compute_config_hash(
        box_hash=box_fit_params_hash(box_fit),
        kalman_params=kalman_params,
        temporal=temporal,
        offense_ridge=selection.offense_ridge,
        defense_ridge=selection.defense_ridge,
    )
    if temp_dir is not None:
        temp_dir.mkdir(parents=True, exist_ok=True)
        sandbox: Any = TemporaryDirectory(prefix="bil-676-parity-", dir=str(temp_dir))
    else:
        sandbox = TemporaryDirectory(prefix="bil-676-parity-")
    with sandbox as tmp:
        analysis = build_analysis(load_loads_2025_silver(processed, Path(tmp)))
    all_apps = [a for s in sorted(logs) for a in logs[s]]
    tracker = KalmanSkillTracker(all_apps, kalman_params, birthdates)

    frozen: dict[date, dict[int, tuple[float, float, float]]] = {}
    with duckdb.connect(str(cache_path), read_only=True) as conn:
        for day, pid, off, defn, unc in conn.execute(
            "SELECT as_of_date, player_id, o_impact, d_impact, uncertainty_std "
            "FROM ratings WHERE model_id = ?",
            [MODEL_ID],
        ).fetchall():
            if day in origins:
                frozen.setdefault(day, {})[int(pid)] = (float(off), float(defn), float(unc))

    results: list[dict[str, Any]] = []
    for cutoff in sorted(origins):
        _snap, rows = fit_origin(
            analysis=analysis,
            tracker=tracker,
            all_apps=all_apps,
            cutoff=cutoff,
            season=season_of(cutoff),
            box_fit=box_fit,
            kalman_params=kalman_params,
            birthdates=birthdates,
            temporal=temporal,
            offense_ridge=selection.offense_ridge,
            defense_ridge=selection.defense_ridge,
            config_hash=config_hash,
        )
        mine = {
            int(p): (float(o), float(d), float(u))
            for p, o, d, u in zip(
                np.asarray(rows["player_id"]).tolist(),
                np.asarray(rows["o_impact"]).tolist(),
                np.asarray(rows["d_impact"]).tolist(),
                np.asarray(rows["uncertainty_std"]).tolist(),
                strict=True,
            )
        }
        ref = frozen.get(cutoff, {})
        common = sorted(set(mine) & set(ref))

        def _maxdiff(idx: int, total: bool = False) -> float:
            if not common:
                return float("nan")
            if total:
                return max(abs((mine[p][0] + mine[p][1]) - (ref[p][0] + ref[p][1])) for p in common)
            return max(abs(mine[p][idx] - ref[p][idx]) for p in common)

        results.append(
            {
                "origin": cutoff.isoformat(),
                "season": season_of(cutoff),
                "producer_players": len(mine),
                "frozen_players": len(ref),
                "common_players": len(common),
                "only_producer": sorted(set(mine) - set(ref))[:20],
                "only_frozen": sorted(set(ref) - set(mine))[:20],
                "max_abs_delta": {
                    "o_impact": _maxdiff(0),
                    "d_impact": _maxdiff(1),
                    "total_impact": _maxdiff(0, total=True),
                    "uncertainty_std": _maxdiff(2),
                },
            }
        )
    return {"cache": str(cache_path), "origins": results, "config_hash": config_hash}


def _parse_dates(raw: str) -> list[date]:
    return [date.fromisoformat(part) for part in raw.split(",") if part.strip()]


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Lean daily darko_dpm producer for 2026-27 (#676)")
    parser.add_argument("--raw", type=Path, default=Path("data/raw"))
    parser.add_argument("--processed", type=Path, default=Path("data/processed"))
    parser.add_argument("--reconciled-dir", type=Path, default=None)
    parser.add_argument("--crosswalk-dir", type=Path, default=None)
    parser.add_argument(
        "--feed-dir",
        type=Path,
        default=None,
        help="one #675 live-feed root holding reconciled/ + crosswalk/ (documented daily path)",
    )
    parser.add_argument("--output-root", type=Path, default=None)
    parser.add_argument("--origins", default="2026-11-15,2026-11-30")
    parser.add_argument("--temp-dir", type=Path, default=None)
    parser.add_argument(
        "--parity-2025", action="store_true", help="replay season-2025 origins vs frozen cache"
    )
    parser.add_argument("--parity-cache", type=Path, default=None)
    parser.add_argument("--parity-output", type=Path, default=None)
    parser.add_argument("--parity-origins", default="2025-12-01")
    args = parser.parse_args(argv)

    processed: Path = args.processed
    if args.parity_2025:
        if args.parity_cache is None or args.parity_output is None:
            parser.error("--parity-cache and --parity-output are required with --parity-2025")
        report = parity_check_2025(
            raw=args.raw,
            processed=processed,
            cache_path=args.parity_cache,
            origins=_parse_dates(args.parity_origins),
            temp_dir=args.temp_dir,
        )
        out: Path = args.parity_output
        if out.exists():
            raise FileExistsError(out)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("x", encoding="utf-8") as fh:
            fh.write(json.dumps(report, indent=2, sort_keys=True) + "\n")
        print(json.dumps(report, indent=2, sort_keys=True))
        return 0

    reconciled_dir = args.reconciled_dir
    crosswalk_dir = args.crosswalk_dir
    if args.feed_dir is None:
        reconciled_dir = reconciled_dir or (
            processed / "2026-27" / "issue-304-silver-reconciled-v1"
        )
        crosswalk_dir = crosswalk_dir or (processed / "2026-27" / "issue-303-espn-box-crosswalk-v1")
    output_root = args.output_root or (processed / "2026-27" / "darko-live-v1")
    summaries = produce_2026(
        raw=args.raw,
        processed=processed,
        crosswalk_dir=crosswalk_dir,
        reconciled_dir=reconciled_dir,
        feed_dir=args.feed_dir,
        output_root=output_root,
        origins=_parse_dates(args.origins),
        temp_dir=args.temp_dir,
    )
    print(json.dumps(summaries, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
