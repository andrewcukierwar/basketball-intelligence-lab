"""Dribble-count shot splits by player-season, from two pinned GitHub copies (#673, ADR-0089).

The official ``leaguedashplayerptshot`` API refuses the maintainer's requests, so this module
reads, like :mod:`bil.data.closest_defender_673`:

* ``gabriel1200/site_Data`` ``dribbleshot.csv`` (regular season) and ``dribbleshot_ps.csv``
  (playoffs): ``leaguedashplayerptshot`` season totals per player for each ``DribbleRange``
  (0, 1, 2, 3-6 and 7+ dribbles), one combined file per season type with ``dribbles`` and
  ``year`` columns. No license; admitted for private research by the ADR-0089 amendment of
  2026-12-21.
* ``sportsdataverse/hoopR-nba-stats-raw`` (CC-BY-4.0): the unfiltered totals the bins must
  partition, the same pinned files the closest-defender build uses.

The build keeps 2013-14 to 2025-26 (the files also hold a partial 2026-27), checks the bins
against the overall totals league-wide and per player, requires a canonical #670 appearance
for every player-season, and writes a 0444 parquet. Two copies were taken a game or two
before their regular season ended (2024-25 and 2025-26), so every row carries its
season's ``season_fga_ratio_to_overall``; a season below ``MIN_SEASON_RATIO`` is refused.
All rows are retrospective tier with no receipts: only the lag-1 rule
(``prior_season_rows``) admits them at an origin.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import os
import shutil
import stat
import sys
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from bil.data import closest_defender_673 as cd
from bil.data.synergy_ptshot import (
    PTSHOT_DIMENSIONS,
    SynergyPtShotError,
    _write_parquet,
    canonical_players,
    join_coverage,
    ptshot_partition_check,
)

VERSION = "dribble-splits-673-v1"
ATTRIBUTION = (
    "NBA.com player tracking, via gabriel1200/site_Data (dribble splits; no license, admitted "
    "by the maintainer for private research, ADR-0089 amendment 2026-12-21) and SportsDataverse "
    "hoopR-nba-stats-raw (overall totals, CC-BY-4.0)"
)
GABRIEL_REPO, GABRIEL_COMMIT = cd.SOURCES["gabriel"]
DIMENSION = "dribbles"
# The CSV's ``dribbles`` term -> the official DribbleRange label used by the #673 PtShot table.
BINS = dict(zip(("0", "1", "2", "3_6", "7+"), PTSHOT_DIMENSIONS[DIMENSION][1], strict=True))
FILES = {"regular-season": "dribbleshot.csv", "playoffs": "dribbleshot_ps.csv"}
GABRIEL_PINS: dict[str, tuple[int, str]] = {
    "dribbleshot.csv": (
        3286118,
        "e4992560771fa7f624e36b228e4d6d0368853a0851e316d6c38ec1215d9a1f53",
    ),
    "dribbleshot_ps.csv": (
        991688,
        "782fb7eeae7accef3aa0b125f8033943f19c03dae6b94bd8a31f00d167989d0e",
    ),
}
SDV_PINS: dict[cd.PinKey, tuple[int, str]] = {k: v for k, v in cd.PINS.items() if k[0] == "sdv"}
MIN_SEASON_RATIO = 0.95
SEASONS = tuple(range(cd.FIRST_SEASON_END, cd.LAST_SEASON_END + 1))


class DribbleSplitsError(RuntimeError):
    """Raised when a pinned file, a capture or a build fails validation."""


def gabriel_url(name: str) -> str:
    return f"https://raw.githubusercontent.com/{GABRIEL_REPO}/{GABRIEL_COMMIT}/{name}"


def _gabriel_path(capture_dir: Path, name: str) -> Path:
    return capture_dir / "files" / "gabriel" / name


def _readonly(path: Path) -> None:
    path.chmod(stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)


def capture(
    output: Path,
    *,
    gabriel_pins: Mapping[str, tuple[int, str]] = GABRIEL_PINS,
    sdv_pins: Mapping[cd.PinKey, tuple[int, str]] = SDV_PINS,
    fetch: Callable[[str], bytes] = cd._fetch,
    now_fn: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> dict[str, Any]:
    """Download every pinned file (GitHub only) into a new directory with a 0444 manifest."""
    if output.exists():
        raise DribbleSplitsError(f"output already exists: {output}")
    if set(gabriel_pins) != set(FILES.values()):
        raise DribbleSplitsError("both dribble files must be pinned")
    staging = output.with_name(f".{output.name}.staging-{os.getpid()}")
    staging.mkdir(parents=True)
    entries: list[dict[str, Any]] = []
    try:
        jobs: list[tuple[str, tuple[int, str], Path]] = [
            (gabriel_url(name), pin, _gabriel_path(staging, name))
            for name, pin in sorted(gabriel_pins.items())
        ]
        jobs += [
            (cd.raw_url(k), pin, cd._stored(staging, k)) for k, pin in sorted(sdv_pins.items())
        ]
        for url, (size, sha), path in jobs:
            data = fetch(url)
            if len(data) != size or cd._sha256(data) != sha:
                raise DribbleSplitsError(f"{url} does not match its pin")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            _readonly(path)
            entries.append({"url": url, "size": size, "sha256": sha})
        manifest = {
            "version": VERSION,
            "attribution": ATTRIBUTION,
            "sources": {n: {"repo": r, "commit": c} for n, (r, c) in cd.SOURCES.items()},
            "retrieved_utc": now_fn().astimezone(UTC).isoformat().replace("+00:00", "Z"),
            "files": entries,
        }
        (staging / "manifest.json").write_text(
            json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        _readonly(staging / "manifest.json")
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    staging.rename(output)
    return manifest


def verify(
    capture_dir: Path,
    gabriel_pins: Mapping[str, tuple[int, str]] = GABRIEL_PINS,
    sdv_pins: Mapping[cd.PinKey, tuple[int, str]] = SDV_PINS,
) -> None:
    """Raise unless every pinned file is present with its pinned size and digest."""
    for name, pin in gabriel_pins.items():
        path = _gabriel_path(capture_dir, name)
        if not path.is_file():
            raise DribbleSplitsError(f"missing {path}")
        data = path.read_bytes()
        if (len(data), cd._sha256(data)) != pin:
            raise DribbleSplitsError(f"{path} does not match its pin")
    try:
        cd.verify(capture_dir, sdv_pins)
    except cd.ClosestDefenderError as exc:
        raise DribbleSplitsError(str(exc)) from exc


def parse_dribble_csv(
    raw: bytes, season_type: str, sha: str, seasons: Sequence[int] = SEASONS
) -> list[dict[str, Any]]:
    """Rows for 2013-14 to 2025-26 from a combined gabriel1200 dribble file."""
    label = f"gabriel:{season_type}:{DIMENSION}"
    reader = csv.DictReader(io.StringIO(raw.decode("utf-8")))
    required = {"PLAYER_ID", "TEAM", "dribbles", "year", *cd.CSV_COLUMNS.values()}
    missing = required - set(reader.fieldnames or ())
    if missing:
        raise DribbleSplitsError(f"{label}: missing columns {sorted(missing)}")
    rows: list[dict[str, Any]] = []
    seen: set[tuple[int, str, int]] = set()
    for line in reader:
        season_end = cd._count(line["year"], f"{label}:year")
        if season_end not in seasons:
            continue
        term = (line["dribbles"] or "").strip()
        if term not in BINS:
            raise DribbleSplitsError(f"{label}:{season_end}: unknown dribbles term {term!r}")
        player_id = cd._player_id(line["PLAYER_ID"], label)
        key = (season_end, term, player_id)
        if key in seen:
            raise DribbleSplitsError(f"{label}: duplicate {key}")
        seen.add(key)
        row: dict[str, Any] = {
            "season_end": season_end,
            "season_type": season_type,
            "dimension": DIMENSION,
            "range_value": BINS[term],
            "player_id": player_id,
            "team_abbreviation": (line["TEAM"] or "").strip() or None,
        }
        for column, header in cd.CSV_COLUMNS.items():
            row[column] = cd._count(line[header], f"{label}:{key}:{header}")
        cd._check_shot_identity(row, f"{label}:{key}")
        row.update({"source": "gabriel", "source_sha256": sha})
        rows.append(row)
    present = {(r["season_end"], r["range_value"]) for r in rows}
    gaps = [
        (season, value)
        for season in seasons
        for value in BINS.values()
        if (season, value) not in present
    ]
    if gaps:
        raise DribbleSplitsError(f"{label}: seasons or bins with no rows, e.g. {gaps[:3]}")
    return rows


def read_rows(
    capture_dir: Path,
    gabriel_pins: Mapping[str, tuple[int, str]] = GABRIEL_PINS,
    sdv_pins: Mapping[cd.PinKey, tuple[int, str]] = SDV_PINS,
    seasons: Sequence[int] = SEASONS,
) -> list[dict[str, Any]]:
    """Verify the capture and parse the dribble bins plus the overall totals."""
    if set(gabriel_pins) != set(FILES.values()):
        raise DribbleSplitsError("both dribble files must be pinned, and nothing else")
    verify(capture_dir, gabriel_pins, sdv_pins)
    rows: list[dict[str, Any]] = []
    try:
        for season_type, name in FILES.items():
            raw = _gabriel_path(capture_dir, name).read_bytes()
            rows.extend(parse_dribble_csv(raw, season_type, gabriel_pins[name][1], seasons))
        for key in sorted(sdv_pins):
            _source, season_end, season_type, _band = key
            raw = cd._stored(capture_dir, key).read_bytes()
            rows.extend(cd.parse_overall_json(raw, season_end, season_type, sdv_pins[key][1]))
    except cd.ClosestDefenderError as exc:
        raise DribbleSplitsError(str(exc)) from exc
    return rows


def players_over_overall(rows: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    """Per season and type, how many players' bins exceed their overall FGA (within tolerance)."""
    overall: dict[tuple[int, str, int], int] = {}
    bins: dict[tuple[int, str, int], int] = {}
    for row in rows:
        key = (int(row["season_end"]), str(row["season_type"]), int(row["player_id"]))
        target = overall if row["dimension"] == cd.OVERALL else bins
        target[key] = target.get(key, 0) + int(row["fga"])
    over: dict[str, int] = {}
    for key, fga in bins.items():
        if key in overall and fga > overall[key]:
            label = f"{key[0]}:{key[1]}"
            over[label] = over.get(label, 0) + 1
    return dict(sorted(over.items()))


def schema() -> dict[str, str]:
    return {**cd.schema(), "season_fga_ratio_to_overall": "DOUBLE"}


def build(
    output: Path,
    *,
    capture_dir: Path,
    appearances: Path,
    gabriel_pins: Mapping[str, tuple[int, str]] = GABRIEL_PINS,
    sdv_pins: Mapping[cd.PinKey, tuple[int, str]] = SDV_PINS,
    seasons: Sequence[int] = SEASONS,
) -> dict[str, Any]:
    """Write ``dribble_player_season.parquet`` (bins only) and ``coverage.json`` into a new dir.

    Same checks as the closest-defender build, plus: every season and season type must have
    all five bins, and the bins must cover at least ``MIN_SEASON_RATIO`` of the overall FGA.
    """
    if output.exists():
        raise DribbleSplitsError(f"output already exists: {output}")
    if {k[1] for k in sdv_pins} != set(seasons):
        raise DribbleSplitsError("overall pins must cover exactly the requested seasons")
    rows = read_rows(capture_dir, gabriel_pins, sdv_pins, seasons)
    try:
        league = ptshot_partition_check(rows)
    except SynergyPtShotError as exc:
        raise DribbleSplitsError(str(exc)) from exc
    expected = {f"{s}:{t}:{DIMENSION}" for s in seasons for t in FILES}
    if set(league) != expected:
        raise DribbleSplitsError("league partition does not cover every season and type")
    low = {k: v["fga_ratio_to_overall"] for k, v in league.items() if not v["complete"]}
    low |= {
        k: v["fga_ratio_to_overall"]
        for k, v in league.items()
        if v["fga_ratio_to_overall"] < MIN_SEASON_RATIO
    }
    if low:
        raise DribbleSplitsError(f"incomplete or short seasons: {low}")
    try:
        players_check = cd.player_partition_check(rows)
    except cd.ClosestDefenderError as exc:
        raise DribbleSplitsError(str(exc)) from exc
    bins = [r for r in rows if r["dimension"] == DIMENSION]
    for row in bins:
        group = f"{row['season_end']}:{row['season_type']}:{DIMENSION}"
        row["season_fga_ratio_to_overall"] = league[group]["fga_ratio_to_overall"]
    by_type = cd.canonical_ids_by_type(appearances)
    needed = {(int(r["season_end"]), str(r["season_type"])) for r in bins}
    absent = sorted(needed - set(by_type))
    if absent:
        raise DribbleSplitsError(f"appearance table has no canonical games for {absent}")
    unmatched = sorted(
        {
            (int(r["season_end"]), str(r["season_type"]), int(r["player_id"]))
            for r in bins
            if int(r["player_id"]) not in by_type[(int(r["season_end"]), str(r["season_type"]))]
        }
    )
    if unmatched:
        raise DribbleSplitsError(
            f"{len(unmatched)} player-seasons have no canonical appearance, e.g. {unmatched[:3]}"
        )
    record: dict[str, Any] = {
        "version": VERSION,
        "attribution": ATTRIBUTION,
        "capture_manifest_sha256": cd._sha256((capture_dir / "manifest.json").read_bytes()),
        "appearances_sha256": cd._sha256(appearances.read_bytes()),
        "rows": len(bins),
        "league_partition": league,
        "player_partition": players_check,
        "players_over_overall": players_over_overall(rows),
        "join": join_coverage(
            [r for r in bins if r["season_type"] == "regular-season"],
            canonical_players(appearances),
        ),
        "files": {},
    }
    staging = output.with_name(f".{output.name}.staging-{os.getpid()}")
    staging.mkdir(parents=True)
    try:
        table = staging / "dribble_player_season.parquet"
        _write_parquet(bins, schema(), table)
        record["files"][table.name] = cd._sha256(table.read_bytes())
        (staging / "coverage.json").write_text(
            json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        _readonly(staging / "coverage.json")
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    staging.rename(output)
    return record


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Dribble-count shot splits (#673).")
    sub = parser.add_subparsers(dest="command", required=True)
    cap = sub.add_parser("capture", help="download the pinned GitHub files")
    cap.add_argument("output", type=Path)
    bld = sub.add_parser("build", help="validate a capture and write the parquet")
    bld.add_argument("output", type=Path)
    bld.add_argument("--capture", type=Path, required=True)
    bld.add_argument("--appearances", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.command == "capture":
        manifest = capture(args.output)
        print(json.dumps({"files": len(manifest["files"])}, indent=2))
        return 0
    record = build(args.output, capture_dir=args.capture, appearances=args.appearances)
    summary = {k: record[k] for k in ("rows", "join", "files")}
    summary["seasons_not_exact"] = {
        k: round(v["fga_ratio_to_overall"], 4)
        for k, v in record["league_partition"].items()
        if v["fga_ratio_to_overall"] != 1.0
    }
    summary["players_over_overall"] = record["players_over_overall"]
    json.dump(summary, sys.stdout, indent=2, sort_keys=True)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
