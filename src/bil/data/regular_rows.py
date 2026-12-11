"""Derive a regular-season-only RAPM row set from a canonical row set (#490, ADR-0045).

The issue-162 row sets are canonical both-season-types artifacts built by
:mod:`bil.data.rapm_rows` from a pinned pilot build. ADR-0045 adds a regular-season-only
historical cohort for seasons whose playoffs fall short of the canonical floor, so #490 needs
the same four tables restricted to ``season_type = 'regular'`` for each added season.

This module derives that artifact post-hoc instead of rebuilding it: the canonical rows are
already fully reconciled against the pilot ledgers, so filtering verified artifacts preserves
every possession, disposition and score allocation exactly as adjudicated, while
``build_rows`` and its ``GAMES`` eligibility stay untouched. ``model_row``,
``possession_disposition`` and ``game_reconciliation`` are filtered with
``SELECT * WHERE season_type = 'regular'`` (quarantined regular games stay in
``game_reconciliation``); ``score_reconciliation`` has no ``season_type`` column, so it is
filtered by joining to the regular game set from ``game_reconciliation``, keeping every
allocation of regular games. Column order, ZSTD compression and the deterministic row order
of ``rapm_rows`` are preserved.

    python -m bil.data.regular_rows SOURCE_ROWS OUTPUT --pilot-dir PILOT \
        --label 2003-04 --code-commit SHA [--snapshot-dir SNAPSHOT]

Nothing here fits a model.
"""

from __future__ import annotations

import argparse
import copy
import json
import re
import shutil
from hashlib import sha256
from pathlib import Path
from typing import cast

import duckdb

from bil.data.pilot_sources import sha256_file, utc_now, write_json
from bil.data.rapm_rows import CONTROL_CHECK, OUTPUT_TABLES, PILOT_TABLES

COHORT = "regular_season_continuous"
EXCLUDED_REASON = (
    "ADR-0045 regular-season-only cohort (#490): playoffs excluded at artifact derivation"
)
# Row order and primary keys are those of the canonical row build (rapm_rows).
ORDER = {
    "model_row": "game_id, stream_revision, possession_seq",
    "possession_disposition": "game_id, stream_revision, possession_seq",
    "score_reconciliation": "game_id, stream_revision, seq, scoring_team_id",
    "game_reconciliation": "game_id",
}
REQUIRED_COLUMNS: dict[str, tuple[str, ...]] = {
    "model_row": ("game_id", "stream_revision", "season_type", "possession_seq"),
    "possession_disposition": ("game_id", "stream_revision", "season_type", "possession_seq"),
    "score_reconciliation": ("game_id", "stream_revision", "seq", "scoring_team_id"),
    "game_reconciliation": ("game_id", "season_type", "accepted"),
}


def _as_int(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _manifest(path: Path) -> dict[str, object]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"Manifest {path} is not a JSON object")
    return cast(dict[str, object], data)


def _source_artifacts(manifest: dict[str, object]) -> dict[str, dict[str, object]]:
    raw = manifest.get("output_artifacts")
    if not isinstance(raw, list):
        raise ValueError("Source manifest does not list output artifacts")
    listed: dict[str, dict[str, object]] = {}
    for entry in cast(list[object], raw):
        if not isinstance(entry, dict):
            raise ValueError("Source manifest artifact entry is not an object")
        row = cast(dict[str, object], entry)
        filename = row.get("filename")
        if not isinstance(filename, str) or not filename:
            raise ValueError("Source manifest artifact does not name a filename")
        if filename in listed:
            raise ValueError(f"Source manifest lists {filename} twice")
        listed[filename] = row
    for name in OUTPUT_TABLES:
        filename = f"{name}.parquet"
        listed_row = listed.get(filename)
        if listed_row is None:
            raise ValueError(f"Source manifest does not list {filename}")
        if not isinstance(listed_row.get("sha256"), str) or not listed_row["sha256"]:
            raise ValueError(f"Source artifact {filename} does not name a sha256")
        if _as_int(listed_row.get("size_bytes")) is None:
            raise ValueError(f"Source artifact {filename} does not name a size")
        if _as_int(listed_row.get("row_count")) is None:
            raise ValueError(f"Source artifact {filename} does not name a row count")
    return listed


def _cell(manifest: dict[str, object], key: str) -> dict[str, object] | None:
    reconciliation = manifest.get("reconciliation")
    if not isinstance(reconciliation, dict):
        return None
    cell = cast(dict[str, object], reconciliation).get(key)
    if not isinstance(cell, dict):
        return None
    return cast(dict[str, object], cell)


def _cell_int(cell: dict[str, object] | None, key: str) -> int | None:
    if cell is None:
        return None
    return _as_int(cell.get(key))


def _possessions_expected(cell: dict[str, object] | None) -> int | None:
    """Disposition possessions in a reconciliation cell (the ``*_possessions`` metrics)."""
    if cell is None:
        return None
    total = 0
    seen = False
    for key, value in cell.items():
        if key.endswith("_possessions"):
            count = _as_int(value)
            if count is None:
                raise ValueError(f"Reconciliation cell metric {key} is not an integer")
            total += count
            seen = True
    return total if seen else None


def _scalar_int(
    connection: duckdb.DuckDBPyConnection, sql: str, params: list[object] | None = None
) -> int:
    row = connection.execute(sql, params if params is not None else []).fetchone()
    if row is None:
        raise ValueError(f"Count query returned no row: {sql}")
    return int(row[0])


def _coverage(expected: int, accepted: int, playoffs: bool = False) -> dict[str, object]:
    result: dict[str, object] = {
        "expected_games": expected,
        "accepted_games": accepted,
        "share": (accepted / expected) if expected else 0.0,
    }
    if playoffs:
        result["disposition"] = "excluded_adr0045"
    return result


def derive_regular_rows(
    source_rows_dir: Path,
    pilot_dir: Path,
    snapshot_dir: Path | None,
    output_dir: Path,
    code_commit: str,
    *,
    label: str | None = None,
) -> dict[str, object]:
    """Write a regular-season-only row set derived from a canonical source row set.

    ``source_rows_dir`` is a canonical ``rapm_rows`` output (the issue-162 row sets);
    its manifest artifacts are verified by digest, size and row count before anything
    is written. ``pilot_dir`` is the pilot build that produced the source rows and
    ``snapshot_dir``, when given, must be the snapshot named by the pilot manifest.
    Refuses to overwrite ``output_dir``; on any failed derivation check the partially
    written output directory is removed and nothing is published.
    """
    if re.fullmatch(r"[0-9a-f]{40}", code_commit) is None:
        raise ValueError("Record a full Git commit for the row build")
    if output_dir.exists():
        raise FileExistsError(f"Output directory already exists: {output_dir}")

    source_manifest_path = source_rows_dir / "manifest.json"
    source_manifest_sha256 = sha256_file(source_manifest_path)
    source_manifest = _manifest(source_manifest_path)
    source_artifacts = _source_artifacts(source_manifest)
    # Accumulated verification results feed derivation_checks after the writes (#499):
    # the recorded booleans are computed from these comparisons, never literals.
    source_verified = True
    for name in OUTPUT_TABLES:
        filename = f"{name}.parquet"
        recorded = source_artifacts[filename]
        path = source_rows_dir / filename
        if not path.is_file():
            raise FileNotFoundError(path)
        digest_matches = sha256_file(path) == recorded["sha256"]
        size_matches = path.stat().st_size == _as_int(recorded.get("size_bytes"))
        source_verified = source_verified and digest_matches and size_matches
        if not digest_matches:
            raise ValueError(f"Source artifact {filename} differs from its manifest digest")
        if not size_matches:
            raise ValueError(f"Source artifact {filename} differs from its manifest size")

    pilot_manifest_path = pilot_dir / "manifest.json"
    pilot_manifest_sha256 = sha256_file(pilot_manifest_path)
    pilot_manifest = _manifest(pilot_manifest_path)
    source_pilot_sha = source_manifest.get("pilot_manifest_sha256")
    if not isinstance(source_pilot_sha, str) or not source_pilot_sha:
        # Fail closed (#499): a missing/null pin must not launder an unpinned source into
        # a pinned-looking derived manifest (which records the actual pilot SHA below).
        raise ValueError("The source row-set pilot pin is missing or malformed")
    if source_pilot_sha != pilot_manifest_sha256:
        raise ValueError("The pilot manifest differs from the source row-set pin")
    if snapshot_dir is not None:
        snapshot_path = snapshot_dir / "snapshot.json"
        if not snapshot_path.is_file():
            raise FileNotFoundError(snapshot_path)
        pilot_snapshot_sha = pilot_manifest.get("source_snapshot_sha256")
        if isinstance(pilot_snapshot_sha, str) and sha256_file(snapshot_path) != pilot_snapshot_sha:
            raise ValueError("The snapshot differs from the pilot manifest digest")

    source_build_raw = source_manifest.get("build_id")
    if not isinstance(source_build_raw, str) or not source_build_raw:
        raise ValueError("The source manifest does not name its build_id")
    source_build_id = source_build_raw
    evidence_tier_raw = source_manifest.get("evidence_tier")
    if not isinstance(evidence_tier_raw, str) or not evidence_tier_raw:
        raise ValueError("The source manifest does not name its evidence_tier")
    if evidence_tier_raw != "retrospective_capture_bound":
        # Fail closed here (#499) instead of copying a wrong tier downstream to surface
        # as a KeyError/mismatch in multiseason.verify_row_set.
        raise ValueError(f"The source manifest evidence_tier is unexpected: {evidence_tier_raw!r}")
    evidence_tier = evidence_tier_raw
    pilot_tables_raw = source_manifest.get("pilot_input_tables")
    if not isinstance(pilot_tables_raw, dict):
        raise ValueError("The source manifest does not list its pilot_input_tables")
    required_pilot_tables = [f"{name}.parquet" for name in PILOT_TABLES]
    missing_pilot_tables = [name for name in required_pilot_tables if name not in pilot_tables_raw]
    malformed_pilot_tables = [
        name
        for name in required_pilot_tables
        if name in pilot_tables_raw
        and not (
            isinstance(pilot_tables_raw[name], str)
            and re.fullmatch(r"[0-9a-f]{64}", str(pilot_tables_raw[name]))
        )
    ]
    if missing_pilot_tables or malformed_pilot_tables:
        raise ValueError(
            "The source manifest pilot_input_tables are incomplete or malformed: "
            f"missing={missing_pilot_tables} malformed={malformed_pilot_tables}"
        )
    pilot_input_tables = copy.deepcopy(cast(dict[str, object], pilot_tables_raw))
    identity_raw = source_manifest.get("identity_violations")
    if not isinstance(identity_raw, dict) or not identity_raw:
        raise ValueError("The source manifest does not list its identity_violations")
    # Asserted, not merely copied (#499): every recorded violation count must be a real
    # zero int, with the single documented exemption for the control-ownership check
    # when the source build recorded it unenforced (rapm_rows CONTROL_CHECK semantics).
    control_raw = source_manifest.get("control_ownership")
    control_unenforced = isinstance(control_raw, dict) and control_raw.get("enforced") is False
    identity_offenders: dict[str, object] = {}
    for violation_name, violation_value in identity_raw.items():
        count = _as_int(violation_value)
        if count is None:
            identity_offenders[str(violation_name)] = violation_value
        elif count != 0 and not (
            control_unenforced and violation_name == CONTROL_CHECK and count > 0
        ):
            identity_offenders[str(violation_name)] = count
    if identity_offenders:
        raise ValueError(
            f"Source identity violations are nonzero or malformed: {identity_offenders}"
        )
    source_identity = copy.deepcopy(cast(dict[str, object], identity_raw))
    if source_manifest.get("variant") not in (None, "canonical"):
        raise ValueError("Only a canonical source row set can be derived to regular rows")

    season = _as_int(source_manifest.get("season_start_year"))
    label_year: int | None = None
    label_suffix = ""
    if label is not None:
        match = re.fullmatch(r"(\d{4})-(\d{2})", label)
        if match is None:
            raise ValueError(f"Label {label!r} does not look like 2003-04")
        label_year = int(match.group(1))
        label_suffix = match.group(2)
    if season is None:
        if label_year is None:
            raise ValueError("Neither the source manifest nor the label names the season")
        season = label_year
    if label_year is not None and label_year != season:
        raise ValueError(f"Label {label} does not match the source season {season}")
    if label is not None and label_suffix != f"{(season + 1) % 100:02d}":
        raise ValueError(f"Label {label} does not match the source season {season}")
    resolved_label = label if label is not None else f"{season}-{(season + 1) % 100:02d}"

    when = utc_now()
    output_dir.mkdir(mode=0o700, parents=True)
    try:
        staging = output_dir / ".staging"
        staging.mkdir(mode=0o700)
        with duckdb.connect() as connection:
            connection.execute("SET TimeZone = 'UTC'")
            connection.execute("SET temp_directory = ?", [str(staging / "duckdb-spill")])
            for name in OUTPUT_TABLES:
                location = str(source_rows_dir / f"{name}.parquet").replace("'", "''")
                connection.execute(
                    f"CREATE VIEW src_{name} AS SELECT * FROM read_parquet('{location}')"
                )
                columns = [
                    str(row[0]) for row in connection.execute(f"DESCRIBE src_{name}").fetchall()
                ]
                missing = [c for c in REQUIRED_COLUMNS[name] if c not in columns]
                if missing:
                    raise ValueError(f"Source table {name} lacks columns {missing}")
                recorded_count = _as_int(source_artifacts[f"{name}.parquet"].get("row_count"))
                actual_count = _scalar_int(connection, f"SELECT count(*) FROM src_{name}")
                source_verified = source_verified and actual_count == recorded_count
                if actual_count != recorded_count:
                    raise ValueError(
                        f"Source table {name} row count {actual_count} "
                        f"differs from its manifest count {recorded_count}"
                    )
            for name in ("model_row", "possession_disposition", "game_reconciliation"):
                unknown = _scalar_int(
                    connection,
                    f"SELECT count(*) FROM src_{name} "
                    "WHERE coalesce(season_type, '') NOT IN ('regular', 'playoffs')",
                )
                if unknown:
                    raise ValueError(f"Source table {name} has {unknown} unknown-season rows")

            connection.execute(
                "CREATE TEMP TABLE regular_games AS "
                "SELECT DISTINCT game_id FROM src_game_reconciliation WHERE season_type = 'regular'"
            )
            connection.execute(
                "CREATE TEMP TABLE playoff_games AS "
                "SELECT DISTINCT game_id FROM src_game_reconciliation WHERE season_type = 'playoffs'"
            )
            overlapping_games = _scalar_int(
                connection,
                "SELECT count(*) FROM regular_games r JOIN playoff_games p USING (game_id)",
            )
            if overlapping_games:
                raise ValueError(
                    f"Game ids appear as both regular and playoffs: {overlapping_games}"
                )

            def _season_counts(prefix: str) -> dict[str, int]:
                counts = {
                    name: _scalar_int(
                        connection,
                        f"SELECT count(*) FROM src_{name} WHERE season_type = '{prefix}'",
                    )
                    for name in ("model_row", "possession_disposition", "game_reconciliation")
                }
                games = "regular_games" if prefix == "regular" else "playoff_games"
                counts["score_reconciliation"] = _scalar_int(
                    connection,
                    "SELECT count(*) FROM src_score_reconciliation s "
                    f"JOIN {games} g ON g.game_id = s.game_id",
                )
                return counts

            source_regular = _season_counts("regular")
            source_playoffs = _season_counts("playoffs")
            score_total = _scalar_int(connection, "SELECT count(*) FROM src_score_reconciliation")
            orphan_scores = (
                score_total
                - source_regular["score_reconciliation"]
                - source_playoffs["score_reconciliation"]
            )
            if orphan_scores != 0:
                raise ValueError(
                    f"Score reconciliation has {orphan_scores} rows outside the game ledger"
                )

            def _game_counts(season_type: str) -> tuple[int, int]:
                row = connection.execute(
                    "SELECT count(*), count(*) FILTER (accepted) "
                    "FROM src_game_reconciliation WHERE season_type = ?",
                    [season_type],
                ).fetchone()
                if row is None:
                    raise ValueError("Game count query returned no row")
                return int(row[0]), int(row[1] or 0)

            regular_expected, regular_accepted = _game_counts("regular")
            playoff_expected, playoff_accepted = _game_counts("playoffs")
            reason_expr = (
                "coalesce(quarantine_reason, '')"
                if "quarantine_reason"
                in [
                    str(r[0])
                    for r in connection.execute("DESCRIBE src_game_reconciliation").fetchall()
                ]
                else "''"
            )
            quarantined_rows = connection.execute(
                f"SELECT game_id, {reason_expr} FROM src_game_reconciliation "
                "WHERE season_type = 'playoffs' AND NOT accepted ORDER BY game_id"
            ).fetchall()
            quarantined_playoffs = [
                {
                    "game_id": str(row[0]),
                    "reason": "" if row[1] is None else str(row[1]),
                }
                for row in quarantined_rows
            ]

            connection.execute(
                "CREATE TEMP TABLE out_model_row AS "
                "SELECT * FROM src_model_row WHERE season_type = 'regular'"
            )
            connection.execute(
                "CREATE TEMP TABLE out_possession_disposition AS "
                "SELECT * FROM src_possession_disposition WHERE season_type = 'regular'"
            )
            connection.execute(
                "CREATE TEMP TABLE out_game_reconciliation AS "
                "SELECT * FROM src_game_reconciliation WHERE season_type = 'regular'"
            )
            connection.execute(
                "CREATE TEMP TABLE out_score_reconciliation AS "
                "SELECT s.* FROM src_score_reconciliation s "
                "JOIN regular_games g ON g.game_id = s.game_id"
            )
            out_counts = {
                name: _scalar_int(connection, f"SELECT count(*) FROM out_{name}")
                for name in OUTPUT_TABLES
            }
            playoff_rows_by_table = {
                name: _scalar_int(
                    connection,
                    f"SELECT count(*) FROM out_{name} WHERE season_type = 'playoffs'",
                )
                for name in ("model_row", "possession_disposition", "game_reconciliation")
            }
            playoff_rows_by_table["score_reconciliation"] = _scalar_int(
                connection,
                "SELECT count(*) FROM out_score_reconciliation s "
                "JOIN playoff_games p ON p.game_id = s.game_id",
            )
            playoff_rows = sum(playoff_rows_by_table.values())

            regular_cell = _cell(source_manifest, "regular|all")
            playoffs_cell = _cell(source_manifest, "playoffs|all")
            expected_model = _cell_int(regular_cell, "eligible_possessions")
            expected_disposition = _possessions_expected(regular_cell)
            derivation_checks: dict[str, object] = {
                "playoff_rows": playoff_rows,
                "model_row_matches_source_regular": (
                    out_counts["model_row"] == source_regular["model_row"]
                    and (expected_model is None or out_counts["model_row"] == expected_model)
                ),
                "possession_disposition_matches_source_regular": (
                    out_counts["possession_disposition"] == source_regular["possession_disposition"]
                    and (
                        expected_disposition is None
                        or out_counts["possession_disposition"] == expected_disposition
                    )
                ),
                "game_reconciliation_matches_source_regular": (
                    out_counts["game_reconciliation"] == source_regular["game_reconciliation"]
                    and regular_expected == source_regular["game_reconciliation"]
                ),
                "score_reconciliation_matches_regular_games": (
                    out_counts["score_reconciliation"] == source_regular["score_reconciliation"]
                ),
                "games_match_source_coverage": (
                    (_cell_int(regular_cell, "games_expected") in (None, regular_expected))
                    and (_cell_int(regular_cell, "games_accepted") in (None, regular_accepted))
                    and (_cell_int(playoffs_cell, "games_expected") in (None, playoff_expected))
                    and (_cell_int(playoffs_cell, "games_accepted") in (None, playoff_accepted))
                ),
                # source_artifacts_verified / output_row_counts_match_artifacts are
                # computed for real after the write loop below (#499) - never literals.
            }
            failed = {
                key: value
                for key, value in derivation_checks.items()
                if value is not True and not (key == "playoff_rows" and value == 0)
            }
            if failed:
                raise ValueError(f"Regular-season derivation checks failed: {failed}")

            artifacts: list[dict[str, object]] = []
            for name in OUTPUT_TABLES:
                path = output_dir / f"{name}.parquet"
                connection.execute(
                    f"COPY (SELECT * FROM out_{name} ORDER BY {ORDER[name]}) TO ? "
                    "(FORMAT PARQUET, COMPRESSION ZSTD)",
                    [str(path)],
                )
                written_count = _scalar_int(
                    connection, "SELECT count(*) FROM read_parquet(?)", [str(path)]
                )
                if written_count != out_counts[name]:
                    raise ValueError(
                        f"Written table {name} has {written_count} rows, "
                        f"expected {out_counts[name]}"
                    )
                if name == "score_reconciliation":
                    written_playoffs = _scalar_int(
                        connection,
                        "SELECT count(*) FROM read_parquet(?) s "
                        "JOIN playoff_games p ON p.game_id = s.game_id",
                        [str(path)],
                    )
                else:
                    written_playoffs = _scalar_int(
                        connection,
                        "SELECT count(*) FROM read_parquet(?) WHERE season_type = 'playoffs'",
                        [str(path)],
                    )
                if written_playoffs:
                    raise ValueError(f"Written table {name} has playoff rows: {written_playoffs}")
                artifacts.append(
                    {
                        "filename": path.name,
                        "sha256": sha256_file(path),
                        "size_bytes": path.stat().st_size,
                        "row_count": written_count,
                    }
                )
            # Computed post-write checks (#499): source inputs verified by digest/size/count
            # above; written artifacts re-verified against the filesystem now they exist.
            derivation_checks["source_artifacts_verified"] = bool(source_verified)
            derivation_checks["output_row_counts_match_artifacts"] = bool(
                all(
                    int(str(a["row_count"])) == out_counts[Path(str(a["filename"])).stem]
                    and sha256_file(output_dir / str(a["filename"])) == a["sha256"]
                    and (output_dir / str(a["filename"])).stat().st_size == a["size_bytes"]
                    for a in artifacts
                )
            )
            failed_post = {
                key: value
                for key, value in derivation_checks.items()
                if value is not True and not (key == "playoff_rows" and value == 0)
            }
            if failed_post:
                raise ValueError(f"Regular-season derivation checks failed: {failed_post}")
        shutil.rmtree(staging, ignore_errors=True)

        identity: dict[str, object] = {
            "cohort": COHORT,
            "label": resolved_label,
            "season_types": ["regular"],
            "source_manifest_sha256": source_manifest_sha256,
            "pilot_manifest_sha256": pilot_manifest_sha256,
            "output_artifacts": artifacts,
        }
        build_id = sha256(
            json.dumps(identity, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        manifest: dict[str, object] = {
            "schema_version": 1,
            "cohort": COHORT,
            "issue": 490,
            "variant": "canonical",
            "label": resolved_label,
            "season_start_year": season,
            "season_types": ["regular"],
            "source_row_set": source_rows_dir.name,
            "source_manifest_sha256": source_manifest_sha256,
            "source_build_id": source_build_id,
            "pilot_build": pilot_dir.name,
            "pilot_manifest_sha256": pilot_manifest_sha256,
            "pilot_input_tables": pilot_input_tables,
            "evidence_tier": evidence_tier,
            "code_commit": code_commit,
            "generated_at": when,
            "source_identity_violations": source_identity,
            "derivation_checks": derivation_checks,
            "excluded_playoffs": {
                "expected_games": playoff_expected,
                "accepted_games": playoff_accepted,
                "quarantined_games": quarantined_playoffs,
                "rows_by_table": {name: source_playoffs[name] for name in OUTPUT_TABLES},
                "reason": EXCLUDED_REASON,
            },
            "coverage": {
                "regular": _coverage(regular_expected, regular_accepted),
                "playoffs": _coverage(playoff_expected, playoff_accepted, playoffs=True),
            },
            "row_counts": {name: out_counts[name] for name in OUTPUT_TABLES},
            "output_artifacts": artifacts,
            "build_id": build_id,
        }
        write_json(output_dir / "manifest.json", manifest)
    except BaseException:
        shutil.rmtree(output_dir, ignore_errors=True)
        raise
    return manifest


def main(argv: list[str] | None = None) -> int:
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("source_rows_dir", type=Path, help="canonical both-season-types row set")
    cli.add_argument("output_dir", type=Path, help="new directory for the regular-season row set")
    cli.add_argument("--pilot-dir", required=True, type=Path, help="pilot build behind the source")
    cli.add_argument(
        "--label", help="season label, e.g. 2003-04 (derived from the source if omitted)"
    )
    cli.add_argument("--code-commit", required=True, help="full Git commit for the derivation")
    cli.add_argument(
        "--snapshot-dir", type=Path, help="pinned snapshot named by the pilot manifest"
    )
    args = cli.parse_args(argv)
    manifest = derive_regular_rows(
        args.source_rows_dir,
        args.pilot_dir,
        args.snapshot_dir,
        args.output_dir,
        args.code_commit,
        label=args.label,
    )
    print(
        json.dumps(
            {
                "build_id": manifest["build_id"],
                "label": manifest["label"],
                "row_counts": manifest["row_counts"],
                "output_artifacts": manifest["output_artifacts"],
            },
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
