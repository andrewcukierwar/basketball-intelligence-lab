"""Closest-defender shot splits by player-season, from two pinned GitHub copies (#673, ADR-0089).

The official ``leaguedashplayerptshot`` API refuses the maintainer's requests, so this module reads:

* ``gabriel1200/site_Data``: the four closest-defender bands (0-2, 2-4, 4-6 and 6+ feet) per
  player-season, regular season and playoffs, 2013-14 to 2025-26. The repository has no license.
  The maintainer admitted it for private, noncommercial research on 2026-12-20 (ADR-0089).
* ``sportsdataverse/hoopR-nba-stats-raw`` (CC-BY-4.0): the unfiltered ``leaguedashplayerptshot``
  totals for the same seasons, the independent overall table that the bands must partition.

Every file is pinned by commit, size and SHA-256. The capture refuses non-GitHub URLs and
redirects. The build checks the bands against the overall table, league-wide and per player, and
writes a 0444 parquet. All rows are retrospective tier with no receipts, so only the lag-1 rule
(``prior_season_rows``) admits them at an origin.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import os
import shutil
import stat
import sys
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import UTC, datetime
from math import isfinite
from pathlib import Path
from typing import Any

from bil.data.closest_defender_pins_673 import PIN_TABLE
from bil.data.maintainer_capture import github_fetch, github_host
from bil.data.synergy_ptshot import (
    PARTITION_TOLERANCE,
    PTSHOT_DIMENSIONS,
    _write_parquet,
    canonical_players,
    join_coverage,
    ptshot_partition_check,
    season_string,
)

VERSION = "closest-defender-673-v1"
ATTRIBUTION = (
    "NBA.com player tracking, via gabriel1200/site_Data (closest-defender bands; no license, "
    "admitted by the maintainer for private research, ADR-0089) and SportsDataverse "
    "hoopR-nba-stats-raw (overall totals, CC-BY-4.0)"
)
SOURCES: dict[str, tuple[str, str]] = {
    "gabriel": ("gabriel1200/site_Data", "9fd8ff56024d139e9195a7c548d319779a665012"),
    "sdv": ("sportsdataverse/hoopR-nba-stats-raw", "7f342b77cca796d5fa4c015cce4ceb1dd0e5c4de"),
}
FIRST_SEASON_END = 2014  # 2013-14
LAST_SEASON_END = 2026  # 2025-26, the last complete season
SEASON_TYPES = {"regular-season": "Regular Season", "playoffs": "Playoffs"}
# File stem -> the official CloseDefDistRange label used by the #673 PtShot table.
BANDS = dict(
    zip(
        ("very_tight", "tight", "open", "wide_open"),
        PTSHOT_DIMENSIONS["close_def"][1],
        strict=True,
    )
)
OVERALL = "overall"
COUNT_COLUMNS = ("gp", "g", "fgm", "fga", "fg2m", "fg2a", "fg3m", "fg3a")
# Per-player tolerance: the band sum may exceed the overall FGA by 2% plus one shot (rounding,
# capture-time drift between the two copies).
PLAYER_SLACK_SHOTS = 1

PinKey = tuple[str, int, str, str]  # (source, season_end, season_type, band or "overall")


class ClosestDefenderError(RuntimeError):
    """Raised when a pinned file, a capture or a build fails validation."""


def parse_pin_table(table: str) -> dict[PinKey, tuple[int, str]]:
    pins: dict[PinKey, tuple[int, str]] = {}
    for line in table.strip().splitlines():
        source, season, season_type, band, size, sha = line.split()
        key = (source, int(season), season_type, band)
        if key in pins:
            raise ClosestDefenderError(f"duplicate pin {key}")
        pins[key] = (int(size), sha)
    return pins


PINS = parse_pin_table(PIN_TABLE)


def source_path(key: PinKey) -> str:
    source, season_end, season_type, band = key
    if source == "gabriel":
        prefix = "" if season_type == "regular-season" else "playoffs/"
        return f"{season_end}/{prefix}player_shooting/{band}.csv"
    if source == "sdv":
        return f"nba_stats/json/leaguedashplayerptshot/{season_end}/{season_type}_totals.json"
    raise ClosestDefenderError(f"unknown source {source!r}")


def raw_url(key: PinKey) -> str:
    repo, commit = SOURCES[key[0]]
    return f"https://raw.githubusercontent.com/{repo}/{commit}/{source_path(key)}"


def expected_keys() -> list[PinKey]:
    keys: list[PinKey] = []
    for season_end in range(FIRST_SEASON_END, LAST_SEASON_END + 1):
        for season_type in SEASON_TYPES:
            keys.extend(("gabriel", season_end, season_type, band) for band in BANDS)
            keys.append(("sdv", season_end, season_type, OVERALL))
    return keys


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _fetch(url: str) -> bytes:
    if not github_host(url):
        raise ClosestDefenderError(f"not a GitHub URL: {url}")
    return github_fetch(url, user_agent="basketball-intelligence-lab-closest-defender/673")


# --- Capture --------------------------------------------------------------------------------


def _stored(capture_dir: Path, key: PinKey) -> Path:
    return capture_dir / "files" / key[0] / source_path(key)


def capture(
    output: Path,
    *,
    pins: Mapping[PinKey, tuple[int, str]] = PINS,
    fetch: Callable[[str], bytes] = _fetch,
    now_fn: Callable[[], datetime] = lambda: datetime.now(UTC),
    expected: Iterable[PinKey] | None = None,
) -> dict[str, Any]:
    """Download every pinned file into a new directory and write a 0444 manifest.

    ``expected`` (default: every season and band in scope) must all be pinned.
    """
    if output.exists():
        raise ClosestDefenderError(f"output already exists: {output}")
    missing = set(expected_keys() if expected is None else expected) - set(pins)
    if missing:
        raise ClosestDefenderError(f"{len(missing)} expected files have no pin")
    staging = output.with_name(f".{output.name}.staging-{os.getpid()}")
    staging.mkdir(parents=True)
    entries: list[dict[str, Any]] = []
    try:
        for key in sorted(pins):
            size, sha = pins[key]
            url = raw_url(key)
            data = fetch(url)
            if len(data) != size or _sha256(data) != sha:
                raise ClosestDefenderError(f"{url} does not match its pin")
            path = _stored(staging, key)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            path.chmod(stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)
            entries.append({"url": url, "size": size, "sha256": sha})
        manifest = {
            "version": VERSION,
            "attribution": ATTRIBUTION,
            "sources": {name: {"repo": r, "commit": c} for name, (r, c) in SOURCES.items()},
            "retrieved_utc": now_fn().astimezone(UTC).isoformat().replace("+00:00", "Z"),
            "files": entries,
        }
        (staging / "manifest.json").write_text(
            json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        (staging / "manifest.json").chmod(stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    staging.rename(output)
    return manifest


def verify(capture_dir: Path, pins: Mapping[PinKey, tuple[int, str]] = PINS) -> None:
    """Raise unless every pinned file is present with its pinned size and digest."""
    for key in sorted(pins):
        path = _stored(capture_dir, key)
        if not path.is_file():
            raise ClosestDefenderError(f"missing {path}")
        data = path.read_bytes()
        if (len(data), _sha256(data)) != pins[key]:
            raise ClosestDefenderError(f"{path} does not match its pin")


# --- Parsing --------------------------------------------------------------------------------


def _count(value: Any, label: str) -> int:
    """A non-negative whole-number count; CSV values may carry a trailing ``.0``."""
    if isinstance(value, bool) or value is None or value == "":
        raise ClosestDefenderError(f"{label}: missing or non-numeric count {value!r}")
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ClosestDefenderError(f"{label}: non-numeric count {value!r}") from exc
    if not isfinite(number) or number < 0 or number != int(number):
        raise ClosestDefenderError(f"{label}: not a non-negative whole count {value!r}")
    return int(number)


def _player_id(value: Any, label: str) -> int:
    player_id = _count(value, label)
    if player_id <= 0:
        raise ClosestDefenderError(f"{label}: non-positive player id {value!r}")
    return player_id


def _check_shot_identity(row: Mapping[str, Any], label: str) -> None:
    if row["fg2a"] + row["fg3a"] != row["fga"] or row["fg2m"] + row["fg3m"] != row["fgm"]:
        raise ClosestDefenderError(f"{label}: 2PT + 3PT does not equal FG")
    if row["fgm"] > row["fga"] or row["fg2m"] > row["fg2a"] or row["fg3m"] > row["fg3a"]:
        raise ClosestDefenderError(f"{label}: makes exceed attempts")


CSV_COLUMNS = {
    "gp": "GP",
    "g": "G",
    "fgm": "FGM",
    "fga": "FGA",
    "fg2m": "2FGM",
    "fg2a": "2FGA",
    "fg3m": "3PM",
    "fg3a": "3PA",
}


def parse_band_csv(
    raw: bytes, season_end: int, season_type: str, band: str, sha: str
) -> list[dict[str, Any]]:
    """One row per player from a gabriel1200 closest-defender CSV."""
    label = f"gabriel:{season_end}:{season_type}:{band}"
    reader = csv.DictReader(io.StringIO(raw.decode("utf-8")))
    required = {"PLAYER_ID", "TEAM", *CSV_COLUMNS.values()}
    missing = required - set(reader.fieldnames or ())
    if missing:
        raise ClosestDefenderError(f"{label}: missing columns {sorted(missing)}")
    rows: list[dict[str, Any]] = []
    seen: set[int] = set()
    for line in reader:
        player_id = _player_id(line["PLAYER_ID"], label)
        if player_id in seen:
            raise ClosestDefenderError(f"{label}: duplicate player {player_id}")
        seen.add(player_id)
        row: dict[str, Any] = {
            "season_end": season_end,
            "season_type": season_type,
            "dimension": "close_def",
            "range_value": BANDS[band],
            "player_id": player_id,
            "team_abbreviation": (line["TEAM"] or "").strip() or None,
        }
        for column, header in CSV_COLUMNS.items():
            row[column] = _count(line[header], f"{label}:{player_id}:{header}")
        _check_shot_identity(row, f"{label}:{player_id}")
        row.update({"source": "gabriel", "source_sha256": sha})
        rows.append(row)
    if not rows:
        raise ClosestDefenderError(f"{label}: no rows")
    return rows


JSON_COLUMNS = {c: c.upper() for c in COUNT_COLUMNS}


def parse_overall_json(
    raw: bytes, season_end: int, season_type: str, sha: str
) -> list[dict[str, Any]]:
    """One row per player from an unfiltered ``leaguedashplayerptshot`` totals payload."""
    label = f"sdv:{season_end}:{season_type}:overall"
    payload = json.loads(raw)
    params = payload.get("parameters") or {}
    expected = {
        "Season": season_string(season_end),
        "SeasonType": SEASON_TYPES[season_type],
        "PerMode": "Totals",
        "LeagueID": "00",
    }
    for name, value in expected.items():
        if params.get(name) != value:
            raise ClosestDefenderError(f"{label}: {name} is {params.get(name)!r}, not {value!r}")
    for name, value in params.items():
        if name not in expected and value not in (None, "", 0):
            raise ClosestDefenderError(f"{label}: filtered payload ({name}={value!r})")
    sets = [s for s in payload.get("resultSets") or [] if s.get("name") == "LeagueDashPTShots"]
    if len(sets) != 1:
        raise ClosestDefenderError(f"{label}: expected one LeagueDashPTShots result set")
    headers = sets[0].get("headers") or []
    required = {"PLAYER_ID", "PLAYER_LAST_TEAM_ABBREVIATION", *JSON_COLUMNS.values()}
    missing = required - set(headers)
    if missing:
        raise ClosestDefenderError(f"{label}: missing headers {sorted(missing)}")
    index = {h: i for i, h in enumerate(headers)}
    rows: list[dict[str, Any]] = []
    seen: set[int] = set()
    for values in sets[0].get("rowSet") or []:
        if len(values) != len(headers):
            raise ClosestDefenderError(f"{label}: row length differs from headers")
        player_id = _player_id(values[index["PLAYER_ID"]], label)
        if player_id in seen:
            raise ClosestDefenderError(f"{label}: duplicate player {player_id}")
        seen.add(player_id)
        team = values[index["PLAYER_LAST_TEAM_ABBREVIATION"]]
        row: dict[str, Any] = {
            "season_end": season_end,
            "season_type": season_type,
            "dimension": OVERALL,
            "range_value": "all",
            "player_id": player_id,
            "team_abbreviation": str(team).strip() if team else None,
        }
        for column, header in JSON_COLUMNS.items():
            row[column] = _count(values[index[header]], f"{label}:{player_id}:{header}")
        _check_shot_identity(row, f"{label}:{player_id}")
        row.update({"source": "sdv", "source_sha256": sha})
        rows.append(row)
    if not rows:
        raise ClosestDefenderError(f"{label}: no rows")
    return rows


def read_rows(
    capture_dir: Path, pins: Mapping[PinKey, tuple[int, str]] = PINS
) -> list[dict[str, Any]]:
    """Verify the capture against the pins and parse every file."""
    verify(capture_dir, pins)
    rows: list[dict[str, Any]] = []
    for key in sorted(pins):
        source, season_end, season_type, band = key
        raw = _stored(capture_dir, key).read_bytes()
        sha = pins[key][1]
        if source == "gabriel":
            rows.extend(parse_band_csv(raw, season_end, season_type, band, sha))
        else:
            rows.extend(parse_overall_json(raw, season_end, season_type, sha))
    return rows


# --- Checks ---------------------------------------------------------------------------------


def player_partition_check(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Each player's band FGA against his overall FGA, per season and season type.

    Raises when a player has band rows but no overall row, or when his bands sum to more than
    ``(1 + PARTITION_TOLERANCE) * overall + PLAYER_SLACK_SHOTS``. Reports how many players fall
    short of their overall total (shots without a tracked defender).
    """
    overall: dict[tuple[int, str, int], int] = {}
    bands: dict[tuple[int, str, int], int] = {}
    for row in rows:
        key = (int(row["season_end"]), str(row["season_type"]), int(row["player_id"]))
        if row["dimension"] == OVERALL:
            overall[key] = int(row["fga"])
        else:
            bands[key] = bands.get(key, 0) + int(row["fga"])
    report: dict[str, dict[str, int]] = {}
    for key, band_fga in sorted(bands.items()):
        label = f"{key[0]}:{key[1]}"
        if key not in overall:
            raise ClosestDefenderError(f"{label}: player {key[2]} has bands but no overall row")
        limit = (1 + PARTITION_TOLERANCE) * overall[key] + PLAYER_SLACK_SHOTS
        if band_fga > limit:
            raise ClosestDefenderError(
                f"{label}: player {key[2]} bands sum to {band_fga} FGA, overall {overall[key]}"
            )
        entry = report.setdefault(label, {"players": 0, "short_of_overall": 0})
        entry["players"] += 1
        entry["short_of_overall"] += int(band_fga < overall[key])
    return report


def schema() -> dict[str, str]:
    columns = {
        "season_end": "INTEGER",
        "season_type": "VARCHAR",
        "dimension": "VARCHAR",
        "range_value": "VARCHAR",
        "player_id": "BIGINT",
        "team_abbreviation": "VARCHAR",
    }
    columns.update({c: "BIGINT" for c in COUNT_COLUMNS})
    columns.update({"source": "VARCHAR", "source_sha256": "VARCHAR"})
    return columns


# --- Build ----------------------------------------------------------------------------------


APPEARANCE_TYPES = {"regular": "regular-season", "playoffs": "playoffs"}


def canonical_ids_by_type(appearances: Path) -> dict[tuple[int, str], set[int]]:
    """(season_end, season type slug) -> player IDs with a canonical #670 appearance."""
    import duckdb

    result = duckdb.connect().execute(
        "select distinct season_end, season_type, player_id from read_parquet(?) "
        "where canonical_played",
        [str(appearances)],
    )
    ids: dict[tuple[int, str], set[int]] = {}
    for season_end, season_type, player_id in result.fetchall():
        slug = APPEARANCE_TYPES.get(str(season_type))
        if slug is not None:
            ids.setdefault((int(season_end), slug), set()).add(int(player_id))
    return ids


def build(
    output: Path,
    *,
    capture_dir: Path,
    appearances: Path,
    pins: Mapping[PinKey, tuple[int, str]] = PINS,
) -> dict[str, Any]:
    """Write ``closest_defender_player_season.parquet`` and ``coverage.json`` into a new dir.

    Every player-season must have a canonical #670 appearance of the same season type: playoff
    rows are checked against playoff appearances, since a few players appear only in the
    playoffs. The build fails if the appearance table lacks a season the rows cover.
    """
    if output.exists():
        raise ClosestDefenderError(f"output already exists: {output}")
    rows = read_rows(capture_dir, pins)
    league = ptshot_partition_check(rows)
    players_check = player_partition_check(rows)
    record: dict[str, Any] = {
        "version": VERSION,
        "attribution": ATTRIBUTION,
        "capture_manifest_sha256": _sha256((capture_dir / "manifest.json").read_bytes()),
        "appearances_sha256": _sha256(appearances.read_bytes()),
        "rows": len(rows),
        "league_partition": league,
        "player_partition": players_check,
        "files": {},
    }
    players = canonical_players(appearances)
    by_type = canonical_ids_by_type(appearances)
    needed = {(int(r["season_end"]), str(r["season_type"])) for r in rows}
    absent = sorted(needed - set(by_type))
    if absent:
        raise ClosestDefenderError(f"appearance table has no canonical games for {absent}")
    unmatched = sorted(
        {
            (int(r["season_end"]), str(r["season_type"]), int(r["player_id"]))
            for r in rows
            if int(r["player_id"]) not in by_type[(int(r["season_end"]), str(r["season_type"]))]
        }
    )
    if unmatched:
        raise ClosestDefenderError(
            f"{len(unmatched)} player-seasons have no canonical appearance, e.g. {unmatched[:3]}"
        )
    regular = [r for r in rows if r["season_type"] == "regular-season"]
    record["join"] = join_coverage(regular, players)
    staging = output.with_name(f".{output.name}.staging-{os.getpid()}")
    staging.mkdir(parents=True)
    try:
        table = staging / "closest_defender_player_season.parquet"
        _write_parquet(rows, schema(), table)
        record["files"][table.name] = _sha256(table.read_bytes())
        (staging / "coverage.json").write_text(
            json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        (staging / "coverage.json").chmod(stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    staging.rename(output)
    return record


# --- CLI ------------------------------------------------------------------------------------


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Closest-defender shot splits (#673).")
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
    print(json.dumps({k: record[k] for k in ("rows", "files")}, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
