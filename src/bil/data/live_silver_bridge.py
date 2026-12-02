"""Bridge Mac mini local_capture NBA liveData JSONs into silver-tier season tables (#219, #167).

Reads finalized games from ``<store>/state/finalized_games.json``, verifies every raw object's
SHA-256 digest on disk, and writes schema-compatible ADR-0051 ``silver_preliminary`` outputs:
* ``player_game_logs.parquet`` — player-game box rows (exact canonical column names/types,
  with ``season`` storing the season ending year, e.g. ``2027`` for ``00226*``)
* ``team_game_logs.parquet`` — team-game box rows (``min`` in game-length minutes, e.g. 48.0)
* ``cdnnba_live_<season>.csv`` — ``cdnnba``-schema play-by-play actions (compatible with
  ``bil.data.pilot_v3_events`` and ``bil.data.pilot_v3_r4``)
* ``live_actions.parquet`` — DuckDB-queryable columnar copy of all liveData actions
* ``silver_manifest.json`` — content-addressed manifest binding every input game digest and
  output file digest under ADR-0051's 3-tier next-day finality contract.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import os
import re
import sys
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime
from hashlib import sha256
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import duckdb

from bil.data.local_capture import object_path

VERSION = "live-silver-bridge-adr-0051-v1"
EASTERN = ZoneInfo("America/New_York")
ISO_MIN_RE = re.compile(r"^PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+(?:\.\d+)?)S)?$")
DIGEST_RE = re.compile(r"^[0-9a-f]{64}$")

CDNNBA_HEADERS: tuple[str, ...] = (
    "actionNumber",
    "clock",
    "timeActual",
    "period",
    "periodType",
    "actionType",
    "subType",
    "qualifiers",
    "personId",
    "x",
    "y",
    "possession",
    "scoreHome",
    "scoreAway",
    "edited",
    "orderNumber",
    "isTargetScoreLastPeriod",
    "xLegacy",
    "yLegacy",
    "isFieldGoal",
    "side",
    "description",
    "personIdsFilter",
    "teamId",
    "teamTricode",
    "descriptor",
    "jumpBallRecoveredName",
    "jumpBallRecoverdPersonId",
    "playerName",
    "playerNameI",
    "jumpBallWonPlayerName",
    "jumpBallWonPersonId",
    "jumpBallLostPlayerName",
    "jumpBallLostPersonId",
    "area",
    "areaDetail",
    "shotDistance",
    "shotResult",
    "shotActionNumber",
    "reboundTotal",
    "reboundDefensiveTotal",
    "reboundOffensiveTotal",
    "pointsTotal",
    "assistPlayerNameInitial",
    "assistPersonId",
    "assistTotal",
    "officialId",
    "foulPersonalTotal",
    "foulTechnicalTotal",
    "foulDrawnPlayerName",
    "foulDrawnPersonId",
    "turnoverTotal",
    "stealPlayerName",
    "stealPersonId",
    "blockPlayerName",
    "blockPersonId",
    "gameId",
)


class SilverBridgeError(RuntimeError):
    """Raised when local capture objects fail digest or schema verification."""


def parse_iso_minutes(raw: Any) -> float:
    """Parse NBA liveData ISO-8601 duration (e.g. ``PT34M12.00S``) into decimal minutes."""
    if raw is None:
        return 0.0
    if isinstance(raw, bool):
        raise SilverBridgeError(f"boolean is not a valid duration: {raw!r}")
    if isinstance(raw, (int, float)):
        val = float(raw)
        if not math.isfinite(val) or val < 0.0:
            raise SilverBridgeError(f"invalid numeric duration: {raw!r}")
        return val
    text = str(raw).strip()
    if not text:
        return 0.0
    match = ISO_MIN_RE.match(text)
    if match:
        if match.group(1) is None and match.group(2) is None and match.group(3) is None:
            raise SilverBridgeError(f"empty ISO-8601 duration: {text!r}")
        hours = float(match.group(1) or 0.0)
        mins = float(match.group(2) or 0.0)
        secs = float(match.group(3) or 0.0)
        return hours * 60.0 + mins + secs / 60.0
    if ":" in text:
        parts = text.split(":")
        if len(parts) == 2:
            try:
                mins = float(parts[0])
                secs = float(parts[1])
            except ValueError as exc:
                raise SilverBridgeError(f"invalid MM:SS duration: {text!r}") from exc
            if not (math.isfinite(mins) and math.isfinite(secs)) or mins < 0.0 or secs < 0.0:
                raise SilverBridgeError(f"negative or non-finite duration: {text!r}")
            return mins + secs / 60.0
    raise SilverBridgeError(f"unrecognized duration format: {text!r}")


def _int_stat(stats: Mapping[str, Any], key: str) -> int:
    val = stats.get(key)
    if val is None or val == "":
        return 0
    return int(round(float(val)))


def _float_stat(stats: Mapping[str, Any], key: str) -> float | None:
    val = stats.get(key)
    if val is None or val == "":
        return None
    return float(val)


def _team_points(team_obj: Mapping[str, Any]) -> int:
    tstats = team_obj.get("statistics") or {}
    pts = _int_stat(tstats, "points")
    if pts:
        return pts
    raw_score = team_obj.get("score")
    return int(raw_score) if raw_score is not None else 0


def _season_from_game_id(game_id: str) -> int:
    """Extract NBA season start year from 10-digit game_id (e.g. ``0022600301`` -> ``2026``)."""
    if len(game_id) != 10 or not game_id.isdigit():
        raise SilverBridgeError(f"invalid game_id: {game_id!r}")
    yy = int(game_id[3:5])
    return 1900 + yy if yy >= 90 else 2000 + yy


def _game_date_et(game: Mapping[str, Any]) -> date:
    raw_et = game.get("gameEt")
    if isinstance(raw_et, str) and len(raw_et) >= 10:
        return date.fromisoformat(raw_et[:10])
    raw_utc = game.get("gameTimeUTC")
    if isinstance(raw_utc, str) and raw_utc:
        dt = datetime.fromisoformat(raw_utc.replace("Z", "+00:00"))
        return dt.astimezone(EASTERN).date()
    raise SilverBridgeError(f"boxscore missing gameEt/gameTimeUTC for {game.get('gameId')}")


def _read_verified_json(store: Path, expected_sha256: str) -> dict[str, Any]:
    if not DIGEST_RE.fullmatch(expected_sha256):
        raise SilverBridgeError(f"invalid SHA-256 digest: {expected_sha256!r}")
    path = object_path(store, expected_sha256)
    if not path.exists():
        raise SilverBridgeError(f"missing local capture object: {path}")
    payload = path.read_bytes()
    if sha256(payload).hexdigest() != expected_sha256:
        raise SilverBridgeError(f"SHA-256 mismatch on object: {path}")
    try:
        data = json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SilverBridgeError(f"invalid JSON in {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise SilverBridgeError(f"expected JSON object in {path}")
    return data


def extract_boxscore_rows(
    box_json: Mapping[str, Any],
    *,
    expected_game_id: str | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Convert one NBA liveData ``boxscore_{game_id}.json`` into player and team log rows."""
    game = box_json.get("game")
    if not isinstance(game, Mapping):
        raise SilverBridgeError("boxscore JSON missing game object")
    game_id = str(game.get("gameId", ""))
    if expected_game_id is not None and game_id != expected_game_id:
        raise SilverBridgeError(f"boxscore gameId {game_id!r} != expected {expected_game_id!r}")
    season_start = _season_from_game_id(game_id)
    # Canonical Bill Mill box logs store the season ending year (e.g. 2027 for 2026-27 / 00226*).
    season_end = season_start + 1
    game_date = _game_date_et(game)

    home_team = game.get("homeTeam")
    away_team = game.get("awayTeam")
    if not isinstance(home_team, Mapping) or not isinstance(away_team, Mapping):
        raise SilverBridgeError(f"boxscore missing homeTeam/awayTeam for {game_id}")

    home_id = str(home_team["teamId"])
    away_id = str(away_team["teamId"])
    home_pts = _team_points(home_team)
    away_pts = _team_points(away_team)

    team_rows: list[dict[str, Any]] = []
    player_rows: list[dict[str, Any]] = []

    for is_home, team_obj, pts, opp_id, opp_pts in (
        (True, home_team, home_pts, away_id, away_pts),
        (False, away_team, away_pts, home_id, home_pts),
    ):
        tid = str(team_obj["teamId"])
        tstats = team_obj.get("statistics") or {}
        win = pts > opp_pts
        plus_minus = pts - opp_pts

        team_rows.append(
            {
                "season": season_end,
                "game_id": game_id,
                "team_id": tid,
                "opp_team_id": opp_id,
                "game_date": game_date,
                "home": is_home,
                "win": win,
                # NBA liveData team minutes are total player-minutes (240.0); canonical logs use 48.0.
                "min": parse_iso_minutes(tstats.get("minutes")) / 5.0,
                "fgm": _int_stat(tstats, "fieldGoalsMade"),
                "fga": _int_stat(tstats, "fieldGoalsAttempted"),
                "fg_pct": _float_stat(tstats, "fieldGoalsPercentage"),
                "fg3m": _int_stat(tstats, "threePointersMade"),
                "fg3a": _int_stat(tstats, "threePointersAttempted"),
                "fg3_pct": _float_stat(tstats, "threePointersPercentage"),
                "ftm": _int_stat(tstats, "freeThrowsMade"),
                "fta": _int_stat(tstats, "freeThrowsAttempted"),
                "ft_pct": _float_stat(tstats, "freeThrowsPercentage"),
                "oreb": _int_stat(tstats, "reboundsOffensive"),
                "dreb": _int_stat(tstats, "reboundsDefensive"),
                "reb": _int_stat(tstats, "reboundsTotal"),
                "ast": _int_stat(tstats, "assists"),
                "tov": _int_stat(tstats, "turnoversTotal") or _int_stat(tstats, "turnovers"),
                "stl": _int_stat(tstats, "steals"),
                "blk": _int_stat(tstats, "blocks"),
                "blka": _int_stat(tstats, "blocksReceived"),
                "pf": _int_stat(tstats, "foulsPersonal"),
                "pfd": _int_stat(tstats, "foulsDrawn"),
                "pts": pts,
                "plus_minus": plus_minus,
            }
        )

        for p in team_obj.get("players", []):
            if not isinstance(p, Mapping):
                continue
            played = str(p.get("played", "0")) == "1"
            pstats = p.get("statistics") or {}
            mins = parse_iso_minutes(pstats.get("minutes"))
            if not played and mins <= 0.0:
                continue
            pid = str(p["personId"])
            player_rows.append(
                {
                    "season": season_end,
                    "game_id": game_id,
                    "player_id": pid,
                    "team_id": tid,
                    "opp_team_id": opp_id,
                    "game_date": game_date,
                    "home": is_home,
                    "win": win,
                    "min": mins,
                    "fgm": _int_stat(pstats, "fieldGoalsMade"),
                    "fga": _int_stat(pstats, "fieldGoalsAttempted"),
                    "fg_pct": _float_stat(pstats, "fieldGoalsPercentage"),
                    "fg3m": _int_stat(pstats, "threePointersMade"),
                    "fg3a": _int_stat(pstats, "threePointersAttempted"),
                    "fg3_pct": _float_stat(pstats, "threePointersPercentage"),
                    "ftm": _int_stat(pstats, "freeThrowsMade"),
                    "fta": _int_stat(pstats, "freeThrowsAttempted"),
                    "ft_pct": _float_stat(pstats, "freeThrowsPercentage"),
                    "oreb": _int_stat(pstats, "reboundsOffensive"),
                    "dreb": _int_stat(pstats, "reboundsDefensive"),
                    "reb": _int_stat(pstats, "reboundsTotal"),
                    "ast": _int_stat(pstats, "assists"),
                    "tov": _int_stat(pstats, "turnovers"),
                    "stl": _int_stat(pstats, "steals"),
                    "blk": _int_stat(pstats, "blocks"),
                    "blka": _int_stat(pstats, "blocksReceived"),
                    "pf": _int_stat(pstats, "foulsPersonal"),
                    "pfd": _int_stat(pstats, "foulsDrawn"),
                    "pts": _int_stat(pstats, "points"),
                    "plus_minus": _int_stat(pstats, "plusMinusPoints"),
                }
            )

    return player_rows, team_rows


def _csv_cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, list):
        if all(not isinstance(item, (list, dict)) for item in value):
            return ", ".join(str(item) for item in value)
        return json.dumps(value, separators=(",", ":"))
    if isinstance(value, dict):
        return json.dumps(value, separators=(",", ":"))
    return str(value)


def extract_cdnnba_rows(
    pbp_json: Mapping[str, Any],
    *,
    expected_game_id: str | None = None,
) -> list[dict[str, str]]:
    """Convert one NBA liveData ``playbyplay_{game_id}.json`` into ``cdnnba`` CSV rows."""
    game = pbp_json.get("game")
    if not isinstance(game, Mapping):
        raise SilverBridgeError("playbyplay JSON missing game object")
    game_id = str(game.get("gameId", ""))
    if expected_game_id is not None and game_id != expected_game_id:
        raise SilverBridgeError(f"playbyplay gameId {game_id!r} != expected {expected_game_id!r}")
    actions = game.get("actions")
    if not isinstance(actions, list):
        raise SilverBridgeError(f"playbyplay JSON missing actions list for {game_id}")
    out: list[dict[str, str]] = []
    for act in actions:
        if not isinstance(act, Mapping):
            continue
        row = {col: _csv_cell(act.get(col)) for col in CDNNBA_HEADERS}
        row["gameId"] = game_id
        out.append(row)
    return out


def _write_parquet_atomic(
    path: Path, rows: Sequence[Mapping[str, Any]], columns: Sequence[tuple[str, str]]
) -> str:
    """Atomically write ``rows`` into a typed DuckDB Parquet file and return its SHA-256 digest."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".{os.getpid()}.tmp")
    schema = ", ".join(f'"{col}" {dtype}' for col, dtype in columns)
    try:
        with duckdb.connect() as conn:
            conn.execute(f"CREATE TABLE out_tbl ({schema})")
            if rows:
                col_names = [col for col, _ in columns]
                placeholders = ", ".join("?" for _ in col_names)
                col_list = ", ".join(f'"{col}"' for col in col_names)
                conn.executemany(
                    f"INSERT INTO out_tbl ({col_list}) VALUES ({placeholders})",
                    [[r[c] for c in col_names] for r in rows],
                )
            escaped = str(tmp).replace("'", "''")
            conn.execute(f"COPY out_tbl TO '{escaped}' (FORMAT PARQUET, COMPRESSION ZSTD)")
        digest = sha256(tmp.read_bytes()).hexdigest()
        os.replace(tmp, path)
        return digest
    except Exception:
        tmp.unlink(missing_ok=True)
        raise


def _write_csv_atomic(path: Path, rows: Sequence[Mapping[str, str]], headers: Sequence[str]) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".{os.getpid()}.tmp")
    try:
        with tmp.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=headers)
            writer.writeheader()
            writer.writerows(rows)
        digest = sha256(tmp.read_bytes()).hexdigest()
        os.replace(tmp, path)
        return digest
    except Exception:
        tmp.unlink(missing_ok=True)
        raise


def _write_json_atomic(path: Path, data: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".{os.getpid()}.tmp")
    try:
        tmp.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        os.replace(tmp, path)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise


BOX_COMMON_COLUMNS: tuple[tuple[str, str], ...] = (
    ("season", "INTEGER"),
    ("game_id", "VARCHAR"),
    ("team_id", "VARCHAR"),
    ("opp_team_id", "VARCHAR"),
    ("game_date", "DATE"),
    ("home", "BOOLEAN"),
    ("win", "BOOLEAN"),
    ("min", "DOUBLE"),
    ("fgm", "INTEGER"),
    ("fga", "INTEGER"),
    ("fg_pct", "DOUBLE"),
    ("fg3m", "INTEGER"),
    ("fg3a", "INTEGER"),
    ("fg3_pct", "DOUBLE"),
    ("ftm", "INTEGER"),
    ("fta", "INTEGER"),
    ("ft_pct", "DOUBLE"),
    ("oreb", "INTEGER"),
    ("dreb", "INTEGER"),
    ("reb", "INTEGER"),
    ("ast", "INTEGER"),
    ("tov", "INTEGER"),
    ("stl", "INTEGER"),
    ("blk", "INTEGER"),
    ("blka", "INTEGER"),
    ("pf", "INTEGER"),
    ("pfd", "INTEGER"),
    ("pts", "INTEGER"),
    ("plus_minus", "INTEGER"),
)
PLAYER_COLUMNS: tuple[tuple[str, str], ...] = (
    BOX_COMMON_COLUMNS[:2] + (("player_id", "VARCHAR"),) + BOX_COMMON_COLUMNS[2:]
)
TEAM_COLUMNS: tuple[tuple[str, str], ...] = BOX_COMMON_COLUMNS


def build_silver_from_local_capture(
    store: Path,
    output_dir: Path,
    *,
    season: int,
) -> dict[str, Any]:
    """Export all finalized games for ``season`` (start year, e.g. 2026) into ``output_dir``."""
    finalized_path = store / "state" / "finalized_games.json"
    if not finalized_path.exists():
        finalized: dict[str, Any] = {}
    else:
        finalized = json.loads(finalized_path.read_text(encoding="utf-8"))

    selected_ids = sorted(gid for gid in finalized if _season_from_game_id(gid) == season)
    player_rows: list[dict[str, Any]] = []
    team_rows: list[dict[str, Any]] = []
    action_rows: list[dict[str, str]] = []
    included_games: dict[str, dict[str, Any]] = {}

    for gid in selected_ids:
        meta = finalized[gid]
        pbp_sha = str(meta["pbp_sha256"])
        box_sha = str(meta["box_sha256"])
        pbp_json = _read_verified_json(store, pbp_sha)
        box_json = _read_verified_json(store, box_sha)

        p_rows, t_rows = extract_boxscore_rows(box_json, expected_game_id=gid)
        a_rows = extract_cdnnba_rows(pbp_json, expected_game_id=gid)
        player_rows.extend(p_rows)
        team_rows.extend(t_rows)
        action_rows.extend(a_rows)
        included_games[gid] = {
            "captured_utc": meta.get("captured_utc"),
            "pbp_sha256": pbp_sha,
            "box_sha256": box_sha,
            "player_rows": len(p_rows),
            "action_rows": len(a_rows),
        }

    output_dir.mkdir(parents=True, exist_ok=True)
    player_path = output_dir / "player_game_logs.parquet"
    team_path = output_dir / "team_game_logs.parquet"
    csv_path = output_dir / f"cdnnba_live_{season}.csv"
    actions_parquet_path = output_dir / "live_actions.parquet"

    player_sha = _write_parquet_atomic(player_path, player_rows, PLAYER_COLUMNS)
    team_sha = _write_parquet_atomic(team_path, team_rows, TEAM_COLUMNS)
    csv_sha = _write_csv_atomic(csv_path, action_rows, CDNNBA_HEADERS)
    action_columns = tuple((col, "VARCHAR") for col in CDNNBA_HEADERS)
    actions_parquet_sha = _write_parquet_atomic(actions_parquet_path, action_rows, action_columns)

    manifest = {
        "version": VERSION,
        "tier": "silver_preliminary",
        "adr": "ADR-0051",
        "season_start_year": season,
        "season_end_year": season + 1,
        "built_utc": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "games": len(included_games),
        "included_games": included_games,
        "outputs": {
            "player_game_logs.parquet": {"sha256": player_sha, "rows": len(player_rows)},
            "team_game_logs.parquet": {"sha256": team_sha, "rows": len(team_rows)},
            f"cdnnba_live_{season}.csv": {"sha256": csv_sha, "rows": len(action_rows)},
            "live_actions.parquet": {"sha256": actions_parquet_sha, "rows": len(action_rows)},
        },
    }
    _write_json_atomic(output_dir / "silver_manifest.json", manifest)
    return manifest


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Export Mac mini local_capture NBA liveData games into silver-tier tables"
    )
    parser.add_argument("store", type=Path, help="Path to local_capture store")
    parser.add_argument("output_dir", type=Path, help="Output directory for silver tables")
    parser.add_argument("--season", type=int, required=True, help="Season start year (e.g. 2026)")
    args = parser.parse_args(argv)
    manifest = build_silver_from_local_capture(args.store, args.output_dir, season=args.season)
    print(
        json.dumps(
            {
                "season_start_year": manifest["season_start_year"],
                "season_end_year": manifest["season_end_year"],
                "tier": manifest["tier"],
                "games": manifest["games"],
                "outputs": manifest["outputs"],
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
