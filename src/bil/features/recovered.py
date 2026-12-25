"""Features and shot counts for the four seasons that had none (#942).

2003-04, 2011-12, 2013-14 and 2017-18 failed the canonical quality gate, so neither
``features-v2-1-audited`` nor ``xpm-possessions-v3`` has them. Their recovery builds (ADR-0124) pass.

    python -m bil.features.recovered features --output NEW --cutoff 2026-07-01
    python -m bil.features.recovered counts --panel PANEL --output NEW

``features`` runs the unchanged builder into one store of 23 seasons. A season's shot model learns
from the three seasons before it, so the recovered seasons also change the model of some canonical
ones; those are built again too. Every other season is a link to the canonical store, which is not
changed: the frozen models keep reading it.

``counts`` gives each possession's shots and free throws for ``bil.live.factors``. The rating panel
numbers its possessions by its own earlier builds, so the counts come from those, not from the
recovery builds.
"""

from __future__ import annotations

import argparse
import json
from datetime import date
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
import pyarrow as pa  # type: ignore[import-untyped]
import pyarrow.parquet as pq  # type: ignore[import-untyped]

from bil.data.pilot_sources import sha256_file
from bil.features import pbp
from bil.models import four_factors as four
from bil.models.lebron.luck import SeasonSource, season_sources

REGISTRATION = Path("docs/research/recovered-seasons-v1.json")
CANONICAL = "features-v2-1-audited"
COUNTS_VERSION = "possession-counts-v1"
TABLES = ("event", "event_actor", "possession", "score_allocation")


def recovered_sources(registration: Path = REGISTRATION) -> list[SeasonSource]:
    """The recovered seasons and the digests of their builds and rows."""
    return [SeasonSource(**s) for s in json.loads(registration.read_bytes())["seasons"]]


def previous(year: int, sources: list[SeasonSource]) -> list[SeasonSource]:
    """The three seasons that a season's shot model learns from, as in ``bil.features.pbp``."""
    return [s for s in sources if s.year < min(year, 2023)][-3:]


def changed(canonical: list[SeasonSource], own: list[SeasonSource]) -> list[SeasonSource]:
    """The seasons to build, oldest first: the recovered ones and those that now learn from them."""
    if {s.year for s in own} & {s.year for s in canonical}:
        raise ValueError("a recovered season is canonical already")
    sources = sorted([*canonical, *own], key=lambda s: s.year)
    return [
        s for s in sources if s in own or previous(s.year, sources) != previous(s.year, canonical)
    ]


def build_features(
    data: Path, output: Path, cutoff: date, registration: Path = REGISTRATION
) -> dict[int, dict[str, Any]]:
    """Build the changed seasons beside links to the others."""
    canonical, own = season_sources(), recovered_sources(registration)
    sources = sorted([*canonical, *own], key=lambda s: s.year)
    building = changed(canonical, own)
    output.mkdir(parents=True)
    for source in sources:
        if source not in building:
            folder = (data / "processed" / CANONICAL / source.label).resolve(strict=True)
            (output / source.label).symlink_to(folder, target_is_directory=True)
    made = {}
    for source in building:  # in order: a later season learns from an earlier one
        made[source.year] = pbp.build_season(
            source, data, output, cutoff, previous(source.year, sources)
        )
        print(source.label, json.dumps(made[source.year]["calibration"]), flush=True)
    return made


def _checked_tables(build: Path, manifest_sha256: str) -> None:
    manifest = build / "manifest.json"
    if sha256_file(manifest) != manifest_sha256:
        raise ValueError(f"{manifest} is not the build that the panel names")
    listed = {
        a["filename"]: a["sha256"] for a in json.loads(manifest.read_bytes())["output_artifacts"]
    }
    for name in TABLES:
        path = build / f"{name}.parquet"
        if sha256_file(path) != listed[path.name]:
            raise ValueError(f"{path} differs from its manifest")


def build_counts(data: Path, panel: Path, output: Path, years: list[int]) -> dict[str, Any]:
    """Shots and free throws of every possession in the builds that the panel was made from."""
    seasons = json.loads((panel / "manifest.json").read_bytes())["seasons"]
    output.mkdir(parents=True)
    made: dict[str, Any] = {}
    for year in years:
        label, inputs = seasons[str(year)]["label"], seasons[str(year)]["inputs"]
        build = data / "processed" / label / inputs["pilot_build"]
        _checked_tables(build, inputs["pilot_manifest_sha256"])
        path = output / f"{label}.parquet"
        found = four.table_counts(build)
        order = np.lexsort((found["possession"], found["game"]))
        pq.write_table(pa.table({k: pa.array(v[order]) for k, v in found.items()}), path)
        with duckdb.connect() as db:
            rows, shots, thrown, scored = db.execute(
                "SELECT count(*), sum(shots), sum(free_throws), sum(free_throws_made) "
                "FROM read_parquet(?)",
                [str(path)],
            ).fetchall()[0]
        made[label] = {
            "pilot_build": inputs["pilot_build"],
            "pilot_manifest_sha256": inputs["pilot_manifest_sha256"],
            "sha256": sha256_file(path),
            "possessions": rows,
            "shots": int(shots),
            "free_throws": int(thrown),
            "free_throws_made": int(scored),
        }
    receipt = {
        "version": COUNTS_VERSION,
        "panel_manifest_sha256": sha256_file(panel / "manifest.json"),
        "seasons": made,
    }
    (output / "manifest.json").write_text(json.dumps(receipt, indent=2) + "\n")
    return receipt


def main() -> None:
    cli = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    cli.add_argument("--data", type=Path, default=Path("data"))
    commands = cli.add_subparsers(dest="command", required=True)
    features = commands.add_parser("features")
    features.add_argument("--output", type=Path, required=True)
    features.add_argument("--cutoff", type=date.fromisoformat, required=True)
    counts = commands.add_parser("counts")
    counts.add_argument("--output", type=Path, required=True)
    counts.add_argument("--panel", type=Path, required=True)
    counts.add_argument("--years", type=int, nargs="+", default=[2003, 2011, 2013, 2017])
    args = cli.parse_args()
    if args.command == "features":
        build_features(args.data, args.output, args.cutoff)
    else:
        print(json.dumps(build_counts(args.data, args.panel, args.output, args.years)))


if __name__ == "__main__":
    main()
