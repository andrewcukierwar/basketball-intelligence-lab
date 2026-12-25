"""Features, shot counts and split possessions for the recovered seasons (#942, #943).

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

    python -m bil.features.recovered splits --output NEW [--live SPLIT --live-build BUILD]

``splits`` gives every season since 1996-97 the same split ledgers (#494) in ``NEW/v1``, and their
free-throw-aware weights (#628) in ``NEW/ftaware``. The 19 reviewed seasons are links in ``v1``.
``SPLIT`` is the live season's own split folder. 1996-97 to 2002-03 are history only: ADR-0045 and
ADR-0068 still say which models may use them.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Mapping
from concurrent.futures import ProcessPoolExecutor
from datetime import date
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
import pyarrow as pa  # type: ignore[import-untyped]
import pyarrow.parquet as pq  # type: ignore[import-untyped]

from bil.data import stint_split, stint_split_ftaware
from bil.data.pilot_sources import sha256_file
from bil.features import pbp
from bil.models import four_factors as four
from bil.models.lebron.luck import SeasonSource, _artifact, season_sources

REGISTRATION = Path("docs/research/recovered-seasons-v1.json")
CANONICAL = "features-v2-1-audited"
SPLITS = "stint-split-v1-reviewed"
COUNTS_VERSION = "possession-counts-v1"
TABLES = ("event", "event_actor", "possession", "score_allocation")


def recovered_sources(
    registration: Path = REGISTRATION, part: str = "seasons"
) -> list[SeasonSource]:
    """The recovered seasons and the digests of their builds and rows.

    ``history`` instead of ``seasons`` gives 1996-97 to 2002-03, which no feature store holds.
    """
    return [SeasonSource(**s) for s in json.loads(registration.read_bytes())[part]]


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


def _split(source: SeasonSource, data: Path, output: Path) -> None:
    stint_split.build_season(source, data, output)


def _box_logs(source: SeasonSource, data: Path) -> Path:
    """The player box scores that a build was checked against."""
    build = data / "processed" / source.label / source.pilot_build
    if sha256_file(build / "manifest.json") != source.pilot_manifest_sha256:
        raise ValueError(f"{build} differs from its registration")
    for artifact in json.loads((build / "manifest.json").read_bytes())["source_artifacts"]:
        if artifact["name"] == "player_game_logs.parquet":
            return _artifact(data / "raw", source.label, artifact["artifact_id"])
    raise ValueError(f"{source.label} names no player logs")


def check_splits(store: Path, builds: Mapping[str, Path]) -> dict[str, Any]:
    """Every season has one schema and finite numbers, and all possessions and points of its build.

    The store must hold exactly the seasons in ``builds``.
    """
    labels = sorted(p.name for p in store.iterdir() if p.is_dir())
    if set(labels) != builds.keys():
        raise ValueError(f"these seasons differ: {sorted(set(labels) ^ builds.keys())}")
    first: dict[str, Any] = {}
    seasons = {}
    with duckdb.connect() as db:
        for label in labels:
            for name in stint_split.TABLES:
                path = str(store / label / f"{name}.parquet")
                columns = [
                    (r[0], r[1])
                    for r in db.execute("DESCRIBE SELECT * FROM read_parquet(?)", [path]).fetchall()
                ]
                if first.setdefault(name, columns) != columns:
                    raise ValueError(f"{label}: {name} has another schema")
                floats = [c for c, kind in columns if kind in ("DOUBLE", "FLOAT")]
                if floats:
                    finite = " AND ".join(f'coalesce(isfinite("{c}"), false)' for c in floats)
                    bad = db.execute(
                        f"SELECT count(*) FROM read_parquet(?) WHERE NOT ({finite})", [path]
                    ).fetchall()[0][0]
                    if bad:
                        raise ValueError(f"{label}: {name} has {bad} rows without a finite number")
            got = db.execute(
                "SELECT (SELECT count(DISTINCT (game_id, stream_revision, possession_seq)) "
                "FROM read_parquet(?)), (SELECT sum(points_delta) FROM read_parquet(?))",
                [
                    str(store / label / f"{n}.parquet")
                    for n in ("possession_segment", "score_ledger")
                ],
            ).fetchall()[0]
            want = db.execute(
                "SELECT (SELECT count(*) FROM read_parquet(?) WHERE status = 'accepted'), "
                "(SELECT sum(points_delta) FROM read_parquet(?))",
                [str(builds[label] / f"{n}.parquet") for n in ("possession", "score_allocation")],
            ).fetchall()[0]
            if got != want:
                raise ValueError(f"{label}: possessions and points {got} differ from {want}")
            seasons[label] = {"possessions": int(got[0]), "points": int(got[1])}
    return seasons


def build_splits(
    data: Path,
    output: Path,
    live: Path | None = None,
    live_build: Path | None = None,
    registration: Path = REGISTRATION,
) -> dict[str, Any]:
    """One split store of every season, and the free-throw-aware weights made from it."""
    if (live is None) != (live_build is None):
        raise ValueError("a live split needs the build that it was made from")
    own = [*recovered_sources(registration, "history"), *recovered_sources(registration)]
    sources = [*season_sources(), *own]
    builds = {s.label: data / "processed" / s.label / s.pilot_build for s in sources}
    if len(builds) != len(sources) or (live and live.name in builds):
        raise ValueError("a season has two splits")
    folders = {s.label: data / "processed" / SPLITS / s.label for s in season_sources()}
    if live and live_build:
        folders[live.name], builds[live.name] = live, live_build
    output.mkdir(parents=True)
    v1 = output / "v1"
    v1.mkdir()
    for label, folder in folders.items():
        (v1 / label).symlink_to(folder.resolve(strict=True), target_is_directory=True)
    with ProcessPoolExecutor(4) as pool:
        for done in [pool.submit(_split, s, data, v1) for s in own]:
            done.result()
    logs = {s.label: _box_logs(s, data) for s in own}
    top = stint_split_ftaware.build_all(v1, output / "ftaware", data_root=data, box_logs=logs)
    checked = check_splits(output / "ftaware", builds)
    (output / "reconciled.json").write_text(json.dumps(checked, indent=2) + "\n")
    return top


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
    splits = commands.add_parser("splits")
    splits.add_argument("--output", type=Path, required=True)
    splits.add_argument("--live", type=Path, help="the live season's folder of split ledgers")
    splits.add_argument("--live-build", type=Path, help="the build that --live was made from")
    args = cli.parse_args()
    if args.command == "features":
        build_features(args.data, args.output, args.cutoff)
    elif args.command == "splits":
        made = build_splits(args.data, args.output, args.live, args.live_build)
        print(json.dumps({"seasons": len(made["seasons"]), **made["reconciliation"]}))
    else:
        print(json.dumps(build_counts(args.data, args.panel, args.output, args.years)))


if __name__ == "__main__":
    main()
