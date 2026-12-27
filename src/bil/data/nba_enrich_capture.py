"""Official NBA Stats enrichment capture and offline Parquet builder (ADR-0051, ADR-0141).

Captures six strictly completed-season (``season_end <= 2026``) NBA.com datasets through
:func:`bil.data.maintainer_capture.run_capture`:

1. ``bio``: ``playerindex`` (``Historical=1, Season=2025-26``) and ``drafthistory``
   (``LeagueID=00``), filtered on build to ``from_year <= 2025`` / ``draft_year <= 2025``
   with ``to_year`` omitted so zero 2026-27 participation or career-length information enters
   modeling tables. Note: biographical ``height``/``weight``/``position`` reflect NBA.com's
   December 2026 snapshot.
2. ``combine``: ``draftcombinestats`` for ``2000-01`` through ``2025-26`` (each row is
   labelled with the rookie NBA season following that summer's combine, so ``combine_year=2025``
   carries ``season_end=2026`` and is known before the 2025-26 opening night).
3. ``ptdefend``: ``leaguedashptdefend`` for ``2013-14`` through ``2025-26`` (Regular Season
   and Playoffs, all six ``DefenseCategory`` values), normalized to one canonical schema.
4. ``shotloc``: ``leaguedashplayershotlocations`` (Base) and ``leaguedashteamshotlocations``
   (Base + Opponent) for ``1996-97`` through ``2025-26`` (Regular Season and Playoffs,
   ``DistanceRange=By Zone``), flattening the two-level ``resultSets`` dictionary headers.
5. ``clutch``: ``leaguedashplayerclutch`` (``Last 5 Minutes``, ``Ahead or Behind``,
   ``PointDiff=5``, ``Base`` and ``Advanced``) for ``1996-97`` through ``2025-26`` (RS + PO).
6. ``ptstats``: ``leaguedashptstats`` (``Drives``, ``CatchShoot``, ``PullUpShot``, ``Passing``,
   ``Possessions``, ``Rebounding``, ``PostTouch``, ``PaintTouch``) for ``2013-14`` through
   ``2025-26`` (RS + PO).

All season-level performance tables (``ptdefend``, ``shotloc``, ``clutch``, ``ptstats``) are
retrospective lag-1 priors: rows for ``season_end`` may only enter pregame features in
seasons strictly after ``season_end``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from collections import Counter
from collections.abc import Mapping, Sequence
from math import isfinite
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import pyarrow as pa  # type: ignore[import-untyped]
import pyarrow.parquet as pq  # type: ignore[import-untyped]

from bil.data import pilot_sources as ps
from bil.data.local_capture import PoliteClient, fetcher_for_transport, object_path
from bil.data.maintainer_capture import (
    CaptureRequest,
    check_interval,
    first_valid_observations,
    guard,
    run_capture,
)

VERSION = "nba-enrich-v1"
STATS_BASE = "https://stats.nba.com/stats"
MAX_SEASON_END = 2026  # Strictly exclude 2026-27 data.
MAX_DRAFT_YEAR = 2025  # 2025 draft = 2025-26 rookies; excludes 2026 draft (2026-27 rookies).

ALL_FAMILIES = ("bio", "combine", "ptdefend", "shotloc", "clutch", "ptstats")
SEASON_TYPES: dict[str, str] = {"regular": "Regular Season", "playoffs": "Playoffs"}

DEFENSE_CATEGORIES: dict[str, tuple[str, str, str, str, str]] = {
    "Overall": ("D_FGM", "D_FGA", "D_FG_PCT", "NORMAL_FG_PCT", "PCT_PLUSMINUS"),
    "3 Pointers": ("FG3M", "FG3A", "FG3_PCT", "NS_FG3_PCT", "PLUSMINUS"),
    "2 Pointers": ("FG2M", "FG2A", "FG2_PCT", "NS_FG2_PCT", "PLUSMINUS"),
    "Less Than 6Ft": ("FGM_LT_06", "FGA_LT_06", "LT_06_PCT", "NS_LT_06_PCT", "PLUSMINUS"),
    "Less Than 10Ft": ("FGM_LT_10", "FGA_LT_10", "LT_10_PCT", "NS_LT_10_PCT", "PLUSMINUS"),
    "Greater Than 15Ft": ("FGM_GT_15", "FGA_GT_15", "GT_15_PCT", "NS_GT_15_PCT", "PLUSMINUS"),
}

PTSTATS_MEASURES: dict[str, tuple[str, tuple[str, ...]]] = {
    "Drives": (
        "drives",
        (
            "DRIVES",
            "DRIVE_FGM",
            "DRIVE_FGA",
            "DRIVE_FG_PCT",
            "DRIVE_FTM",
            "DRIVE_FTA",
            "DRIVE_FT_PCT",
            "DRIVE_PTS",
            "DRIVE_PTS_PCT",
            "DRIVE_PASSES",
            "DRIVE_PASSES_PCT",
            "DRIVE_AST",
            "DRIVE_AST_PCT",
            "DRIVE_TOV",
            "DRIVE_TOV_PCT",
            "DRIVE_PF",
            "DRIVE_PF_PCT",
        ),
    ),
    "CatchShoot": (
        "catch_shoot",
        (
            "CATCH_SHOOT_FGM",
            "CATCH_SHOOT_FGA",
            "CATCH_SHOOT_FG_PCT",
            "CATCH_SHOOT_PTS",
            "CATCH_SHOOT_FG3M",
            "CATCH_SHOOT_FG3A",
            "CATCH_SHOOT_FG3_PCT",
            "CATCH_SHOOT_EFG_PCT",
        ),
    ),
    "PullUpShot": (
        "pull_up",
        (
            "PULL_UP_FGM",
            "PULL_UP_FGA",
            "PULL_UP_FG_PCT",
            "PULL_UP_PTS",
            "PULL_UP_FG3M",
            "PULL_UP_FG3A",
            "PULL_UP_FG3_PCT",
            "PULL_UP_EFG_PCT",
        ),
    ),
    "Passing": (
        "passing",
        (
            "PASSES_MADE",
            "PASSES_RECEIVED",
            "AST",
            "FT_AST",
            "SECONDARY_AST",
            "POTENTIAL_AST",
            "AST_PTS_CREATED",
            "AST_ADJ",
            "AST_TO_PASS_PCT",
            "AST_TO_PASS_PCT_ADJ",
        ),
    ),
    "Possessions": (
        "possessions",
        (
            "POINTS",
            "TOUCHES",
            "FRONT_CT_TOUCHES",
            "TIME_OF_POSS",
            "AVG_SEC_PER_TOUCH",
            "AVG_DRIB_PER_TOUCH",
            "PTS_PER_TOUCH",
            "ELBOW_TOUCHES",
            "POST_TOUCHES",
            "PAINT_TOUCHES",
            "PTS_PER_ELBOW_TOUCH",
            "PTS_PER_POST_TOUCH",
            "PTS_PER_PAINT_TOUCH",
        ),
    ),
    "Rebounding": (
        "rebounding",
        (
            "OREB",
            "OREB_CONTEST",
            "OREB_UNCONTEST",
            "OREB_CONTEST_PCT",
            "OREB_CHANCES",
            "OREB_CHANCE_PCT",
            "OREB_CHANCE_DEFER",
            "OREB_CHANCE_PCT_ADJ",
            "AVG_OREB_DIST",
            "DREB",
            "DREB_CONTEST",
            "DREB_UNCONTEST",
            "DREB_CONTEST_PCT",
            "DREB_CHANCES",
            "DREB_CHANCE_PCT",
            "DREB_CHANCE_DEFER",
            "DREB_CHANCE_PCT_ADJ",
            "AVG_DREB_DIST",
            "REB",
            "REB_CONTEST",
            "REB_UNCONTEST",
            "REB_CONTEST_PCT",
            "REB_CHANCES",
            "REB_CHANCE_PCT",
            "REB_CHANCE_DEFER",
            "REB_CHANCE_PCT_ADJ",
            "AVG_REB_DIST",
        ),
    ),
    "PostTouch": (
        "post_touch",
        (
            "TOUCHES",
            "POST_TOUCHES",
            "POST_TOUCH_FGM",
            "POST_TOUCH_FGA",
            "POST_TOUCH_FG_PCT",
            "POST_TOUCH_FTM",
            "POST_TOUCH_FTA",
            "POST_TOUCH_FT_PCT",
            "POST_TOUCH_PTS",
            "POST_TOUCH_PTS_PCT",
            "POST_TOUCH_PASSES",
            "POST_TOUCH_PASSES_PCT",
            "POST_TOUCH_AST",
            "POST_TOUCH_AST_PCT",
            "POST_TOUCH_TOV",
            "POST_TOUCH_TOV_PCT",
            "POST_TOUCH_FOULS",
            "POST_TOUCH_FOULS_PCT",
        ),
    ),
    "PaintTouch": (
        "paint_touch",
        (
            "TOUCHES",
            "PAINT_TOUCHES",
            "PAINT_TOUCH_FGM",
            "PAINT_TOUCH_FGA",
            "PAINT_TOUCH_FG_PCT",
            "PAINT_TOUCH_FTM",
            "PAINT_TOUCH_FTA",
            "PAINT_TOUCH_FT_PCT",
            "PAINT_TOUCH_PTS",
            "PAINT_TOUCH_PTS_PCT",
            "PAINT_TOUCH_PASSES",
            "PAINT_TOUCH_PASSES_PCT",
            "PAINT_TOUCH_AST",
            "PAINT_TOUCH_AST_PCT",
            "PAINT_TOUCH_TOV",
            "PAINT_TOUCH_TOV_PCT",
            "PAINT_TOUCH_FOULS",
            "PAINT_TOUCH_FOULS_PCT",
        ),
    ),
}

ZONE_SLUGS: dict[str, str] = {
    "Restricted Area": "ra",
    "In The Paint (Non-RA)": "paint",
    "Mid-Range": "mid",
    "Left Corner 3": "lc3",
    "Right Corner 3": "rc3",
    "Above the Break 3": "ab3",
    "Backcourt": "bc",
    "Corner 3": "c3",
}

CLUTCH_BASE_COLS = (
    "GP",
    "W",
    "L",
    "W_PCT",
    "MIN",
    "FGM",
    "FGA",
    "FG_PCT",
    "FG3M",
    "FG3A",
    "FG3_PCT",
    "FTM",
    "FTA",
    "FT_PCT",
    "OREB",
    "DREB",
    "REB",
    "AST",
    "TOV",
    "STL",
    "BLK",
    "BLKA",
    "PF",
    "PFD",
    "PTS",
    "PLUS_MINUS",
)

CLUTCH_ADV_COLS = (
    "GP",
    "W",
    "L",
    "W_PCT",
    "MIN",
    "E_OFF_RATING",
    "OFF_RATING",
    "E_DEF_RATING",
    "DEF_RATING",
    "E_NET_RATING",
    "NET_RATING",
    "AST_PCT",
    "AST_TO",
    "AST_RATIO",
    "OREB_PCT",
    "DREB_PCT",
    "REB_PCT",
    "TM_TOV_PCT",
    "E_TOV_PCT",
    "EFG_PCT",
    "TS_PCT",
    "USG_PCT",
    "E_USG_PCT",
    "E_PACE",
    "PACE",
    "PIE",
    "POSS",
    "FGM",
    "FGA",
    "FG_PCT",
)

COMBINE_NUMERIC_COLS = (
    "HEIGHT_WO_SHOES",
    "HEIGHT_W_SHOES",
    "WEIGHT",
    "WINGSPAN",
    "STANDING_REACH",
    "BODY_FAT_PCT",
    "HAND_LENGTH",
    "HAND_WIDTH",
    "STANDING_VERTICAL_LEAP",
    "MAX_VERTICAL_LEAP",
    "LANE_AGILITY_TIME",
    "MODIFIED_LANE_AGILITY_TIME",
    "THREE_QUARTER_SPRINT",
    "BENCH_PRESS",
)


class NbaEnrichError(RuntimeError):
    """Raised when an NBA enrichment payload, season bound, or store invariant fails."""


def season_string(season_end: int) -> str:
    if not 1947 <= season_end <= MAX_SEASON_END:
        raise NbaEnrichError(f"season_end={season_end} outside allowed [1947, {MAX_SEASON_END}]")
    return f"{season_end - 1}-{season_end % 100:02d}"


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")


def _int_or_none(val: Any) -> int | None:
    if val is None or val == "":
        return None
    if isinstance(val, bool):
        return int(val)
    if isinstance(val, int):
        return val
    if isinstance(val, float):
        return int(round(val)) if isfinite(val) else None
    text = str(val).strip()
    if not text:
        return None
    try:
        num = float(text)
    except ValueError:
        return None
    return int(round(num)) if isfinite(num) else None


def _float_or_none(val: Any) -> float | None:
    if val is None or val == "":
        return None
    if isinstance(val, bool):
        return float(int(val))
    try:
        num = float(val)
    except (TypeError, ValueError):
        return None
    return num if isfinite(num) else None


def _str_or_none(val: Any) -> str | None:
    if val is None:
        return None
    text = str(val).strip()
    return text if text else None


def _height_inches(height_str: Any) -> float | None:
    text = _str_or_none(height_str)
    if not text:
        return None
    m = re.match(r"^(\d+)-(\d+(?:\.\d+)?)$", text)
    if not m:
        return None
    return int(m.group(1)) * 12.0 + float(m.group(2))


def _common_dash_params(
    season_end: int, season_type: str, measure_type: str = "Base"
) -> dict[str, str]:
    return {
        "Conference": "",
        "DateFrom": "",
        "DateTo": "",
        "Division": "",
        "GameScope": "",
        "GameSegment": "",
        "Height": "",
        "ISTRound": "",
        "LastNGames": "0",
        "LeagueID": "00",
        "Location": "",
        "MeasureType": measure_type,
        "Month": "0",
        "OpponentTeamID": "0",
        "Outcome": "",
        "PORound": "0",
        "PaceAdjust": "N",
        "PerMode": "Totals",
        "Period": "0",
        "PlayerExperience": "",
        "PlayerPosition": "",
        "PlusMinus": "N",
        "Rank": "N",
        "Season": season_string(season_end),
        "SeasonSegment": "",
        "SeasonType": SEASON_TYPES[season_type],
        "ShotClockRange": "",
        "StarterBench": "",
        "TeamID": "0",
        "TwoWay": "0",
        "VsConference": "",
        "VsDivision": "",
        "Weight": "",
    }


def _pt_base_params(season_end: int, season_type: str) -> dict[str, str]:
    return {
        "College": "",
        "Conference": "",
        "Country": "",
        "DateFrom": "",
        "DateTo": "",
        "Division": "",
        "DraftPick": "",
        "DraftYear": "",
        "GameSegment": "",
        "Height": "",
        "LastNGames": "0",
        "LeagueID": "00",
        "Location": "",
        "Month": "0",
        "OpponentTeamID": "0",
        "Outcome": "",
        "PORound": "0",
        "PerMode": "Totals",
        "Period": "0",
        "PlayerExperience": "",
        "PlayerPosition": "",
        "Season": season_string(season_end),
        "SeasonSegment": "",
        "SeasonType": SEASON_TYPES[season_type],
        "StarterBench": "",
        "TeamID": "0",
        "VsConference": "",
        "VsDivision": "",
        "Weight": "",
    }


# --- Result-set extraction & parsers -------------------------------------------------------


def _extract_list_result_set(payload: Any, name: str) -> tuple[list[str], list[list[Any]]]:
    if not isinstance(payload, Mapping):
        raise NbaEnrichError("payload is not a JSON object")
    sets = payload.get("resultSets")
    if isinstance(sets, Mapping):
        sets = [sets]
    if not isinstance(sets, list):
        raise NbaEnrichError("missing resultSets")
    found = next((s for s in sets if isinstance(s, Mapping) and s.get("name") == name), None)
    if found is None:
        raise NbaEnrichError(f"missing {name} result set")
    headers = found.get("headers")
    rows = found.get("rowSet")
    if not isinstance(headers, list) or not isinstance(rows, list):
        raise NbaEnrichError(f"{name}: malformed headers/rowSet")
    return [str(h) for h in headers], rows


def _check_season_bound(season_end: int, payload: Any | None = None) -> str:
    expected = season_string(season_end)
    if isinstance(payload, Mapping):
        params = payload.get("parameters")
        if isinstance(params, Mapping):
            for key in ("Season", "SeasonYear"):
                val = params.get(key)
                if val is not None and str(val).strip() and str(val).strip() != expected:
                    raise NbaEnrichError(f"payload echoed {key}={val!r}, expected {expected!r}")
    return expected


def parse_player_index(raw: bytes) -> list[dict[str, Any]]:
    payload = json.loads(raw.decode("utf-8"))
    headers, rows = _extract_list_result_set(payload, "PlayerIndex")
    required = {
        "PERSON_ID",
        "PLAYER_LAST_NAME",
        "PLAYER_FIRST_NAME",
        "POSITION",
        "HEIGHT",
        "WEIGHT",
        "COLLEGE",
        "COUNTRY",
        "DRAFT_YEAR",
        "DRAFT_ROUND",
        "DRAFT_NUMBER",
        "FROM_YEAR",
    }
    missing = sorted(required - set(headers))
    if missing:
        raise NbaEnrichError(f"PlayerIndex missing headers: {missing}")
    if not rows:
        raise NbaEnrichError("PlayerIndex returned empty rowSet")
    out: list[dict[str, Any]] = []
    seen: set[int] = set()
    for vals in rows:
        if len(vals) != len(headers):
            raise NbaEnrichError("PlayerIndex row width mismatch")
        row = dict(zip(headers, vals, strict=True))
        pid = _int_or_none(row.get("PERSON_ID"))
        if pid is None or pid <= 0:
            raise NbaEnrichError(f"PlayerIndex bad PERSON_ID {row.get('PERSON_ID')!r}")
        if pid in seen:
            raise NbaEnrichError(f"PlayerIndex duplicate PERSON_ID {pid}")
        seen.add(pid)
        from_year = _int_or_none(row.get("FROM_YEAR"))
        draft_year = _int_or_none(row.get("DRAFT_YEAR"))
        # Strictly exclude 2026-27 debut players (from_year >= 2026 or draft_year > 2025).
        # TO_YEAR is intentionally omitted because it leaks 2026-27 participation and career length.
        if (from_year is not None and from_year > MAX_DRAFT_YEAR) or (
            draft_year is not None and draft_year > MAX_DRAFT_YEAR
        ):
            continue
        out.append(
            {
                "player_id": pid,
                "first_name": _str_or_none(row.get("PLAYER_FIRST_NAME")),
                "last_name": _str_or_none(row.get("PLAYER_LAST_NAME")),
                "position": _str_or_none(row.get("POSITION")),
                "height_str": _str_or_none(row.get("HEIGHT")),
                "height_in": _height_inches(row.get("HEIGHT")),
                "weight_lb": _float_or_none(row.get("WEIGHT")),
                "college": _str_or_none(row.get("COLLEGE")),
                "country": _str_or_none(row.get("COUNTRY")),
                "draft_year": draft_year,
                "draft_round": _int_or_none(row.get("DRAFT_ROUND")),
                "draft_number": _int_or_none(row.get("DRAFT_NUMBER")),
                "from_year": from_year,
            }
        )
    return out


def parse_draft_history(raw: bytes) -> list[dict[str, Any]]:
    payload = json.loads(raw.decode("utf-8"))
    headers, rows = _extract_list_result_set(payload, "DraftHistory")
    required = {
        "PERSON_ID",
        "PLAYER_NAME",
        "SEASON",
        "ROUND_NUMBER",
        "ROUND_PICK",
        "OVERALL_PICK",
        "DRAFT_TYPE",
        "TEAM_ID",
        "ORGANIZATION",
        "ORGANIZATION_TYPE",
    }
    missing = sorted(required - set(headers))
    if missing:
        raise NbaEnrichError(f"DraftHistory missing headers: {missing}")
    if not rows:
        raise NbaEnrichError("DraftHistory returned empty rowSet")
    out: list[dict[str, Any]] = []
    seen: set[tuple[int, int, int | None]] = set()
    for vals in rows:
        if len(vals) != len(headers):
            raise NbaEnrichError("DraftHistory row width mismatch")
        row = dict(zip(headers, vals, strict=True))
        draft_year = _int_or_none(row.get("SEASON"))
        if draft_year is None or draft_year > MAX_DRAFT_YEAR:
            continue
        pid = _int_or_none(row.get("PERSON_ID"))
        if pid is None:
            continue
        overall = _int_or_none(row.get("OVERALL_PICK"))
        key = (draft_year, pid, overall)
        if key in seen:
            continue
        seen.add(key)
        out.append(
            {
                "draft_year": draft_year,
                "player_id": pid,
                "player_name": _str_or_none(row.get("PLAYER_NAME")),
                "round_number": _int_or_none(row.get("ROUND_NUMBER")),
                "round_pick": _int_or_none(row.get("ROUND_PICK")),
                "overall_pick": overall,
                "draft_type": _str_or_none(row.get("DRAFT_TYPE")),
                "team_id": _int_or_none(row.get("TEAM_ID")),
                "team_abbr": _str_or_none(row.get("TEAM_ABBREVIATION")),
                "organization": _str_or_none(row.get("ORGANIZATION")),
                "organization_type": _str_or_none(row.get("ORGANIZATION_TYPE")),
            }
        )
    return out


def parse_draft_combine(raw: bytes, season_end: int) -> list[dict[str, Any]]:
    payload = json.loads(raw.decode("utf-8"))
    _check_season_bound(season_end, payload)
    headers, rows = _extract_list_result_set(payload, "DraftCombineStats")
    required = {"SEASON", "PLAYER_ID", "PLAYER_NAME", "POSITION", "HEIGHT_WO_SHOES", "WINGSPAN"}
    missing = sorted(required - set(headers))
    if missing:
        raise NbaEnrichError(f"DraftCombineStats({season_end}) missing headers: {missing}")
    out: list[dict[str, Any]] = []
    seen: set[int] = set()
    for vals in rows:
        if len(vals) != len(headers):
            raise NbaEnrichError(f"DraftCombineStats({season_end}) row width mismatch")
        row = dict(zip(headers, vals, strict=True))
        pid = _int_or_none(row.get("PLAYER_ID"))
        if pid is None or pid <= 0:
            continue
        if pid in seen:
            raise NbaEnrichError(f"DraftCombineStats({season_end}) duplicate PLAYER_ID {pid}")
        seen.add(pid)
        rec: dict[str, Any] = {
            "season_end": int(season_end),
            "combine_year": _int_or_none(row.get("SEASON")),
            "player_id": pid,
            "player_name": _str_or_none(row.get("PLAYER_NAME")),
            "position": _str_or_none(row.get("POSITION")),
        }
        for col in COMBINE_NUMERIC_COLS:
            rec[col.lower()] = _float_or_none(row.get(col))
        out.append(rec)
    return out


def parse_ptdefend(
    raw: bytes, season_end: int, season_type: str, defense_category: str
) -> list[dict[str, Any]]:
    payload = json.loads(raw.decode("utf-8"))
    _check_season_bound(season_end, payload)
    headers, rows = _extract_list_result_set(payload, "LeagueDashPTDefend")
    fgm_c, fga_c, pct_c, norm_c, pm_c = DEFENSE_CATEGORIES[defense_category]
    required = {
        "CLOSE_DEF_PERSON_ID",
        "PLAYER_NAME",
        "PLAYER_LAST_TEAM_ID",
        "GP",
        "G",
        "FREQ",
        fgm_c,
        fga_c,
        pct_c,
        norm_c,
        pm_c,
    }
    missing = sorted(required - set(headers))
    if missing:
        raise NbaEnrichError(
            f"LeagueDashPTDefend({season_end},{season_type},{defense_category}) missing {missing}"
        )
    grouped: dict[int, list[dict[str, Any]]] = {}
    seen_pos: set[tuple[int, str | None]] = set()
    for vals in rows:
        if len(vals) != len(headers):
            raise NbaEnrichError("LeagueDashPTDefend row width mismatch")
        row = dict(zip(headers, vals, strict=True))
        pid = _int_or_none(row.get("CLOSE_DEF_PERSON_ID"))
        if pid is None or pid <= 0:
            raise NbaEnrichError(
                f"LeagueDashPTDefend bad player id {row.get('CLOSE_DEF_PERSON_ID')!r}"
            )
        pos = _str_or_none(row.get("PLAYER_POSITION"))
        gp = _int_or_none(row.get("GP"))
        d_fga = _int_or_none(row.get(fga_c))
        # Only legitimate mid-season position splits (distinct PLAYER_POSITION) may be merged.
        pos_key = (pid, pos)
        if pos_key in seen_pos:
            raise NbaEnrichError(
                f"LeagueDashPTDefend({season_end},{season_type},{defense_category}) duplicate {pos_key}"
            )
        seen_pos.add(pos_key)
        grouped.setdefault(pid, []).append(
            {
                "season_end": int(season_end),
                "season_type": season_type,
                "defense_category": defense_category,
                "player_id": pid,
                "player_name": _str_or_none(row.get("PLAYER_NAME")),
                "team_id": _int_or_none(row.get("PLAYER_LAST_TEAM_ID")),
                "team_abbr": _str_or_none(row.get("PLAYER_LAST_TEAM_ABBREVIATION")),
                "position": pos,
                "age": _float_or_none(row.get("AGE")),
                "gp": gp,
                "g": _int_or_none(row.get("G")),
                "freq": _float_or_none(row.get("FREQ")),
                "d_fgm": _int_or_none(row.get(fgm_c)),
                "d_fga": d_fga,
                "d_fg_pct": _float_or_none(row.get(pct_c)),
                "normal_fg_pct": _float_or_none(row.get(norm_c)),
                "pct_plusminus": _float_or_none(row.get(pm_c)),
            }
        )
    out: list[dict[str, Any]] = []
    for pid, parts in grouped.items():
        if len(parts) == 1:
            out.append(parts[0])
            continue
        # NBA.com occasionally splits one traded player into two rows when position changed
        # mid-season (e.g. Jordan Hamilton 2013-14: F + F-G). Combine additive counts cleanly.
        primary = max(parts, key=lambda r: (r["d_fga"] or 0, r["gp"] or 0))
        tot_gp = sum(r["gp"] or 0 for r in parts)
        tot_g = sum(r["g"] or 0 for r in parts)
        tot_fgm = sum(r["d_fgm"] or 0 for r in parts)
        tot_fga = sum(r["d_fga"] or 0 for r in parts)
        d_pct = (tot_fgm / tot_fga) if tot_fga > 0 else primary["d_fg_pct"]
        norm_num = sum(
            (r["normal_fg_pct"] or 0.0) * (r["d_fga"] or 0)
            for r in parts
            if r["normal_fg_pct"] is not None
        )
        norm_den = sum(r["d_fga"] or 0 for r in parts if r["normal_fg_pct"] is not None)
        norm_pct = (norm_num / norm_den) if norm_den > 0 else primary["normal_fg_pct"]
        # Pooled category frequency = total category FGA / sum(part FGA / part freq).
        tot_implied = sum(
            (r["d_fga"] or 0) / r["freq"]
            for r in parts
            if (r["d_fga"] or 0) > 0 and r["freq"] is not None and r["freq"] > 0
        )
        freq = (tot_fga / tot_implied) if (tot_fga > 0 and tot_implied > 0) else primary["freq"]
        pm = (
            (d_pct - norm_pct)
            if d_pct is not None and norm_pct is not None
            else primary["pct_plusminus"]
        )
        out.append(
            {
                **primary,
                "gp": tot_gp,
                "g": tot_g,
                "freq": freq,
                "d_fgm": tot_fgm,
                "d_fga": tot_fga,
                "d_fg_pct": d_pct,
                "normal_fg_pct": norm_pct,
                "pct_plusminus": pm,
            }
        )
    return out


def _flatten_shot_location_headers(rs: Mapping[str, Any]) -> tuple[list[str], list[list[Any]]]:
    if rs.get("name") != "ShotLocations":
        raise NbaEnrichError(f"unexpected ShotLocations result set name: {rs.get('name')!r}")
    headers = rs.get("headers")
    rows = rs.get("rowSet")
    if not isinstance(headers, list) or len(headers) != 2 or not isinstance(rows, list):
        raise NbaEnrichError("ShotLocations malformed 2-level headers/rowSet")
    cat_hdr, col_hdr = headers[0], headers[1]
    if not isinstance(cat_hdr, Mapping) or not isinstance(col_hdr, Mapping):
        raise NbaEnrichError("ShotLocations header descriptors must be dicts")
    skip = int(cat_hdr.get("columnsToSkip", 0))
    span = int(cat_hdr.get("columnSpan", 3))
    zones = list(cat_hdr.get("columnNames") or [])
    base_cols = list(col_hdr.get("columnNames") or [])
    expected_len = skip + len(zones) * span
    if len(base_cols) != expected_len:
        raise NbaEnrichError(
            f"ShotLocations header length {len(base_cols)} != skip({skip}) + {len(zones)}*{span}"
        )
    flat: list[str] = [str(c) for c in base_cols[:skip]]
    for z_idx, zone in enumerate(zones):
        slug = ZONE_SLUGS.get(str(zone), _slug(str(zone)))
        for off in range(span):
            raw_col = str(base_cols[skip + z_idx * span + off]).lower()
            stat = raw_col.removeprefix("opp_")
            flat.append(f"{slug}_{stat}")
    return flat, rows


def parse_player_shot_locations(
    raw: bytes, season_end: int, season_type: str
) -> list[dict[str, Any]]:
    payload = json.loads(raw.decode("utf-8"))
    _check_season_bound(season_end, payload)
    rs = payload.get("resultSets") if isinstance(payload, Mapping) else None
    if not isinstance(rs, Mapping):
        raise NbaEnrichError("PlayerShotLocations resultSets is not a dict")
    flat, rows = _flatten_shot_location_headers(rs)
    if "PLAYER_ID" not in flat or "TEAM_ID" not in flat:
        raise NbaEnrichError("PlayerShotLocations missing PLAYER_ID/TEAM_ID")
    out: list[dict[str, Any]] = []
    seen: set[tuple[int, int | None]] = set()
    for vals in rows:
        if len(vals) != len(flat):
            raise NbaEnrichError("PlayerShotLocations row width mismatch")
        row = dict(zip(flat, vals, strict=True))
        pid = _int_or_none(row.get("PLAYER_ID"))
        if pid is None or pid <= 0:
            raise NbaEnrichError(f"PlayerShotLocations bad PLAYER_ID {row.get('PLAYER_ID')!r}")
        tid = _int_or_none(row.get("TEAM_ID"))
        if (pid, tid) in seen:
            raise NbaEnrichError(
                f"PlayerShotLocations({season_end},{season_type}) duplicate {(pid, tid)}"
            )
        seen.add((pid, tid))
        rec: dict[str, Any] = {
            "season_end": int(season_end),
            "season_type": season_type,
            "player_id": pid,
            "player_name": _str_or_none(row.get("PLAYER_NAME")),
            "team_id": _int_or_none(row.get("TEAM_ID")),
            "team_abbr": _str_or_none(row.get("TEAM_ABBREVIATION")),
            "age": _float_or_none(row.get("AGE")),
        }
        for z_slug in ZONE_SLUGS.values():
            rec[f"{z_slug}_fgm"] = _int_or_none(row.get(f"{z_slug}_fgm"))
            rec[f"{z_slug}_fga"] = _int_or_none(row.get(f"{z_slug}_fga"))
            rec[f"{z_slug}_fg_pct"] = _float_or_none(row.get(f"{z_slug}_fg_pct"))
        out.append(rec)
    return out


def parse_team_shot_locations(
    raw: bytes, season_end: int, season_type: str, measure_type: str
) -> list[dict[str, Any]]:
    payload = json.loads(raw.decode("utf-8"))
    _check_season_bound(season_end, payload)
    rs = payload.get("resultSets") if isinstance(payload, Mapping) else None
    if not isinstance(rs, Mapping):
        raise NbaEnrichError("TeamShotLocations resultSets is not a dict")
    flat, rows = _flatten_shot_location_headers(rs)
    if "TEAM_ID" not in flat:
        raise NbaEnrichError("TeamShotLocations missing TEAM_ID")
    out: list[dict[str, Any]] = []
    seen: set[int] = set()
    for vals in rows:
        if len(vals) != len(flat):
            raise NbaEnrichError("TeamShotLocations row width mismatch")
        row = dict(zip(flat, vals, strict=True))
        tid = _int_or_none(row.get("TEAM_ID"))
        if tid is None or tid <= 0:
            raise NbaEnrichError(f"TeamShotLocations bad TEAM_ID {row.get('TEAM_ID')!r}")
        if tid in seen:
            raise NbaEnrichError(
                f"TeamShotLocations({season_end},{season_type},{measure_type}) duplicate {tid}"
            )
        seen.add(tid)
        rec: dict[str, Any] = {
            "season_end": int(season_end),
            "season_type": season_type,
            "measure_type": measure_type.lower(),
            "team_id": tid,
            "team_name": _str_or_none(row.get("TEAM_NAME")),
        }
        for z_slug in ZONE_SLUGS.values():
            rec[f"{z_slug}_fgm"] = _int_or_none(row.get(f"{z_slug}_fgm"))
            rec[f"{z_slug}_fga"] = _int_or_none(row.get(f"{z_slug}_fga"))
            rec[f"{z_slug}_fg_pct"] = _float_or_none(row.get(f"{z_slug}_fg_pct"))
        out.append(rec)
    return out


def parse_player_clutch(
    raw: bytes, season_end: int, season_type: str, measure_type: str
) -> list[dict[str, Any]]:
    payload = json.loads(raw.decode("utf-8"))
    _check_season_bound(season_end, payload)
    headers, rows = _extract_list_result_set(payload, "LeagueDashPlayerClutch")
    cols = CLUTCH_BASE_COLS if measure_type == "Base" else CLUTCH_ADV_COLS
    required = {"PLAYER_ID", "PLAYER_NAME", "TEAM_ID", *cols}
    missing = sorted(required - set(headers))
    if missing:
        raise NbaEnrichError(
            f"LeagueDashPlayerClutch({season_end},{season_type},{measure_type}) missing {missing}"
        )
    out: list[dict[str, Any]] = []
    seen: set[tuple[int, int | None]] = set()
    for vals in rows:
        if len(vals) != len(headers):
            raise NbaEnrichError("LeagueDashPlayerClutch row width mismatch")
        row = dict(zip(headers, vals, strict=True))
        pid = _int_or_none(row.get("PLAYER_ID"))
        if pid is None or pid <= 0:
            raise NbaEnrichError(f"LeagueDashPlayerClutch bad PLAYER_ID {row.get('PLAYER_ID')!r}")
        tid = _int_or_none(row.get("TEAM_ID"))
        if (pid, tid) in seen:
            raise NbaEnrichError(
                f"LeagueDashPlayerClutch({season_end},{season_type},{measure_type}) duplicate {(pid, tid)}"
            )
        seen.add((pid, tid))
        rec: dict[str, Any] = {
            "season_end": int(season_end),
            "season_type": season_type,
            "player_id": pid,
            "player_name": _str_or_none(row.get("PLAYER_NAME")),
            "team_id": _int_or_none(row.get("TEAM_ID")),
            "team_abbr": _str_or_none(row.get("TEAM_ABBREVIATION")),
            "age": _float_or_none(row.get("AGE")),
        }
        for c in cols:
            rec[c.lower()] = _float_or_none(row.get(c))
        out.append(rec)
    return out


def parse_ptstats(
    raw: bytes, season_end: int, season_type: str, pt_measure: str
) -> list[dict[str, Any]]:
    payload = json.loads(raw.decode("utf-8"))
    _check_season_bound(season_end, payload)
    headers, rows = _extract_list_result_set(payload, "LeagueDashPtStats")
    _, cols = PTSTATS_MEASURES[pt_measure]
    required = {"PLAYER_ID", "PLAYER_NAME", "TEAM_ID", "GP", "W", "L", "MIN", *cols}
    missing = sorted(required - set(headers))
    if missing:
        raise NbaEnrichError(
            f"LeagueDashPtStats({season_end},{season_type},{pt_measure}) missing {missing}"
        )
    out: list[dict[str, Any]] = []
    seen: set[tuple[int, int | None]] = set()
    for vals in rows:
        if len(vals) != len(headers):
            raise NbaEnrichError("LeagueDashPtStats row width mismatch")
        row = dict(zip(headers, vals, strict=True))
        pid = _int_or_none(row.get("PLAYER_ID"))
        if pid is None or pid <= 0:
            raise NbaEnrichError(f"LeagueDashPtStats bad PLAYER_ID {row.get('PLAYER_ID')!r}")
        tid = _int_or_none(row.get("TEAM_ID"))
        if (pid, tid) in seen:
            raise NbaEnrichError(
                f"LeagueDashPtStats({season_end},{season_type},{pt_measure}) duplicate {(pid, tid)}"
            )
        seen.add((pid, tid))
        rec: dict[str, Any] = {
            "season_end": int(season_end),
            "season_type": season_type,
            "player_id": pid,
            "player_name": _str_or_none(row.get("PLAYER_NAME")),
            "team_id": _int_or_none(row.get("TEAM_ID")),
            "team_abbr": _str_or_none(row.get("TEAM_ABBREVIATION")),
            "gp": _int_or_none(row.get("GP")),
            "w": _int_or_none(row.get("W")),
            "l": _int_or_none(row.get("L")),
            "min": _float_or_none(row.get("MIN")),
        }
        for c in cols:
            rec[c.lower()] = _float_or_none(row.get(c))
        out.append(rec)
    return out


# --- Request builders ----------------------------------------------------------------------


def _wrap_validator(fn: Any, *args: Any) -> Any:
    def _validate(raw: bytes) -> tuple[bool, str | None]:
        try:
            fn(raw, *args)
        except (NbaEnrichError, ValueError, KeyError, UnicodeDecodeError) as exc:
            return False, str(exc)
        return True, None

    return _validate


def build_requests(families: Sequence[str] = ALL_FAMILIES) -> list[CaptureRequest]:
    bad = [f for f in families if f not in ALL_FAMILIES]
    if bad:
        raise NbaEnrichError(f"unknown families: {bad}")
    reqs: list[CaptureRequest] = []

    if "bio" in families:
        reqs.append(
            CaptureRequest(
                key="bio:playerindex:2026",
                url=f"{STATS_BASE}/playerindex?"
                + urlencode({"LeagueID": "00", "Season": "2025-26", "Historical": "1"}),
                validator=_wrap_validator(parse_player_index),
                meta={"family": "bio", "table": "player_index"},
            )
        )
        reqs.append(
            CaptureRequest(
                key="bio:drafthistory:all",
                url=f"{STATS_BASE}/drafthistory?" + urlencode({"LeagueID": "00"}),
                validator=_wrap_validator(parse_draft_history),
                meta={"family": "bio", "table": "draft_history"},
            )
        )

    if "combine" in families:
        for y in range(2001, MAX_SEASON_END + 1):
            reqs.append(
                CaptureRequest(
                    key=f"combine:{y}",
                    url=f"{STATS_BASE}/draftcombinestats?"
                    + urlencode({"LeagueID": "00", "SeasonYear": season_string(y)}),
                    validator=_wrap_validator(parse_draft_combine, y),
                    meta={"family": "combine", "season_end": y},
                )
            )

    if "ptdefend" in families:
        for y in range(2014, MAX_SEASON_END + 1):
            for st in ("regular", "playoffs"):
                for cat in DEFENSE_CATEGORIES:
                    params = {**_pt_base_params(y, st), "DefenseCategory": cat}
                    reqs.append(
                        CaptureRequest(
                            key=f"ptdefend:{y}:{st}:{_slug(cat)}",
                            url=f"{STATS_BASE}/leaguedashptdefend?{urlencode(params)}",
                            validator=_wrap_validator(parse_ptdefend, y, st, cat),
                            meta={
                                "family": "ptdefend",
                                "season_end": y,
                                "season_type": st,
                                "defense_category": cat,
                            },
                        )
                    )

    if "shotloc" in families:
        for y in range(1997, MAX_SEASON_END + 1):
            for st in ("regular", "playoffs"):
                p_params = {**_common_dash_params(y, st, "Base"), "DistanceRange": "By Zone"}
                reqs.append(
                    CaptureRequest(
                        key=f"shotloc_player:{y}:{st}",
                        url=f"{STATS_BASE}/leaguedashplayershotlocations?{urlencode(p_params)}",
                        validator=_wrap_validator(parse_player_shot_locations, y, st),
                        meta={
                            "family": "shotloc",
                            "table": "player_shot_locations",
                            "season_end": y,
                            "season_type": st,
                        },
                    )
                )
                for mt in ("Base", "Opponent"):
                    t_params = {**_common_dash_params(y, st, mt), "DistanceRange": "By Zone"}
                    reqs.append(
                        CaptureRequest(
                            key=f"shotloc_team:{y}:{st}:{mt.lower()}",
                            url=f"{STATS_BASE}/leaguedashteamshotlocations?{urlencode(t_params)}",
                            validator=_wrap_validator(parse_team_shot_locations, y, st, mt),
                            meta={
                                "family": "shotloc",
                                "table": "team_shot_locations",
                                "season_end": y,
                                "season_type": st,
                                "measure_type": mt,
                            },
                        )
                    )

    if "clutch" in families:
        for y in range(1997, MAX_SEASON_END + 1):
            for st in ("regular", "playoffs"):
                for mt in ("Base", "Advanced"):
                    c_params = {
                        **_common_dash_params(y, st, mt),
                        "AheadBehind": "Ahead or Behind",
                        "ClutchTime": "Last 5 Minutes",
                        "PointDiff": "5",
                    }
                    reqs.append(
                        CaptureRequest(
                            key=f"clutch:{y}:{st}:{mt.lower()}",
                            url=f"{STATS_BASE}/leaguedashplayerclutch?{urlencode(c_params)}",
                            validator=_wrap_validator(parse_player_clutch, y, st, mt),
                            meta={
                                "family": "clutch",
                                "season_end": y,
                                "season_type": st,
                                "measure_type": mt,
                            },
                        )
                    )

    if "ptstats" in families:
        for y in range(2014, MAX_SEASON_END + 1):
            for st in ("regular", "playoffs"):
                for measure in PTSTATS_MEASURES:
                    s_params = {
                        **_pt_base_params(y, st),
                        "PlayerOrTeam": "Player",
                        "PtMeasureType": measure,
                    }
                    reqs.append(
                        CaptureRequest(
                            key=f"ptstats:{y}:{st}:{_slug(measure)}",
                            url=f"{STATS_BASE}/leaguedashptstats?{urlencode(s_params)}",
                            validator=_wrap_validator(parse_ptstats, y, st, measure),
                            meta={
                                "family": "ptstats",
                                "season_end": y,
                                "season_type": st,
                                "pt_measure": measure,
                            },
                        )
                    )

    return reqs


# --- Offline builder -----------------------------------------------------------------------


def _write_rows(path: Path, rows: Sequence[dict[str, Any]]) -> None:
    if not rows:
        raise NbaEnrichError(f"refusing to write empty table {path.name}")
    path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(pa.Table.from_pylist(list(rows)), path, compression="zstd")


def build(store: Path, out: Path) -> dict[str, Any]:
    obs = first_valid_observations(store)
    if not obs:
        raise NbaEnrichError(f"no valid observations in {store}")
    if out.exists():
        raise NbaEnrichError(f"output directory already exists: {out}")

    buckets: dict[str, list[dict[str, Any]]] = {}
    inputs: dict[str, str] = {}
    empty_keys: list[str] = []

    for key, rec in sorted(obs.items()):
        sha = str(rec["sha256"])
        raw = object_path(store, sha).read_bytes()
        if _sha256(raw) != sha:
            raise NbaEnrichError(f"corrupt object for {key}")
        inputs[key] = sha
        fam = str(rec.get("family") or "")
        if "season_end" in rec:
            _check_season_bound(int(rec["season_end"]))
        if fam == "bio":
            tbl = str(rec["table"])
            rows = parse_player_index(raw) if tbl == "player_index" else parse_draft_history(raw)
            buckets.setdefault(tbl, []).extend(rows)
        elif fam == "combine":
            y = int(rec["season_end"])
            rows = parse_draft_combine(raw, y)
            if not rows:
                empty_keys.append(key)
            buckets.setdefault("draft_combine", []).extend(rows)
        elif fam == "ptdefend":
            rows = parse_ptdefend(
                raw, int(rec["season_end"]), str(rec["season_type"]), str(rec["defense_category"])
            )
            if not rows:
                empty_keys.append(key)
            buckets.setdefault("pt_defend", []).extend(rows)
        elif fam == "shotloc":
            tbl = str(rec["table"])
            if tbl == "player_shot_locations":
                rows = parse_player_shot_locations(
                    raw, int(rec["season_end"]), str(rec["season_type"])
                )
            else:
                rows = parse_team_shot_locations(
                    raw,
                    int(rec["season_end"]),
                    str(rec["season_type"]),
                    str(rec["measure_type"]),
                )
            if not rows:
                empty_keys.append(key)
            buckets.setdefault(tbl, []).extend(rows)
        elif fam == "clutch":
            mt = str(rec["measure_type"])
            rows = parse_player_clutch(raw, int(rec["season_end"]), str(rec["season_type"]), mt)
            if not rows:
                empty_keys.append(key)
            buckets.setdefault(f"player_clutch_{mt.lower()}", []).extend(rows)
        elif fam == "ptstats":
            measure = str(rec["pt_measure"])
            slug, _ = PTSTATS_MEASURES[measure]
            rows = parse_ptstats(raw, int(rec["season_end"]), str(rec["season_type"]), measure)
            if not rows:
                empty_keys.append(key)
            buckets.setdefault(f"pt_stats_{slug}", []).extend(rows)
        else:
            raise NbaEnrichError(f"unrecognized observation family {fam!r} for {key}")

    out.mkdir(parents=True)
    outputs: dict[str, str] = {}
    row_counts: dict[str, int] = {}
    season_counts: dict[str, dict[str, int]] = {}
    for name, rows in sorted(buckets.items()):
        if not rows:
            continue
        filename = f"{name}.parquet"
        path = out / filename
        _write_rows(path, rows)
        outputs[filename] = ps.sha256_file(path)
        row_counts[name] = len(rows)
        if "season_end" in rows[0]:
            season_counts[name] = {
                str(s): c for s, c in sorted(Counter(int(r["season_end"]) for r in rows).items())
            }

    manifest = {
        "version": VERSION,
        "attribution": "NBA.com (stats.nba.com enrichment tables; season_end <= 2026)",
        "max_season_end": MAX_SEASON_END,
        "max_draft_year": MAX_DRAFT_YEAR,
        "input_count": len(inputs),
        "empty_keys": empty_keys,
        "outputs": outputs,
        "row_counts": row_counts,
        "rows_by_season": season_counts,
        "built_at": ps.utc_now(),
    }
    ps.write_json(out / "manifest.json", manifest)
    return manifest


def _parse_families(raw: str) -> list[str]:
    if raw.strip().lower() == "all":
        return list(ALL_FAMILIES)
    fams = [f.strip().lower() for f in raw.split(",") if f.strip()]
    bad = [f for f in fams if f not in ALL_FAMILIES]
    if bad:
        raise SystemExit(
            f"unknown families: {', '.join(bad)} (choose from {', '.join(ALL_FAMILIES)})"
        )
    return fams


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Official NBA Stats enrichment capture & builder (season_end <= 2026)."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    cap = sub.add_parser("capture", help="maintainer-run enrichment capture (stats.nba.com)")
    cap.add_argument("store", type=Path)
    cap.add_argument(
        "--families",
        default="all",
        help="comma-separated subset of bio,combine,ptdefend,shotloc,clutch,ptstats or 'all'",
    )
    cap.add_argument("--min-interval", type=float, default=2.0)
    cap.add_argument("--max-requests", type=int, default=1000)
    cap.add_argument("--transport", choices=("urllib", "urlsession"), default="urllib")
    cap.add_argument("--confirm-maintainer-run", action="store_true")

    bld = sub.add_parser("build", help="offline: build typed Parquet tables from raw capture store")
    bld.add_argument("store", type=Path)
    bld.add_argument("out", type=Path)

    args = parser.parse_args(argv)
    if args.command == "capture":
        guard(os.environ, args.confirm_maintainer_run, what="NBA enrichment")
        check_interval(args.min_interval)
        families = _parse_families(args.families)
        reqs = build_requests(families)
        manifest = run_capture(
            args.store,
            reqs,
            client=PoliteClient(
                fetcher=fetcher_for_transport(args.transport), min_interval=args.min_interval
            ),
            version=VERSION,
            attribution="NBA.com",
            max_requests=args.max_requests,
            confirmed=args.confirm_maintainer_run,
            log=sys.stderr,
        )
        manifest["transport"] = args.transport
        manifest["families"] = families
        print(json.dumps(manifest, indent=2, sort_keys=True))
        return 0 if manifest["stop_reason"] != "consecutive_failures" else 2

    manifest = build(args.store, args.out)
    print(json.dumps(manifest, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
