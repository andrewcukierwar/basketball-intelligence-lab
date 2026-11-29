"""Emit aggregate RAPM input support for #215 without fitting or scoring outcomes."""

from __future__ import annotations

import argparse
import json
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import numpy as np

from bil.features.box_build import PLAYER_LOG, TEAM_LOG
from bil.models.expected_impact import FINAL_SPM_FIT, SPM_FITS, SPM_MANIFEST, SPM_RUN
from bil.models.expected_impact_outer import ADDENDUM, parse_config
from bil.models.rapm import expanded_inputs, regular_inputs
from bil.models.rapm.multiseason import REPO_ROOT, SeasonLoad, load_season
from bil.models.spm_build import LOG_PINS, checked_file, read_json

EVALUATION = (2021, 2022, 2023, 2024)


def scoped_seasons(data: Path, temp: Path) -> dict[int, dict[str, Any]]:
    expanded = read_json(
        checked_file(
            REPO_ROOT / "docs/research/expanded-rapm-cohort-v1.json",
            expanded_inputs.REGISTRATION_SHA256,
        )
    )
    regular = read_json(
        checked_file(regular_inputs.REGISTRATION, regular_inputs.REGISTRATION_SHA256)
    )
    records = {record["year"]: record for record in (*expanded["seasons"], *regular["seasons"])}
    audit = {}
    for year, record in sorted(records.items()):
        season = expanded_inputs._load_registered_season(
            data, temp, record, include_model_points=False
        )
        if year in regular_inputs.COHORTS["regular_19_history"]:
            season = regular_inputs._regular_only(season, record)
        audit[year] = season_audit(season, record["excluded_control_keys_sha256"])
    for year in (2023, 2024):
        season = load_season(
            data / "processed",
            year,
            (year,),
            temp,
            include_stream_revision=True,
            include_model_points=False,
        )
        processed = data / "processed" / season.pin.label
        pilot = processed / season.pin.pilot_build
        assets = read_json(pilot / "manifest.json")["output_artifacts"]
        possession_pin = next(x["sha256"] for x in assets if x["filename"] == "possession.parquet")
        checked_file(pilot / "possession.parquet", possession_pin)
        model = processed / season.pin.row_set / "model_row.parquet"
        excluded = expanded_inputs._excluded_control_keys(pilot, model)
        digest = regular_inputs._digest(excluded)
        season.data = expanded_inputs._exclude(season.data, excluded, len(excluded), digest)
        audit[year] = season_audit(season, digest)
    return audit


def season_audit(season: SeasonLoad, exclusions: str) -> dict[str, Any]:
    days = season.data["game_date"].astype("datetime64[D]")
    types = season.data["season_type"]
    if np.any(np.isnat(days)) or np.any(days >= np.datetime64("2025-07-01")):
        raise ValueError(f"out-of-scope played date in {season.pin.label}")
    by_role = {}
    for role in ("regular", "playoffs"):
        selected = types == role
        unique_days, counts = np.unique(days[selected], return_counts=True)
        by_role[role] = {
            "games": int(np.unique(season.data["game_id"][selected]).size),
            "rows": int(counts.sum()),
            "days": dict(zip(unique_days.astype(str).tolist(), counts.tolist(), strict=True)),
        }
    return {
        "row_manifest_sha256": season.pin.row_manifest_sha256,
        "pilot_manifest_sha256": season.pin.pilot_manifest_sha256,
        "excluded_control_keys_sha256": exclusions,
        **by_role,
    }


def verify_priors(data: Path) -> tuple[dict[int, str], dict[int, Any]]:
    fits = data / "processed" / "spm" / SPM_RUN
    manifest = read_json(checked_file(fits / "manifest.json", SPM_MANIFEST))
    anchors = parse_config(ADDENDUM.read_text(encoding="utf-8"))
    fit_digests = {}
    for year in EVALUATION:
        name = SPM_FITS.get(year, FINAL_SPM_FIT)
        digest = manifest["outputs"][name]
        fit = read_json(checked_file(fits / name, digest))
        origin = date.fromisoformat(fit["origin"].split("@", 1)[1])
        if origin >= date(year, 10, 1) or (year >= 2023 and digest != anchors["spm_fit_sha256"]):
            raise ValueError(f"wrong frozen SPM fit at {year}")
        fit_digests[year] = digest

    box_digests = {}
    for year in range(2020, 2025):
        if year <= 2022:
            snapshot, digest = LOG_PINS[year]
        else:
            pin = anchors["box_logs"][str(year)]
            snapshot, digest = pin["snapshot"], pin["sha256"]
        directory = data / "raw" / f"{year}-{(year + 1) % 100:02d}" / snapshot
        box = read_json(checked_file(directory / "snapshot.json", digest))
        assets = {asset["name"]: asset["sha256"] for asset in box["artifacts"]}
        for name in (PLAYER_LOG, TEAM_LOG):
            checked_file(directory / name, assets[name])
        box_digests[year] = {"snapshot": snapshot, "snapshot_sha256": digest}
    return fit_digests, box_digests


def origin_audit(seasons: dict[int, dict[str, Any]]) -> dict[str, Any]:
    sensitivity = set(regular_inputs.COHORTS["regular_19_history"]) | {2012}
    primary_days: list[str] = []
    primary_counts: list[int] = []
    for year in sorted(set(seasons) - sensitivity):
        for role in ("regular", "playoffs"):
            day_counts = seasons[year][role]["days"]
            primary_days.extend(day_counts)
            primary_counts.extend(day_counts.values())
    dates = np.asarray(primary_days, dtype="datetime64[D]")
    counts = np.asarray(primary_counts)
    origins = {}
    for year in EVALUATION:
        playoff_start = min(seasons[year]["playoffs"]["days"])
        for block, cutoff in (
            ("R1", date(year, 10, 1).isoformat()),
            ("R2", date(year, 12, 1).isoformat()),
            ("R3", date(year + 1, 2, 1).isoformat()),
            ("R4", date(year + 1, 4, 1).isoformat()),
            ("P", playoff_start),
        ):
            age = (np.datetime64(cutoff) - dates).astype(int)
            past = age > 0
            shortlist = {f"w{n}": int(counts[past & (age <= 365 * n)].sum()) for n in (2, 3, 5)}
            beyond_w5 = age[past] > 1825
            tail = {}
            for half_life in (365, 730):
                weighted = counts[past] * 0.5 ** (age[past] / half_life)
                tail[str(half_life)] = round(float(weighted[beyond_w5].sum() / weighted.sum()), 8)
            origins[f"{year}-{block}"] = {
                "cutoff": cutoff,
                "career": int(counts[past].sum()),
                **shortlist,
                "career_weight_share_older_than_w5": tail,
            }
    return origins


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data", type=Path)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="rapm-history-audit-") as temporary:
        seasons = scoped_seasons(args.data, Path(temporary))
    prior, box = verify_priors(args.data)
    origins = origin_audit(seasons)
    for season in seasons.values():
        for role in ("regular", "playoffs"):
            del season[role]["days"]
    print(json.dumps({"seasons": seasons, "origins": origins, "spm": prior, "box": box}, indent=2))


if __name__ == "__main__":
    main()
