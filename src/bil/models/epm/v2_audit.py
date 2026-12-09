"""Outcome-free input audit and capacity preflight for EPM v2 (#438, protocol §7)."""

from __future__ import annotations

import argparse
import json
from collections import Counter
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from typing import Any

import numpy as np

from bil.data.pilot_sources import write_json
from bil.features.skill_bundle import check_bundle
from bil.models.epm.v2_gates import BUNDLE_IDS, SKILLS_MANIFEST, skills_gate
from bil.models.epm.v2_inputs import (
    BOUNDARY,
    DEV_SEASONS,
    PRIORS,
    SKILLS_APPLIED_MANIFEST,
    SeasonUniverse,
)
from bil.models.epm.v2_run import (
    ADDENDUM,
    ADDENDUM_SHA256,
    DECAYS,
    INNER_215,
    INNER_215_SELECTION,
    PROTOCOL,
    PROTOCOL_SHA256,
    V1,
    Arm,
    fit_origin,
)
from bil.models.rapm import expanded_inputs
from bil.models.rapm.baseline import _peak_memory_mib
from bil.models.rapm.final_history import WINDOWS
from bil.models.rapm.final_history_inputs import REGISTRATION_SHA256
from bil.models.rapm.multiseason import REPO_ROOT, _git_head, temporal_weights, verify_addendum
from bil.models.rapm.targets import verify_protocol
from bil.models.spm_build import checked_file, read_json


def _anchor_arrays(data: Path) -> dict[str, int]:
    root = data / INNER_215
    selection = read_json(checked_file(root / "selection.json", INNER_215_SELECTION))
    counts = {}
    for block in selection["blocks"]:
        origin = block["origin"]
        receipt = read_json(
            checked_file(root / "inner" / origin / "receipt.json", block["forecast_receipt_sha256"])
        )
        for entry in receipt["ratings"].values():
            checked_file(root / "inner" / origin / entry["path"], entry["sha256"])
        if "W2__8000_8000" not in receipt["ratings"]:
            raise ValueError(f"{origin} lacks the W2 (8000/8000) anchor arrays")
        counts[origin] = len(receipt["ratings"])
    return counts


def _excluded_by_day(universe: SeasonUniverse) -> tuple[Counter[int], int]:
    """Eastern played day of every registered #138-excluded key, dated by its game's rows."""
    by_game: dict[int, int] = {}
    for g, d in zip(universe.rows.game.tolist(), universe.rows.day.tolist(), strict=True):
        by_game.setdefault(g, d)
    game_index = {gid: i for i, gid in enumerate(universe.rows.game_ids)}
    counts: Counter[int] = Counter()
    undated = 0
    processed = universe.data / "processed"
    for year in universe.source._years(universe.season, "primary"):
        record = universe.source.records[year]
        base = processed / record["label"]
        keys = expanded_inputs._excluded_control_keys(
            base / record["pilot_build"], base / record["row_set"] / "model_row.parquet"
        )
        for game, _, _ in keys:
            index = game_index.get(game)
            if index is None or index not in by_game:
                undated += 1
                continue
            counts[by_game[index]] += 1
    return counts, undated


def season_audit(data: Path, temp: Path, season: int) -> dict[str, Any]:
    universe = SeasonUniverse(data, temp, season, skills_manifest=SKILLS_MANIFEST)
    rows = universe.rows
    calendar = universe.daily_calendar()
    skills = universe.skills
    assert skills is not None
    if skills.bundle.fit_id != BUNDLE_IDS[season]:
        raise ValueError("Skills bundle differs from #148's archive")
    for cutoff in calendar:
        check_bundle(skills.bundle, cutoff, season)
    max_log = max(r.game_date for r in (*universe.previous, *universe.current, *skills.history))
    if max_log >= BOUNDARY or int(np.max(rows.day)) >= BOUNDARY.toordinal():
        raise ValueError("an input is dated on or after 2023-07-01")
    for fit in (universe.raw_fit, skills.fit):
        if fit.origin_cutoff >= calendar[0]:
            raise ValueError("an SPM fit origin does not precede the first origin it serves")
    excluded, undated = _excluded_by_day(universe)
    days = np.asarray(sorted(excluded), dtype=np.int64)
    per_day = np.asarray([excluded[int(d)] for d in days], dtype=np.int64)
    removed = {
        cutoff.isoformat(): int(per_day[temporal_weights(days, cutoff, WINDOWS["W2"]) > 0].sum())
        for cutoff in calendar
    }
    support = {}
    for window in DECAYS:
        weights = temporal_weights(rows.day, calendar[0], WINDOWS[window])
        support[window] = {"rows": int((weights > 0).sum()), "weight": float(weights.sum())}
    roles = Counter(universe.role.tolist())
    return {
        "universe_rows": int(len(rows.y)),
        "season_rows": dict(roles),
        "daily_origins": len(calendar),
        "first_origin": calendar[0].isoformat(),
        "last_origin": calendar[-1].isoformat(),
        "block_cutoffs": {k: v.isoformat() for k, v in universe.block_cutoffs().items()},
        "max_audited_dates": {
            "rows": date.fromordinal(int(np.max(rows.day))).isoformat(),
            "box_logs": max_log.isoformat(),
        },
        "raw_spm": {
            "fit_id": universe.raw_fit.fit_id,
            "origin": universe.raw_fit.origin_cutoff.isoformat(),
            "receipt": universe.raw_receipt,
        },
        "skills": {
            "spm_fit_id": skills.fit.fit_id,
            "spm_origin": skills.fit.origin_cutoff.isoformat(),
            "bundle_fit_id": skills.bundle.fit_id,
            "bundle_fit_cutoff": skills.bundle.fit_cutoff.isoformat(),
            "check_bundle_passed_at_every_origin": True,
            "box_pins": skills.pins,
        },
        "opening_support": support,
        "anti_join_keys_total": int(per_day.sum()) + undated,
        "anti_join_keys_undated": undated,
        "anti_join_w2_rows_removed_by_origin": removed,
    }


def capacity(data: Path, temp: Path) -> dict[str, Any]:
    """Largest 2022-23 origin with generated responses: CAREER fits and one ten-arm origin."""
    universe = SeasonUniverse(data, temp, 2022, skills_manifest=SKILLS_MANIFEST)
    cutoff = universe.daily_calendar()[-1]
    # Generated responses replace every row strictly before the cutoff; no outcome is read.
    rng = np.random.default_rng(438)
    before = universe.rows.day < cutoff.toordinal()
    universe.rows.y[before] = rng.choice([0.0, 100.0, 200.0, 300.0], size=int(before.sum()))
    universe.rows.y[~before] = np.nan
    universe.revealed_through = cutoff
    scored = universe.scored(cutoff, None)
    out: dict[str, Any] = {"cutoff": cutoff.isoformat(), "evidence": "generated_responses"}
    ten = list(dict.fromkeys([V1, *(Arm(p, w, 8000.0, 8000.0) for p in PRIORS for w in DECAYS)]))
    career = [Arm(p, w, 8000.0, 8000.0) for p in PRIORS for w in ("CAREER-H365", "CAREER-H730")]
    for label, arms in (("career", career), ("ten_arm_origin", ten)):
        started = perf_counter()
        forecast = fit_origin(universe, cutoff, scored, arms)
        out[label] = {
            "arms": [a.name for a in arms],
            "seconds": perf_counter() - started,
            "solver": [
                {k: s.get(k) for k in ("label", "temporal", "rows", "iterations", "stop")}
                for s in forecast.solver
            ],
        }
    out["peak_rss_mib"] = _peak_memory_mib()
    return out


def audit(data: Path, repo: Path = REPO_ROOT) -> dict[str, Any]:
    protocol = verify_protocol(PROTOCOL, PROTOCOL_SHA256, repo)
    addendum = verify_addendum(ADDENDUM, ADDENDUM_SHA256, repo)
    head, clean = _git_head()
    started = perf_counter()
    with TemporaryDirectory(prefix="bil-epm-v2-audit-") as temp:
        seasons = {str(s): season_audit(data, Path(temp), s) for s in DEV_SEASONS}
        preflight = capacity(data, Path(temp))
    gate = skills_gate(data)
    origins = sum(s["daily_origins"] for s in seasons.values())
    per_origin = preflight["ten_arm_origin"]["seconds"]
    return {
        "schema_version": 1,
        "issue": 438,
        "evidence": "outcome_free_input_audit",
        "protocol": {"sha256": protocol["sha256"], "addendum_sha256": addendum["sha256"]},
        "code_commit": head,
        "working_tree_clean": clean,
        "pins": {
            "final_rapm_history_registration_sha256": REGISTRATION_SHA256,
            "inner_215_selection_sha256": INNER_215_SELECTION,
            "skills_148_manifest_sha256": SKILLS_MANIFEST,
            "skills_125_manifest_sha256": SKILLS_APPLIED_MANIFEST,
        },
        "seasons": seasons,
        "inner_215_anchor_arrays": _anchor_arrays(data),
        "skills_gate": {k: v for k, v in gate.items() if k != "row_set"},
        "capacity": preflight,
        "projection": {
            "stage1_fits": 70 * 10,
            "stage2_origins": origins,
            "stage2_projected_hours_at_10_arms": per_origin * origins / 3600,
        },
        "seconds": perf_counter() - started,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    record = audit(args.data)
    write_json(args.output, record)
    print(json.dumps(record["projection"]))


if __name__ == "__main__":
    main()
