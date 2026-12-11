"""Era-1 historical box-score tail ingest: SportsDataverse ESPN player/team boxes, 1993-94..1995-96 (#492).

This is the verified pre-1996 segment of the Era-1 archive (see
``docs/research/pre-1996-box-source-audit.md``): the only free, GitHub-mirror
game-level box source reaching before 1996-97. Seasons 1946-47..1992-93 have
no such mirror; they require the maintainer-run official-NBA capture route
documented in the audit (``scripts/capture_era1_nba_stats.py``) or a licensed
dataset. Nothing here fabricates the missing segment.

Rights posture, unchanged from the project ledger: private noncommercial
research storage under ``data/raw/``, SHA-256 pinned, zero redistribution.
Removing segments: capture writes only into a fresh destination directory.

Canonicalization preserves source keys (ESPN ``athlete_id``/``game_id``)
alongside any resolved NBA ``person_id``; unresolved athletes keep a NULL
``person_id`` and are excluded from cross-era joins by construction. Both
canonicalizers emit one identical schema (``source_system`` names the id
namespace: ``source_team_id`` is an ESPN id under ``espn`` and an NBA id under
``nba_stats``; IDs a source does not carry are NULL, never transplanted from
another namespace). The published player crosswalk is strictly one row per
``athlete_id`` (athlete-seasons are counted separately in ``report.json``), so
joins on ``athlete_id`` cannot fan out. ESPN
plus/minus in these files is the placeholder string ``'0'`` on every played
row, so canonical ``plus_minus`` is NULL for those seasons (raw retained).

Player crosswalk: exact normalized-name match against the pinned NBA player
index (swar/nba_api static list, MIT client package), ambiguous duplicates
disambiguated only by membership in the Bill Mill 1996-2001 ``player_id``
set (same id space, verified; labeled ``*_overlap_resolved`` because that step
is inference, not proof), and a middle-initial-dropped name variant. A global
1-to-1 pass quarantines any person claimed by two athlete ids (or vice versa).
Weaker matches stay unresolved - names alone never guess a person.
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import os
import re
import shutil
import unicodedata
from collections import defaultdict
from collections.abc import Callable, Iterable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.request import Request, urlopen

import duckdb

SDV_REPO = "sportsdataverse/sportsdataverse-data"
RELEASE_BASE = f"https://github.com/{SDV_REPO}/releases/download"
INDEX_URL = (
    "https://raw.githubusercontent.com/swar/nba_api/master/src/nba_api/stats/library/data.py"
)
INDEX_NAME = "nba_api_players_data.py"
# (sha256, size_bytes, release_asset_id) per ending year.
PLAYER_INDEX_PIN = (
    "656d716226ad3a9a466698298a2c8f44d762a09e0d7b8faf62af0109fd959502",
    374_253,
)
ESPN_BOX_PINS: dict[int, dict[str, tuple[str, int, int]]] = {
    1994: {
        "player": (
            "72a8d9750c704b170189ecdc32e88e01555693f36fa681dd76410fadc8105a20",
            391_598,
            634646421,
        ),
        "team": (
            "587b04f00ca7743aa79d0cf9cdd519160c410a4e79f4289092d29024317c3723",
            109_162,
            634645534,
        ),
    },
    1995: {
        "player": (
            "350b2bedcf1f72d6ad055b6db53408df05fa6dba037f624d959ef6b619b0047f",
            394_643,
            634697636,
        ),
        "team": (
            "9e4d92b5713bcbbff2b5053be3335d85b7a25046b57d3da92989ade4521ad763",
            112_020,
            634696878,
        ),
    },
    1996: {
        "player": (
            "dd0c6b6a8bb78e0afb4c768ce94a068bce191bad5fc42268f4d36750ac8c9836",
            421_716,
            634760523,
        ),
        "team": (
            "dcd86b0593c7915ade09ef1a9d143e8fa3c8e600633a38a38e39758f4f579547",
            111_617,
            634759738,
        ),
    },
}
ESPN_SEASON_TYPES = {2: "regular", 3: "playoffs"}
# SportsDataverse NBA-Stats-native player boxes (boxscoretraditionalv3): person_id and
# game_id are already NBA-native, regular seasons are complete (1107/1107/1189), and
# season_type_id is '2' regular / '4' playoffs. (sha256, size_bytes, release_asset_id).
NBA_NATIVE_PINS: dict[int, tuple[str, int, int]] = {
    1994: ("448a6f41f298ce9a2131a1cc9e50b35d471d70f68a5568fc408bb260062ae607", 371_239, 743104005),
    1995: ("e5b07cb353a33fdacec23c4e1af12bab28b49b1c3a90826d07e441873b2e03ea", 375_588, 743104182),
    1996: ("258f956695bf22b9089be82303f4d8b98a8d7c091a5536a5ed1b9fc133ea1a04", 408_555, 743104338),
}
NBA_NATIVE_TAG = "nba_stats_player_boxscores"
STAT_COLUMNS = (
    "field_goals_made",
    "field_goals_attempted",
    "three_point_field_goals_made",
    "three_point_field_goals_attempted",
    "free_throws_made",
    "free_throws_attempted",
    "offensive_rebounds",
    "defensive_rebounds",
    "rebounds",
    "assists",
    "steals",
    "blocks",
    "turnovers",
    "fouls",
    "points",
)
CANONICAL_STATS = {
    "field_goals_made": "fgm",
    "field_goals_attempted": "fga",
    "three_point_field_goals_made": "fg3m",
    "three_point_field_goals_attempted": "fg3a",
    "free_throws_made": "ftm",
    "free_throws_attempted": "fta",
    "offensive_rebounds": "oreb",
    "defensive_rebounds": "dreb",
    "rebounds": "reb",
    "assists": "ast",
    "steals": "stl",
    "blocks": "blk",
    "turnovers": "tov",
    "fouls": "pf",
    "points": "pts",
}


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _one(con: duckdb.DuckDBPyConnection, sql: str) -> Any:
    row = con.execute(sql).fetchone()
    assert row is not None
    return row[0]


def _staging_for(destination: Path) -> Path:
    return destination.with_name(f".{destination.name}.staging-{os.getpid()}")


def _publish(staging: Path, destination: Path) -> None:
    if destination.exists():
        destination.rmdir()  # only an empty placeholder reaches here (checked by callers)
    staging.rename(destination)


def _verify_manifest(
    raw_dir: Path, expected: dict[str, tuple[str, int]], *, allow_missing_manifest: bool = False
) -> None:
    """Re-verify captured files against manifest.json and the module pins, fail closed (#506).

    A missing manifest refuses (unless ``allow_missing_manifest`` is passed explicitly, which
    only synthetic test directories do); a present manifest must cover exactly the expected
    pins (no missing, extra, or duplicate artifacts), every artifact must match its manifest
    entry and pin, and no unpinned ``*.parquet`` may sit in ``raw_dir`` - canonicalizers glob
    the directory, so an unpinned file would otherwise be ingested unchecked.
    """
    manifest_path = raw_dir / "manifest.json"
    if not manifest_path.exists():
        if allow_missing_manifest:
            return
        raise ValueError(
            f"manifest.json missing in {raw_dir}; refusing to canonicalize unverified "
            "captured files (allow_missing_manifest=True is for synthetic test dirs only)"
        )
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    artifacts = manifest.get("artifacts", [])
    names = [art["name"] for art in artifacts]
    if len(names) != len(set(names)):
        raise ValueError(f"manifest.json in {raw_dir} lists duplicate artifacts")
    if set(names) != set(expected):
        raise ValueError(
            f"manifest artifacts do not cover the expected pins in {raw_dir}: "
            f"missing={sorted(set(expected) - set(names))} extra={sorted(set(names) - set(expected))}"
        )
    extra_parquets = {p.name for p in raw_dir.glob("*.parquet")} - set(expected)
    if extra_parquets:
        raise ValueError(f"unpinned parquet files in {raw_dir}: {sorted(extra_parquets)}")
    for art in artifacts:
        name = art["name"]
        path = raw_dir / name
        if not path.is_file():
            raise ValueError(f"captured artifact missing: {name}")
        data_sha = hashlib.sha256(path.read_bytes()).hexdigest()
        if data_sha != art["sha256"] or path.stat().st_size != art["size_bytes"]:
            raise ValueError(f"captured artifact differs from manifest: {name}")
        if (art["sha256"], art["size_bytes"]) != expected[name]:
            raise ValueError(f"manifest artifact differs from module pin: {name}")


def _minutes_expression(column: str = "minutes") -> str:
    """SQL for decimal minutes: ``MM:SS`` -> ``MM + SS/60``, plain numbers pass through, NULL stays NULL.

    The previous ``MM * 60 + SS`` form stored seconds for colon inputs while plain inputs
    stayed minutes - the same column held two units depending on string format (#506).
    """
    text = f"CAST({column} AS VARCHAR)"
    return (
        f"CASE WHEN {text} LIKE '%:%' "
        f"THEN CAST(split_part({text}, ':', 1) AS DOUBLE) "
        f"+ CAST(split_part({text}, ':', 2) AS DOUBLE) / 60.0 "
        f"ELSE CAST({column} AS DOUBLE) END"
    )


def _fetch(url: str, *, timeout: int = 120) -> bytes:
    request = Request(url, headers={"User-Agent": "basketball-intelligence-lab-historical-box/492"})
    with urlopen(request, timeout=timeout) as response:  # noqa: S310 - fixed GitHub hosts above
        data: bytes = response.read()
        return data


def box_url(kind: str, ending_year: int) -> tuple[str, str]:
    tag = "espn_nba_player_boxscores" if kind == "player" else "espn_nba_team_boxscores"
    stem = "player_box" if kind == "player" else "team_box"
    name = f"{stem}_{ending_year}.parquet"
    return name, f"{RELEASE_BASE}/{tag}/{name}"


def capture_historical_box(
    destination: Path,
    *,
    pins: dict[int, dict[str, tuple[str, int, int]]] = ESPN_BOX_PINS,
    index_pin: tuple[str, int] = PLAYER_INDEX_PIN,
    index_url: str = INDEX_URL,
    fetch: Callable[[str], bytes] = _fetch,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> dict[str, Any]:
    """Download and verify the pinned ESPN box files + player index into ``destination``.

    Writes ``manifest.json``; refuses a non-empty destination. Files are staged in a
    sibling temp directory and published by rename, so a failed capture leaves no
    partial destination behind.
    """
    if destination.exists() and any(destination.iterdir()):
        raise ValueError(f"destination is not empty: {destination}")
    staging = _staging_for(destination)
    staging.mkdir(parents=True)
    artifacts: list[dict[str, Any]] = []

    def keep(name: str, url: str, sha256: str, size: int, asset_id: int | None) -> None:
        data = fetch(url)
        if len(data) != size or _sha256(data) != sha256:
            raise ValueError(
                f"pinned bytes mismatch for {name}: {len(data)} bytes, sha256 {_sha256(data)}"
            )
        (staging / name).write_bytes(data)
        artifacts.append(
            {
                "name": name,
                "url": url,
                "sha256": sha256,
                "size_bytes": size,
                "release_asset_id": asset_id,
                "retrieved_at": now().isoformat(),
            }
        )

    try:
        for ending_year, kinds in sorted(pins.items()):
            for kind, (sha256, size, asset_id) in sorted(kinds.items()):
                name, url = box_url(kind, ending_year)
                keep(name, url, sha256, size, asset_id)
        keep(INDEX_NAME, index_url, index_pin[0], index_pin[1], None)
        manifest: dict[str, Any] = {
            "schema_version": 1,
            "issue": 492,
            "source": f"github.com/{SDV_REPO} (espn_nba_player_boxscores, espn_nba_team_boxscores) + swar/nba_api player index",
            "attribution": "ESPN via SportsDataverse; NBA player index via swar/nba_api",
            "use": "private noncommercial research; zero redistribution (ADR-0051)",
            "captured_at": now().isoformat(),
            "artifacts": artifacts,
        }
        (staging / "manifest.json").write_text(
            json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    _publish(staging, destination)
    return manifest


def capture_nba_native_box(
    destination: Path,
    *,
    pins: dict[int, tuple[str, int, int]] = NBA_NATIVE_PINS,
    fetch: Callable[[str], bytes] = _fetch,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> dict[str, Any]:
    """Download and verify the pinned NBA-native SDV player boxes into ``destination`` (staged)."""
    if destination.exists() and any(destination.iterdir()):
        raise ValueError(f"destination is not empty: {destination}")
    staging = _staging_for(destination)
    staging.mkdir(parents=True)
    artifacts: list[dict[str, Any]] = []
    try:
        for ending_year, (sha256, size, asset_id) in sorted(pins.items()):
            name = f"player_boxscores_{ending_year}.parquet"
            url = f"{RELEASE_BASE}/{NBA_NATIVE_TAG}/{name}"
            data = fetch(url)
            if len(data) != size or _sha256(data) != sha256:
                raise ValueError(f"pinned bytes mismatch for {name}")
            (staging / name).write_bytes(data)
            artifacts.append(
                {
                    "name": name,
                    "url": url,
                    "sha256": sha256,
                    "size_bytes": size,
                    "release_asset_id": asset_id,
                    "retrieved_at": now().isoformat(),
                }
            )
        manifest: dict[str, Any] = {
            "schema_version": 1,
            "issue": 492,
            "source": f"github.com/{SDV_REPO} ({NBA_NATIVE_TAG}, boxscoretraditionalv3)",
            "attribution": "NBA.com via SportsDataverse",
            "use": "private noncommercial research; zero redistribution (ADR-0051)",
            "captured_at": now().isoformat(),
            "artifacts": artifacts,
        }
        (staging / "manifest.json").write_text(
            json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    _publish(staging, destination)
    return manifest


def _native_sanity_check(con: duckdb.DuckDBPyConnection, view: str, filename: str) -> None:
    """Fail closed on structurally impossible native team-games (#506).

    Exactly 2 teams per game, each team's total minutes in [240, 390] (a 48-minute game
    over 5 players, with overtime headroom), and no negative minutes/stats. The minutes
    bound also tripwires unit bugs: the old seconds-valued MM:SS conversion would put
    any colon-formatted file far above 390.
    """
    wrong_teams = _one(
        con,
        f"SELECT count(*) FROM (SELECT season_type, nba_game_id FROM {view} "
        "GROUP BY 1, 2 HAVING count(DISTINCT source_team_id) <> 2)",
    )
    if wrong_teams:
        raise ValueError(f"{filename}: {wrong_teams} game(s) do not have exactly 2 teams")
    bad_minutes = _one(
        con,
        f"SELECT count(*) FROM (SELECT season_type, nba_game_id, source_team_id, "
        f"sum(minutes) AS tot FROM {view} GROUP BY 1, 2, 3 "
        # 1e-6 epsilon: MM:SS sums landing exactly on a bound must not FP-fail.
        "HAVING tot IS NULL OR tot < 240 - 1e-6 OR tot > 390 + 1e-6)",
    )
    if bad_minutes:
        raise ValueError(
            f"{filename}: {bad_minutes} team-game(s) with total minutes outside [240, 390]"
        )
    negatives = " OR ".join([f"{c} < 0" for c in CANONICAL_STATS.values()] + ["minutes < 0"])
    bad_stats = _one(con, f"SELECT count(*) FROM {view} WHERE {negatives}")
    if bad_stats:
        raise ValueError(f"{filename}: {bad_stats} row(s) with negative minutes/stats")


def canonicalize_nba_native(
    raw_dir: Path, out_dir: Path, *, overlap_ids: set[int], allow_missing_manifest: bool = False
) -> dict[str, Any]:
    """Canonicalize NBA-native SDV boxes to the same schema as :func:`canonicalize`.

    ``person_id`` is native (match_status ``native_person_id``); ``athlete_id`` is NULL
    (that ESPN id namespace is absent here) and ``source_team_id`` carries the NBA team id
    under ``source_system='nba_stats'`` - never under an ESPN-labeled column (#506). Rows
    are played appearances only (no DNP rows in this source), so ``did_not_play`` is false
    and ``starter`` is NULL. PLUS_MINUS is NULL only where the file stores placeholder
    zeros on every row. Minutes accept whole minutes or ``MM:SS`` strings (decimal
    minutes). Fail-closed sanity checks per file: exactly 2 teams per game, team total
    minutes in [240, 390], and non-negative stats/minutes.
    """
    if out_dir.exists() and any(out_dir.iterdir()):
        raise ValueError(f"output directory is not empty: {out_dir}")
    expected = {
        f"player_boxscores_{ending}.parquet": (sha, size)
        for ending, (sha, size, _asset) in NBA_NATIVE_PINS.items()
    }
    _verify_manifest(raw_dir, expected, allow_missing_manifest=allow_missing_manifest)
    files = sorted(raw_dir.glob("player_boxscores_*.parquet"))
    if not files:
        raise ValueError(f"no player_boxscores_*.parquet in {raw_dir}")
    staging = _staging_for(out_dir)
    staging.mkdir(parents=True)
    frames: list[str] = []
    seasons_report: dict[str, Any] = {}
    try:
        with duckdb.connect() as con:
            con.execute("SET TimeZone='UTC'")
            for path in files:
                ending = int(path.stem.rsplit("_", 1)[1])
                start = ending - 1
                type_values = {
                    str(r[0])
                    for r in con.execute(
                        f"SELECT DISTINCT CAST(season_type_id AS VARCHAR) FROM read_parquet('{path}')"
                    ).fetchall()
                }
                if not type_values <= {"2", "4"}:
                    raise ValueError(
                        f"unknown season_type_id values {sorted(type_values)} in {path.name}"
                    )
                pm_placeholder = (
                    _one(
                        con,
                        f"SELECT count(*) FROM read_parquet('{path}') "
                        "WHERE coalesce(TRY_CAST(plus_minus_points AS DOUBLE), 0) <> 0",
                    )
                    == 0
                )
                view = f"native_{ending}"
                con.execute(
                    f"""
                    CREATE TEMP TABLE {view} AS
                    SELECT {start} AS season_start_year,
                           CASE CAST(season_type_id AS VARCHAR) WHEN '2' THEN 'regular' WHEN '4' THEN 'playoffs' END AS season_type,
                           'nba_stats' AS source_system,
                           CAST(NULL AS DATE) AS game_date,
                           CAST(NULL AS BIGINT) AS espn_game_id,
                           CAST(game_id AS VARCHAR) AS nba_game_id,
                           CAST(NULL AS BIGINT) AS athlete_id,
                           trim(first_name || ' ' || family_name) AS athlete_name,
                           CAST(person_id AS BIGINT) AS person_id,
                           'native_person_id' AS person_match_status,
                           CAST(team_id AS INTEGER) AS source_team_id,
                           team_tricode AS team_abbr,
                           CAST(NULL AS INTEGER) AS source_opp_team_id,
                           CAST(NULL AS VARCHAR) AS opp_team_abbr,
                           side AS home_away,
                           CAST(NULL AS BOOLEAN) AS starter,
                           false AS did_not_play,
                           CAST({_minutes_expression()} AS DOUBLE) AS minutes,
                           CAST(field_goals_made AS INTEGER) AS fgm,
                           CAST(field_goals_attempted AS INTEGER) AS fga,
                           CAST(three_pointers_made AS INTEGER) AS fg3m,
                           CAST(three_pointers_attempted AS INTEGER) AS fg3a,
                           CAST(free_throws_made AS INTEGER) AS ftm,
                           CAST(free_throws_attempted AS INTEGER) AS fta,
                           CAST(rebounds_offensive AS INTEGER) AS oreb,
                           CAST(rebounds_defensive AS INTEGER) AS dreb,
                           CAST(rebounds_total AS INTEGER) AS reb,
                           CAST(assists AS INTEGER) AS ast,
                           CAST(steals AS INTEGER) AS stl,
                           CAST(blocks AS INTEGER) AS blk,
                           CAST(turnovers AS INTEGER) AS tov,
                           CAST(fouls_personal AS INTEGER) AS pf,
                           CAST(points AS INTEGER) AS pts,
                           CAST(plus_minus_points AS VARCHAR) AS plus_minus_raw,
                           {"CAST(NULL AS DOUBLE)" if pm_placeholder else "CAST(plus_minus_points AS DOUBLE)"} AS plus_minus
                    FROM read_parquet('{path}')
                    """
                )
                _native_sanity_check(con, view, path.name)
                frames.append(f"SELECT * FROM {view}")
                games = con.execute(
                    f"SELECT CAST(season_type_id AS VARCHAR), count(DISTINCT game_id), count(*) "
                    f"FROM read_parquet('{path}') GROUP BY 1"
                ).fetchall()
                mapping = {"2": "regular", "4": "playoffs"}
                n_teams = _one(con, f"SELECT count(DISTINCT team_id) FROM read_parquet('{path}')")
                seasons_report[str(start)] = {
                    "ending_year": ending,
                    "games_by_type": {mapping.get(t, t): int(g) for t, g, _ in games},
                    "rows": int(sum(r for _, _, r in games)),
                    "athletes": int(
                        _one(
                            con,
                            f"SELECT count(DISTINCT person_id) FROM read_parquet('{path}')",
                        )
                    ),
                    "teams": int(n_teams),
                    "expected_regular_games_82_game_schedule": int(n_teams * 82 // 2),
                    "plus_minus_placeholder_all_zero": bool(pm_placeholder),
                    "athletes_in_overlap_set": int(
                        _one(
                            con,
                            f"SELECT count(*) FROM (SELECT DISTINCT person_id FROM read_parquet('{path}')) "
                            f"WHERE person_id IN ({','.join(str(i) for i in sorted(overlap_ids)) or 'NULL'})",
                        )
                    )
                    if overlap_ids
                    else 0,
                }
            con.execute(
                f"COPY ({' UNION ALL '.join(frames)}) TO '{staging / 'historical_box_player.parquet'}' (FORMAT PARQUET)"
            )
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    completeness = ", ".join(
        f"{s}: {v['games_by_type'].get('regular', 0)}/{v['expected_regular_games_82_game_schedule']}"
        for s, v in sorted(seasons_report.items())
    )
    report = {
        "schema_version": 1,
        "issue": 492,
        "source": "sportsdataverse nba_stats_player_boxscores (NBA-native ids)",
        "seasons": seasons_report,
        "notes": [
            f"Regular-season completeness vs the 82-game schedule (season: games/expected): {completeness}.",
            "plus_minus is NULL in seasons where the source stores placeholder zeros on every row (raw kept).",
            "game_date/opponent are not carried by this source (NULL); join via nba_game_id crosswalk if needed.",
            "Fail-closed sanity checks passed per file: exactly 2 teams per game, team total minutes in [240, 390], non-negative minutes/stats.",
            "athlete_id/espn_game_id are NULL (ESPN namespace absent); person_id is the native NBA id and source_team_id the native team id under source_system='nba_stats'.",
        ],
    }
    (staging / "report.json").write_text(
        json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    _publish(staging, out_dir)
    return report


def parse_player_index(text: str) -> list[tuple[int, str, str, str]]:
    """Parse the index ``players = [[id, last, first, full, active], ...]`` without executing it."""
    match = re.search(r"^players = \[(.*?)^\]", text, re.S | re.M)
    if not match:
        raise ValueError("player index list not found")
    rows = ast.literal_eval("[" + match.group(1) + "]")
    return [(int(pid), str(last), str(first), str(full)) for pid, last, first, full, *_ in rows]


_SUFFIXES = {"jr", "sr", "ii", "iii", "iv"}


def normalize_name(name: str, *, drop_initials: bool = False) -> str:
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    tokens = [t for t in re.sub(r"[^a-z ]", " ", ascii_name).split() if t not in _SUFFIXES]
    if drop_initials:
        tokens = [t for t in tokens if len(t) > 1]
    return " ".join(tokens)


def build_crosswalk(
    athletes: Iterable[tuple[int, str]],
    index: Sequence[tuple[int, str, str, str]],
    overlap_ids: set[int],
) -> dict[int, tuple[int | None, str]]:
    """Athlete-id -> (person_id | None, match_status). Deterministic tiers only; see module doc."""
    by_name: dict[str, set[int]] = defaultdict(set)
    by_name_no_initials: dict[str, set[int]] = defaultdict(set)
    for person_id, last, first, full in index:
        by_name[normalize_name(full)].add(person_id)
        by_name[normalize_name(f"{first} {last}")].add(person_id)
        by_name_no_initials[normalize_name(full, drop_initials=True)].add(person_id)
        by_name_no_initials[normalize_name(f"{first} {last}", drop_initials=True)].add(person_id)

    def resolve(ids: set[int]) -> tuple[int | None, str]:
        """(person_id, tier) with tier single|overlap|none; overlap picks are inferred, not proven."""
        if len(ids) == 1:
            return next(iter(ids)), "single"
        overlapped = ids & overlap_ids
        if len(overlapped) == 1:
            return next(iter(overlapped)), "overlap"
        return None, "none"

    out: dict[int, tuple[int | None, str]] = {}
    seen_names: dict[int, str] = {}
    conflicting: set[int] = set()
    for athlete_id, display_name in athletes:
        normalized = normalize_name(display_name)
        if athlete_id in seen_names and seen_names[athlete_id] != normalized:
            conflicting.add(athlete_id)
        seen_names[athlete_id] = normalized
    for athlete_id, display_name in athletes:
        if athlete_id in conflicting:
            out[athlete_id] = (None, "conflicting_names")
            continue
        pid, tier = resolve(by_name.get(normalize_name(display_name), set()))
        if tier != "none":
            out[athlete_id] = (
                pid,
                "exact_single" if tier == "single" else "exact_overlap_resolved",
            )
            continue
        if by_name.get(normalize_name(display_name)):
            out[athlete_id] = (None, "ambiguous_unresolved")
            continue
        pid_variant, tier = resolve(
            by_name_no_initials.get(normalize_name(display_name, drop_initials=True), set())
        )
        if tier == "none":
            out[athlete_id] = (None, "unresolved")
        elif tier == "single":
            out[athlete_id] = (pid_variant, "name_variant_initial_dropped")
        else:
            out[athlete_id] = (pid_variant, "name_variant_overlap_resolved")
    return out


def _conflict_sets(
    xwalks: Iterable[dict[int, tuple[int | None, str]]],
) -> tuple[set[int], set[int]]:
    """(conflicted person_ids, conflicted athlete_ids) across per-file crosswalks (1-to-1 gate)."""
    person_to_athletes: dict[int, set[int]] = defaultdict(set)
    athlete_to_persons: dict[int, set[int]] = defaultdict(set)
    for xwalk in xwalks:
        for aid, (pid, _status) in xwalk.items():
            if pid is not None:
                person_to_athletes[pid].add(aid)
                athlete_to_persons[aid].add(pid)
    return (
        {p for p, aids in person_to_athletes.items() if len(aids) > 1},
        {a for a, pids in athlete_to_persons.items() if len(pids) > 1},
    )


def billmill_overlap_ids(player_log_paths: Sequence[Path]) -> set[int]:
    """Distinct NBA player ids in Bill Mill player_game_logs (the overlap anchor set)."""
    ids: set[int] = set()
    with duckdb.connect() as con:
        for path in player_log_paths:
            ids |= {
                int(r[0])
                for r in con.execute(
                    f"SELECT DISTINCT CAST(player_id AS BIGINT) FROM read_parquet('{path}')"
                ).fetchall()
            }
    return ids


def _reconcile(
    con: duckdb.DuckDBPyConnection, player_path: Path, team_path: Path
) -> tuple[dict[str, int], list[dict[str, int]]]:
    """Player-summed vs team-box totals per game.

    Returns per-stat mismatch team-game counts plus the explicit defect list: every
    ``(espn_game_id, source_team_id)`` team-game where any stat disagrees (#506 - the
    1994-95 MIN games whose played rows carry NULL minutes enter canonical output, so
    they must be flagged per-game, not only counted in aggregate).
    """
    # team_box.total_rebounds disagrees with its own oreb+dreb in these files, while
    # player sums match team oreb/dreb exactly; compare rebounds against oreb+dreb.
    team_cols = {
        "field_goals_made": "t.field_goals_made",
        "field_goals_attempted": "t.field_goals_attempted",
        "three_point_field_goals_made": "t.three_point_field_goals_made",
        "three_point_field_goals_attempted": "t.three_point_field_goals_attempted",
        "free_throws_made": "t.free_throws_made",
        "free_throws_attempted": "t.free_throws_attempted",
        "offensive_rebounds": "t.offensive_rebounds",
        "defensive_rebounds": "t.defensive_rebounds",
        "rebounds": "(t.offensive_rebounds + t.defensive_rebounds)",
        "assists": "t.assists",
        "steals": "t.steals",
        "blocks": "t.blocks",
        "turnovers": "t.turnovers",
        "fouls": "t.fouls",
        "points": "t.team_score",
    }
    mismatches: dict[str, int] = {}
    for stat, team_col in team_cols.items():
        row = con.execute(
            f"""
            SELECT count(*) FROM read_parquet('{team_path}') t
            WHERE EXISTS (
              SELECT 1 FROM read_parquet('{player_path}') p
              WHERE p.game_id = t.game_id AND p.team_id = t.team_id AND NOT coalesce(p.did_not_play, false)
            ) AND coalesce({team_col}, -1) != (
              SELECT coalesce(sum(p.{stat}), 0) FROM read_parquet('{player_path}') p
              WHERE p.game_id = t.game_id AND p.team_id = t.team_id AND NOT coalesce(p.did_not_play, false)
            )
            """
        ).fetchone()
        mismatches[CANONICAL_STATS[stat]] = int(row[0]) if row else 0
    any_mismatch = " OR ".join(
        f"coalesce({team_col}, -1) != (SELECT coalesce(sum(p.{stat}), 0) "
        f"FROM read_parquet('{player_path}') p WHERE p.game_id = t.game_id "
        "AND p.team_id = t.team_id AND NOT coalesce(p.did_not_play, false))"
        for stat, team_col in team_cols.items()
    )
    defect_rows = con.execute(
        f"""
        SELECT DISTINCT t.game_id, t.team_id FROM read_parquet('{team_path}') t
        WHERE EXISTS (
          SELECT 1 FROM read_parquet('{player_path}') p
          WHERE p.game_id = t.game_id AND p.team_id = t.team_id AND NOT coalesce(p.did_not_play, false)
        ) AND ({any_mismatch})
        ORDER BY 1, 2
        """
    ).fetchall()
    defects = [
        {"espn_game_id": int(game_id), "source_team_id": int(team_id)}
        for game_id, team_id in defect_rows
    ]
    return mismatches, defects


def canonicalize(
    raw_dir: Path,
    out_dir: Path,
    *,
    overlap_ids: set[int],
    allow_missing_manifest: bool = False,
) -> dict[str, Any]:
    """Canonicalize every ``player_box_YYYY.parquet`` in ``raw_dir`` into ``out_dir``.

    Writes ``historical_box_player.parquet``, ``player_crosswalk.parquet`` and
    ``report.json`` (staged, then published by rename). Refuses a non-empty ``out_dir``.
    Crosswalk resolutions are quarantined globally: a person claimed by two ESPN
    athlete ids, or an athlete resolving to two persons, becomes NULL with status
    ``conflict_duplicate_person_id`` (ADR-0069 1-to-1 gate).
    """
    if out_dir.exists() and any(out_dir.iterdir()):
        raise ValueError(f"output directory is not empty: {out_dir}")
    expected: dict[str, tuple[str, int]] = {INDEX_NAME: PLAYER_INDEX_PIN}
    for ending, kinds in ESPN_BOX_PINS.items():
        for kind, (sha, size, _asset) in kinds.items():
            name, _url = box_url(kind, ending)
            expected[name] = (sha, size)
    _verify_manifest(raw_dir, expected, allow_missing_manifest=allow_missing_manifest)
    files = sorted(raw_dir.glob("player_box_*.parquet"))
    if not files:
        raise ValueError(f"no player_box_*.parquet in {raw_dir}")
    index = parse_player_index((raw_dir / INDEX_NAME).read_text(encoding="utf-8"))
    staging = _staging_for(out_dir)
    staging.mkdir(parents=True)
    frames: list[str] = []
    seasons_report: dict[str, Any] = {}
    crosswalk_rows: list[tuple[int, str, int | None, str]] = []
    try:
        with duckdb.connect() as con:
            con.execute("SET TimeZone='UTC'")
            # Pass 1: validate season types and crosswalk every file, then find global conflicts.
            per_file: list[
                tuple[Path, int, list[tuple[int, str]], dict[int, tuple[int | None, str]]]
            ] = []
            for player_path in files:
                ending = int(player_path.stem.rsplit("_", 1)[1])
                type_values = {
                    str(r[0])
                    for r in con.execute(
                        f"SELECT DISTINCT CAST(season_type AS VARCHAR) FROM read_parquet('{player_path}')"
                    ).fetchall()
                }
                if not type_values <= {"2", "3"}:
                    raise ValueError(
                        f"unknown season_type values {sorted(type_values)} in {player_path.name}"
                    )
                athletes = [
                    (int(a), str(n))
                    for a, n in con.execute(
                        f"SELECT DISTINCT athlete_id, athlete_display_name FROM read_parquet('{player_path}')"
                    ).fetchall()
                ]
                xwalk0 = build_crosswalk(athletes, index, overlap_ids)
                per_file.append((player_path, ending, athletes, xwalk0))
            conflict_persons, conflict_athletes = _conflict_sets(x for *_rest, x in per_file)
            # Pass 2: canonical tables with conflict-quarantined crosswalks.
            for player_path, ending, athletes, xwalk0 in per_file:
                start = ending - 1
                xwalk = {
                    aid: (
                        (None, "conflict_duplicate_person_id")
                        if pid in conflict_persons or aid in conflict_athletes
                        else (pid, status)
                    )
                    for aid, (pid, status) in xwalk0.items()
                }
                crosswalk_rows += [
                    (aid, name, xwalk[aid][0], xwalk[aid][1]) for aid, name in athletes
                ]
                pm_placeholder = (
                    _one(
                        con,
                        f"SELECT count(*) FROM read_parquet('{player_path}') "
                        "WHERE NOT coalesce(did_not_play, false) "
                        "AND coalesce(TRY_CAST(plus_minus AS DOUBLE), 0) <> 0",
                    )
                    == 0
                )
                con.execute(
                    "CREATE TEMP TABLE xw (athlete_id BIGINT, person_id BIGINT, match_status VARCHAR)"
                )
                con.executemany(
                    "INSERT INTO xw VALUES (?, ?, ?)",
                    [(aid, pid, status) for aid, (pid, status) in xwalk.items()],
                )
                stat_select = ", ".join(
                    f"p.{src} AS {CANONICAL_STATS[src]}" for src in STAT_COLUMNS
                )
                view = f"canon_{ending}"
                con.execute(
                    f"""
                    CREATE TEMP TABLE {view} AS
                    SELECT {start} AS season_start_year,
                           CASE p.season_type WHEN 2 THEN 'regular' WHEN 3 THEN 'playoffs' END AS season_type,
                           'espn' AS source_system,
                           CAST(p.game_date AS DATE) AS game_date,
                           CAST(p.game_id AS BIGINT) AS espn_game_id,
                           CAST(NULL AS VARCHAR) AS nba_game_id,
                           CAST(p.athlete_id AS BIGINT) AS athlete_id,
                           p.athlete_display_name AS athlete_name,
                           xw.person_id AS person_id,
                           xw.match_status AS person_match_status,
                           CAST(p.team_id AS INTEGER) AS source_team_id,
                           p.team_abbreviation AS team_abbr,
                           CAST(p.opponent_team_id AS INTEGER) AS source_opp_team_id,
                           p.opponent_team_abbreviation AS opp_team_abbr,
                           p.home_away AS home_away,
                           CAST(p.starter AS BOOLEAN) AS starter,
                           CAST(coalesce(p.did_not_play, false) AS BOOLEAN) AS did_not_play,
                           CAST(p.minutes AS DOUBLE) AS minutes,
                           {stat_select},
                           CAST(p.plus_minus AS VARCHAR) AS plus_minus_raw,
                           {"CAST(NULL AS DOUBLE)" if pm_placeholder else "TRY_CAST(p.plus_minus AS DOUBLE)"} AS plus_minus
                    FROM read_parquet('{player_path}') p
                    LEFT JOIN xw ON xw.athlete_id = CAST(p.athlete_id AS BIGINT)
                    """
                )
                frames.append(f"SELECT * FROM {view}")
                games = con.execute(
                    f"SELECT season_type, count(DISTINCT game_id), count(*) FROM read_parquet('{player_path}') GROUP BY 1"
                ).fetchall()
                team_path = raw_dir / f"team_box_{ending}.parquet"
                # Player file, not team file: team_box_1996 omits Vancouver entirely.
                n_teams = _one(
                    con, f"SELECT count(DISTINCT team_id) FROM read_parquet('{player_path}')"
                )
                played = _one(
                    con,
                    f"SELECT count(*) FROM read_parquet('{player_path}') "
                    "WHERE NOT coalesce(did_not_play, false)",
                )
                mismatches, defect_team_games = _reconcile(con, player_path, team_path)
                seasons_report[str(start)] = {
                    "ending_year": ending,
                    "games_by_type": {
                        ESPN_SEASON_TYPES.get(int(t), str(t)): int(g) for t, g, _ in games
                    },
                    "rows": int(sum(r for _, _, r in games)),
                    "played_rows": int(played),
                    "teams": int(n_teams),
                    "expected_regular_games_82_game_schedule": int(n_teams * 82 // 2),
                    "plus_minus_placeholder_all_zero": bool(pm_placeholder),
                    "team_total_mismatches": mismatches,
                    "defect_team_games": defect_team_games,
                }
                con.execute("DROP TABLE xw")
            union = " UNION ALL ".join(frames)
            con.execute(
                f"COPY ({union}) TO '{staging / 'historical_box_player.parquet'}' (FORMAT PARQUET)"
            )
            # The published crosswalk is keyed strictly by athlete_id: one row per athlete,
            # never per athlete-season (a join on athlete_id alone must not fan out, #506).
            # The same athlete appearing in several season files must resolve identically
            # (person + status); a disagreement is a data/verification failure, not a silent
            # pick. Names may vary (conflicting_names, name changes) - the lexicographic
            # first is kept deterministically; canonical rows keep each row's own name.
            athlete_seasons = len(crosswalk_rows)
            grouped: dict[int, tuple[set[tuple[int | None, str]], set[str]]] = {}
            for aid, name, pid, status in crosswalk_rows:
                resolutions, names = grouped.setdefault(aid, (set(), set()))
                resolutions.add((pid, status))
                names.add(name)
            crosswalk_rows = []
            for aid in sorted(grouped):
                resolutions, names = grouped[aid]
                if len(resolutions) != 1:
                    raise ValueError(
                        f"athlete_id {aid} resolves inconsistently across seasons: "
                        f"{sorted(resolutions, key=repr)}"
                    )
                pid, status = next(iter(resolutions))
                crosswalk_rows.append((aid, sorted(names)[0], pid, status))
            assert len(crosswalk_rows) == len({row[0] for row in crosswalk_rows})  # 1 row/athlete
            con.execute(
                "CREATE TEMP TABLE crosswalk (athlete_id BIGINT, athlete_name VARCHAR, person_id BIGINT, match_status VARCHAR)"
            )
            con.executemany("INSERT INTO crosswalk VALUES (?, ?, ?, ?)", crosswalk_rows)
            con.execute(
                f"COPY (SELECT * FROM crosswalk) TO '{staging / 'player_crosswalk.parquet'}' (FORMAT PARQUET)"
            )
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    by_status: dict[str, int] = defaultdict(int)
    for _aid, _name, _pid, status in crosswalk_rows:
        by_status[status] += 1
    report = {
        "schema_version": 1,
        "issue": 492,
        "seasons": seasons_report,
        "crosswalk_athletes_by_status": dict(sorted(by_status.items())),
        "crosswalk_athletes_total": len(crosswalk_rows),
        "crosswalk_distinct_athletes": len({row[0] for row in crosswalk_rows}),
        "crosswalk_athlete_seasons": athlete_seasons,
        "notes": [
            "Era-1 segment covered: 1993-94..1995-96 only; 1946-47..1992-93 requires the maintainer NBA capture route (see audit).",
            "plus_minus is NULL where the source stores placeholder zeros on every played row (raw kept in plus_minus_raw).",
            "Unresolved/conflicted athletes keep person_id NULL and are excluded from cross-era joins by construction.",
        ],
    }
    (staging / "report.json").write_text(
        json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    _publish(staging, out_dir)
    return report


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    cap = sub.add_parser("capture", help="download + verify pinned ESPN box files and player index")
    cap.add_argument("destination", type=Path)
    can = sub.add_parser(
        "canonicalize", help="canonicalize captured files (+ Bill Mill overlap logs)"
    )
    can.add_argument("raw_dir", type=Path)
    can.add_argument("out_dir", type=Path)
    can.add_argument(
        "--overlap-logs",
        type=Path,
        nargs="+",
        required=True,
        help="Bill Mill player_game_logs.parquet files supplying the person_id overlap set",
    )
    capn = sub.add_parser(
        "capture-native", help="download + verify pinned NBA-native SDV player boxes"
    )
    capn.add_argument("destination", type=Path)
    cann = sub.add_parser(
        "canonicalize-native", help="canonicalize captured NBA-native files (+ overlap logs)"
    )
    cann.add_argument("raw_dir", type=Path)
    cann.add_argument("out_dir", type=Path)
    cann.add_argument("--overlap-logs", type=Path, nargs="+", required=True)
    args = parser.parse_args(argv)
    if args.action == "capture":
        manifest = capture_historical_box(args.destination)
        print(
            json.dumps(
                {"captured_at": manifest["captured_at"], "artifacts": len(manifest["artifacts"])}
            )
        )
    elif args.action == "capture-native":
        manifest = capture_nba_native_box(args.destination)
        print(
            json.dumps(
                {"captured_at": manifest["captured_at"], "artifacts": len(manifest["artifacts"])}
            )
        )
    elif args.action == "canonicalize-native":
        report = canonicalize_nba_native(
            args.raw_dir,
            args.out_dir,
            overlap_ids=billmill_overlap_ids(list(args.overlap_logs)),
        )
        print(json.dumps(report["seasons"], sort_keys=True))
    else:
        report = canonicalize(
            args.raw_dir, args.out_dir, overlap_ids=billmill_overlap_ids(list(args.overlap_logs))
        )
        print(json.dumps(report["crosswalk_athletes_by_status"], sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
