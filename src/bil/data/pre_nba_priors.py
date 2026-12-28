"""Pre-NBA priors: NCAA season lines and G League game logs keyed to NBA ``player_id`` (#674).

Two sources, both used only for games played strictly before the origin:

* **NCAA men's basketball.** SportsDataverse's ``ncaa_mbb_player_box`` release compiles
  stats.ncaa.org player box scores (ending years 2010-2026). The #674 audit found an ID chain
  to the NBA, and this module adds no name matching of its own:

  - The ``mbb_player_crosswalk`` maps a season's stats.ncaa.org player ID to an ESPN athlete
    ID. The publisher does not document how.
  - ESPN keeps one athlete ID across college and the NBA for recent cohorts (**Inferred**).
  - ``nba_player_crosswalk`` maps that ESPN ID to the NBA ``player_id``. The publisher built that
    link by matching name, game, team and jersey, so only its ``exact_name`` and
    ``espn_id_carry`` rows are used (:data:`ACCEPTED_NBA_MATCH_METHODS`).
  - A surname check only **removes** links. It is not a wrong-person guard, because common
    surnames pass it.
  :data:`MIRROR_PINS` pins every asset by size, SHA-256 and release asset ID, and
  :func:`capture_mirror` downloads them from GitHub only.
* **G League.** No permitted mirror carries G League logs. :func:`gleague_requests` lists the
  ``leaguegamelog?LeagueID=20&PlayerOrTeam=P`` requests (one per season and season type, 22 for
  2015-16 to 2025-26) for a maintainer-run capture under ADR-0051. G League logs use NBA person
  IDs (**Inferred**; the build reports the overlap with NBA appearances).

Clock. :func:`ncaa_rows_as_of` keeps an NCAA season line only if its last game is strictly
before the origin date; :func:`gleague_rows_as_of` does the same per game and, given an origin
instant, also requires the capture to have been received before it. All rows are a
retrospective tier (values as served at capture).

Agents never request NBA hosts. The G League capture refuses to run without
``BIL_MAINTAINER_CAPTURE=1`` and ``--confirm-maintainer-run``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import stat
import sys
import unicodedata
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
    iter_observations,
    parse_utc,
    run_capture,
)
from bil.data.pre_nba_pins_674 import PIN_TABLE

VERSION = "pre-nba-priors-674-v1"
SDV_REPO = "sportsdataverse/sportsdataverse-data"
RELEASE_BASE = f"https://github.com/{SDV_REPO}/releases/download"
STATS_BASE = "https://stats.nba.com/stats"

# kind -> (release tag, asset name pattern, ending years)
MIRROR_KINDS: dict[str, tuple[str, str, range]] = {
    "ncaa_box": ("ncaa_mbb_player_box", "ncaa_mbb_player_box_{year}.parquet", range(2010, 2027)),
    "mbb_crosswalk": ("mbb_crosswalk", "mbb_player_crosswalk_{year}.parquet", range(2010, 2027)),
    "nba_crosswalk": ("nba_crosswalk", "nba_player_crosswalk_{year}.parquet", range(2002, 2028)),
}

NCAA_COUNT_COLUMNS = (
    "mins",
    "o_poss",
    "pts",
    "orb",
    "drb",
    "ast",
    "stl",
    "blk",
    "tov",
    "pf",
    "fgm",
    "fga",
    "tpm",
    "tpa",
    "ftm",
    "fta",
    "rimm",
    "rima",
    "midm",
    "mida",
)


class PreNbaError(RuntimeError):
    """Raised when a pin, payload or store invariant is violated."""


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def season_string(season_end: int) -> str:
    return f"{season_end - 1}-{season_end % 100:02d}"


# --- Mirror pins and capture ----------------------------------------------------------------


def parse_pin_table(table: str) -> dict[tuple[str, int], tuple[str, int, int]]:
    """``(kind, year) -> (sha256, size_bytes, release_asset_id)``."""
    pins: dict[tuple[str, int], tuple[str, int, int]] = {}
    for line in table.splitlines():
        if not line.strip():
            continue
        kind, year, asset_id, size, sha256 = line.split()
        key = (kind, int(year))
        if key in pins or kind not in MIRROR_KINDS or int(year) not in MIRROR_KINDS[kind][2]:
            raise PreNbaError(f"bad pin line: {line!r}")
        pins[key] = (sha256, int(size), int(asset_id))
    return pins


# Retrieved 2026-12-16 UTC; see bil.data.pre_nba_pins_674.
MIRROR_PINS = parse_pin_table(PIN_TABLE)


def asset(kind: str, year: int) -> tuple[str, str]:
    tag, pattern, _ = MIRROR_KINDS[kind]
    name = pattern.format(year=year)
    return name, f"{RELEASE_BASE}/{tag}/{name}"


def mirror_keys() -> list[tuple[str, int]]:
    return [(kind, year) for kind, (_, _, years) in MIRROR_KINDS.items() for year in years]


def pins_from_inventories(
    inventories: Mapping[str, Sequence[Mapping[str, Any]]], fetch: Callable[[str], bytes]
) -> dict[tuple[str, int], tuple[str, int, int]]:
    """Pins from GitHub release listings (tag -> assets) by downloading and hashing each asset."""
    pins: dict[tuple[str, int], tuple[str, int, int]] = {}
    for kind, year in mirror_keys():
        tag = MIRROR_KINDS[kind][0]
        name, url = asset(kind, year)
        listing = {str(a["name"]): a for a in inventories[tag]}
        if name not in listing:
            raise PreNbaError(f"release {tag} has no asset {name}")
        data = fetch(url)
        if len(data) != int(listing[name]["size"]):
            raise PreNbaError(f"{name}: downloaded size differs from the listing")
        pins[(kind, year)] = (_sha256(data), len(data), int(listing[name]["id"]))
    return pins


def _github_fetch(url: str, *, timeout: int = 300) -> bytes:
    if not url.startswith(f"{RELEASE_BASE}/"):
        raise PreNbaError(f"not a SportsDataverse release URL: {url}")
    return github_fetch(url, user_agent="basketball-intelligence-lab-prenba/674", timeout=timeout)


def capture_mirror(
    destination: Path,
    *,
    pins: Mapping[tuple[str, int], tuple[str, int, int]] = MIRROR_PINS,
    fetch: Callable[[str], bytes] = _github_fetch,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> dict[str, Any]:
    """Download the pinned assets into a new directory (read-only files plus ``manifest.json``)."""
    if not pins:
        raise PreNbaError("no pins")
    if destination.exists():
        raise PreNbaError(f"destination already exists: {destination}")
    staging = destination.with_name(f".{destination.name}.staging-{os.getpid()}")
    staging.mkdir(parents=True)
    artifacts = []
    try:
        for kind, year in sorted(pins):
            sha256, size, asset_id = pins[(kind, year)]
            name, url = asset(kind, year)
            data = fetch(url)
            if len(data) != size or _sha256(data) != sha256:
                raise PreNbaError(f"pinned bytes mismatch for {name}")
            path = staging / name
            path.write_bytes(data)
            path.chmod(stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)
            artifacts.append(
                {
                    "kind": kind,
                    "year": year,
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
            "issue": 674,
            "version": VERSION,
            "source": f"github.com/{SDV_REPO}",
            "attribution": "stats.ncaa.org, ESPN and NBA.com identifiers via SportsDataverse",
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


def verify_mirror(
    capture_dir: Path, pins: Mapping[tuple[str, int], tuple[str, int, int]] = MIRROR_PINS
) -> dict[tuple[str, int], Path]:
    """Re-hash every captured file against the pins; returns ``(kind, year) -> path``."""
    manifest = json.loads((capture_dir / "manifest.json").read_text(encoding="utf-8"))
    paths: dict[tuple[str, int], Path] = {}
    for entry in manifest["artifacts"]:
        key = (str(entry["kind"]), int(entry["year"]))
        if key not in pins:
            raise PreNbaError(f"unpinned artifact {entry['name']}")
        sha256, size, asset_id = pins[key]
        path = capture_dir / asset(*key)[0]
        data = path.read_bytes()
        if (len(data), _sha256(data), int(entry["release_asset_id"])) != (size, sha256, asset_id):
            raise PreNbaError(f"{entry['name']} does not match its pin")
        paths[key] = path
    missing = set(pins) - set(paths)
    if missing:
        raise PreNbaError(f"{len(missing)} pinned assets missing from {capture_dir}")
    return paths


# --- NCAA identity and season lines ---------------------------------------------------------

_SUFFIXES = {"jr", "sr", "ii", "iii", "iv", "v"}
# nba_player_crosswalk match methods accepted for the ESPN -> NBA link. Excluded: fuzzy_jw
# (Jaro-Winkler) and name_order, which are fuzzier name matches.
ACCEPTED_NBA_MATCH_METHODS = ("exact_name", "espn_id_carry")


def name_tokens(name: str | None) -> list[str]:
    """Lower-case, accent-free name tokens with generational suffixes and punctuation removed."""
    if not name:
        return []
    text = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode("ascii")
    return [t for t in re.split(r"[^a-z]+", text.casefold()) if t and t not in _SUFFIXES]


def surnames_agree(a: str | None, b: str | None) -> bool:
    """Either name's last token appears among the other's tokens.

    Accepts suffix and spelling-of-punctuation variants and an added second surname
    ("David Jones" / "David Jones Garcia"); rejects different people sharing an ID.
    """
    ta, tb = name_tokens(a), name_tokens(b)
    return bool(ta and tb) and (ta[-1] in tb or tb[-1] in ta)


@dataclass(frozen=True)
class IdentityMaps:
    ncaa_to_espn: dict[tuple[int, str], str]  # (season, stats.ncaa.org id) -> ESPN athlete id
    espn_to_nba: dict[str, tuple[int, tuple[str, ...]]]  # ESPN id -> (NBA player_id, names)
    quarantined: dict[str, int]


def _one_to_one(pairs: Iterable[tuple[Any, Any]]) -> tuple[dict[Any, Any], int]:
    """Keep pairs whose left and right each map to exactly one partner; count the rest."""
    left: dict[Any, set[Any]] = {}
    right: dict[Any, set[Any]] = {}
    for a, b in pairs:
        left.setdefault(a, set()).add(b)
        right.setdefault(b, set()).add(a)
    kept = {
        a: next(iter(bs))
        for a, bs in left.items()
        if len(bs) == 1 and len(right[next(iter(bs))]) == 1
    }
    return kept, len(left) - len(kept)


def identity_maps(paths: Mapping[tuple[str, int], Path]) -> IdentityMaps:
    import duckdb

    con = duckdb.connect()
    nba_files = [str(p) for (k, _), p in sorted(paths.items()) if k == "nba_crosswalk"]
    methods = list(ACCEPTED_NBA_MATCH_METHODS)
    excluded = con.execute(
        "select count(distinct espn_athlete_id) from read_parquet(?, union_by_name=true) "
        "where nba_player_id is not null and match_method not in (select unnest(?))",
        [nba_files, methods],
    ).fetchall()[0][0]
    nba_rows = con.execute(
        "select distinct espn_athlete_id, cast(nba_player_id as bigint), nba_player_name "
        "from read_parquet(?, union_by_name=true) where espn_athlete_id is not null and "
        "nba_player_id is not null and match_method in (select unnest(?))",
        [nba_files, methods],
    ).fetchall()
    # ESPN -> NBA must be a function. One NBA player may have several ESPN IDs; that is
    # checked per NCAA season in link_ncaa.
    targets: dict[str, set[int]] = {}
    names: dict[str, set[str]] = {}
    for e, n, name in nba_rows:
        targets.setdefault(str(e), set()).add(int(n))
        names.setdefault(str(e), set()).add(str(name or ""))
    espn_to_nba = {
        e: (next(iter(ns)), tuple(sorted(names[e]))) for e, ns in targets.items() if len(ns) == 1
    }
    nba_conflicts = len(targets) - len(espn_to_nba)

    ncaa_to_espn: dict[tuple[int, str], str] = {}
    ncaa_conflicts = 0
    for (kind, year), path in sorted(paths.items()):
        if kind != "mbb_crosswalk":
            continue
        pairs = con.execute(
            "select distinct ncaa_player_id, espn_athlete_id from read_parquet(?) "
            "where ncaa_player_id is not null and espn_athlete_id is not null",
            [str(path)],
        ).fetchall()
        kept, conflicts = _one_to_one((str(a), str(b)) for a, b in pairs)
        ncaa_conflicts += conflicts
        ncaa_to_espn.update({(year, a): b for a, b in kept.items()})
    return IdentityMaps(
        ncaa_to_espn,
        espn_to_nba,
        {
            "espn_ids_with_several_nba_ids": nba_conflicts,
            "ncaa_espn_not_one_to_one": ncaa_conflicts,
            "espn_ids_with_excluded_match_rows": int(excluded),
        },
    )


def rows_without_player_id(path: Path) -> int:
    """Box rows with no stats.ncaa.org player ID; they cannot be linked and are dropped."""
    import duckdb

    count = (
        duckdb.connect()
        .execute("select count(*) from read_parquet(?) where player_id is null", [str(path)])
        .fetchall()[0][0]
    )
    return int(count)


def ncaa_season_lines(path: Path, season_end: int) -> list[dict[str, Any]]:
    """Per (stats.ncaa.org player, team) season sums from one box-score file."""
    import duckdb

    sums = ", ".join(f"sum({c}) as {c}" for c in NCAA_COUNT_COLUMNS)
    result = duckdb.connect().execute(
        f"select cast(player_id as varchar), cast(team_ncaa_team_id as varchar), "
        f"any_value(clean_name), any_value(team), count(distinct contest_id), "
        f"min(strptime(game_date, '%m/%d/%Y'))::date, "
        f"max(strptime(game_date, '%m/%d/%Y'))::date, {sums} "
        "from read_parquet(?) where player_id is not null group by 1, 2",
        [str(path)],
    )
    head = ("ncaa_player_id", "ncaa_team_id", "ncaa_name", "ncaa_team", "games")
    out = []
    for values in result.fetchall():
        row = dict(zip(head, values[:5], strict=True))
        row["ncaa_season_end"] = season_end
        row["first_game_date"] = values[5]
        row["last_game_date"] = values[6]
        for c, v in zip(NCAA_COUNT_COLUMNS, values[7:], strict=True):
            row[c] = None if v is None or not isfinite(float(v)) else float(v)
        out.append(row)
    return out


def link_ncaa(
    lines: Iterable[dict[str, Any]], maps: IdentityMaps
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Attach NBA IDs through the crosswalk chain; drop links whose surnames disagree."""
    candidates: list[dict[str, Any]] = []
    counts = {
        "lines": 0,
        "with_espn": 0,
        "with_nba": 0,
        "surname_conflict": 0,
        "several_ncaa_ids_in_one_season": 0,
    }
    for row in lines:
        counts["lines"] += 1
        espn = maps.ncaa_to_espn.get((int(row["ncaa_season_end"]), str(row["ncaa_player_id"])))
        if espn is None:
            continue
        counts["with_espn"] += 1
        nba = maps.espn_to_nba.get(espn)
        if nba is None:
            continue
        if not any(surnames_agree(row["ncaa_name"], name) for name in nba[1]):
            counts["surname_conflict"] += 1
            continue
        candidates.append({**row, "espn_athlete_id": espn, "player_id": nba[0]})
    # One NBA player, one stats.ncaa.org ID per season; otherwise drop that player-season.
    ids: dict[tuple[int, int], set[str]] = {}
    for row in candidates:
        key = (int(row["player_id"]), int(row["ncaa_season_end"]))
        ids.setdefault(key, set()).add(str(row["ncaa_player_id"]))
    linked = []
    for row in candidates:
        if len(ids[(int(row["player_id"]), int(row["ncaa_season_end"]))]) > 1:
            counts["several_ncaa_ids_in_one_season"] += 1
            continue
        linked.append(row)
    counts["with_nba"] = len(linked)
    keys = [(r["player_id"], r["ncaa_season_end"], r["ncaa_team_id"]) for r in linked]
    if len(set(keys)) != len(keys):
        raise PreNbaError("duplicate (player_id, ncaa_season_end, ncaa_team_id) lines")
    return linked, counts


def ncaa_schema() -> dict[str, str]:
    schema = {
        "player_id": "BIGINT",
        "ncaa_season_end": "INTEGER",
        "ncaa_player_id": "VARCHAR",
        "espn_athlete_id": "VARCHAR",
        "ncaa_team_id": "VARCHAR",
        "ncaa_team": "VARCHAR",
        "ncaa_name": "VARCHAR",
        "games": "BIGINT",
        "first_game_date": "DATE",
        "last_game_date": "DATE",
    }
    schema.update({c: "DOUBLE" for c in NCAA_COUNT_COLUMNS})
    return schema


def ncaa_rows_as_of(
    rows: Iterable[Mapping[str, Any]], origin_date: date
) -> list[Mapping[str, Any]]:
    """NCAA season lines whose every game was played strictly before the origin date."""
    return [r for r in rows if _as_date(r["last_game_date"]) < origin_date]


def _as_date(value: Any) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])


# --- G League maintainer-run capture --------------------------------------------------------

GLEAGUE_SEASON_TYPES = {"regular-season": "Regular Season", "playoffs": "Playoffs"}
GLEAGUE_TYPE_DIGIT = {"regular-season": "2", "playoffs": "4"}
GLEAGUE_FIRST_SEASON = 2016
GLEAGUE_LAST_SEASON = 2026
GLEAGUE_RESULT_SET = "LeagueGameLog"
GLEAGUE_COUNT_FIELDS = (
    "FGM",
    "FGA",
    "FG3M",
    "FG3A",
    "FTM",
    "FTA",
    "OREB",
    "DREB",
    "REB",
    "AST",
    "STL",
    "BLK",
    "TOV",
    "PF",
    "PTS",
)
GLEAGUE_REQUIRED = ("PLAYER_ID", "TEAM_ID", "GAME_ID", "GAME_DATE", "MIN", *GLEAGUE_COUNT_FIELDS)
GAME_ID_RE = re.compile(r"^\d{10}$")


@dataclass(frozen=True)
class GLeagueSpec:
    season_end: int
    season_type: str  # key of GLEAGUE_SEASON_TYPES

    @property
    def key(self) -> str:
        return f"gleague:{self.season_end}:{self.season_type}"


def gleague_params(spec: GLeagueSpec) -> dict[str, str]:
    if spec.season_type not in GLEAGUE_SEASON_TYPES:
        raise PreNbaError(f"unknown season type {spec.season_type!r}")
    return {
        "Counter": "0",
        "DateFrom": "",
        "DateTo": "",
        "Direction": "ASC",
        "LeagueID": "20",
        "PlayerOrTeam": "P",
        "Season": season_string(spec.season_end),
        "SeasonType": GLEAGUE_SEASON_TYPES[spec.season_type],
        "Sorter": "DATE",
    }


def gleague_url(spec: GLeagueSpec) -> str:
    return f"{STATS_BASE}/leaguegamelog?{urlencode(gleague_params(spec))}"


def gleague_specs(
    seasons: Iterable[int], season_types: Sequence[str] = tuple(GLEAGUE_SEASON_TYPES)
) -> list[GLeagueSpec]:
    specs: list[GLeagueSpec] = []
    for season_end in seasons:
        if not GLEAGUE_FIRST_SEASON <= season_end <= GLEAGUE_LAST_SEASON:
            raise PreNbaError(f"season {season_end} is outside the completed range")
        specs.extend(GLeagueSpec(season_end, t) for t in season_types)
    return specs


def _minutes(raw: Any) -> float | None:
    """Minutes as a number or ``MM:SS``; raises on anything negative, non-finite or malformed."""
    if raw is None or raw == "":
        return None
    if isinstance(raw, bool):
        raise PreNbaError(f"bad MIN {raw!r}")
    if isinstance(raw, int | float):
        value = float(raw)
    else:
        text = str(raw).strip()
        match = re.fullmatch(r"(\d+):([0-5]\d)", text)
        if match:
            return int(match.group(1)) + int(match.group(2)) / 60
        if not re.fullmatch(r"\d+(\.\d+)?", text):
            raise PreNbaError(f"bad MIN {raw!r}")
        value = float(text)
    if not isfinite(value) or value < 0:
        raise PreNbaError(f"bad MIN {raw!r}")
    return value


def parse_gleague(spec: GLeagueSpec, raw: bytes) -> list[dict[str, Any]]:
    """Player-game rows of one G League game log; raises unless it matches the request."""
    payload = json.loads(raw.decode("utf-8"))
    if not isinstance(payload, Mapping):
        raise PreNbaError("payload is not an object")
    echo = payload.get("parameters")
    if isinstance(echo, Mapping):
        for name in ("LeagueID", "Season", "SeasonType", "PlayerOrTeam"):
            if name in echo and str(echo[name]) != gleague_params(spec)[name]:
                raise PreNbaError(f"echoed {name}={echo[name]!r}, requested a G League log")
    sets = payload.get("resultSets", payload.get("resultSet"))
    if isinstance(sets, Mapping):
        sets = [sets]
    result = next(
        (s for s in sets or [] if isinstance(s, Mapping) and s.get("name") == GLEAGUE_RESULT_SET),
        None,
    )
    if result is None:
        raise PreNbaError(f"no {GLEAGUE_RESULT_SET} result set")
    headers, data = result.get("headers"), result.get("rowSet")
    if not isinstance(headers, list) or not isinstance(data, list):
        raise PreNbaError("result set without headers or rowSet")
    missing = set(GLEAGUE_REQUIRED) - set(headers)
    if missing:
        raise PreNbaError(f"missing headers {sorted(missing)}")
    if not data:
        raise PreNbaError("empty rowSet")
    index = {h: i for i, h in enumerate(headers)}
    # League "20", season-type digit, then the season's starting year: Inferred from the NBA
    # pattern ("0022400001" = league 00, regular season, 2024-25); the pilot confirms it.
    expected_prefix = f"20{GLEAGUE_TYPE_DIGIT[spec.season_type]}{(spec.season_end - 1) % 100:02d}"
    rows: list[dict[str, Any]] = []
    seen: set[tuple[int, str]] = set()
    for values in data:
        if not isinstance(values, list) or len(values) != len(headers):
            raise PreNbaError("row length differs from headers")
        game_id = str(values[index["GAME_ID"]])
        if not GAME_ID_RE.match(game_id) or game_id[:5] != expected_prefix:
            # e.g. an NBA ID ("00...") means the server ignored LeagueID=20.
            raise PreNbaError(f"game ID {game_id!r} is not a {expected_prefix}... G League game")
        player_id, team_id = values[index["PLAYER_ID"]], values[index["TEAM_ID"]]
        for label, value in (("PLAYER_ID", player_id), ("TEAM_ID", team_id)):
            if isinstance(value, bool) or not isinstance(value, int | float) or int(value) <= 0:
                raise PreNbaError(f"bad {label} {value!r}")
        key = (int(player_id), game_id)
        if key in seen:
            raise PreNbaError(f"duplicate player-game {key}")
        seen.add(key)
        row: dict[str, Any] = {
            "season_end": spec.season_end,
            "season_type": spec.season_type,
            "game_id": game_id,
            "game_date": _as_date(values[index["GAME_DATE"]]).isoformat(),
            "player_id": key[0],
            "team_id": int(team_id),
            "minutes": _minutes(values[index["MIN"]]),
        }
        for field_name in GLEAGUE_COUNT_FIELDS:
            value = values[index[field_name]]
            if value is not None and (
                isinstance(value, bool)
                or not isinstance(value, int | float)
                or not isfinite(value)
                or value < 0
            ):
                raise PreNbaError(f"bad {field_name} {value!r}")
            row[field_name.lower()] = None if value is None else int(value)
        rows.append(row)
    return rows


def validate_gleague(spec: GLeagueSpec, raw: bytes) -> tuple[bool, str | None]:
    """The capture-time check is the build parser itself, so every captured payload builds."""
    try:
        parse_gleague(spec, raw)
    except (PreNbaError, ValueError, TypeError, UnicodeDecodeError) as exc:
        return False, str(exc)
    return True, None


def gleague_requests(specs: Sequence[GLeagueSpec]) -> list[CaptureRequest]:
    requests = []
    for spec in specs:

        def _validator(raw: bytes, _spec: GLeagueSpec = spec) -> tuple[bool, str | None]:
            return validate_gleague(_spec, raw)

        requests.append(
            CaptureRequest(
                key=spec.key,
                url=gleague_url(spec),
                validator=_validator,
                meta={
                    "endpoint": "leaguegamelog",
                    "season_end": spec.season_end,
                    "season_type": spec.season_type,
                },
            )
        )
    return requests


# The archived 2021-22 log has eleven negative minutes and a fifth game
# with incomplete team minutes. Never relax validation for arbitrary captures.
_REJECTED_SHA = "469f9f216ba17c65832ece4af8f62c9a4410526b81a0aeb15124df95bf06d55d"
_REJECTED_SPEC = GLeagueSpec(2022, "regular-season")
_INCOMPLETE = {"2022100402", "2022100417", "2022100457", "2022100498", "2022100503"}


_ESPN_PIN = "158f133cb4561965b098b9c80eeeb53b828b668f59aa4bfe464f46cffad8a9fe"
_EVENTS = {
    "2022100402": 401369014,
    "2022100417": 401369029,
    "2022100457": 401369069,
    "2022100498": 401369110,
    "2022100503": 401369115,
}


def _replace_boxes(
    path: Path, excluded: list[dict[str, Any]], obs: dict[str, Any]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Only use the archived ESPN boxes as complete, separately attributed replacements."""
    import duckdb

    if _sha256(path.read_bytes()) != _ESPN_PIN:
        raise PreNbaError("unexpected ESPN box archive")
    with duckdb.connect() as db:
        result = db.execute(
            """select * from read_parquet(?) where season_end=2022
            and season_type='regular-season' and event_id in (select unnest(?))""",
            [str(path), list(_EVENTS.values())],
        )
        cols = [c[0] for c in result.description]
        boxes = [dict(zip(cols, v, strict=True)) for v in result.fetchall()]
    return _match_boxes(excluded, boxes, obs)


def _match_boxes(
    excluded: list[dict[str, Any]], boxes: list[dict[str, Any]], obs: dict[str, Any]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    kept, links = [], []
    teams: dict[tuple[str, bool], set[tuple[int, int]]] = {}
    for x in excluded:
        gid, pid = x["GAME_ID"], x["PLAYER_ID"]
        home = "vs." in x["MATCHUP"]
        matches = [
            y
            for y in boxes
            if y["event_id"] == _EVENTS[gid]
            and y["home"] == home
            and _as_date(y["game_date"]) == _as_date(x["GAME_DATE"])
            and (
                "".join(name_tokens(x["PLAYER_NAME"])) == "".join(name_tokens(y["athlete_name"]))
                or (pid, y["espn_athlete_id"]) == (1630787, 4066315)
            )
        ]  # Cameron / Cam McGriff
        if len(matches) != 1 or matches[0]["nba_player_id"] not in (None, pid):
            raise PreNbaError(f"ambiguous ESPN identity for {gid}/{pid}")
        y = matches[0]
        boxes.remove(y)
        teams.setdefault((gid, home), set()).add((x["TEAM_ID"], y["team_espn_id"]))
        minutes = _minutes(y["minutes"])
        stats = {k.lower(): y[k.lower()] for k in GLEAGUE_COUNT_FIELDS}
        if minutes is None or any(v is None or v < 0 for v in stats.values()):
            raise PreNbaError("incomplete ESPN box")
        kept.append(
            dict(
                season_end=2022,
                season_type="regular-season",
                game_date=x["GAME_DATE"],
                game_id=gid,
                team_id=x["TEAM_ID"],
                player_id=pid,
                minutes=minutes,
                **stats,
                observed_utc=max(obs["observed_utc"], y["observed_utc"], key=parse_utc),
                received_utc=max(obs["received_utc"], y["received_utc"], key=parse_utc),
                sha256=y["sha256"],
            )
        )
        links.append(
            dict(
                game_id=gid,
                player_id=pid,
                event_id=y["event_id"],
                athlete_id=y["espn_athlete_id"],
                id_confirmed=y["nba_player_id"] is not None,
                points_changed=x["PTS"] != y["pts"],
            )
        )
    if boxes or len(teams) != 2 * len(_EVENTS) or any(len(v) != 1 for v in teams.values()):
        raise PreNbaError("incomplete ESPN team alignment")
    for (gid, _), pairs in teams.items():
        team, _espn = next(iter(pairs))
        if (
            not 235
            <= sum(r["minutes"] for r in kept if r["game_id"] == gid and r["team_id"] == team)
            <= 245
        ):
            raise PreNbaError("invalid regulation minutes")
    return kept, links


def _recover_historical_log(
    store: Path, rows: list[dict[str, Any]], espn: Path | None = None
) -> dict[str, Any]:
    """Prefer a valid replacement. Otherwise quarantine entire games in the pinned object."""
    replacement = [
        r for r in rows if r["season_end"] == 2022 and r["season_type"] == "regular-season"
    ]
    if replacement:
        totals: dict[str, dict[int, float]] = {}
        for r in replacement:
            team = r["team_id"]
            game = totals.setdefault(r["game_id"], {})
            if r["minutes"] is None:
                raise PreNbaError("missing replacement minutes")
            game[team] = game.get(team, 0.0) + r["minutes"]
        # Five minutes of rounding tolerance on 240 regulation team minutes.
        if not _INCOMPLETE.issubset(totals) or any(
            len(t) != 2 or min(t.values()) < 235 for t in totals.values()
        ):
            raise PreNbaError("incomplete replacement G League log")
        return {"status": "valid replacement"}
    obs = next(
        (
            o
            for o in iter_observations(store)
            if o["key"] == _REJECTED_SPEC.key
            and o.get("sha256") == _REJECTED_SHA
            and o.get("ok") is False
            and o.get("status") == 200
        ),
        None,
    )
    if obs is None:
        raise PreNbaError("missing pinned rejected 2021-22 G League observation")
    raw = object_path(store, _REJECTED_SHA).read_bytes()
    if _sha256(raw) != _REJECTED_SHA:
        raise PreNbaError("corrupt rejected G League object")
    payload = json.loads(raw)
    result = payload["resultSets"][0]
    gid = result["headers"].index("GAME_ID")
    source = result["rowSet"]
    result["rowSet"] = [v for v in source if v[gid] not in _INCOMPLETE]
    excluded = [
        dict(zip(result["headers"], v, strict=True)) for v in source if v[gid] in _INCOMPLETE
    ]
    kept = parse_gleague(_REJECTED_SPEC, json.dumps(payload).encode())
    for row in kept:
        row.update(
            observed_utc=obs["observed_utc"], received_utc=obs["received_utc"], sha256=_REJECTED_SHA
        )
    details: dict[str, Any] = {}
    if espn is not None:
        replacements, links = _replace_boxes(espn, excluded, obs)
        rows.extend(replacements)
        details.update(espn_archive_sha256=_ESPN_PIN, espn_links=links)
    rows.extend(kept)
    return {
        **details,
        "status": "partial" if espn is None else "supplemented",
        "source_sha256": _REJECTED_SHA,
        "source_rows": len(source),
        "recovered_rows": len(kept),
        "quarantined": [
            {k: r[k] for k in ("GAME_ID", "PLAYER_ID", "TEAM_ID", "MIN")} for r in excluded
        ],
    }


def read_gleague_rows(store: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for key, obs in sorted(first_valid_observations(store).items()):
        if not key.startswith("gleague:"):
            continue
        spec = GLeagueSpec(int(obs["season_end"]), str(obs["season_type"]))
        if spec.key != key:
            raise PreNbaError(f"observation key {key!r} contradicts its fields")
        raw = object_path(store, str(obs["sha256"])).read_bytes()
        if _sha256(raw) != obs["sha256"]:
            raise PreNbaError(f"corrupt object for {key}")
        for row in parse_gleague(spec, raw):
            row.update(
                observed_utc=obs["observed_utc"],
                received_utc=obs["received_utc"],
                sha256=obs["sha256"],
            )
            rows.append(row)
    return rows


def gleague_schema() -> dict[str, str]:
    schema = {
        "season_end": "INTEGER",
        "season_type": "VARCHAR",
        "game_id": "VARCHAR",
        "game_date": "DATE",
        "player_id": "BIGINT",
        "team_id": "BIGINT",
        "minutes": "DOUBLE",
    }
    schema.update({f.lower(): "BIGINT" for f in GLEAGUE_COUNT_FIELDS})
    schema.update({"observed_utc": "VARCHAR", "received_utc": "VARCHAR", "sha256": "VARCHAR"})
    return schema


def gleague_rows_as_of(
    rows: Iterable[Mapping[str, Any]], origin_date: date, origin_utc: datetime | None = None
) -> list[Mapping[str, Any]]:
    """G League games played strictly before the origin and, if given, received before it."""
    if origin_utc is not None and origin_utc.utcoffset() is None:
        raise PreNbaError("origin_utc must be timezone-aware")
    if origin_utc is not None and not (
        origin_date <= origin_utc.astimezone(UTC).date() <= origin_date + timedelta(days=1)
    ):
        raise PreNbaError("origin_utc must fall on origin_date or the next UTC day")
    out: list[Mapping[str, Any]] = []
    for row in rows:
        if _as_date(row["game_date"]) >= origin_date:
            continue
        if origin_utc is not None and parse_utc(str(row["received_utc"])) >= origin_utc:
            continue
        out.append(row)
    return out


# --- Coverage against NBA debuts ------------------------------------------------------------


def nba_debuts(appearances: Path, first_season: int = 2016) -> dict[int, tuple[date, int]]:
    """player_id -> first canonical NBA appearance date, for debuts from ``first_season`` on.

    The #670 table starts in 2013-14, so a later first appearance is a debut only up to that
    horizon; two seasons of buffer keep returning veterans rare.
    """
    import duckdb

    result = duckdb.connect().execute(
        "select player_id, min(game_date), min(season_end) from read_parquet(?) "
        "where canonical_played group by 1",
        [str(appearances)],
    )
    return {int(p): (d, int(s)) for p, d, s in result.fetchall() if int(s) >= first_season}


def debut_coverage(
    debuts: Mapping[int, tuple[date, int]], rows: Iterable[Mapping[str, Any]], date_column: str
) -> dict[str, Any]:
    """Share of NBA debutants with at least one source row dated strictly before the debut."""
    before: set[int] = set()
    for row in rows:
        pid = int(row["player_id"])
        if pid in debuts and _as_date(row[date_column]) < debuts[pid][0]:
            before.add(pid)
    by_season: dict[str, dict[str, int]] = {}
    for pid, (_, season_end) in debuts.items():
        bucket = by_season.setdefault(str(season_end), {"debuts": 0, "with_prior": 0})
        bucket["debuts"] += 1
        bucket["with_prior"] += int(pid in before)
    return {
        "debuts": len(debuts),
        "with_prior": len(before),
        "share": len(before) / len(debuts) if debuts else None,
        "by_season": dict(sorted(by_season.items())),
    }


# --- Build ----------------------------------------------------------------------------------


def _write_parquet(
    rows: Sequence[Mapping[str, Any]], schema: Mapping[str, str], path: Path, order: str
) -> None:
    import tempfile

    import duckdb

    columns_sql = "{" + ", ".join(f"'{c}': '{t}'" for c, t in schema.items()) + "}"
    target = str(path).replace("'", "''")
    with tempfile.TemporaryDirectory(prefix="bil674-build-") as scratch:
        staging = Path(scratch) / "rows.jsonl"
        with staging.open("w", encoding="utf-8") as handle:
            for row in rows:
                extra = set(row) - set(schema)
                if extra:
                    raise PreNbaError(f"columns outside the schema: {sorted(extra)}")
                handle.write(json.dumps({c: row.get(c) for c in schema}, default=str) + "\n")
        duckdb.connect().execute(
            f"copy (select * from read_json(?, format='newline_delimited', "
            f"columns={columns_sql}) order by {order}) to '{target}' (format parquet)",
            [str(staging)],
        )
    path.chmod(stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)


def build(
    output: Path,
    *,
    mirror_dir: Path | None,
    gleague_store: Path | None,
    appearances: Path | None,
    recover_2021_22: bool = False,
    espn_replacements: Path | None = None,
    pins: Mapping[tuple[str, int], tuple[str, int, int]] = MIRROR_PINS,
) -> dict[str, Any]:
    """Write the requested tables and ``coverage.json`` into a new directory."""
    if output.exists():
        raise PreNbaError(f"output already exists: {output}")
    if espn_replacements and not recover_2021_22:
        raise PreNbaError("ESPN replacements require --recover-2021-22")
    if recover_2021_22 and gleague_store is None:
        raise PreNbaError("recovery requires a G League store")
    if mirror_dir is None and gleague_store is None:
        raise PreNbaError("nothing to build")
    debuts = nba_debuts(appearances) if appearances is not None else None
    staging = output.with_name(f".{output.name}.staging-{os.getpid()}")
    staging.mkdir(parents=True)
    record: dict[str, Any] = {
        "version": VERSION,
        "files": {},
        "appearances_sha256": (
            _sha256(appearances.read_bytes()) if appearances is not None else None
        ),
    }
    try:
        if mirror_dir is not None:
            paths = verify_mirror(mirror_dir, pins)
            maps = identity_maps(paths)
            lines: list[dict[str, Any]] = []
            for (kind, year), path in sorted(paths.items()):
                if kind == "ncaa_box":
                    lines.extend(ncaa_season_lines(path, year))
            linked, counts = link_ncaa(lines, maps)
            counts["box_rows_without_player_id"] = sum(
                rows_without_player_id(p) for (k, _), p in sorted(paths.items()) if k == "ncaa_box"
            )
            _write_parquet(
                linked,
                ncaa_schema(),
                staging / "ncaa_player_season.parquet",
                "player_id, ncaa_season_end, ncaa_team_id",
            )
            record["ncaa"] = {
                "capture_manifest_sha256": _sha256((mirror_dir / "manifest.json").read_bytes()),
                "link_counts": counts,
                "identity_quarantine": maps.quarantined,
                "nba_players_linked": len({r["player_id"] for r in linked}),
                "debut_coverage": (
                    debut_coverage(debuts, linked, "last_game_date") if debuts else None
                ),
            }
        if gleague_store is not None:
            g_rows = read_gleague_rows(gleague_store)
            if recover_2021_22:
                record["recovery_2021_22"] = _recover_historical_log(
                    gleague_store, g_rows, espn_replacements
                )
            if not g_rows:
                raise PreNbaError("no valid G League observations in store")
            _write_parquet(
                g_rows,
                gleague_schema(),
                staging / "gleague_player_game.parquet",
                "game_date, game_id, player_id",
            )
            g_players = {int(r["player_id"]) for r in g_rows}
            record["gleague"] = {
                "capture_logs_sha256": {
                    log.parent.name: _sha256(log.read_bytes())
                    for log in sorted(gleague_store.glob("captures/*/observations.jsonl"))
                },
                "rows": len(g_rows),
                "players": len(g_players),
                "debut_coverage": debut_coverage(debuts, g_rows, "game_date") if debuts else None,
            }
        for path in sorted(staging.glob("*.parquet")):
            record["files"][path.name] = _sha256(path.read_bytes())
        (staging / "coverage.json").write_text(
            json.dumps(record, indent=2, sort_keys=True, default=str) + "\n", encoding="utf-8"
        )
        (staging / "coverage.json").chmod(stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    staging.rename(output)
    return record


# --- CLI ------------------------------------------------------------------------------------


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Pre-NBA NCAA and G League priors (#674).")
    sub = parser.add_subparsers(dest="command", required=True)

    cap = sub.add_parser("capture-mirror", help="download the pinned NCAA assets (GitHub)")
    cap.add_argument("destination", type=Path)

    g = sub.add_parser("capture-gleague", help="maintainer-run G League capture (stats.nba.com)")
    g.add_argument("store", type=Path)
    g.add_argument("--first-season", type=int, default=GLEAGUE_FIRST_SEASON)
    g.add_argument("--last-season", type=int, default=GLEAGUE_LAST_SEASON)
    g.add_argument("--season-types", default=",".join(GLEAGUE_SEASON_TYPES))
    g.add_argument("--pilot", action="store_true", help="only the last season's regular season")
    g.add_argument("--min-interval", type=float, default=2.5)
    g.add_argument("--max-requests", type=int, default=100)
    g.add_argument("--transport", choices=("urllib", "urlsession"), default="urllib")
    g.add_argument("--confirm-maintainer-run", action="store_true")

    b = sub.add_parser("build", help="offline: tables and coverage")
    b.add_argument("output", type=Path)
    b.add_argument("--mirror", type=Path, default=None)
    b.add_argument("--gleague-store", type=Path, default=None)
    b.add_argument(
        "--recover-2021-22",
        action="store_true",
        help="Recover pinned log excluding five incomplete games",
    )
    b.add_argument(
        "--espn-replacements", type=Path, help="Pinned ESPN boxes for five quarantined games"
    )
    b.add_argument("--appearances", type=Path, default=None)

    args = parser.parse_args(argv)
    if args.command == "capture-mirror":
        manifest = capture_mirror(args.destination)
        print(json.dumps({"artifacts": len(manifest["artifacts"])}, indent=2))
        return 0
    if args.command == "capture-gleague":
        guard(os.environ, args.confirm_maintainer_run, what="#674 G League")
        check_interval(args.min_interval)
        types = [t for t in args.season_types.split(",") if t]
        specs = gleague_specs(range(args.first_season, args.last_season + 1), types)
        if args.pilot:
            specs = [GLeagueSpec(args.last_season, "regular-season")]
        manifest = run_capture(
            args.store,
            gleague_requests(specs),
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
        mirror_dir=args.mirror,
        gleague_store=args.gleague_store,
        appearances=args.appearances,
        recover_2021_22=args.recover_2021_22,
        espn_replacements=args.espn_replacements,
    )
    print(json.dumps(record, indent=2, sort_keys=True, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
