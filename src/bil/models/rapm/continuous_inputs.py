"""Register and load the #490 regular-season continuous historical cohort.

The four near-threshold seasons (2002–03, 2003–04, 2011–12 and 2013–14) already pass
regular-season coverage cleanly and missed the ADR-0022 floor by one playoff game each
(#490). Unlike the #162 sensitivity loader (``regular_inputs``), which filters playoff
rows out of mixed row sets at load time, the #490 derived row sets
(``issue-490-rows-v1``) contain regular-season rows only. This module therefore asserts
that every derived artifact is regular-only -- it never filters -- and copies the playoff
exclusion provenance from the derived manifest into a separate registration field.

Registration records carry expanded-shape regular-only coverage
(``{"regular": {accepted_games, expected_games, rows, usable_rows}}``; never a
``"playoffs"`` key, which ``expanded_inputs._load_registered_season`` would look up in a
derived load) plus a separate ``playoff_exclusion`` block copied verbatim from the derived
manifest. ``hard_checks`` mirrors existing registrations as the integer count of checks
(26); ``hard_check_results`` preserves the full ``check_build`` name-to-violation dict.
Everything ``_load_registered_season`` checks (timing audit, control-exclusion keys,
artifact and manifest digests, usable rows, close cutoff, coverage) is recomputed on the
derived set at registration time, never copied from the #162 sensitivity record.

Loaded seasons mirror ``regular_inputs._regular_only`` parity for downstream consumers:
after a successful load, ``coverage["playoffs"]`` is set to
``{"excluded": "ADR-0045 regular-season-only (#490)"}``.

The derived ``build_id`` is verified against this assumed canonical recipe, which must
match the #490 row builder exactly: SHA-256 of ``json.dumps`` with ``sort_keys=True`` and
``separators=(",", ":")`` of ``{cohort, label, season_types, source_manifest_sha256,
pilot_manifest_sha256, output_artifacts}``, where ``output_artifacts`` are the full
manifest dicts in builder table order. The derived manifest's ``evidence_tier``, when
present, must be ``retrospective_capture_bound``; its ``pilot_input_tables`` are verified
implicitly when ``load_season`` re-checks the pilot digests during loading.

    python -m bil.models.rapm.continuous_inputs register data OUT.json
    python -m bil.models.rapm.continuous_inputs verify data --cohort regular_18_continuous

No model is fitted or scored here.
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import duckdb
import numpy as np

from bil.data.pilot_check import check_build
from bil.data.pilot_sources import sha256_file, write_json
from bil.models.rapm import expanded_inputs
from bil.models.rapm.expanded_inputs import _excluded_control_keys, _load_registered_season
from bil.models.rapm.multiseason import REPO_ROOT, SeasonLoad, SeasonPin, load_season

REGISTRATION = REPO_ROOT / "docs/research/regular-season-continuous-v1.json"
# Unpinned sentinel: after the first successful `register` run, the lead pins this
# constant to the SHA-256 printed by the register CLI for the registration file.
REGISTRATION_SHA256 = "1f3e24f2970e30c39fd87246265d6187865d15818ee76bc9a9a2d96873bfbedc"
REFERENCE = "expanded_15"  # the matched frozen #161 reference arm
SEASONS = (2002, 2003, 2011, 2013)
# Added seasons: (label, year, pilot build, row set, pilot snapshot).
ADDITIONS = (
    ("2002-03", 2002, "issue-53-two-rules-v1", "issue-490-rows-v1", "issue-105-v1"),
    ("2003-04", 2003, "issue-53-two-rules-v1", "issue-490-rows-v1", "batch4-v1"),
    ("2011-12", 2011, "issue-115-v2", "issue-490-rows-v1", "issue-111-v1"),
    ("2013-14", 2013, "issue-115-v2", "issue-490-rows-v1", "issue-98-v1"),
)
# 2002–03 enters only the longer final-RAPM history, never a target or SPM season.
HISTORY_ONLY = (2002,)
# ADR-0022 hard checks per pilot build: 18 base + 6 quarantine-free + manifest digests +
# consecutive-offenses (pilot_check.check_build). Pinned so an empty/partial
# hard_check_results dict can never pass vacuously (#499).
EXPECTED_HARD_CHECKS = 26
COHORTS = {
    "regular_season_continuous": (2002, 2003, 2011, 2013),
    "regular_18_continuous": (2003, 2011, 2013),
}
DEFAULT_COHORT = "regular_18_continuous"
EXPOSURE = 250  # possessions per role, the existing training/scoring exposure floor
ROW_ARTIFACTS = (
    "game_reconciliation.parquet",
    "model_row.parquet",
    "possession_disposition.parquet",
    "score_reconciliation.parquet",
)
PLAYOFF_EXCLUSION = "ADR-0045 regular-season-only (#490)"


def _digest(keys: list[tuple[str, int, int]]) -> str:
    serialized = "".join(f"{game},{revision},{seq}\n" for game, revision, seq in keys)
    return sha256(serialized.encode()).hexdigest()


def _derived_build_id(manifest: dict[str, Any]) -> str:
    """Recompute the derived row-set build_id under the assumed canonical recipe."""
    identity = {
        "cohort": manifest.get("cohort"),
        "label": manifest.get("label"),
        "season_types": manifest.get("season_types"),
        "source_manifest_sha256": manifest.get("source_manifest_sha256"),
        "pilot_manifest_sha256": manifest.get("pilot_manifest_sha256"),
        "output_artifacts": manifest.get("output_artifacts"),
    }
    return sha256(json.dumps(identity, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _verify_derived_artifacts(rows: Path, manifest: dict[str, Any], label: str) -> dict[str, int]:
    """Verify every derived artifact's digest, size and row count against its manifest."""
    artifacts = manifest.get("output_artifacts")
    if not isinstance(artifacts, list) or {str(item["filename"]) for item in artifacts} != set(
        ROW_ARTIFACTS
    ):
        raise ValueError(f"{label} derived manifest must list exactly the four row artifacts")
    counts: dict[str, int] = {}
    with duckdb.connect() as con:
        for item in artifacts:
            name = str(item["filename"])
            path = rows / name
            if sha256_file(path) != item["sha256"]:
                raise ValueError(f"{label} {name} differs from its derived manifest digest")
            if path.stat().st_size != int(item["size_bytes"]):
                raise ValueError(f"{label} {name} size differs from its derived manifest")
            row = con.execute("select count(*) from read_parquet(?)", [str(path)]).fetchone()
            count = int(row[0]) if row is not None else -1
            if count != int(item["row_count"]):
                raise ValueError(f"{label} {name} row count differs from its derived manifest")
            counts[name] = count
    row_counts = manifest.get("row_counts")
    if isinstance(row_counts, dict):
        for table, expected in row_counts.items():
            if counts.get(f"{table}.parquet") != int(expected):
                raise ValueError(f"{label} {table} row count differs from the derived manifest")
    return counts


def _assert_regular_only(rows: Path, label: str) -> None:
    """Refuse unless the derived model/disposition/game-ledger artifacts are regular-only.

    game_reconciliation is scanned pre-load (#499): previously a playoff row there was
    refused only post-load via loaded coverage keys. (score_reconciliation has no
    season_type column; its regular-only property rests on the digest chain verified
    in _verify_derived_artifacts plus the derivation join, not a scan here.)
    """
    with duckdb.connect() as con:
        for name in (
            "model_row.parquet",
            "possession_disposition.parquet",
            "game_reconciliation.parquet",
        ):
            found = {
                str(row[0])
                for row in con.execute(
                    "select distinct season_type from read_parquet(?)", [str(rows / name)]
                ).fetchall()
            }
            if found != {"regular"}:
                raise ValueError(
                    f"{label} continuous artifact {name} must contain regular-season rows "
                    f"only, found {sorted(found)}"
                )


def _check_record(record: dict[str, Any]) -> None:
    """Pure registration thresholds: coverage shape, accepted share, unresolved, hard checks."""
    label = str(record.get("label", "?"))
    if record.get("season_types") != ["regular"]:
        raise ValueError(f"{label} registration season_types must be ['regular']")
    coverage = record.get("coverage")
    if not isinstance(coverage, dict) or set(coverage) != {"regular"}:
        raise ValueError(f"{label} registration coverage must contain only 'regular'")
    regular = coverage["regular"]
    expected, accepted = int(regular["expected_games"]), int(regular["accepted_games"])
    if expected <= 0 or accepted < 0.97 * expected:
        raise ValueError(f"{label} regular-season accepted share is below 0.97")
    diagnostics = record.get("regular_diagnostics") or {}
    if float(diagnostics.get("unresolved_share", 1.0)) > 0.001:
        raise ValueError(f"{label} regular-season unresolved share exceeds 0.001")
    # Derived-vs-pilot unresolved equality (#499): the derived disposition counts must
    # match the pilot counts exactly (they do on every registered season); a mismatch
    # means the derived set is not the pilot's regular possessions.
    try:
        pilot_unresolved = int(diagnostics["unresolved_possessions"])
        pilot_possessions = int(diagnostics["possessions"])
        derived_unresolved = int(diagnostics["derived_unresolved_possessions"])
        derived_possessions = int(diagnostics["derived_possessions"])
    except (KeyError, TypeError, ValueError) as error:
        raise ValueError(
            f"{label} regular diagnostics lack pilot/derived unresolved counts"
        ) from error
    if (derived_unresolved, derived_possessions) != (pilot_unresolved, pilot_possessions):
        raise ValueError(
            f"{label} derived unresolved counts ({derived_unresolved}/{derived_possessions}) "
            f"differ from pilot counts ({pilot_unresolved}/{pilot_possessions})"
        )
    results = record.get("hard_check_results")
    if (
        not isinstance(results, dict)
        or len(results) != EXPECTED_HARD_CHECKS
        or int(record.get("hard_checks", -1)) != EXPECTED_HARD_CHECKS
        or any(int(value) != 0 for value in results.values())
    ):
        raise ValueError(
            f"{label} hard checks are not {EXPECTED_HARD_CHECKS} recorded zeros: {results}"
        )
    year = record.get("year")
    if not isinstance(year, int) or isinstance(year, bool):
        raise ValueError(f"{label} registration year is missing or malformed")
    history_only = record.get("history_only")
    if type(history_only) is not bool or history_only != (year in HISTORY_ONLY):
        raise ValueError(f"{label} history_only flag differs from HISTORY_ONLY")


def _verify_derived_identity(
    derived: dict[str, Any], label: str, year: int, build: str, pilot_sha: str
) -> None:
    if (
        derived.get("cohort") != "regular_season_continuous"
        or derived.get("issue") != 490
        or derived.get("variant") != "canonical"
        or derived.get("season_types") != ["regular"]
        or derived.get("label") != label
        or derived.get("season_start_year") != year
        or derived.get("pilot_build") != build
        or derived.get("pilot_manifest_sha256") != pilot_sha
    ):
        raise ValueError(f"{label} derived manifest identity differs from the #490 contract")
    if "evidence_tier" in derived and derived["evidence_tier"] != "retrospective_capture_bound":
        raise ValueError(f"{label} derived evidence_tier is not retrospective_capture_bound")
    for field in (
        "coverage",
        "excluded_playoffs",
        "output_artifacts",
        "build_id",
        "source_manifest_sha256",
    ):
        if field not in derived:
            raise ValueError(f"{label} derived manifest lacks {field}")
    if _derived_build_id(derived) != derived["build_id"]:
        raise ValueError(f"{label} derived build_id does not match the canonical recipe")


def _season_record(data_root: Path, addition: tuple[str, int, str, str, str]) -> dict[str, Any]:
    label, year, build, row_set, snapshot = addition
    processed, raw = data_root / "processed" / label, data_root / "raw" / label
    pilot, rows, snap = processed / build, processed / row_set, raw / snapshot
    pilot_sha = sha256_file(pilot / "manifest.json")
    pilot_manifest = json.loads((pilot / "manifest.json").read_text(encoding="utf-8"))
    snap_sha = sha256_file(snap / "snapshot.json")
    if pilot_manifest["source_snapshot_sha256"] != snap_sha:
        raise ValueError(f"{label} build was not made from snapshot {snapshot}")
    derived: dict[str, Any] = json.loads((rows / "manifest.json").read_text(encoding="utf-8"))
    _verify_derived_identity(derived, label, year, build, pilot_sha)
    _verify_derived_artifacts(rows, derived, label)
    _assert_regular_only(rows, label)
    checks = check_build(pilot, snap)
    if any(checks.values()):
        raise ValueError(f"{label} fails hard checks: {checks}")
    record: dict[str, Any] = {
        "label": label,
        "year": year,
        "season_types": ["regular"],
        "history_only": year in HISTORY_ONLY,
        "pilot_build": build,
        "pilot_manifest_sha256": pilot_sha,
        "pilot_snapshot": snapshot,
        "pilot_snapshot_sha256": snap_sha,
        "box_snapshot": snapshot,
        "box_snapshot_sha256": snap_sha,
        "box_artifact_sha256": {
            name: sha256_file(snap / name)
            for name in ("player_game_logs.parquet", "team_game_logs.parquet")
        },
        "row_set": row_set,
        "row_manifest_sha256": sha256_file(rows / "manifest.json"),
        "row_build_id": derived["build_id"],
        "row_artifact_sha256": {
            str(item["filename"]): str(item["sha256"]) for item in derived["output_artifacts"]
        },
        "source_row_set": derived.get("source_row_set"),
        "source_manifest_sha256": derived.get("source_manifest_sha256"),
        "source_build_id": derived.get("source_build_id"),
        "source_identity_violations": derived.get("source_identity_violations"),
        "derivation_checks": derived.get("derivation_checks"),
        "derived_coverage": derived["coverage"],
        "playoff_exclusion": derived["excluded_playoffs"],
        "row_counts": derived.get("row_counts"),
        "hard_checks": len(checks),
        "hard_check_results": dict(checks),
    }
    # Control conflicts are recomputed on the derived model rows, as in #162.
    keys = _excluded_control_keys(pilot, rows / "model_row.parquet")
    record["control_conflicts_modeled"] = len(keys)
    record["excluded_control_keys_sha256"] = _digest(keys)
    with duckdb.connect() as con:
        con.read_parquet(str(rows / "game_reconciliation.parquet")).create_view("g")
        con.read_parquet(str(rows / "possession_disposition.parquet")).create_view("d")
        con.read_parquet(str(rows / "model_row.parquet")).create_view("m")
        con.read_parquet(str(snap / "player_game_logs.parquet")).create_view("box")
        con.read_parquet(str(pilot / "possession.parquet")).create_view("pp")
        con.read_parquet(str(pilot / "game.parquet")).create_view("pg")
        if {
            str(row[0]) for row in con.execute("select distinct season_type from g").fetchall()
        } != {"regular"}:
            raise ValueError(f"{label} derived game_reconciliation must be regular-only")
        last_game = con.execute("select max(game_date) from g").fetchall()[0][0]
        record["close_cutoff_exclusive"] = str(
            np.datetime64(last_game, "D") + np.timedelta64(1, "D")
        )
        accepted, expected = con.execute(
            "select count(*) filter (accepted), count(*) from g where season_type = 'regular'"
        ).fetchall()[0]
        derived_regular = derived["coverage"]["regular"]
        if int(derived_regular["accepted_games"]) != int(accepted) or int(
            derived_regular["expected_games"]
        ) != int(expected):
            raise ValueError(f"{label} derived coverage differs from its game_reconciliation")
        eligible_rows = con.execute(
            "select sum(eligible) filter (accepted) from g where season_type = 'regular'"
        ).fetchall()[0][0]
        regular = "season_type = 'regular'"
        unresolved, possessions = con.execute(
            f"""select count(*) filter (p.status = 'unresolved'), count(*)
                from pp p join pg using (game_id) where pg.{regular}"""
        ).fetchall()[0]
        derived_unresolved, derived_possessions = con.execute(
            f"select count(*) filter (pilot_status = 'unresolved'), count(*) from d where {regular}"
        ).fetchall()[0]
        accepted_ms, all_ms = con.execute(
            f"""select sum(b.min) filter (g.accepted) * 60000, sum(b.min) * 60000
                from box b join g on g.game_id = lpad(cast(b.game_id as varchar), 10, '0')
                where g.{regular} and b.min > 0"""
        ).fetchall()[0]
        quarantines = con.execute(
            f"""select game_id, strftime(game_date, '%Y-%m'), home_team_id, away_team_id,
                       coalesce(quarantine_reason, '') from g where {regular} and not accepted
                order by 1"""
        ).fetchall()
        exposure = con.execute(
            f"""with sides as (
                    select unnest(offense_player_ids) p, 'o' r from m where {regular}
                    union all select unnest(defense_player_ids), 'd' from m where {regular})
                select count(distinct p),
                       count(*) filter (o >= {EXPOSURE} and d >= {EXPOSURE})
                from (select p, count(*) filter (r = 'o') o, count(*) filter (r = 'd') d
                      from sides group by p)"""
        ).fetchall()[0]
    record["regular_diagnostics"] = {
        "unresolved_possessions": int(unresolved),
        "possessions": int(possessions),
        "unresolved_share": int(unresolved) / int(possessions) if possessions else 1.0,
        "derived_unresolved_possessions": int(derived_unresolved),
        "derived_possessions": int(derived_possessions),
        "box_minutes_ms": {"accepted_ms": int(accepted_ms), "all_ms": int(all_ms)},
        "box_minutes_retained": accepted_ms / all_ms if all_ms else 0.0,
        "on_court_players": int(exposure[0]),
        f"players_with_{EXPOSURE}_each_side": int(exposure[1]),
        "quarantined_games": [list(row) for row in quarantines],
        "quarantines_by_month": dict(sorted(Counter(row[1] for row in quarantines).items())),
        "quarantines_by_reason": dict(sorted(Counter(row[4] for row in quarantines).items())),
        "teams_with_quarantine": len({team for row in quarantines for team in row[2:4]}),
    }
    with TemporaryDirectory(prefix="bil-continuous-register-") as temp:
        pin = SeasonPin(label, record["row_manifest_sha256"], build, pilot_sha, row_set)
        loaded = load_season(
            data_root / "processed",
            year,
            (year,),
            Path(temp),
            {year: pin},
            include_stream_revision=True,
        )
        record["timing_audit"] = loaded.audit
        if set(loaded.coverage) != {"regular"}:
            raise ValueError(f"{label} derived load coverage must contain only regular")
        data = expanded_inputs._exclude(
            loaded.data, keys, len(keys), record["excluded_control_keys_sha256"]
        )
        if int(np.count_nonzero(data["season_type"] != "regular")):
            raise ValueError(f"{label} derived load contains non-regular rows")
        record["usable_rows"] = len(data["game_id"])
        coverage_regular = {
            "accepted_games": int(accepted),
            "expected_games": int(expected),
            "rows": int(eligible_rows or 0),
            "usable_rows": int(np.count_nonzero(data["season_type"] == "regular")),
        }
        record["regular_usable_rows"] = coverage_regular["usable_rows"]
    record["coverage"] = {"regular": coverage_regular}
    _check_record(record)
    return record


def register(data_root: Path, output: Path) -> dict[str, Any]:
    """Write the registration for the four continuous additions. Refuses to overwrite."""
    if output.exists():
        raise FileExistsError(output)
    seasons = [_season_record(data_root, addition) for addition in ADDITIONS]
    by_year = {record["year"]: record for record in seasons}
    manifest = {
        "schema_version": 1,
        "cohort": "regular_season_continuous",
        "cohort_id": "regular-season-continuous-issue-490-v1",
        "issue": 490,
        "decision": "ADR-0045",
        "evidence_tier": "retrospective_capture_bound",
        "reference": {
            "registration": "docs/research/expanded-rapm-cohort-v1.json",
            "registration_sha256": expanded_inputs.REGISTRATION_SHA256,
            "cohort": REFERENCE,
        },
        "nested_cohorts": {
            name: {
                "seasons": list(years),
                "rows": sum(by_year[year]["regular_usable_rows"] for year in years),
                "adds": list(years),
                "added_regular_rows": sum(by_year[year]["regular_usable_rows"] for year in years),
            }
            for name, years in COHORTS.items()
        },
        "seasons": seasons,
    }
    write_json(output, manifest)
    return manifest


def _verify_registration_sha(registration: Path) -> None:
    if REGISTRATION_SHA256 == "RUN_REGISTER_TO_PIN":
        raise ValueError(
            "continuous registration digest is not pinned (RUN_REGISTER_TO_PIN): run "
            "`python -m bil.models.rapm.continuous_inputs register data "
            "docs/research/regular-season-continuous-v1.json`, then pin REGISTRATION_SHA256 "
            "to the printed sha256 of that file"
        )
    if sha256_file(registration) != REGISTRATION_SHA256:
        raise ValueError("continuous registration differs from the pinned digest")


def _load_continuous_season(data_root: Path, temp: Path, record: dict[str, Any]) -> SeasonLoad:
    """Load one registered derived season, asserting it is regular-only end to end."""
    label = str(record["label"])
    rows = data_root / "processed" / label / str(record["row_set"])
    manifest_path = rows / "manifest.json"
    if sha256_file(manifest_path) != record["row_manifest_sha256"]:
        raise ValueError(f"{label} derived row manifest differs from the registration")
    derived: dict[str, Any] = json.loads(manifest_path.read_bytes())
    if _derived_build_id(derived) != derived.get("build_id"):
        raise ValueError(f"{label} derived build_id does not match the canonical recipe")
    _verify_derived_artifacts(rows, derived, label)
    _assert_regular_only(rows, label)
    loaded = _load_registered_season(data_root, temp, record)
    if len(loaded.data["game_id"]) != int(record["regular_usable_rows"]):
        raise ValueError(f"{label} regular-season row count differs from the registration")
    found = {str(value) for value in np.unique(loaded.data["season_type"].astype(str)).tolist()}
    if found != {"regular"}:
        raise ValueError(f"{label} loaded rows must be regular-season only, found {sorted(found)}")
    if set(loaded.coverage) != {"regular"}:
        raise ValueError(
            f"{label} loaded coverage must contain only regular, found {sorted(loaded.coverage)}"
        )
    # Parity with regular_inputs._regular_only for downstream coverage consumers.
    loaded.coverage["playoffs"] = {"excluded": PLAYOFF_EXCLUSION}
    return loaded


def reference_close(closes_season: int | None, reference_years: list[int]) -> int | None:
    """The reference arm's prefix for an origin, which may close on an added season.

    An origin closing 2013–14 (S3) opens the reference through its latest earlier season,
    2010–11, because ``expanded_15`` has no 2011–2013 seasons.
    """
    if closes_season is None:
        return None
    earlier = [year for year in reference_years if year <= closes_season]
    if not earlier:
        raise ValueError(f"the reference arm has no season closing by {closes_season}")
    return max(earlier)


def target_seasons(loads: tuple[SeasonLoad, ...]) -> list[int]:
    """Seasons that may receive target labels. 2002–03 is history only."""
    return [item.season for item in loads if item.season not in HISTORY_ONLY]


def load_inputs(
    data_root: Path,
    cohort: str,
    temp: Path,
    *,
    closes_season: int | None = None,
    registration: Path = REGISTRATION,
) -> tuple[SeasonLoad, ...]:
    """The verified #161 reference arm plus the registered continuous additions.

    With ``closes_season``, only seasons up to and including it are opened, as in #161.
    Every added season is asserted regular-only in its artifacts and loaded rows; the
    returned loads carry ``coverage["playoffs"] = {"excluded": ...}`` (see module docs).
    """
    if cohort not in COHORTS:
        raise ValueError(f"unregistered continuous cohort: {cohort}")
    _verify_registration_sha(registration)
    manifest = json.loads(registration.read_bytes())
    records = {record["year"]: record for record in manifest["seasons"]}
    years = [year for year in COHORTS[cohort] if closes_season is None or year <= closes_season]
    for year in years:
        if year not in records:
            raise ValueError(f"continuous registration is missing season {year}")
        _check_record(records[year])
    reference_path = REPO_ROOT / manifest["reference"]["registration"]
    reference_years = json.loads(reference_path.read_bytes())["nested_cohorts"][REFERENCE][
        "seasons"
    ]
    reference = expanded_inputs.load_inputs(
        data_root,
        reference_path,
        REFERENCE,
        temp,
        closes_season=reference_close(closes_season, reference_years),
    )
    added = tuple(_load_continuous_season(data_root, temp, records[year]) for year in years)
    expected_rows = sum(int(records[year]["regular_usable_rows"]) for year in years)
    if sum(len(item.data["game_id"]) for item in added) != expected_rows:
        raise ValueError(f"{cohort} added regular-season row count differs from the registration")
    return tuple(sorted((*reference, *added), key=lambda item: item.season))


def verify(
    data_root: Path,
    cohort: str = DEFAULT_COHORT,
    *,
    closes_season: int | None = None,
    registration: Path = REGISTRATION,
) -> tuple[SeasonLoad, ...]:
    """Input-only verification: every season is loaded through the full checks."""
    with TemporaryDirectory(prefix="bil-continuous-inputs-") as temp:
        return load_inputs(
            data_root,
            cohort,
            Path(temp),
            closes_season=closes_season,
            registration=registration,
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0] if __doc__ else None)
    commands = parser.add_subparsers(dest="command", required=True)
    write = commands.add_parser("register", help="write a new registration file")
    write.add_argument("data_root", type=Path)
    write.add_argument("output", type=Path)
    verify_parser = commands.add_parser("verify", help="input-only verification of one cohort")
    verify_parser.add_argument("data_root", type=Path)
    verify_parser.add_argument("--cohort", choices=COHORTS, default=DEFAULT_COHORT)
    args = parser.parse_args()
    if args.command == "register":
        manifest = register(args.data_root, args.output)
        print(
            json.dumps(
                {
                    "registration": str(args.output),
                    "sha256": sha256_file(args.output),
                    "nested_cohorts": manifest["nested_cohorts"],
                },
                sort_keys=True,
            )
        )
        return
    loads = verify(args.data_root, args.cohort)
    counts = {str(item.season): len(item.data["game_id"]) for item in loads}
    print(json.dumps({"cohort": args.cohort, "rows": sum(counts.values()), "seasons": counts}))


if __name__ == "__main__":
    main()
