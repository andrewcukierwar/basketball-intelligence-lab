"""Issue #538: verify actual tip/finalization clocks and refresh postgame labels.

Extends the verified #303 ESPN-box crosswalk and the #489 appearance ledger to a
newer ``postgame_github`` receipt without reusing a crosswalk for different bytes
and without modifying either frozen closure. This module supplies postgame
labels only; it creates no forecasts.

Guarantees and honest limits:

* Every game/team/player mapping is bound to the exact capture receipt and
  crosswalk revision: each required postgame input digest in the crosswalk
  manifest must equal the digest in the capture receipt (stale-crosswalk
  rejection), every captured object is hash-verified, and every crosswalk
  output parquet is hash- and row-count-verified against its manifest.
* The archived #303 result (303 admitted games) is reproduced from the parquet
  bytes themselves before a newer receipt is processed.
* ``scheduled_tip_at`` comes only from the ESPN boxes' ``game_date_time``
  (a scheduled time). It is never substituted for an unknown actual tip.
* ``actual_tip_at`` is pinned only from the opening jump ball (unique
  period-1 ``msg_type=10`` at ``secs_game=0``) in the verified Bentes pbp,
  through ``time_actual``, corroborated by the period-start feed marker
  (``msg_type=12``, reported separately as ``feed_start_at`` — a feed marker,
  never a tip substitute) within tolerance and by no earlier live action.
  ``finalized_at`` is pinned only from a unique ``msg_type=93`` Game End
  marker in the final period, corroborated by the final period-end marker
  (reported separately as ``final_period_end_at``) and by no later event
  timestamps (excluding derived ``msg_type=99`` markers). Both are distinct
  from label ``available_at`` (receipt/crosswalk bound, #489). Missing,
  duplicated, naive, contradictory, or implausible clocks stay ``None`` with
  an explicit reason and are reported alongside
  scheduled/captured/matched/quarantined/revised game counts.
* Final scores and team minutes (including overtime expected totals) are
  recomputed from the crosswalk/team logs and from the emitted played labels.
  Inconsistent games are quarantined and their labels withheld from the
  output, with the coverage loss counted. An unmatched or missing box row
  never becomes a zero-minute label: labels exist only for explicit box rows
  classified by the #489 ledger.
* A played participant missing from the captured roster snapshot keeps the
  ``played`` label (positive reconciled evidence wins) and is flagged
  ``missing_from_captured_roster`` instead of being relabelled. The roster
  join uses only the roster object evidenced in the same verified receipt;
  no join is made to any projected/pregame roster, and classification never
  depends on that join.
"""

from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import duckdb

from bil.data.appearance_ledger import load_appearance_evidence
from bil.data.espn_box_crosswalk import MAX_TEAM_MINUTES_ROUNDING_TOL, _verified_object
from bil.data.local_capture import write_immutable_object
from bil.data.mirror_capture import sha256_path

EASTERN = ZoneInfo("America/New_York")

REQUIRED_POSTGAME_KEYS = (
    "bentes_pbp_regular",
    "bentes_lineup_stats_regular",
    "sdv_nba_rosters",
    "sdv_espn_player_box",
    "sdv_espn_team_box",
)
OUTPUT_TABLES = (
    "game_crosswalk",
    "player_crosswalk",
    "player_game_logs",
    "team_game_logs",
)

# Archived #303 v1 pins. Counts alone are not reproduction: outputs and
# required input digests must also match these exact bytes (parquet outputs
# are deterministic across rebuilds; the manifest pin applies to the
# archived directory itself, whose built_utc/path strings a rebuild cannot
# reproduce).
ARCHIVED_303_MANIFEST_SHA256 = "ad2bc94598664a5c592347f5894ffac3a0617b3e7fbd93f8576ff22e27fe5f2d"
ARCHIVED_303_OUTPUT_SHA256: dict[str, str] = {
    "game_crosswalk.parquet": ("3e79a944fa077f452155d22a1e819a4d0efb1e05a22d57df1a32f28fbc63b10c"),
    "player_crosswalk.parquet": (
        "9e2cff531afd7a37646b7341ad7c63b9edb8d74fbb1e5fc886c416c275bb399c"
    ),
    "player_game_logs.parquet": (
        "80fc1dc5c884269dd6fb2fde292cb57c9badcaa5a8a091ef71fab56fb23c1974"
    ),
    "team_game_logs.parquet": ("aa8111192d2c8dfe974fc86bb5f8358612da8fc6f3cabbe62b7ab09dda9b974d"),
}
ARCHIVED_303_INPUT_SHA256: dict[str, str] = {
    "bentes_pbp_regular": ("ad3116168121fb9fb506985fd4612f2487ba43c2839df04f6d2baffcd7c7d3b7"),
    "bentes_lineup_stats_regular": (
        "12b99bfd3dd6dc5b03aee7e659a1a87aa1ec5c3c094d21970a0ff94dc8924770"
    ),
    "sdv_nba_rosters": ("41e327babe2f73c8034d6932501d4e58ba11185398faafccd874ca6f57a1da83"),
    "sdv_espn_player_box": ("f2877a60651bfa3433262782cee1887dbcf03524f87e92f09b625c6fc836ca3a"),
    "sdv_espn_team_box": ("547b784f617921c797b384585181a43525ca66132c376d4b0ab0336e592d1b4e"),
}
# Archived #303 v1 result, recomputed from parquet bytes by
# reproduce_archived_crosswalk(); also the deterministic-replay target.
ARCHIVED_303_EXPECTED: dict[str, Any] = {
    "game_rows": 303,
    "admitted_games": 303,
    "exact_games": 303,
    "overtime_games": 14,
    "overtime_periods_breakdown": {"1": 13, "2": 1},
    "player_log_rows": 6728,
    "team_log_rows": 606,
    "player_crosswalk_rows": 503,
    "exact_player_crosswalk_rows": 503,
}

# Clock sanity windows: wide enough for legitimate delays/weather, narrow enough
# to catch a wrong-game join or corrupt timestamp. They never create a clock.
ACTUAL_TIP_EARLIEST_VS_SCHEDULED = timedelta(minutes=-30)
ACTUAL_TIP_LATEST_VS_SCHEDULED = timedelta(hours=4)
MIN_GAME_DURATION = timedelta(minutes=45)
MAX_GAME_DURATION = timedelta(hours=8)
# Marker-agreement tolerances. Empirically (Dec 2 + Dec 11 receipts) the
# opening jump ball sits within -0.03s..+0.01s of the period-start feed
# marker, and the Game End marker within 0.01s..2.9s after the final
# period-end marker; 1s/10s bounds are generous multiples of that jitter
# that still reject a feed marker contradicted by live action.
TIP_MARKER_TOLERANCE = timedelta(seconds=1)
GAME_END_AGREEMENT_TOLERANCE = timedelta(seconds=10)


class StaleCrosswalkError(ValueError):
    """The crosswalk was built from different capture bytes than the receipt."""


class ArchiveMismatchError(ValueError):
    """Recomputed crosswalk contents differ from the pinned archived result."""


def _json_number(value: Any) -> Any:
    """JSON-safe provenance numbers (DuckDB may return Decimal for DOUBLEs)."""
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    return value.astimezone(UTC).isoformat()


def _as_datetime(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value if value.utcoffset() is not None else None
    text = str(value).strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.utcoffset() is not None else None


def _as_date(value: Any) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def _load_json(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_bytes())
    if not isinstance(data, dict):
        raise ValueError(f"expected JSON object in {path}")
    return data


def _verified_inputs(
    store: Path, capture: Mapping[str, Any], pins: Mapping[str, Any]
) -> dict[str, tuple[Path, str, str | None]]:
    """Hash-verify required capture objects and reject stale crosswalk pins."""
    if capture.get("job") != "postgame_github":
        raise ValueError("expected a postgame_github capture receipt")
    if pins.get("issue") != "#303":
        raise ValueError("expected a #303 crosswalk manifest")
    if capture.get("season_end_year") != pins.get("season_end_year"):
        raise ValueError("capture and crosswalk seasons differ")
    entries: dict[str, Mapping[str, Any]] = {}
    for entry in capture.get("entries", []):
        key = str(entry.get("key", ""))
        if key in entries:
            raise ValueError(f"duplicate capture entry for {key!r}")
        entries[key] = entry
    pinned_inputs = pins.get("inputs") or {}
    verified: dict[str, tuple[Path, str, str | None]] = {}
    for key in REQUIRED_POSTGAME_KEYS:
        pin = pinned_inputs.get(key)
        if not isinstance(pin, Mapping) or not pin.get("sha256"):
            raise ValueError(f"crosswalk manifest does not pin required input {key!r}")
        entry = entries.get(key)
        if entry is None:
            raise StaleCrosswalkError(f"stale crosswalk: capture receipt has no {key!r} entry")
        if str(entry.get("sha256", "")) != str(pin["sha256"]):
            raise StaleCrosswalkError(
                f"stale crosswalk for {key!r}: capture sha256 "
                f"{entry.get('sha256')} != crosswalk pin {pin['sha256']}"
            )
        verified[key] = _verified_object(store, entry)
    return verified


def _verify_outputs(crosswalk: Path, pins: Mapping[str, Any]) -> dict[str, int]:
    outputs = pins.get("outputs") or {}
    counts: dict[str, int] = {}
    with duckdb.connect() as db:
        for table in OUTPUT_TABLES:
            file = crosswalk / f"{table}.parquet"
            pin = outputs.get(file.name)
            if not isinstance(pin, Mapping) or not pin.get("sha256"):
                raise ValueError(f"crosswalk manifest does not pin output {file.name!r}")
            if sha256_path(file) != str(pin["sha256"]):
                raise ArchiveMismatchError(f"crosswalk output checksum mismatch: {file.name}")
            rows = db.execute("select count(*) from read_parquet(?)", [str(file)]).fetchone()
            count = int(rows[0]) if rows else 0
            if "rows" in pin and int(pin["rows"]) != count:
                raise ArchiveMismatchError(
                    f"crosswalk output row count mismatch for {file.name}: "
                    f"manifest {pin['rows']} != parquet {count}"
                )
            counts[table] = count
    return counts


def verify_revision_binding(store: Path, capture_manifest: Path, crosswalk: Path) -> dict[str, Any]:
    """Bind one capture receipt to one crosswalk revision by exact digests."""
    capture = _load_json(capture_manifest)
    pins = _load_json(crosswalk / "crosswalk_manifest.json")
    verified = _verified_inputs(store, capture, pins)
    counts = _verify_outputs(crosswalk, pins)
    return {
        "capture_manifest_sha256": sha256_path(capture_manifest),
        "crosswalk_manifest_sha256": sha256_path(crosswalk / "crosswalk_manifest.json"),
        "capture_job": capture.get("job"),
        "capture_captured_utc": capture.get("captured_utc"),
        "season_end_year": pins.get("season_end_year"),
        "crosswalk_version": pins.get("version"),
        "crosswalk_built_utc": pins.get("built_utc"),
        "inputs": {
            key: {"sha256": digest, "observed_utc": observed}
            for key, (_, digest, observed) in sorted(verified.items())
        },
        "output_rows": counts,
    }


def reproduce_archived_crosswalk(
    crosswalk: Path,
    *,
    expected: Mapping[str, Any] | None = None,
    require_pinned_digests: bool = False,
    require_manifest_pin: bool = False,
) -> dict[str, Any]:
    """Recompute the archived result from parquet bytes and compare to pins.

    With ``require_pinned_digests`` the manifest's required input digests and
    every output parquet SHA-256 must equal the pinned archived bytes (a
    rebuilt Dec 2 crosswalk passes this; a self-consistent lookalike with
    the same counts does not). ``require_manifest_pin`` additionally pins
    the archived ``crosswalk_manifest.json`` bytes themselves and is only
    satisfiable by the archived directory, not a rebuild.
    """
    want: Mapping[str, Any] = ARCHIVED_303_EXPECTED if expected is None else expected
    manifest_path = crosswalk / "crosswalk_manifest.json"
    pins = _load_json(manifest_path)
    _verify_outputs(crosswalk, pins)
    if require_manifest_pin and sha256_path(manifest_path) != ARCHIVED_303_MANIFEST_SHA256:
        raise ArchiveMismatchError(
            "archived crosswalk manifest digest mismatch: "
            f"{sha256_path(manifest_path)} != pinned {ARCHIVED_303_MANIFEST_SHA256}"
        )
    if require_pinned_digests:
        pinned_inputs = pins.get("inputs") or {}
        for key, digest in ARCHIVED_303_INPUT_SHA256.items():
            actual = (pinned_inputs.get(key) or {}).get("sha256")
            if actual != digest:
                raise ArchiveMismatchError(
                    f"archived input digest mismatch for {key}: {actual} != pinned {digest}"
                )
        pinned_outputs = pins.get("outputs") or {}
        for filename, digest in ARCHIVED_303_OUTPUT_SHA256.items():
            actual = (pinned_outputs.get(filename) or {}).get("sha256")
            if actual != digest:
                raise ArchiveMismatchError(
                    f"archived output digest mismatch for {filename}: {actual} != pinned {digest}"
                )
    with duckdb.connect() as db:
        db.read_parquet(str(crosswalk / "game_crosswalk.parquet")).create_view("gx")
        db.read_parquet(str(crosswalk / "player_crosswalk.parquet")).create_view("px")
        exact_games = db.execute("select count(*) from gx where match_status = 'exact'").fetchone()
        admitted = db.execute("select count(*) from gx where admitted").fetchone()
        ot_rows = db.execute(
            "select max_period, count(*) from gx where admitted and max_period > 4 "
            "group by max_period order by max_period"
        ).fetchall()
        exact_players = db.execute(
            "select count(*) from px where match_status = 'exact'"
        ).fetchone()
        game_rows = db.execute("select count(*) from gx").fetchone()
        player_rows = db.execute("select count(*) from px").fetchone()
    breakdown = {str(int(period) - 4): int(n) for period, n in ot_rows}
    computed: dict[str, Any] = {
        "game_rows": int(game_rows[0]) if game_rows else 0,
        "admitted_games": int(admitted[0]) if admitted else 0,
        "exact_games": int(exact_games[0]) if exact_games else 0,
        "overtime_games": sum(breakdown.values()),
        "overtime_periods_breakdown": breakdown,
        "player_crosswalk_rows": int(player_rows[0]) if player_rows else 0,
        "exact_player_crosswalk_rows": int(exact_players[0]) if exact_players else 0,
    }
    with duckdb.connect() as db:
        for table, field in (
            ("player_game_logs", "player_log_rows"),
            ("team_game_logs", "team_log_rows"),
        ):
            row = db.execute(
                "select count(*) from read_parquet(?)",
                [str(crosswalk / f"{table}.parquet")],
            ).fetchone()
            computed[field] = int(row[0]) if row else 0
    mismatches = {
        key: {"expected": want[key], "computed": computed.get(key)}
        for key in want
        if computed.get(key) != want[key]
    }
    if mismatches:
        raise ArchiveMismatchError(f"archived crosswalk reproduction mismatch: {mismatches}")
    return computed


def game_fingerprints(crosswalk: Path) -> dict[str, str]:
    """Per-game content fingerprints (scores, periods, player minutes/points)."""
    _verify_outputs(crosswalk, _load_json(crosswalk / "crosswalk_manifest.json"))
    with duckdb.connect() as db:
        db.read_parquet(str(crosswalk / "game_crosswalk.parquet")).create_view("gx")
        db.read_parquet(str(crosswalk / "player_game_logs.parquet")).create_view("logs")
        games = db.execute(
            "select nba_game_id, espn_home_pts, espn_away_pts, max_period from gx "
            "where nba_game_id is not null order by nba_game_id"
        ).fetchall()
        players = db.execute(
            "select game_id, player_id, team_id, min, pts from logs "
            "order by game_id, player_id, team_id"
        ).fetchall()
    by_game: dict[str, list[list[Any]]] = defaultdict(list)
    for game_id, player_id, team_id, minutes, pts in players:
        by_game[str(game_id)].append([str(player_id), str(team_id), minutes, pts])
    fingerprints: dict[str, str] = {}
    for game_id, home_pts, away_pts, max_period in games:
        payload = json.dumps(
            {
                "home_pts": home_pts,
                "away_pts": away_pts,
                "max_period": max_period,
                "players": by_game.get(str(game_id), []),
            },
            sort_keys=True,
            allow_nan=False,
            default=str,
        ).encode()
        fingerprints[str(game_id)] = sha256(payload).hexdigest()
    return fingerprints


def label_fingerprints(labels: Iterable[Mapping[str, Any]]) -> dict[str, str]:
    """Per-game fingerprints over full appearance labels.

    Covers status, minutes, started flag and printed reason/severity, so a
    DNP-only correction registers as revised — unlike ``game_fingerprints``
    (crosswalk played lines only), retained as the no-prior-receipt basis.
    """
    by_game: dict[str, list[list[Any]]] = defaultdict(list)
    for row in labels:
        minutes = row.get("minutes")
        by_game[str(row["game_id"])].append(
            [
                int(row["player_id"]),
                int(row["team_id"]),
                str(row["status"]),
                float(minutes) if minutes is not None else None,
                row.get("started"),
                row.get("postgame_reason"),
                row.get("postgame_severity"),
            ]
        )
    fingerprints: dict[str, str] = {}
    for game_id, rows in by_game.items():
        payload = json.dumps(
            sorted(rows, key=lambda r: (r[0], r[1])),
            sort_keys=True,
            allow_nan=False,
            default=str,
        ).encode()
        fingerprints[game_id] = sha256(payload).hexdigest()
    return fingerprints


def verify_store_objects(store: Path, digests: Mapping[str, str]) -> dict[str, str]:
    """Verify pinned digests exist as content-addressed objects in ``store``.

    Ties a prior crosswalk to its own captured bytes in the local store
    without requiring a specific receipt manifest path.
    """
    verified: dict[str, str] = {}
    for key, digest in sorted(digests.items()):
        candidates = sorted((store / "objects" / digest[:2]).glob(f"{digest}.*"))
        found = next(
            (p for p in candidates if p.is_file() and sha256_path(p) == digest),
            None,
        )
        if found is None:
            raise ArchiveMismatchError(
                f"pinned object for {key!r} ({digest}) not verified in store {store}"
            )
        verified[key] = str(found.relative_to(store))
    return verified


def pin_game_clocks(
    games: Iterable[Mapping[str, Any]],
    scheduled_by_espn: Mapping[str, Iterable[Any]],
    jump_rows_by_game: Mapping[str, Iterable[Mapping[str, Any]]],
    feed_start_rows_by_game: Mapping[str, Iterable[Mapping[str, Any]]],
    end_rows_by_game: Mapping[str, Iterable[Mapping[str, Any]]],
    final_period_end_rows_by_game: Mapping[str, Iterable[Mapping[str, Any]]],
    *,
    earliest_live_by_game: Mapping[str, Any] | None = None,
    latest_other_by_game: Mapping[str, Any] | None = None,
    pbp_sha256: str,
    espn_box_sha256s: Mapping[str, str],
) -> list[dict[str, Any]]:
    """Pin scheduled/actual/finalized clocks per game; unknowns stay explicit.

    Pure function over already-verified rows. ``jump_rows`` are opening-jump
    candidates (period 1, ``msg_type=10``, ``secs_game=0``),
    ``feed_start_rows`` the period-1 ``msg_type=12`` feed markers,
    ``end_rows`` the ``msg_type=93`` Game End candidates, and
    ``final_period_end_rows`` the final-period ``msg_type=13`` markers.
    ``earliest_live_by_game`` / ``latest_other_by_game`` carry the earliest
    period-1 live-action timestamp and the latest non-Game-End,
    non-derived-marker timestamp per game, used to reject markers
    contradicted by observed live action. Feed markers are reported as
    diagnostics (``feed_start_at`` / ``final_period_end_at``) and never
    substituted for the authoritative clocks.
    """
    pins: list[dict[str, Any]] = []
    for game in games:
        # ESPN-only rows (``missing_bentes``) have no NBA game id: keep them
        # as distinct null-id entries keyed by ESPN id, never the string
        # "None" (which would collide across games downstream).
        raw_id = game.get("nba_game_id")
        game_id = str(raw_id) if raw_id else ""
        espn_id = str(game.get("espn_game_id") or "")
        game_date = _as_date(game.get("game_date"))

        distinct_sched = {
            moment
            for raw in scheduled_by_espn.get(espn_id, ())
            if (moment := _as_datetime(raw)) is not None
        }
        scheduled: datetime | None = None
        scheduled_reason: str | None = None
        if len(distinct_sched) == 1:
            scheduled = next(iter(distinct_sched))
        elif not distinct_sched:
            scheduled_reason = "scheduled_unknown_no_espn_clock"
        else:
            scheduled_reason = "scheduled_conflicting_espn_clocks"

        # Feed-start marker (diagnostic only): unique period-1 Period Start.
        feed_rows = list(feed_start_rows_by_game.get(game_id, ()))
        feed_start: datetime | None = None
        feed_start_reason: str | None = None
        feed_row: Mapping[str, Any] | None = None
        if len(feed_rows) != 1:
            feed_start_reason = (
                "period_start_marker_missing" if not feed_rows else "period_start_marker_multiple"
            )
        elif (moment := _as_datetime(feed_rows[0].get("time_actual"))) is None:
            feed_start_reason = "feed_start_time_missing_or_naive"
        else:
            feed_start = moment
            feed_row = feed_rows[0]

        jump_rows = list(jump_rows_by_game.get(game_id, ()))
        actual: datetime | None = None
        actual_reason: str | None = None
        tip_provenance: dict[str, Any] | None = None
        earliest_live = _as_datetime((earliest_live_by_game or {}).get(game_id))
        if len(jump_rows) != 1:
            actual_reason = (
                "opening_jump_ball_missing" if not jump_rows else "opening_jump_ball_multiple"
            )
        else:
            candidate = _as_datetime(jump_rows[0].get("time_actual"))
            if candidate is None:
                actual_reason = "pbp_time_actual_missing_or_naive"
            elif feed_start_reason is not None:
                actual_reason = f"feed_start_untrusted:{feed_start_reason}"
            elif feed_start is not None and candidate < feed_start - TIP_MARKER_TOLERANCE:
                actual_reason = "jump_ball_before_period_start_marker"
            elif feed_start is not None and candidate > feed_start + TIP_MARKER_TOLERANCE:
                actual_reason = "jump_ball_period_start_gap_too_large"
            elif earliest_live is not None and earliest_live < candidate - TIP_MARKER_TOLERANCE:
                actual_reason = "live_action_before_jump_ball"
            elif scheduled is not None and candidate < scheduled + ACTUAL_TIP_EARLIEST_VS_SCHEDULED:
                actual_reason = "actual_tip_implausibly_before_scheduled"
            elif scheduled is not None and candidate > scheduled + ACTUAL_TIP_LATEST_VS_SCHEDULED:
                actual_reason = "actual_tip_implausibly_after_scheduled"
            elif (
                scheduled is None
                and game_date is not None
                and candidate.astimezone(EASTERN).date() != game_date
            ):
                actual_reason = "actual_tip_et_date_mismatch"
            else:
                actual = candidate
                tip_provenance = {
                    "source_key": "bentes_pbp_regular",
                    "sha256": pbp_sha256,
                    "field": "time_actual",
                    "basis": "opening_jump_ball_corroborated_by_feed_start_marker",
                    "msg_type": 10,
                    "period": 1,
                    "event_num": _json_number(jump_rows[0].get("event_num")),
                    "feed_start_marker": {
                        "msg_type": 12,
                        "event_num": _json_number((feed_row or {}).get("event_num")),
                        "time_actual": _iso(feed_start),
                    },
                    "jump_minus_feed_start_seconds": (
                        (candidate - feed_start).total_seconds() if feed_start else None
                    ),
                }

        # Final period-end marker (diagnostic/corroboration only).
        pe_rows = list(final_period_end_rows_by_game.get(game_id, ()))
        final_period_end: datetime | None = None
        pe_reason: str | None = None
        pe_row: Mapping[str, Any] | None = None
        if len(pe_rows) != 1:
            pe_reason = (
                "final_period_end_marker_missing"
                if not pe_rows
                else "final_period_end_marker_multiple"
            )
        elif (moment := _as_datetime(pe_rows[0].get("time_actual"))) is None:
            pe_reason = "final_period_end_time_missing_or_naive"
        else:
            final_period_end = moment
            pe_row = pe_rows[0]

        end_rows = list(end_rows_by_game.get(game_id, ()))
        finalized: datetime | None = None
        finalized_reason: str | None = None
        end_provenance: dict[str, Any] | None = None
        latest_other = _as_datetime((latest_other_by_game or {}).get(game_id))
        game_max_period = game.get("max_period")
        if len(end_rows) != 1:
            finalized_reason = (
                "game_end_event_missing" if not end_rows else "pbp_multiple_game_end_events"
            )
        else:
            candidate = _as_datetime(end_rows[0].get("time_actual"))
            if candidate is None:
                finalized_reason = "pbp_time_actual_missing_or_naive"
            elif (
                game_max_period is not None
                and end_rows[0].get("period") is not None
                and int(float(end_rows[0]["period"])) != int(game_max_period)
            ):
                finalized_reason = "game_end_marker_wrong_period"
            elif pe_reason is not None:
                finalized_reason = f"final_period_end_untrusted:{pe_reason}"
            elif final_period_end is not None and not (
                -TIP_MARKER_TOLERANCE
                <= candidate - final_period_end
                <= GAME_END_AGREEMENT_TOLERANCE
            ):
                finalized_reason = "game_end_marker_disagrees_with_final_period_end"
            elif latest_other is not None and latest_other > candidate + TIP_MARKER_TOLERANCE:
                finalized_reason = "events_after_game_end_marker"
            elif actual is not None and candidate <= actual:
                finalized_reason = "game_end_not_after_actual_tip"
            elif actual is not None and not (
                MIN_GAME_DURATION <= candidate - actual <= MAX_GAME_DURATION
            ):
                finalized_reason = "game_duration_implausible"
            elif game_date is not None and candidate.astimezone(EASTERN).date() not in (
                game_date,
                game_date + timedelta(days=1),
            ):
                finalized_reason = "game_end_et_date_mismatch"
            else:
                finalized = candidate
                end_provenance = {
                    "source_key": "bentes_pbp_regular",
                    "sha256": pbp_sha256,
                    "field": "time_actual",
                    "basis": ("game_end_marker_corroborated_by_final_period_end"),
                    "msg_type": 93,
                    "period": _json_number(end_rows[0].get("period")),
                    "event_num": _json_number(end_rows[0].get("event_num")),
                    "final_period_end_marker": {
                        "msg_type": 13,
                        "event_num": _json_number((pe_row or {}).get("event_num")),
                        "time_actual": _iso(final_period_end),
                    },
                    "game_end_minus_period_end_seconds": (
                        (candidate - final_period_end).total_seconds() if final_period_end else None
                    ),
                }

        pins.append(
            {
                "game_id": game_id or None,
                "espn_game_id": espn_id or None,
                "game_date": game_date.isoformat() if game_date else None,
                "scheduled_tip_at": _iso(scheduled),
                "scheduled_tip_reason": scheduled_reason,
                "scheduled_tip_provenance": (
                    {
                        "source_keys": sorted(espn_box_sha256s),
                        "sha256s": dict(sorted(espn_box_sha256s.items())),
                        "field": "game_date_time",
                        "basis": "scheduled_never_substituted_for_actual",
                    }
                    if scheduled is not None
                    else None
                ),
                "feed_start_at": _iso(feed_start),
                "feed_start_reason": feed_start_reason,
                "actual_tip_at": _iso(actual),
                "actual_tip_reason": actual_reason,
                "actual_tip_provenance": tip_provenance,
                "final_period_end_at": _iso(final_period_end),
                "final_period_end_reason": pe_reason,
                "finalized_at": _iso(finalized),
                "finalized_reason": finalized_reason,
                "finalized_provenance": end_provenance,
            }
        )
    pins.sort(key=lambda row: (str(row["game_id"] or ""), str(row["espn_game_id"] or "")))
    return pins


def reconcile_games(
    game_rows: Iterable[Mapping[str, Any]],
    team_log_rows: Iterable[Mapping[str, Any]],
    label_rows: Iterable[Mapping[str, Any]],
    *,
    current_fingerprints: Mapping[str, str] | None = None,
    prior_fingerprints: Mapping[str, str] | None = None,
    minutes_tol: float = MAX_TEAM_MINUTES_ROUNDING_TOL,
) -> list[dict[str, Any]]:
    """Recompute score/minute admission per game; first failing reason wins.

    Games the #303 builder did not admit stay quarantined with their builder
    status. Admitted games additionally must pass recomputed final scores,
    expected team minutes including overtime (from both the crosswalk ESPN
    sums and the emitted played-label sums), and builder conflict counts.
    """
    team_pts: dict[tuple[str, str], Any] = {}
    for row in team_log_rows:
        team_pts[(str(row["game_id"]), str(row["team_id"]))] = row.get("pts")
    label_minutes: dict[tuple[str, str], float] = defaultdict(float)
    for row in label_rows:
        if row.get("status") == "played" and row.get("minutes") is not None:
            label_minutes[(str(row["game_id"]), str(row["team_id"]))] += float(row["minutes"])

    reconciled: list[dict[str, Any]] = []
    for game in game_rows:
        game_id = str(game.get("nba_game_id") or "")
        home_id = str(game.get("home_team_id") or "")
        away_id = str(game.get("away_team_id") or "")
        max_period = game.get("max_period")
        game_length = game.get("game_length_min")
        if game_length is None and max_period is not None:
            game_length = 48.0 + 5.0 * max(0, int(max_period) - 4)
        expected_minutes = 5.0 * float(game_length) if game_length is not None else None
        home_label = label_minutes.get((game_id, home_id))
        away_label = label_minutes.get((game_id, away_id))

        reason: str | None = None
        if not game_id:
            reason = "missing_nba_game_id"
        elif not game.get("admitted") or game.get("match_status") != "exact":
            reason = f"builder_not_admitted:{game.get('match_status')}"
        elif (
            game.get("bentes_home_pts") != game.get("espn_home_pts")
            or game.get("bentes_away_pts") != game.get("espn_away_pts")
            or team_pts.get((game_id, home_id)) != game.get("espn_home_pts")
            or team_pts.get((game_id, away_id)) != game.get("espn_away_pts")
        ):
            reason = "score_conflict_recomputed"
        elif (
            int(game.get("box_total_mismatches") or 0) > 0
            or int(game.get("unresolved_played_rows") or 0) > 0
        ):
            reason = "builder_conflict_counts_present"
        elif expected_minutes is None:
            reason = "missing_expected_team_minutes"
        elif (
            game.get("espn_home_player_min_sum") is None
            or game.get("espn_away_player_min_sum") is None
            or abs(float(game["espn_home_player_min_sum"]) - expected_minutes) > minutes_tol
            or abs(float(game["espn_away_player_min_sum"]) - expected_minutes) > minutes_tol
            or home_label is None
            or away_label is None
            or abs(home_label - expected_minutes) > minutes_tol
            or abs(away_label - expected_minutes) > minutes_tol
        ):
            reason = "minutes_conflict_recomputed"

        current_fp = (current_fingerprints or {}).get(game_id)
        prior_fp = (prior_fingerprints or {}).get(game_id) if prior_fingerprints else None
        reconciled.append(
            {
                "game_id": game_id or None,
                "espn_game_id": game.get("espn_game_id"),
                "disposition": "quarantined" if reason else "matched",
                "reason": reason,
                "builder_match_status": game.get("match_status"),
                "builder_admitted": bool(game.get("admitted")),
                "home_final": game.get("espn_home_pts") if reason is None else None,
                "away_final": game.get("espn_away_pts") if reason is None else None,
                "max_period": int(max_period) if max_period is not None else None,
                "game_length_min": float(game_length) if game_length is not None else None,
                "expected_team_minutes": expected_minutes,
                "home_label_minutes": home_label,
                "away_label_minutes": away_label,
                "new_vs_prior": (
                    None
                    if prior_fingerprints is None or not game_id
                    else game_id not in prior_fingerprints
                ),
                "revised_vs_prior": (
                    None
                    if prior_fingerprints is None or current_fp is None or prior_fp is None
                    else current_fp != prior_fp
                ),
            }
        )
    reconciled.sort(key=lambda row: str(row["game_id"]))
    return reconciled


def _rows(cursor: Any) -> list[dict[str, Any]]:
    columns = [column[0] for column in cursor.description]
    return [dict(zip(columns, row, strict=True)) for row in cursor.fetchall()]


def strict_grading_assessment(
    game: Mapping[str, Any], clock: Mapping[str, Any] | None
) -> tuple[bool, list[str]]:
    """Explicit strict-grading eligibility for one game.

    Eligible only when the game is matched (reconciled) and both verified
    clocks are pinned. A known scheduled tip never rescues an unknown
    actual tip. Retrospective labels are emitted regardless — eligibility
    is a grading gate carried on the ``games`` row, not a label filter.
    """
    reasons: list[str] = []
    if game.get("disposition") != "matched":
        reasons.append(f"game_quarantined:{game.get('reason')}")
    if clock is None:
        reasons.append("clock_row_missing")
    else:
        if clock.get("actual_tip_at") is None:
            reasons.append(f"unknown_actual_tip:{clock.get('actual_tip_reason') or 'unknown'}")
        if clock.get("finalized_at") is None:
            reasons.append(f"unknown_finalized:{clock.get('finalized_reason') or 'unknown'}")
    return (not reasons, reasons)


def content_hash(payload: Mapping[str, Any]) -> str:
    """Clock-independent content hash of a label payload.

    Canonical JSON of the payload with every label's ``available_at``
    removed. ``available_at`` itself is true availability evidence
    (max of receipt observation and crosswalk ``built_utc``, per #489) and
    is retained verbatim in the labels — this hash never overrides it; it
    only makes replay verifiable from scratch, where a rebuilt crosswalk
    necessarily carries a new ``built_utc`` (hence new ``available_at``
    values and a new pinned-run payload hash) over identical content.
    """
    stripped = {
        "labels": [
            {k: v for k, v in row.items() if k != "available_at"}
            for row in payload.get("labels", [])
        ],
        "clocks": payload.get("clocks", []),
        "games": payload.get("games", []),
    }
    body = (json.dumps(stripped, sort_keys=True, allow_nan=False) + "\n").encode()
    return sha256(body).hexdigest()


def build_postgame_labels(
    store: Path,
    capture_manifest: Path,
    crosswalk: Path,
    *,
    prior_crosswalk: Path | None = None,
    prior_fingerprints_override: Mapping[str, str] | None = None,
    projected_roster: Mapping[str, Mapping[str, Iterable[Any]]] | None = None,
    minutes_tol: float = MAX_TEAM_MINUTES_ROUNDING_TOL,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Verify one receipt+revision and emit clock-pinned, reconciled labels.

    Returns ``(payload, summary)`` where payload holds ``labels`` (matched
    games only — retrospective labels, kept regardless of clock pinning),
    ``clocks`` (every crosswalk game) and ``games`` (dispositions with
    explicit ``strict_grading_eligible`` flags/reasons). Labels of
    recompute-quarantined games are withheld and counted in
    ``summary["withheld_label_rows"]``; box rows in builder-rejected games
    never reach the ledger and are counted separately in
    ``summary["builder_rejected_box_rows"]``. ``projected_roster`` is an
    explicitly evidenced game→team→player-ids mapping (e.g. loaded from a
    pregame roster fixture); where no roster is evidenced for a label's
    game/team the projected flag is ``None``, never guessed.
    """
    capture = _load_json(capture_manifest)
    pins = _load_json(crosswalk / "crosswalk_manifest.json")
    verified = _verified_inputs(store, capture, pins)
    binding = verify_revision_binding(store, capture_manifest, crosswalk)
    candidate_labels, ledger_summary = load_appearance_evidence(store, capture_manifest, crosswalk)

    pbp_path, pbp_sha, _ = verified["bentes_pbp_regular"]
    pbox_path, pbox_sha, _ = verified["sdv_espn_player_box"]
    tbox_path, tbox_sha, _ = verified["sdv_espn_team_box"]
    roster_path, roster_sha, _ = verified["sdv_nba_rosters"]

    with duckdb.connect() as db:
        db.read_parquet(str(crosswalk / "game_crosswalk.parquet")).create_view("gx")
        db.read_parquet(str(crosswalk / "team_game_logs.parquet")).create_view("tg")
        db.read_parquet(str(crosswalk / "player_crosswalk.parquet")).create_view("px")
        game_rows = _rows(db.execute("select * from gx"))
        team_rows = _rows(db.execute("select * from tg"))
        player_status_counts = {
            str(status): int(n)
            for status, n in db.execute(
                "select match_status, count(*) from px group by match_status"
            ).fetchall()
        }
        # Scheduled clocks: every distinct ESPN box game_date_time per event.
        scheduled_rows = db.execute(
            "select game_id::varchar as espn_game_id, game_date_time from read_parquet(?) "
            "where season_type = 2 union all "
            "select game_id::varchar, game_date_time from read_parquet(?) "
            "where season_type = 2",
            [str(pbox_path), str(tbox_path)],
        ).fetchall()
        captured = {
            str(row[0])
            for row in db.execute(
                "select distinct game_id from read_parquet(?) where season_type = 2",
                [str(tbox_path)],
            ).fetchall()
        }
        feed_rows_raw = _rows(
            db.execute(
                "select game_id, event_num, time_actual from read_parquet(?) "
                "where period = 1 and msg_type = 12",
                [str(pbp_path)],
            )
        )
        jump_rows_raw = _rows(
            db.execute(
                "select game_id, event_num, period, time_actual from read_parquet(?) "
                "where period = 1 and msg_type = 10 and coalesce(secs_game, -1) = 0",
                [str(pbp_path)],
            )
        )
        end_rows_raw = _rows(
            db.execute(
                "select game_id, event_num, period, time_actual from read_parquet(?) "
                "where msg_type = 93",
                [str(pbp_path)],
            )
        )
        final_pe_rows_raw = _rows(
            db.execute(
                "with mx as (select game_id, max(period) as mp from read_parquet(?) "
                "group by game_id) "
                "select p.game_id, p.event_num, p.period, p.time_actual "
                "from read_parquet(?) p join mx using (game_id) "
                "where p.msg_type = 13 and p.period = mx.mp",
                [str(pbp_path), str(pbp_path)],
            )
        )
        earliest_live = {
            str(row[0]): row[1]
            for row in db.execute(
                "select game_id, min(time_actual) from read_parquet(?) "
                "where period = 1 and coalesce(secs_game, 0) > 0 "
                "and msg_type not in (10, 12) group by game_id",
                [str(pbp_path)],
            ).fetchall()
        }
        latest_other = {
            str(row[0]): row[1]
            for row in db.execute(
                "select game_id, max(time_actual) from read_parquet(?) "
                "where msg_type not in (93, 99) group by game_id",
                [str(pbp_path)],
            ).fetchall()
        }
        roster_rows = db.execute(
            "select player_id, team_id from read_parquet(?)", [str(roster_path)]
        ).fetchall()
        builder_rejected_box_rows = db.execute(
            "select count(*) from read_parquet(?) b join gx g "
            "on b.game_id::varchar = g.espn_game_id "
            "where b.season_type = 2 "
            "and (g.admitted is not true or g.match_status is distinct from 'exact')",
            [str(pbox_path)],
        ).fetchone()
        box_athlete_status = {
            str(status): int(n)
            for status, n in db.execute(
                "select coalesce(px.match_status, 'unmapped'), count(distinct b.athlete_id) "
                "from read_parquet(?) b left join px "
                "on b.athlete_id::varchar = px.espn_athlete_id "
                "where b.season_type = 2 group by 1",
                [str(pbox_path)],
            ).fetchall()
        }
    roster_pairs = {(str(pid), str(tid)) for pid, tid in roster_rows}
    projected_sets: dict[str, dict[str, set[str]]] | None = None
    if projected_roster is not None:
        projected_sets = {
            str(game_id): {
                str(team_id): {str(pid) for pid in player_ids}
                for team_id, player_ids in teams.items()
            }
            for game_id, teams in projected_roster.items()
        }

    scheduled_by_espn: dict[str, list[Any]] = defaultdict(list)
    for espn_id, moment in scheduled_rows:
        scheduled_by_espn[str(espn_id)].append(moment)
    feed_by_game: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for row in feed_rows_raw:
        feed_by_game[str(row["game_id"])].append(row)
    jumps_by_game: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for row in jump_rows_raw:
        jumps_by_game[str(row["game_id"])].append(row)
    ends_by_game: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for row in end_rows_raw:
        ends_by_game[str(row["game_id"])].append(row)
    final_pe_by_game: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for row in final_pe_rows_raw:
        final_pe_by_game[str(row["game_id"])].append(row)

    clocks = pin_game_clocks(
        game_rows,
        scheduled_by_espn,
        jumps_by_game,
        feed_by_game,
        ends_by_game,
        final_pe_by_game,
        earliest_live_by_game=earliest_live,
        latest_other_by_game=latest_other,
        pbp_sha256=pbp_sha,
        espn_box_sha256s={
            "sdv_espn_player_box": pbox_sha,
            "sdv_espn_team_box": tbox_sha,
        },
    )
    if prior_fingerprints_override is not None:
        # Same-basis comparison: current fingerprints over candidate labels.
        current_fingerprints = label_fingerprints(candidate_labels)
        prior_fingerprints: Mapping[str, str] | None = prior_fingerprints_override
        prior_fingerprint_basis = "supplied_appearance_labels"
    elif prior_crosswalk is not None:
        current_fingerprints = game_fingerprints(crosswalk)
        prior_fingerprints = game_fingerprints(prior_crosswalk)
        prior_fingerprint_basis = "crosswalk_played_lines_only"
    else:
        current_fingerprints = game_fingerprints(crosswalk)
        prior_fingerprints = None
        prior_fingerprint_basis = None
    games = reconcile_games(
        game_rows,
        team_rows,
        candidate_labels,
        current_fingerprints=current_fingerprints,
        prior_fingerprints=prior_fingerprints,
        minutes_tol=minutes_tol,
    )
    for game in games:
        game["captured"] = str(game.get("espn_game_id") or "") in captured

    matched_ids = {str(g["game_id"]) for g in games if g["disposition"] == "matched"}
    labels: list[dict[str, Any]] = []
    withheld = 0
    for row in candidate_labels:
        if str(row["game_id"]) not in matched_ids:
            withheld += 1
            continue
        enriched = dict(row)
        if enriched.get("minutes") is not None:
            enriched["minutes"] = float(enriched["minutes"])
        enriched["missing_from_captured_roster"] = (
            str(row["player_id"]),
            str(row["team_id"]),
        ) not in roster_pairs
        if projected_sets is None:
            enriched["missing_from_projected_roster"] = None
        else:
            projected_team = projected_sets.get(str(row["game_id"]), {}).get(str(row["team_id"]))
            enriched["missing_from_projected_roster"] = (
                None if projected_team is None else str(row["player_id"]) not in projected_team
            )
        labels.append(enriched)
    labels.sort(key=lambda r: (str(r["game_id"]), int(r["player_id"]), int(r["team_id"])))

    clock_by_game = {str(c["game_id"]): c for c in clocks if c["game_id"]}
    games_with_clocks: list[dict[str, Any]] = []
    for game in games:
        clock = clock_by_game.get(str(game["game_id"]))
        eligible, strict_reasons = strict_grading_assessment(game, clock)
        games_with_clocks.append(
            {
                **game,
                "actual_tip_at": clock.get("actual_tip_at") if clock else None,
                "finalized_at": clock.get("finalized_at") if clock else None,
                "strict_grading_eligible": eligible,
                "strict_grading_reasons": strict_reasons,
            }
        )

    def _reason_counts(key: str, rows: Sequence[Mapping[str, Any]]) -> dict[str, int]:
        return dict(sorted(Counter(str(r.get(key)) for r in rows if r.get(key)).items()))

    matched = [g for g in games if g["disposition"] == "matched"]
    quarantined = [g for g in games if g["disposition"] == "quarantined"]
    summary: dict[str, Any] = {
        "schema_version": 1,
        "issue": "#538",
        "binding": binding,
        "ledger_summary": ledger_summary,
        # "Scheduled" here is the builder's scheduled universe: the union of
        # Bentes and ESPN game keys in the crosswalk. Games absent from both
        # feeds cannot appear in a postgame receipt and are not counted.
        "scheduled_games": len(game_rows),
        "scheduled_games_definition": (
            "crosswalk universe (union of Bentes and ESPN keys); "
            "games absent from both feeds are unobservable in this receipt"
        ),
        "crosswalk_games": len(game_rows),
        "captured_games": len(captured),
        "matched_games": len(matched),
        "quarantined_games": len(quarantined),
        "quarantine_reasons": dict(sorted(Counter(str(g["reason"]) for g in quarantined).items())),
        "revised_games": sum(1 for g in games if g.get("revised_vs_prior") is True),
        "new_games_vs_prior": (
            None
            if prior_fingerprints is None
            else sum(1 for g in matched if g.get("new_vs_prior") is True)
        ),
        "prior_crosswalk_manifest_sha256": (
            sha256_path(prior_crosswalk / "crosswalk_manifest.json")
            if prior_crosswalk is not None
            else None
        ),
        "prior_fingerprint_basis": prior_fingerprint_basis,
        "strict_grading_eligible_games": sum(
            1 for g in games_with_clocks if g["strict_grading_eligible"]
        ),
        "withheld_from_strict_grading_games": sum(
            1 for g in games_with_clocks if not g["strict_grading_eligible"]
        ),
        "strict_grading_reason_counts": dict(
            sorted(
                Counter(
                    reason for g in games_with_clocks for reason in g["strict_grading_reasons"]
                ).items()
            )
        ),
        "unknown_actual_tip_games": sum(1 for c in clocks if c["actual_tip_at"] is None),
        "unknown_finalized_games": sum(1 for c in clocks if c["finalized_at"] is None),
        "unknown_scheduled_tip_games": sum(1 for c in clocks if c["scheduled_tip_at"] is None),
        "unknown_feed_start_games": sum(1 for c in clocks if c["feed_start_at"] is None),
        "unknown_final_period_end_games": sum(
            1 for c in clocks if c["final_period_end_at"] is None
        ),
        "actual_tip_reason_counts": _reason_counts("actual_tip_reason", clocks),
        "finalized_reason_counts": _reason_counts("finalized_reason", clocks),
        "scheduled_tip_reason_counts": _reason_counts("scheduled_tip_reason", clocks),
        "feed_start_reason_counts": _reason_counts("feed_start_reason", clocks),
        "final_period_end_reason_counts": _reason_counts("final_period_end_reason", clocks),
        "overtime_matched_games": sum(1 for g in matched if (g.get("max_period") or 0) > 4),
        "label_status_counts": dict(sorted(Counter(str(r["status"]) for r in labels).items())),
        "withheld_label_rows": withheld,
        "builder_rejected_box_rows": int(builder_rejected_box_rows[0])
        if builder_rejected_box_rows
        else 0,
        "box_athletes_by_crosswalk_status": box_athlete_status,
        "ambiguous_identity_athletes": sum(
            player_status_counts.get(status, 0)
            for status in ("ambiguous", "conflicting", "unresolved")
        ),
        "player_crosswalk_status_counts": player_status_counts,
        "projected_roster_evidenced_labels": sum(
            1 for r in labels if r["missing_from_projected_roster"] is not None
        ),
        "played_missing_from_projected_roster": (
            None
            if projected_sets is None
            else sum(
                1
                for r in labels
                if r["status"] == "played" and r["missing_from_projected_roster"] is True
            )
        ),
        "nonparticipant_missing_from_projected_roster": (
            None
            if projected_sets is None
            else sum(
                1
                for r in labels
                if r["status"] != "played" and r["missing_from_projected_roster"] is True
            )
        ),
        "played_missing_from_captured_roster": sum(
            1 for r in labels if r["status"] == "played" and r["missing_from_captured_roster"]
        ),
        "nonparticipant_missing_from_captured_roster": sum(
            1 for r in labels if r["status"] != "played" and r["missing_from_captured_roster"]
        ),
        "coverage_loss_quarantined_over_captured": (
            len(quarantined) / len(captured) if captured else None
        ),
        "clock_source_sha256": {"bentes_pbp_regular": pbp_sha, "sdv_nba_rosters": roster_sha},
    }
    payload = {"labels": labels, "clocks": clocks, "games": games_with_clocks}
    # Clock-independent replay hash (see content_hash): reproducible from
    # scratch even though a rebuilt crosswalk's built_utc changes every
    # label's available_at and therefore the pinned-run payload hash.
    summary["content_sha256"] = content_hash(payload)
    return payload, summary


def _load_projected_roster(path: Path) -> dict[str, dict[str, list[Any]]]:
    data = json.loads(path.read_bytes())
    if not isinstance(data, dict):
        raise ValueError("projected roster file must be a JSON object keyed by game_id")
    roster: dict[str, dict[str, list[Any]]] = {}
    for game_id, teams in data.items():
        if not isinstance(teams, dict):
            raise ValueError(f"projected roster for game {game_id!r} must map team_id to players")
        roster[str(game_id)] = {
            str(team_id): list(player_ids) for team_id, player_ids in teams.items()
        }
    return roster


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("store", type=Path)
    parser.add_argument("postgame_manifest", type=Path)
    parser.add_argument("crosswalk", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--prior-crosswalk", type=Path, default=None)
    parser.add_argument("--prior-receipt", type=Path, default=None)
    parser.add_argument("--require-archived-prior", action="store_true")
    parser.add_argument("--projected-roster", type=Path, default=None)
    parser.add_argument("--reproduce-archived-303", action="store_true")
    parser.add_argument("--reproduce-pinned-digests", action="store_true")
    args = parser.parse_args(argv)

    if args.require_archived_prior and args.prior_crosswalk is None:
        parser.error("--require-archived-prior requires --prior-crosswalk")
    if args.reproduce_pinned_digests:
        # A rebuild of the archived capture: pinned input/output digests and
        # counts must match, even though built_utc/path strings (hence the
        # manifest digest) necessarily differ from the archived directory.
        reproduce_archived_crosswalk(args.crosswalk, require_pinned_digests=True)
    if args.reproduce_archived_303:
        # Archived directory itself: counts + pinned digests + manifest pin.
        reproduce_archived_crosswalk(
            args.crosswalk, require_pinned_digests=True, require_manifest_pin=True
        )
    prior_fingerprints_override: dict[str, str] | None = None
    if args.prior_crosswalk is not None and args.require_archived_prior:
        # Real-refresh gate: the prior revision must reproduce the archived
        # #303 bytes (counts, input digests, output digests) and its pinned
        # inputs must verify as store objects, before any newer receipt is
        # processed.
        reproduce_archived_crosswalk(args.prior_crosswalk, require_pinned_digests=True)
        verify_store_objects(args.store, ARCHIVED_303_INPUT_SHA256)
    if args.prior_receipt is not None:
        if args.prior_crosswalk is None:
            parser.error("--prior-receipt requires --prior-crosswalk")
        # Tie the prior revision to its own receipt by exact bytes, and
        # fingerprint its full appearance labels (DNP-inclusive basis).
        verify_revision_binding(args.store, args.prior_receipt, args.prior_crosswalk)
        prior_labels, _ = load_appearance_evidence(
            args.store, args.prior_receipt, args.prior_crosswalk
        )
        prior_fingerprints_override = label_fingerprints(prior_labels)
    projected_roster = (
        _load_projected_roster(args.projected_roster) if args.projected_roster is not None else None
    )
    payload, summary = build_postgame_labels(
        args.store,
        args.postgame_manifest,
        args.crosswalk,
        prior_crosswalk=args.prior_crosswalk,
        prior_fingerprints_override=prior_fingerprints_override,
        projected_roster=projected_roster,
    )
    args.output.mkdir(parents=True, exist_ok=False)
    body = (json.dumps(payload, sort_keys=True, allow_nan=False) + "\n").encode()
    digest, path, _ = write_immutable_object(args.output, body, ext="json")
    summary["labels_object_sha256"] = digest
    summary["labels_object"] = str(path.relative_to(args.output))
    manifest = args.output / "manifest.json"
    manifest.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    manifest.chmod(0o444)
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
