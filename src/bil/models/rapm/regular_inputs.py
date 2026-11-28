"""Register and load the #162 regular-season-only sensitivity cohort (ADR-0045).

The four near-threshold seasons (2002–03, 2003–04, 2011–12 and 2013–14) each fall one playoff
game short of the ADR-0022 floor. ADR-0045 lets a separately registered experimental cohort add
their fully reconciled regular-season games while excluding their playoffs. This module does not
change canonical eligibility, the #161 registration or its loader. It reuses that loader's
verification for each added season, keeps only regular-season rows, and checks every count
against ``docs/research/regular-season-sensitivity-v1.json``.

    python -m bil.models.rapm.regular_inputs register data OUT.json   # write a registration
    python -m bil.models.rapm.regular_inputs verify data --cohort regular_18   # input-only run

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
from bil.data.pilot_sources import sha256_file
from bil.models.rapm import expanded_inputs
from bil.models.rapm.expanded_inputs import (
    _excluded_control_keys,
    _load_registered_season,
)
from bil.models.rapm.multiseason import REPO_ROOT, SeasonLoad, SeasonPin, load_season

REGISTRATION = REPO_ROOT / "docs/research/regular-season-sensitivity-v1.json"
REGISTRATION_SHA256 = "69d97b00105eb5a7c5083ef3563c4e795b9cb9912f86a7e1e530578313a6fef9"
REFERENCE = "expanded_15"  # the matched frozen #161 reference arm
# Added seasons: (label, year, pilot build, row set, pilot snapshot).
ADDITIONS = (
    ("2002-03", 2002, "issue-53-two-rules-v1", "issue-162-rows-v1", "issue-105-v1"),
    ("2003-04", 2003, "issue-53-two-rules-v1", "issue-162-rows-v1", "batch4-v1"),
    ("2011-12", 2011, "issue-115-v2", "issue-162-rows-v1", "issue-111-v1"),
    ("2013-14", 2013, "issue-115-v2", "issue-162-rows-v1", "issue-98-v1"),
)
# 2002–03 enters only the longer final-RAPM history (ADR-0045), never a target or SPM season.
HISTORY_ONLY = (2002,)
COHORTS = {
    "regular_18": (2003, 2011, 2013),
    "regular_19_history": (2002, 2003, 2011, 2013),
}
EXPOSURE = 250  # possessions per role, the existing training/scoring exposure floor
ROW_ARTIFACTS = (
    "game_reconciliation.parquet",
    "model_row.parquet",
    "possession_disposition.parquet",
    "score_reconciliation.parquet",
)


def _digest(keys: list[tuple[str, int, int]]) -> str:
    serialized = "".join(f"{game},{revision},{seq}\n" for game, revision, seq in keys)
    return sha256(serialized.encode()).hexdigest()


def _season_record(data_root: Path, addition: tuple[str, int, str, str, str]) -> dict[str, Any]:
    label, year, build, row_set, snapshot = addition
    processed, raw = data_root / "processed" / label, data_root / "raw" / label
    pilot, rows, snap = processed / build, processed / row_set, raw / snapshot
    row_manifest = rows / "manifest.json"
    record: dict[str, Any] = {
        "label": label,
        "year": year,
        "season_types": ["regular"],
        "history_only": year in HISTORY_ONLY,
        "pilot_build": build,
        "pilot_manifest_sha256": sha256_file(pilot / "manifest.json"),
        "pilot_snapshot": snapshot,
        "pilot_snapshot_sha256": sha256_file(snap / "snapshot.json"),
        "box_snapshot": snapshot,
        "box_snapshot_sha256": sha256_file(snap / "snapshot.json"),
        "box_artifact_sha256": {
            name: sha256_file(snap / name)
            for name in ("player_game_logs.parquet", "team_game_logs.parquet")
        },
        "row_set": row_set,
        "row_manifest_sha256": sha256_file(row_manifest),
        "row_build_id": json.loads(row_manifest.read_text(encoding="utf-8"))["build_id"],
        "row_artifact_sha256": {name: sha256_file(rows / name) for name in ROW_ARTIFACTS},
    }
    if sha256_file(pilot / "manifest.json") != record["pilot_manifest_sha256"]:
        raise ValueError(f"{label} pilot manifest changed while registering")
    pilot_manifest = json.loads((pilot / "manifest.json").read_text(encoding="utf-8"))
    if pilot_manifest["source_snapshot_sha256"] != record["pilot_snapshot_sha256"]:
        raise ValueError(f"{label} build was not made from snapshot {snapshot}")
    checks = check_build(pilot, snap)
    if any(checks.values()):
        raise ValueError(f"{label} fails hard checks: {checks}")
    record["hard_checks"] = len(checks)
    keys = _excluded_control_keys(pilot, rows / "model_row.parquet")
    record["control_conflicts_modeled"] = len(keys)
    record["excluded_control_keys_sha256"] = _digest(keys)
    with duckdb.connect() as con:
        con.read_parquet(str(rows / "game_reconciliation.parquet")).create_view("g")
        con.read_parquet(str(rows / "possession_disposition.parquet")).create_view("d")
        con.read_parquet(str(rows / "model_row.parquet")).create_view("m")
        con.read_parquet(str(snap / "player_game_logs.parquet")).create_view("box")
        last_game = con.execute("select max(game_date) from g").fetchall()[0][0]
        record["close_cutoff_exclusive"] = str(
            np.datetime64(last_game, "D") + np.timedelta64(1, "D")
        )
        coverage = {}
        for kind in ("regular", "playoffs"):
            accepted, expected = con.execute(
                "select count(*) filter (accepted), count(*) from g where season_type = ?", [kind]
            ).fetchall()[0]
            coverage[kind] = {"accepted_games": accepted, "expected_games": expected}
        regular = "season_type = 'regular'"
        unresolved, possessions = con.execute(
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
        "unresolved_possessions": unresolved,
        "possessions": possessions,
        "unresolved_share": unresolved / possessions,
        "box_minutes_ms": {"accepted_ms": int(accepted_ms), "all_ms": int(all_ms)},
        "box_minutes_retained": accepted_ms / all_ms,
        "on_court_players": exposure[0],
        f"players_with_{EXPOSURE}_each_side": exposure[1],
        "quarantined_games": [list(row) for row in quarantines],
        "quarantines_by_month": dict(sorted(Counter(row[1] for row in quarantines).items())),
        "quarantines_by_reason": dict(sorted(Counter(row[4] for row in quarantines).items())),
        "teams_with_quarantine": len({team for row in quarantines for team in row[2:4]}),
    }
    with TemporaryDirectory(prefix="bil-regular-register-") as temp:
        pin = SeasonPin(
            label, record["row_manifest_sha256"], build, record["pilot_manifest_sha256"], row_set
        )
        loaded = load_season(
            data_root / "processed",
            year,
            (year,),
            Path(temp),
            {year: pin},
            include_stream_revision=True,
        )
        record["timing_audit"] = loaded.audit
        data = expanded_inputs._exclude(
            loaded.data, keys, len(keys), record["excluded_control_keys_sha256"]
        )
        record["usable_rows"] = len(data["game_id"])
        for kind in coverage:
            coverage[kind]["rows"] = loaded.coverage[kind]["eligible_possessions"]
            coverage[kind]["usable_rows"] = int(np.count_nonzero(data["season_type"] == kind))
        record["regular_usable_rows"] = coverage["regular"]["usable_rows"]
    record["coverage"] = coverage
    return record


def register(data_root: Path, output: Path) -> dict[str, Any]:
    """Write the registration for the four additions. Refuses to overwrite."""
    if output.exists():
        raise FileExistsError(output)
    seasons = [_season_record(data_root, addition) for addition in ADDITIONS]
    by_year = {record["year"]: record for record in seasons}
    manifest = {
        "schema_version": 1,
        "cohort_id": "regular-season-sensitivity-issue-162-v1",
        "decision": "ADR-0045",
        "evidence_tier": "retrospective_capture_bound",
        "reference": {
            "registration": "docs/research/expanded-rapm-cohort-v1.json",
            "registration_sha256": expanded_inputs.REGISTRATION_SHA256,
            "cohort": REFERENCE,
        },
        "nested_cohorts": {
            name: {
                "adds": list(years),
                "added_regular_rows": sum(by_year[year]["regular_usable_rows"] for year in years),
            }
            for name, years in COHORTS.items()
        },
        "seasons": seasons,
    }
    output.write_text(json.dumps(manifest, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return manifest


def _regular_only(loaded: SeasonLoad, record: dict[str, Any]) -> SeasonLoad:
    keep = loaded.data["season_type"] == "regular"
    if int(np.count_nonzero(keep)) != record["regular_usable_rows"]:
        raise ValueError(
            f"{record['label']} regular-season row count differs from the registration"
        )
    loaded.data = {name: column[keep] for name, column in loaded.data.items()}
    loaded.coverage["playoffs"] = {"excluded": "ADR-0045 regular-season-only sensitivity"}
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
    """Seasons that may receive target labels. 2002–03 is history only (ADR-0045)."""
    return [item.season for item in loads if item.season not in HISTORY_ONLY]


def load_inputs(
    data_root: Path,
    cohort: str,
    temp: Path,
    *,
    closes_season: int | None = None,
    registration: Path = REGISTRATION,
) -> tuple[SeasonLoad, ...]:
    """The verified #161 reference arm plus the registered regular-season additions.

    With ``closes_season``, only seasons up to and including it are opened, as in #161.
    """
    if cohort not in COHORTS:
        raise ValueError(f"unregistered regular-season cohort: {cohort}")
    if sha256_file(registration) != REGISTRATION_SHA256:
        raise ValueError("regular-season registration differs from the pinned digest")
    manifest = json.loads(registration.read_bytes())
    records = {record["year"]: record for record in manifest["seasons"]}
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
    years = [year for year in COHORTS[cohort] if closes_season is None or year <= closes_season]
    added = tuple(
        _regular_only(_load_registered_season(data_root, temp, records[year]), records[year])
        for year in years
    )
    return tuple(sorted((*reference, *added), key=lambda item: item.season))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0] if __doc__ else None)
    commands = parser.add_subparsers(dest="command", required=True)
    write = commands.add_parser("register", help="write a new registration file")
    write.add_argument("data_root", type=Path)
    write.add_argument("output", type=Path)
    verify = commands.add_parser("verify", help="input-only verification of one cohort")
    verify.add_argument("data_root", type=Path)
    verify.add_argument("--cohort", choices=COHORTS, default="regular_18")
    args = parser.parse_args()
    if args.command == "register":
        manifest = register(args.data_root, args.output)
        print(json.dumps(manifest["nested_cohorts"], sort_keys=True))
        return
    with TemporaryDirectory(prefix="bil-regular-inputs-") as temp:
        loads = load_inputs(args.data_root, args.cohort, Path(temp))
        counts = {str(item.season): len(item.data["game_id"]) for item in loads}
    print(json.dumps({"cohort": args.cohort, "rows": sum(counts.values()), "seasons": counts}))


if __name__ == "__main__":
    main()
