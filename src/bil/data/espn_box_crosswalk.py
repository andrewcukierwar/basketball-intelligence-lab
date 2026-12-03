"""Crosswalk captured SportsDataverse ESPN box scores to NBA games and players (#303).

Makes Mac mini ``postgame_github`` captures usable for box-history (``bil.features.box_build``),
team-outcome (``bil.models.team_outcomes``), and availability/realized-minutes
(``bil.models.availability_minutes``, ``bil.models.availability_benchmark``) consumers when the
direct NBA CDN is unavailable.

Key guarantees:
* Verifies SHA-256 digests of every captured input object before reading.
* Joins games strictly 1-to-1 on ``(game_date, home_team, away_team)`` with explicit ESPN-to-NBA
  abbreviation normalization and retains both source keys and earliest observation clocks.
* Resolves players deterministically with tiered corroboration (same-game Bentes lineups,
  ``sdv_nba_rosters`` team match, ``NBA_Player_Movement.json`` team match, then unique global
  roster/movement fallbacks), enforcing global 1-to-1 ``espn_athlete_id <-> nba_player_id``
  uniqueness without fuzzy guessing.
* Any conflicting identity, score, box total, or minute total remains explicitly unresolved and
  is quarantined out of the emitted canonical ``player_game_logs.parquet`` and
  ``team_game_logs.parquet`` tables.
* Separates the game's played date (``game_date``) from when the captured bytes first became
  usable for a later forecast (``available_at_utc``), including movement observation clocks.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import duckdb

from bil.data.live_2027_silver import latest_postgame_github_manifest
from bil.data.live_silver_bridge import (
    PLAYER_COLUMNS,
    TEAM_COLUMNS,
    _write_json_atomic,
    _write_parquet_atomic,
)
from bil.features.box_build import load_appearances
from bil.models.availability_benchmark import score_team_minutes
from bil.models.availability_minutes import BoxGameCapture, box_at
from bil.models.team_outcomes import team_games

VERSION = "espn-box-crosswalk-issue-303-v1"
EASTERN = ZoneInfo("America/New_York")
DIGEST_RE = re.compile(r"^[0-9a-f]{64}$")
LINEUP_TOKEN_RE = re.compile(r"^\s*(\d+)\s+(.+?)\s*$")
NAME_SUFFIXES = frozenset({"jr", "sr", "ii", "iii", "iv", "v"})

# Integer-rounded player minutes across 10-12 active players can drift by up to +/- 0.5/player.
MAX_TEAM_MINUTES_ROUNDING_TOL = 6.0

ESPN_TO_NBA_TRICODE: dict[str, str] = {
    "GS": "GSW",
    "NO": "NOP",
    "NY": "NYK",
    "SA": "SAS",
    "UTAH": "UTA",
    "WSH": "WAS",
}

NBA_TEAM_IDS: dict[str, str] = {
    "ATL": "1610612737",
    "BKN": "1610612751",
    "BOS": "1610612738",
    "CHA": "1610612766",
    "CHI": "1610612741",
    "CLE": "1610612739",
    "DAL": "1610612742",
    "DEN": "1610612743",
    "DET": "1610612765",
    "GSW": "1610612744",
    "HOU": "1610612745",
    "IND": "1610612754",
    "LAC": "1610612746",
    "LAL": "1610612747",
    "MEM": "1610612763",
    "MIA": "1610612748",
    "MIL": "1610612749",
    "MIN": "1610612750",
    "NOP": "1610612740",
    "NYK": "1610612752",
    "OKC": "1610612760",
    "ORL": "1610612753",
    "PHI": "1610612755",
    "PHX": "1610612756",
    "POR": "1610612757",
    "SAC": "1610612758",
    "SAS": "1610612759",
    "TOR": "1610612761",
    "UTA": "1610612762",
    "WAS": "1610612764",
}
NBA_TEAM_ID_TO_TRICODE: dict[str, str] = {v: k for k, v in NBA_TEAM_IDS.items()}

TEAM_SLUG_TO_TRICODE: dict[str, str] = {
    "hawks": "ATL",
    "nets": "BKN",
    "celtics": "BOS",
    "hornets": "CHA",
    "bulls": "CHI",
    "cavaliers": "CLE",
    "mavericks": "DAL",
    "nuggets": "DEN",
    "pistons": "DET",
    "warriors": "GSW",
    "rockets": "HOU",
    "pacers": "IND",
    "clippers": "LAC",
    "lakers": "LAL",
    "grizzlies": "MEM",
    "heat": "MIA",
    "bucks": "MIL",
    "timberwolves": "MIN",
    "pelicans": "NOP",
    "knicks": "NYK",
    "thunder": "OKC",
    "magic": "ORL",
    "sixers": "PHI",
    "76ers": "PHI",
    "suns": "PHX",
    "blazers": "POR",
    "trail-blazers": "POR",
    "kings": "SAC",
    "spurs": "SAS",
    "raptors": "TOR",
    "jazz": "UTA",
    "wizards": "WAS",
}

GAME_CROSSWALK_COLUMNS: tuple[tuple[str, str], ...] = (
    ("nba_game_id", "VARCHAR"),
    ("espn_game_id", "VARCHAR"),
    ("game_date", "DATE"),
    ("home_team_id", "VARCHAR"),
    ("away_team_id", "VARCHAR"),
    ("home_team_abb", "VARCHAR"),
    ("away_team_abb", "VARCHAR"),
    ("espn_home_abb", "VARCHAR"),
    ("espn_away_abb", "VARCHAR"),
    ("espn_home_team_id", "VARCHAR"),
    ("espn_away_team_id", "VARCHAR"),
    ("max_period", "INTEGER"),
    ("game_length_min", "DOUBLE"),
    ("bentes_home_pts", "INTEGER"),
    ("bentes_away_pts", "INTEGER"),
    ("espn_home_pts", "INTEGER"),
    ("espn_away_pts", "INTEGER"),
    ("espn_home_player_min_sum", "DOUBLE"),
    ("espn_away_player_min_sum", "DOUBLE"),
    ("expected_team_player_min", "DOUBLE"),
    ("box_total_mismatches", "INTEGER"),
    ("unresolved_played_rows", "INTEGER"),
    ("match_status", "VARCHAR"),
    ("admitted", "BOOLEAN"),
    ("bentes_observed_utc", "VARCHAR"),
    ("espn_team_box_observed_utc", "VARCHAR"),
    ("espn_player_box_observed_utc", "VARCHAR"),
    ("movement_observed_utc", "VARCHAR"),
    ("available_at_utc", "VARCHAR"),
)

PLAYER_CROSSWALK_COLUMNS: tuple[tuple[str, str], ...] = (
    ("espn_athlete_id", "VARCHAR"),
    ("nba_player_id", "VARCHAR"),
    ("espn_display_name", "VARCHAR"),
    ("nba_display_name", "VARCHAR"),
    ("teams_observed", "VARCHAR"),
    ("multi_team_traded", "BOOLEAN"),
    ("played_games", "INTEGER"),
    ("zero_min_non_dnp_games", "INTEGER"),
    ("dnp_games", "INTEGER"),
    ("lineup_corroborated_games", "INTEGER"),
    ("roster_jersey_match", "BOOLEAN"),
    ("match_status", "VARCHAR"),
    ("match_method", "VARCHAR"),
    ("espn_player_box_observed_utc", "VARCHAR"),
    ("roster_observed_utc", "VARCHAR"),
    ("movement_observed_utc", "VARCHAR"),
)

BOX_STAT_KEYS: tuple[str, ...] = (
    "fgm",
    "fga",
    "fg3m",
    "fg3a",
    "ftm",
    "fta",
    "oreb",
    "dreb",
    "reb",
    "ast",
    "stl",
    "blk",
    "tov",
    "pf",
    "pts",
)


class CrosswalkError(RuntimeError):
    """Raised when captured inputs fail digest or structural verification."""


def normalize_espn_tricode(raw: Any) -> str:
    """Normalize an ESPN team abbreviation into a canonical 3-letter NBA tricode."""
    abb = str(raw or "").strip().upper()
    return ESPN_TO_NBA_TRICODE.get(abb, abb)


def normalize_name(raw: Any) -> str:
    """Normalize accents, punctuation, case, and whitespace for exact name comparison."""
    text = unicodedata.normalize("NFKD", str(raw or ""))
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = re.sub(r"[^a-z0-9 ]+", " ", text.lower())
    return " ".join(text.split())


def strip_name_suffix(raw: Any) -> str:
    """Drop trailing generational suffixes (Jr., Sr., II, III, IV, V) from a normalized name."""
    tokens = normalize_name(raw).split()
    while tokens and tokens[-1] in NAME_SUFFIXES:
        tokens.pop()
    return " ".join(tokens)


def parse_plus_minus(raw: Any) -> int | None:
    """Parse ESPN string or numeric plus/minus values (e.g. ``'+12'``, ``'-5'``, ``'0'``)."""
    if raw is None:
        return None
    text = str(raw).strip()
    if not text or text in {"--", "N/A"}:
        return None
    return int(round(float(text)))


def _parse_utc(raw: str | None) -> datetime | None:
    if not raw:
        return None
    dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    if dt.utcoffset() is None:
        raise CrosswalkError(f"timestamp missing timezone: {raw!r}")
    return dt.astimezone(UTC)


def _iso_utc(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    return dt.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _max_utc(*values: str | None) -> str | None:
    parsed = [dt for v in values if (dt := _parse_utc(v)) is not None]
    if not parsed:
        return None
    return _iso_utc(max(parsed))


def _earliest_observed_utc(store: Path, digest: str, fallback: str | None) -> str | None:
    """Return the earliest ``observed_utc`` recorded for ``digest`` across store manifests."""
    candidates: list[datetime] = []
    if fallback is not None:
        dt = _parse_utc(fallback)
        if dt is not None:
            candidates.append(dt)
    captures_dir = store / "captures"
    if captures_dir.exists():
        for mfile in sorted(captures_dir.glob("*/*/manifest.json")):
            try:
                data = json.loads(mfile.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            for entry in data.get("entries", []):
                if entry.get("ok") and entry.get("sha256") == digest and entry.get("observed_utc"):
                    dt = _parse_utc(str(entry["observed_utc"]))
                    if dt is not None:
                        candidates.append(dt)
    return _iso_utc(min(candidates)) if candidates else fallback


def _verified_object(store: Path, entry: Mapping[str, Any]) -> tuple[Path, str, str | None]:
    if not entry.get("ok"):
        raise CrosswalkError(f"capture entry {entry.get('key')!r} failed: {entry.get('error')}")
    digest = str(entry.get("sha256", ""))
    if not DIGEST_RE.fullmatch(digest):
        raise CrosswalkError(f"invalid SHA-256 for {entry.get('key')!r}: {digest!r}")
    rel = str(entry.get("object_relpath", ""))
    path = (store / rel).resolve()
    if not path.is_relative_to(store.resolve()) or not path.is_file():
        raise CrosswalkError(f"missing or invalid captured object: {path}")
    if sha256(path.read_bytes()).hexdigest() != digest:
        raise CrosswalkError(f"SHA-256 mismatch on captured object: {path}")
    raw_obs = str(entry.get("observed_utc")) if entry.get("observed_utc") else None
    observed_utc = _earliest_observed_utc(store, digest, raw_obs)
    return path, digest, observed_utc


def latest_pregame_manifest(store: Path, *, not_after: datetime | None = None) -> Path | None:
    """Return the latest ``captures/pregame/*/manifest.json`` not after ``not_after``."""
    base = store / "captures" / "pregame"
    if not base.exists():
        return None
    manifests = sorted(base.glob("*/manifest.json"))
    if not manifests:
        return None
    if not_after is None:
        return manifests[-1]
    eligible: list[tuple[datetime, Path]] = []
    for mfile in manifests:
        try:
            data = json.loads(mfile.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        ts_raw = data.get("captured_utc")
        ts = _parse_utc(str(ts_raw)) if ts_raw else None
        if ts is None:
            obs_times = [
                dt
                for e in data.get("entries", [])
                if e.get("ok")
                and e.get("observed_utc")
                and (dt := _parse_utc(str(e["observed_utc"]))) is not None
            ]
            ts = max(obs_times) if obs_times else None
        if ts is not None and ts <= not_after:
            eligible.append((ts, mfile))
    if not eligible:
        return None
    eligible.sort(key=lambda item: (item[0], str(item[1])))
    return eligible[-1][1]


def _pct(made: int, att: int) -> float | None:
    if att <= 0:
        return None
    return made / att


def _int0(val: Any) -> int:
    if val is None or val == "":
        return 0
    return int(round(float(val)))


def _is_effective_dnp(prow: tuple[Any, ...]) -> bool:
    """Return True if an ESPN player row is a DNP (explicit or inactive with null minutes/stats)."""
    dnp = bool(prow[27])
    if dnp:
        return True
    mins = prow[10]
    active = prow[30]
    if mins is None and active is False:
        stat_vals = prow[11:25] + (prow[26],)
        if all(v is None or _int0(v) == 0 for v in stat_vals):
            return True
    return False


def _load_movement_index(
    movement_path: Path | None,
) -> tuple[dict[str, set[tuple[int, str, str]]], dict[str, set[tuple[int, str, str]]]]:
    """Index ``NBA_Player_Movement.json`` by normalized player slug and suffix-stripped slug."""
    by_exact: dict[str, set[tuple[int, str, str]]] = defaultdict(set)
    by_nosuf: dict[str, set[tuple[int, str, str]]] = defaultdict(set)
    if movement_path is None:
        return by_exact, by_nosuf
    payload = json.loads(movement_path.read_text(encoding="utf-8"))
    rows = payload.get("NBA_Player_Movement", {}).get("rows", [])
    for row in rows:
        pid_raw = row.get("PLAYER_ID")
        slug = str(row.get("PLAYER_SLUG") or "").strip()
        if not pid_raw or not slug:
            continue
        try:
            pid = int(round(float(pid_raw)))
        except (TypeError, ValueError):
            continue
        if pid <= 0:
            continue
        team_slug = str(row.get("TEAM_SLUG") or "").strip().lower()
        tricode = TEAM_SLUG_TO_TRICODE.get(team_slug, "")
        display = slug.replace("-", " ").title()
        item = (pid, tricode, display)
        by_exact[normalize_name(slug.replace("-", " "))].add(item)
        by_nosuf[strip_name_suffix(slug.replace("-", " "))].add(item)
    return by_exact, by_nosuf


def _audit_scoreboard_missed_games(
    scoreboard_path: Path | None,
    matched_espn_ids: set[str],
) -> dict[str, Any]:
    if scoreboard_path is None:
        return {"scoreboard_available": False, "scoreboard_day": None, "missed_games": []}
    sb = json.loads(scoreboard_path.read_text(encoding="utf-8"))
    sb_day = (sb.get("day") or {}).get("date")
    missed: list[dict[str, Any]] = []
    for ev in sb.get("events", []):
        eid = str(ev.get("id") or "")
        if not eid or eid in matched_espn_ids:
            continue
        status_type = (ev.get("status") or {}).get("type") or {}
        missed.append(
            {
                "espn_game_id": eid,
                "short_name": ev.get("shortName"),
                "date_utc": ev.get("date"),
                "status": status_type.get("name"),
                "completed": bool(status_type.get("completed", False)),
            }
        )
    return {
        "scoreboard_available": True,
        "scoreboard_day": sb_day,
        "scoreboard_total_events": len(sb.get("events", [])),
        "missed_from_box_capture": len(missed),
        "missed_completed": sum(1 for item in missed if item["completed"]),
        "missed_games": missed,
    }


def _sequential_game_id_gaps(nba_game_ids: Sequence[str]) -> list[str]:
    """Report missing sequential 002YYNNNNN IDs up to the max observed regular-season game ID."""
    reg_nums: list[tuple[str, int]] = []
    for gid in nba_game_ids:
        if len(gid) == 10 and gid.startswith("002") and gid.isdigit():
            reg_nums.append((gid[:5], int(gid[5:])))
    if not reg_nums:
        return []
    prefixes = {p for p, _ in reg_nums}
    if len(prefixes) != 1:
        return []
    prefix = next(iter(prefixes))
    present = {n for _, n in reg_nums}
    max_num = max(present)
    return [f"{prefix}{n:05d}" for n in range(1, max_num + 1) if n not in present]


def _parquet_columns(conn: duckdb.DuckDBPyConnection, path: Path) -> set[str]:
    return {
        str(r[0])
        for r in conn.execute("DESCRIBE SELECT * FROM read_parquet(?)", [str(path)]).fetchall()
    }


def build_espn_box_crosswalk(
    store: Path,
    output_dir: Path,
    *,
    manifest_path: Path | None = None,
    pregame_manifest_path: Path | None = None,
    minutes_rounding_tol: float = MAX_TEAM_MINUTES_ROUNDING_TOL,
) -> dict[str, Any]:
    """Build ESPN-to-NBA game/player crosswalks and canonical box logs from captured Parquets."""
    mpath = manifest_path or latest_postgame_github_manifest(store)
    capture_manifest = json.loads(mpath.read_text(encoding="utf-8"))
    by_key = {str(e["key"]): e for e in capture_manifest.get("entries", [])}

    required_keys = (
        "bentes_pbp_regular",
        "bentes_lineup_stats_regular",
        "sdv_nba_rosters",
        "sdv_espn_player_box",
        "sdv_espn_team_box",
    )
    for req in required_keys:
        if req not in by_key:
            raise CrosswalkError(f"capture manifest missing required key {req!r}")

    pbp_path, pbp_sha, pbp_obs = _verified_object(store, by_key["bentes_pbp_regular"])
    lineup_path, lineup_sha, lineup_obs = _verified_object(
        store, by_key["bentes_lineup_stats_regular"]
    )
    roster_path, roster_sha, roster_obs = _verified_object(store, by_key["sdv_nba_rosters"])
    pbox_path, pbox_sha, pbox_obs = _verified_object(store, by_key["sdv_espn_player_box"])
    tbox_path, tbox_sha, tbox_obs = _verified_object(store, by_key["sdv_espn_team_box"])

    postgame_bound = _parse_utc(
        str(capture_manifest.get("captured_utc"))
        if capture_manifest.get("captured_utc")
        else _max_utc(pbp_obs, lineup_obs, roster_obs, pbox_obs, tbox_obs)
    )

    movement_path: Path | None = None
    movement_sha: str | None = None
    movement_obs: str | None = None
    scoreboard_path: Path | None = None
    scoreboard_sha: str | None = None
    scoreboard_obs: str | None = None

    pm_path = (
        pregame_manifest_path
        if pregame_manifest_path is not None
        else latest_pregame_manifest(store, not_after=postgame_bound)
    )
    if pm_path is not None and pm_path.exists():
        pm = json.loads(pm_path.read_text(encoding="utf-8"))
        pm_by_key = {str(e["key"]): e for e in pm.get("entries", []) if e.get("ok")}
        if "nba_player_movement" in pm_by_key:
            movement_path, movement_sha, movement_obs = _verified_object(
                store, pm_by_key["nba_player_movement"]
            )
        if "espn_scoreboard" in pm_by_key:
            scoreboard_path, scoreboard_sha, scoreboard_obs = _verified_object(
                store, pm_by_key["espn_scoreboard"]
            )

    season_end_year = int(capture_manifest.get("season_end_year", 2027))
    season_start_year = season_end_year - 1

    with duckdb.connect() as conn:
        tbox_cols = _parquet_columns(conn, tbox_path)
        pbox_cols = _parquet_columns(conn, pbox_path)
        total_tov_expr = (
            "COALESCE(total_turnovers, turnovers)"
            if "total_turnovers" in tbox_cols
            else "turnovers"
        )
        active_expr = "active" if "active" in pbox_cols else "NULL::BOOLEAN"

        bentes_games_raw = conn.execute(
            """
            SELECT game_id, min(game_date), any_value(team_home), any_value(team_away),
                   CAST(max(period) AS INTEGER),
                   CAST(round(max(hs)) AS INTEGER),
                   CAST(round(max(vs)) AS INTEGER)
            FROM read_parquet(?)
            GROUP BY game_id
            ORDER BY game_id
            """,
            [str(pbp_path)],
        ).fetchall()

        lineup_rows_raw = conn.execute(
            "SELECT game_id, team, lineup_team, secs_played FROM read_parquet(?)",
            [str(lineup_path)],
        ).fetchall()

        roster_rows_raw = conn.execute(
            "SELECT player_id, team_id, player, num, position FROM read_parquet(?)",
            [str(roster_path)],
        ).fetchall()

        espn_tbox_raw = conn.execute(
            f"""
            SELECT game_id, game_date, team_id, team_abbreviation, team_home_away,
                   team_score, team_winner,
                   opponent_team_id, opponent_team_abbreviation, opponent_team_score,
                   field_goals_made, field_goals_attempted,
                   three_point_field_goals_made, three_point_field_goals_attempted,
                   free_throws_made, free_throws_attempted,
                   offensive_rebounds, defensive_rebounds, total_rebounds,
                   assists, steals, blocks, turnovers, fouls, {total_tov_expr}
            FROM read_parquet(?)
            ORDER BY game_date, game_id, team_home_away
            """,
            [str(tbox_path)],
        ).fetchall()

        espn_pbox_raw = conn.execute(
            f"""
            SELECT game_id, game_date, athlete_id, athlete_display_name,
                   team_id, team_abbreviation, home_away, team_winner, team_score,
                   opponent_team_abbreviation,
                   minutes, field_goals_made, field_goals_attempted,
                   three_point_field_goals_made, three_point_field_goals_attempted,
                   free_throws_made, free_throws_attempted,
                   offensive_rebounds, defensive_rebounds, rebounds,
                   assists, steals, blocks, turnovers, fouls,
                   plus_minus, points, COALESCE(did_not_play, false),
                   athlete_jersey, athlete_position_abbreviation, {active_expr}
            FROM read_parquet(?)
            ORDER BY game_date, game_id, team_abbreviation, athlete_id
            """,
            [str(pbox_path)],
        ).fetchall()

    # 1. Index Bentes lineups and player-seconds per (nba_game_id, team_abb, nba_player_id)
    bentes_game_players: dict[tuple[str, str], dict[int, str]] = defaultdict(dict)
    bentes_player_secs: dict[tuple[str, str, int], float] = defaultdict(float)
    bentes_all_names: dict[int, set[str]] = defaultdict(set)
    for gid, team_abb, lineup_str, secs in lineup_rows_raw:
        if not lineup_str:
            continue
        t_abb = str(team_abb).strip().upper()
        for token in str(lineup_str).split(","):
            m = LINEUP_TOKEN_RE.match(token)
            if not m:
                continue
            pid = int(m.group(1))
            pname = m.group(2).strip()
            bentes_game_players[(str(gid), t_abb)][pid] = pname
            bentes_player_secs[(str(gid), t_abb, pid)] += float(secs or 0.0)
            bentes_all_names[pid].add(pname)

    # 2. Index sdv_nba_rosters and NBA_Player_Movement
    roster_by_pid: dict[int, dict[str, str]] = {}
    roster_by_team_name: dict[tuple[str, str], set[int]] = defaultdict(set)
    roster_by_team_nosuf: dict[tuple[str, str], set[int]] = defaultdict(set)
    roster_by_name: dict[str, set[int]] = defaultdict(set)
    roster_by_nosuf: dict[str, set[int]] = defaultdict(set)
    for pid_raw, tid_raw, pname, num, pos in roster_rows_raw:
        pid = int(pid_raw)
        tid = str(tid_raw)
        tricode = NBA_TEAM_ID_TO_TRICODE.get(tid, "")
        pname_str = str(pname or "").strip()
        roster_by_pid[pid] = {
            "team_id": tid,
            "tricode": tricode,
            "name": pname_str,
            "jersey": str(num).strip() if num is not None else "",
            "position": str(pos).strip() if pos is not None else "",
        }
        nn = normalize_name(pname_str)
        ns = strip_name_suffix(pname_str)
        if tricode:
            roster_by_team_name[(tricode, nn)].add(pid)
            roster_by_team_nosuf[(tricode, ns)].add(pid)
        roster_by_name[nn].add(pid)
        roster_by_nosuf[ns].add(pid)

    mv_exact, mv_nosuf = _load_movement_index(movement_path)

    # 3. Group ESPN team-box and player-box by espn_game_id, checking internal consistency
    espn_tbox_raw_by_gid: dict[str, list[tuple[Any, ...]]] = defaultdict(list)
    for row in espn_tbox_raw:
        espn_tbox_raw_by_gid[str(row[0])].append(row)

    espn_tbox_by_gid: dict[str, dict[str, tuple[Any, ...]]] = {}
    malformed_espn_games: dict[str, tuple[date | None, str | None, str | None]] = {}
    for egid, rows in sorted(espn_tbox_raw_by_gid.items()):
        if len(rows) != 2:
            malformed_espn_games[egid] = (rows[0][1] if rows else None, None, None)
            continue
        sides: dict[str, tuple[Any, ...]] = {}
        for row in rows:
            side = str(row[4]).strip().lower()
            if side in {"home", "away"} and side not in sides:
                sides[side] = row
        if "home" not in sides or "away" not in sides:
            malformed_espn_games[egid] = (rows[0][1], None, None)
            continue
        h_row = sides["home"]
        a_row = sides["away"]
        h_abb = normalize_espn_tricode(h_row[3])
        a_abb = normalize_espn_tricode(a_row[3])
        h_opp_abb = normalize_espn_tricode(h_row[8])
        a_opp_abb = normalize_espn_tricode(a_row[8])
        consistent = (
            h_row[1] == a_row[1]
            and h_opp_abb == a_abb
            and a_opp_abb == h_abb
            and _int0(h_row[9]) == _int0(a_row[5])
            and _int0(a_row[9]) == _int0(h_row[5])
        )
        if not consistent:
            malformed_espn_games[egid] = (h_row[1], h_abb, a_abb)
            continue
        espn_tbox_by_gid[egid] = sides

    espn_pbox_by_gid: dict[str, list[tuple[Any, ...]]] = defaultdict(list)
    for row in espn_pbox_raw:
        espn_pbox_by_gid[str(row[0])].append(row)

    # 4. Crosswalk games on (game_date, home_tricode, away_tricode)
    bentes_by_key: dict[tuple[date, str, str], list[tuple[Any, ...]]] = defaultdict(list)
    for row in bentes_games_raw:
        key = (row[1], str(row[2]).strip().upper(), str(row[3]).strip().upper())
        bentes_by_key[key].append(row)

    espn_by_key: dict[tuple[date, str, str], list[str]] = defaultdict(list)
    for egid, sides in espn_tbox_by_gid.items():
        h_row = sides["home"]
        a_row = sides["away"]
        h_abb = normalize_espn_tricode(h_row[3])
        a_abb = normalize_espn_tricode(a_row[3])
        espn_by_key[(h_row[1], h_abb, a_abb)].append(egid)

    all_keys = sorted(set(bentes_by_key) | set(espn_by_key))
    game_matches: list[dict[str, Any]] = []
    matched_pairs: dict[str, str] = {}  # espn_game_id -> nba_game_id
    available_at_utc = _max_utc(pbp_obs, lineup_obs, tbox_obs, pbox_obs, roster_obs, movement_obs)

    for key in all_keys:
        gdate, h_abb, a_abb = key
        b_list = bentes_by_key.get(key, [])
        e_list = espn_by_key.get(key, [])
        if len(b_list) == 1 and len(e_list) == 1:
            b = b_list[0]
            egid = e_list[0]
            h_row = espn_tbox_by_gid[egid]["home"]
            a_row = espn_tbox_by_gid[egid]["away"]
            nba_gid = str(b[0])
            matched_pairs[egid] = nba_gid
            game_matches.append(
                {
                    "nba_game_id": nba_gid,
                    "espn_game_id": egid,
                    "game_date": gdate,
                    "home_team_abb": h_abb,
                    "away_team_abb": a_abb,
                    "espn_home_abb": str(h_row[3]),
                    "espn_away_abb": str(a_row[3]),
                    "espn_home_team_id": str(h_row[2]),
                    "espn_away_team_id": str(a_row[2]),
                    "max_period": int(b[4]),
                    "bentes_home_pts": int(b[5]),
                    "bentes_away_pts": int(b[6]),
                    "espn_home_pts": int(h_row[5]),
                    "espn_away_pts": int(a_row[5]),
                    "base_status": "matched",
                }
            )
        elif len(b_list) > 1 or len(e_list) > 1:
            for b in b_list:
                game_matches.append(
                    {
                        "nba_game_id": str(b[0]),
                        "espn_game_id": ",".join(e_list) if e_list else None,
                        "game_date": gdate,
                        "home_team_abb": h_abb,
                        "away_team_abb": a_abb,
                        "espn_home_abb": None,
                        "espn_away_abb": None,
                        "espn_home_team_id": None,
                        "espn_away_team_id": None,
                        "max_period": int(b[4]),
                        "bentes_home_pts": int(b[5]),
                        "bentes_away_pts": int(b[6]),
                        "espn_home_pts": None,
                        "espn_away_pts": None,
                        "base_status": "ambiguous",
                    }
                )
        elif len(b_list) == 1 and not e_list:
            b = b_list[0]
            game_matches.append(
                {
                    "nba_game_id": str(b[0]),
                    "espn_game_id": None,
                    "game_date": gdate,
                    "home_team_abb": h_abb,
                    "away_team_abb": a_abb,
                    "espn_home_abb": None,
                    "espn_away_abb": None,
                    "espn_home_team_id": None,
                    "espn_away_team_id": None,
                    "max_period": int(b[4]),
                    "bentes_home_pts": int(b[5]),
                    "bentes_away_pts": int(b[6]),
                    "espn_home_pts": None,
                    "espn_away_pts": None,
                    "base_status": "missing_espn",
                }
            )
        else:
            egid = e_list[0]
            h_row = espn_tbox_by_gid[egid]["home"]
            a_row = espn_tbox_by_gid[egid]["away"]
            game_matches.append(
                {
                    "nba_game_id": None,
                    "espn_game_id": egid,
                    "game_date": gdate,
                    "home_team_abb": h_abb,
                    "away_team_abb": a_abb,
                    "espn_home_abb": str(h_row[3]),
                    "espn_away_abb": str(a_row[3]),
                    "espn_home_team_id": str(h_row[2]),
                    "espn_away_team_id": str(a_row[2]),
                    "max_period": None,
                    "bentes_home_pts": None,
                    "bentes_away_pts": None,
                    "espn_home_pts": int(h_row[5]),
                    "espn_away_pts": int(a_row[5]),
                    "base_status": "missing_bentes",
                }
            )

    for egid, (mgdate, mh_abb, ma_abb) in sorted(malformed_espn_games.items()):
        game_matches.append(
            {
                "nba_game_id": None,
                "espn_game_id": egid,
                "game_date": mgdate,
                "home_team_abb": mh_abb,
                "away_team_abb": ma_abb,
                "espn_home_abb": None,
                "espn_away_abb": None,
                "espn_home_team_id": None,
                "espn_away_team_id": None,
                "max_period": None,
                "bentes_home_pts": None,
                "bentes_away_pts": None,
                "espn_home_pts": None,
                "espn_away_pts": None,
                "base_status": "malformed_espn",
            }
        )

    # 5. Resolve ESPN athlete_id -> NBA player_id across all player-box rows
    athlete_obs: dict[str, dict[str, Any]] = {}
    for row in espn_pbox_raw:
        egid = str(row[0])
        aid = str(row[2])
        aname = str(row[3] or "").strip()
        tabb = normalize_espn_tricode(row[5])
        mins = row[10]
        dnp = _is_effective_dnp(row)
        jersey = str(row[28]).strip() if row[28] is not None else ""

        rec = athlete_obs.setdefault(
            aid,
            {
                "names": set(),
                "teams": set(),
                "jerseys": set(),
                "played_games": 0,
                "zero_min_non_dnp_games": 0,
                "dnp_games": 0,
                "lineup_candidates": Counter(),
                "lineup_ambiguous_games": 0,
                "lineup_unmatched_played_games": 0,
            },
        )
        rec["names"].add(aname)
        rec["teams"].add(tabb)
        if jersey:
            rec["jerseys"].add(jersey)

        if dnp:
            rec["dnp_games"] += 1
        else:
            if mins is not None and float(mins) > 0.0:
                rec["played_games"] += 1
            else:
                rec["zero_min_non_dnp_games"] += 1
            matched_nba_gid = matched_pairs.get(egid)
            if matched_nba_gid is not None:
                game_pool = bentes_game_players.get((matched_nba_gid, tabb), {})
                nn = normalize_name(aname)
                ns = strip_name_suffix(aname)
                exact_hits = [pid for pid, nm in game_pool.items() if normalize_name(nm) == nn]
                hits = exact_hits or [
                    pid for pid, nm in game_pool.items() if strip_name_suffix(nm) == ns
                ]
                if len(hits) == 1:
                    rec["lineup_candidates"][hits[0]] += 1
                elif len(hits) > 1:
                    rec["lineup_ambiguous_games"] += 1
                else:
                    rec["lineup_unmatched_played_games"] += 1

    prelim_resolution: dict[str, tuple[int | None, str, str, str]] = {}
    for aid in sorted(athlete_obs, key=lambda x: int(x) if x.isdigit() else x):
        rec = athlete_obs[aid]
        norm_names = {normalize_name(nm) for nm in rec["names"]}
        espn_name = sorted(rec["names"])[0]
        nn = normalize_name(espn_name)
        ns = strip_name_suffix(espn_name)
        teams_sorted = sorted(rec["teams"])
        lineup_cands: Counter[int] = rec["lineup_candidates"]

        nba_pid: int | None = None
        status = "unresolved"
        method = "none"

        if len(norm_names) > 1 and len(lineup_cands) != 1:
            status = "conflicting"
            method = "espn_name_conflict"
        elif (
            len(lineup_cands) == 1
            and rec["lineup_ambiguous_games"] == 0
            and rec["lineup_unmatched_played_games"] == 0
        ):
            nba_pid = next(iter(lineup_cands))
            status = "exact"
            method = "game_lineup"
        elif len(lineup_cands) > 1 or (
            len(lineup_cands) == 1 and rec["lineup_unmatched_played_games"] > 0
        ):
            status = "conflicting"
            method = "game_lineup_conflict"
        elif rec["lineup_ambiguous_games"] > 0:
            status = "ambiguous"
            method = "game_lineup_ambiguous"
        else:
            # Tier 2: sdv_nba_rosters by (team, name) / (team, nosuf), with jersey disambiguation
            team_hits: set[int] = set()
            for t in teams_sorted:
                team_hits |= roster_by_team_name.get((t, nn), set())
            if not team_hits:
                for t in teams_sorted:
                    team_hits |= roster_by_team_nosuf.get((t, ns), set())

            if len(team_hits) == 1:
                nba_pid = next(iter(team_hits))
                status = "exact"
                method = "roster_team_name"
            elif len(team_hits) > 1:
                j_hits = {
                    pid
                    for pid in team_hits
                    if roster_by_pid[pid]["jersey"]
                    and roster_by_pid[pid]["jersey"] in rec["jerseys"]
                }
                if len(j_hits) == 1:
                    nba_pid = next(iter(j_hits))
                    status = "exact"
                    method = "roster_team_name_jersey"
                else:
                    status = "ambiguous"
                    method = "roster_team_ambiguous"
            else:
                # Tier 3 (team-corroborated): NBA_Player_Movement.json with matching team
                mv_items = mv_exact.get(nn, set()) or mv_nosuf.get(ns, set())
                team_mv_pids = {pid for pid, tr, _ in mv_items if tr in rec["teams"]}
                if len(team_mv_pids) == 1:
                    nba_pid = next(iter(team_mv_pids))
                    status = "exact"
                    method = "movement_team_name"
                elif len(team_mv_pids) > 1:
                    status = "ambiguous"
                    method = "movement_team_ambiguous"
                else:
                    # Tier 4 (global unique fallback): sdv_nba_rosters, then movement
                    global_hits = roster_by_name.get(nn, set()) or roster_by_nosuf.get(ns, set())
                    if len(global_hits) == 1:
                        nba_pid = next(iter(global_hits))
                        status = "exact"
                        method = "roster_global_name"
                    elif len(global_hits) > 1:
                        status = "ambiguous"
                        method = "roster_global_ambiguous"
                    else:
                        all_mv_pids = {pid for pid, _, _ in mv_items}
                        if len(all_mv_pids) == 1:
                            nba_pid = next(iter(all_mv_pids))
                            status = "exact"
                            method = "movement_global_name"
                        elif len(all_mv_pids) > 1:
                            status = "ambiguous"
                            method = "movement_global_ambiguous"

        prelim_resolution[aid] = (nba_pid, status, method, espn_name)

    # Enforce global 1-to-1 uniqueness: two ESPN athlete_ids cannot share one NBA player_id
    pid_to_aids: dict[int, list[str]] = defaultdict(list)
    for aid, (nba_pid, _, _, _) in prelim_resolution.items():
        if nba_pid is not None:
            pid_to_aids[nba_pid].append(aid)
    colliding_pids = {pid for pid, aids in pid_to_aids.items() if len(aids) > 1}

    athlete_to_nba: dict[str, int | None] = {}
    player_crosswalk_rows: list[dict[str, Any]] = []
    player_status_counts: Counter[str] = Counter()

    for aid in sorted(athlete_obs, key=lambda x: int(x) if x.isdigit() else x):
        rec = athlete_obs[aid]
        nba_pid, status, method, espn_name = prelim_resolution[aid]
        if nba_pid is not None and nba_pid in colliding_pids:
            nba_pid = None
            status = "conflicting"
            method = "global_pid_collision"

        athlete_to_nba[aid] = nba_pid
        player_status_counts[status] += 1

        nn = normalize_name(espn_name)
        ns = strip_name_suffix(espn_name)
        nba_display: str | None = None
        jersey_match = False
        if nba_pid is not None:
            if nba_pid in roster_by_pid:
                nba_display = roster_by_pid[nba_pid]["name"]
                rj = roster_by_pid[nba_pid]["jersey"]
                jersey_match = bool(rj and rj in rec["jerseys"])
            elif nba_pid in bentes_all_names:
                nba_display = sorted(bentes_all_names[nba_pid])[0]
            else:
                mv_items = mv_exact.get(nn, set()) or mv_nosuf.get(ns, set())
                for pid, _, disp in sorted(mv_items):
                    if pid == nba_pid:
                        nba_display = disp
                        break

        player_crosswalk_rows.append(
            {
                "espn_athlete_id": aid,
                "nba_player_id": str(nba_pid) if nba_pid is not None else None,
                "espn_display_name": espn_name,
                "nba_display_name": nba_display,
                "teams_observed": ",".join(sorted(rec["teams"])),
                "multi_team_traded": len(rec["teams"]) > 1,
                "played_games": rec["played_games"],
                "zero_min_non_dnp_games": rec["zero_min_non_dnp_games"],
                "dnp_games": rec["dnp_games"],
                "lineup_corroborated_games": (
                    int(rec["lineup_candidates"].get(nba_pid, 0)) if nba_pid is not None else 0
                ),
                "roster_jersey_match": jersey_match,
                "match_status": status,
                "match_method": method,
                "espn_player_box_observed_utc": pbox_obs,
                "roster_observed_utc": roster_obs,
                "movement_observed_utc": movement_obs,
            }
        )

    # 6. Validate every matched game (scores, minutes, box totals, player identities) and emit logs
    player_log_rows: list[dict[str, Any]] = []
    team_log_rows: list[dict[str, Any]] = []
    game_crosswalk_rows: list[dict[str, Any]] = []
    game_status_counts: Counter[str] = Counter()
    box_mismatch_by_stat: Counter[str] = Counter()
    minute_diffs_vs_bentes: list[float] = []
    ot_games_count = 0
    ot_breakdown: Counter[int] = Counter()

    for gm in game_matches:
        gm_nba_gid: str | None = gm["nba_game_id"]
        gm_espn_gid: str | None = gm["espn_game_id"]
        h_abb_opt: str | None = gm["home_team_abb"]
        a_abb_opt: str | None = gm["away_team_abb"]
        h_tid: str | None = NBA_TEAM_IDS.get(h_abb_opt) if h_abb_opt is not None else None
        a_tid: str | None = NBA_TEAM_IDS.get(a_abb_opt) if a_abb_opt is not None else None

        if gm["base_status"] != "matched" or gm_nba_gid is None or gm_espn_gid is None:
            status = str(gm["base_status"])
            game_status_counts[status] += 1
            game_crosswalk_rows.append(
                {
                    "nba_game_id": gm_nba_gid,
                    "espn_game_id": gm_espn_gid,
                    "game_date": gm["game_date"],
                    "home_team_id": h_tid,
                    "away_team_id": a_tid,
                    "home_team_abb": h_abb_opt,
                    "away_team_abb": a_abb_opt,
                    "espn_home_abb": gm["espn_home_abb"],
                    "espn_away_abb": gm["espn_away_abb"],
                    "espn_home_team_id": gm["espn_home_team_id"],
                    "espn_away_team_id": gm["espn_away_team_id"],
                    "max_period": gm["max_period"],
                    "game_length_min": (
                        48.0 + 5.0 * max(0, int(gm["max_period"]) - 4)
                        if gm["max_period"] is not None
                        else None
                    ),
                    "bentes_home_pts": gm["bentes_home_pts"],
                    "bentes_away_pts": gm["bentes_away_pts"],
                    "espn_home_pts": gm["espn_home_pts"],
                    "espn_away_pts": gm["espn_away_pts"],
                    "espn_home_player_min_sum": None,
                    "espn_away_player_min_sum": None,
                    "expected_team_player_min": None,
                    "box_total_mismatches": None,
                    "unresolved_played_rows": None,
                    "match_status": status,
                    "admitted": False,
                    "bentes_observed_utc": pbp_obs,
                    "espn_team_box_observed_utc": tbox_obs,
                    "espn_player_box_observed_utc": pbox_obs,
                    "movement_observed_utc": movement_obs,
                    "available_at_utc": available_at_utc,
                }
            )
            continue

        max_period = int(gm["max_period"])
        game_len_min = 48.0 + 5.0 * max(0, max_period - 4)
        expected_team_min = 5.0 * game_len_min
        if max_period > 4:
            ot_games_count += 1
            ot_breakdown[max_period - 4] += 1

        p_rows_game = espn_pbox_by_gid.get(gm_espn_gid, [])
        t_sides = espn_tbox_by_gid[gm_espn_gid]

        # Check player identities, row consistency, minutes, and box totals per team
        unresolved_played = 0
        seen_pids_in_game: set[int] = set()
        duplicate_pid_in_game = False
        invalid_player_min = False
        player_row_inconsistent = False
        side_min_sum = {"home": 0.0, "away": 0.0}
        side_stat_sums: dict[str, Counter[str]] = {"home": Counter(), "away": Counter()}
        candidate_player_rows: list[dict[str, Any]] = []

        for prow in p_rows_game:
            if _is_effective_dnp(prow):
                continue
            aid = str(prow[2])
            side = str(prow[6]).strip().lower()
            tabb = normalize_espn_tricode(prow[5])
            opp_abb = normalize_espn_tricode(prow[9])
            p_tid: str | None = NBA_TEAM_IDS.get(tabb)
            p_opp_tid: str | None = NBA_TEAM_IDS.get(opp_abb)

            expected_pair = (h_tid, a_tid) if side == "home" else (a_tid, h_tid)
            if (
                prow[1] != gm["game_date"]
                or side not in {"home", "away"}
                or (p_tid, p_opp_tid) != expected_pair
            ):
                player_row_inconsistent = True
                continue

            nba_pid = athlete_to_nba.get(aid)
            if nba_pid is None or p_tid is None or p_opp_tid is None:
                unresolved_played += 1
                continue
            if nba_pid in seen_pids_in_game:
                duplicate_pid_in_game = True
            seen_pids_in_game.add(nba_pid)

            mins = float(prow[10]) if prow[10] is not None else 0.0
            if not math.isfinite(mins) or mins < 0.0 or mins > game_len_min + 1.0:
                invalid_player_min = True
            side_min_sum[side] += mins

            fgm = _int0(prow[11])
            fga = _int0(prow[12])
            fg3m = _int0(prow[13])
            fg3a = _int0(prow[14])
            ftm = _int0(prow[15])
            fta = _int0(prow[16])
            oreb = _int0(prow[17])
            dreb = _int0(prow[18])
            reb = _int0(prow[19])
            ast = _int0(prow[20])
            stl = _int0(prow[21])
            blk = _int0(prow[22])
            tov = _int0(prow[23])
            pf = _int0(prow[24])
            pts = _int0(prow[26])

            for k, v in (
                ("fgm", fgm),
                ("fga", fga),
                ("fg3m", fg3m),
                ("fg3a", fg3a),
                ("ftm", ftm),
                ("fta", fta),
                ("oreb", oreb),
                ("dreb", dreb),
                ("reb", reb),
                ("ast", ast),
                ("stl", stl),
                ("blk", blk),
                ("tov", tov),
                ("pf", pf),
                ("pts", pts),
            ):
                side_stat_sums[side][k] += v

            b_secs = bentes_player_secs.get((gm_nba_gid, tabb, nba_pid))
            if b_secs is not None:
                minute_diffs_vs_bentes.append(abs(mins - b_secs / 60.0))

            candidate_player_rows.append(
                {
                    "season": season_end_year,
                    "game_id": gm_nba_gid,
                    "player_id": str(nba_pid),
                    "team_id": p_tid,
                    "opp_team_id": p_opp_tid,
                    "game_date": gm["game_date"],
                    "home": side == "home",
                    "win": bool(prow[7]),
                    "min": mins,
                    "fgm": fgm,
                    "fga": fga,
                    "fg_pct": _pct(fgm, fga),
                    "fg3m": fg3m,
                    "fg3a": fg3a,
                    "fg3_pct": _pct(fg3m, fg3a),
                    "ftm": ftm,
                    "fta": fta,
                    "ft_pct": _pct(ftm, fta),
                    "oreb": oreb,
                    "dreb": dreb,
                    "reb": reb,
                    "ast": ast,
                    "tov": tov,
                    "stl": stl,
                    "blk": blk,
                    "blka": None,
                    "pf": pf,
                    "pfd": None,
                    "pts": pts,
                    "plus_minus": parse_plus_minus(prow[25]),
                }
            )

        # Compare player sums vs ESPN team box totals; emit total_turnovers into team_game_logs.tov
        game_box_mismatches = 0
        candidate_team_rows: list[dict[str, Any]] = []
        for side, is_home, tid_side, opp_tid_side in (
            ("home", True, h_tid, a_tid),
            ("away", False, a_tid, h_tid),
        ):
            trow = t_sides[side]
            t_stats = {
                "fgm": _int0(trow[10]),
                "fga": _int0(trow[11]),
                "fg3m": _int0(trow[12]),
                "fg3a": _int0(trow[13]),
                "ftm": _int0(trow[14]),
                "fta": _int0(trow[15]),
                "oreb": _int0(trow[16]),
                "dreb": _int0(trow[17]),
                "reb": _int0(trow[18]),
                "ast": _int0(trow[19]),
                "stl": _int0(trow[20]),
                "blk": _int0(trow[21]),
                "tov": _int0(trow[22]),
                "pf": _int0(trow[23]),
                "pts": _int0(trow[5]),
            }
            total_tov = _int0(trow[24])
            for stat_k in BOX_STAT_KEYS:
                if side_stat_sums[side][stat_k] != t_stats[stat_k]:
                    game_box_mismatches += 1
                    box_mismatch_by_stat[stat_k] += 1

            opp_pts = _int0(trow[9])
            candidate_team_rows.append(
                {
                    "season": season_end_year,
                    "game_id": gm_nba_gid,
                    "team_id": tid_side,
                    "opp_team_id": opp_tid_side,
                    "game_date": gm["game_date"],
                    "home": is_home,
                    "win": bool(trow[6]),
                    "min": game_len_min,
                    "fgm": t_stats["fgm"],
                    "fga": t_stats["fga"],
                    "fg_pct": _pct(t_stats["fgm"], t_stats["fga"]),
                    "fg3m": t_stats["fg3m"],
                    "fg3a": t_stats["fg3a"],
                    "fg3_pct": _pct(t_stats["fg3m"], t_stats["fg3a"]),
                    "ftm": t_stats["ftm"],
                    "fta": t_stats["fta"],
                    "ft_pct": _pct(t_stats["ftm"], t_stats["fta"]),
                    "oreb": t_stats["oreb"],
                    "dreb": t_stats["dreb"],
                    "reb": t_stats["reb"],
                    "ast": t_stats["ast"],
                    "tov": total_tov,
                    "stl": t_stats["stl"],
                    "blk": t_stats["blk"],
                    "blka": None,
                    "pf": t_stats["pf"],
                    "pfd": None,
                    "pts": t_stats["pts"],
                    "plus_minus": t_stats["pts"] - opp_pts,
                }
            )

        score_ok = (gm["bentes_home_pts"] == gm["espn_home_pts"]) and (
            gm["bentes_away_pts"] == gm["espn_away_pts"]
        )
        minutes_ok = (
            not invalid_player_min
            and abs(side_min_sum["home"] - expected_team_min) <= minutes_rounding_tol
            and abs(side_min_sum["away"] - expected_team_min) <= minutes_rounding_tol
        )
        teams_ok = h_tid is not None and a_tid is not None and h_tid != a_tid

        if not teams_ok:
            status = "team_identity_conflict"
        elif player_row_inconsistent:
            status = "player_row_conflict"
        elif not score_ok:
            status = "score_conflict"
        elif unresolved_played > 0 or duplicate_pid_in_game:
            status = "player_identity_conflict"
        elif not minutes_ok:
            status = "minutes_conflict"
        elif game_box_mismatches > 0:
            status = "box_total_conflict"
        else:
            status = "exact"

        admitted = status == "exact"
        game_status_counts[status] += 1
        if admitted:
            player_log_rows.extend(candidate_player_rows)
            team_log_rows.extend(candidate_team_rows)

        game_crosswalk_rows.append(
            {
                "nba_game_id": gm_nba_gid,
                "espn_game_id": gm_espn_gid,
                "game_date": gm["game_date"],
                "home_team_id": h_tid,
                "away_team_id": a_tid,
                "home_team_abb": h_abb_opt,
                "away_team_abb": a_abb_opt,
                "espn_home_abb": gm["espn_home_abb"],
                "espn_away_abb": gm["espn_away_abb"],
                "espn_home_team_id": gm["espn_home_team_id"],
                "espn_away_team_id": gm["espn_away_team_id"],
                "max_period": max_period,
                "game_length_min": game_len_min,
                "bentes_home_pts": gm["bentes_home_pts"],
                "bentes_away_pts": gm["bentes_away_pts"],
                "espn_home_pts": gm["espn_home_pts"],
                "espn_away_pts": gm["espn_away_pts"],
                "espn_home_player_min_sum": side_min_sum["home"],
                "espn_away_player_min_sum": side_min_sum["away"],
                "expected_team_player_min": expected_team_min,
                "box_total_mismatches": game_box_mismatches,
                "unresolved_played_rows": unresolved_played,
                "match_status": status,
                "admitted": admitted,
                "bentes_observed_utc": pbp_obs,
                "espn_team_box_observed_utc": tbox_obs,
                "espn_player_box_observed_utc": pbox_obs,
                "movement_observed_utc": movement_obs,
                "available_at_utc": available_at_utc,
            }
        )

    # 7. Write outputs atomically
    output_dir.mkdir(parents=True, exist_ok=True)
    player_log_sha = _write_parquet_atomic(
        output_dir / "player_game_logs.parquet", player_log_rows, PLAYER_COLUMNS
    )
    team_log_sha = _write_parquet_atomic(
        output_dir / "team_game_logs.parquet", team_log_rows, TEAM_COLUMNS
    )
    game_xwalk_sha = _write_parquet_atomic(
        output_dir / "game_crosswalk.parquet", game_crosswalk_rows, GAME_CROSSWALK_COLUMNS
    )
    player_xwalk_sha = _write_parquet_atomic(
        output_dir / "player_crosswalk.parquet", player_crosswalk_rows, PLAYER_CROSSWALK_COLUMNS
    )

    # 8. Schedule / missed-game audit
    matched_espn_ids = {
        str(r["espn_game_id"]) for r in game_crosswalk_rows if r["admitted"] and r["espn_game_id"]
    }
    admitted_nba_ids = sorted(
        str(r["nba_game_id"]) for r in game_crosswalk_rows if r["admitted"] and r["nba_game_id"]
    )
    scoreboard_audit = _audit_scoreboard_missed_games(scoreboard_path, matched_espn_ids)
    seq_gaps = _sequential_game_id_gaps(admitted_nba_ids)

    # 9. Exercise normal consumers and verify outcome-date vs observation-clock separation
    consumer_checks = exercise_box_consumers(
        output_dir,
        season_start_year=season_start_year,
        available_at_utc=available_at_utc,
        player_log_sha=player_log_sha,
    )

    total_games = len(game_crosswalk_rows)
    admitted_games = game_status_counts["exact"]
    total_athletes = len(player_crosswalk_rows)
    gdates = [r["game_date"] for r in game_crosswalk_rows if isinstance(r["game_date"], date)]

    manifest: dict[str, Any] = {
        "version": VERSION,
        "issue": "#303",
        "adr": "ADR-0051",
        "season_start_year": season_start_year,
        "season_end_year": season_end_year,
        "built_utc": _iso_utc(datetime.now(UTC)),
        "capture_manifest": str(mpath),
        "pregame_manifest": str(pm_path) if pm_path is not None else None,
        "inputs": {
            "bentes_pbp_regular": {"sha256": pbp_sha, "observed_utc": pbp_obs},
            "bentes_lineup_stats_regular": {"sha256": lineup_sha, "observed_utc": lineup_obs},
            "sdv_nba_rosters": {"sha256": roster_sha, "observed_utc": roster_obs},
            "sdv_espn_player_box": {"sha256": pbox_sha, "observed_utc": pbox_obs},
            "sdv_espn_team_box": {"sha256": tbox_sha, "observed_utc": tbox_obs},
            "nba_player_movement": (
                {"sha256": movement_sha, "observed_utc": movement_obs} if movement_sha else None
            ),
            "espn_scoreboard": (
                {"sha256": scoreboard_sha, "observed_utc": scoreboard_obs}
                if scoreboard_sha
                else None
            ),
        },
        "clocks": {
            "min_game_date": min(gdates).isoformat() if gdates else None,
            "max_game_date": max(gdates).isoformat() if gdates else None,
            "available_at_utc": available_at_utc,
        },
        "game_reconciliation": {
            "total_games": total_games,
            "admitted_games": admitted_games,
            "malformed_espn_games": len(malformed_espn_games),
            "status_counts": dict(sorted(game_status_counts.items())),
            "overtime_games": ot_games_count,
            "overtime_periods_breakdown": {str(k): v for k, v in sorted(ot_breakdown.items())},
            "box_total_mismatches_by_stat": dict(sorted(box_mismatch_by_stat.items())),
            "minutes_vs_bentes": {
                "compared_player_games": len(minute_diffs_vs_bentes),
                "max_abs_diff_min": (
                    round(max(minute_diffs_vs_bentes), 4) if minute_diffs_vs_bentes else None
                ),
                "gt_0_6_min": sum(1 for d in minute_diffs_vs_bentes if d > 0.6),
                "gt_1_0_min": sum(1 for d in minute_diffs_vs_bentes if d > 1.0),
            },
            "schedule_audit": {
                "sequential_nba_game_id_gaps_count": len(seq_gaps),
                "sequential_nba_game_id_gaps": seq_gaps,
                "espn_scoreboard": scoreboard_audit,
            },
        },
        "player_reconciliation": {
            "total_espn_athletes": total_athletes,
            "status_counts": dict(sorted(player_status_counts.items())),
            "method_counts": dict(
                sorted(Counter(r["match_method"] for r in player_crosswalk_rows).items())
            ),
            "multi_team_traded_athletes": sum(
                1 for r in player_crosswalk_rows if r["multi_team_traded"]
            ),
            "dnp_only_athletes": sum(
                1
                for r in player_crosswalk_rows
                if r["played_games"] == 0 and r["zero_min_non_dnp_games"] == 0
            ),
            "zero_min_non_dnp_appearances": sum(
                r["zero_min_non_dnp_games"] for r in player_crosswalk_rows
            ),
        },
        "consumer_verification": consumer_checks,
        "outputs": {
            "player_game_logs.parquet": {"sha256": player_log_sha, "rows": len(player_log_rows)},
            "team_game_logs.parquet": {"sha256": team_log_sha, "rows": len(team_log_rows)},
            "game_crosswalk.parquet": {
                "sha256": game_xwalk_sha,
                "rows": len(game_crosswalk_rows),
            },
            "player_crosswalk.parquet": {
                "sha256": player_xwalk_sha,
                "rows": len(player_crosswalk_rows),
            },
        },
    }
    _write_json_atomic(output_dir / "crosswalk_manifest.json", manifest)
    return manifest


def exercise_box_consumers(
    output_dir: Path,
    *,
    season_start_year: int,
    available_at_utc: str | None,
    player_log_sha: str,
) -> dict[str, Any]:
    """Exercise box-history, team-outcomes, and realized-minutes readers on emitted logs."""
    with duckdb.connect() as conn:
        appearances, profile = load_appearances(
            conn, output_dir, season_start_year=season_start_year
        )
    games, game_counts = team_games(output_dir, season_start_year)

    # Group appearances by game_id for BoxGameCapture (realized minutes & as-of box_at)
    by_game: dict[str, list[Any]] = defaultdict(list)
    actual_minutes: dict[tuple[str, str], dict[int, float]] = defaultdict(dict)
    for app in appearances:
        by_game[app.game_id].append(app)
        actual_minutes[(app.game_id, app.team_id)][int(app.player_id)] = app.minutes_ms / 60_000.0

    # Exercise availability_benchmark.score_team_minutes on all matched team-games
    scored_team_games = 0
    zero_error_self_check = True
    for (gid, tid), mins_map in sorted(actual_minutes.items()):
        sc = score_team_minutes(
            gid,
            tid,
            baseline=mins_map,
            candidate=mins_map,
            actual=mins_map,
            coverage="availability",
        )
        scored_team_games += 1
        if sc.candidate_mae != 0.0 or sc.players_evaluated != len(mins_map):
            zero_error_self_check = False

    # Exercise availability_minutes.box_at with explicit clock separation
    clock_separation: dict[str, Any] = {"tested": False}
    avail_dt = _parse_utc(available_at_utc) if available_at_utc else datetime.now(UTC)
    if by_game and avail_dt is not None:
        captures = [
            BoxGameCapture(
                season=season_start_year,
                game_id=gid,
                available_at=avail_dt,
                sha256=player_log_sha,
                rows=tuple(rows),
            )
            for gid, rows in sorted(by_game.items())
        ]
        max_gdate = max(app.game_date for app in appearances)
        # Pre-observation origin: strictly before avail_dt; when avail_dt falls on a later ET
        # calendar day than max_gdate, pre_obs_origin also has ET date > max_gdate so gating is
        # proven to come from available_at_utc rather than game_date.
        pre_obs_origin = avail_dt - timedelta(seconds=1)
        post_obs_day = max(max_gdate + timedelta(days=1), avail_dt.astimezone(EASTERN).date())
        post_obs_origin = max(
            avail_dt + timedelta(seconds=1),
            datetime(
                post_obs_day.year, post_obs_day.month, post_obs_day.day, 12, 0, tzinfo=EASTERN
            ).astimezone(UTC),
        )
        before_box = box_at(captures, pre_obs_origin)
        after_box = box_at(captures, post_obs_origin)
        clock_separation = {
            "tested": True,
            "max_game_date": max_gdate.isoformat(),
            "available_at_utc": _iso_utc(avail_dt),
            "pre_observation_origin_utc": _iso_utc(pre_obs_origin),
            "pre_observation_origin_et_date": pre_obs_origin.astimezone(EASTERN).date().isoformat(),
            "pre_observation_usable_team_games": len(before_box.index.minutes),
            "post_observation_origin_utc": _iso_utc(post_obs_origin),
            "post_observation_usable_team_games": len(after_box.index.minutes),
            "clock_separation_enforced": (
                len(before_box.index.minutes) == 0
                and len(after_box.index.minutes) == len(actual_minutes)
            ),
        }

    return {
        "box_build_load_appearances": {
            "usable_appearances": len(appearances),
            "usable_games": len(by_game),
            "profile": profile,
        },
        "team_outcomes_team_games": {
            "usable_games": len(games),
            "counts": game_counts,
        },
        "realized_minutes_benchmark": {
            "usable_team_games": scored_team_games,
            "zero_error_self_check": zero_error_self_check,
        },
        "availability_minutes_box_at": clock_separation,
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Crosswalk captured ESPN box scores to NBA games and players (#303)"
    )
    parser.add_argument("store", type=Path, help="Path to local_capture store")
    parser.add_argument("output_dir", type=Path, help="Output directory for crosswalk and logs")
    parser.add_argument(
        "--manifest",
        type=Path,
        default=None,
        help="Explicit postgame_github manifest.json (defaults to latest in store)",
    )
    parser.add_argument(
        "--pregame-manifest",
        type=Path,
        default=None,
        help="Explicit pregame manifest.json for movement/scoreboard corroboration",
    )
    args = parser.parse_args(argv)
    manifest = build_espn_box_crosswalk(
        args.store,
        args.output_dir,
        manifest_path=args.manifest,
        pregame_manifest_path=args.pregame_manifest,
    )
    print(
        json.dumps(
            {
                "version": manifest["version"],
                "game_reconciliation": manifest["game_reconciliation"],
                "player_reconciliation": manifest["player_reconciliation"],
                "consumer_verification": manifest["consumer_verification"],
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
