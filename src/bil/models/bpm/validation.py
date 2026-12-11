"""Chronological BPM 2.0 validation on the M11 harness (#338, spec §7).

`freeze` writes the freeze record before any 2023+ outcome is scored. `score` refuses to run
unless that record is committed and still matches the code and inputs. It then:

1. exports each arm's as-of ratings as M11 canonical daily snapshots (one per scored date): the
   as-of rows at the latest cutoff on or before the date, using games strictly before that
   cutoff. Carry rows (zero-minute players with a prior-season rating, spec §3.8) are already
   rows of the as-of files, so no separate carry table exists;
2. scores the preregistered possession predictor, level + sum offense OBPM - sum defense DBPM.
   The level is LEBRON v2 `classic`'s lag-1 `recent:30` head from the M11 cache, with no
   BPM-specific parameter. The structural comparator `pipm_classic` is exported from the frozen
   PIPM build with PIPM's own snapshot rule and scored the same way;
3. runs the M11 shared scorer (`bil.evaluation.m11_run.run`) on the same snapshots (`shared`),
   for the shared-context possession views, games, playoffs, segments and stability.

`dry` scores one development season (2021-22) with no DARKO scope and no verdicts used, only to
show the pipeline executes. It never loads a 2023+ outcome.
"""

from __future__ import annotations

import argparse
import ast
import json
import subprocess
import time
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import numpy as np

from bil.data.pilot_sources import sha256_file
from bil.evaluation.m11 import possession_ratings
from bil.evaluation.m11_inputs import (
    COHORTS,
    RESEARCH,
    archived_inputs,
    load_rating_adapter,
    load_rows,
    match_possessions,
    verify_cache,
)
from bil.evaluation.m11_ratings import DailyRatings, from_records
from bil.models.bpm import rating, spec
from bil.models.pipm import validation as pipm_validation
from bil.models.rapm.baseline import BOOTSTRAP_RESAMPLES, BOOTSTRAP_SEED, _peak_memory_mib
from bil.models.rapm.multiseason import paired_delta, verdict

VERSION = "bpm-freeze-v3"
ROOT = RESEARCH.parents[1]
FREEZE = RESEARCH / "bpm-freeze-v3.json"
PRIMARY = ("bpm2",)
ARMS = tuple(arm.name for arm in spec.ARMS)
EARLY_DAYS = 14
# The same M11 lag-1 LEBRON head PIPM used, so the head-to-head differs only in player ratings.
LEVEL_MODEL = pipm_validation.LEVEL_MODEL
# S8's replacement split: -1.7 offense and -0.3 defense (spec §3.8, §7).
COLD = (-1.7, -0.3)
STRUCTURAL = "pipm_classic"
# Native-view comparators. DARKO and EI native heads include a fitted context term, so their
# native MSE is reported without a verdict; their verdicts come from the shared M11 views.
COMPARATORS = ("lebron", "lebron_native", "darko_dpm", "ei_daily")
PRIMARY_COHORT = "outer_gold_2023_25"
DRY_SEASON = 2021


def model_id(arm: str) -> str:
    return f"bpm_{arm}"


# Spec §7 ablations, each (arm, reference); a negative delta means the arm predicts better.
# Every ablation is against bpm2, plus the structural pair bpm2 against pipm-classic.
ABLATIONS = {
    "team_off": (model_id("t_off"), model_id("bpm2")),
    "team_raw": (model_id("t_raw"), model_id("bpm2")),
    "lead_off": (model_id("lead_off"), model_id("bpm2")),
    "team_pad": (model_id("t_pad"), model_id("bpm2")),
    "position_role_fixed_3": (model_id("pos3"), model_id("bpm2")),
    "pts_season": (model_id("pts_season"), model_id("bpm2")),
    "pts_off": (model_id("pts_off"), model_id("bpm2")),
    "carry_none": (model_id("carry_none"), model_id("bpm2")),
    "structural_vs_pipm_classic": (model_id("bpm2"), STRUCTURAL),
}
# Secondary head-to-heads against M11's leak-safe lag-1 LEBRON head (primary) and its same-day
# release-parity head (diagnostic), as #332 did. Not spec §7 ablations.
HEAD_TO_HEAD = {
    "bpm2_vs_lebron": (model_id("bpm2"), "lebron"),
    "bpm2_vs_lebron_same_day": (model_id("bpm2"), "lebron_native"),
}
STABILITY_ARMS = ("bpm2", "t_off")
STABILITY_MP = 500
# The frozen code is the transitive closure of every `bil.*` module these two roots import.
ROOTS = ("bil.models.bpm.validation", "bil.evaluation.m11_run")


def _year(season: int) -> str:
    return f"{season}-{(season + 1) % 100:02d}"


def _module_file(name: str) -> Path | None:
    base = ROOT / "src" / Path(*name.split("."))
    for candidate in (base.with_suffix(".py"), base / "__init__.py"):
        if candidate.is_file():
            return candidate
    return None


def _imports(path: Path) -> set[str]:
    """Every `bil.*` module named by an import statement anywhere in the file."""
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            found.update(a.name for a in node.names if a.name.split(".")[0] == "bil")
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            if node.module.split(".")[0] == "bil":
                found.add(node.module)
                found.update(f"{node.module}.{a.name}" for a in node.names)
    return found


def import_closure(roots: tuple[str, ...] | None = None) -> list[str]:
    """Sorted repo-relative paths of every module reachable from `roots`, with parent packages."""
    seen: set[str] = set()
    todo = list(roots or ROOTS)
    while todo:
        name = todo.pop()
        file = _module_file(name)
        if file is None or name in seen:
            continue  # an attribute imported from a module, not a module
        seen.add(name)
        todo.extend(_imports(file))
        if "." in name:
            todo.append(name.rsplit(".", 1)[0])  # the parent package's __init__
    files = [_module_file(n) for n in seen]
    return sorted(str(f.relative_to(ROOT)) for f in files if f is not None)


def code_hashes() -> dict[str, str]:
    return {path: sha256_file(ROOT / path) for path in import_closure()}


def _manifest(build: Path) -> Any:
    return json.loads((build / "manifest.json").read_text())


def _verify_outputs(build: Path) -> int:
    """Check every build output against the build manifest's digests."""
    outputs = _manifest(build)["outputs"]
    for name, digest in outputs.items():
        if sha256_file(build / name) != digest:
            raise ValueError(f"{name} differs from the BPM build manifest")
    return len(outputs)


def input_hashes(build: Path, pipm_build: Path, cache: Path) -> dict[str, str]:
    return {
        "bpm_rating_manifest": sha256_file(build / "manifest.json"),
        "bpm_rating_outputs_verified": str(_verify_outputs(build)),
        "bpm_methodology": sha256_file(RESEARCH / "bpm-methodology.md"),
        "bpm_rating_summary": sha256_file(RESEARCH / "bpm-rating-v4.json"),
        "pipm_rating_manifest": sha256_file(pipm_build / "manifest.json"),
        "pipm_rating_outputs_verified": str(pipm_validation._verify_outputs(pipm_build)),
        "pipm_freeze": sha256_file(RESEARCH / "pipm-freeze-v1.json"),
        "m11_rating_cache": sha256_file(cache / "rating-cache.json"),
        "m11_replay": sha256_file(cache / "replay.duckdb"),
        "m11_context_freeze": sha256_file(RESEARCH / "m11-context-freeze.json"),
        "m11_protocol": sha256_file(RESEARCH / "m11-benchmark-protocol.md"),
        "lebron_freeze": sha256_file(RESEARCH / "lebron-freeze-v2.json"),
        "expected_impact_outer_addendum": sha256_file(
            RESEARCH / "expected-impact-outer-addendum.md"
        ),
    }


def record(build: Path, pipm_build: Path, cache: Path) -> dict[str, Any]:
    manifest = _manifest(build)
    if manifest["contract"] != rating.CONTRACT:
        raise ValueError("The BPM build was made by a different rating contract")
    current = code_hashes()
    for name, digest in manifest["code_sha256"].items():
        if current[f"src/bil/models/bpm/{name}"] != digest:
            raise ValueError("The BPM build was made by different rating code than the tree")
    return {
        "version": VERSION,
        "issue": 414,
        "supersedes": "bpm-freeze-v2 (#414, bpm-rating-v4), historical since the #505 "
        "mechanical rebind; bpm-freeze-v1 (#338, merged at ac28c26), historical since "
        "bpm-rating-v4",
        "rescore_disclosure": "v1 scored 2023-26 outcomes for every arm under bpm-rating-v3. "
        "The v4 changes (two-sided L-bar, post-season cutoff, #414) were bug fixes from "
        "structural review of the formula and the cutoffs, not from outcomes. After v1, the "
        "#403 bias decomposition and the #339 published-BPM agreement audit were also seen; "
        "neither changed a rating constant, arm or B. Every outcome scored under v2 has been "
        "seen under v1, so v2 results are confirmatory only for the fixes' direction, not "
        "fresh evidence",
        "mechanical_rebind": "v3 (2026-12-10, #505/#491): mechanical rebind of bpm-freeze-v2 "
        "after the pilot_sources 1996-2000 pin additions (the same change rebound as "
        "epm-freeze-v3 under ADR-0070; ADR-0071). Only src/bil/data/pilot_sources.py and "
        "this module's pointer/text changed among hashed modules; no BPM rating code, "
        "configuration, inputs, arms or results changed, so no rescore is required and "
        "every v2 result stands. bpm-freeze-v2 remains the historical record verified at "
        "eef948c. BPM's freeze digest is the freeze file's SHA-256, so any future "
        "score/export run binds the v3 digest and must re-export under v3; the exported "
        "ratings are unchanged",
        "specification": "docs/research/bpm-methodology.md §7 (carry amended in §3.8 on "
        "2026-12-06)",
        "spec_amendment": "§3.8 carry targets apply S8's small-sample rule to the prior season. "
        "Amended before the v1 freeze, after #337's v1 build output (rating values and sanity "
        "summaries) had been seen. No outcome (possession, margin, win) had been scored before "
        "the v1 freeze, in any season; v1 later scored 2023-26 outcomes under bpm-rating-v3 "
        "(see rescore_disclosure), which the v2/v3 wording in bpm-freeze-v2 repeated "
        "incorrectly and v3 corrects",
        "rating_contract": rating.CONTRACT,
        "rating_build_git_commit": manifest["git_commit"],
        "rating_build_commit_note": "da8242d exists only on the claude/issue-414-bpm-rating-v4 "
        "branch; its squash merge on main is 3b7e900 (#423)",
        "rating_build_squash_commit": "3b7e900",
        "code_closure_roots": list(ROOTS),
        "rating_build_directory": "data/processed/bpm-rating-v4",
        "rating_build_manifest_sha256": sha256_file(build / "manifest.json"),
        "pts_fit_b": manifest["b_fit"],
        "pts_fit_seasons": manifest["b_fit_seasons"],
        "code_sha256": current,
        "inputs_sha256": input_hashes(build, pipm_build, cache),
        "rating_arm_definitions": manifest["arms"],
        "arms": list(ARMS),
        "arm_model_ids": {arm: model_id(arm) for arm in ARMS},
        "primary": list(PRIMARY),
        "selected_parameters": "none: bpm2 uses S8's documented constants, pts-fit B from "
        "2003-04 to 2015-16 team logs, and no fitted or tuned value; every ablation is fixed "
        "by spec §7",
        "predictor": {
            "possession": "level + sum offense OBPM - sum defense DBPM, per 100 possessions",
            "level": f"M11 cache head '{LEVEL_MODEL}' (LEBRON v2 classic_A, recent:30 "
            "level, fit the day before the date as in M11; ADR-0053), reused without reselection",
            "context": "none in the native view; the M11 shared-context views come from "
            "bil.evaluation.m11_run.run",
            "ratings": "as-of OBPM and DBPM at the latest cutoff on or before the date (games "
            "strictly before that cutoff). Carry rows are rows of the as-of files. A scored "
            "date with no cutoff on or before it raises; a player without a row gets the "
            "replacement split",
            "cold_prior": list(COLD),
        },
        "structural_comparator": {
            "model_id": STRUCTURAL,
            "source": "frozen pipm-classic build, snapshots by bil.models.pipm.validation."
            "snapshots (as-of rows at the latest cutoff on or before the date, then its "
            "prior-season carry), scored with the same level and cold prior",
        },
        "harness": "bil.evaluation (M11, #347) at the code hashes above",
        "harness_commit_note": "the commit that contains this record and those code hashes; "
        "`score` writes it as git_commit in native.json",
        "cohorts": {label: [list(s), exposure] for label, (s, exposure) in COHORTS.items()},
        "calibration_seasons": [2021, 2022],
        "early_days": EARLY_DAYS,
        "scope": "DARKO's exact scored possessions and games (match_possessions and match_games "
        "against the archived outer captures)",
        "comparators": {
            "native": [*COMPARATORS, STRUCTURAL],
            "native_verdicts": "verdicts are issued for the 8 ablations and for the pipm_classic, "
            "lebron and lebron_native pairs; darko_dpm and ei_daily native heads include "
            "context, so their native MSE has no verdict",
            "shared": "m11_run REFERENCES (ei_daily, darko_dpm, team_daily, hca) in the "
            "context_matched (primary) and context_free possession views, plus the #403 "
            "secondary context_calibrated view and bias/variance decomposition (ADR-0058), "
            "and the game views, with the "
            "matched #39 daily margin heads fit on 2021-23 development games, minutes and "
            "pace held fixed",
            "unavailable": "none known at the freeze. lebron-2026 is not in the M11 cache and "
            "is not scored. If a comparator fails to load at scoring, the run stops and the "
            "failure is recorded in the report",
        },
        "ablations": {name: list(pair) for name, pair in ABLATIONS.items()},
        "head_to_head": {name: list(pair) for name, pair in HEAD_TO_HEAD.items()},
        "decision_rule": "improves only if the game-clustered 95% bootstrap interval of the "
        "paired possession-MSE difference lies entirely below 0",
        "primary_result": f"native view, {PRIMARY_COHORT}, all regular-season possessions; "
        "days_0_14 is the preregistered early-season result. after_day_14, by_season, "
        "silver_2025_26 and every shared M11 view are secondary",
        "bootstrap": {"resamples": BOOTSTRAP_RESAMPLES, "seed": BOOTSTRAP_SEED},
        "metrics": {
            "primary": "regular-season possession MSE against unadjusted actual points, overall "
            "and for days 0-14 and after day 14, paired differences with game-clustered 95% "
            "bootstrap intervals",
            "secondary": "team-game margin RMSE and win log loss with game- and week-clustered "
            "intervals, calibration, year-to-year stability of descriptive BPM and next-season "
            "independent RAPM prediction (#28 labels), from the M11 shared scorer",
            "clock_stability": "Pearson r of total BPM between seasons N and N+1, players with "
            "at least 500 MP in both, descriptive clock vs the final as-of cutoff; arms bpm2 "
            "and t_off",
            "drift": "minute-weighted league mean of raw BPM by season, reported from the "
            "build summary (bpm-rating-v4.json), not rescored",
        },
        "stability_arms": list(STABILITY_ARMS),
        "known_deviations": [
            "shared game views load canonical exports, whose cold prior is 0 rather than the "
            "replacement split; the native possession view uses (-1.7, -0.3)",
            "under carry_none, zero-minute prior-season players get Est -4.75 (O -4.0375, D "
            "-0.7125) while players with no row get the replacement split (-2.0 total, spec "
            "3.8 and 7); early-season carry_none results must be read with that in mind",
            "t_off as-of values mix scales for low-minute players (bpm-rating.md item 12)",
        ],
        "interpretation_choices": [
            "ablation names: team_off=T-off, team_raw=T-raw, lead_off, team_pad=T-pad, "
            "position_role_fixed_3=pos3, pts_season, pts_off, carry_none; all against bpm2",
            "head-to-heads against lebron and lebron_native are secondary additions to spec "
            "section 7, with the same decision rule",
            "the opening day is the first as-of cutoff of the season in the BPM build; `score` "
            "asserts it equals the PIPM build's opening_days for 2021-2025",
            "stability uses the as-of clock's final cutoff against the descriptive clock",
        ],
        "labels": {
            "outer_gold_2023_25": "previously inspected",
            "silver_2025_26": "development-exposed",
            "development_2021_23": "S8's coefficients were fit on 1996-97 to 2015-16 RAPM and "
            "pts-fit B on 2003-04 to 2015-16 team logs, overlapping the pre-2023 development "
            "folds; zero overlap with 2023-26",
        },
    }


def check_freeze(build: Path, pipm_build: Path, cache: Path) -> str:
    """Return the freeze digest, refusing to score if it is uncommitted or anything moved."""
    committed = subprocess.check_output(
        ["git", "show", f"HEAD:{FREEZE.relative_to(ROOT)}"], cwd=ROOT
    )
    if committed != FREEZE.read_bytes():
        raise ValueError("Commit the BPM freeze record before scoring")
    frozen = json.loads(committed)
    current = record(build, pipm_build, cache)
    changed = [key for key in frozen if frozen[key] != json.loads(json.dumps(current[key]))]
    if changed:
        raise ValueError(f"The evaluation differs from the freeze record: {changed}")
    return sha256_file(FREEZE)


SNAPSHOT_SQL = """
WITH asrows AS (
    SELECT season, cutoff, player, {arm}_obpm AS o, {arm}_dbpm AS d
    FROM read_parquet({files}) WHERE {arm}_obpm IS NOT NULL AND {arm}_dbpm IS NOT NULL
),
cuts AS (SELECT DISTINCT season, cutoff FROM asrows),
src AS (
    SELECT n.season, n.day, max(c.cutoff) AS cutoff
    FROM needed n LEFT JOIN cuts c ON c.season = n.season AND c.cutoff <= n.day
    GROUP BY ALL
)
SELECT s.season, s.day, s.cutoff, a.player, a.o, a.d
FROM src s JOIN asrows a ON a.season = s.season AND a.cutoff = s.cutoff
ORDER BY s.season, s.day, a.player
"""


def snapshots(
    db: Any, build: Path, arm: str, dates: list[tuple[int, date]], digest: str, path: Path
) -> list[tuple[int, date, int, float, float]]:
    """One pregame snapshot per date: the as-of rows at the latest cutoff <= date.

    Writes M11's canonical interchange parquet (`bil.evaluation.m11_ratings`) to `path` and
    returns the rows for the native view."""
    db.execute("CREATE OR REPLACE TEMP TABLE needed (season INTEGER, day DATE)")
    db.executemany("INSERT INTO needed VALUES (?, ?)", dates)
    seasons = sorted({s for s, _ in dates})
    files = [str(build / f"{_year(s)}.asof.parquet") for s in seasons]
    db.execute("CREATE OR REPLACE TEMP TABLE snap AS " + SNAPSHOT_SQL.format(arm=arm, files=files))
    bad = db.execute("SELECT count(*) FROM snap WHERE NOT (isfinite(o) AND isfinite(d))").fetchone()
    if bad != (0,):
        raise ValueError(f"{arm}: non-finite exported rating")
    missing = db.execute(
        "SELECT count(*) FROM needed n WHERE NOT EXISTS "
        "(SELECT 1 FROM snap s WHERE s.season = n.season AND s.day = n.day)"
    ).fetchone()
    if missing != (0,):
        raise ValueError(f"{arm}: {missing[0] if missing else '?'} dates have no snapshot")
    db.execute(
        f"""COPY (
            SELECT ? AS model_id, ? AS config_hash, 'pregame' AS clock_type, season,
                   day AS as_of_date, CAST(cutoff - INTERVAL 1 DAY AS DATE) AS fit_through,
                   player AS player_id, o AS o_impact, d AS d_impact, o + d AS total_impact
            FROM snap ORDER BY season, day, player
        ) TO '{path}' (FORMAT PARQUET)""",
        [model_id(arm), digest],
    )
    rows = db.execute("SELECT season, day, player, o, d FROM snap").fetchall()
    return [(int(s), day, int(p), float(o), float(d)) for s, day, p, o, d in rows]


def native_adapter(
    model: str,
    digest: str,
    rows: list[tuple[int, date, int, float, float]],
    levels: dict[tuple[int, date], float],
) -> DailyRatings:
    days = {(s, d) for s, d, *_ in rows}
    missing = sorted(days - levels.keys())
    scored = {key for key in days if key in levels}
    if missing and any(s >= 2023 for s, _ in missing):
        raise ValueError(f"No LEBRON level for {missing[:3]}")
    heads = {key: (levels[key], None, *COLD) for key in scored}
    records = [(s, d, p, o, dd, None) for s, d, p, o, dd in rows if (s, d) in scored]
    return from_records(model, digest, records, heads)


def _pair(y: Any, clusters: Any, preds: dict[str, Any], arm: str, ref: str) -> dict[str, Any]:
    result = paired_delta(y, preds[arm], preds[ref], {"game": clusters})
    result["verdict"] = verdict(result)
    return result


def _score(y: Any, clusters: Any, preds: dict[str, Any]) -> dict[str, Any]:
    return {
        "possessions": int(y.size),
        "games": int(np.unique(clusters).size),
        "mse": {name: float(np.mean((y - p) ** 2)) for name, p in preds.items()},
        "ablations": {
            name: _pair(y, clusters, preds, a, r)
            for name, (a, r) in ABLATIONS.items()
            if a in preds and r in preds
        },
        "head_to_head": {
            name: _pair(y, clusters, preds, a, r)
            for name, (a, r) in HEAD_TO_HEAD.items()
            if a in preds and r in preds
        },
    }


STABILITY_SQL = """
WITH final AS (
    SELECT season, max(cutoff) AS cutoff FROM read_parquet({asof}) GROUP BY season
),
r AS (
    SELECT 'season' AS clock, season, player, mp, {arm}_bpm AS v FROM read_parquet({season})
    UNION ALL
    SELECT 'asof', a.season, a.player, a.mp, a.{arm}_bpm
    FROM read_parquet({asof}) a JOIN final f USING (season, cutoff)
)
SELECT a.clock, b.season, corr(a.v, b.v) AS r, count(*) AS n
FROM r a JOIN r b ON a.clock = b.clock AND a.player = b.player AND b.season = a.season + 1
WHERE a.mp >= {mp} AND b.mp >= {mp} AND a.v IS NOT NULL AND b.v IS NOT NULL
GROUP BY ALL ORDER BY ALL
"""


def _outputs(build: Path, suffix: str) -> list[str]:
    return [str(build / n) for n in sorted(_manifest(build)["outputs"]) if n.endswith(suffix)]


def stability(db: Any, build: Path, seasons: tuple[int, ...] | None = None) -> dict[str, Any]:
    """Year-to-year stability of total BPM on both clocks (spec §7, secondary)."""
    asof, season = _outputs(build, ".asof.parquet"), _outputs(build, ".season.parquet")
    out: dict[str, Any] = {}
    for arm in STABILITY_ARMS:
        rows = db.execute(
            STABILITY_SQL.format(arm=arm, asof=asof, season=season, mp=STABILITY_MP)
        ).fetchall()
        out[arm] = {
            clock: {
                str(s): {"r": float(r), "n": int(n)}
                for c, s, r, n in rows
                if c == clock and (seasons is None or s in seasons)
            }
            for clock in ("season", "asof")
        }
    return out


def opening_days(db: Any, build: Path) -> dict[int, date]:
    """First as-of cutoff of each season: the first game date (its rows are carry only)."""
    files = _outputs(build, ".asof.parquet")
    rows = db.execute(
        f"SELECT season, min(cutoff) FROM read_parquet({files}) GROUP BY season"
    ).fetchall()
    return {int(s): d for s, d in rows}


def check_opening_days(opening: dict[int, date], pipm_build: Path) -> None:
    """The BPM build's first cutoff per season must equal PIPM's opening day, 2021-2025."""
    expected = _manifest(pipm_build)["opening_days"]
    for season in pipm_validation.SEASONS:
        if opening[season] != date.fromisoformat(expected[str(season)]):
            raise ValueError(f"{season}: BPM opening day differs from the PIPM build's")


def _clean_tree() -> str:
    if subprocess.check_output(["git", "status", "--porcelain", "--", "src"], cwd=ROOT):
        raise ValueError("Commit the source tree before scoring")
    return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()


def export_all(
    db: Any,
    build: Path,
    pipm_build: Path,
    dates: list[tuple[int, date]],
    levels: dict[tuple[int, date], float],
    digest: str,
    output: Path,
) -> tuple[dict[str, DailyRatings], dict[str, tuple[Path, str]], dict[str, dict[str, int]]]:
    """Export every arm and pipm-classic as canonical snapshots, with native adapters."""
    exports: dict[str, tuple[Path, str]] = {}
    natives: dict[str, DailyRatings] = {}
    coverage: dict[str, dict[str, int]] = {}
    for arm in ARMS:
        path = output / f"{model_id(arm)}.parquet"
        rows = snapshots(db, build, arm, dates, digest, path)
        exports[model_id(arm)] = (path, digest)
        natives[model_id(arm)] = native_adapter(model_id(arm), digest, rows, levels)
        coverage[arm] = {"rows": len(rows), "dates": len({(s, d) for s, d, *_ in rows})}
        print(f"exported {arm}: {len(rows)} rows", flush=True)
    path = output / f"{STRUCTURAL}.parquet"
    prows = pipm_validation.snapshots(db, pipm_build, "classic", dates, digest, path)
    exports[STRUCTURAL] = (path, digest)
    natives[STRUCTURAL] = native_adapter(STRUCTURAL, digest, prows, levels)
    coverage[STRUCTURAL] = {"rows": len(prows), "dates": len({(s, d) for s, d, *_ in prows})}
    return natives, exports, coverage


def score(
    data: Path, build: Path, pipm_build: Path, cache: Path, baseline: Path, output: Path
) -> None:
    import duckdb

    started = time.perf_counter()
    commit = _clean_tree()
    digest = check_freeze(build, pipm_build, cache)
    verify_cache(cache, required={"outer", "development", "lebron"})
    output.mkdir(parents=True, exist_ok=False)
    dates = pipm_validation.needed_dates(cache)
    levels = pipm_validation.level_heads(cache)
    with duckdb.connect() as db:
        opening = opening_days(db, build)
        check_opening_days(opening, pipm_build)
        natives, exports, coverage = export_all(
            db, build, pipm_build, dates, levels, digest, output
        )
        stable = stability(db, build)

    reference, captures = archived_inputs(data, baseline)
    del reference
    results: dict[str, Any] = {}
    for label, (seasons, exposure) in COHORTS.items():
        with TemporaryDirectory(prefix="bpm-rows-") as tmp:
            rows_ = load_rows(data / "processed", seasons, Path(tmp))
        selected = match_possessions(rows_, captures[label])
        y = rows_.y[selected]
        clusters = rows_.game[selected]
        preds: dict[str, Any] = {}
        missing: dict[str, int] = {}
        for name, adapter in natives.items():
            pred = possession_ratings(rows_, selected, adapter)
            if pred.native is None:
                raise ValueError(f"{name}: incomplete native prediction")
            preds[name] = pred.native
            missing[name] = int(pred.fallback_offense.sum() + pred.fallback_defense.sum())
        for name in COMPARATORS:
            adapter = load_rating_adapter(name, data, cache / "replay.duckdb", seasons)
            native = possession_ratings(rows_, selected, adapter).native
            if native is None:
                raise ValueError(f"{name}: no native head")
            preds[name] = native
        day = rows_.day[selected]
        since = day - np.array([opening[int(s)].toordinal() for s in rows_.season[selected]])
        early = since <= EARLY_DAYS
        by_season = {
            str(s): _score(y[m], clusters[m], {k: v[m] for k, v in preds.items()})
            for s in seasons
            if (m := rows_.season[selected] == s).any()
        }
        results[label] = {
            "exposure": exposure,
            "all": _score(y, clusters, preds),
            "days_0_14": _score(y[early], clusters[early], {k: v[early] for k, v in preds.items()}),
            "after_day_14": _score(
                y[~early], clusters[~early], {k: v[~early] for k, v in preds.items()}
            ),
            "by_season": by_season,
            "cold_slots": missing,
        }
        print(f"scored {label}", flush=True)
    _write(
        output / "native.json",
        {
            "freeze_sha256": digest,
            "git_commit": commit,
            "coverage": coverage,
            "stability": stable,
            "results": results,
            "exports_sha256": {name: sha256_file(p) for name, (p, _) in exports.items()},
            "runtime_seconds": time.perf_counter() - started,
            "peak_memory_mib": _peak_memory_mib(),
        },
    )


def dry(data: Path, build: Path, pipm_build: Path, cache: Path, output: Path) -> None:
    """Development-only smoke run on 2021-22: no freeze, no DARKO scope, no verdict is used."""
    import duckdb

    started = time.perf_counter()
    output.mkdir(parents=True, exist_ok=False)
    dates = [(s, d) for s, d in pipm_validation.needed_dates(cache) if s == DRY_SEASON]
    levels = pipm_validation.level_heads(cache)
    with duckdb.connect() as db:
        opening = opening_days(db, build)
        check_opening_days(opening, pipm_build)
        natives, _, coverage = export_all(db, build, pipm_build, dates, levels, "0" * 64, output)
        stable = stability(db, build, (DRY_SEASON,))
    with TemporaryDirectory(prefix="bpm-dry-") as tmp:
        rows_ = load_rows(data / "processed", (DRY_SEASON,), Path(tmp))
    selected = np.flatnonzero(~rows_.playoff)
    preds: dict[str, Any] = {}
    for name, adapter in natives.items():
        native = possession_ratings(rows_, selected, adapter).native
        if native is None:
            raise ValueError(f"{name}: incomplete native prediction")
        preds[name] = native
    for name in ("lebron",):  # the same-day head has no development snapshots
        adapter = load_rating_adapter(name, data, cache / "replay.duckdb", (DRY_SEASON,))
        native = possession_ratings(rows_, selected, adapter).native
        if native is None:
            raise ValueError(f"{name}: no native head")
        preds[name] = native
    y = rows_.y[selected]
    since = rows_.day[selected] - opening[DRY_SEASON].toordinal()
    early = since <= EARLY_DAYS
    clusters = rows_.game[selected]
    result = {
        "all": _score(y, clusters, preds),
        "days_0_14": _score(y[early], clusters[early], {k: v[early] for k, v in preds.items()}),
    }
    _write(
        output / "dry.json",
        {
            "season": DRY_SEASON,
            "coverage": coverage,
            "stability": stable,
            "result": result,
            "runtime_seconds": time.perf_counter() - started,
        },
    )


def shared(
    data: Path,
    build: Path,
    pipm_build: Path,
    cache: Path,
    baseline: Path,
    output: Path,
    exports: Path,
) -> None:
    """The M11 shared scorer on the exported snapshots (run after `score`)."""
    from bil.evaluation.m11_run import run

    _clean_tree()
    digest = check_freeze(build, pipm_build, cache)
    native = json.loads((exports / "native.json").read_text())
    if native["freeze_sha256"] != digest:
        raise ValueError("The exports were made under a different freeze")
    for name, expected in native["exports_sha256"].items():
        if sha256_file(exports / f"{name}.parquet") != expected:
            raise ValueError(f"{name} export differs from native.json")
    canonical = {name: (exports / f"{name}.parquet", digest) for name in native["exports_sha256"]}
    run(data, cache, baseline, output, canonical=canonical)


def _write(path: Path, obj: Any) -> None:
    path.write_text(json.dumps(obj, indent=2, sort_keys=True, allow_nan=False) + "\n")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("freeze", "score", "shared", "dry"))
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--build", type=Path, default=Path("data/processed/bpm-rating-v4"))
    parser.add_argument("--pipm-build", type=Path, default=Path("data/processed/pipm-rating-v2"))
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
        _write(FREEZE, record(args.build, args.pipm_build, args.cache))
    elif args.command == "score":
        score(args.data, args.build, args.pipm_build, args.cache, args.baseline, args.output)
    elif args.command == "dry":
        dry(args.data, args.build, args.pipm_build, args.cache, args.output)
    else:
        shared(
            args.data,
            args.build,
            args.pipm_build,
            args.cache,
            args.baseline,
            args.output,
            args.exports,
        )


if __name__ == "__main__":
    main()
