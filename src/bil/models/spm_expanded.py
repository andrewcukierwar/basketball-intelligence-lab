"""Audit #168 parents and freeze chronological #169 models without scoring outcomes."""

from __future__ import annotations

import argparse
import json
from collections import Counter
from datetime import date, timedelta
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from typing import Any

import numpy as np

from bil.data.pilot_sources import sha256_file, write_json
from bil.features.box import Appearance
from bil.features.skill_bundle import SkillBundle, check_bundle, fit_bundle, rows_digest
from bil.features.skill_snapshot import SkillParams
from bil.models.expected_impact_outer import ADDENDUM, outer_logs, parse_config
from bil.models.rapm.baseline import _peak_memory_mib
from bil.models.rapm.expanded_inputs import COHORTS
from bil.models.rapm.expanded_targets import ORIGIN_CUTOFFS
from bil.models.rapm.modern_receipts import ORIGINS, _registration, audit
from bil.models.rapm.multiseason import REPO_ROOT, _versions
from bil.models.rapm.targets import VERIFICATION_GROUP, verify_protocol
from bil.models.spm_build import (
    Label,
    Labels,
    Opening,
    checked_file,
    checked_log_snapshot,
    fit_models,
    model_records,
    opening,
    read_json,
)
from bil.models.spm_skills import BUNDLE_SEASONS, FIT_CANDIDATES, skills_opening
from bil.models.spm_skills import fit_origin as fit_skills

VERSION = "issue-169-v1"
PROTOCOL = "docs/research/expanded-spm-protocol.md"
INDEX = "docs/research/expanded-rapm-modern-receipts-v1.json"
INDEX_SHA = "87b3858d2a4bf21ba35364d307f49804104324e1cb73bddee343fdc2b7af03f6"
SKILLS_MANIFEST = "6d988c3af63c0034674e50824221de030bf64729928c6f93044a8c96bc91c697"
SKILLS_RUN = "issue-148-v1"
MIN_RELIABILITY = 0.40
SIDES = ("offense", "defense")
ARMS = (*COHORTS, "relabel_10")
SKILLS_DAY_POLICY = "docs/research/expanded-spm-skills-day-policy.md"
CLOCK_COLLISION_SHA = "0d7af5c7ed306ac067142234a5e15ca612c6c8688951da54f5e24fa676147b33"
INITIAL_SKILLS_COMMIT = "006fcfdd79849e3b76f796c9f433ecba688f1063"
INITIAL_SKILLS_PINS = {
    2004: "c46d55dcae90e6b12d60be1b9367822a6caa55c52570fa429d1e1c92ad2fdf2f",
    2005: "3f8979e44d0edad6fcfaa52beece0cec9bc05316f3f89b0d993083ff63325554",
    2006: "1cc601415a37ca9d7972f65a50a7714524ff243519e2d0189578efcc42b8aece",
    2007: "4ec62480c74bbd52af8f564cd34372d75b2a2d974dd7cbef4769657114202d73",
}
ADDITIONAL_BOX = {
    2001: ("batch4-v1", "d61880578b1ce250a29675cd882c20a8a7df7d52fbdafefdb13ba303dd8f9f1b"),
    2002: ("issue-105-v1", "65701c01a02511206e7abc891cfa6224dd355026fa62f6d4145b9e393b9ab3dc"),
    2003: ("batch4-v1", "29862638d43af10864999aacf9e49643ec0054fc1db81ae47a6b218c4f5295e4"),
    2011: ("issue-111-v1", "95d8807a2d100666a9823f7d9e7fa2a8b1ef80ce3045da492b2a3960eb9c3c28"),
    2013: ("issue-98-v1", "bdb502a3d09aa28b25c06d2dee29312cb60fe18cb4986e1d5126f351174de1fa"),
    2017: ("issue-25-v1", "b7df4c826d425723db81de1af117fb3cd533d0c7df68e1612b59fd81bcd9fc60"),
}


def parent_index(data: Path, repo: Path = REPO_ROOT) -> tuple[Path, dict[str, Any]]:
    index: dict[str, Any] = read_json(checked_file(repo / INDEX, INDEX_SHA))
    return data / Path(index["artifact_tree"]).relative_to("data"), index


def reliability_screen(fits: Path, index: dict[str, Any]) -> set[int]:
    final = index["origins"]["2022"]
    dropped = set()
    for arm, entry in index["final_diagnostics"].items():
        report = read_json(
            checked_file(
                fits / "final-diagnostics" / f"{arm}.json", entry["split_half_report_sha256"]
            )
        )
        if (
            report["origin"] != 2022
            or report["arm"] != arm
            or report["manifest_sha256"] != final["arms"][arm]["manifest_sha256"]
            or report["fit_audit_sha256"] != final["fit_audit_sha256"]
            or report["registration_sha256"] != index["registration_sha256"]
            or report["protocol"]["head_commit"] != index["diagnostic_commit"]
            or report["protocol"]["sha256"] != index["protocol_sha256"]
            or set(entry["season_reliability"]) != set(final["arms"][arm]["labels"])
            or any(solve["stop"] not in (0, 1, 2, 4, 5) for solve in report["solver"])
        ):
            raise ValueError(f"{arm} final reliability lineage disagrees")
        for year, by_side in entry["season_reliability"].items():
            for side in SIDES:
                values = by_side[side]
                if values != report["reliability"][f"{side}|season:{year}"]:
                    raise ValueError(f"{arm}/{year}/{side} reliability differs")
                reliability = values["spearman_brown"]
                if (
                    reliability is None
                    or not np.isfinite(reliability)
                    or reliability < MIN_RELIABILITY
                ):
                    dropped.add(int(year))
    return dropped


def audit_origin(fits: Path, index: dict[str, Any], origin: int, repo: Path) -> dict[str, Any]:
    root = fits / str(origin)
    entry: dict[str, Any] = index["origins"][str(origin)]
    saved = read_json(checked_file(root / "audit.json", entry["fit_audit_sha256"]))
    verified, _, _ = audit(root, origin, repo)
    if verified != saved:
        raise ValueError(f"{origin} fit audit no longer reproduces")
    for arm, item in entry["arms"].items():
        check = {
            key: value for key, value in item.items() if key not in ("seconds", "peak_rss_mib")
        }
        if any(verified["arms"][arm][key] != value for key, value in check.items()):
            raise ValueError(f"{origin}/{arm} differs from the pinned consumption index")
    return entry


def audit_all(data: Path, repo: Path = REPO_ROOT) -> dict[str, Any]:
    fits, index = parent_index(data, repo)
    dropped = reliability_screen(fits, index)
    origins = {}
    for origin in ORIGINS:
        entry = audit_origin(fits, index, origin, repo)
        origins[str(origin)] = {
            arm: sum(row["players"] for row in item["labels"].values())
            for arm, item in entry["arms"].items()
        }
    return {
        "index_sha256": INDEX_SHA,
        "dropped_by_reliability": sorted(dropped),
        "checkpoint_label_rows": origins,
        "min_reliability": min(
            pair["spearman_brown"]
            for arm in index["final_diagnostics"].values()
            for season in arm["season_reliability"].values()
            for pair in season.values()
            if pair["spearman_brown"] is not None
        ),
    }


def _boxes(
    data: Path, season: int, records: dict[int, Any], repo: Path
) -> tuple[list[Appearance], dict[str, Any]]:
    raw = data / "raw"
    if season in records:
        record = records[season]
        directory = raw / record["label"] / record["box_snapshot"]
        rows, pin = checked_log_snapshot(directory, season, record["box_snapshot_sha256"])
        if pin["assets"] != record["box_artifact_sha256"]:
            raise ValueError("box bytes do not match the #161 registration")
        return rows, pin
    if season in ADDITIONAL_BOX:
        name, digest = ADDITIONAL_BOX[season]
        return checked_log_snapshot(
            raw / f"{season}-{(season + 1) % 100:02d}" / name, season, digest
        )
    if season not in (2023, 2024):
        raise ValueError(f"no box pin for season {season}")
    config = parse_config((repo / ADDENDUM.relative_to(REPO_ROOT)).read_text())
    return outer_logs(raw, season, config["box_logs"][str(season)])


def _label_table(directory: Path, year: int, record: dict[str, Any]) -> Labels:
    path = checked_file(directory / f"labels-{year}.npz", record["file_sha256"])
    with np.load(path, allow_pickle=False) as table:
        ids = table["player_id"]
        return {
            (year, int(pid)): Label(
                (float(o), float(d)), (float(n), float(m)), record["forward_support"]
            )
            for pid, o, d, n, m in zip(
                ids,
                table["offense"],
                table["defense"],
                table["offense_possessions"],
                table["defense_possessions"],
                strict=True,
            )
        }


def _bundle_from_record(record: dict[str, Any]) -> SkillBundle:
    return SkillBundle(
        **{
            **record,
            "outcomes_through": date.fromisoformat(record["outcomes_through"]),
            "fit_cutoff": date.fromisoformat(record["fit_cutoff"]),
            "history_seasons": tuple(record["history_seasons"]),
            "params": {key: SkillParams(**value) for key, value in record["params"].items()},
        }
    )


def bundle_inputs(
    data: Path,
    year: int,
    logs: dict[int, list[Appearance]],
    pins: dict[str, Any],
    historical: Path,
) -> SkillBundle:
    parents = {str(s): pins[str(s)]["snapshot_sha256"] for s in range(year - 3, year)}
    history = [row for s in range(year - 3, year) for row in logs[s]]
    if year in BUNDLE_SEASONS:
        source = data / "processed/expected_impact" / SKILLS_RUN
        manifest = read_json(checked_file(source / "manifest.json", SKILLS_MANIFEST))
        record = read_json(
            checked_file(source / "bundles.json", manifest["outputs"]["bundles.json"])
        )
        bundle = _bundle_from_record(record[str(year)])
    else:
        bundle = _bundle_from_record(read_json(historical / f"{year}.json")["bundle"])
    check_bundle(bundle, bundle.fit_cutoff, year)
    if bundle.source_pins != parents or bundle.source_view != rows_digest(history):
        raise ValueError(f"{year} Skills parent bytes differ from the fitted history")
    return bundle


def _skills_day_view(rows: list[Appearance]) -> tuple[list[Appearance], dict[str, Any]]:
    counts = Counter((row.player_id, row.game_date) for row in rows)
    collisions = {key for key, count in counts.items() if count > 1}
    removed = sorted(row.key for row in rows if (row.player_id, row.game_date) in collisions)
    digest = sha256("".join(f"{key}\n" for key in removed).encode()).hexdigest()
    if removed and (len(removed) != 2 or digest != CLOCK_COLLISION_SHA):
        raise ValueError("unregistered Skills player-date ambiguity")
    return (
        [row for row in rows if (row.player_id, row.game_date) not in collisions],
        {"excluded_appearances": len(removed), "excluded_keys_sha256": digest},
    )


def _check_historical_parent(
    year: int, path: Path, freeze: dict[str, Any], policy: dict[str, Any] | None
) -> None:
    value = read_json(path)
    prior = value["protocol"]
    if prior == freeze and value.get("skills_day_policy") == policy:
        return
    if (
        policy is not None
        and year in INITIAL_SKILLS_PINS
        and prior["head_commit"] == INITIAL_SKILLS_COMMIT
        and prior["sha256"] == freeze["sha256"]
        and sha256_file(path) == INITIAL_SKILLS_PINS[year]
    ):
        return
    raise ValueError("historical Skills parent has a different checked freeze")


def generate_bundle(
    data: Path,
    output: Path,
    year: int,
    protocol_sha: str,
    repo: Path,
    skills_policy_sha: str | None = None,
) -> str:
    freeze = verify_protocol(repo / PROTOCOL, protocol_sha, repo)
    policy = (
        verify_protocol(repo / SKILLS_DAY_POLICY, skills_policy_sha, repo)
        if skills_policy_sha
        else None
    )
    if output.exists():
        raise FileExistsError(output)
    registration = _registration(repo)
    records = {record["year"]: record for record in registration["seasons"]}
    if year in BUNDLE_SEASONS or year not in records:
        raise ValueError("historical Skills bundle is outside this registration")
    history = []
    pins = {}
    for parent in range(year - 3, year):
        box, pin = _boxes(data, parent, records, repo)
        history.extend(box)
        pins[str(parent)] = pin["snapshot_sha256"]
    started = perf_counter()
    view: dict[str, Any] = {}
    if policy is not None:
        history, view = _skills_day_view(history)
    bundle = fit_bundle(history, year, source_pins=pins)
    check_bundle(bundle, date.fromisoformat(records[year]["first_played_date"]), year)
    output.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".skills-parent-", dir=output.parent) as temporary:
        stage = Path(temporary) / "parent.json"
        write_json(
            stage,
            {
                "bundle": bundle.record(),
                "protocol": freeze,
                "skills_day_policy": policy,
                "skills_day_view": view,
                "seconds": perf_counter() - started,
                "peak_rss_mib": _peak_memory_mib(),
                "versions": _versions(),
            },
        )
        stage.rename(output)
    return sha256_file(output)


def _freeze_opening(path: Path, prediction: Opening) -> None:
    arrays: dict[str, Any] = {
        "players": prediction.players,
        "minutes": prediction.minutes,
        "volume": prediction.volume,
    }
    for kind, values in (
        ("prior", prediction.predictions),
        ("fallback", prediction.fallback),
        ("uses_fallback", prediction.uses_fallback),
    ):
        arrays.update({f"{kind}_{name}": value for name, value in values.items()})
    np.savez_compressed(path, **arrays)


def build(
    data: Path,
    output: Path,
    origin: int,
    protocol_sha: str,
    repo: Path = REPO_ROOT,
    *,
    mode: str = "raw",
    historical: Path | None = None,
    skills_policy_sha: str | None = None,
) -> dict[str, Any]:
    if (
        origin not in ORIGINS
        or mode not in ("raw", "skills")
        or (mode == "skills" and historical is None)
    ):
        raise ValueError("unsupported #169 fit stage")
    freeze = verify_protocol(repo / PROTOCOL, protocol_sha, repo)
    policy = (
        verify_protocol(repo / SKILLS_DAY_POLICY, skills_policy_sha, repo)
        if skills_policy_sha
        else None
    )
    if output.exists():
        raise FileExistsError(output)
    started = perf_counter()
    fits, index = parent_index(data, repo)
    dropped = reliability_screen(fits, index) if origin == ORIGINS[-1] else set()
    entry = audit_origin(fits, index, origin, repo)
    records = {record["year"]: record for record in _registration(repo)["seasons"]}
    cutoff = ORIGIN_CUTOFFS[origin]
    calendar = {
        y: (
            date.fromisoformat(r["first_played_date"]),
            date.fromisoformat(r["close_cutoff_exclusive"]) - timedelta(days=1),
        )
        for y, r in records.items()
    }
    seasons_by_arm = {
        arm: sorted(int(y) for y in entry["arms"][arm]["labels"] if int(y) not in dropped)
        for arm in COHORTS
    }
    seasons_by_arm["relabel_10"] = seasons_by_arm["matched_10"]
    all_seasons = sorted({s for years in seasons_by_arm.values() for s in years})
    if any(calendar[y][1] >= cutoff for y in all_seasons):
        raise ValueError("year-close feature history follows the fit origin")
    opening_year = origin + 1 if origin < ORIGINS[-1] else None
    if opening_year and cutoff > calendar[opening_year][0]:
        raise ValueError("SPM origin follows its evaluation opening")
    years = set(all_seasons)
    if opening_year:
        years.add(origin)
    logs: dict[int, list[Appearance]] = {}
    pins: dict[str, Any] = {}
    bundles = {}
    bundle_pins = {}
    if mode == "skills":
        needed = {*years, *([opening_year] if opening_year else [])}
        years.update(parent for y in needed for parent in range(y - 3, y))
    for year in sorted(years):
        logs[year], pins[str(year)] = _boxes(data, year, records, repo)
    clock_exclusions = {}
    if mode == "skills":
        assert historical is not None
        if policy is not None:
            for year in logs:
                logs[year], clock_exclusions[str(year)] = _skills_day_view(logs[year])
        for year in sorted(needed):
            bundles[year] = bundle_inputs(data, year, logs, pins, historical)
            if year not in BUNDLE_SEASONS:
                parent = historical / f"{year}.json"
                _check_historical_parent(year, parent, freeze, policy)
                bundle_pins[str(year)] = sha256_file(parent)
    else:
        for year in all_seasons:
            # In each labeled season only its own final registered appearance window is eligible.
            logs[year] = [row for row in logs[year] if row.game_date <= calendar[year][1]]
    metadata = {}
    output.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".spm-expanded-", dir=output.parent) as temporary:
        stage = Path(temporary) / "fit"
        stage.mkdir()
        for arm, seasons in seasons_by_arm.items():
            parent_arm = "expanded_15" if arm == "relabel_10" else arm
            parent = entry["arms"][parent_arm]
            labels: Labels = {}
            for year in seasons:
                labels.update(
                    _label_table(fits / str(origin) / parent_arm, year, parent["labels"][str(year)])
                )
            target = {
                "input_digest": parent["input_digest"],
                "label_digests": {
                    str(y): parent["labels"][str(y)]["label_sha256"] for y in seasons
                },
                "cutoff": cutoff.isoformat(),
                "seasons": seasons,
            }
            if mode == "raw":
                groups = {
                    year: (
                        "2004-11" if year <= 2010 else "2012-17" if year <= 2016 else "2018-23",
                        VERIFICATION_GROUP.get(year, "no_livedata_no_datanba"),
                    )
                    for year in seasons
                }
                models, coverage = fit_models(
                    labels, seasons, logs, cutoff, FIT_CANDIDATES, season_groups=groups
                )
                fit = model_records(models, f"{arm}@{cutoff}", target, coverage, pins)
            else:
                models, fit = fit_skills(
                    labels,
                    target,
                    calendar,
                    logs,
                    bundles,
                    pins,
                    allowed_seasons=all_seasons,
                    reference=arm,
                    version=VERSION,
                )
            write_json(stage / f"{arm}.json", fit)
            if opening_year:
                day = calendar[opening_year][0]
                start = (
                    opening(opening_year, day, logs[origin], models)
                    if mode == "raw"
                    else skills_opening(
                        opening_year, day, {**logs, opening_year: []}, bundles[opening_year], models
                    )
                )
                _freeze_opening(stage / f"{arm}-opening.npz", start)
            metadata[arm] = {
                "fit_id": fit["fit_id"],
                "parent_arm": parent_arm,
                "parent_manifest_sha256": parent["manifest_sha256"],
                "training_rows": sum(x["joined_training_rows"] for x in fit["coverage"].values()),
                "season_rows": {y: x["joined_training_rows"] for y, x in fit["coverage"].items()},
            }
        manifest = {
            "version": VERSION,
            "mode": mode,
            "origin": origin,
            "cutoff": cutoff.isoformat(),
            "protocol": freeze,
            "opening_year": opening_year,
            "opening_day": calendar[opening_year][0].isoformat() if opening_year else None,
            "input_index_sha256": INDEX_SHA,
            "fit_audit_sha256": entry["fit_audit_sha256"],
            "box_parents": pins,
            "historical_skills_sha256": bundle_pins,
            "skills_ids": {str(y): bundle.fit_id for y, bundle in bundles.items()},
            "skills_day_policy": policy,
            "skills_day_exclusions": clock_exclusions,
            "reliability_drop": sorted(dropped),
            "reliability_scope": "fit_at_final_origin" if origin == ORIGINS[-1] else "report_only",
            "arms": metadata,
            "versions": _versions(),
            "seconds": perf_counter() - started,
            "peak_rss_mib": _peak_memory_mib(),
            "outputs": {path.name: sha256_file(path) for path in sorted(stage.iterdir())},
        }
        write_json(stage / "manifest.json", manifest)
        stage.rename(output)
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("audit")
    check.add_argument("data", type=Path)
    bundle = commands.add_parser("bundle")
    fit = commands.add_parser("fit")
    for command in (bundle, fit):
        command.add_argument("data", type=Path)
        command.add_argument("output", type=Path)
        command.add_argument("year", type=int)
        command.add_argument("--protocol-sha256", required=True)
        command.add_argument("--skills-policy-sha256")
    fit.add_argument("--mode", choices=("raw", "skills"), default="raw")
    fit.add_argument("--historical", type=Path)
    args = parser.parse_args()
    if args.command == "audit":
        report = audit_all(args.data)
    elif args.command == "bundle":
        report = {
            "sha256": generate_bundle(
                args.data,
                args.output,
                args.year,
                args.protocol_sha256,
                REPO_ROOT,
                args.skills_policy_sha256,
            )
        }
    else:
        result = build(
            args.data,
            args.output,
            args.year,
            args.protocol_sha256,
            mode=args.mode,
            historical=args.historical,
            skills_policy_sha=args.skills_policy_sha256,
        )
        report = {
            "manifest_sha256": sha256_file(args.output / "manifest.json"),
            "training_rows": {arm: item["training_rows"] for arm, item in result["arms"].items()},
        }
    print(json.dumps(report, sort_keys=True, allow_nan=False))


if __name__ == "__main__":
    main()
