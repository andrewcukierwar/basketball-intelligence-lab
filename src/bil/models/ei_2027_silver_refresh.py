"""Daily Expected Impact (#43) refresh replay on reconciled 2026–27 silver possessions (#304).

Feeds reconciled 2026–27 ``silver_preliminary`` possessions (``bil.data.live_2027_reconciled``)
and independent 2026–27 ESPN box parents (``#303`` crosswalk) alongside 2024–25 gold and 2025–26
silver seasons through the real #43 refresh engine (``bil.refresh.refresh_origin``).

Produces:
* Real #43 EI rating snapshots (``ratings.csv``, ``manifest.json``, ``sources.json``) for two
  captured historical rehearsal origins (``2026-11-15``, ``2026-12-01``) and one post-observation
  ``strict_rolling`` origin (``2026-12-03``), explicitly distinguishing historical rehearsal dates
  from genuine post-observation receipts.
* Operational drill proofs via #43 for retry idempotence, partial/non-final capture exclusion,
  and late corrections reproducing the prior as-of result while a later origin sees the revision.
* A ``coverage_freshness_report.json`` summarizing units verification, historical loader
  comparison, per-origin EI coverage/freshness, and drill outcomes.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import duckdb
import numpy as np

from bil.data.live_2027_reconciled import (
    load_reconciled_2027_season_load,
    verify_units_and_compare_historical,
)
from bil.data.live_silver_bridge import _write_json_atomic
from bil.data.pilot_sources import sha256_file
from bil.evaluation.eligibility import eastern_origin
from bil.features.box import Appearance
from bil.features.box_build import load_appearances
from bil.models.ei_2025_silver_replay import SILVER_2025_PIN, _load_silver_season
from bil.models.expected_impact import SPM_MANIFEST, SPM_RUN, WINDOW, spm_fit
from bil.models.expected_impact_outer import ADDENDUM, parse_config
from bil.models.rapm.multiseason import (
    SEASON_PINS,
    Analysis,
    Scenario,
    SeasonLoad,
    assemble,
    build_matrix,
    load_season,
)
from bil.models.spm_build import checked_file, read_json
from bil.refresh import Inputs, refresh_origin
from bil.refresh_sources import (
    Capture,
    GameRecord,
    box_capture,
    possession_captures,
    resolve,
)

VERSION = "ei-2027-silver-refresh-issue-304-v1"
DEFAULT_REHEARSAL_ORIGINS: tuple[date, date] = (date(2026, 11, 15), date(2026, 12, 1))
DEFAULT_POST_OBS_ORIGIN: date = date(2026, 12, 3)


def _parse_utc(raw: str) -> datetime:
    return datetime.fromisoformat(raw.replace("Z", "+00:00")).astimezone(UTC)


def _load_box_logs(directory: Path, season_start_year: int) -> list[Appearance]:
    with duckdb.connect() as conn:
        apps, _ = load_appearances(conn, directory, season_start_year=season_start_year)
    return apps


def _build_analysis(loads: Sequence[SeasonLoad]) -> Analysis:
    rows = assemble(loads)
    design = build_matrix(rows.offense, rows.defense)
    return Analysis(rows, design, Scenario("primary", np.ones(len(rows), dtype=bool)), [], [])


def _ratings_summary(ratings_path: Path) -> dict[str, Any]:
    rows: list[dict[str, str]] = []
    with ratings_path.open(newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            rows.append(row)
    totals = [float(r["rating_total"]) for r in rows]
    ranked = sorted(rows, key=lambda r: float(r["rating_total"]), reverse=True)
    top5 = [
        {
            "player_id": r["player_id"],
            "rating_total": round(float(r["rating_total"]), 3),
            "rating_offense": round(float(r["rating_offense"]), 3),
            "rating_defense": round(float(r["rating_defense"]), 3),
            "window_possessions": int(float(r["window_possessions"])),
        }
        for r in ranked[:5]
    ]
    return {
        "players": len(rows),
        "mean_total": round(float(np.mean(totals)), 4) if totals else None,
        "std_total": round(float(np.std(totals)), 4) if totals else None,
        "min_total": round(float(min(totals)), 4) if totals else None,
        "max_total": round(float(max(totals)), 4) if totals else None,
        "top5": top5,
        "ratings_sha256": sha256_file(ratings_path),
    }


def _strict_captures_for_season(
    analysis: Analysis,
    logs: Mapping[int, Sequence[Appearance]],
    *,
    historical_retrieved_at: datetime,
    live_retrieved_at: datetime,
    live_box_sha: str,
    live_poss_sha: str,
    historical_digests: Mapping[str, str],
) -> tuple[Capture, ...]:
    """Build per-game ``Capture`` objects with explicit UTC observation clocks and finality."""
    captures: list[Capture] = []
    for season, appearances in sorted(logs.items()):
        is_live = season == 2026
        captures.append(
            box_capture(
                f"box_logs/{season}",
                live_box_sha
                if is_live
                else historical_digests.get(f"box_{season}", f"pin_{season}"),
                live_retrieved_at if is_live else historical_retrieved_at,
                appearances,
                final=True,
            )
        )
    row_pins = {
        "2024-25": historical_digests.get("rows_2024", "pin_2024"),
        "2025": historical_digests.get("rows_2025", "pin_2025"),
        "2026": live_poss_sha,
    }
    base_poss = possession_captures(analysis.rows, row_pins)
    for cap in base_poss:
        is_live = cap.source == "possessions/2026"
        retrieved = live_retrieved_at if is_live else historical_retrieved_at
        games = {
            gid: GameRecord(rec.game_date, rec.content_sha256, finalized_at=retrieved, final=True)
            for gid, rec in cap.games.items()
        }
        captures.append(Capture(cap.source, cap.capture_id, retrieved, games))
    return tuple(captures)


def _apply_game_revision(
    load: SeasonLoad,
    *,
    target_game_id: str,
    delta_points: float = 1.0,
) -> SeasonLoad:
    """Return a copy of ``load`` with one possession in ``target_game_id`` revised."""
    new_data = {k: np.array(v, copy=True) for k, v in load.data.items()}
    gids = new_data["game_id"].astype(str)
    idxs = np.flatnonzero(gids == target_game_id)
    if idxs.size == 0:
        raise ValueError(f"target game {target_game_id} not found in SeasonLoad")
    pts = new_data["model_points"].astype(np.float64)
    pts[idxs[0]] = pts[idxs[0]] + delta_points
    new_data["model_points"] = pts
    return SeasonLoad(
        load.season,
        load.pin,
        load.row_manifest,
        load.pilot_digests,
        load.audit,
        load.coverage,
        new_data,
        load.no_livedata_games,
    )


def _select_2026_load_for_resolution(
    resolution: Any,
    loads_by_revision: Mapping[int, SeasonLoad],
) -> SeasonLoad:
    """Assemble 2026–27 rows strictly from the per-game revisions chosen by ``resolution``."""
    by_rev: dict[int, set[str]] = {}
    for key, (rev, _, _) in resolution.games.items():
        if key.startswith("possessions/2026:"):
            gid = key.split(":", 1)[1]
            by_rev.setdefault(int(rev), set()).add(gid)
    parts: list[dict[str, Any]] = []
    for rev, gids in sorted(by_rev.items()):
        src = loads_by_revision[rev]
        mask = np.isin(src.data["game_id"].astype(str), sorted(gids))
        parts.append({k: v[mask] for k, v in src.data.items()})
    base = loads_by_revision[min(loads_by_revision)]
    if not parts:
        empty = {k: v[:0] for k, v in base.data.items()}
        return SeasonLoad(
            base.season,
            base.pin,
            base.row_manifest,
            base.pilot_digests,
            base.audit,
            base.coverage,
            empty,
            base.no_livedata_games,
        )
    merged = {k: np.concatenate([p[k] for p in parts]) for k in base.data}
    order = np.lexsort(
        (
            merged["possession_seq"],
            merged["game_id"].astype(str),
            merged["game_date"].astype("datetime64[D]").astype(np.int64),
        )
    )
    ordered = {k: v[order] for k, v in merged.items()}
    return SeasonLoad(
        base.season,
        base.pin,
        base.row_manifest,
        base.pilot_digests,
        base.audit,
        base.coverage,
        ordered,
        base.no_livedata_games,
    )


def run_operational_drills(
    drill_root: Path,
    *,
    load_2024: SeasonLoad,
    load_2025: SeasonLoad,
    load_2026: SeasonLoad,
    logs_2025: Sequence[Appearance],
    logs_2026: Sequence[Appearance],
    spm: Any,
    ei_config: Mapping[str, Any],
    parents: Mapping[str, str],
    base_input_ids: Mapping[str, Any],
    live_observed_utc: datetime,
    live_box_sha: str,
    live_poss_sha: str,
    historical_digests: Mapping[str, str],
) -> dict[str, Any]:
    """Run retry, partial-capture, and late-correction drills through #43 ``refresh_origin``."""
    hist_ts = datetime(2026, 7, 1, 12, 0, tzinfo=UTC)
    origin_1 = date(2026, 12, 3)  # cutoff 2026-12-03T05:00:00Z (after Dec 2 03:21Z capture)
    origin_2 = date(2026, 12, 4)  # cutoff 2026-12-04T05:00:00Z
    late_correction_ts = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)  # strictly between origin_1 & 2

    analysis_v1 = _build_analysis([load_2024, load_2025, load_2026])
    logs_map = {2025: logs_2025, 2026: logs_2026}
    captures_v1 = _strict_captures_for_season(
        analysis_v1,
        logs_map,
        historical_retrieved_at=hist_ts,
        live_retrieved_at=live_observed_utc,
        live_box_sha=live_box_sha,
        live_poss_sha=live_poss_sha,
        historical_digests=historical_digests,
    )

    inputs_v1 = Inputs(
        analysis=analysis_v1,
        spm=spm,
        logs=logs_map,
        config=ei_config,
        input_ids=base_input_ids,
        parents=parents,
        seasons=(2026,),
        captures=captures_v1,
        mode="strict_rolling",
    )

    # Drill 1: Initial publish + Retry (idempotence with recaptured identical hash)
    retry_root = drill_root / "retry_and_late_correction"
    pub_1 = refresh_origin(retry_root, origin_1, inputs_v1)
    ratings_sha_1 = sha256_file(pub_1.path / "ratings.csv")

    # Recapture identical bytes 5 hours later (HTTP 304 / retry): same content hash!
    recapture_ts = live_observed_utc + timedelta(hours=5)
    captures_retry = tuple(
        [
            *captures_v1,
            *(
                Capture(cap.source, f"{cap.capture_id}-retry", recapture_ts, cap.games)
                for cap in captures_v1
                if cap.source in {"possessions/2026", "box_logs/2026"}
            ),
        ]
    )
    inputs_retry = Inputs(
        analysis=analysis_v1,
        spm=spm,
        logs=logs_map,
        config=ei_config,
        input_ids=base_input_ids,
        parents=parents,
        seasons=(2026,),
        captures=captures_retry,
        mode="strict_rolling",
    )
    pub_retry = refresh_origin(retry_root, origin_1, inputs_retry)
    ratings_sha_retry = sha256_file(pub_retry.path / "ratings.csv")

    # Drill 2: Partial capture with missing games and a non-final (in-progress) game
    all_2026_gids = sorted({str(g) for g in load_2026.data["game_id"].tolist()})
    non_final_gid = all_2026_gids[-1]
    dropped_gid = all_2026_gids[-2]
    partial_allowed = set(all_2026_gids) - {non_final_gid, dropped_gid}

    partial_captures: list[Capture] = []
    for cap in captures_v1:
        if cap.source in {"possessions/2026", "box_logs/2026"}:
            new_games: dict[str, GameRecord] = {}
            for gid, rec in cap.games.items():
                if gid == dropped_gid:
                    continue
                if gid == non_final_gid:
                    new_games[gid] = GameRecord(
                        rec.game_date, rec.content_sha256, finalized_at=None, final=False
                    )
                else:
                    new_games[gid] = rec
            partial_captures.append(
                Capture(cap.source, f"{cap.capture_id}-partial", cap.retrieved_at, new_games)
            )
        else:
            partial_captures.append(cap)

    partial_res = resolve(partial_captures, origin_1, "strict_rolling")
    load_2026_partial = _select_2026_load_for_resolution(partial_res, {1: load_2026})
    partial_allowed = {
        key.split(":", 1)[1] for key in partial_res.games if key.startswith("possessions/2026:")
    }
    logs_2026_partial = [a for a in logs_2026 if a.game_id in partial_allowed]
    analysis_partial = _build_analysis([load_2024, load_2025, load_2026_partial])
    partial_root = drill_root / "partial_capture"
    inputs_partial = Inputs(
        analysis=analysis_partial,
        spm=spm,
        logs={2025: logs_2025, 2026: logs_2026_partial},
        config=ei_config,
        input_ids={**base_input_ids, "capture_variant": "partial"},
        parents=parents,
        seasons=(2026,),
        captures=tuple(partial_captures),
        mode="strict_rolling",
    )
    pub_partial = refresh_origin(partial_root, origin_1, inputs_partial)

    # Drill 3: Late correction arriving strictly AFTER origin_1 cutoff, BEFORE origin_2 cutoff
    revised_gid = all_2026_gids[0]
    load_2026_v2 = _apply_game_revision(load_2026, target_game_id=revised_gid, delta_points=1.0)
    analysis_v2_raw = _build_analysis([load_2024, load_2025, load_2026_v2])
    poss_v2_sha = hashlib.sha256(f"{live_poss_sha}:rev2:{revised_gid}".encode()).hexdigest()
    captures_v2_only = _strict_captures_for_season(
        analysis_v2_raw,
        logs_map,
        historical_retrieved_at=hist_ts,
        live_retrieved_at=late_correction_ts,
        live_box_sha=live_box_sha,
        live_poss_sha=poss_v2_sha,
        historical_digests=historical_digests,
    )
    captures_both = tuple(
        [
            *captures_v1,
            *(cap for cap in captures_v2_only if cap.source == "possessions/2026"),
        ]
    )
    loads_by_rev = {1: load_2026, 2: load_2026_v2}

    # Re-run Origin 1 with BOTH captures present: strict_rolling resolves every game to rev 1!
    res_o1_with_late = resolve(captures_both, origin_1, "strict_rolling")
    load_o1_resolved = _select_2026_load_for_resolution(res_o1_with_late, loads_by_rev)
    inputs_o1_with_late = Inputs(
        analysis=_build_analysis([load_2024, load_2025, load_o1_resolved]),
        spm=spm,
        logs=logs_map,
        config=ei_config,
        input_ids=base_input_ids,
        parents=parents,
        seasons=(2026,),
        captures=captures_both,
        mode="strict_rolling",
    )
    pub_o1_after_late = refresh_origin(retry_root, origin_1, inputs_o1_with_late)
    ratings_sha_o1_after_late = sha256_file(pub_o1_after_late.path / "ratings.csv")

    # Run Origin 2 with BOTH captures present: strict_rolling resolves revised_gid to rev 2!
    res_o2_with_late = resolve(captures_both, origin_2, "strict_rolling")
    load_o2_resolved = _select_2026_load_for_resolution(res_o2_with_late, loads_by_rev)
    inputs_o2_with_late = Inputs(
        analysis=_build_analysis([load_2024, load_2025, load_o2_resolved]),
        spm=spm,
        logs=logs_map,
        config=ei_config,
        input_ids=base_input_ids,
        parents=parents,
        seasons=(2026,),
        captures=captures_both,
        mode="strict_rolling",
    )
    pub_o2 = refresh_origin(retry_root, origin_2, inputs_o2_with_late)
    ratings_sha_o2 = sha256_file(pub_o2.path / "ratings.csv")

    return {
        "retry_idempotence": {
            "origin": origin_1.isoformat(),
            "initial_artifact_id": pub_1.artifact_id,
            "retry_artifact_id": pub_retry.artifact_id,
            "retry_created": pub_retry.created,
            "identical_artifact_id": pub_1.artifact_id == pub_retry.artifact_id,
            "identical_ratings_sha256": ratings_sha_1 == ratings_sha_retry,
            "passed": (
                pub_1.artifact_id == pub_retry.artifact_id
                and not pub_retry.created
                and ratings_sha_1 == ratings_sha_retry
            ),
        },
        "partial_capture": {
            "origin": origin_1.isoformat(),
            "dropped_game_id": dropped_gid,
            "non_final_game_id": non_final_gid,
            "exclusions": dict(partial_res.exclusions),
            "non_final_excluded": f"possessions/2026:{non_final_gid}" not in partial_res.games,
            "artifact_id": pub_partial.artifact_id,
            "prior_origin_untouched": sha256_file(pub_1.path / "ratings.csv") == ratings_sha_1,
            "passed": (
                partial_res.exclusions.get("never_final", 0) >= 1
                and f"possessions/2026:{non_final_gid}" not in partial_res.games
                and pub_partial.created
            ),
        },
        "late_correction": {
            "origin_1": origin_1.isoformat(),
            "origin_2": origin_2.isoformat(),
            "revised_game_id": revised_gid,
            "late_correction_observed_utc": late_correction_ts.isoformat().replace("+00:00", "Z"),
            "origin_1_before_artifact_id": pub_1.artifact_id,
            "origin_1_after_late_artifact_id": pub_o1_after_late.artifact_id,
            "origin_1_reproduces_exact_prior": (
                pub_1.artifact_id == pub_o1_after_late.artifact_id
                and not pub_o1_after_late.created
                and ratings_sha_1 == ratings_sha_o1_after_late
                and res_o1_with_late.games[f"possessions/2026:{revised_gid}"][0] == 1
            ),
            "origin_2_artifact_id": pub_o2.artifact_id,
            "origin_2_revised_game_revision": res_o2_with_late.games[
                f"possessions/2026:{revised_gid}"
            ][0],
            "origin_2_games_on_later_revision": res_o2_with_late.summary()[
                "games_on_a_later_revision"
            ],
            "origin_2_ratings_changed": ratings_sha_o2 != ratings_sha_1,
            "passed": (
                pub_1.artifact_id == pub_o1_after_late.artifact_id
                and ratings_sha_1 == ratings_sha_o1_after_late
                and res_o2_with_late.games[f"possessions/2026:{revised_gid}"][0] == 2
                and ratings_sha_o2 != ratings_sha_1
            ),
        },
    }


def run_2027_silver_ei_refresh(
    raw: Path,
    processed: Path,
    crosswalk_dir: Path,
    reconciled_dir: Path,
    output_dir: Path,
    *,
    rehearsal_origins: Sequence[date] = DEFAULT_REHEARSAL_ORIGINS,
    post_obs_origin: date = DEFAULT_POST_OBS_ORIGIN,
) -> dict[str, Any]:
    """Run #43 EI refresh replay on 2026–27 reconciled silver rows and verify drills."""
    addendum = parse_config(ADDENDUM.read_text(encoding="utf-8"))
    ei_raw = addendum["models"]["ei"]
    if ei_raw["window"] != WINDOW.name:
        raise ValueError(f"frozen EI window mismatch: {ei_raw['window']} != {WINDOW.name}")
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

    with TemporaryDirectory(prefix="bil-304-load-") as tmp_str:
        tmp = Path(tmp_str)
        load_2024 = load_season(processed, 2024, (2024,), tmp, SEASON_PINS)
        load_2025 = _load_silver_season(processed, 2025, SILVER_2025_PIN, tmp)
    load_2026 = load_reconciled_2027_season_load(reconciled_dir)

    units_and_hist_check = verify_units_and_compare_historical(load_2026, load_2024)
    if not units_and_hist_check["two_pt_reaches_200"]:
        raise RuntimeError(f"2-pt basket unit check failed: {units_and_hist_check}")

    logs_2025 = _load_box_logs(raw / "2025-26" / "issue-133-r3-v1", 2025)
    logs_2026 = _load_box_logs(crosswalk_dir, 2026)

    xwalk_manifest = json.loads((crosswalk_dir / "crosswalk_manifest.json").read_text("utf-8"))
    reconciled_manifest = json.loads(
        (reconciled_dir / "reconciled_2026_27_manifest.json").read_text("utf-8")
    )
    live_box_sha = str(xwalk_manifest["outputs"]["player_game_logs.parquet"]["sha256"])
    live_poss_sha = str(
        reconciled_manifest["outputs"]["model_row_2026_27_reconciled.parquet"]["sha256"]
    )
    live_obs_str = str(
        xwalk_manifest["clocks"]["available_at_utc"]
        or reconciled_manifest["inputs"]["bentes_possessions_regular"]["observed_utc"]
    )
    live_obs_dt = _parse_utc(live_obs_str)
    max_gdate_str = str(xwalk_manifest["clocks"]["max_game_date"])
    max_gdate = date.fromisoformat(max_gdate_str)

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
        "spm_fit": addendum["spm_fit_sha256"],
    }

    analysis = _build_analysis([load_2024, load_2025, load_2026])
    logs_map: dict[int, Sequence[Appearance]] = {2025: logs_2025, 2026: logs_2026}

    output_dir.mkdir(parents=True, exist_ok=True)
    rehearsal_root = output_dir / "rehearsal_origins"
    strict_root = output_dir / "post_observation_origins"

    inputs_rehearsal = Inputs(
        analysis=analysis,
        spm=spm,
        logs=logs_map,
        config=ei_config,
        input_ids=base_input_ids,
        parents=parents,
        seasons=(2026,),
        mode="retrospective",
    )

    replayed_origins: list[dict[str, Any]] = []
    for origin in rehearsal_origins:
        pub = refresh_origin(rehearsal_root, origin, inputs_rehearsal)
        manifest = json.loads((pub.path / "manifest.json").read_text(encoding="utf-8"))
        cutoff_utc = eastern_origin(origin)
        eligible_2026_games = len(
            {
                g
                for g, d in zip(
                    load_2026.data["game_id"].astype(str).tolist(),
                    load_2026.data["game_date"].astype("datetime64[D]").astype(object).tolist(),
                    strict=True,
                )
                if d < origin
            }
        )
        replayed_origins.append(
            {
                "origin": origin.isoformat(),
                "cutoff_utc": cutoff_utc.isoformat().replace("+00:00", "Z"),
                "mode": "retrospective",
                "receipt_class": "historical_rehearsal",
                "is_genuine_pre_tip_receipt": False,
                "reason_not_pre_tip": (
                    f"capture observed_utc ({live_obs_str}) is after origin cutoff "
                    f"({cutoff_utc.isoformat().replace('+00:00', 'Z')})"
                ),
                "artifact_id": pub.artifact_id,
                "artifact_dir": str(pub.path),
                "eligible_2026_27_games": eligible_2026_games,
                "eligibility": manifest["eligibility"],
                "coverage": manifest["coverage"],
                "ratings_summary": _ratings_summary(pub.path / "ratings.csv"),
            }
        )

    # Genuine post-observation strict_rolling origin (available_at < cutoff)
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
    inputs_strict = Inputs(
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
    pub_strict = refresh_origin(strict_root, post_obs_origin, inputs_strict)
    strict_manifest = json.loads((pub_strict.path / "manifest.json").read_text(encoding="utf-8"))
    strict_cutoff = eastern_origin(post_obs_origin)
    replayed_origins.append(
        {
            "origin": post_obs_origin.isoformat(),
            "cutoff_utc": strict_cutoff.isoformat().replace("+00:00", "Z"),
            "mode": "strict_rolling",
            "receipt_class": "genuine_post_observation_receipt",
            "is_genuine_pre_tip_receipt": live_obs_dt < strict_cutoff,
            "freshness_lag_days_vs_max_game_date": (post_obs_origin - max_gdate).days,
            "freshness_lag_hours_vs_capture_observed": round(
                (strict_cutoff - live_obs_dt).total_seconds() / 3600.0, 2
            ),
            "artifact_id": pub_strict.artifact_id,
            "artifact_dir": str(pub_strict.path),
            "eligible_2026_27_games": int(reconciled_manifest["reconciliation"]["accepted_games"]),
            "eligibility": strict_manifest["eligibility"],
            "coverage": strict_manifest["coverage"],
            "source_resolution": strict_manifest["source_resolution"],
            "ratings_summary": _ratings_summary(pub_strict.path / "ratings.csv"),
        }
    )

    drills = run_operational_drills(
        output_dir / "drills",
        load_2024=load_2024,
        load_2025=load_2025,
        load_2026=load_2026,
        logs_2025=logs_2025,
        logs_2026=logs_2026,
        spm=spm,
        ei_config=ei_config,
        parents=parents,
        base_input_ids=base_input_ids,
        live_observed_utc=live_obs_dt,
        live_box_sha=live_box_sha,
        live_poss_sha=live_poss_sha,
        historical_digests=historical_digests,
    )

    report = {
        "version": VERSION,
        "issue": "#304",
        "tier": reconciled_manifest["tier"],
        "adr": "ADR-0051",
        "built_utc": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "live_capture_observed_utc": live_obs_str,
        "live_max_game_date": max_gdate_str,
        "reconciliation_summary": reconciled_manifest["reconciliation"],
        "adr0051_26_checks_summary": reconciled_manifest["adr0051_26_checks_summary"],
        "units_and_historical_loader_verification": units_and_hist_check,
        "replayed_origins": replayed_origins,
        "operational_drills": drills,
    }
    _write_json_atomic(output_dir / "coverage_freshness_report.json", report)
    return report


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run #43 daily EI refresh replay on reconciled 2026-27 silver rows (#304)"
    )
    parser.add_argument("--raw", type=Path, default=Path("data/raw"))
    parser.add_argument("--processed", type=Path, default=Path("data/processed"))
    parser.add_argument(
        "--crosswalk-dir",
        type=Path,
        default=Path("data/processed/2026-27/issue-303-espn-box-crosswalk-v1"),
    )
    parser.add_argument(
        "--reconciled-dir",
        type=Path,
        default=Path("data/processed/2026-27/issue-304-silver-reconciled-v1"),
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("data/processed/2026-27/issue-304-ei-refresh-v1"),
    )
    args = parser.parse_args(argv)
    report = run_2027_silver_ei_refresh(
        args.raw,
        args.processed,
        args.crosswalk_dir,
        args.reconciled_dir,
        args.output_dir,
    )
    print(
        json.dumps(
            {
                "version": report["version"],
                "tier": report["tier"],
                "units_and_historical_loader_verification": report[
                    "units_and_historical_loader_verification"
                ],
                "replayed_origins": [
                    {
                        "origin": o["origin"],
                        "mode": o["mode"],
                        "receipt_class": o["receipt_class"],
                        "artifact_id": o["artifact_id"][:16],
                        "eligible_2026_27_games": o["eligible_2026_27_games"],
                        "players": o["ratings_summary"]["players"],
                        "top1": o["ratings_summary"]["top5"][0]
                        if o["ratings_summary"]["top5"]
                        else None,
                    }
                    for o in report["replayed_origins"]
                ],
                "operational_drills": {
                    k: v["passed"] for k, v in report["operational_drills"].items()
                },
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
