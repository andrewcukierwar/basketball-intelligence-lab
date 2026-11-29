"""Evaluate the preregistered raw-box SPM sensitivity from the ADR-0045 label extension."""

from __future__ import annotations

import argparse
import json
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import numpy as np

from bil.data.pilot_sources import sha256_file, write_json
from bil.models.rapm import regular_inputs
from bil.models.rapm.expanded_targets import ORIGIN_CUTOFFS, PENALTIES
from bil.models.rapm.modern_receipts import ORIGINS, _registration
from bil.models.rapm.multiseason import REPO_ROOT, assemble, split_halves
from bil.models.rapm.regular_validation import CANDIDATE, _read_labels
from bil.models.rapm.targets import (
    PRIMARY_KERNEL,
    origin_data,
    spearman_brown,
    split_half_target,
    team_codes,
    verify_protocol,
)
from bil.models.spm_build import (
    Label,
    Labels,
    checked_file,
    fit_models,
    label_scores,
    load_labels,
    model_records,
    opening,
    read_json,
    target_inputs,
)
from bil.models.spm_evaluation import clustered_interval, sum_by
from bil.models.spm_expanded import _boxes, _freeze_opening
from bil.models.spm_expanded_k0 import _opening, fit_inputs
from bil.models.spm_skills import FIT_CANDIDATES

PROTOCOL = "docs/research/regular-season-sensitivity-spm.md"
TARGET_COMMIT = "760ff72d3bc36fb8908dbf983d81d8a28316715d"
TARGET_PROTOCOL_SHA = "44e541c1e8c0298d1a84319faf6190911b25ad53e00edc4d8c4269bfd7f044bd"
ADDED = (2003, 2011, 2013)


def _screen(data: Path, receipt: dict[str, Any], repo: Path) -> dict[str, Any]:
    with TemporaryDirectory(prefix="regular-spm-screen-") as tmp:
        loads = regular_inputs.load_inputs(
            data,
            CANDIDATE,
            Path(tmp),
            closes_season=2022,
            registration=repo / "docs/research/regular-season-sensitivity-v1.json",
        )
        rows = assemble(loads)
        teams = team_codes(
            np.concatenate([load.data["offense_team_id"] for load in loads]), rows.game
        )
        del loads
    if int(np.max(rows.day)) >= ORIGIN_CUTOFFS[2022].toordinal():
        raise ValueError("final reliability inputs exceed their cutoff")
    solver: list[dict[str, Any]] = []
    design = origin_data(rows, teams, np.ones(len(rows), dtype=bool), solver, label=CANDIDATE)
    if design.digest != receipt["input_digest"]:
        raise ValueError("regular-season reliability population differs from fitted labels")
    del rows, teams
    halves = split_halves(design.rows, np.arange(len(design.rows), dtype=np.int64))
    if not np.all(halves[0] ^ halves[1]):
        raise ValueError("split halves do not partition the same games")
    result = {}
    for year in ADDED:
        paired = split_half_target(design, year, PRIMARY_KERNEL, PENALTIES, halves)
        year_results = {}
        for side, values in paired.items():
            raw = float(np.corrcoef(values.first, values.second)[0, 1])
            corrected = spearman_brown(raw)
            if corrected is None or not np.isfinite(corrected) or corrected < 0.40:
                raise ValueError(f"{year} {side} fails the registered reliability floor")
            year_results[side] = {"players": len(values.first), "spearman_brown": corrected}
        result[str(year)] = year_results
    if len(solver) != 6 or any(fit["stop"] not in (0, 1, 2, 4, 5) for fit in solver):
        raise ValueError("split-half target fit did not converge")
    return {"seasons": result, "solver": solver}


def forecast(
    data: Path,
    parents: Path,
    parent_pins: Path,
    parent_sha: str,
    output: Path,
    sha: str,
    repo: Path = REPO_ROOT,
) -> str:
    freeze = verify_protocol(repo / PROTOCOL, sha, repo)
    pin_table = read_json(checked_file(parent_pins, parent_sha))
    if set(pin_table) != set(map(str, ORIGINS)):
        raise ValueError("target pins must enumerate all five registered origins")
    if output.exists():
        raise FileExistsError(output)
    records = {r["year"]: r for r in _registration(repo)["seasons"]}
    regular = read_json(
        checked_file(
            repo / "docs/research/regular-season-sensitivity-v1.json",
            regular_inputs.REGISTRATION_SHA256,
        )
    )
    records_added = {r["year"]: r for r in regular["seasons"]}
    cache: dict[int, Any] = {}
    metadata: dict[str, Any] = {}
    output.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".regular-spm-fit-", dir=output.parent) as tmp:
        stage = Path(tmp) / "fit"
        stage.mkdir(mode=0o700)
        for origin in ORIGINS:
            path = parents / f"N{origin}" / "fit"
            receipt = read_json(checked_file(path / "manifest.json", pin_table[str(origin)]))
            if (
                receipt["phase"] != f"N{origin}"
                or receipt["protocol"]["head_commit"] != TARGET_COMMIT
                or receipt["protocol"]["sha256"] != TARGET_PROTOCOL_SHA
                or receipt["regular_registration_sha256"] != regular_inputs.REGISTRATION_SHA256
            ):
                raise ValueError("ADR-0045 target parent has a different freeze")
            parent = receipt["arms"][CANDIDATE]
            years = parent["targets"]
            expected = sorted([y for y in records if y <= origin and y != 2012] + list(ADDED))
            if years != expected or set(parent["artifacts"]) != set(map(str, years)):
                raise ValueError("ADR-0045 target arm coverage differs")
            if origin == ORIGINS[-1]:
                write_json(stage / "reliability.json", _screen(data, parent, repo))
            labels: Labels = {}
            logs, box_pins, groups = {}, {}, {}
            cutoff = ORIGIN_CUTOFFS[origin]
            for year in years:
                if year not in cache:
                    cache[year] = _boxes(data, year, records, repo)
                appearances, box = cache[year]
                record = records_added[year] if year in ADDED else records[year]
                if box["snapshot_sha256"] != record["box_snapshot_sha256"]:
                    raise ValueError("box snapshot differs from its target registration")
                close = date.fromisoformat(record["close_cutoff_exclusive"])
                if close > cutoff:
                    raise ValueError("box season closes after the model origin")
                logs[year] = [
                    row
                    for row in appearances
                    if row.game_date < close and (year not in ADDED or row.season_type == "regular")
                ]
                box_pins[str(year)] = box
                groups[year] = (
                    "2003-11" if year <= 2010 else "2011-17" if year <= 2016 else "2018-23",
                    "regular_only_no_livedata" if year in ADDED else "expanded_15_registered",
                )
                artifact = parent["artifacts"][str(year)]
                table = _read_labels(path / artifact["file"], artifact)
                for i, player in enumerate(table["player_id"]):
                    labels[(year, int(player))] = Label(
                        (float(table["offense"][i]), float(table["defense"][i])),
                        (
                            float(table["offense_possessions"][i]),
                            float(table["defense_possessions"][i]),
                        ),
                        artifact["forward_support"],
                    )
            trained, coverage = fit_models(
                labels, years, logs, cutoff, FIT_CANDIDATES, season_groups=groups
            )
            model = model_records(
                trained,
                f"{CANDIDATE}@{cutoff}",
                {
                    "input_digest": parent["input_digest"],
                    "label_digests": {
                        year: item["label_sha256"] for year, item in parent["artifacts"].items()
                    },
                },
                coverage,
                box_pins,
            )
            write_json(stage / f"{origin}-fit.json", model)
            opening_day = None
            if origin < ORIGINS[-1]:
                opening_day = records[origin + 1]["first_played_date"]
                day = date.fromisoformat(opening_day)
                if day < cutoff:
                    raise ValueError("SPM fit overlaps its opening forecast")
                _freeze_opening(
                    stage / f"{origin}-opening.npz", opening(origin + 1, day, logs[origin], trained)
                )
            metadata[str(origin)] = {
                "opening_day": opening_day,
                "players": sum(x["joined_training_rows"] for x in coverage.values()),
            }
        write_json(
            stage / "manifest.json",
            {
                "protocol": freeze,
                "target_pins_sha256": parent_sha,
                "origins": metadata,
                "outputs": {p.name: sha256_file(p) for p in sorted(stage.iterdir())},
            },
        )
        stage.rename(output)
    return sha256_file(output / "manifest.json")


def _summary(keys: Any, baseline: Any, trial: Any) -> dict[str, Any]:
    ids, inverse = np.unique(keys, return_inverse=True)
    paired = []
    for side in range(3):
        a, b = trial[:, side] ** 2, baseline[:, side] ** 2
        sums = sum_by(inverse, np.column_stack((np.ones(len(keys)), a, b)), len(ids))
        paired.append(
            {
                "delta_rmse": float(np.sqrt(a.mean()) - np.sqrt(b.mean())),
                "interval_95": clustered_interval([sums], 0, 1, rmse=True),
                "baseline_rmse": float(np.sqrt(b.mean())),
                "candidate_rmse": float(np.sqrt(a.mean())),
            }
        )
    return {"player_seasons": len(keys), "players": len(ids), "offense_defense_total": paired}


def score(
    data: Path,
    candidate: Path,
    candidate_sha: str,
    baseline: Path,
    baseline_pins: Path,
    baseline_sha: str,
    base_protocol_sha: str,
    protocol_sha: str,
    repo: Path = REPO_ROOT,
) -> dict[str, Any]:
    freeze = verify_protocol(repo / PROTOCOL, protocol_sha, repo)
    receipt = read_json(checked_file(candidate / "manifest.json", candidate_sha))
    if receipt["protocol"] != freeze:
        raise ValueError("the SPM scorer does not share the candidate freeze")
    baseline_receipts = fit_inputs(baseline, baseline_pins, baseline_sha, "raw", base_protocol_sha)
    openings = {
        record["year"]: record["first_played_date"] for record in _registration(repo)["seasons"]
    }
    for origin in ORIGINS[:-1]:
        observed = openings[origin + 1]
        if (
            receipt["origins"][str(origin)]["opening_day"] != observed
            or baseline_receipts[origin]["opening_day"] != observed
            or baseline_receipts[origin]["opening_year"] != origin + 1
        ):
            raise ValueError(
                "candidate or baseline opening date differs from the registered calendar"
            )
    for name, digest in receipt["outputs"].items():
        checked_file(candidate / name, digest)
    forecasts = {}
    for origin in ORIGINS[:-1]:
        trial_day = date.fromisoformat(receipt["origins"][str(origin)]["opening_day"])
        base_day = date.fromisoformat(baseline_receipts[origin]["opening_day"])
        forecasts[origin + 1] = (
            _opening(baseline / str(origin) / "expanded_15-opening.npz", origin + 1, base_day),
            _opening(candidate / f"{origin}-opening.npz", origin + 1, trial_day),
        )
    directory, rules, _, calendar, sources = target_inputs(data / "processed")
    labels = load_labels(directory / "evaluation_labels.csv", evaluation=True)[
        rules["contiguous"]["outer_seasons_use"]
    ]
    results, pooled = {}, []
    for season, (old, new) in forecasts.items():
        if old.day != calendar[season][0] or new.day != old.day:
            raise ValueError("SPM opening does not match the K0 calendar")
        _, a, differences = label_scores(old, labels, {})
        _, b, trials = label_scores(new, labels, {})
        np.testing.assert_array_equal(a, b)
        results[str(season)] = _summary(a, differences["full"], trials["full"])
        pooled.append((a, differences["full"], trials["full"]))
    return {
        "protocol": freeze,
        "candidate_sha256": candidate_sha,
        "baseline_pins_sha256": baseline_sha,
        "K0_sources": sources,
        "folds": results,
        "pooled": _summary(*(np.concatenate(v) for v in zip(*pooled, strict=True))),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    make = actions.add_parser("forecast")
    grade = actions.add_parser("score")
    for command in (make, grade):
        command.add_argument("data", type=Path)
        command.add_argument("--protocol-sha256", required=True)
    make.add_argument("parents", type=Path)
    make.add_argument("parent_pins", type=Path)
    make.add_argument("parent_sha")
    make.add_argument("output", type=Path)
    for name, kind in (
        ("candidate", Path),
        ("candidate_sha", str),
        ("baseline", Path),
        ("baseline_pins", Path),
        ("baseline_sha", str),
        ("base_protocol_sha", str),
    ):
        grade.add_argument(name, type=kind)
    args = parser.parse_args()
    body = (
        {
            "sha256": forecast(
                args.data,
                args.parents,
                args.parent_pins,
                args.parent_sha,
                args.output,
                args.protocol_sha256,
            )
        }
        if args.action == "forecast"
        else score(
            args.data,
            args.candidate,
            args.candidate_sha,
            args.baseline,
            args.baseline_pins,
            args.baseline_sha,
            args.base_protocol_sha,
            args.protocol_sha256,
        )
    )
    print(json.dumps(body, sort_keys=True, allow_nan=False))


if __name__ == "__main__":
    main()
