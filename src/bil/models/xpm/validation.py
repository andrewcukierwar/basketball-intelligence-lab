"""Chronological xPM validation on the M11 harness (#355 v1, #428 v2; spec §7).

`freeze` writes the freeze record before any 2023+ outcome is scored. `score` refuses to run
unless that record is committed and still matches the code and inputs. It then:

1. exports each arm's as-of ratings from the private `xpm-stack-v4` build (v1: `xpm-stack-v2`) as M11 canonical daily
   snapshots (one per scored date; the build already has one snapshot per calendar day);
2. scores the preregistered native possession predictor, level + sum offense oXPM - sum defense
   dXPM, with the level from LEBRON v2 `classic`'s lag-1 `recent:30` head (no context term);
3. scores xPM's native game view: the team-game forecast table (overlap, B2B, replacement and
   home edge already applied) through a per-arm OLS margin head fit on the 2021-23 development
   games, on M11's projected-minutes game keys, against the M11 comparators on the same keys.

`shared` runs the M11 shared scorer (`bil.evaluation.m11_run.run`) on the exported snapshots, with
xPM's -2 game replacement value supplied by wrapping the canonical loader (no harness edit).

`dry` scores one development season (2021-22) and the development head fits only. It never
loads a 2023+ outcome.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import re
import subprocess
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import numpy as np

from bil.data.pilot_sources import sha256_file
from bil.evaluation import freeze, m11_inputs, m11_ratings, m11_run
from bil.evaluation.m11 import (
    calibrate,
    daily_head,
    game_raw,
    possession_ratings,
)
from bil.evaluation.m11_inputs import (
    COHORTS,
    RESEARCH,
    archived_inputs,
    load_rating_adapter,
    load_rows,
    match_games,
    match_possessions,
    verify_cache,
)
from bil.evaluation.m11_ratings import DailyRatings, from_records
from bil.models.darko import validation as darko
from bil.models.expected_impact_outer import ADDENDUM, parse_config
from bil.models.rapm.baseline import BOOTSTRAP_RESAMPLES, BOOTSTRAP_SEED, _peak_memory_mib
from bil.models.rapm.multiseason import paired_delta, verdict, week_clusters
from bil.models.refresh_cadence import _published_games
from bil.models.team_outcomes import (
    BoxIndex,
    Game,
    fit_calibration,
    metrics,
    normal_cdf,
    paired,
)
from bil.models.xpm import forecast

# Transitional (#473): `record()` already emits #464's `b2b_matched` block, while VERSION,
# FREEZE, UPSTREAM, STACK, DOCS and `known_deviations` (#426's lagged ridge, ADR-0061) still
# describe v2. Align them, hash ADR-0063, and rebuild the stack at the v3 commit (xpm-stack-v5's
# selection grid predates #473's fit_recursive fix) before running `freeze` for xpm-freeze-v3.
VERSION = "xpm-freeze-v2"  # #428; v1 (#355) is historical, verified at its freeze commit
ROOT = RESEARCH.parents[1]
FREEZE = RESEARCH / "xpm-freeze-v2.json"
FREEZE_V1 = RESEARCH / "xpm-freeze-v1.json"
PRIMARY = ("xpm",)
# Arms in the private xpm-stack-v4 build. `gt-weight` and `foul-wide` are fixed-weight
# substitutions into xpm's frozen stack (#428); v1 omitted them.
SUBSTITUTION_ARMS = ("gt-weight", "foul-wide")
ARMS = (
    "xpm", "w2-0", "w2-50", "raw", "ctx-base", "prior-box", "stack-poss", "static",
    *SUBSTITUTION_ARMS,
)  # fmt: skip
OMITTED_ARMS: tuple[str, ...] = ()
# Forecast-layer variants of `xpm` (spec §7 "Game modifiers"): they change only the game layer.
VARIANTS = ("overlap-off", "overlap-cos", "b2b-refit", "b2b-off")
DEV_YEARS = (2021, 2022)
EARLY_DAYS = 14
PRIMARY_COHORT = "outer_gold_2023_25"
DRY_SEASON = 2021
# xPM's -2 per 100 replacement level (X1) as the shared game views' value for unrated minutes.
GAME_COLD = forecast.REPLACEMENT
LEVEL_MODEL = freeze.LEVEL_MODEL
# BPM validation's cold (unrated) O/D split for bpm_bpm2 and pipm_classic, copied rather than
# imported so BPM code stays out of the frozen closure (#424); a test pins it to BPM's value.
BPM_COLD = (-1.7, -0.3)
# Native-view comparators from the M11 cache and frozen artifacts. DARKO and EI native heads
# include a fitted context term, so their native possession MSE has no verdict.
COMPARATORS = ("lebron", "lebron_native", "darko_dpm", "ei_daily", "openrapm")
BPM_COMPARATORS = ("bpm_bpm2", "pipm_classic")
GAME_COMPARATORS = ("ei_daily", "darko_dpm", "lebron", "openrapm", *BPM_COMPARATORS)
BASELINES = ("team_daily", "hca")
IGNORED_IN_CHECK = ("harness_base_commit",)
# The frozen code is the transitive closure of every `bil.*` module these roots import. It must
# not reach another model's package (`bil.models.bpm`, `bil.models.pipm`, ...), or edits there
# break this freeze (#424).
ROOTS = ("bil.models.xpm.validation", "bil.evaluation.m11_run")
UPSTREAM = ("xpm-possessions-v3", "xpm-rapm-v3", "xpm-prior-v4", "xpm-rolling-v4")
POSSESSIONS, RAPM, PRIOR, ROLLING = UPSTREAM
STACK = "xpm-stack-v4"
BPM_NATIVE = "bpm-validation-v1/native"
DOCS = (
    "xpm-methodology.md",
    "xpm-possessions.md",
    "xpm-features.md",
    "xpm-stack.md",
    "xpm-stack-v4.json",
    "xpm-possessions-v3.json",
    "xpm-features-v1.json",
)
SEGMENTS = ("rookie", "established", "low_minute", "traded")


def model_id(arm: str) -> str:
    return "xpm" if arm == "xpm" else f"xpm-{arm}"


def variant_id(variant: str) -> str:
    return f"xpm-{variant}"


# Possession ablations against `xpm` (spec §7): luck, game state, prior, refresh, objective.
POSSESSION_ABLATIONS = {
    arm: (model_id(arm), model_id("xpm"))
    for arm in ("w2-0", "w2-50", "raw", "ctx-base", "prior-box", "static", "stack-poss")
    + SUBSTITUTION_ARMS
}
# Game ablations against `xpm` on projected-minutes margin MSE: every arm and the four
# forecast-layer variants.
GAME_ABLATIONS = {
    **{arm: (model_id(arm), "xpm") for arm in ARMS[1:]},
    **{variant: (variant_id(variant), "xpm") for variant in VARIANTS},
}
# Structural head-to-heads on both decision metrics (spec §7). The native possession pairs use
# the comparators whose native head has no context term.
POSSESSION_STRUCTURAL = {
    "xpm_vs_lebron": ("xpm", "lebron"),
    "xpm_vs_lebron_same_day": ("xpm", "lebron_native"),
    "xpm_vs_openrapm": ("xpm", "openrapm"),
    "xpm_vs_bpm2": ("xpm", "bpm_bpm2"),
    "xpm_vs_pipm_classic": ("xpm", "pipm_classic"),
}
GAME_STRUCTURAL = {f"xpm_vs_{name}": ("xpm", name) for name in (*GAME_COMPARATORS, *BASELINES)}
# B2B-matched diagnostic (#428, #464): the comparators' game signals carry no back-to-back term,
# so `xpm-b2b-off` against each comparator separates rating accuracy from the schedule layer.
# The secondary view adds xPM's pre-2023 b-hat B2B term to every model as a fixed offset after
# the model's own rating head (`b2b_head`), so each gets the identical B2B adjustment:
# `<comparator>+b2b` and `xpm-b2b-matched` (xpm's B2B-free layer). Reported; they decide nothing.
B2B_SUFFIX = "+b2b"
XPM_B2B_MATCHED = variant_id("b2b-matched")
GAME_B2B_MATCHED = {
    **{f"xpm_b2b_off_vs_{name}": (variant_id("b2b-off"), name) for name in GAME_COMPARATORS},
    **{f"xpm_vs_{name}{B2B_SUFFIX}": ("xpm", f"{name}{B2B_SUFFIX}") for name in GAME_COMPARATORS},
    **{
        f"xpm_b2b_matched_vs_{name}{B2B_SUFFIX}": (XPM_B2B_MATCHED, f"{name}{B2B_SUFFIX}")
        for name in GAME_COMPARATORS
    },
}
# xpm-freeze-v2 (#428) scored `xpm-b2b-refit` against comparators whose head was one slope fit
# on raw + B2B, which scaled each comparator's B2B by its rating-scale slope (#464).
GAME_B2B_MATCHED_V2 = {
    **{k: v for k, v in GAME_B2B_MATCHED.items() if not k.startswith("xpm_b2b_matched_")},
    **{f"xpm_b2b_refit_vs_{name}{B2B_SUFFIX}": (variant_id("b2b-refit"), f"{name}{B2B_SUFFIX}")
       for name in GAME_COMPARATORS},
}  # fmt: skip
XPM_MODELS = tuple(model_id(a) for a in ARMS)


# --- Code and input hashing ------------------------------------------------------------------


def import_closure() -> list[str]:
    return freeze.import_closure(ROOTS)


def code_hashes() -> dict[str, str]:
    return {path: sha256_file(ROOT / path) for path in import_closure()}


def _json(path: Path) -> Any:
    return json.loads(path.read_text())


def adr_text(name: str = "ADR-0056", decisions: str | None = None) -> str:
    """The ``name`` section of docs/DECISIONS.md, with trailing whitespace normalized to one
    newline so that appending a later ADR does not change the hashed text (#455)."""
    text = (ROOT / "docs" / "DECISIONS.md").read_text() if decisions is None else decisions
    match = re.search(rf"^## {name} .*?(?=^## ADR-|\Z)", text, re.S | re.M)
    if match is None:
        raise ValueError(f"{name} not found in docs/DECISIONS.md")
    return match.group(0).rstrip() + "\n"


def _sha_text(text: str) -> str:
    import hashlib

    return hashlib.sha256(text.encode()).hexdigest()


def verify_stack_outputs(build: Path) -> int:
    """Check every stack output file against the build manifest's digests."""
    outputs = _json(build / "manifest.json")["output_sha256"]
    for name, digest in outputs.items():
        if sha256_file(build / name) != digest:
            raise ValueError(f"{name} differs from the xPM stack manifest")
    return len(outputs)


def _compact_parents(block: dict[str, Any]) -> dict[str, Any]:
    return {
        parent: {
            "weights": entry["weights"],
            "h": entry["free"][0] if len(entry["free"]) > 1 else None,
            "b_hat": entry["free"][1] if len(entry["free"]) > 1 else None,
            "free": entry["free"],
            "ridge_lambda": entry["ridge_lambda"],
        }
        for parent, entry in block.items()
    }


def arm_parameters(parameters: dict[str, Any]) -> dict[str, Any]:
    """Every arm's dated stack weights, h, b-hat, gamma, gamma-prime and ridge strength."""
    out: dict[str, Any] = {}
    for arm, entry in parameters["arms"].items():
        kinds: dict[str, Any] = {}
        for kind in ("ahead", "inseason"):
            block = entry.get(kind)
            if not isinstance(block, dict):
                kinds[kind] = block
                continue
            kinds[kind] = {
                "kappa": block["kappa"],
                "plain": _compact_parents(block["plain"]),
                "ridge": _compact_parents(block["ridge"]) if "ridge" in block else None,
                "selection": block.get("selection"),
            }
        out[arm] = {
            **kinds,
            "game_layer": entry.get("game_layer"),
            "gamma_load": entry["gamma_load"],
            "gamma_load_unconstrained": entry["gamma_load_unconstrained"],
            "gamma_cos": entry["gamma_cos"],
            "gamma_cos_unconstrained": entry["gamma_cos_unconstrained"],
            "gamma_games": entry["gamma_games"],
            "plain_parents": entry["plain_parents"],
        }
    return out


def input_hashes(processed: Path, cache: Path) -> dict[str, str]:
    stack = processed / STACK
    hashes = {
        f"{name}_manifest": sha256_file(processed / name / "manifest.json") for name in UPSTREAM
    }
    hashes.update(
        {
            "xpm_stack_manifest": sha256_file(stack / "manifest.json"),
            "xpm_stack_outputs_verified": str(verify_stack_outputs(stack)),
            "xpm_stack_parameters": sha256_file(stack / "parameters.json"),
            "xpm_rapm_selection": sha256_file(processed / RAPM / "selection.json"),
            "xpm_prior_parents": sha256_file(processed / PRIOR / "parents.json"),
            "adr_0056_text": _sha_text(adr_text()),
            "adr_0061_text": _sha_text(adr_text("ADR-0061")),
            "xpm_freeze_v1": sha256_file(FREEZE_V1),
            "bpm_freeze": sha256_file(RESEARCH / "bpm-freeze-v1.json"),
            "bpm_validation_native": sha256_file(processed / BPM_NATIVE / "native.json"),
            "m11_rating_cache": sha256_file(cache / "rating-cache.json"),
            "m11_replay": sha256_file(cache / "replay.duckdb"),
            "m11_context_freeze": sha256_file(RESEARCH / "m11-context-freeze.json"),
            "m11_protocol": sha256_file(RESEARCH / "m11-benchmark-protocol.md"),
            "lebron_freeze": sha256_file(RESEARCH / "lebron-freeze-v2.json"),
            "expected_impact_outer_addendum": sha256_file(
                RESEARCH / "expected-impact-outer-addendum.md"
            ),
        }
    )
    hashes.update({f"doc_{name}": sha256_file(RESEARCH / name) for name in DOCS})
    return hashes


def record(processed: Path, cache: Path) -> dict[str, Any]:
    stack = processed / STACK
    manifest = _json(stack / "manifest.json")
    parameters = _json(stack / "parameters.json")
    selection = _json(processed / RAPM / "selection.json")
    parents = _json(processed / PRIOR / "parents.json")
    builds = {
        name: {
            "manifest_sha256": sha256_file(processed / name / "manifest.json"),
            "git_commit": _json(processed / name / "manifest.json")["git_commit"],
            "contract": _json(processed / name / "manifest.json")["contract"],
        }
        for name in (*UPSTREAM, STACK)
    }
    return {
        "version": VERSION,
        "issue": 428,
        "specification": "docs/research/xpm-methodology.md §7 and §5, ADR-0056, ADR-0061 "
        "(amendments after v1 scoring; xpm-freeze-v1 stays the clean preregistered record)",
        "harness_base_commit": subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
        ).strip(),
        "harness_base_commit_note": "HEAD when this record was written; the freeze commit is the "
        "commit that adds this file and the code hashes below, and `score` writes it as "
        "git_commit in native.json. Not part of the freeze check",
        "builds": builds,
        "stack_contract": manifest["contract"],
        "stack_build_git_commit": manifest["git_commit"],
        "stack_parameters_sha256": manifest["config"]["parameters_sha256"],
        "stack_output_sha256": manifest["output_sha256"],
        "config_hash": parameters["config_hash"],
        "selected_parameters": {
            "rapm_half_life_days": selection["half_life_days"],
            "rapm_offense_ridge": selection["offense_ridge"],
            "rapm_defense_ridge": selection["defense_ridge"],
            "prior_alpha": parents["alpha"],
            "frozen_pace": parameters["frozen_pace"],
            "b2b_x2": parameters["b2b_x2"],
            "replacement": parameters["replacement"],
            "dev_end": parameters["dev_end"],
        },
        "arm_parameters": arm_parameters(parameters),
        "stability_flagged": parameters["stability_flagged"],
        "code_closure_roots": list(ROOTS),
        "code_sha256": code_hashes(),
        "inputs_sha256": input_hashes(processed, cache),
        "arms": list(ARMS),
        "arm_model_ids": {arm: model_id(arm) for arm in ARMS},
        "game_variants": {v: variant_id(v) for v in VARIANTS},
        "omitted_arms": {"arms": list(OMITTED_ARMS), "reason": "none omitted in v2"},
        "substitution_arms": {
            "arms": list(SUBSTITUTION_ARMS),
            "rule": "spec §7 frozen-stack substitution: each arm's own decayed R and M60 (built "
            "in xpm-rapm-v3 and xpm-rolling-v4 with xpm's selected h and lambdas) enter xpm's "
            "dated stack weights, h, b-hat, gamma and gamma-prime unchanged; nothing is refit",
        },
        "b2b_matched": {
            "pairs": {n: list(p) for n, p in GAME_B2B_MATCHED.items()},
            "comparator_b2b": "B = (pace/100) * b-hat * (B2B_home - B2B_away), with b-hat the "
            "xpm forecast row's pre-2023 parent value; each <comparator>+b2b and xpm-b2b-matched "
            "(xpm's overlap-load layer with b = 0) predicts a + b * raw + B, with a and b fit by "
            "OLS of (margin - B) on raw over the 2021-23 development games (#464), so B enters "
            "every model with coefficient 1",
            "role": "diagnostic; separates player-rating accuracy from the schedule layer. "
            "No verdict decides anything",
        },
        "predictor": {
            "possession": "level + sum offense oXPM - sum defense dXPM, per 100 possessions",
            "level": f"M11 cache head '{LEVEL_MODEL}' (LEBRON v2 classic_A, recent:30 level, fit "
            "the day before the date as in M11; ADR-0053), reused without reselection",
            "context": "none in the native view; the M11 shared-context views come from "
            "bil.evaluation.m11_run.run",
            "ratings": "the build's daily as-of snapshot for the date (in-season arms carry the "
            "latest cutoff snapshot at or before the day; season-ahead arms are re-centered at "
            "the day). A scored date with no snapshot raises. Players with no rating get 0 "
            "(centered average) in the native possession view",
            "cold_prior": [0.0, 0.0],
            "game_replacement": GAME_COLD,
            "game_replacement_note": "the native game view applies -2 to unrated projected "
            "minutes inside the forecast table. The shared game views get -2 through a wrapper "
            "of m11_inputs.canonical_parquet that sets game_cold on xpm snapshots (Original; "
            "the M11 loader's canonical default is 0 and the harness is not edited)",
        },
        "native_game_view": {
            "signal": "(pace/100) * (T_home - T_away) + home_edge_points, rebuilt from the "
            "forecast table's core, penalty and B2B columns with T = core - gamma * penalty + "
            "b * B2B and pace 99.92825203252032; checked against the table's own signal "
            "columns at scoring",
            "head": "per scored signal layer, an OLS margin head with Gaussian scale (M11's "
            "daily_head) fit on the 2021-22 and 2022-23 regular-season games as M11 uses, on "
            "the same layer computed with b-hat (never -1.70). Layers: overlap-load for xpm "
            "and every other arm and for overlap-off, overlap-cos for overlap-cos",
            "scoring_b": {"xpm": -1.70, "b2b-refit": "b-hat", "b2b-off": 0.0},
            "scoring_overlap": {
                "xpm": "overlap-load gamma",
                "overlap-off": 0.0,
                "overlap-cos": "gamma-prime",
            },
            "keys": "M11 projected-minutes game keys (match_games against the archived outer "
            "captures), regular season only",
            "unrated_minutes": "valued at -2 per 100 by the forecast table",
        },
        "comparators": {
            "native_possession": [*COMPARATORS, *BPM_COMPARATORS],
            "native_possession_verdicts": "verdicts are issued for the ablations and for the "
            "lebron, lebron_native, openrapm, bpm_bpm2 and pipm_classic pairs; darko_dpm and "
            "ei_daily native heads include context, so their native MSE has no verdict",
            "bpm_exports": "bpm_bpm2 and pipm_classic are the frozen bpm-validation-v1 canonical "
            "exports, hash-checked against native.json and scored with BPM's own native adapter",
            "game": [*GAME_COMPARATORS, *BASELINES],
            "game_note": "comparators use M11's game_raw projected view and per-comparator "
            "daily heads on the 2021-23 development games, exactly as m11_run does; bpm_bpm2 "
            "and pipm_classic load through the canonical loader with its cold value 0 (as in "
            "the BPM validation)",
            "shared": "m11_run REFERENCES (ei_daily, darko_dpm, team_daily, hca) in the "
            "context_matched and context_free possession views and the game views, with the "
            "xpm arms and the two BPM-validation exports as canonical models",
            "unavailable": "none known at the freeze. A comparator that fails to load stops "
            "the run and the failure is recorded in the report",
        },
        "possession_ablations": {n: list(p) for n, p in POSSESSION_ABLATIONS.items()},
        "possession_structural": {n: list(p) for n, p in POSSESSION_STRUCTURAL.items()},
        "game_ablations": {n: list(p) for n, p in GAME_ABLATIONS.items()},
        "game_structural": {n: list(p) for n, p in GAME_STRUCTURAL.items()},
        "decision_rule": "an arm or ablation improves only if the game-clustered 95% bootstrap "
        "interval of the paired difference (2,000 resamples, seed 2023) lies entirely below 0; "
        "no multiplicity correction",
        "decision_metrics": {
            "possession": "overall native-view possession MSE against unadjusted actual points "
            "(luck, game state, prior, in-season refresh); days 0-14 and after day 14 are "
            "reported and do not decide",
            "game": "overall projected-minutes margin MSE in xPM's native game view (stack "
            "objective, overlap, B2B, and the external-claim check)",
        },
        "primary_result": f"{PRIMARY_COHORT} (Gold 2023-25, previously inspected); "
        "silver_2025_26 (development-exposed) is reported alongside and decides nothing "
        "separately",
        "bootstrap": {"resamples": BOOTSTRAP_RESAMPLES, "seed": BOOTSTRAP_SEED},
        "metrics_secondary": "margin RMSE and win log loss with game- and week-clustered "
        "intervals, Brier and calibration, year-to-year stability of the last regular-season "
        "snapshot and next-season independent RAPM prediction (#28 labels) from the M11 shared "
        "scorer; rookie, low-minute, established and traded possession segments in the native "
        "view",
        "cohorts": {label: [list(s), exposure] for label, (s, exposure) in COHORTS.items()},
        "calibration_seasons": list(DEV_YEARS),
        "early_days": EARLY_DAYS,
        "scope": "DARKO's exact scored possessions and games (match_possessions and match_games "
        "against the archived outer captures)",
        "luck_drift_check": "post-freeze: mean(y_w - y_raw) per 100 of regular-season rows of "
        f"{POSSESSIONS} for 2023-24 to 2025-26, flagged above 0.2 in absolute value",
        "external_diagnostic": "not run (optional, spec §6)",
        "known_deviations": [
            "the stack was tuned and its parents dated before 2023-07-01, but gamma and gamma-"
            "prime were fit on 2009-10 to 2022-23 games, and the stability ridge shrinks the "
            "parent dated t toward the unregularized parent dated t-1 (ADR-0061, #426), so the "
            "2022-23 ridge parent touches 2021-23: development-period label",
            "v2 amends #425-#427 after xpm-freeze-v1 was scored on 2023-26 (ADR-0061): Gold is "
            "previously inspected and Silver development-exposed for every v2 comparison",
            "xpm and its b2b arms use X2's -1.70, a constant fit on 2016-26 that overlaps the "
            "evaluation seasons (overlapping-external-constant label)",
            "overlap-load fits gamma = 0 in every arm, so the primary equals overlap-off",
            "the #425 rolling universe keeps players with box minutes in the 1,825 days before "
            "the cutoff, so v2 snapshots carry about 46% more rows than v1 (mostly inactive "
            "players). The stack centering is possession-weighted and the native views use only "
            "on-court or projected players, so the decision metrics are unaffected; M11's shared "
            "views subtract the unweighted snapshot mean (ADR-0058), so shared-view levels "
            "shift with these rows and context_calibrated is the comparable shared view",
            "the shared game views report xpm arms with a -2 game replacement through a loader "
            "wrapper; the BPM and PIPM comparators keep the canonical default 0",
        ],
        "interpretation_choices": [
            "gt-weight and foul-wide are fixed-weight substitutions (substitution_arms)",
            "variants share xpm's possession predictions, so possession ablations list only the "
            "nine arms that differ in ratings",
            "an overlap-cos head is fit on the cos layer with b-hat; the registered text fits "
            "one head per arm, and the cos layer is the arm's signal for that variant",
            "static and stack-poss enter the game view with their own forecast rows and heads",
            "opening days equal the PIPM build's, asserted for 2021-2025",
        ],
        "labels": {
            "outer_gold_2023_25": "previously inspected",
            "silver_2025_26": "development-exposed",
            "development_2021_23": "stack weights, h, b-hat, gamma and the margin heads use "
            "games before 2023-07-01; gamma, the heads and the stability ridge touch 2021-23",
            "xpm_b2b": "arms using b = -1.70 carry the overlapping-external-constant label",
        },
    }


def check_freeze(processed: Path, cache: Path) -> str:
    """Return the freeze digest, refusing to score if it is uncommitted or anything moved."""
    committed = subprocess.check_output(
        ["git", "show", f"HEAD:{FREEZE.relative_to(ROOT)}"], cwd=ROOT
    )
    if committed != FREEZE.read_bytes():
        raise ValueError("Commit the xPM freeze record before scoring")
    frozen = json.loads(committed)
    current = record(processed, cache)
    changed = [
        key
        for key in frozen
        if key not in IGNORED_IN_CHECK and frozen[key] != json.loads(json.dumps(current[key]))
    ]
    if changed:
        raise ValueError(f"The evaluation differs from the freeze record: {changed}")
    return sha256_file(FREEZE)


def _clean_tree() -> str:
    if subprocess.check_output(["git", "status", "--porcelain", "--", "src"], cwd=ROOT):
        raise ValueError("Commit the source tree before scoring")
    return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()


# --- Snapshot export -------------------------------------------------------------------------

EXPORT_SQL = """
COPY (
    SELECT r.model_id, r.config_hash, r.clock_type, r.season, r.as_of_date, r.fit_through,
           r.player_id, r.o_impact, r.d_impact, r.total_impact
    FROM read_parquet('{source}') r
    JOIN needed n ON r.season = n.season AND r.as_of_date = n.day
    ORDER BY r.season, r.as_of_date, r.player_id
) TO '{path}' (FORMAT PARQUET)
"""


def export_snapshots(
    db: Any, source: Path, dates: list[tuple[int, date]], path: Path, expected_hash: str
) -> list[tuple[int, date, int, float, float]]:
    """Filter a stack rating file to the scored dates and write M11's canonical parquet.

    Every scored date must have a snapshot, ratings must be finite and the config hash must be
    the arm's recorded hash. Returns the rows for the native view."""
    db.execute("CREATE OR REPLACE TEMP TABLE needed (season INTEGER, day DATE)")
    db.executemany("INSERT INTO needed VALUES (?, ?)", dates)
    db.execute(EXPORT_SQL.format(source=source, path=path))
    meta = db.execute(
        f"SELECT DISTINCT config_hash, clock_type FROM read_parquet('{path}')"
    ).fetchall()
    if meta != [(expected_hash, "pregame")]:
        raise ValueError(f"{source.name}: unexpected config hash or clock {meta}")
    bad = db.execute(
        f"SELECT count(*) FROM read_parquet('{path}') "
        "WHERE NOT (isfinite(o_impact) AND isfinite(d_impact))"
    ).fetchone()
    if bad != (0,):
        raise ValueError(f"{source.name}: non-finite exported rating")
    missing = db.execute(
        "SELECT count(*) FROM needed n WHERE NOT EXISTS (SELECT 1 FROM "
        f"read_parquet('{path}') s WHERE s.season = n.season AND s.as_of_date = n.day)"
    ).fetchone()
    if missing != (0,):
        raise ValueError(f"{source.name}: {missing[0] if missing else '?'} dates lack a snapshot")
    rows = db.execute(
        f"SELECT season, as_of_date, player_id, o_impact, d_impact FROM read_parquet('{path}')"
    ).fetchall()
    return [(int(s), d, int(p), float(o), float(dd)) for s, d, p, o, dd in rows]


def native_adapter(
    model: str,
    digest: str,
    rows: list[tuple[int, date, int, float, float]],
    levels: dict[tuple[int, date], float],
    cold: tuple[float, float] = (0.0, 0.0),
) -> DailyRatings:
    days = {(s, d) for s, d, *_ in rows}
    missing = sorted(days - levels.keys())
    if missing and any(s >= 2023 for s, _ in missing):
        raise ValueError(f"No LEBRON level for {missing[:3]}")
    scored = {key for key in days if key in levels}
    heads = {key: (levels[key], None, *cold) for key in scored}
    records = [(s, d, p, o, dd, None) for s, d, p, o, dd in rows if (s, d) in scored]
    return from_records(model, digest, records, heads)


def opening_days(db: Any, build: Path) -> dict[int, date]:
    """First snapshot date of each season (the xpm ratings start on the opener)."""
    rows = db.execute(
        f"SELECT season, min(as_of_date) FROM read_parquet('{build / 'ratings_xpm.parquet'}') "
        "GROUP BY season"
    ).fetchall()
    return {int(s): d for s, d in rows}


def check_opening_days(opening: dict[int, date], pipm_build: Path) -> None:
    expected = _json(pipm_build / "manifest.json")["opening_days"]
    for season in freeze.SEASONS:
        if opening[season] != date.fromisoformat(expected[str(season)]):
            raise ValueError(f"{season}: xPM opening day differs from the PIPM build's")


def export_arms(
    db: Any,
    stack: Path,
    config_hashes: dict[str, str],
    dates: list[tuple[int, date]],
    levels: dict[tuple[int, date], float],
    output: Path,
) -> tuple[dict[str, DailyRatings], dict[str, tuple[Path, str]], dict[str, dict[str, int]]]:
    exports: dict[str, tuple[Path, str]] = {}
    natives: dict[str, DailyRatings] = {}
    coverage: dict[str, dict[str, int]] = {}
    for arm in ARMS:
        path = output / f"{model_id(arm)}.parquet"
        digest = config_hashes[arm]
        rows = export_snapshots(db, stack / f"ratings_{arm}.parquet", dates, path, digest)
        exports[model_id(arm)] = (path, digest)
        natives[model_id(arm)] = native_adapter(model_id(arm), digest, rows, levels)
        coverage[arm] = {"rows": len(rows), "dates": len({(s, d) for s, d, *_ in rows})}
        print(f"exported {arm}: {len(rows)} rows", flush=True)
    return natives, exports, coverage


def bpm_paths(processed: Path) -> dict[str, tuple[Path, str]]:
    """The frozen BPM-validation exports for bpm2 and pipm_classic, hash-checked."""
    root = processed / BPM_NATIVE
    native = _json(root / "native.json")
    digest = sha256_file(RESEARCH / "bpm-freeze-v1.json")
    if native["freeze_sha256"] != digest:
        raise ValueError("The BPM exports were made under a different freeze")
    paths: dict[str, tuple[Path, str]] = {}
    for name in BPM_COMPARATORS:
        path = root / f"{name}.parquet"
        if sha256_file(path) != native["exports_sha256"][name]:
            raise ValueError(f"{name} export differs from the BPM native.json")
        paths[name] = (path, digest)
    return paths


def bpm_exports(
    processed: Path, levels: dict[tuple[int, date], float]
) -> tuple[dict[str, DailyRatings], dict[str, tuple[Path, str]]]:
    """Native adapters (BPM's own, with its cold split) for the two BPM-validation exports."""
    import duckdb

    paths = bpm_paths(processed)
    adapters: dict[str, DailyRatings] = {}
    with duckdb.connect() as db:
        for name, (path, digest) in paths.items():
            raw = db.execute(
                f"SELECT season, as_of_date, player_id, o_impact, d_impact "
                f"FROM read_parquet('{path}')"
            ).fetchall()
            rows = [(int(s), d, int(p), float(o), float(dd)) for s, d, p, o, dd in raw]
            adapters[name] = native_adapter(name, digest, rows, levels, BPM_COLD)
    return adapters, paths


# --- Possession scoring ----------------------------------------------------------------------


def _pair(y: Any, clusters: Any, preds: dict[str, Any], arm: str, ref: str) -> dict[str, Any]:
    result = paired_delta(y, preds[arm], preds[ref], {"game": clusters})
    result["verdict"] = verdict(result)
    return result


def possession_block(y: Any, clusters: Any, preds: dict[str, Any]) -> dict[str, Any]:
    return {
        "possessions": int(y.size),
        "games": int(np.unique(clusters).size),
        "mse": {name: float(np.mean((y - p) ** 2)) for name, p in preds.items()},
        "ablations": {
            name: _pair(y, clusters, preds, a, r)
            for name, (a, r) in POSSESSION_ABLATIONS.items()
            if a in preds and r in preds
        },
        "structural": {
            name: _pair(y, clusters, preds, a, r)
            for name, (a, r) in POSSESSION_STRUCTURAL.items()
            if a in preds and r in preds
        },
    }


# --- Native game view ------------------------------------------------------------------------

FORECAST_COLUMNS = (
    "game_id",
    "game_date",
    "b2b_home",
    "b2b_away",
    "core_home",
    "core_away",
    "load_home",
    "load_away",
    "cos_home",
    "cos_away",
    "gamma_load",
    "gamma_cos",
    "b_hat",
    "home_edge_points",
    "neutral_site",
    "signal",
    "signal_overlap_off",
    "signal_overlap_cos",
    "signal_b2b_refit",
    "signal_b2b_off",
)


def load_forecasts(db: Any, stack: Path, arm: str) -> dict[str, Any]:
    """The arm's forecast rows by column, with a game_id position map."""
    cols = ", ".join(FORECAST_COLUMNS)
    data = db.execute(
        f"SELECT {cols} FROM read_parquet('{stack / 'team_game_forecasts.parquet'}') "
        "WHERE arm = ? AND season >= 2020",
        [arm],
    ).fetchnumpy()
    out: dict[str, Any] = {k: np.asarray(v) for k, v in data.items()}
    out["pos"] = {str(g): i for i, g in enumerate(out["game_id"].tolist())}
    return out


def layer_raw(t: dict[str, Any], layer: str, b: Any, gamma: Any = None) -> Any:
    """Raw margin signal of a forecast layer: (pace/100)(T_home - T_away) + home edge.

    ``layer`` is ``load`` or ``cos``; ``b`` is a scalar or per-game array; ``gamma`` defaults to
    the layer's own fitted value (0 gives overlap-off)."""
    if layer not in ("load", "cos"):
        raise ValueError(layer)
    g = t[f"gamma_{layer}"] if gamma is None else gamma
    th = t["core_home"] - g * t[f"{layer}_home"] + b * t["b2b_home"]
    ta = t["core_away"] - g * t[f"{layer}_away"] + b * t["b2b_away"]
    return forecast.FROZEN_PACE / 100.0 * (th - ta) + t["home_edge_points"]


def check_layers(t: dict[str, Any]) -> None:
    """The rebuilt layers must reproduce the table's own signal columns."""
    edge = t["home_edge_points"]
    pairs = {
        "signal": layer_raw(t, "load", forecast.B2B_X2) - edge,
        "signal_overlap_off": layer_raw(t, "load", forecast.B2B_X2, 0.0) - edge,
        "signal_overlap_cos": layer_raw(t, "cos", forecast.B2B_X2) - edge,
        "signal_b2b_refit": layer_raw(t, "load", t["b_hat"]) - edge,
        "signal_b2b_off": layer_raw(t, "load", 0.0) - edge,
    }
    for name, rebuilt in pairs.items():
        if not np.allclose(rebuilt, t[name], atol=1e-8, rtol=0):
            raise ValueError(f"Rebuilt {name} differs from the forecast table")


def forecast_positions(t: dict[str, Any], games: list[Game]) -> Any:
    missing = [g.game_id for g in games if g.game_id not in t["pos"]]
    if missing:
        raise ValueError(f"{len(missing)} games lack forecast rows, e.g. {missing[:3]}")
    at = np.array([t["pos"][g.game_id] for g in games], dtype=np.int64)
    if not np.array_equal(t["game_date"][at], [g.day.toordinal() for g in games]):
        raise ValueError("Forecast game dates differ from the game keys")
    if np.any(t["neutral_site"][at]):
        raise ValueError("A neutral-site game is in the scored keys")
    return at


def b2b_term(t: dict[str, Any], games: list[Game]) -> Any:
    """xPM's pre-2023 back-to-back term in margin points per game: (pace/100) * b-hat *
    (B2B_home - B2B_away), with b-hat each forecast row's dated parent (#428 diagnostic)."""
    c = _sub(t, forecast_positions(t, games))
    return forecast.FROZEN_PACE / 100.0 * c["b_hat"] * (c["b2b_home"] - c["b2b_away"])


def b2b_head(games: list[Game], raw: Any, b2b: Any) -> dict[str, float]:
    """B2B-matched margin head (#464): OLS of (margin - B2B term) on the raw signal over the
    development games, with M11's daily-head cohort checks. With ``calibrate_b2b`` the B2B term
    enters the margin with coefficient 1 after the model's own head a + b * raw, so every model
    gets the same B2B adjustment. (#428 fit one slope on raw + B2B, which multiplied the B2B
    term by each model's rating-scale slope: 0.53 for pipm_classic, 1.10 for xpm.)"""
    daily_head(games, raw)
    if np.shape(b2b) != np.shape(raw):
        raise ValueError("B2B term and raw signal differ in length")
    if not np.isfinite(b2b).all():
        raise ValueError("B2B term has non-finite values")
    margin = np.asarray([g.margin for g in games], dtype=np.float64)
    return fit_calibration(np.asarray(raw, dtype=np.float64), margin - b2b)


def calibrate_b2b(raw: Any, head: dict[str, float], b2b: Any) -> tuple[Any, Any]:
    """(margin, win probability) with margin = a + b * raw + B2B term (``b2b_head``)."""
    margin = calibrate(raw, head)[0] + b2b
    return margin, np.clip(normal_cdf(margin / float(head["sigma"])), 1e-15, 1 - 1e-15)


def xpm_b2b_matched(t: dict[str, Any], dev_games: list[Game], games: list[Game]) -> Any:
    """``xpm-b2b-matched``: xpm's B2B-free overlap-load layer with the B2B term added after the
    head exactly as for ``<comparator>+b2b`` (#464)."""
    check_layers(t)
    dev, cohort = _sub(t, forecast_positions(t, dev_games)), _sub(t, forecast_positions(t, games))
    head = b2b_head(dev_games, layer_raw(dev, "load", 0.0), b2b_term(t, dev_games))
    return calibrate_b2b(layer_raw(cohort, "load", 0.0), head, b2b_term(t, games))


def _sub(t: dict[str, Any], at: Any) -> dict[str, Any]:
    return {k: v[at] for k, v in t.items() if k != "pos" and hasattr(v, "__getitem__")}


def xpm_game_raw(
    t: dict[str, Any], dev_games: list[Game], games: list[Game]
) -> dict[str, tuple[Any, Any]]:
    """Calibrated (margin, win probability) per xpm model on ``games``, with heads fit on dev.

    The head of each scored layer is fit on the same layer computed with b-hat (spec §7)."""
    check_layers(t)
    dev, cohort = _sub(t, forecast_positions(t, dev_games)), _sub(t, forecast_positions(t, games))
    head_load = daily_head(dev_games, layer_raw(dev, "load", dev["b_hat"]))
    head_off = daily_head(dev_games, layer_raw(dev, "load", dev["b_hat"], 0.0))
    head_cos = daily_head(dev_games, layer_raw(dev, "cos", dev["b_hat"]))
    b = forecast.B2B_X2
    return {
        "xpm": calibrate(layer_raw(cohort, "load", b), head_load),
        "overlap-off": calibrate(layer_raw(cohort, "load", b, 0.0), head_off),
        "overlap-cos": calibrate(layer_raw(cohort, "cos", b), head_cos),
        "b2b-refit": calibrate(layer_raw(cohort, "load", cohort["b_hat"]), head_load),
        "b2b-off": calibrate(layer_raw(cohort, "load", 0.0), head_load),
    }


def game_block(
    games: list[Game],
    preds: dict[str, tuple[Any, Any]],
    pairs: dict[str, tuple[str, str]],
) -> dict[str, Any]:
    """Margin MSE decision metric plus RMSE, log loss, Brier and calibration per model."""
    margin = np.asarray([g.margin for g in games], dtype=np.float64)
    weeks = week_clusters(np.asarray([g.day.toordinal() for g in games], dtype=np.int64))
    clusters = {"game": np.arange(len(games), dtype=np.int64), "week": weeks}
    out: dict[str, Any] = {"games": len(games), "arms": {}, "paired": {}}
    for name, (m, p) in preds.items():
        out["arms"][name] = {
            **metrics(margin, m, p),
            "margin_mse": float(np.mean((m - margin) ** 2)),
        }
    for label, (a, r) in pairs.items():
        if a not in preds or r not in preds:
            continue
        mse = paired_delta(margin, preds[a][0], preds[r][0], clusters)
        other = paired(margin, preds[a], preds[r], clusters)
        out["paired"][label] = {
            "model": a,
            "reference": r,
            "mse_delta": mse["delta"],
            "mse_ci95_game": mse["ci95_game"],
            "mse_ci95_week": mse["ci95_week"],
            "verdict_game": verdict({"ci95_game": mse["ci95_game"]}),
            "verdict_week": verdict({"ci95_game": mse["ci95_week"]}),
            **other,
        }
    return out


def comparator_game_preds(
    data: Path,
    cache: Path,
    games: list[Game],
    index: BoxIndex,
    all_games: list[Game],
    dev: list[Game],
    seasons: tuple[int, ...],
    pace: float,
    team_cfg: dict[str, Any],
    canonical: dict[str, tuple[Path, str]],
    b2b: tuple[Any, Any] | None = None,
) -> dict[str, tuple[Any, Any]]:
    """M11's projected-view game predictions for the comparators, as `m11_run.run` builds them.

    With ``b2b`` (dev and scored B2B terms), each comparator is also scored with that term added
    after its own head (``b2b_head``, ``<name>+b2b``)."""
    replay = cache / "replay.duckdb"
    dev_team = m11_run.team_raw(dev, all_games, team_cfg["half_life"], team_cfg["ridge"])
    raw_team = m11_run.team_raw(games, all_games, team_cfg["half_life"], team_cfg["ridge"])
    preds = {
        "team_daily": calibrate(raw_team, daily_head(dev, dev_team)),
        "hca": calibrate(np.zeros(len(games)), daily_head(dev, np.zeros(len(dev)))),
    }
    for name in GAME_COMPARATORS:
        source = canonical.get(name)
        dev_adapter = load_rating_adapter(name, data, replay, DEV_YEARS, canonical=source)
        dev_raw = game_raw(dev, index, dev_adapter, pace, view="projected")[0]
        head = daily_head(dev, dev_raw)
        adapter = load_rating_adapter(name, data, replay, seasons, canonical=source)
        raw = game_raw(games, index, adapter, pace, view="projected")[0]
        preds[name] = calibrate(raw, head)
        if b2b is not None:
            head_b2b = b2b_head(dev, dev_raw, b2b[0])
            preds[f"{name}{B2B_SUFFIX}"] = calibrate_b2b(raw, head_b2b, b2b[1])
    return preds


# --- Luck drift ------------------------------------------------------------------------------

DRIFT_SQL = """
SELECT season_start_year AS season,
       100 * avg(y_w0 - y_raw), 100 * avg(y_w25 - y_raw), 100 * avg(y_w50 - y_raw), count(*)
FROM read_parquet({files})
WHERE season_type = 'regular' AND season_start_year BETWEEN {first} AND {last}
GROUP BY ALL ORDER BY ALL
"""


def luck_drift(db: Any, processed: Path, first: int = 2023, last: int = 9999) -> dict[str, Any]:
    """League-mean adjusted-minus-actual points per 100 by season (spec §7 luck drift)."""
    files = [str(p) for p in sorted((processed / POSSESSIONS).glob("20*.parquet"))]
    rows = db.execute(DRIFT_SQL.format(files=files, first=first, last=last)).fetchall()
    return {
        str(int(s)): {
            "w0": float(a),
            "w25": float(b),
            "w50": float(c),
            "possessions": int(n),
            "exceeds_0_2": [
                name for name, v in (("w0", a), ("w25", b), ("w50", c)) if abs(v) > 0.2
            ],
        }
        for s, a, b, c, n in rows
    }


# --- Stability by year (native, last snapshot) -------------------------------------------------


def _write(path: Path, obj: Any) -> None:
    path.write_text(json.dumps(obj, indent=2, sort_keys=True, allow_nan=False) + "\n")


def _config_hashes(stack: Path) -> dict[str, str]:
    hashes: dict[str, str] = _json(stack / "parameters.json")["config_hash"]
    return {arm: hashes[arm] for arm in ARMS}


def _load_games(data: Path) -> tuple[list[Game], BoxIndex, float, dict[str, Any]]:
    config = parse_config(ADDENDUM.read_text())
    logs, games = darko._load_all_logs_and_games(data / "raw", config)
    index = BoxIndex.build(logs)
    published, _ = _published_games(data / "processed")
    return games, index, float(published["pace"]), published["selected_team_config"]


def _dev_games(games: list[Game]) -> list[Game]:
    dev = [
        g
        for g in games
        if g.season in DEV_YEARS
        and not g.playoff
        and g.home is not None
        and g.away is not None
        and g.margin is not None
    ]
    dev.sort(key=lambda g: (g.day, g.game_id))
    return dev


def score(data: Path, cache: Path, baseline: Path, output: Path) -> None:
    import duckdb

    started = time.perf_counter()
    processed = data / "processed"
    stack = processed / STACK
    commit = _clean_tree()
    digest = check_freeze(processed, cache)
    verify_cache(cache, required={"outer", "development", "lebron"})
    output.mkdir(parents=True, exist_ok=False)
    dates = freeze.needed_dates(cache)
    levels = freeze.level_heads(cache)
    with duckdb.connect() as db:
        opening = opening_days(db, stack)
        check_opening_days(opening, processed / "pipm-rating-v2")
        natives, exports, coverage = export_arms(
            db, stack, _config_hashes(stack), dates, levels, output
        )
        bpm_native, bpm_files = bpm_exports(processed, levels)
        natives.update(bpm_native)
        drift = luck_drift(db, processed)
        tables = {arm: load_forecasts(db, stack, arm) for arm in ARMS}
    reference, captures = archived_inputs(data, baseline)
    del reference
    games, index, pace, team_cfg = _load_games(data)
    dev = _dev_games(games)
    results: dict[str, Any] = {}
    for label, (seasons, exposure) in COHORTS.items():
        with TemporaryDirectory(prefix="xpm-rows-") as tmp:
            rows_ = load_rows(processed, seasons, Path(tmp))
        selected = match_possessions(rows_, captures[label])
        y = rows_.y[selected]
        clusters = rows_.game[selected]
        preds: dict[str, Any] = {}
        cold: dict[str, int] = {}
        for name, adapter in natives.items():
            pred = possession_ratings(rows_, selected, adapter)
            if pred.native is None:
                raise ValueError(f"{name}: incomplete native prediction")
            preds[name] = pred.native
            cold[name] = int(pred.fallback_offense.sum() + pred.fallback_defense.sum())
        for name in COMPARATORS:
            adapter = load_rating_adapter(name, data, cache / "replay.duckdb", seasons)
            native = possession_ratings(rows_, selected, adapter).native
            if native is None:
                raise ValueError(f"{name}: no native head")
            preds[name] = native
        season = rows_.season[selected]
        since = rows_.day[selected] - np.array([opening[int(s)].toordinal() for s in season])
        early = since <= EARLY_DAYS

        def sub(mask: Any, y: Any = y, clusters: Any = clusters, preds: Any = preds) -> Any:
            return possession_block(y[mask], clusters[mask], {k: v[mask] for k, v in preds.items()})

        ps = m11_run._segments(
            season,
            rows_.day[selected],
            rows_.offense[selected],
            rows_.defense[selected],
            index,
        )
        segments = {key: sub(ps[key]) for key in SEGMENTS if ps[key].any()}
        by_season = {str(s): sub(season == s) for s in seasons if (season == s).any()}
        possession = {
            "all": possession_block(y, clusters, preds),
            "days_0_14": sub(early),
            "after_day_14": sub(~early),
            "by_season": by_season,
            "segments": segments,
            "cold_slots": cold,
        }
        # Native game view on M11's projected-minutes keys.
        actual_games = match_games(games, captures[label], seasons)
        game_preds: dict[str, tuple[Any, Any]] = {}
        for arm in ARMS:
            variants = xpm_game_raw(tables[arm], dev, actual_games)
            game_preds[model_id(arm)] = variants["xpm"]
            if arm == "xpm":
                for variant in VARIANTS:
                    game_preds[variant_id(variant)] = variants[variant]
                game_preds[XPM_B2B_MATCHED] = xpm_b2b_matched(tables[arm], dev, actual_games)
        game_preds.update(
            comparator_game_preds(
                data,
                cache,
                actual_games,
                index,
                games,
                dev,
                seasons,
                pace,
                team_cfg,
                bpm_files,
                (b2b_term(tables["xpm"], dev), b2b_term(tables["xpm"], actual_games)),
            )
        )
        game_pairs = {**GAME_ABLATIONS, **GAME_STRUCTURAL, **GAME_B2B_MATCHED}
        game_year = np.array([g.season for g in actual_games])
        by_game_season = {
            str(s): game_block(
                [g for g in actual_games if g.season == s],
                {k: (m[game_year == s], p[game_year == s]) for k, (m, p) in game_preds.items()},
                game_pairs,
            )
            for s in seasons
        }
        results[label] = {
            "exposure": exposure,
            "possession": possession,
            "game": game_block(actual_games, game_preds, game_pairs),
            "game_by_season": by_game_season,
        }
        print(f"scored {label}", flush=True)
    _write(
        output / "native.json",
        {
            "freeze_sha256": digest,
            "git_commit": commit,
            "coverage": coverage,
            "luck_drift": drift,
            "results": results,
            "exports_sha256": {name: sha256_file(p) for name, (p, _) in exports.items()},
            "bpm_exports_sha256": {name: sha256_file(p) for name, (p, _) in bpm_files.items()},
            "runtime_seconds": time.perf_counter() - started,
            "peak_memory_mib": _peak_memory_mib(),
        },
    )


def dry(data: Path, cache: Path, output: Path) -> None:
    """Development-only smoke run on 2021-22.

    Exercises the exports, the native possession view (with segments), the BPM comparator
    exports, the xPM and comparator game paths on the 2021-23 development games, the -2
    replacement wrapper and the drift query on 2021-22. No freeze, no DARKO scope and no verdict
    is used, and no outcome dated 2023-07-01 or later is scored."""
    import duckdb

    started = time.perf_counter()
    processed = data / "processed"
    stack = processed / STACK
    output.mkdir(parents=True, exist_ok=False)
    dates = [(s, d) for s, d in freeze.needed_dates(cache) if s == DRY_SEASON]
    levels = freeze.level_heads(cache)
    with duckdb.connect() as db:
        opening = opening_days(db, stack)
        check_opening_days(opening, processed / "pipm-rating-v2")
        natives, exports, coverage = export_arms(
            db, stack, _config_hashes(stack), dates, levels, output
        )
        bpm_native, bpm_files = bpm_exports(processed, levels)
        tables = {arm: load_forecasts(db, stack, arm) for arm in ARMS}
        drift = luck_drift(db, processed, 2021, 2022)
    with TemporaryDirectory(prefix="xpm-dry-") as tmp:
        rows_ = load_rows(processed, (DRY_SEASON,), Path(tmp))
    selected = np.flatnonzero(~rows_.playoff)
    preds: dict[str, Any] = {}
    for name, adapter in {**natives, **bpm_native}.items():
        native = possession_ratings(rows_, selected, adapter).native
        if native is None:
            raise ValueError(f"{name}: incomplete native prediction")
        preds[name] = native
    for name in COMPARATORS:
        if name == "lebron_native":
            continue  # the same-day head has no development snapshots
        adapter = load_rating_adapter(name, data, cache / "replay.duckdb", (DRY_SEASON,))
        native = possession_ratings(rows_, selected, adapter).native
        if native is None:
            raise ValueError(f"{name}: no native head")
        preds[name] = native
    y = rows_.y[selected]
    games, index, pace, team_cfg = _load_games(data)
    dev = _dev_games(games)
    ps = m11_run._segments(
        rows_.season[selected],
        rows_.day[selected],
        rows_.offense[selected],
        rows_.defense[selected],
        index,
    )
    clusters = rows_.game[selected]
    segments = {
        k: possession_block(y[ps[k]], clusters[ps[k]], {n: p[ps[k]] for n, p in preds.items()})
        for k in SEGMENTS
    }
    # Game paths on the development games: the heads are fit on the same games, so only the
    # execution is shown. Season 2021 games for the shared-replacement adapter check.
    year = [g for g in dev if g.season == DRY_SEASON]
    game_preds: dict[str, tuple[Any, Any]] = {}
    for arm in ARMS:
        variants = xpm_game_raw(tables[arm], dev, dev)
        game_preds[model_id(arm)] = variants["xpm"]
        if arm == "xpm":
            game_preds.update({variant_id(var): variants[var] for var in VARIANTS})
            game_preds[XPM_B2B_MATCHED] = xpm_b2b_matched(tables[arm], dev, dev)
    game_preds.update(
        comparator_game_preds(
            data,
            cache,
            dev,
            index,
            games,
            dev,
            DEV_YEARS,
            pace,
            team_cfg,
            bpm_files,
            (b2b_term(tables["xpm"], dev),) * 2,
        )
    )
    game = game_block(dev, game_preds, {**GAME_ABLATIONS, **GAME_STRUCTURAL, **GAME_B2B_MATCHED})
    with xpm_game_replacement():
        adapter = load_rating_adapter(
            "xpm",
            data,
            cache / "replay.duckdb",
            (DRY_SEASON,),
            canonical=exports[model_id("xpm")],
        )
    raw, cold = game_raw(year, index, adapter, pace, view="projected")
    shared_xpm = {
        "games": len(year),
        "raw_mean": float(np.mean(raw)),
        "cold_minute_share_mean": float(np.mean(cold)),
        "game_cold": adapter.snapshot(DRY_SEASON, year[0].day).game_cold,
    }
    _write(
        output / "dry.json",
        {
            "season": DRY_SEASON,
            "coverage": coverage,
            "luck_drift_2021_22": drift,
            "result": possession_block(y, clusters, preds),
            "segments": segments,
            "game_development": game,
            "shared_xpm_adapter": shared_xpm,
            "runtime_seconds": time.perf_counter() - started,
            "peak_memory_mib": _peak_memory_mib(),
        },
    )


# --- Shared M11 run ----------------------------------------------------------------------------


@contextmanager
def xpm_game_replacement() -> Iterator[None]:
    """Give xpm snapshots the -2 game replacement value in M11's canonical loader (Original).

    `bil.evaluation` is frozen, and its loader gives every non-LEBRON model a 0 game value. The
    wrapper only sets `game_cold` on `xpm*` snapshots and leaves every other model untouched."""
    original = m11_ratings.canonical_parquet

    def wrapped(model: str, config_hash: str, path: Path) -> DailyRatings:
        ratings = original(model, config_hash, path)
        if not model.startswith("xpm"):
            return ratings
        days = {k: dataclasses.replace(s, game_cold=GAME_COLD) for k, s in ratings.days.items()}
        return DailyRatings(ratings.model_id, ratings.config_hash, days, ratings.carry)

    setattr(m11_inputs, "canonical_parquet", wrapped)  # noqa: B010
    try:
        yield
    finally:
        setattr(m11_inputs, "canonical_parquet", original)  # noqa: B010


def shared(data: Path, cache: Path, baseline: Path, output: Path, exports: Path) -> None:
    """The M11 shared scorer on the exported snapshots (run after `score`)."""
    _clean_tree()
    processed = data / "processed"
    digest = check_freeze(processed, cache)
    native = _json(exports / "native.json")
    if native["freeze_sha256"] != digest:
        raise ValueError("The exports were made under a different freeze")
    for name, expected in native["exports_sha256"].items():
        if sha256_file(exports / f"{name}.parquet") != expected:
            raise ValueError(f"{name} export differs from native.json")
    stack = processed / STACK
    hashes = _config_hashes(stack)
    canonical = {model_id(a): (exports / f"{model_id(a)}.parquet", hashes[a]) for a in ARMS}
    canonical.update(bpm_paths(processed))
    with xpm_game_replacement():
        m11_run.run(data, cache, baseline, output, canonical=canonical)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("freeze", "score", "shared", "dry"))
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument(
        "--cache",
        type=Path,
        default=Path("data/processed/m11/issue-347-four-model-v1/rating-cache"),
    )
    parser.add_argument(
        "--baseline", type=Path, default=Path("data/processed/openrapm/v3-run/baseline.npz")
    )
    parser.add_argument("--output", type=Path)
    parser.add_argument("--exports", type=Path)
    parser.add_argument("--force", action="store_true", help="overwrite a committed record")
    args = parser.parse_args()
    if args.command == "freeze":
        tracked = subprocess.run(
            ["git", "cat-file", "-e", f"HEAD:{FREEZE.relative_to(ROOT)}"], cwd=ROOT
        ).returncode
        if tracked == 0 and not args.force:
            parser.error("A freeze record is already committed; pass --force to overwrite it")
        _write(FREEZE, record(args.data / "processed", args.cache))
    elif args.command == "score":
        score(args.data, args.cache, args.baseline, args.output)
    elif args.command == "dry":
        dry(args.data, args.cache, args.output)
    else:
        shared(args.data, args.cache, args.baseline, args.output, args.exports)


if __name__ == "__main__":
    main()
