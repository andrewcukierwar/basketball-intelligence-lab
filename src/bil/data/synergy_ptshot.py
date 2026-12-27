"""Season-level Synergy play types and closest-defender shot tables (#673).

Two official NBA Stats season tables, used only as lag-1 prior-season features:

* **Synergy play types** (``synergyplaytypes``): per player, team and play type, the
  possessions, points and shooting in 11 offensive and 7 defensive play types. The #673 audit
  found a permitted mirror. SportsDataverse's ``nba_stats_synergy`` release compiles the
  stats.nba.com payloads for 2015-16 to 2025-26. :data:`SYNERGY_PINS` pins the 198
  regular-season ``totals`` assets by size, SHA-256 and release asset ID, and
  :func:`capture_synergy` downloads them from GitHub only.
* **Player shot dashboards** (``leaguedashplayerptshot``): FGA, FGM and 2/3-point splits by
  closest-defender distance, shot clock, dribbles and touch time. No permitted mirror carries
  them, so :func:`ptshot_requests` lists the requests for a maintainer-run capture under
  ADR-0051 (``bil.data.maintainer_capture``): 20 per season, 220 for 2015-16 to 2025-26.

``build`` (offline) writes long player-season tables, a wide play-type profile and a coverage
record. :func:`prior_season_rows` applies the clock: a season's rows are usable only at origins
in a later season. All rows are a retrospective tier (values as served in December 2026,
after any NBA revision or reclassification). The strict as-of tier exists only for a capture
received before the origin, which no historical origin satisfies.

Agents never request NBA hosts. The Synergy download touches only ``github.com`` release
assets; the PtShot capture refuses to run without ``BIL_MAINTAINER_CAPTURE=1`` and
``--confirm-maintainer-run``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import stat
import sys
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from math import isfinite
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from bil.data.local_capture import PoliteClient, fetcher_for_transport, object_path
from bil.data.maintainer_capture import (
    CaptureRequest,
    check_interval,
    first_valid_observations,
    github_fetch,
    guard,
    parse_utc,
    run_capture,
)
from bil.data.synergy_pins_673 import PIN_TABLE

VERSION = "synergy-ptshot-673-v1"
ATTRIBUTION = "NBA.com (Synergy play types via SportsDataverse)"
SDV_REPO = "sportsdataverse/sportsdataverse-data"
SYNERGY_TAG = "nba_stats_synergy"
RELEASE_BASE = f"https://github.com/{SDV_REPO}/releases/download"
STATS_BASE = "https://stats.nba.com/stats"

FIRST_SEASON_END = 2016  # 2015-16, the first Synergy season
LAST_SEASON_END = 2026  # 2025-26, the last complete season
OFFENSIVE_PLAY_TYPES = (
    "cut",
    "handoff",
    "isolation",
    "misc",
    "offrebound",
    "offscreen",
    "postup",
    "prballhandler",
    "prrollman",
    "spotup",
    "transition",
)
DEFENSIVE_PLAY_TYPES = (
    "handoff",
    "isolation",
    "offscreen",
    "postup",
    "prballhandler",
    "prrollman",
    "spotup",
)
SIDES = {"offensive": OFFENSIVE_PLAY_TYPES, "defensive": DEFENSIVE_PLAY_TYPES}

SYNERGY_COUNT_COLUMNS = ("gp", "poss", "pts", "fgm", "fga", "fgmx")
SYNERGY_RATE_COLUMNS = (
    "percentile",
    "poss_pct",
    "ppp",
    "fg_pct",
    "efg_pct",
    "ft_poss_pct",
    "tov_poss_pct",
    "sf_poss_pct",
    "plusone_poss_pct",
    "score_poss_pct",
)
SYNERGY_REQUIRED = (
    "player_id",
    "team_id",
    "play_type",
    "type_grouping",
    "season",
    "season_type",
    "per_mode",
    *SYNERGY_COUNT_COLUMNS,
    *SYNERGY_RATE_COLUMNS,
)


class SynergyPtShotError(RuntimeError):
    """Raised when a pin, payload or store invariant is violated."""


def parse_pin_table(table: str) -> dict[tuple[int, str, str], tuple[str, int, int]]:
    """``(season_end, side, play_type) -> (sha256, size_bytes, release_asset_id)``."""
    pins: dict[tuple[int, str, str], tuple[str, int, int]] = {}
    for line in table.splitlines():
        if not line.strip():
            continue
        season, side, play_type, asset_id, size, sha256 = line.split()
        key = (int(season), side, play_type)
        if key in pins or side not in SIDES or play_type not in SIDES[side]:
            raise SynergyPtShotError(f"bad pin line: {line!r}")
        pins[key] = (sha256, int(size), int(asset_id))
    return pins


# Retrieved 2026-12-16 UTC; see bil.data.synergy_pins_673.
SYNERGY_PINS = parse_pin_table(PIN_TABLE)


def season_string(season_end: int) -> str:
    return f"{season_end - 1}-{season_end % 100:02d}"


# Seasons whose games ran past 31 July: the 2019-20 restart (seeding from 2020-07-30, Finals to
# 2020-10-11). Origins up to the last game date still belong to that season.
LATE_SEASON_LAST_GAME = {2020: date(2020, 10, 11)}


def origin_season_end(origin: date) -> int:
    """NBA season (ending year) an origin date belongs to.

    Seasons turn over on 1 August, except where a season's last game was later
    (:data:`LATE_SEASON_LAST_GAME`): origins up to that date stay in the late season.
    """
    for season_end, last_game in LATE_SEASON_LAST_GAME.items():
        if date(season_end, 8, 1) <= origin <= last_game:
            return season_end
    return origin.year + 1 if origin.month >= 8 else origin.year


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# --- Synergy mirror pin -------------------------------------------------------------------


def synergy_asset_name(season_end: int, side: str, play_type: str) -> str:
    if play_type not in SIDES[side]:
        raise SynergyPtShotError(f"unknown {side} play type {play_type!r}")
    return f"regular-season_{play_type}_{side}_totals_{season_end}.parquet"


def synergy_keys() -> list[tuple[int, str, str]]:
    return [
        (season, side, play_type)
        for season in range(FIRST_SEASON_END, LAST_SEASON_END + 1)
        for side, play_types in SIDES.items()
        for play_type in play_types
    ]


def pins_from_inventory(
    inventory: Sequence[Mapping[str, Any]], fetch: Callable[[str], bytes]
) -> dict[tuple[int, str, str], tuple[str, int, int]]:
    """Build pins from a GitHub release asset listing by downloading and hashing each asset.

    A maintenance helper for a deliberate repin; the result is pasted into ``SYNERGY_PINS``.
    """
    by_name = {str(a["name"]): a for a in inventory}
    pins: dict[tuple[int, str, str], tuple[str, int, int]] = {}
    for key in synergy_keys():
        name = synergy_asset_name(*key)
        if name not in by_name:
            raise SynergyPtShotError(f"release has no asset {name}")
        meta = by_name[name]
        data = fetch(f"{RELEASE_BASE}/{SYNERGY_TAG}/{name}")
        if len(data) != int(meta["size"]):
            raise SynergyPtShotError(f"{name}: downloaded size differs from the listing")
        pins[key] = (_sha256(data), len(data), int(meta["id"]))
    return pins


def _github_fetch(url: str, *, timeout: int = 120) -> bytes:
    if not url.startswith(f"{RELEASE_BASE}/"):
        raise SynergyPtShotError(f"not a SportsDataverse release URL: {url}")
    return github_fetch(url, user_agent="basketball-intelligence-lab-synergy/673", timeout=timeout)


def capture_synergy(
    destination: Path,
    *,
    pins: Mapping[tuple[int, str, str], tuple[str, int, int]] = SYNERGY_PINS,
    fetch: Callable[[str], bytes] = _github_fetch,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> dict[str, Any]:
    """Download the pinned assets into a new directory (read-only files plus ``manifest.json``)."""
    if not pins:
        raise SynergyPtShotError("no Synergy pins")
    if destination.exists():
        raise SynergyPtShotError(f"destination already exists: {destination}")
    staging = destination.with_name(f".{destination.name}.staging-{os.getpid()}")
    staging.mkdir(parents=True)
    artifacts = []
    try:
        for key in sorted(pins):
            sha256, size, asset_id = pins[key]
            name = synergy_asset_name(*key)
            url = f"{RELEASE_BASE}/{SYNERGY_TAG}/{name}"
            data = fetch(url)
            if len(data) != size or _sha256(data) != sha256:
                raise SynergyPtShotError(f"pinned bytes mismatch for {name}")
            path = staging / name
            path.write_bytes(data)
            path.chmod(stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)
            artifacts.append(
                {
                    "season_end": key[0],
                    "side": key[1],
                    "play_type": key[2],
                    "name": name,
                    "url": url,
                    "sha256": sha256,
                    "size_bytes": size,
                    "release_asset_id": asset_id,
                    "retrieved_at": now().isoformat(),
                }
            )
        manifest = {
            "schema_version": 1,
            "issue": 673,
            "version": VERSION,
            "source": f"github.com/{SDV_REPO} ({SYNERGY_TAG})",
            "attribution": ATTRIBUTION,
            "use": "private noncommercial research; zero redistribution (ADR-0051)",
            "captured_at": now().isoformat(),
            "artifacts": artifacts,
        }
        (staging / "manifest.json").write_text(
            json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        (staging / "manifest.json").chmod(stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    staging.rename(destination)
    return manifest


def verify_synergy_capture(
    capture_dir: Path,
    pins: Mapping[tuple[int, str, str], tuple[str, int, int]] = SYNERGY_PINS,
) -> list[dict[str, Any]]:
    """Re-hash every file against the module pins; returns the manifest artifacts."""
    manifest = json.loads((capture_dir / "manifest.json").read_text(encoding="utf-8"))
    artifacts: list[dict[str, Any]] = manifest["artifacts"]
    seen = set()
    for entry in artifacts:
        key = (int(entry["season_end"]), str(entry["side"]), str(entry["play_type"]))
        if key not in pins:
            raise SynergyPtShotError(f"unpinned artifact {entry['name']}")
        sha256, size, asset_id = pins[key]
        data = (capture_dir / synergy_asset_name(*key)).read_bytes()
        if (len(data), _sha256(data), int(entry["release_asset_id"])) != (size, sha256, asset_id):
            raise SynergyPtShotError(f"{entry['name']} does not match its pin")
        seen.add(key)
    missing = set(pins) - seen
    if missing:
        raise SynergyPtShotError(f"{len(missing)} pinned assets missing from {capture_dir}")
    return artifacts


# Synergy rows that carry a non-NBA player ID, keyed by (season_end, source_id, team_id).
# Each was checked by name, team and season against the NBA Stats player_bio and the #670
# appearance table on 2026-12-16 (record §2). An alias applies only to its exact key.
SYNERGY_ID_ALIASES: dict[tuple[int, int, int], int] = {
    (2018, 267634, 1610612746): 1628462,  # Milos Teodosic, LAC
    (2019, 267634, 1610612746): 1628462,  # Milos Teodosic, LAC
    (2021, 2229, 1610612751): 1628455,  # Mike James, BKN
}


def canonical_player_id(season_end: int, source_id: int, team_id: int) -> int:
    return SYNERGY_ID_ALIASES.get((season_end, source_id, team_id), source_id)


def _finite_or_none(value: Any) -> float | None:
    if value is None:
        return None
    number = float(value)
    return number if isfinite(number) else None


def read_synergy_rows(
    capture_dir: Path,
    pins: Mapping[tuple[int, str, str], tuple[str, int, int]] = SYNERGY_PINS,
) -> list[dict[str, Any]]:
    """Long rows, one per (season, player, team, side, play type), checked against the pins."""
    import duckdb

    con = duckdb.connect()
    rows: list[dict[str, Any]] = []
    for entry in verify_synergy_capture(capture_dir, pins):
        season_end, side, play_type = (
            int(entry["season_end"]),
            str(entry["side"]),
            str(entry["play_type"]),
        )
        path = capture_dir / str(entry["name"])
        relation = con.read_parquet(str(path))
        missing = set(SYNERGY_REQUIRED) - set(relation.columns)
        if missing:
            raise SynergyPtShotError(f"{path.name}: missing columns {sorted(missing)}")
        cols = list(SYNERGY_REQUIRED)
        seen: set[tuple[int, int]] = set()
        for values in relation.select(*cols).fetchall():
            raw = dict(zip(cols, values, strict=True))
            if (
                int(raw["season"]) != season_end
                or str(raw["season_type"]) != "regular-season"
                or str(raw["per_mode"]) != "totals"
                or str(raw["type_grouping"]).casefold() != side
            ):
                raise SynergyPtShotError(f"{path.name}: row metadata contradicts the asset name")
            if raw["player_id"] is None or int(raw["player_id"]) <= 0:
                raise SynergyPtShotError(f"{path.name}: missing player_id")
            if raw["team_id"] is None:
                raise SynergyPtShotError(f"{path.name}: missing team_id")
            source_id, team_id = int(raw["player_id"]), int(raw["team_id"])
            player_id = canonical_player_id(season_end, source_id, team_id)
            if (player_id, team_id) in seen:
                raise SynergyPtShotError(f"{path.name}: duplicate player-team {player_id}")
            seen.add((player_id, team_id))
            row: dict[str, Any] = {
                "season_end": season_end,
                "player_id": player_id,
                "source_player_id": source_id,
                "team_id": team_id,
                "side": side,
                "play_type": play_type,
                "synergy_play_type": str(raw["play_type"]),
            }
            for c in SYNERGY_COUNT_COLUMNS:
                row[c] = None if raw[c] is None else int(raw[c])
            for c in SYNERGY_RATE_COLUMNS:
                row[c] = _finite_or_none(raw[c])
            row["source_sha256"] = entry["sha256"]
            rows.append(row)
    return rows


def synergy_profile(rows: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """One wide row per (season, player): possessions, points and share per side and play type.

    Traded players' team rows are summed. A share is a play type's possessions over the
    player's possessions across that side's listed play types. A play type with no row is
    missing (``None``), not zero: the endpoint lists only players with possessions in it.
    """
    totals: dict[tuple[int, int], dict[str, Any]] = {}
    for row in rows:
        target = totals.setdefault(
            (int(row["season_end"]), int(row["player_id"])),
            {"season_end": int(row["season_end"]), "player_id": int(row["player_id"])},
        )
        stem = f"{row['side'][:3]}_{row['play_type']}"
        for measure in ("poss", "pts"):
            value = row[measure]
            if value is not None:
                target[f"{stem}_{measure}"] = target.get(f"{stem}_{measure}", 0) + int(value)
    out: list[dict[str, Any]] = []
    for key in sorted(totals):
        target = totals[key]
        row_out: dict[str, Any] = {"season_end": key[0], "player_id": key[1]}
        for side, play_types in SIDES.items():
            prefix = side[:3]
            observed = [target.get(f"{prefix}_{pt}_poss") for pt in play_types]
            side_total = sum(v for v in observed if v is not None)
            row_out[f"{prefix}_poss_listed"] = (
                side_total if any(v is not None for v in observed) else None
            )
            for pt in play_types:
                poss = target.get(f"{prefix}_{pt}_poss")
                row_out[f"{prefix}_{pt}_poss"] = poss
                row_out[f"{prefix}_{pt}_pts"] = target.get(f"{prefix}_{pt}_pts")
                row_out[f"{prefix}_{pt}_share"] = (
                    poss / side_total if poss is not None and side_total > 0 else None
                )
        out.append(row_out)
    return out


def profile_schema() -> dict[str, str]:
    schema = {"season_end": "INTEGER", "player_id": "BIGINT"}
    for side, play_types in SIDES.items():
        prefix = side[:3]
        schema[f"{prefix}_poss_listed"] = "BIGINT"
        for pt in play_types:
            schema[f"{prefix}_{pt}_poss"] = "BIGINT"
            schema[f"{prefix}_{pt}_pts"] = "BIGINT"
            schema[f"{prefix}_{pt}_share"] = "DOUBLE"
    return schema


def synergy_schema() -> dict[str, str]:
    schema = {
        "season_end": "INTEGER",
        "player_id": "BIGINT",
        "source_player_id": "BIGINT",
        "team_id": "BIGINT",
        "side": "VARCHAR",
        "play_type": "VARCHAR",
        "synergy_play_type": "VARCHAR",
    }
    schema.update({c: "BIGINT" for c in SYNERGY_COUNT_COLUMNS})
    schema.update({c: "DOUBLE" for c in SYNERGY_RATE_COLUMNS})
    schema["source_sha256"] = "VARCHAR"
    return schema


# --- PtShot maintainer-run capture ---------------------------------------------------------

PTSHOT_DIMENSIONS: dict[str, tuple[str | None, tuple[str, ...]]] = {
    "overall": (None, ("all",)),
    "close_def": (
        "CloseDefDistRange",
        ("0-2 Feet - Very Tight", "2-4 Feet - Tight", "4-6 Feet - Open", "6+ Feet - Wide Open"),
    ),
    "shot_clock": (
        "ShotClockRange",
        (
            "24-22",
            "22-18 Very Early",
            "18-15 Early",
            "15-7 Average",
            "7-4 Late",
            "4-0 Very Late",
            "ShotClock Off",
        ),
    ),
    "dribbles": (
        "DribbleRange",
        ("0 Dribbles", "1 Dribble", "2 Dribbles", "3-6 Dribbles", "7+ Dribbles"),
    ),
    "touch_time": (
        "TouchTimeRange",
        ("Touch < 2 Seconds", "Touch 2-6 Seconds", "Touch 6+ Seconds"),
    ),
}
RANGE_PARAMS = tuple(p for p, _ in PTSHOT_DIMENSIONS.values() if p is not None)
SEASON_TYPES = {"regular-season": "Regular Season", "playoffs": "Playoffs"}
PTSHOT_RESULT_SET = "LeagueDashPTShots"
PTSHOT_COUNT_FIELDS = ("GP", "G", "FGM", "FGA", "FG2M", "FG2A", "FG3M", "FG3A")
PTSHOT_DEFAULT_MAX_REQUESTS = 500
PTSHOT_DEFAULT_MIN_INTERVAL = 2.5


@dataclass(frozen=True)
class PtShotSpec:
    season_end: int
    season_type: str  # key of SEASON_TYPES
    dimension: str  # key of PTSHOT_DIMENSIONS
    range_value: str  # "all" for the overall request

    @property
    def key(self) -> str:
        return f"ptshot:{self.season_end}:{self.season_type}:{self.dimension}:{self.range_value}"


def ptshot_params(spec: PtShotSpec) -> dict[str, str]:
    """Every parameter the endpoint takes, empty unless set (stats.nba.com rejects omissions)."""
    if spec.season_type not in SEASON_TYPES:
        raise SynergyPtShotError(f"unknown season type {spec.season_type!r}")
    param, values = PTSHOT_DIMENSIONS[spec.dimension]
    if spec.range_value not in values:
        raise SynergyPtShotError(f"unknown {spec.dimension} range {spec.range_value!r}")
    params = {
        name: ""
        for name in (
            "CloseDefDistRange",
            "College",
            "Conference",
            "Country",
            "DateFrom",
            "DateTo",
            "Division",
            "DraftPick",
            "DraftYear",
            "DribbleRange",
            "GameSegment",
            "GeneralRange",
            "Height",
            "LastNGames",
            "LeagueID",
            "Location",
            "Month",
            "OpponentTeamID",
            "Outcome",
            "PORound",
            "PerMode",
            "Period",
            "PlayerExperience",
            "PlayerPosition",
            "Season",
            "SeasonSegment",
            "SeasonType",
            "ShotClockRange",
            "ShotDistRange",
            "StarterBench",
            "TeamID",
            "TouchTimeRange",
            "VsConference",
            "VsDivision",
            "Weight",
        )
    }
    params.update(
        LeagueID="00",
        PerMode="Totals",
        Season=season_string(spec.season_end),
        SeasonType=SEASON_TYPES[spec.season_type],
    )
    if param is not None:
        params[param] = spec.range_value
    return params


def ptshot_url(spec: PtShotSpec) -> str:
    return f"{STATS_BASE}/leaguedashplayerptshot?{urlencode(ptshot_params(spec))}"


def ptshot_specs(
    seasons: Iterable[int], season_types: Sequence[str] = ("regular-season",)
) -> list[PtShotSpec]:
    specs: list[PtShotSpec] = []
    for season_end in seasons:
        if not FIRST_SEASON_END - 2 <= season_end <= LAST_SEASON_END:
            # Tracking starts in 2013-14; the in-progress season is not a lag-1 prior.
            raise SynergyPtShotError(f"season {season_end} is outside the completed range")
        for season_type in season_types:
            for dimension, (_, values) in PTSHOT_DIMENSIONS.items():
                specs.extend(PtShotSpec(season_end, season_type, dimension, v) for v in values)
    return specs


def _result_set(payload: Any, name: str) -> Mapping[str, Any]:
    if not isinstance(payload, Mapping):
        raise SynergyPtShotError("payload is not an object")
    sets = payload.get("resultSets", payload.get("resultSet"))
    if isinstance(sets, Mapping):
        sets = [sets]
    if not isinstance(sets, list):
        raise SynergyPtShotError("no resultSets")
    for item in sets:
        if isinstance(item, Mapping) and item.get("name") == name:
            return item
    raise SynergyPtShotError(f"no {name} result set")


def parse_ptshot(spec: PtShotSpec, raw: bytes) -> list[dict[str, Any]]:
    """Player rows of one PtShot payload; raises unless it matches the request exactly."""
    payload = json.loads(raw.decode("utf-8"))
    echo = payload.get("parameters") if isinstance(payload, Mapping) else None
    if isinstance(echo, Mapping):
        for name, expected in ptshot_params(spec).items():
            if name in RANGE_PARAMS + ("Season", "SeasonType") and name in echo:
                got = "" if echo[name] is None else str(echo[name])
                if got != expected:
                    raise SynergyPtShotError(f"echoed {name}={got!r}, requested {expected!r}")
    result = _result_set(payload, PTSHOT_RESULT_SET)
    headers = result.get("headers")
    data = result.get("rowSet")
    if not isinstance(headers, list) or not isinstance(data, list):
        raise SynergyPtShotError("result set without headers or rowSet")
    missing = {"PLAYER_ID", "PLAYER_LAST_TEAM_ID", *PTSHOT_COUNT_FIELDS} - set(headers)
    if missing:
        raise SynergyPtShotError(f"missing headers {sorted(missing)}")
    if not data:
        raise SynergyPtShotError("empty rowSet")
    index = {h: i for i, h in enumerate(headers)}
    rows = []
    seen: set[int] = set()
    for values in data:
        if not isinstance(values, list) or len(values) != len(headers):
            raise SynergyPtShotError("row length differs from headers")
        player_id = values[index["PLAYER_ID"]]
        if not isinstance(player_id, int | float) or int(player_id) <= 0:
            raise SynergyPtShotError(f"bad PLAYER_ID {player_id!r}")
        if int(player_id) in seen:
            raise SynergyPtShotError(f"duplicate PLAYER_ID {player_id}")
        seen.add(int(player_id))
        team = values[index["PLAYER_LAST_TEAM_ID"]]
        row: dict[str, Any] = {
            "season_end": spec.season_end,
            "season_type": spec.season_type,
            "dimension": spec.dimension,
            "range_value": spec.range_value,
            "player_id": int(player_id),
            "last_team_id": int(team) if isinstance(team, int | float) and team else None,
        }
        for field_name in PTSHOT_COUNT_FIELDS:
            value = values[index[field_name]]
            if value is None:
                row[field_name.lower()] = None
                continue
            if not isinstance(value, int | float) or not isfinite(value) or value < 0:
                raise SynergyPtShotError(f"bad {field_name} {value!r}")
            row[field_name.lower()] = int(value)
        rows.append(row)
    return rows


def validate_ptshot(spec: PtShotSpec, raw: bytes) -> tuple[bool, str | None]:
    """The capture-time check is the build parser itself, so every captured payload builds."""
    try:
        parse_ptshot(spec, raw)
    except (SynergyPtShotError, ValueError, UnicodeDecodeError) as exc:
        return False, str(exc)
    return True, None


def ptshot_requests(specs: Sequence[PtShotSpec]) -> list[CaptureRequest]:
    requests = []
    for spec in specs:

        def _validator(raw: bytes, _spec: PtShotSpec = spec) -> tuple[bool, str | None]:
            return validate_ptshot(_spec, raw)

        requests.append(
            CaptureRequest(
                key=spec.key,
                url=ptshot_url(spec),
                validator=_validator,
                meta={
                    "endpoint": "leaguedashplayerptshot",
                    "season_end": spec.season_end,
                    "season_type": spec.season_type,
                    "dimension": spec.dimension,
                    "range_value": spec.range_value,
                },
            )
        )
    return requests


def _spec_from_observation(obs: Mapping[str, Any]) -> PtShotSpec:
    spec = PtShotSpec(
        int(obs["season_end"]),
        str(obs["season_type"]),
        str(obs["dimension"]),
        str(obs["range_value"]),
    )
    if spec.key != obs["key"]:
        raise SynergyPtShotError(f"observation key {obs['key']!r} contradicts its fields")
    return spec


def read_ptshot_rows(store: Path) -> list[dict[str, Any]]:
    """Long PtShot rows from the first valid observation of each request."""
    rows: list[dict[str, Any]] = []
    for key, obs in sorted(first_valid_observations(store).items()):
        if not key.startswith("ptshot:"):
            continue
        spec = _spec_from_observation(obs)
        raw = object_path(store, str(obs["sha256"])).read_bytes()
        if _sha256(raw) != obs["sha256"]:
            raise SynergyPtShotError(f"corrupt object for {key}")
        for row in parse_ptshot(spec, raw):
            row["observed_utc"] = obs["observed_utc"]
            row["received_utc"] = obs["received_utc"]
            row["sha256"] = obs["sha256"]
            rows.append(row)
    return rows


def ptshot_schema() -> dict[str, str]:
    schema = {
        "season_end": "INTEGER",
        "season_type": "VARCHAR",
        "dimension": "VARCHAR",
        "range_value": "VARCHAR",
        "player_id": "BIGINT",
        "last_team_id": "BIGINT",
    }
    schema.update({f.lower(): "BIGINT" for f in PTSHOT_COUNT_FIELDS})
    schema.update({"observed_utc": "VARCHAR", "received_utc": "VARCHAR", "sha256": "VARCHAR"})
    return schema


PARTITION_TOLERANCE = 0.02


def ptshot_partition_check(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """League FGA summed over a dimension's ranges, as a ratio of the overall request.

    Each dimension partitions every tracked shot, so the ratio should be about 1. Hard errors:
    a range table without the overall table to check it against; any single range whose
    league FGA reaches the overall FGA (the filter was silently ignored); and a complete
    dimension summing to more than ``1 + PARTITION_TOLERANCE`` times the overall FGA. A ratio
    below 1 is reported, not raised (untracked shots).
    """
    totals: dict[tuple[int, str, str], int] = {}
    ranges: dict[tuple[int, str, str], set[str]] = {}
    range_fga: dict[tuple[int, str, str, str], int] = {}
    for row in rows:
        group = (int(row["season_end"]), str(row["season_type"]), str(row["dimension"]))
        fga_value = int(row["fga"] or 0)
        totals[group] = totals.get(group, 0) + fga_value
        ranges.setdefault(group, set()).add(str(row["range_value"]))
        range_key = (*group, str(row["range_value"]))
        range_fga[range_key] = range_fga.get(range_key, 0) + fga_value
    report: dict[str, Any] = {}
    for (season_end, season_type, dimension), fga in sorted(totals.items()):
        if dimension == "overall":
            continue
        overall = totals.get((season_end, season_type, "overall"))
        label = f"{season_end}:{season_type}:{dimension}"
        if not overall:
            raise SynergyPtShotError(f"{label}: no overall table to check the ranges against")
        for range_value in ranges[(season_end, season_type, dimension)]:
            if range_fga[(season_end, season_type, dimension, range_value)] >= overall:
                raise SynergyPtShotError(
                    f"{label}: range {range_value!r} has the overall FGA (filter ignored)"
                )
        complete = ranges[(season_end, season_type, dimension)] == set(
            PTSHOT_DIMENSIONS[dimension][1]
        )
        ratio = fga / overall
        if complete and ratio > 1 + PARTITION_TOLERANCE:
            raise SynergyPtShotError(f"{label}: ranges sum to {ratio:.3f} x overall FGA")
        report[label] = {"complete": complete, "fga_ratio_to_overall": ratio}
    return report


# --- Clock ----------------------------------------------------------------------------------


def prior_season_rows(
    rows: Iterable[Mapping[str, Any]],
    origin_date: date,
    origin_utc: datetime | None = None,
) -> list[Mapping[str, Any]]:
    """Rows usable at an origin: from an earlier season and, if given, received earlier.

    The lag-1 rule (always applied) keeps ``season_end < origin_season_end(origin_date)``, so a
    season's totals never feed an origin inside that season. With ``origin_utc`` (strict tier)
    a row must also carry a ``received_utc`` earlier than the origin instant; mirror rows carry
    none, so they never pass the strict tier.
    """
    if origin_utc is not None and origin_utc.utcoffset() is None:
        raise SynergyPtShotError("origin_utc must be timezone-aware")
    if origin_utc is not None and not (
        origin_date <= origin_utc.astimezone(UTC).date() <= origin_date + timedelta(days=1)
    ):
        # A UTC instant for a US evening tip can fall on the next calendar day, never later.
        raise SynergyPtShotError("origin_utc must fall on origin_date or the next UTC day")
    limit = origin_season_end(origin_date)
    out: list[Mapping[str, Any]] = []
    for row in rows:
        if int(row["season_end"]) >= limit:
            continue
        if origin_utc is not None:
            received = row.get("received_utc")
            if received is None or parse_utc(str(received)) >= origin_utc:
                continue
        out.append(row)
    return out


# --- Build ----------------------------------------------------------------------------------


def _write_parquet(
    rows: Sequence[Mapping[str, Any]], schema: Mapping[str, str], path: Path
) -> None:
    import tempfile

    import duckdb

    columns_sql = "{" + ", ".join(f"'{c}': '{t}'" for c, t in schema.items()) + "}"
    target = str(path).replace("'", "''")
    order = ", ".join(schema)  # every column, so rebuilds are byte-identical
    with tempfile.TemporaryDirectory(prefix="bil673-build-") as scratch:
        staging = Path(scratch) / "rows.jsonl"
        with staging.open("w", encoding="utf-8") as handle:
            for row in rows:
                extra = set(row) - set(schema)
                if extra:
                    raise SynergyPtShotError(f"columns outside the schema: {sorted(extra)}")
                handle.write(json.dumps({c: row.get(c) for c in schema}) + "\n")
        duckdb.connect().execute(
            f"copy (select * from read_json(?, format='newline_delimited', "
            f"columns={columns_sql}) order by {order}) to '{target}' (format parquet)",
            [str(staging)],
        )
    path.chmod(stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)


def canonical_players(appearances: Path) -> dict[int, dict[int, float]]:
    """season_end -> {player_id: regular-season minutes} for players who appeared (#670)."""
    import duckdb

    result = duckdb.connect().execute(
        "select season_end, player_id, sum(coalesce(minutes, 0)) from read_parquet(?) "
        "where canonical_played and season_type = 'regular' group by all",
        [str(appearances)],
    )
    players: dict[int, dict[int, float]] = {}
    for season_end, player_id, minutes in result.fetchall():
        players.setdefault(int(season_end), {})[int(player_id)] = float(minutes)
    return players


MISSING_MINUTES_FLAG = 1000.0


def join_coverage(
    rows: Iterable[Mapping[str, Any]], players: Mapping[int, Mapping[int, float]]
) -> dict[str, Any]:
    """How the table's (season, player) keys line up with the canonical appearance table.

    ``matched`` counts table keys found among the season's players. ``minutes_share`` is the
    share of the season's regular-season minutes played by players the table lists, and
    ``missing_over_1000_min`` counts players above that many minutes it does not list.
    """
    keys = {(int(r["season_end"]), int(r["player_id"])) for r in rows}
    seasons = sorted({season for season, _ in keys if season in players})
    by_season: dict[str, dict[str, Any]] = {}
    for season in seasons:
        listed = {pid for s, pid in keys if s == season}
        minutes = players[season]
        total_minutes = sum(minutes.values())
        by_season[str(season)] = {
            "players": len(listed),
            "matched": len(listed & set(minutes)),
            "minutes_share": (
                sum(m for pid, m in minutes.items() if pid in listed) / total_minutes
                if total_minutes
                else None
            ),
            "missing_over_1000_min": sum(
                1 for pid, m in minutes.items() if pid not in listed and m > MISSING_MINUTES_FLAG
            ),
        }
    total = sum(int(b["players"]) for b in by_season.values())
    matched = sum(int(b["matched"]) for b in by_season.values())
    return {
        "by_season": by_season,
        "players": total,
        "matched": matched,
        "match_rate": matched / total if total else None,
    }


def build(
    output: Path,
    *,
    synergy_dir: Path | None,
    ptshot_store: Path | None,
    appearances: Path | None,
    synergy_pins: Mapping[tuple[int, str, str], tuple[str, int, int]] = SYNERGY_PINS,
) -> dict[str, Any]:
    """Write the requested tables and ``coverage.json`` into a new directory."""
    if output.exists():
        raise SynergyPtShotError(f"output already exists: {output}")
    if synergy_dir is None and ptshot_store is None:
        raise SynergyPtShotError("nothing to build")
    players = canonical_players(appearances) if appearances is not None else None
    staging = output.with_name(f".{output.name}.staging-{os.getpid()}")
    staging.mkdir(parents=True)
    record: dict[str, Any] = {"version": VERSION, "attribution": ATTRIBUTION, "files": {}}
    try:
        if synergy_dir is not None:
            rows = read_synergy_rows(synergy_dir, synergy_pins)
            profile = synergy_profile(rows)
            _write_parquet(rows, synergy_schema(), staging / "synergy_player_team_season.parquet")
            _write_parquet(profile, profile_schema(), staging / "synergy_player_profile.parquet")
            record["synergy"] = {
                "capture_manifest_sha256": _sha256((synergy_dir / "manifest.json").read_bytes()),
                "rows": len(rows),
                "profile_rows": len(profile),
                "rows_by_season": _count_by(rows, "season_end"),
                "join": join_coverage(rows, players) if players is not None else None,
            }
            join = record["synergy"]["join"]
            if join is not None and join["matched"] != join["players"]:
                raise SynergyPtShotError(
                    "Synergy IDs without a canonical appearance; verify and extend "
                    "SYNERGY_ID_ALIASES before building"
                )
        if ptshot_store is not None:
            pt_rows = read_ptshot_rows(ptshot_store)
            if not pt_rows:
                raise SynergyPtShotError("no valid PtShot observations in store")
            partition = ptshot_partition_check(pt_rows)
            _write_parquet(pt_rows, ptshot_schema(), staging / "ptshot_player_season.parquet")
            record["ptshot"] = {
                "rows": len(pt_rows),
                "requests_built": len(
                    {
                        (r["season_end"], r["season_type"], r["dimension"], r["range_value"])
                        for r in pt_rows
                    }
                ),
                "partition": partition,
                "join": join_coverage(pt_rows, players) if players is not None else None,
            }
        for path in sorted(staging.glob("*.parquet")):
            record["files"][path.name] = _sha256(path.read_bytes())
        (staging / "coverage.json").write_text(
            json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        (staging / "coverage.json").chmod(stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    staging.rename(output)
    return record


def _count_by(rows: Iterable[Mapping[str, Any]], column: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for row in rows:
        counts[str(row[column])] = counts.get(str(row[column]), 0) + 1
    return dict(sorted(counts.items()))


# --- CLI ------------------------------------------------------------------------------------


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Synergy play types and PtShot tables (#673).")
    sub = parser.add_subparsers(dest="command", required=True)

    syn = sub.add_parser("capture-synergy", help="download the pinned mirror assets (GitHub)")
    syn.add_argument("destination", type=Path)

    pt = sub.add_parser("capture-ptshot", help="maintainer-run PtShot capture (stats.nba.com)")
    pt.add_argument("store", type=Path)
    pt.add_argument("--first-season", type=int, default=FIRST_SEASON_END)
    pt.add_argument("--last-season", type=int, default=LAST_SEASON_END)
    pt.add_argument("--season-types", default="regular-season")
    pt.add_argument("--pilot", action="store_true", help="one season, overall and close_def")
    pt.add_argument("--min-interval", type=float, default=PTSHOT_DEFAULT_MIN_INTERVAL)
    pt.add_argument("--max-requests", type=int, default=PTSHOT_DEFAULT_MAX_REQUESTS)
    pt.add_argument("--transport", choices=("urllib", "urlsession"), default="urllib")
    pt.add_argument("--confirm-maintainer-run", action="store_true")

    bld = sub.add_parser("build", help="offline: tables and coverage")
    bld.add_argument("output", type=Path)
    bld.add_argument("--synergy", type=Path, default=None)
    bld.add_argument("--ptshot-store", type=Path, default=None)
    bld.add_argument("--appearances", type=Path, default=None)

    args = parser.parse_args(argv)
    if args.command == "capture-synergy":
        manifest = capture_synergy(args.destination)
        print(json.dumps({"artifacts": len(manifest["artifacts"])}, indent=2))
        return 0
    if args.command == "capture-ptshot":
        guard(os.environ, args.confirm_maintainer_run, what="#673 PtShot")
        check_interval(args.min_interval)
        season_types = [s for s in args.season_types.split(",") if s]
        specs = ptshot_specs(range(args.first_season, args.last_season + 1), season_types)
        if args.pilot:
            specs = [
                s
                for s in specs
                if s.season_end == args.last_season
                and s.season_type == season_types[0]
                and s.dimension in ("overall", "close_def")
            ]
        manifest = run_capture(
            args.store,
            ptshot_requests(specs),
            client=PoliteClient(
                fetcher=fetcher_for_transport(args.transport), min_interval=args.min_interval
            ),
            version=VERSION,
            attribution="NBA.com",
            max_requests=args.max_requests,
            confirmed=args.confirm_maintainer_run,
            log=sys.stderr,
        )
        print(json.dumps(manifest, indent=2, sort_keys=True))
        return 0 if manifest["stop_reason"] != "consecutive_failures" else 2
    record = build(
        args.output,
        synergy_dir=args.synergy,
        ptshot_store=args.ptshot_store,
        appearances=args.appearances,
    )
    print(json.dumps(record, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
