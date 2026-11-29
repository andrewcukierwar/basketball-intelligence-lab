"""Measure final-origin #168 disjoint-game split-half reliability by arm."""

from __future__ import annotations

import argparse
import json
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from typing import Any

import duckdb
import numpy as np
from numpy.typing import NDArray

from bil.models.rapm.baseline import _peak_memory_mib
from bil.models.rapm.expanded_inputs import COHORTS, REGISTRATION_SHA256, _verify_file, load_inputs
from bil.models.rapm.expanded_score import PROTOCOL_SHA
from bil.models.rapm.expanded_targets import ORIGIN_CUTOFFS, PENALTIES
from bil.models.rapm.modern_receipts import _registration, audit
from bil.models.rapm.multiseason import REPO_ROOT, _versions, assemble, split_halves
from bil.models.rapm.targets import (
    ERA,
    PRIMARY_KERNEL,
    VERIFICATION_GROUP,
    HalfPairs,
    compare_labels,
    fit_season,
    labels,
    origin_data,
    reliability_summary,
    split_half_target,
    team_codes,
    verify_protocol,
)

ORIGIN = 2022
ADDED_SEASONS = (2004, 2008, 2009, 2010, 2012, 2014)
ERAS = {
    **ERA,
    **dict.fromkeys(range(2004, 2008), "2004-08"),
    **dict.fromkeys(ADDED_SEASONS[1:-1], "2008-13"),
    **dict.fromkeys(range(2014, 2017), "2014-17"),
}
RETRY_STRATA = ("same_clock_order", "free_throw_miss")


def _retry_games(data_root: Path, record: dict[str, Any]) -> set[str]:
    pilot = data_root / "processed" / record["label"] / record["pilot_build"]
    manifest_path = pilot / "manifest.json"
    _verify_file(manifest_path, record["pilot_manifest_sha256"])
    manifest = json.loads(manifest_path.read_bytes())
    path = pilot / "game_review.parquet"
    digest = next(a["sha256"] for a in manifest["output_artifacts"] if a["filename"] == path.name)
    _verify_file(path, digest)
    games: set[str] = set()
    with duckdb.connect() as conn:
        conn.read_parquet(str(path)).create_view("review")
        for stratum in RETRY_STRATA:
            tagged = conn.execute(
                "select distinct game_id from review where accepted and list_contains(strata, ?)",
                [stratum],
            ).fetchall()
            if len(tagged) != record["verification_strata"].get(stratum, 0):
                raise ValueError(f"{record['label']} {stratum} disagrees with the registration")
            games.update(str(game) for (game,) in tagged)
    return games


def diagnose(
    data_root: Path,
    fit_root: Path,
    audit_pin: str,
    arm: str,
    repo: Path = REPO_ROOT,
) -> dict[str, Any]:
    start = perf_counter()
    research = repo / "docs/research"
    freeze = verify_protocol(research / "expanded-rapm-target-protocol.md", PROTOCOL_SHA, repo)
    audit_path = fit_root / "audit.json"
    _verify_file(audit_path, audit_pin)
    verified, _, _ = audit(fit_root, ORIGIN, repo)
    if json.loads(audit_path.read_bytes()) != verified:
        raise ValueError("current checkpoints differ from the pinned final-origin audit")
    expected = verified["arms"][arm]
    with TemporaryDirectory(prefix="bil-expanded-reliability-") as temp:
        loaded = load_inputs(
            data_root,
            research / "expanded-rapm-cohort-v1.json",
            arm,
            Path(temp),
            closes_season=ORIGIN,
        )
        rows = assemble(loaded)
        teams = team_codes(
            np.concatenate([item.data["offense_team_id"] for item in loaded]), rows.game
        )
        del loaded
    if int(np.max(rows.day)) >= ORIGIN_CUTOFFS[ORIGIN].toordinal():
        raise ValueError("reliability rows cross the final origin cutoff")
    solver: list[dict[str, Any]] = []
    od = origin_data(rows, teams, np.ones(len(rows), dtype=np.bool_), solver, label=arm)
    del rows, teams
    if od.digest != expected["input_digest"]:
        raise ValueError("split halves do not use the audited final-origin inputs")
    halves = split_halves(od.rows, np.arange(len(od.rows), dtype=np.int64))
    if not np.all(halves[0] ^ halves[1]):
        raise ValueError("the game halves must partition all loaded rows")
    half_games = [np.unique(od.rows.game[keep]) for keep in halves]
    if np.intersect1d(half_games[0], half_games[1]).size:
        raise ValueError("split halves share games")

    pairs: dict[int, dict[str, HalfPairs]] = {}
    tables: dict[int, dict[str, NDArray[Any]]] = {}
    registration = _registration(repo)
    seasons = {r["year"]: r for r in registration["seasons"]}
    target_coverage: dict[int, Any] = {}
    for target in od.seasons:
        pairs[target] = split_half_target(od, target, PRIMARY_KERNEL, PENALTIES, halves)
        table_path = fit_root / arm / f"labels-{target}.npz"
        _verify_file(table_path, expected["labels"][str(target)]["file_sha256"])
        with np.load(table_path, allow_pickle=False) as archive:
            tables[target] = {field: archive[field] for field in ("player_id", "teams")}
            eligible = (archive["offense_possessions"] >= 250) & (
                archive["defense_possessions"] >= 250
            )
        record = seasons[target]
        played_days = od.rows.day[od.rows.season == target]
        target_coverage[target] = {
            "season_types": record["coverage"],
            "first_played_date": date.fromordinal(int(played_days.min())).isoformat(),
            "last_played_date": date.fromordinal(int(played_days.max())).isoformat(),
            "last_allowed_date_exclusive": record["close_cutoff_exclusive"],
            "box_appearances": record["box_appearances"],
            "box_minutes_ms": record["box_minutes_ms"],
            "modeled_players_missing_positive_box": record["modeled_players_missing_positive_box"],
            "players_with_250_each_side": int(np.count_nonzero(eligible)),
            "verification_strata_counts": record["verification_strata"],
            "null_features_at_250_exposure": record["null_features_at_250_exposure"],
            **expected["labels"][str(target)],
        }
    if len(solver) != 2 * len(od.seasons) or any(
        fit["stop"] not in (0, 1, 2, 4, 5) for fit in solver
    ):
        raise ValueError("the recorded split-half solves did not all converge")
    if any(
        not np.isfinite(values).all()
        for roles in pairs.values()
        for pair in roles.values()
        for values in (pair.first, pair.second)
    ):
        raise ValueError("split-half labels include nonfinite estimates")
    groups = {**VERIFICATION_GROUP, **dict.fromkeys(ADDED_SEASONS, "no_livedata_no_datanba")}
    retry_groups = {
        year: _retry_games(data_root, seasons[year]) for year in od.seasons if year in ADDED_SEASONS
    }
    ablation: dict[int, Any] = {}
    if retry_groups:
        retries = set().union(*retry_groups.values())
        keep = ~np.isin(
            od.rows.game, [i for i, game in enumerate(od.rows.game_ids) if game in retries]
        )
        for target in od.seasons:
            fit = fit_season(
                od, target, PRIMARY_KERNEL, *PENALTIES, keep=keep, note="no_retry_games"
            )
            table_path = fit_root / arm / f"labels-{target}.npz"
            _verify_file(table_path, expected["labels"][str(target)]["file_sha256"])
            with np.load(table_path, allow_pickle=False) as archive:
                reference = {name: archive[name] for name in archive.files}
            candidate = labels(od, fit, keep)
            if solver[-1]["stop"] not in (0, 1, 2, 4, 5) or any(
                not np.isfinite(values).all() for values in candidate.values()
            ):
                raise ValueError(f"retry ablation for {target} did not converge to finite labels")
            ablation[target] = compare_labels(reference, candidate)
    return {
        "origin": ORIGIN,
        "arm": arm,
        "protocol": freeze,
        "registration_sha256": REGISTRATION_SHA256,
        "fit_audit_sha256": audit_pin,
        "manifest_sha256": expected["manifest_sha256"],
        "input_digest": od.digest,
        "rows_per_half": [int(np.count_nonzero(keep)) for keep in halves],
        "games_per_half": [len(games) for games in half_games],
        "target_coverage": target_coverage,
        "reliability": reliability_summary(pairs, tables, eras=ERAS, verification_groups=groups),
        "retry_ablation": {
            "excluded_games_by_season": {year: len(games) for year, games in retry_groups.items()},
            "label_comparison": ablation,
        },
        "solver": solver,
        "versions": _versions(),
        "seconds": perf_counter() - start,
        "peak_rss_mib": _peak_memory_mib(),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data_root", type=Path)
    parser.add_argument("fit_root", type=Path)
    parser.add_argument("fit_audit_sha256")
    parser.add_argument("arm", choices=COHORTS)
    args = parser.parse_args()
    print(
        json.dumps(
            diagnose(args.data_root, args.fit_root, args.fit_audit_sha256, args.arm),
            sort_keys=True,
            allow_nan=False,
        )
    )


if __name__ == "__main__":
    main()
