"""Chronological PIPM validation on the M11 harness (#332, spec §7).

`freeze` writes the freeze record before any 2023+ outcome is scored. `score` refuses to run
unless that record is committed and still matches the code and inputs. It then:

1. exports each arm's as-of ratings as M11 canonical daily snapshots (one per scored date), with
   prior-season carry for players without minutes before the date (§3.8);
2. scores the preregistered possession predictor, level + Σ O − Σ D. The level is LEBRON v2
   `classic`'s same-day `recent:30` head from the M11 cache, with no PIPM-specific parameter;
3. runs the M11 shared scorer (`bil.evaluation.m11_run.run`) on the same snapshots, for the
   shared-context possession views, games, playoffs, segments and stability.
"""

from __future__ import annotations

import argparse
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
from bil.models.pipm import rating
from bil.models.rapm.baseline import BOOTSTRAP_RESAMPLES, BOOTSTRAP_SEED, _peak_memory_mib
from bil.models.rapm.multiseason import paired_delta, verdict

VERSION = "pipm-freeze-v1"
ROOT = RESEARCH.parents[1]
FREEZE = RESEARCH / "pipm-freeze-v1.json"
PRIMARY = ("classic", "refit")
ARMS = tuple(arm.name for arm in rating.ARMS)
SEASONS = (2021, 2022, 2023, 2024, 2025)
EARLY_DAYS = 14
# M11's lag-1 LEBRON head, so the primary head-to-head differs only in player ratings.
LEVEL_MODEL = "lebron"
COLD = (rating.REPLACEMENT["off"][1], rating.REPLACEMENT["def"][1])
# Native-view comparators. DARKO and EI native heads include a fitted context term, so their
# native MSE is reported without a verdict; their verdicts come from the shared M11 views.
COMPARATORS = ("lebron", "lebron_native", "darko_dpm", "ei_daily")
PRIMARY_COHORT = "outer_gold_2023_25"
# Each ablation is (arm, reference): a negative delta means the arm predicts better.
ABLATIONS = {
    "luck_adjustment_off": ("classic_raw", "classic"),
    "box_only": ("classic_box", "classic"),
    "plus_minus_only": ("classic_pm", "classic"),
    "team_sos": ("classic_tsos", "classic"),
    "team_luck": ("classic_tluck", "classic"),
    "team_pad": ("classic_tpad", "classic"),
    "team_off": ("classic_toff", "classic"),
    "final_recentering": ("classic_toff_centered", "classic_toff"),
    "box_recentering": ("classic_boxcenter", "classic"),
    "no_first_shrinkage": ("classic_noshrink", "classic"),
    "no_carry": ("classic_nocarry", "classic"),
    "refit_coefficients": ("refit", "classic"),
    # Structural head-to-head against M11's leak-safe lag-1 LEBRON head. The same-day
    # `lebron_native` head is a release-parity diagnostic only (M11 protocol).
    "structural_vs_lebron": ("classic", "lebron"),
    "refit_vs_lebron": ("refit", "lebron"),
    "structural_vs_lebron_same_day": ("classic", "lebron_native"),
}
CODE = (
    "src/bil/models/pipm/onoff.py",
    "src/bil/models/pipm/rating.py",
    "src/bil/models/pipm/validation.py",
    "src/bil/evaluation/m11.py",
    "src/bil/evaluation/m11_inputs.py",
    "src/bil/evaluation/m11_ratings.py",
    "src/bil/evaluation/m11_replay.py",
    "src/bil/evaluation/m11_run.py",
    "src/bil/models/rapm/baseline.py",
    "src/bil/models/rapm/multiseason.py",
    "src/bil/models/team_outcomes.py",
)


def model_id(arm: str) -> str:
    return f"pipm_{arm}"


def _year(season: int) -> str:
    return f"{season}-{(season + 1) % 100:02d}"


def code_hashes() -> dict[str, str]:
    return {path: sha256_file(ROOT / path) for path in CODE}


def input_hashes(build: Path, cache: Path) -> dict[str, str]:
    return {
        "pipm_rating_manifest": sha256_file(build / "manifest.json"),
        "pipm_rating_outputs_verified": str(_verify_outputs(build)),
        "pipm_onoff_manifest": json.loads((build / "manifest.json").read_text())[
            "onoff_manifest_sha256"
        ],
        "m11_rating_cache": sha256_file(cache / "rating-cache.json"),
        "m11_replay": sha256_file(cache / "replay.duckdb"),
        "m11_context_freeze": sha256_file(RESEARCH / "m11-context-freeze.json"),
        "m11_protocol": sha256_file(RESEARCH / "m11-benchmark-protocol.md"),
        "lebron_freeze": sha256_file(RESEARCH / "lebron-freeze-v2.json"),
    }


def _verify_outputs(build: Path) -> int:
    """Check every build output against the build manifest's digests."""
    outputs = json.loads((build / "manifest.json").read_text())["outputs"]
    for name, digest in outputs.items():
        if sha256_file(build / name) != digest:
            raise ValueError(f"{name} differs from the PIPM build manifest")
    return len(outputs)


def record(build: Path, cache: Path) -> dict[str, Any]:
    manifest = json.loads((build / "manifest.json").read_text())
    if manifest["contract"] != rating.CONTRACT:
        raise ValueError("The PIPM build was made by a different rating contract")
    return {
        "version": VERSION,
        "issue": 332,
        "specification": "docs/research/pipm-methodology.md §7",
        "rating_contract": rating.CONTRACT,
        "rating_build_git_commit": manifest["git_commit"],
        "code_sha256": code_hashes(),
        "inputs_sha256": input_hashes(build, cache),
        "arms": list(ARMS),
        "primary": list(PRIMARY),
        "selected_parameters": "none: pipm-classic uses S5 constants; pipm-refit uses dated "
        "parents fit on #28 labels closing in 2022 or earlier (rating.LAST_LABEL_SEASON)",
        "refit_parents": manifest["parents"],
        "predictor": {
            "possession": "level + sum offense O - sum defense D, per 100 possessions",
            "level": f"M11 cache head '{LEVEL_MODEL}' (LEBRON v2 classic_A, recent:30 "
            "level, fit the day before the date as in M11; ADR-0053)",
            "context": "none in the native view; the M11 shared-context views come from "
            "bil.evaluation.m11_run.run",
            "ratings": "as-of rating at the latest cutoff on or before the date (games strictly "
            "before that cutoff), else the arm's prior-season carry. classic_nocarry has no "
            "carry: every player in classic's carry universe without an as-of rating gets the "
            "replacement level, so opening days have a snapshot",
            "cold_prior": list(COLD),
        },
        "harness": "bil.evaluation (M11, #347) at the code hashes above",
        "cohorts": {label: [list(s), exposure] for label, (s, exposure) in COHORTS.items()},
        "calibration_seasons": [2021, 2022],
        "early_days": EARLY_DAYS,
        "comparators": {
            "native": list(COMPARATORS),
            "native_verdicts": "only against lebron (primary, lag-1) and lebron_native "
            "(same-day, secondary); darko_dpm and ei_daily native heads include context, so "
            "their native MSE has no verdict",
            "shared": "m11_run REFERENCES (ei_daily, darko_dpm, team_daily, hca) in the "
            "context_matched and context_free possession views and the game views",
            "unavailable": "lebron-2026 is not in the M11 cache and is not scored",
        },
        "ablations": {name: list(pair) for name, pair in ABLATIONS.items()},
        "decision_rule": "improves only if the game-clustered 95% bootstrap interval of the "
        "paired possession-MSE difference lies entirely below 0",
        "primary_result": f"native view, {PRIMARY_COHORT}, all regular-season possessions; "
        "days_0_14 is the preregistered early-season result. after_day_14, by_season, "
        "silver_2025_26 and every shared M11 view are secondary",
        "bootstrap": {"resamples": BOOTSTRAP_RESAMPLES, "seed": BOOTSTRAP_SEED},
        "secondary": {
            "clock_stability": "Pearson r of total rating between seasons N and N+1 "
            "(both in 2004-2025 with rating rows), players with at least 500 MP in both, season clock vs the final as-of "
            "cutoff; arms classic, refit, classic_raw",
            "shared_diagnostics": "m11_run year_to_year and next_season_rapm on end-of-season "
            "snapshots",
            "component_stability_and_drift": "reported from pipm-onoff-v1.json (#330) and "
            "pipm-rating-v2.json (#331); not rescored",
        },
        "known_deviations": [
            "shared game views load canonical exports, whose cold prior is 0 rather than "
            "PIPM's replacement (-2.0 total); the native possession view uses (-1.7, -0.3)",
            "classic_nocarry snapshots include replacement rows for classic's whole carry "
            "universe, which shifts the snapshot mean used for centering in the shared matched "
            "views; the native view is unaffected",
        ],
        "labels": {
            "outer_gold_2023_25": "previously inspected",
            "silver_2025_26": "development-exposed",
            "pipm_classic": "external 2018 constants fit on overlapping pre-2018 seasons; "
            "zero overlap with 2023-26",
        },
    }


def check_freeze(build: Path, cache: Path) -> str:
    """Return the freeze digest, refusing to score if it is uncommitted or anything moved."""
    committed = subprocess.check_output(
        ["git", "show", f"HEAD:{FREEZE.relative_to(ROOT)}"], cwd=ROOT
    )
    if committed != FREEZE.read_bytes():
        raise ValueError("Commit the PIPM freeze record before scoring")
    frozen = json.loads(committed)
    current = record(build, cache)
    changed = [key for key in frozen if frozen[key] != json.loads(json.dumps(current[key]))]
    if changed:
        raise ValueError(f"The evaluation differs from the freeze record: {changed}")
    return sha256_file(FREEZE)


def level_heads(cache: Path) -> dict[tuple[int, date], float]:
    import duckdb

    with duckdb.connect(str(cache / "replay.duckdb"), read_only=True) as db:
        rows = db.execute(
            "SELECT as_of_date, level FROM heads WHERE model_id = ?", [LEVEL_MODEL]
        ).fetchall()
    return {(d.year if d.month >= 8 else d.year - 1, d): float(level) for d, level in rows}


def needed_dates(cache: Path) -> list[tuple[int, date]]:
    """Every regular-season date the M11 harness snapshots, 2021-22 to 2025-26."""
    import duckdb

    with duckdb.connect(str(cache / "replay.duckdb"), read_only=True) as db:
        days = db.execute(
            "SELECT DISTINCT as_of_date FROM heads WHERE model_id IN ('lebron', 'lebron_native')"
        ).fetchall()
    out = sorted({(d.year if d.month >= 8 else d.year - 1, d) for (d,) in days})
    return [(s, d) for s, d in out if s in SEASONS]


SNAPSHOT_SQL = """
WITH asrows AS (
    SELECT season, cutoff, player, {arm}_o AS o, {arm}_d AS d
    FROM read_parquet({files}) WHERE {arm}_o IS NOT NULL
),
cuts AS (SELECT DISTINCT season, cutoff FROM asrows),
src AS (
    SELECT n.season, n.day, max(c.cutoff) AS cutoff
    FROM needed n LEFT JOIN cuts c ON c.season = n.season AND c.cutoff <= n.day
    GROUP BY ALL
),
rated AS (
    SELECT s.season, s.day, a.player, a.o, a.d
    FROM src s JOIN asrows a ON a.season = s.season AND a.cutoff = s.cutoff
),
carried AS (
    SELECT n.season, n.day, c.player, c.o, c.d
    FROM needed n JOIN carry c ON c.season = n.season
    WHERE NOT EXISTS (
        SELECT 1 FROM rated r
        WHERE r.season = n.season AND r.day = n.day AND r.player = c.player
    )
)
SELECT season, day, player, o, d FROM rated
UNION ALL
SELECT season, day, player, o, d FROM carried
ORDER BY season, day, player
"""


def snapshots(
    db: Any, build: Path, arm: str, dates: list[tuple[int, date]], digest: str, path: Path
) -> list[tuple[int, date, int, float, float]]:
    """One pregame snapshot per date: as-of rows at the latest cutoff <= date, then carry.

    Writes M11's canonical interchange parquet (`bil.evaluation.m11_ratings`) to `path` and
    returns the rows for the native view."""
    db.execute("CREATE OR REPLACE TEMP TABLE needed (season INTEGER, day DATE)")
    db.executemany("INSERT INTO needed VALUES (?, ?)", dates)
    seasons = sorted({s for s, _ in dates})
    carry = build / "carry.parquet"
    if arm == "classic_nocarry":
        # No carry: everyone classic would carry instead starts at the replacement level.
        db.execute(
            "CREATE OR REPLACE TEMP TABLE carry AS SELECT season, player, "
            f"{COLD[0]}::DOUBLE AS o, {COLD[1]}::DOUBLE AS d "
            f"FROM read_parquet('{carry}') WHERE arm = 'classic'"
        )
    else:
        db.execute(
            "CREATE OR REPLACE TEMP TABLE carry AS SELECT season, player, o, d "
            f"FROM read_parquet('{carry}') WHERE arm = ?",
            [arm],
        )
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
                   day AS as_of_date, CAST(day - INTERVAL 1 DAY AS DATE) AS fit_through,
                   player AS player_id, o AS o_impact, d AS d_impact, o + d AS total_impact
            FROM snap ORDER BY season, day, player
        ) TO '{path}' (FORMAT PARQUET)""",
        [model_id(arm), digest],
    )
    rows = db.execute("SELECT season, day, player, o, d FROM snap").fetchall()
    return [(int(s), day, int(p), float(o), float(d)) for s, day, p, o, d in rows]


def native_adapter(
    arm: str,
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
    return from_records(model_id(arm), digest, records, heads)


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
            name: _pair(
                y, clusters, preds, model_id(a) if a in ARMS else a, model_id(r) if r in ARMS else r
            )
            for name, (a, r) in ABLATIONS.items()
        },
    }


STABILITY_ARMS = ("classic", "refit", "classic_raw")
STABILITY_MP = 500

STABILITY_SQL = """
WITH final AS (
    SELECT season, max(cutoff) AS cutoff FROM read_parquet({asof}) GROUP BY season
),
r AS (
    SELECT 'season' AS clock, season, player, mp, {arm} AS v FROM read_parquet({season})
    UNION ALL
    SELECT 'asof', a.season, a.player, a.mp, a.{arm}
    FROM read_parquet({asof}) a JOIN final f USING (season, cutoff)
)
SELECT a.clock, b.season, corr(a.v, b.v) AS r, count(*) AS n
FROM r a JOIN r b ON a.clock = b.clock AND a.player = b.player AND b.season = a.season + 1
WHERE a.mp >= {mp} AND b.mp >= {mp} AND a.v IS NOT NULL AND b.v IS NOT NULL
GROUP BY ALL ORDER BY ALL
"""


def stability(db: Any, build: Path) -> dict[str, Any]:
    """Year-to-year stability of total ratings on both clocks (spec §7, secondary)."""
    names = json.loads((build / "manifest.json").read_text())["outputs"]
    asof = [str(build / n) for n in sorted(names) if n.endswith(".asof.parquet")]
    season = [str(build / n) for n in sorted(names) if n.endswith(".season.parquet")]
    out: dict[str, Any] = {}
    for arm in STABILITY_ARMS:
        rows = db.execute(
            STABILITY_SQL.format(arm=arm, asof=asof, season=season, mp=STABILITY_MP)
        ).fetchall()
        out[arm] = {
            clock: {str(s): {"r": float(r), "n": int(n)} for c, s, r, n in rows if c == clock}
            for clock in ("season", "asof")
        }
    return out


def _clean_tree() -> str:
    if subprocess.check_output(["git", "status", "--porcelain", "--", "src"], cwd=ROOT):
        raise ValueError("Commit the source tree before scoring")
    return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()


def score(data: Path, build: Path, cache: Path, baseline: Path, output: Path) -> None:
    import duckdb

    started = time.perf_counter()
    commit = _clean_tree()
    digest = check_freeze(build, cache)
    verify_cache(cache, required={"outer", "development", "lebron"})
    output.mkdir(parents=True, exist_ok=False)
    opening = {
        int(s): date.fromisoformat(d)
        for s, d in json.loads((build / "manifest.json").read_text())["opening_days"].items()
    }
    dates = needed_dates(cache)
    levels = level_heads(cache)
    exports: dict[str, tuple[Path, str]] = {}
    natives: dict[str, DailyRatings] = {}
    coverage: dict[str, dict[str, int]] = {}
    with duckdb.connect() as db:
        for arm in ARMS:
            path = output / f"{model_id(arm)}.parquet"
            rows = snapshots(db, build, arm, dates, digest, path)
            exports[model_id(arm)] = (path, digest)
            natives[arm] = native_adapter(arm, digest, rows, levels)
            coverage[arm] = {"rows": len(rows), "dates": len({(s, d) for s, d, *_ in rows})}
            print(f"exported {arm}: {len(rows)} rows", flush=True)
        stable = stability(db, build)

    reference, captures = archived_inputs(data, baseline)
    del reference
    results: dict[str, Any] = {}
    for label, (seasons, exposure) in COHORTS.items():
        with TemporaryDirectory(prefix="pipm-rows-") as tmp:
            rows_ = load_rows(data / "processed", seasons, Path(tmp))
        selected = match_possessions(rows_, captures[label])
        y = rows_.y[selected]
        clusters = rows_.game[selected]
        preds: dict[str, Any] = {}
        missing: dict[str, int] = {}
        for arm, adapter in natives.items():
            pred = possession_ratings(rows_, selected, adapter)
            if pred.native is None:
                raise ValueError(f"{arm}: incomplete native prediction")
            preds[model_id(arm)] = pred.native
            missing[arm] = int(pred.fallback_offense.sum() + pred.fallback_defense.sum())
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


def shared(
    data: Path, build: Path, cache: Path, baseline: Path, output: Path, exports: Path
) -> None:
    """The M11 shared scorer on the exported snapshots (run after `score`)."""
    from bil.evaluation.m11_run import run

    _clean_tree()
    digest = check_freeze(build, cache)
    native = json.loads((exports / "native.json").read_text())
    if native["freeze_sha256"] != digest:
        raise ValueError("The exports were made under a different freeze")
    for name, expected in native["exports_sha256"].items():
        if sha256_file(exports / f"{name}.parquet") != expected:
            raise ValueError(f"{name} export differs from native.json")
    canonical = {model_id(arm): (exports / f"{model_id(arm)}.parquet", digest) for arm in ARMS}
    run(data, cache, baseline, output, canonical=canonical)


def _write(path: Path, obj: Any) -> None:
    path.write_text(json.dumps(obj, indent=2, sort_keys=True, allow_nan=False) + "\n")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("freeze", "score", "shared"))
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--build", type=Path, default=Path("data/processed/pipm-rating-v2"))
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
    args = parser.parse_args()
    if args.command == "freeze":
        _write(FREEZE, record(args.build, args.cache))
    elif args.command == "score":
        score(args.data, args.build, args.cache, args.baseline, args.output)
    else:
        shared(args.data, args.build, args.cache, args.baseline, args.output, args.exports)


if __name__ == "__main__":
    main()
