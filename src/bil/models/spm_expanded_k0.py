"""Score #169 opening forecasts against the pinned #28 K0 agreement target."""

from __future__ import annotations

import argparse
import json
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np

from bil.models.expected_impact import SPM_MANIFEST, SPM_RUN, spm_fit
from bil.models.rapm.modern_receipts import ORIGINS, _registration
from bil.models.rapm.multiseason import REPO_ROOT
from bil.models.rapm.targets import verify_protocol
from bil.models.spm import FloatArray
from bil.models.spm_build import (
    Opening,
    checked_ages,
    checked_file,
    label_scores,
    label_slice,
    load_labels,
    read_json,
    target_inputs,
)
from bil.models.spm_evaluation import IntArray, clustered_interval, sum_by
from bil.models.spm_expanded import (
    ARMS,
    INDEX_SHA,
    PROTOCOL,
    SKILLS_MANIFEST,
    SKILLS_RUN,
    VERSION,
    _boxes,
    bundle_inputs,
)
from bil.models.spm_skills import FIT_CANDIDATES, skills_opening

CONTRASTS = (
    ("expanded_15:full", "matched_10:full"),
    ("matched_10:full", "matched_5:full"),
    ("conditional_16:full", "expanded_15:full"),
    ("relabel_10:full", "matched_10:full"),
    ("expanded_15:full", "relabel_10:full"),
    ("matched_5:full", "frozen:full"),
    ("expanded_15:full", "expanded_15:zero"),
    ("expanded_15:full", "expanded_15:one_stat"),
)


def fit_inputs(
    root: Path, pin_file: Path, pin_sha: str, mode: str, protocol_sha: str
) -> dict[int, dict[str, Any]]:
    pins = read_json(checked_file(pin_file, pin_sha))
    if set(pins) != set(map(str, ORIGINS)):
        raise ValueError("fit pins must cover all five registered origins")
    result = {}
    producer = None
    for origin in ORIGINS:
        directory = root / str(origin)
        manifest = read_json(checked_file(directory / "manifest.json", pins[str(origin)]))
        opening_year = origin + 1 if origin < ORIGINS[-1] else None
        files = {f"{arm}.json" for arm in ARMS}
        if opening_year:
            files.update(f"{arm}-opening.npz" for arm in ARMS)
        freeze = manifest["protocol"]
        if (
            manifest["origin"] != origin
            or manifest["mode"] != mode
            or manifest["version"] != VERSION
            or manifest["input_index_sha256"] != INDEX_SHA
            or freeze["sha256"] != protocol_sha
            or manifest["opening_year"] != opening_year
            or set(manifest["arms"]) != set(ARMS)
            or set(manifest["outputs"]) != files
        ):
            raise ValueError(f"invalid fit lineage for {origin}/{mode}")
        if producer is None:
            producer = freeze
        elif producer != freeze:
            raise ValueError("fit origins were produced under different freezes")
        for filename, digest in manifest["outputs"].items():
            checked_file(directory / filename, digest)
        result[origin] = manifest
    return result


def _opening(path: Path, year: int, day: date) -> Opening:
    with np.load(path, allow_pickle=False) as table:
        players = table["players"]
        if np.any(players <= 0) or np.any(np.diff(players) <= 0):
            raise ValueError("invalid opening player identities")
        return Opening(
            year,
            day,
            players,
            table["minutes"],
            table["volume"],
            {name: table[f"prior_{name}"] for name in FIT_CANDIDATES},
            {name: table[f"fallback_{name}"] for name in FIT_CANDIDATES},
            {name: table[f"uses_fallback_{name}"] for name in FIT_CANDIDATES},
        )


def _raw_reference(data: Path, year: int, day: date) -> Opening:
    archive = data / "processed/spm" / SPM_RUN
    manifest = read_json(checked_file(archive / "manifest.json", SPM_MANIFEST))
    name = f"contiguous-{year}/opening.npz"
    with np.load(
        checked_file(archive / name, manifest["outputs"][name]), allow_pickle=False
    ) as rows:
        if str(rows["origin"].item()) != day.isoformat():
            raise ValueError("frozen raw opening has a different date")
        sub = [rows["candidates"].tolist().index(name) for name in FIT_CANDIDATES]
        keys = list(FIT_CANDIDATES)
        return Opening(
            year,
            day,
            rows["player_id"],
            rows["minutes"],
            rows["volume"],
            dict(zip(keys, rows["priors"][:, sub].transpose(1, 0, 2), strict=True)),
            dict(zip(keys, rows["fallback_priors"][sub], strict=True)),
            dict(zip(keys, rows["uses_fallback"][:, sub].transpose(1, 0, 2), strict=True)),
        )


def frozen_skills(
    data: Path,
    year: int,
    day: date,
    logs: dict[int, Any],
    pins: dict[str, Any],
) -> Opening:
    root = data / "processed/expected_impact" / SKILLS_RUN
    manifest = read_json(checked_file(root / "manifest.json", SKILLS_MANIFEST))
    fits = read_json(checked_file(root / "fits.json", manifest["outputs"]["fits.json"]))
    selected = [
        fit
        for fit in fits.values()
        if fit["origin"] == f"contiguous@{day}"
        or (
            int(fit["origin"].split("@")[1][:4]) == year
            and max(map(int, fit["coverage"])) == year - 1
        )
    ]
    if len(selected) != 1:
        raise ValueError(f"missing unique frozen Skills fit for {year}")
    models = {name: spm_fit(selected[0], name).pair for name in FIT_CANDIDATES}
    bundle = bundle_inputs(data, year, logs, pins, Path())
    return skills_opening(year, day, {**logs, year: []}, bundle, models)


def comparison(keys: IntArray, errors: dict[str, FloatArray]) -> dict[str, Any]:
    players, cluster_ids = np.unique(keys, return_inverse=True)
    summary = label_slice(errors, np.ones(len(keys), dtype=bool))
    summary["player_seasons"] = summary.pop("players")
    summary["distinct_players"] = len(players)
    paired = {}
    for test, reference in CONTRASTS:
        candidate = errors[test]
        baseline = errors[reference]
        paired[f"{test} minus {reference}"] = [
            {
                "rmse_delta": float(
                    np.sqrt(np.mean(candidate[:, side] ** 2))
                    - np.sqrt(np.mean(baseline[:, side] ** 2))
                ),
                "rmse_interval_95": clustered_interval(
                    [
                        sum_by(
                            cluster_ids,
                            np.column_stack(
                                (
                                    np.ones(len(keys)),
                                    candidate[:, side] ** 2,
                                    baseline[:, side] ** 2,
                                )
                            ),
                            len(players),
                        )
                    ],
                    0,
                    1,
                    rmse=True,
                ),
            }
            for side in range(3)
        ]
    summary["paired"] = paired
    return summary


def run(
    data: Path,
    root: Path,
    pin_file: Path,
    pin_sha: str,
    protocol_sha: str,
    mode: str,
    repo: Path = REPO_ROOT,
) -> dict[str, Any]:
    freeze = verify_protocol(repo / PROTOCOL, protocol_sha, repo)
    fits = fit_inputs(root, pin_file, pin_sha, mode, protocol_sha)
    records = {record["year"]: record for record in _registration(repo)["seasons"]}
    forecasts = {}
    logs = {}
    pins = {}
    # These are private, pinned box features only. No K0 labels have been opened.
    for year in range(2001, 2023):
        logs[year], pins[str(year)] = _boxes(data, year, records, repo)
    for origin in ORIGINS[:-1]:
        info = fits[origin]
        year, day = info["opening_year"], date.fromisoformat(info["opening_day"])
        forecasts[year] = {
            arm: _opening(root / str(origin) / f"{arm}-opening.npz", year, day) for arm in ARMS
        }
        forecasts[year]["frozen"] = (
            _raw_reference(data, year, day)
            if mode == "raw"
            else frozen_skills(data, year, day, logs, pins)
        )
    directory, registration, _, calendar, target_pins = target_inputs(data / "processed")
    target = load_labels(directory / "evaluation_labels.csv", evaluation=True)[
        registration["contiguous"]["outer_seasons_use"]
    ]
    ages, age_pins = checked_ages(data / "raw")
    pooled = []
    results = {}
    for year, openings in forecasts.items():
        summaries: dict[str, Any] = {}
        all_errors = {}
        keys = None
        for arm, prediction in openings.items():
            if prediction.day != calendar[year][0]:
                raise ValueError("opening forecast differs from the frozen K0 date")
            summary, players, errors = label_scores(prediction, target, ages.get(year, {}))
            if keys is not None:
                np.testing.assert_array_equal(keys, players)
            keys = players
            all_errors.update({f"{arm}:{name}": values for name, values in errors.items()})
            summaries[arm] = summary
        assert keys is not None
        experience = np.zeros(len(keys), dtype=np.int64)
        for prior in range(2001, year):
            experienced = {
                int(row.player_id)
                for row in logs[prior]
                if row.minutes_ms > 0 and row.game_date < calendar[year][0]
            }
            experience += np.isin(keys, sorted(experienced))
        result = comparison(keys, all_errors)
        result["seasons_of_observed_history"] = {
            label: label_slice(all_errors, mask)
            for label, mask in (
                ("0", experience == 0),
                ("1_to_3", (experience >= 1) & (experience <= 3)),
                ("4_to_7", (experience >= 4) & (experience <= 7)),
                ("8_plus", experience >= 8),
            )
        }
        result["by_arm"] = summaries
        results[str(year)] = result
        pooled.append((keys, all_errors))
    merged = {name: np.concatenate([e[name] for _, e in pooled]) for name in pooled[0][1]}
    return {
        "evidence": "retrospective_capture_bound",
        "mode": mode,
        "protocol": freeze,
        "fit_pins_sha256": pin_sha,
        "k0_parents": target_pins,
        "age_manifest_sha256": age_pins["manifest_sha256"],
        "experience_first_observed_box_season": 2001,
        "folds": results,
        "pooled": comparison(np.concatenate([keys for keys, _ in pooled]), merged),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data", type=Path)
    parser.add_argument("fits", type=Path)
    parser.add_argument("fit_pins", type=Path)
    parser.add_argument("fit_pins_sha256")
    parser.add_argument("protocol_sha256")
    parser.add_argument("mode", choices=("raw", "skills"))
    args = parser.parse_args()
    print(
        json.dumps(
            run(
                args.data,
                args.fits,
                args.fit_pins,
                args.fit_pins_sha256,
                args.protocol_sha256,
                args.mode,
            ),
            sort_keys=True,
            allow_nan=False,
        )
    )


if __name__ == "__main__":
    main()
