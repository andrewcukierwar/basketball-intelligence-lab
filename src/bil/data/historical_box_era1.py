"""Era-1 LeagueGameLog canonicalizer and 1993-96 hardening builders (#492).

Two offline pieces, both ready for the maintainer pilot (#502) without any
network access and without executing the capture script:

1. **LeagueGameLog canonicalizer.** Consumes verbatim NBA Stats
   ``LeagueGameLog`` JSON payloads exactly as stored by
   ``scripts/capture_era1_nba_stats.py`` (resultSets/headers/rowSet shape)
   and emits versioned ``era1-leaguegamelog-v1`` rows. The era null-map
   follows the tiered contract (``docs/research/tiered-historical-impact-contract.md``
   §2): pre-1951 seasons have no recorded minutes (per-game-count path,
   minutes NULL with an explicit missing state, never 0); rebounds are
   total-only 1950-51..1972-73 (oreb/dreb NULL, never split-imputed);
   STL/BLK/OREB/DREB pre-1973-74, player TOV pre-1977-78 (team TOV from
   1973-74, pilot-unverified), 3PA pre-1979-80, GS pre-1970-71 are
   missing-NULL. Era-1 plus/minus is never real (both pinned 1993-96
   mirrors store placeholders), so canonical ``plus_minus`` is always NULL
   with the raw source value retained. Identity gates fail closed:
   a present positive ``PLAYER_ID`` (player grain), a present ``TEAM_ID``,
   a well-formed era-parameterized NBA ``game_id``, and — when a
   team-season dimension is supplied — a mapped franchise id. No
   birth-year gate exists here (LeagueGameLog rows carry no birth data;
   that modern gate lives in the age ledger and is era-parameterized
   separately under contract §7).

   This is a **new sibling module** rather than an extension of
   ``bil.data.historical_box``: the pinned SDV canonicalizer (v1 builds
   already published) must stay byte-stable, and the LeagueGameLog schema
   is a distinct versioned era-1 schema (NBA-native ids, raw header
   values, era states) rather than the SDV processed schema. The era
   boundaries mirror ``ERA_NULL_FROM`` in the capture script; a test
   cross-checks the two so they cannot drift silently.

2. **1993-96 hardening builders.** ``team_season_dim`` for the pinned
   1993-94..1995-96 tail (franchise ids, explicit Charlotte decision) and
   a native↔ESPN game crosswalk matched on exact player stat lines,
   which backfills ``game_date``/opponent into native team-games (native
   rows currently carry NULL date/opponent). Matching never guesses:
   ambiguous or candidate-less native team-games stay unmatched and
   flagged. Outputs are new versioned artifacts; pinned v1 builds are
   only ever read.

Charlotte decision (recorded in every dim row for CHH): the pinned NBA-
native files emit the original Hornets under franchise id **1610612766**
(the current NBA/Bobcats attribution) for all of 1993-96, not the
playing-time id 1610612740. The dimension therefore maps source id
1610612766 → franchise 1610612766 for 1993-96, and any pre-1993 rows
emitted under 1610612740 must map to franchise 1610612766 through this
decision row — one franchise, two historical source ids, never two
franchises.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import shutil
from collections import defaultdict
from collections.abc import Mapping, Sequence
from datetime import date, datetime
from pathlib import Path
from typing import Any

ERA1_SCHEMA_VERSION = "era1-leaguegamelog-v1"
TEAM_SEASON_DIM_VERSION = "team-season-dim-1993-96-v1"
GAME_CROSSWALK_VERSION = "native-espn-game-xwalk-v1"
HARDENING_VERSION = "era1-hardening-v1"

# First season_start_year in which each column is officially recorded
# (mirrors ERA_NULL_FROM / PLAYER_TOV_FROM / TEAM_TOV_FROM in the capture
# script; a test asserts the two stay in sync).
FIRST_RECORDED: dict[str, int] = {
    "reb": 1950,
    "minutes": 1951,
    "games_started": 1970,
    "oreb": 1973,
    "dreb": 1973,
    "stl": 1973,
    "blk": 1973,
    "tov_player": 1977,
    "tov_team": 1973,
    "fg3m": 1979,
    "fg3a": 1979,
}

CHARLOTTE_FRANCHISE_TEAM_ID = 1_610_612_766
CHARLOTTE_HISTORICAL_SOURCE_TEAM_ID = 1_610_612_740
CHARLOTTE_DECISION_NOTE = (
    "Charlotte: pinned native files emit the original Hornets under "
    "1610612766 (current NBA/Bobcats attribution) in 1993-96; pre-1993 "
    "rows emitted under playing-time id 1610612740 map to franchise "
    "1610612766 through this decision row (one franchise, two historical "
    "source ids)."
)

# Core counting stats used for exact native↔ESPN player-line matching.
# ``reb`` is excluded: ESPN team totals disagree with their own o/d split
# in these files, while player o+d sums reconcile; minutes are excluded
# (whole-minute ESPN vs decimal native formats).
CROSSWALK_CORE_STATS = (
    "fgm",
    "fga",
    "fg3m",
    "fg3a",
    "ftm",
    "fta",
    "oreb",
    "dreb",
    "ast",
    "stl",
    "blk",
    "tov",
    "pf",
    "pts",
)

_SEASON_TYPES = {
    "regular season": "regular",
    "regular": "regular",
    "playoffs": "playoffs",
    "playoff": "playoffs",
}


def era_recorded_fields(season_start_year: int, grain: str) -> dict[str, bool]:
    """Which canonical stat fields are recorded in this season/grain (contract §2)."""
    tov_from = FIRST_RECORDED["tov_player"] if grain == "P" else FIRST_RECORDED["tov_team"]
    return {
        "reb": season_start_year >= FIRST_RECORDED["reb"],
        "minutes": season_start_year >= FIRST_RECORDED["minutes"],
        "games_started": season_start_year >= FIRST_RECORDED["games_started"],
        "oreb": season_start_year >= FIRST_RECORDED["oreb"],
        "dreb": season_start_year >= FIRST_RECORDED["dreb"],
        "stl": season_start_year >= FIRST_RECORDED["stl"],
        "blk": season_start_year >= FIRST_RECORDED["blk"],
        "tov": season_start_year >= tov_from,
        "fg3m": season_start_year >= FIRST_RECORDED["fg3m"],
        "fg3a": season_start_year >= FIRST_RECORDED["fg3a"],
    }


def parse_league_game_log_payload(payload: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Rows of the LeagueGameLog result set as header-keyed dicts (verbatim values)."""
    result_sets = payload.get("resultSets") or []
    match = next((r for r in result_sets if r.get("name") == "LeagueGameLog"), None)
    if match is None:
        raise ValueError("payload has no LeagueGameLog result set")
    headers = list(match["headers"])
    return [dict(zip(headers, row, strict=True)) for row in match["rowSet"]]


def _to_int(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    return int(number)


def _to_float(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _parse_minutes(value: Any) -> float | None:
    """LeagueGameLog MIN: decimal minutes, or an ``MM:SS`` string (decimal, not seconds)."""
    if isinstance(value, str) and ":" in value:
        parts = value.split(":")
        if len(parts) == 2:
            minutes = _to_float(parts[0])
            seconds = _to_float(parts[1])
            if minutes is not None and seconds is not None:
                return minutes + seconds / 60.0
        return None
    return _to_float(value)


def _parse_game_date(value: Any) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    text = str(value).strip()
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        pass
    for fmt in ("%b %d, %Y", "%B %d, %Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def _parse_matchup(matchup: Any) -> tuple[str | None, str | None, str | None]:
    """``'LAL vs. BOS'`` -> (LAL, BOS, home); ``'LAL @ BOS'`` -> (LAL, BOS, away)."""
    if not matchup:
        return None, None, None
    text = str(matchup).strip()
    for separator, home_away in ((" vs. ", "home"), (" @ ", "away")):
        if separator in text:
            team, opponent = text.split(separator, 1)
            return team.strip() or None, opponent.strip() or None, home_away
    return text or None, None, None


def normalize_season_type(value: str) -> str:
    key = value.strip().lower()
    if key not in _SEASON_TYPES:
        raise ValueError(f"unknown season_type {value!r}; expected Regular Season/Playoffs")
    return _SEASON_TYPES[key]


def validate_game_id(game_id: Any, *, season_type: str, season_start_year: int) -> str:
    """Era-parameterized NBA game-id sanity gate (10 digits: 00|type|YY|sequence)."""
    text = str(game_id).strip() if game_id is not None else ""
    if not (len(text) == 10 and text.isdigit()):
        raise ValueError(f"game_id gate: expected 10-digit NBA game id, got {game_id!r}")
    expected_prefix = "002" if season_type == "regular" else "004"
    if not text.startswith(expected_prefix):
        raise ValueError(
            f"game_id gate: season_type={season_type} expects prefix {expected_prefix}, "
            f"got {text!r}"
        )
    if text[3:5] != f"{season_start_year % 100:02d}":
        raise ValueError(
            f"game_id gate: season digits {text[3:5]!r} do not match "
            f"season_start_year {season_start_year}"
        )
    return text


def _season_year_from_header(value: Any) -> int | None:
    if value is None:
        return None
    match = re.match(r"\s*(\d{4})", str(value))
    return int(match.group(1)) if match else None


def canonicalize_league_game_log(
    payload: Mapping[str, Any],
    *,
    grain: str,
    season_start_year: int,
    season_type: str | None = None,
    team_season_dim: Mapping[tuple[int, int], int] | None = None,
) -> list[dict[str, Any]]:
    """Canonicalize one verbatim LeagueGameLog payload to era1 rows (offline, fail closed).

    ``grain`` is ``'P'`` (player) or ``'T'`` (team) as stored by the capture
    script. ``team_season_dim`` optionally maps ``(season_start_year,
    source_team_id) -> franchise_team_id``; when supplied, an unmapped
    team-season is an identity-gate failure, never a silent NULL franchise.
    """
    if grain not in ("P", "T"):
        raise ValueError(f"grain must be 'P' or 'T', got {grain!r}")
    if not 1946 <= season_start_year <= 1995:
        raise ValueError(
            f"era1 canonicalizer scope is 1946-1995, got season_start_year {season_start_year}"
        )
    declared_type = normalize_season_type(season_type) if season_type else None
    recorded = era_recorded_fields(season_start_year, grain)
    rows: list[dict[str, Any]] = []
    for raw in parse_league_game_log_payload(payload):
        header_year = _season_year_from_header(raw.get("SEASON_YEAR"))
        if header_year is not None and header_year != season_start_year:
            raise ValueError(
                f"SEASON_YEAR gate: payload says {header_year}, caller says {season_start_year}"
            )
        row_type = declared_type or normalize_season_type(
            str(raw.get("SEASON_TYPE") or "Regular Season")
        )
        team_id = _to_int(raw.get("TEAM_ID"))
        if team_id is None or team_id <= 0:
            raise ValueError(
                f"identity gate: TEAM_ID present and positive required, got {raw.get('TEAM_ID')!r}"
            )
        person_id: int | None = None
        if grain == "P":
            person_id = _to_int(raw.get("PLAYER_ID"))
            if person_id is None or person_id <= 0:
                raise ValueError(
                    f"identity gate: PLAYER_ID (person_id) present and positive required, "
                    f"got {raw.get('PLAYER_ID')!r}"
                )
        game_id = validate_game_id(
            raw.get("GAME_ID"), season_type=row_type, season_start_year=season_start_year
        )
        franchise_team_id: int | None = None
        mapping_state = "dim_not_provided"
        if team_season_dim is not None:
            key = (season_start_year, team_id)
            if key not in team_season_dim:
                raise ValueError(f"identity gate: team-season dim has no mapping for {key}")
            franchise_team_id = int(team_season_dim[key])
            mapping_state = "mapped"

        def stat(header: str, canonical: str) -> int | None:
            if not recorded[canonical]:
                return None
            return _to_int(raw.get(header))

        # fgm/fga/ftm/fta/ast/pf/pts are recorded in every Era-1 season.
        fgm = _to_int(raw.get("FGM"))
        fga = _to_int(raw.get("FGA"))
        fg3m = stat("FG3M", "fg3m")
        fg3a = stat("FG3A", "fg3a")
        ftm = _to_int(raw.get("FTM"))
        fta = _to_int(raw.get("FTA"))
        oreb = stat("OREB", "oreb")
        dreb = stat("DREB", "dreb")
        reb_raw = _to_int(raw.get("REB"))
        reb = reb_raw if recorded["reb"] else None
        minutes = _parse_minutes(raw.get("MIN")) if recorded["minutes"] else None
        team_abbr, opp_abbr, home_away = _parse_matchup(raw.get("MATCHUP"))
        wl = str(raw.get("WL") or "").strip().upper()

        def pct(numerator: int | None, denominator: int | None) -> float | None:
            if numerator is None or denominator is None or denominator <= 0:
                return None
            return numerator / denominator

        if recorded["fg3m"] and recorded["fg3a"]:
            fg2_pct = pct(
                None if fgm is None or fg3m is None else fgm - fg3m,
                None if fga is None or fg3a is None else fga - fg3a,
            )
        else:  # pre-1979-80: the 3PT split is unknown, fg2 is the whole FG line
            fg2_pct = pct(fgm, fga)
        missing_fields = sorted(name for name, is_recorded in recorded.items() if not is_recorded)
        game_day = _parse_game_date(raw.get("GAME_DATE"))
        rows.append(
            {
                "schema_version": ERA1_SCHEMA_VERSION,
                "season_start_year": season_start_year,
                "season_type": row_type,
                "grain": "player" if grain == "P" else "team",
                "person_id": person_id,
                "player_name": raw.get("PLAYER_NAME") if grain == "P" else None,
                "team_id": team_id,
                "team_name": raw.get("TEAM_NAME"),
                "franchise_team_id": franchise_team_id,
                "team_mapping_state": mapping_state,
                "team_abbr": team_abbr,
                "opp_abbr": opp_abbr,
                "home_away": home_away,
                "game_id": game_id,
                "game_date": game_day.isoformat() if game_day else None,
                "is_win": True if wl == "W" else False if wl == "L" else None,
                "games_started": (_to_int(raw.get("GS")) if recorded["games_started"] else None),
                "minutes": minutes,
                "minutes_state": "recorded" if recorded["minutes"] else "missing_not_recorded",
                "feature_rate_basis": "recorded_minutes"
                if recorded["minutes"]
                else "per_game_count",
                "fgm": fgm,
                "fga": fga,
                "fg3m": fg3m,
                "fg3a": fg3a,
                "ftm": ftm,
                "fta": fta,
                "oreb": oreb,
                "dreb": dreb,
                "reb": reb,
                "reb_state": (
                    "missing_not_recorded"
                    if not recorded["reb"]
                    else "split_recorded"
                    if recorded["oreb"]
                    else "total_only"
                ),
                "ast": _to_int(raw.get("AST")),
                "tov": stat("TOV", "tov"),
                "stl": stat("STL", "stl"),
                "blk": stat("BLK", "blk"),
                "pf": _to_int(raw.get("PF")),
                "pts": _to_int(raw.get("PTS")),
                "fg_pct": pct(fgm, fga),
                "fg2_pct": fg2_pct,
                "fg3_pct": pct(fg3m, fg3a),
                "ft_pct": pct(ftm, fta),
                "plus_minus": None,
                "plus_minus_raw": raw.get("PLUS_MINUS"),
                "plus_minus_state": "era1_unavailable_null",
                "missing_fields": missing_fields,
            }
        )
    return rows


def canonicalize_payload_file(
    path: Path,
    *,
    grain: str,
    season_start_year: int,
    season_type: str | None = None,
    team_season_dim: Mapping[tuple[int, int], int] | None = None,
) -> list[dict[str, Any]]:
    """Canonicalize one verbatim capture JSON file stored on disk (pilot ingestion)."""
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"payload in {path} is not a JSON object")
    return canonicalize_league_game_log(
        payload,
        grain=grain,
        season_start_year=season_start_year,
        season_type=season_type,
        team_season_dim=team_season_dim,
    )


def validate_team_count_sanity(
    rows: Sequence[Mapping[str, Any]],
    *,
    season_start_year: int,
    team_season_dim: Mapping[tuple[int, int], int] | None = None,
    max_teams: int | None = None,
) -> dict[str, Any]:
    """Era-parameterized team-count gate (never a hardcoded modern 30 for all eras).

    The expected maximum is the number of franchises mapped for the season
    in ``team_season_dim`` when supplied, else ``max_teams``, else the
    Era-1 ceiling of 29 (the 1995-96 league size). Small fixture payloads
    pass trivially; only an over-count fails.
    """
    teams = {int(r["team_id"]) for r in rows if r.get("team_id") is not None}
    if team_season_dim is not None:
        expected_max = len({tid for (year, tid) in team_season_dim if year == season_start_year})
    elif max_teams is not None:
        expected_max = max_teams
    else:
        expected_max = 29
    report = {
        "season_start_year": season_start_year,
        "n_teams": len(teams),
        "max_expected_teams": expected_max,
        "ok": len(teams) <= expected_max,
    }
    if not report["ok"]:
        raise ValueError(
            f"team-count gate: {report['n_teams']} teams exceeds era maximum {expected_max}"
        )
    return report


# --- 1993-96 hardening: team_season_dim + native↔ESPN game crosswalk --------


def _franchise_for(source_team_id: int) -> int:
    if source_team_id == CHARLOTTE_HISTORICAL_SOURCE_TEAM_ID:
        return CHARLOTTE_FRANCHISE_TEAM_ID
    return source_team_id


def build_team_season_dim_rows(native_parquet: Path) -> list[dict[str, Any]]:
    """Team-season dimension rows for the pinned native tail (1993-94..1995-96)."""
    import duckdb

    with duckdb.connect() as con:
        raw_rows = con.execute(
            f"SELECT DISTINCT season_start_year, CAST(source_team_id AS BIGINT) AS tid, "
            f"team_abbr FROM read_parquet('{native_parquet}') ORDER BY 1, 3"
        ).fetchall()
    rows: list[dict[str, Any]] = []
    for season_start_year, source_team_id, team_abbr in raw_rows:
        tid = int(source_team_id)
        is_charlotte = tid in (CHARLOTTE_FRANCHISE_TEAM_ID, CHARLOTTE_HISTORICAL_SOURCE_TEAM_ID)
        rows.append(
            {
                "season_start_year": int(season_start_year),
                "source_system": "nba_stats",
                "source_team_id": tid,
                "team_abbr": str(team_abbr),
                "franchise_team_id": _franchise_for(tid),
                "franchise_abbr": str(team_abbr),
                "pseudo_team_flag": False,
                "team_season_dim_version": TEAM_SEASON_DIM_VERSION,
                "charlotte_decision": CHARLOTTE_DECISION_NOTE if is_charlotte else None,
            }
        )
    return rows


def build_game_crosswalk(
    native_parquet: Path, espn_parquet: Path
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Match native team-games to ESPN team-games on exact player stat lines.

    One output row per native team-game. A match requires a unique best
    ESPN candidate by exact core-stat player-line matches with at least
    half the native players exactly matched; ties, below-threshold and
    candidate-less games stay unmatched and flagged — never guessed.
    Returns ``(rows, report)`` with per-season/type reconciliation counts.
    """
    import duckdb

    core_expr = " AND ".join(f"n.{c} IS NOT DISTINCT FROM e.{c}" for c in CROSSWALK_CORE_STATS)
    with duckdb.connect() as con:
        con.execute(
            f"CREATE TEMP TABLE nat AS SELECT season_start_year, season_type, "
            f"CAST(nba_game_id AS VARCHAR) AS nba_game_id, CAST(source_team_id AS BIGINT) AS team_id, "
            f"team_abbr, home_away, CAST(person_id AS BIGINT) AS person_id, did_not_play, "
            f"{', '.join(CROSSWALK_CORE_STATS)}, pts AS pts_line FROM read_parquet('{native_parquet}')"
        )
        con.execute(
            f"CREATE TEMP TABLE esp AS SELECT season_start_year, season_type, CAST(espn_game_id AS BIGINT) AS espn_game_id, "
            f"CAST(source_team_id AS BIGINT) AS espn_team_id, team_abbr AS espn_team_abbr, "
            f"CAST(game_date AS DATE) AS espn_game_date, CAST(source_opp_team_id AS BIGINT) AS espn_opp_team_id, "
            f"opp_team_abbr AS espn_opp_abbr, home_away AS espn_home_away, "
            f"CAST(person_id AS BIGINT) AS person_id, did_not_play, "
            f"{', '.join(CROSSWALK_CORE_STATS)} FROM read_parquet('{espn_parquet}')"
        )
        edge_rows = con.execute(
            f"""
            SELECT n.season_start_year, n.season_type, n.nba_game_id, n.team_id, n.team_abbr,
                   n.home_away, e.espn_game_id, e.espn_team_id, e.espn_team_abbr,
                   e.espn_game_date, e.espn_opp_team_id, e.espn_opp_abbr, e.espn_home_away,
                   n.person_id
            FROM nat n
            JOIN esp e ON e.person_id = n.person_id AND e.person_id IS NOT NULL
              AND e.season_start_year = n.season_start_year AND e.season_type = n.season_type
              AND NOT coalesce(e.did_not_play, false) AND {core_expr}
            """
        ).fetchall()
        native_team_games = con.execute(
            "SELECT season_start_year, season_type, nba_game_id, team_id, team_abbr, home_away, "
            "count(*) AS players, sum(pts_line) AS team_pts FROM nat GROUP BY ALL ORDER BY 1, 2, 3, 4"
        ).fetchall()
        espn_team_games = con.execute(
            "SELECT e.espn_game_id, e.espn_team_id, count(*) AS players, sum(e.pts) AS team_pts "
            "FROM esp e WHERE NOT coalesce(e.did_not_play, false) GROUP BY ALL"
        ).fetchall()
    espn_by_game_team = {
        (int(gid), int(tid)): {"players": int(players), "team_pts": int(pts or 0)}
        for gid, tid, players, pts in espn_team_games
    }
    # Candidates per native team-game: espn_key -> (matched persons, espn row fields)
    candidates: dict[tuple[Any, ...], dict[tuple[int, int], dict[str, Any]]] = defaultdict(dict)
    for row in edge_rows:
        (
            season_year,
            season_type,
            nba_game_id,
            nat_team_id,
            nat_abbr,
            nat_home,
            espn_game_id,
            espn_team_id,
            espn_abbr,
            espn_date,
            espn_opp_id,
            espn_opp_abbr,
            espn_home,
            person_id,
        ) = row
        key = (int(season_year), str(season_type), str(nba_game_id), int(nat_team_id))
        espn_key = (int(espn_game_id), int(espn_team_id))
        entry = candidates[key].setdefault(
            espn_key,
            {
                "espn_game_id": int(espn_game_id),
                "espn_team_id": int(espn_team_id),
                "espn_team_abbr": espn_abbr,
                "espn_game_date": espn_date.isoformat() if espn_date else None,
                "espn_opp_team_id": int(espn_opp_id) if espn_opp_id is not None else None,
                "espn_opp_abbr": espn_opp_abbr,
                "espn_home_away": espn_home,
                "nat_abbr": nat_abbr,
                "nat_home_away": nat_home,
                "persons": set(),
            },
        )
        entry["persons"].add(int(person_id))

    rows: list[dict[str, Any]] = []
    report_by_key: dict[str, dict[str, Any]] = {}

    def report_block(season_year: int, season_type: str) -> dict[str, Any]:
        block = report_by_key.setdefault(
            f"{season_year}:{season_type}",
            {
                "season_start_year": season_year,
                "season_type": season_type,
                "native_team_games": 0,
                "matched_team_games": 0,
                "unmatched_no_candidate": 0,
                "unmatched_ambiguous": 0,
                "unmatched_below_threshold": 0,
                "exact_player_matches": 0,
                "native_player_rows_in_matched_games": 0,
                "native_player_rows_without_exact_match": 0,
                "espn_player_rows_in_matched_games_without_exact_match": 0,
                "points_diff_native_minus_espn_in_matched_games": 0,
            },
        )
        return block

    for (
        season_year,
        season_type,
        nba_game_id,
        nat_team_id,
        nat_abbr,
        nat_home,
        players,
        team_pts,
    ) in native_team_games:
        season_year_i, team_id_i, players_i = int(season_year), int(nat_team_id), int(players)
        block = report_block(season_year_i, str(season_type))
        block["native_team_games"] += 1
        key = (season_year_i, str(season_type), str(nba_game_id), team_id_i)
        cands = candidates.get(key, {})
        ranked = sorted(
            cands.values(),
            key=lambda c: (-len(c["persons"]), c["espn_game_id"], c["espn_team_id"]),
        )
        winner = ranked[0] if ranked else None
        tied = len(ranked) > 1 and len(ranked[1]["persons"]) == len(ranked[0]["persons"])
        base: dict[str, Any] = {
            "season_start_year": season_year_i,
            "season_type": str(season_type),
            "nba_game_id": str(nba_game_id),
            "native_source_team_id": team_id_i,
            "native_team_abbr": nat_abbr,
            "native_home_away": nat_home,
            "espn_game_id": None,
            "espn_source_team_id": None,
            "espn_team_abbr": None,
            "espn_game_date": None,
            "espn_opp_team_id": None,
            "espn_opp_team_abbr": None,
            "espn_home_away": None,
            "match_status": "unmatched_no_candidate",
            "matched_players": 0,
            "native_players": players_i,
            "game_crosswalk_version": GAME_CROSSWALK_VERSION,
        }
        if winner is not None and tied:
            base["match_status"] = "unmatched_ambiguous"
            block["unmatched_ambiguous"] += 1
        elif winner is not None and 2 * len(winner["persons"]) < players_i:
            # A coincidental single-line overlap with another game is not a
            # match: require at least half the native players to agree exactly.
            base["match_status"] = "unmatched_below_threshold"
            base["matched_players"] = len(winner["persons"])
            block["unmatched_below_threshold"] += 1
        elif winner is not None:
            matched = len(winner["persons"])
            espn_info = espn_by_game_team.get((winner["espn_game_id"], winner["espn_team_id"]), {})
            base.update(
                {
                    "espn_game_id": winner["espn_game_id"],
                    "espn_source_team_id": winner["espn_team_id"],
                    "espn_team_abbr": winner["espn_team_abbr"],
                    "espn_game_date": winner["espn_game_date"],
                    "espn_opp_team_id": winner["espn_opp_team_id"],
                    "espn_opp_team_abbr": winner["espn_opp_abbr"],
                    "espn_home_away": winner["espn_home_away"],
                    "match_status": "exact_player_stat_match",
                    "matched_players": matched,
                }
            )
            block["matched_team_games"] += 1
            block["exact_player_matches"] += matched
            block["native_player_rows_in_matched_games"] += players_i
            block["native_player_rows_without_exact_match"] += players_i - matched
            block["espn_player_rows_in_matched_games_without_exact_match"] += (
                int(espn_info.get("players", 0)) - matched
            )
            block["points_diff_native_minus_espn_in_matched_games"] += int(team_pts or 0) - int(
                espn_info.get("team_pts", 0)
            )
        else:
            block["unmatched_no_candidate"] += 1
        rows.append(base)
    report = {
        "game_crosswalk_version": GAME_CROSSWALK_VERSION,
        "core_stats": list(CROSSWALK_CORE_STATS),
        "by_season_type": [report_by_key[k] for k in sorted(report_by_key)],
        "notes": [
            "Match = unique best ESPN candidate by exact core-stat player lines (person_id join) with at least half the native players exactly matched.",
            "Unmatched/ambiguous/below-threshold native team-games are flagged, never guessed.",
            "espn_game_date/espn opponent fields backfill native game_date/opponent (ESPN id namespace retained).",
        ],
    }
    return rows, report


def apply_game_crosswalk_backfill(
    native_rows: Sequence[Mapping[str, Any]], crosswalk_rows: Sequence[Mapping[str, Any]]
) -> list[dict[str, Any]]:
    """Fill native ``game_date``/opponent from matched ESPN crosswalk rows (pure)."""
    by_key = {
        (
            int(r["season_start_year"]),
            str(r["season_type"]),
            str(r["nba_game_id"]),
            int(r["native_source_team_id"]),
        ): r
        for r in crosswalk_rows
    }
    out: list[dict[str, Any]] = []
    for row in native_rows:
        key = (
            int(row["season_start_year"]),
            str(row["season_type"]),
            str(row["nba_game_id"]),
            int(row["source_team_id"]),
        )
        match = by_key.get(key)
        filled = dict(row)
        native_date = row.get("game_date")
        native_opp = row.get("opp_team_abbr")
        filled["game_date_backfilled"] = (
            native_date
            if native_date is not None
            else (match.get("espn_game_date") if match else None)
        )
        filled["game_date_source"] = (
            "native"
            if native_date is not None
            else "espn_crosswalk"
            if match is not None and match.get("espn_game_date") is not None
            else None
        )
        filled["opp_team_abbr_backfilled"] = (
            native_opp
            if native_opp is not None
            else (match.get("espn_opp_team_abbr") if match else None)
        )
        filled["opp_source_team_id_backfilled"] = (
            row.get("source_opp_team_id")
            if native_opp is not None
            else (match.get("espn_opp_team_id") if match else None)
        )
        filled["opp_backfill_namespace"] = (
            "native" if native_opp is not None else "espn" if match else None
        )
        filled["crosswalk_match_status"] = match.get("match_status") if match else None
        out.append(filled)
    return out


def _write_parquet(rows: Sequence[Mapping[str, Any]], path: Path) -> None:
    import duckdb

    if not rows:
        raise ValueError(f"no rows to write for {path}")
    columns = list(rows[0].keys())

    def sql_type(column: str) -> str:
        for row in rows:
            value = row.get(column)
            if value is None:
                continue
            if isinstance(value, bool):
                return "BOOLEAN"
            if isinstance(value, int):
                return "BIGINT"
            if isinstance(value, float):
                return "DOUBLE"
            return "VARCHAR"
        return "VARCHAR"

    with duckdb.connect() as con:
        con.execute("CREATE TABLE t (" + ", ".join(f'"{c}" {sql_type(c)}' for c in columns) + ")")
        con.executemany(
            f"INSERT INTO t VALUES ({', '.join('?' for _ in columns)})",
            [tuple(row.get(c) for c in columns) for row in rows],
        )
        con.execute(f"COPY t TO '{path}' (FORMAT PARQUET)")


def build_hardening_artifacts(
    native_parquet: Path, espn_parquet: Path, out_dir: Path
) -> dict[str, Any]:
    """Write team_season_dim + game_crosswalk + report.json into a fresh ``out_dir``.

    Inputs are read-only; pinned v1 builds are never mutated. Refuses a
    non-empty output directory.
    """
    if out_dir.exists() and any(out_dir.iterdir()):
        raise ValueError(f"output directory is not empty: {out_dir}")
    dim_rows = build_team_season_dim_rows(native_parquet)
    crosswalk_rows, reconciliation = build_game_crosswalk(native_parquet, espn_parquet)
    staging = out_dir.with_name(f".{out_dir.name}.staging-{os.getpid()}")
    staging.mkdir(parents=True)
    try:
        _write_parquet(dim_rows, staging / "team_season_dim.parquet")
        _write_parquet(crosswalk_rows, staging / "game_crosswalk.parquet")
        report: dict[str, Any] = {
            "hardening_version": HARDENING_VERSION,
            "issue": 492,
            "team_season_dim_version": TEAM_SEASON_DIM_VERSION,
            "game_crosswalk_version": GAME_CROSSWALK_VERSION,
            "team_season_dim_rows": len(dim_rows),
            "charlotte_decision": CHARLOTTE_DECISION_NOTE,
            "reconciliation": reconciliation,
            "inputs": {"native": str(native_parquet), "espn": str(espn_parquet)},
            "sha256": {
                "native_input": hashlib.sha256(Path(native_parquet).read_bytes()).hexdigest(),
                "espn_input": hashlib.sha256(Path(espn_parquet).read_bytes()).hexdigest(),
            },
        }
        (staging / "report.json").write_text(
            json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        if out_dir.exists():
            out_dir.rmdir()
        staging.rename(out_dir)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    return report


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    harden = sub.add_parser(
        "harden-1993-96",
        help="build team_season_dim + native/espn crosswalk artifacts (read-only inputs)",
    )
    harden.add_argument("--native", type=Path, required=True)
    harden.add_argument("--espn", type=Path, required=True)
    harden.add_argument("--out", type=Path, required=True)
    canon = sub.add_parser(
        "canonicalize-file", help="canonicalize one stored LeagueGameLog JSON payload to JSONL"
    )
    canon.add_argument("payload", type=Path)
    canon.add_argument("--grain", choices=("P", "T"), required=True)
    canon.add_argument("--season-start", type=int, required=True)
    canon.add_argument("--season-type", default=None)
    canon.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.action == "harden-1993-96":
        report = build_hardening_artifacts(args.native, args.espn, args.out)
        print(json.dumps(report["reconciliation"]["by_season_type"], indent=2, sort_keys=True))
    else:
        rows = canonicalize_payload_file(
            args.payload,
            grain=args.grain,
            season_start_year=args.season_start,
            season_type=args.season_type,
        )
        args.out.write_text(
            "".join(json.dumps(row, sort_keys=True) + "\n" for row in rows), encoding="utf-8"
        )
        print(json.dumps({"rows": len(rows)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
