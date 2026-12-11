"""PULSE validation on the M11 harness (#361; pulse-methodology.md §7).

`freeze` writes `docs/research/pulse-freeze-v2.json` before any 2023+ outcome is scored. `score`
refuses to run unless that record is committed and still matches the code and inputs. It then:

1. exports every Season PULSE (`pulse-season-v4`) and Current PULSE (`pulse-current-v1`) arm as M11
   canonical daily snapshots on the harness's scored dates;
2. scores the preregistered native possession predictor, level + sum offense o - sum defense d per
   100, with the level from LEBRON v2 `classic`'s lag-1 `recent:30` head, no context term and 0 for
   unrated players, against the frozen comparators on DARKO's exact possessions (Gold, Silver);
3. reports the Current PULSE posterior-uncertainty diagnostic (ratings movement and residuals by
   `uncertainty_std`).

`shared` runs the M11 shared scorer (`bil.evaluation.m11_run.run`) on the exports, with the
canonical xpm, bpm_bpm2 and pipm_classic exports and `REFERENCES` widened to every structural
comparator, for the projected-minutes game views (the external-claim metric). `report` merges the
two into `docs/research/pulse-validation-v1.json` with the §7 verdicts.
"""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import re
import subprocess
import time
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import numpy as np

from bil.data.pilot_sources import sha256_file
from bil.evaluation import freeze, m11_inputs, m11_run
from bil.evaluation.m11 import possession_ratings
from bil.evaluation.m11_inputs import (
    BASELINES,
    COHORTS,
    RESEARCH,
    archived_inputs,
    load_rating_adapter,
    load_rows,
    match_possessions,
    verify_cache,
)
from bil.evaluation.m11_ratings import DailyRatings, from_records
from bil.models.darko import validation as darko
from bil.models.expected_impact_outer import ADDENDUM, parse_config
from bil.models.pulse import current, season
from bil.models.rapm.baseline import BOOTSTRAP_RESAMPLES, BOOTSTRAP_SEED, _peak_memory_mib
from bil.models.rapm.multiseason import paired_delta, verdict, week_clusters
from bil.models.team_outcomes import BoxIndex

VERSION = "pulse-freeze-v2"
ROOT = RESEARCH.parents[1]
FREEZE = RESEARCH / "pulse-freeze-v2.json"
SEASON_BUILD = "pulse-season-v4"
CURRENT_BUILD = "pulse-current-v1"
THETA_FIT = "pulse-current-v1-fit/theta-fit.json"
GATES = ("pulse-kalman-gate-v2.json", "pulse-kalman-gate-v2-amended.json",
         "pulse-kalman-gate-joint.json")  # fmt: skip
ROOTS = ("bil.models.pulse.validation", "bil.evaluation.m11_run")
LEVEL_MODEL = freeze.LEVEL_MODEL
PRIMARY_COHORT = "outer_gold_2023_25"
SEGMENTS = ("rookie", "established", "low_minute", "traded")
IGNORED_IN_CHECK = ("harness_base_commit",)

SEASON_IDS: dict[str, str] = dict(season.MODEL_IDS)  # arm -> model id
CURRENT_IDS: dict[str, str] = dict(current.MODEL_IDS)
SEASON_PRIMARY = SEASON_IDS["pulse"]  # season_pulse_ahead
CURRENT_ARM = "current_pulse"
CURRENT_PRIMARY = CURRENT_IDS[CURRENT_ARM]
PULSE_MODELS = (*CURRENT_IDS.values(), *SEASON_IDS.values())

# Frozen comparators. Adapter comparators come from the M11 rating cache; canonical comparators
# are frozen exports hash-checked against their validation's native.json and freeze record.
ADAPTER_COMPARATORS = ("lebron", "darko_dpm", "ei_daily", "openrapm")
CANONICAL_COMPARATORS = {
    "xpm": ("xpm-validation-v2/native", "xpm-freeze-v2.json"),
    "bpm_bpm2": ("bpm-validation-v2/native", "bpm-freeze-v2.json"),
    "pipm_classic": ("pipm-validation-v1/native", "pipm-freeze-v1.json"),
}
# Native-view cold priors of the canonical comparators (their own frozen values, as in #348).
COMPARATOR_COLD = {"xpm": (0.0, 0.0), "bpm_bpm2": (-1.7, -0.3), "pipm_classic": (-1.7, -0.3)}
# Their shared-view game value for unrated minutes: xPM's -2 wrapper (#355); BPM and PIPM get
# sum(cold) = -2 from M11's loader (as M11 v1). PULSE arms keep 0 (spec §3.8).
COMPARATOR_GAME_COLD = {"xpm": -2.0}
# Comparators whose M11 native head includes a context term: reported, no native verdict.
CONTEXT_HEADS = ("darko_dpm", "ei_daily")

# Ablations: (ablation, primary). "worse" (interval above 0) means the mechanism is a gain.
POSSESSION_ABLATIONS = {
    **{arm: (SEASON_IDS[arm], SEASON_PRIMARY) for arm in SEASON_IDS if arm != "pulse"},
    **{arm: (CURRENT_IDS[arm], CURRENT_PRIMARY) for arm in CURRENT_IDS if arm != "current_pulse"},
}
# Structural head-to-heads (§7): (PULSE arm, comparator). "better" means PULSE is better.
STRUCTURAL = {
    **{f"current_pulse_vs_{c}": (CURRENT_PRIMARY, c)
       for c in ("darko_dpm", "ei_daily", "lebron", "xpm", "hca")},
    "current_pulse_vs_season_pulse_ahead": (CURRENT_PRIMARY, SEASON_PRIMARY),
    **{f"season_pulse_ahead_vs_{c}": (SEASON_PRIMARY, c) for c in ("bpm_bpm2", "pipm_classic")},
}  # fmt: skip
GAME_STRUCTURAL = {
    **{f"current_pulse_vs_{c}": (CURRENT_PRIMARY, c)
       for c in ("darko_dpm", "ei_daily", "lebron", "xpm", *BASELINES)},
    "current_pulse_vs_season_pulse_ahead": (CURRENT_PRIMARY, SEASON_PRIMARY),
    **{f"season_pulse_ahead_vs_{c}": (SEASON_PRIMARY, c) for c in ("bpm_bpm2", "pipm_classic")},
}  # fmt: skip
GAME_ABLATIONS = dict(POSSESSION_ABLATIONS)
# m11_run pairs every model against REFERENCES; widened so every §7 pair is computed.
SHARED_REFERENCES = (
    "ei_daily", "darko_dpm", "lebron", "openrapm", "xpm", "bpm_bpm2", "pipm_classic",
    SEASON_PRIMARY, CURRENT_PRIMARY, *BASELINES,
)  # fmt: skip
UNCERTAINTY_HORIZON_DAYS = 30


# --- Hashing and the freeze record ---------------------------------------------------------------


def _json(path: Path) -> Any:
    return json.loads(path.read_text())


def adr_text(name: str, decisions: str | None = None) -> str:
    """The ``name`` section of docs/DECISIONS.md with trailing whitespace normalized."""
    text = (ROOT / "docs" / "DECISIONS.md").read_text() if decisions is None else decisions
    match = re.search(rf"^## {name} .*?(?=^## ADR-|\Z)", text, re.S | re.M)
    if match is None:
        raise ValueError(f"{name} not found in docs/DECISIONS.md")
    return match.group(0).rstrip() + "\n"


def _sha_text(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def code_hashes() -> dict[str, str]:
    return {path: sha256_file(ROOT / path) for path in freeze.import_closure(ROOTS)}


def _build(processed: Path, name: str) -> dict[str, Any]:
    manifest = _json(processed / name / "manifest.json")
    return {
        "manifest_sha256": sha256_file(processed / name / "manifest.json"),
        "git_commit": manifest["git_commit"],
        "contract": manifest["contract"],
        "outputs_sha256": manifest["outputs_sha256"],
        "parameters_sha256": manifest["parameters_sha256"],
    }


def _config_hash(db: Any, model: str, path: Path) -> str:
    rows = db.execute(f"SELECT DISTINCT config_hash FROM read_parquet('{path}')").fetchall()
    if len(rows) != 1:
        raise ValueError(f"{model}: expected one config hash, found {rows}")
    return str(rows[0][0])


def config_hashes(processed: Path) -> dict[str, str]:
    """Each PULSE arm's single config hash, read from its daily parquet."""
    import duckdb

    with duckdb.connect() as db:
        return {m: _config_hash(db, m, p) for m, p in arm_paths(processed).items()}


def arm_paths(processed: Path) -> dict[str, Path]:
    paths = {m: processed / SEASON_BUILD / f"{m}.parquet" for m in SEASON_IDS.values()}
    paths |= {m: processed / CURRENT_BUILD / f"{m}.parquet" for m in CURRENT_IDS.values()}
    return paths


def verify_builds(processed: Path) -> None:
    """Every arm parquet must match its build manifest (and so the frozen outputs hashes)."""
    for model, path in arm_paths(processed).items():
        manifest = _json(path.parent / "manifest.json")
        if sha256_file(path) != manifest["outputs_sha256"][path.name]:
            raise ValueError(f"{model}: parquet differs from its build manifest")
        if manifest.get("tree_dirty"):
            raise ValueError(f"{model}: built from a dirty tree")


def comparator_paths(processed: Path) -> dict[str, tuple[Path, str]]:
    """The frozen canonical comparator exports, hash-checked: (path, the parquet's config hash,
    which M11's canonical loader requires)."""
    import duckdb

    out: dict[str, tuple[Path, str]] = {}
    for name, (root, freeze_name) in CANONICAL_COMPARATORS.items():
        native = _json(processed / root / "native.json")
        digest = sha256_file(RESEARCH / freeze_name)
        if native["freeze_sha256"] != digest:
            raise ValueError(f"{name}: exports made under a different freeze than {freeze_name}")
        path = processed / root / f"{name}.parquet"
        if sha256_file(path) != native["exports_sha256"][name]:
            raise ValueError(f"{name}: export differs from its native.json")
        with duckdb.connect() as db:
            out[name] = (path, _config_hash(db, name, path))
    return out


def input_hashes(processed: Path, cache: Path) -> dict[str, str]:
    out = {f"comparator:{n}": sha256_file(p) for n, (p, _) in comparator_paths(processed).items()}
    out["theta_fit"] = sha256_file(processed / THETA_FIT)
    out["m11_rating_cache"] = sha256_file(cache / "replay.duckdb")
    out["m11_protocol"] = sha256_file(m11_run.PROTOCOL)
    out["m11_context_freeze"] = sha256_file(m11_run.CONTEXT_FREEZE)
    out |= {f"gate:{g}": sha256_file(RESEARCH / g) for g in GATES}
    return out


def record(processed: Path, cache: Path) -> dict[str, Any]:
    sp = _json(processed / SEASON_BUILD / "parameters.json")
    cp = _json(processed / CURRENT_BUILD / "parameters.json")
    fit = _json(processed / THETA_FIT)
    gates = {g: _json(RESEARCH / g)["all_pass"] for g in GATES}
    decisions = (ROOT / "docs" / "DECISIONS.md").read_text()
    return {
        "version": VERSION,
        "issue": 361,
        "specification": "docs/research/pulse-methodology.md §7 (as amended at #475, ADR-0066, "
        "ADR-0067); ADR-0057",
        "harness_base_commit": subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
        ).strip(),
        "harness_base_commit_note": "HEAD when this record was written; the freeze commit adds "
        "this file. Not part of the freeze check",
        "text_sha256": {
            "pulse-methodology.md": sha256_file(RESEARCH / "pulse-methodology.md"),
            **{
                n: _sha_text(adr_text(n, decisions))
                for n in ("ADR-0057", "ADR-0064", "ADR-0066", "ADR-0067")
            },
        },  # fmt: skip
        "builds": {name: _build(processed, name) for name in (SEASON_BUILD, CURRENT_BUILD)},
        "season_pulse": {
            "parents": sp["parents"],
            "reml_lambdas": sp["lambdas"],
            "plain_penalties": sp["plain_penalties"],
            "fold_rule": "player fold = sha256(player id) mod 5 (bil.models.pulse.prior; hashed in "
            "code_sha256)",
        },
        "current_pulse": {
            "thetas": cp["thetas"],
            "theta_source": fit["theta_source"],
            "theta_fit_git_commit": fit["git_commit"],
            "multistart_logliks": {
                arm: [f["loglik"] for f in block["fits"]] for arm, block in fit["fits"].items()
            },
            "mle_window": fit["window"],
            "filter": cp["summary"]["filter"],
            "runtime_guard_fired": cp["summary"]["filter"] != "block",
            "projected_full_pass_seconds": cp["summary"]["projected_full_pass_seconds"],
            "measured_cohort_max": {
                "mle_window": fit["max_cohort_window"],
                "full_history": cp["summary"]["current_pulse"]["max_cohort"],
            },  # fmt: skip
            "level_rule": "mu_d = 100 * points / possessions over the 30 days before d within the "
            "season, carried into the previous season's regular-season rows early in a season; "
            "105 before any row (current.level)",
            "uncertainty_std": "sqrt(var_o + var_d) from marginal posterior variances; omits "
            "2 Cov(o_i, d_i) (ADR-0066); unseen players get sqrt(s0_O + s0_D)",
        },
        "synthetic_gate": {
            "results": gates,
            "binding": "pulse-kalman-gate-joint.json (ADR-0067, preregistered); v2 criteria 1, 2, "
            "4 and stress-world 2, 5 kept as verified",
        },
        "library_versions": {"season": sp["versions"], "current": cp["versions"]},
        "code_closure_roots": list(ROOTS),
        "code_sha256": code_hashes(),
        "inputs_sha256": input_hashes(processed, cache),
        "arms": {"season": SEASON_IDS, "current": CURRENT_IDS},
        "config_hashes": config_hashes(processed),
        "omitted_arms": {"arms": [], "reason": "none omitted"},
        "comparators": {
            "native_possession": [*ADAPTER_COMPARATORS, *CANONICAL_COMPARATORS, "hca"],
            "canonical_exports": {n: list(v) for n, v in CANONICAL_COMPARATORS.items()},
            "canonical_cold_native_view": {n: list(v) for n, v in COMPARATOR_COLD.items()},
            "canonical_game_cold": {
                n: COMPARATOR_GAME_COLD.get(n, sum(v)) for n, v in COMPARATOR_COLD.items()
            },
            "context_heads_no_native_verdict": list(CONTEXT_HEADS),
            "shared_references": list(SHARED_REFERENCES),
            "unavailable": "none known at the freeze; a comparator that fails to load stops the "
            "run",
        },
        "predictor": {
            "possession": "level + sum offense o - sum defense d per 100, from the as-of ratings "
            "of the game's date (pregame clock); no context term; unrated players get 0",
            "level": f"M11 cache head '{LEVEL_MODEL}' (LEBRON v2 classic_A, recent:30, lag 1), "
            "reused without reselection as in #332, #338 and #355",
            "hca_possession": "the level alone",
            "game": "M11 shared projected-minutes and actual-minutes views via m11_run.run with "
            "canonical exports; game value for unrated players 0 (canonical default)",
        },
        "possession_ablations": {n: list(p) for n, p in POSSESSION_ABLATIONS.items()},
        "possession_structural": {n: list(p) for n, p in STRUCTURAL.items()},
        "game_structural": {n: list(p) for n, p in GAME_STRUCTURAL.items()},
        "game_ablations": {n: list(p) for n, p in GAME_ABLATIONS.items()},
        "decision_rule": "an arm improves only if the game-clustered 95% bootstrap interval of the "
        "paired difference (2,000 resamples, seed 2023) lies entirely below 0; a mechanism is a "
        "PULSE gain only if its ablation is worse in Gold (interval entirely above 0); each "
        "mechanism is its own question, no multiplicity correction",
        "decision_metrics": {
            "ablations": "overall native-view possession MSE (Gold)",
            "external_claim": "overall projected-minutes margin MSE, shared view: paired_delta "
            "(2,000 resamples, seed 2023, game- and week-clustered) on m11_run's own per-game "
            "predictions, captured by wrapping m11_run.game_scores and checked against its "
            "margin RMSE. m11_run's RMSE and log-loss pairs (team_outcomes.paired, seed 39) are "
            "reported as secondary",
        },
        "primary_result": f"{PRIMARY_COHORT} (Gold 2023-25, previously inspected); "
        "silver_2025_26 (development-exposed) reported alongside",
        "bootstrap": {"resamples": BOOTSTRAP_RESAMPLES, "seed": BOOTSTRAP_SEED},
        "cohorts": {label: [list(s), exposure] for label, (s, exposure) in COHORTS.items()},
        "uncertainty_diagnostic": {
            "movement": f"Spearman correlation of current_pulse uncertainty_std with the absolute "
            f"total-impact change over the next {UNCERTAINTY_HORIZON_DAYS} days (same season), "
            "on the Gold and Silver scored dates; decile means",
            "residual": "possession squared error by quintile of the mean on-court "
            "uncertainty_std (unrated players: entry sd sqrt(s0_O + s0_D))",
            "role": "secondary; decides nothing",
        },
        "secondary": "margin RMSE and win log loss with game- and week-clustered intervals, Brier "
        "and calibration, year-to-year stability and next-season RAPM (#28 labels) from the M11 "
        "shared scorer; rookie, established, low-minute and traded possession segments and "
        "per-season blocks in the native view",
        "not_run": [
            "C1 split-half and absence checks for Season PULSE (no M11 split-half view)",
            "2026-27 (no cohort pin)",
            "external agreement diagnostic against published PULSE (optional, §6; not run)",
        ],
        "interpretation_choices": [
            "darko_dpm and ei_daily native possession heads include a context term, so their "
            "native-view pairs are reported without a verdict (as #355); the DARKO external claim "
            "is decided on the shared projected-minutes game view",
            "hca's possession predictor is the LEBRON level alone",
            "canonical comparators keep their own frozen unrated values: native cold bpm_bpm2 "
            "and pipm_classic -1.7/-0.3 and xpm 0; shared game value -2 for all three (#348, "
            "#355). PULSE arms use 0 (spec §3.8)",
            "openrapm is reported in the native view without a registered pair (not in §7)",
        ],
        "amendments": [
            "2026-12-10, after native scoring and before any shared (game-view) result: the shared "
            "run passed each canonical comparator's freeze digest as its config hash, which M11's "
            "loader rejects. comparator_paths now returns the parquet's own config hash. No arm, "
            "comparator, rule, metric or cohort changed; the native scoring is rerun under this "
            "record and must reproduce the first run's values",
            "2026-12-10, after the shared results, on independent review (PR #504): the earlier "
            "record decided game pairs on m11_run's margin-RMSE intervals, which use "
            "team_outcomes.paired's seed 39, contradicting §7 (margin MSE, seed 2023). The game "
            "decision is now §7's own metric computed from m11_run's unchanged per-game "
            "predictions; the seed-39 RMSE verdicts are reported beside it. The report also "
            "carries the secondary shared views, restricted to the registered pairs. No arm, "
            "comparator, prediction or cohort changed; score and shared are rerun under this "
            "record",
            "2026-12-10, mechanical rebind on merging main (as ADR-0070 for EPM): the only "
            "hashed module that changed is bil/data/pilot_sources.py (1996-2000 pins and the "
            "has_pbpstats gate, #491), plus this entry. No input, rule or result changed; score "
            "and shared are rerun under this record",
            "2026-12-11, pulse-freeze-v2 mechanical rebind for #508 pilot hardening "
            "(ADR-0074, following ADR-0070/0071): pulse-freeze-v1.json is left untouched "
            "as the historical record pinned by m11-final-freeze.json (ADR-0072); this v2 "
            "record supersedes it as the live binding. The hashed modules that changed "
            "are bil/data/pilot_v3_events.py (the pre-2020 rule pairs moved to "
            "PRE2020_RULE_TYPES, applied only for season_start < 2018; "
            "EVENT_SOURCE_VERSION v3-live-events-3) and this validator (the v2 pointer "
            "and this entry). The gated pairs occur zero times in >=2018-19 archives, so "
            "no PULSE input, rule or result changed; score and shared are rerun under "
            "this record. Coordination: PR #518 (#498) also edits "
            "bil/data/pilot_v3_events.py and appends its amendment to this v2 record "
            "(updating that hash) rather than cutting a v3",
            "2026-12-11, amendment for #498 (stacked on #512, same ADR-0074 v2): "
            "bil/data/pilot_v3_events.py now trusts the pinned box home designation "
            "when the V3 running-score vote is inconclusive (a confident vote "
            "contradicting the box flag still quarantines as v3_home_conflict; games "
            "the vote decides are unchanged, so no previously accepted game's rows "
            "can change), and this validator (this entry). No PULSE input, rule or "
            "result changed; score and shared are rerun under this record",
        ],
        "labels": {
            "outer_gold_2023_25": "previously inspected",
            "silver_2025_26": "development-exposed",
        },
    }


def check_freeze(processed: Path, cache: Path) -> str:
    """Return the freeze digest, refusing to score if it is uncommitted or anything moved."""
    committed = subprocess.check_output(
        ["git", "show", f"HEAD:{FREEZE.relative_to(ROOT)}"], cwd=ROOT
    )
    if committed != FREEZE.read_bytes():
        raise ValueError("Commit the PULSE freeze record before scoring")
    frozen = json.loads(committed)
    current_record = json.loads(json.dumps(record(processed, cache)))
    changed = [k for k in frozen if k not in IGNORED_IN_CHECK and frozen[k] != current_record[k]]
    if changed:
        raise ValueError(f"The evaluation differs from the freeze record: {changed}")
    return sha256_file(FREEZE)


def _clean_tree() -> str:
    if subprocess.check_output(["git", "status", "--porcelain", "--", "src"], cwd=ROOT):
        raise ValueError("Commit the source tree before scoring")
    return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()


# --- Export and native adapters --------------------------------------------------------------------

EXPORT_SQL = """
COPY (
    SELECT r.model_id, r.config_hash, r.clock_type, r.season, r.as_of_date, r.fit_through,
           r.player_id, r.o_impact, r.d_impact, r.total_impact
    FROM read_parquet('{source}') r
    JOIN needed n ON r.season = n.season AND r.as_of_date = n.day
    ORDER BY r.season, r.as_of_date, r.player_id
) TO '{path}' (FORMAT PARQUET)
"""

Rows = list[tuple[int, date, int, float, float]]


def export_snapshots(
    db: Any, source: Path, dates: list[tuple[int, date]], path: Path, expected_hash: str
) -> Rows:
    """Filter a build's daily file to the scored dates as M11 canonical parquet, checking that
    every date has a finite pregame snapshot under the arm's recorded config hash."""
    db.execute("CREATE OR REPLACE TEMP TABLE needed (season INTEGER, day DATE)")
    db.executemany("INSERT INTO needed VALUES (?, ?)", dates)
    db.execute(EXPORT_SQL.format(source=source, path=path))
    missing = db.execute(
        "SELECT count(*) FROM needed n WHERE NOT EXISTS (SELECT 1 FROM "
        f"read_parquet('{path}') s WHERE s.season = n.season AND s.as_of_date = n.day)"
    ).fetchone()
    if missing != (0,):
        raise ValueError(f"{source.name}: {missing} dates lack a snapshot")
    meta = db.execute(f"SELECT DISTINCT config_hash, clock_type FROM read_parquet('{path}')")
    if meta.fetchall() != [(expected_hash, "pregame")]:
        raise ValueError(f"{source.name}: unexpected config hash or clock")
    bad = db.execute(
        f"SELECT count(*) FROM read_parquet('{path}') "
        "WHERE NOT (isfinite(o_impact) AND isfinite(d_impact))"
    ).fetchone()
    if bad != (0,):
        raise ValueError(f"{source.name}: non-finite exported rating")
    rows = db.execute(
        f"SELECT season, as_of_date, player_id, o_impact, d_impact FROM read_parquet('{path}')"
    ).fetchall()
    return [(int(s), d, int(p), float(o), float(dd)) for s, d, p, o, dd in rows]


def native_adapter(
    model: str,
    digest: str,
    rows: Rows,
    levels: Mapping[tuple[int, date], float],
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


def level_adapter(rows: Rows, levels: Mapping[tuple[int, date], float]) -> DailyRatings:
    """hca's possession predictor: the level alone (every rating 0)."""
    zero = [(s, d, p, 0.0, 0.0) for s, d, p, _, _ in rows]
    return native_adapter("hca", "level-only", zero, levels)


def _read_rows(db: Any, path: Path) -> Rows:
    raw = db.execute(
        f"SELECT season, as_of_date, player_id, o_impact, d_impact FROM read_parquet('{path}')"
    ).fetchall()
    return [(int(s), d, int(p), float(o), float(dd)) for s, d, p, o, dd in raw]


# --- Scoring -------------------------------------------------------------------------------------


def _pair(y: Any, clusters: Any, preds: Mapping[str, Any], arm: str, ref: str) -> dict[str, Any]:
    result = paired_delta(y, preds[arm], preds[ref], {"game": clusters})
    result["verdict"] = (
        "no verdict (context head)"
        if ref in CONTEXT_HEADS or arm in CONTEXT_HEADS
        else verdict(result)
    )
    return result


def possession_block(y: Any, clusters: Any, preds: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "possessions": int(y.size),
        "games": int(np.unique(clusters).size),
        "mse": {name: float(np.mean((y - p) ** 2)) for name, p in preds.items()},
        "ablations": {
            name: _pair(y, clusters, preds, a, r) for name, (a, r) in POSSESSION_ABLATIONS.items()
        },
        "structural": {
            name: _pair(y, clusters, preds, a, r) for name, (a, r) in STRUCTURAL.items()
        },
    }


def spearman(x: Any, y: Any) -> float:
    rx = np.argsort(np.argsort(x)).astype(float)
    ry = np.argsort(np.argsort(y)).astype(float)
    return float(np.corrcoef(rx, ry)[0, 1])


def movement_diagnostic(db: Any, path: Path, dates: list[tuple[int, date]]) -> dict[str, Any]:
    """uncertainty_std against |total-impact change| over the next horizon (same season)."""
    db.execute("CREATE OR REPLACE TEMP TABLE needed (season INTEGER, day DATE)")
    db.executemany("INSERT INTO needed VALUES (?, ?)", dates)
    rows = db.execute(
        f"""SELECT a.season, a.uncertainty_std, abs(b.total_impact - a.total_impact)
        FROM read_parquet('{path}') a JOIN needed n ON a.season = n.season AND a.as_of_date = n.day
        JOIN read_parquet('{path}') b ON b.season = a.season AND b.player_id = a.player_id
         AND b.as_of_date = a.as_of_date + INTERVAL {UNCERTAINTY_HORIZON_DAYS} DAY"""
    ).fetchall()
    out: dict[str, Any] = {}
    for label, (seasons, _) in COHORTS.items():
        u = np.array([r[1] for r in rows if r[0] in seasons])
        m = np.array([r[2] for r in rows if r[0] in seasons])
        if u.size == 0:
            continue
        edges = np.quantile(u, np.linspace(0, 1, 11))
        bins = np.clip(np.searchsorted(edges, u, side="right") - 1, 0, 9)
        out[label] = {
            "pairs": int(u.size),
            "spearman": spearman(u, m),
            "deciles": [
                {"u_mean": float(u[bins == k].mean()), "abs_move_mean": float(m[bins == k].mean())}
                for k in range(10)
                if (bins == k).any()
            ],
        }
    return out


def uncertainty_lookup(db: Any, path: Path) -> dict[tuple[date, int], float]:
    rows = db.execute(
        f"SELECT as_of_date, player_id, uncertainty_std FROM read_parquet('{path}') "
        "WHERE season >= 2023"
    ).fetchall()
    return {(d, int(p)): float(u) for d, p, u in rows}


def residual_by_uncertainty(
    rows_: Any, selected: Any, y: Any, pred: Any, lookup: Mapping[tuple[date, int], float],
    entry: float,
) -> list[dict[str, float]]:  # fmt: skip
    days = [date.fromordinal(int(d)) for d in rows_.day[selected]]
    players = np.concatenate([rows_.offense[selected], rows_.defense[selected]], axis=1)
    mean_u = np.array([
        np.mean([lookup.get((day, int(p)), entry) for p in row])
        for day, row in zip(days, players, strict=True)
    ])  # fmt: skip
    sq = (y - pred) ** 2
    edges = np.quantile(mean_u, np.linspace(0, 1, 6))
    bins = np.clip(np.searchsorted(edges, mean_u, side="right") - 1, 0, 4)
    return [
        {"u_mean": float(mean_u[bins == k].mean()), "mse": float(sq[bins == k].mean()),
         "possessions": int((bins == k).sum())}
        for k in range(5) if (bins == k).any()
    ]  # fmt: skip


def score(data: Path, cache: Path, output: Path) -> None:
    import duckdb

    started = time.perf_counter()
    processed = data / "processed"
    commit = _clean_tree()
    digest = check_freeze(processed, cache)
    verify_builds(processed)
    verify_cache(cache, required={"outer", "development", "lebron"})
    output.mkdir(parents=True, exist_ok=False)
    dates = freeze.needed_dates(cache)
    levels = freeze.level_heads(cache)
    hashes = config_hashes(processed)
    natives: dict[str, DailyRatings] = {}
    exports: dict[str, Path] = {}
    coverage: dict[str, int] = {}
    with duckdb.connect() as db:
        for model, source in arm_paths(processed).items():
            path = output / f"{model}.parquet"
            rows = export_snapshots(db, source, dates, path, hashes[model])
            natives[model] = native_adapter(model, hashes[model], rows, levels)
            exports[model] = path
            coverage[model] = len(rows)
            print(f"exported {model}: {len(rows)} rows", flush=True)
        natives["hca"] = level_adapter(_read_rows(db, exports[CURRENT_PRIMARY]), levels)
        for name, (path, chash) in comparator_paths(processed).items():
            natives[name] = native_adapter(
                name, chash, _read_rows(db, path), levels, COMPARATOR_COLD[name]
            )
        current_file = arm_paths(processed)[CURRENT_PRIMARY]
        movement = movement_diagnostic(db, current_file, [(s, d) for s, d in dates if s >= 2023])
        lookup = uncertainty_lookup(db, current_file)
    theta = _json(processed / CURRENT_BUILD / "parameters.json")["thetas"][CURRENT_ARM]
    entry = float(np.sqrt(theta["s0_o"] + theta["s0_d"]))  # as current.write_arm for unseen
    _, captures = archived_inputs(data, data / "processed/openrapm/v3-run/baseline.npz")
    config = parse_config(ADDENDUM.read_text())
    logs, _ = darko._load_all_logs_and_games(data / "raw", config)
    index = BoxIndex.build(logs)
    results: dict[str, Any] = {}
    for label, (seasons, exposure) in COHORTS.items():
        with TemporaryDirectory(prefix="pulse-rows-") as tmp:
            rows_ = load_rows(processed, seasons, Path(tmp))
        selected = match_possessions(rows_, captures[label])
        y = rows_.y[selected]
        clusters = rows_.game[selected]
        preds: dict[str, Any] = {}
        for name, adapter in natives.items():
            pred = possession_ratings(rows_, selected, adapter)
            if pred.native is None:
                raise ValueError(f"{name}: incomplete native prediction")
            preds[name] = pred.native
        for name in ADAPTER_COMPARATORS:
            adapter = load_rating_adapter(name, data, cache / "replay.duckdb", seasons)
            native = possession_ratings(rows_, selected, adapter).native
            if native is None:
                raise ValueError(f"{name}: no native head")
            preds[name] = native
        season_arr = rows_.season[selected]

        def sub(mask: Any, y: Any = y, clusters: Any = clusters, preds: Any = preds) -> Any:
            return possession_block(y[mask], clusters[mask], {k: v[mask] for k, v in preds.items()})

        ps = m11_run._segments(
            season_arr, rows_.day[selected], rows_.offense[selected], rows_.defense[selected], index
        )
        results[label] = {
            "exposure": exposure,
            "possession": {
                "all": possession_block(y, clusters, preds),
                "by_season": {str(s): sub(season_arr == s) for s in seasons},
                "segments": {k: sub(ps[k]) for k in SEGMENTS if ps[k].any()},
            },
            "uncertainty_residual": residual_by_uncertainty(
                rows_, selected, y, preds[CURRENT_PRIMARY], lookup, entry
            ),
        }
        print(f"scored {label}", flush=True)
    write(
        output / "native.json",
        {
            "freeze_sha256": digest,
            "git_commit": commit,
            "coverage_rows": coverage,
            "results": results,
            "uncertainty_movement": movement,
            "exports_sha256": {name: sha256_file(p) for name, p in exports.items()},
            "runtime_seconds": time.perf_counter() - started,
            "peak_memory_mib": _peak_memory_mib(),
        },
    )


def write(path: Path, obj: Any) -> None:
    path.write_text(json.dumps(obj, indent=1, sort_keys=True, default=str) + "\n")


def with_cold(ratings: DailyRatings, model: str) -> DailyRatings:
    """A canonical comparator's frozen native cold split and game replacement value."""
    if model not in COMPARATOR_COLD:
        return ratings
    cold, game = COMPARATOR_COLD[model], COMPARATOR_GAME_COLD.get(model)
    days = {
        key: dataclasses.replace(s, cold=cold, game_cold=game) for key, s in ratings.days.items()
    }
    return dataclasses.replace(ratings, days=days)


@contextmanager
def widened_references() -> Iterator[None]:
    """Widen m11_run's paired references to every structural comparator and give the canonical
    comparators their own frozen cold priors (as M11 v1). PULSE arms keep the default 0."""
    loader = getattr(m11_inputs, "canonical_parquet")  # noqa: B009
    original = m11_run.REFERENCES

    def wrapped(model: str, config_hash: str, path: Path) -> DailyRatings:
        ratings = loader(model, config_hash, path)
        return with_cold(ratings, model)

    setattr(m11_inputs, "canonical_parquet", wrapped)  # noqa: B010
    setattr(m11_run, "REFERENCES", SHARED_REFERENCES)  # noqa: B010
    try:
        yield
    finally:
        setattr(m11_inputs, "canonical_parquet", loader)  # noqa: B010
        setattr(m11_run, "REFERENCES", original)  # noqa: B010


def shared(data: Path, cache: Path, baseline: Path, output: Path, exports: Path) -> None:
    """The M11 shared scorer on the exports (run after `score`)."""
    _clean_tree()
    processed = data / "processed"
    digest = check_freeze(processed, cache)
    native = _json(exports / "native.json")
    if native["freeze_sha256"] != digest:
        raise ValueError("The exports were made under a different freeze")
    for name, expected in native["exports_sha256"].items():
        if sha256_file(exports / f"{name}.parquet") != expected:
            raise ValueError(f"{name} export differs from native.json")
    hashes = config_hashes(processed)
    canonical = {m: (exports / f"{m}.parquet", hashes[m]) for m in PULSE_MODELS}
    canonical.update(comparator_paths(processed))
    calls: list[tuple[Any, dict[str, tuple[Any, Any]]]] = []
    with widened_references(), captured_games(calls):
        m11_run.run(data, cache, baseline, output, canonical=canonical)
    write(output / "game_mse.json", game_mse(calls, _json(output / "benchmark.json")))


@contextmanager
def captured_games(calls: list[tuple[Any, dict[str, tuple[Any, Any]]]]) -> Iterator[None]:
    """Record every (games, predictions) pair m11_run scores, without changing its output."""
    original = getattr(m11_run, "game_scores")  # noqa: B009

    def wrapped(games: Any, predictions: Any, references: Any) -> dict[str, Any]:
        calls.append((list(games), dict(predictions)))
        result: dict[str, Any] = original(games, predictions, references)
        return result

    setattr(m11_run, "game_scores", wrapped)  # noqa: B010
    try:
        yield
    finally:
        setattr(m11_run, "game_scores", original)  # noqa: B010


def game_mse_block(games: Any, preds: Mapping[str, tuple[Any, Any]]) -> dict[str, Any]:
    """§7's decision metric on the shared game view: paired margin MSE, game- and week-clustered
    bootstrap (2,000 resamples, seed 2023), from m11_run's own per-game predictions."""
    margin = np.asarray([g.margin for g in games], dtype=np.float64)
    weeks = week_clusters(np.asarray([g.day.toordinal() for g in games], dtype=np.int64))
    clusters = {"game": np.arange(len(games), dtype=np.int64), "week": weeks}
    pairs = {**GAME_STRUCTURAL, **{f"ablation:{k}": v for k, v in GAME_ABLATIONS.items()}}
    paired: dict[str, Any] = {}
    for name, (arm, ref) in pairs.items():
        result = paired_delta(margin, preds[arm][0], preds[ref][0], clusters)
        result["verdict"] = verdict(result)
        result["verdict_week"] = verdict({"ci95_game": result["ci95_week"]})
        paired[name] = result
    return {
        "games": len(games),
        "margin_mse": {n: float(np.mean((m - margin) ** 2)) for n, (m, _) in preds.items()},
        "paired": paired,
    }


def game_mse(
    calls: list[tuple[Any, dict[str, tuple[Any, Any]]]], benchmark: Mapping[str, Any]
) -> dict[str, Any]:
    """Map the regular-season calls to (cohort, slot) and check them against benchmark.json."""
    out: dict[str, Any] = {}
    for label, (seasons, _) in COHORTS.items():
        mine = [
            (g, p) for g, p in calls
            if {x.season for x in g} == set(seasons) and not any(x.playoff for x in g)
        ]  # fmt: skip
        if len(mine) != len(m11_run.SLOTS):
            raise ValueError(f"{label}: expected {len(m11_run.SLOTS)} game calls, got {len(mine)}")
        out[label] = {}
        for slot, (games, preds) in zip(m11_run.SLOTS, mine, strict=True):
            arms = benchmark["cohorts"][label]["games"][slot]["arms"]
            block = game_mse_block(games, preds)
            for name, mse in block["margin_mse"].items():
                if not np.isclose(np.sqrt(mse), arms[name]["margin_rmse"], rtol=0, atol=1e-9):
                    raise ValueError(f"{label}/{slot}/{name}: captured games differ from M11")
            out[label][slot] = block
    return out


# --- Report ------------------------------------------------------------------------------------


def _game_pair(
    mse: Mapping[str, Any], paired: Mapping[str, Any], key: str, arm: str, ref: str
) -> dict[str, Any]:
    """The decision (margin MSE, seed 2023) with m11_run's RMSE and log-loss pair (seed 39)."""
    block = mse[key]
    rmse = paired[f"{arm}_minus_{ref}"]
    return {
        "mse_delta": block["delta"],
        "mse_ci95_game": block["ci95_game"],
        "mse_ci95_week": block["ci95_week"],
        "verdict": block["verdict"],
        "verdict_week": block["verdict_week"],
        "m11_rmse_seed39": {k: rmse[k] for k in ("rmse_delta", "rmse_ci95_game", "rmse_ci95_week",
                                                 "log_loss_delta", "log_loss_ci95_game")},
        "m11_rmse_verdict_seed39": verdict({"ci95_game": rmse["rmse_ci95_game"]}),
    }  # fmt: skip


def _pairs(block: Mapping[str, Any]) -> dict[str, Any]:
    keep = ("delta", "ci95_game", "verdict")
    return {k: {f: v[f] for f in keep if f in v} for k, v in block.items()}


def summarize(
    native: Mapping[str, Any], benchmark: Mapping[str, Any], mse: Mapping[str, Any]
) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for label in COHORTS:
        nat = native["results"][label]["possession"]["all"]
        proj = benchmark["cohorts"][label]["games"]["projected"]
        pm = mse[label]["projected"]
        out[label] = {
            "possession_mse": nat["mse"],
            "possession_ablations": _pairs(nat["ablations"]),
            "possession_structural": _pairs(nat["structural"]),
            "game_projected_margin_mse": pm["margin_mse"],
            "game_projected_rmse": {k: v["margin_rmse"] for k, v in proj["arms"].items()},
            "game_projected_log_loss": {k: v["log_loss"] for k, v in proj["arms"].items()},
            "game_projected_brier": {k: v["brier"] for k, v in proj["arms"].items()},
            "game_projected_calibration": {
                k: {"slope": v["calibration"]["slope"], "intercept": v["calibration"]["intercept"]}
                for k, v in proj["arms"].items()
            },
            "game_structural": {
                n: _game_pair(pm["paired"], proj["paired"], n, a, r)
                for n, (a, r) in GAME_STRUCTURAL.items()
            },
            "game_ablations": {
                n: _game_pair(pm["paired"], proj["paired"], f"ablation:{n}", a, r)
                for n, (a, r) in GAME_ABLATIONS.items()
            },
        }
    return out


REGISTERED_KEYS = frozenset(
    f"{a}_minus_{r}" for a, r in (*GAME_STRUCTURAL.values(), *GAME_ABLATIONS.values())
)


def _registered(obj: Any) -> Any:
    """Drop m11_run's unregistered all-versus-reference pairs and possession decompositions."""
    if isinstance(obj, dict):
        return {
            k: {n: _registered(x) for n, x in v.items() if n in REGISTERED_KEYS}
            if k == "paired" and isinstance(v, dict) else _registered(v)
            for k, v in obj.items() if k != "decomposition"
        }  # fmt: skip
    return obj


def shared_views(benchmark: Mapping[str, Any]) -> dict[str, Any]:
    """The secondary shared views for the committed JSON: possession views and slices, every
    game slot and playoffs, role-only and coverage, restricted to the registered pairs."""
    keep = ("exposure", "games", "possessions", "native", "coverage",
            "role_only_context_matched", "native_minus_shared_mse",
            "native_context_only_minus_shared", "m9_parity_absolute_error",
            "rating_checkpoints")  # fmt: skip
    return {
        label: _registered({k: cohort[k] for k in keep if k in cohort})
        for label, cohort in benchmark["cohorts"].items()
    }


def report(native_path: Path, benchmark_path: Path, output: Path) -> dict[str, Any]:
    native = _json(native_path)
    benchmark = _json(benchmark_path)
    mse = _json(benchmark_path.parent / "game_mse.json")
    manifest = _json(benchmark_path.parent / "manifest.json")
    shared_hashes = manifest["canonical_artifact_hashes"]
    for name, digest in native["exports_sha256"].items():
        if shared_hashes.get(name) != digest:
            raise ValueError(f"{name}: the shared run scored a different export")
    result = {
        "version": VERSION,
        "freeze_sha256": native["freeze_sha256"],
        "git_commit": native["git_commit"],
        "shared_git_commit": manifest["commit"],
        "summary": summarize(native, benchmark, mse),
        "native": native,
        "shared_game_mse": mse,
        "shared": shared_views(benchmark),
        "shared_player_diagnostics": benchmark.get("player_diagnostics"),
    }
    write(output, result)
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("freeze")
    f.add_argument("data", type=Path)
    f.add_argument("cache", type=Path)
    s = sub.add_parser("score")
    s.add_argument("data", type=Path)
    s.add_argument("cache", type=Path)
    s.add_argument("output", type=Path)
    h = sub.add_parser("shared")
    h.add_argument("data", type=Path)
    h.add_argument("cache", type=Path)
    h.add_argument("baseline", type=Path)
    h.add_argument("output", type=Path)
    h.add_argument("--exports", type=Path, required=True)
    r = sub.add_parser("report")
    r.add_argument("native", type=Path)
    r.add_argument("benchmark", type=Path)
    r.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.cmd == "freeze":
        write(FREEZE, record(args.data / "processed", args.cache))
    elif args.cmd == "score":
        score(args.data, args.cache, args.output)
    elif args.cmd == "shared":
        shared(args.data, args.cache, args.baseline, args.output, args.exports)
    else:
        report(args.native, args.benchmark, args.output)


if __name__ == "__main__":
    main()
