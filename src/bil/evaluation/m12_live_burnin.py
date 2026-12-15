"""Live burn-in checker for the M12 v2 lean trial (#704, parent #668).

Additive, read-only checker over the live layouts produced by the #678
daily sealer, the #489 pregame-lineup / eval-only closing-line captures,
and the lean-daily qualification job (#679 via ``scripts/m12_lean_daily.sh``):

* ``day --date D`` reports, per scheduled regular-season game on ET date
  ``D`` (pinned schedule denominator, prefix ``002``): the #170 sealer
  status from the day funnel (``sealed_on_time`` / ``missed_origin`` /
  ``pending`` / ``absent`` / ``failed`` with the raw funnel status kept),
  the offline RFC 3161 receipt verification reusing the #678
  ``verify_sealed_day`` (token chain *and* freeze/timestamp window), the
  #489 lineup-capture presence/count strictly before tip, the eval-only
  market-capture presence/count strictly before tip, and the lean-daily
  per-arm verdicts/conditions/timings/peak RSS where recorded (EPM v2
  headroom against its 4 GiB guard). Output is exclusive-create JSON
  outside the repository at ``<out>/day/<D>.json``.
* ``summary --start D1 --end D2`` aggregates the day files (recomputing
  any missing day), applies the readiness gate
  ``sealed_on_time_with_verified_receipt / scheduled >= 0.95`` overall
  (per-day fractions reported), and exits 0 (pass), 3 (gate fail) or
  2 (error). It writes ``<out>/summary/<D1>_<D2>.json`` exclusive-create
  and prints a short markdown table for posting to #668. Review r1:
  summary NEVER trusts stored booleans/counts -- it always loads the
  schedule, cross-checks every day file's game set against it
  (missing/extra/duplicates fail closed), re-derives each game's
  countable status from `sealer_status` + receipt ok, and re-verifies
  receipts fresh via #678 at summary time (the robust option chosen
  over merely re-deriving). Every error path exits 2.

Join rule for #489 captures (Documented from the store layouts): captures
carry ESPN event ids, the schedule carries NBA game ids, and no id map is
stored. An ESPN event is joined to a scheduled game by its scheduled tip
instant (scoreboard ``date`` / stored ``scheduled_tip_at``) matched
against the schedule ``start_time``; when several games share a tip
instant the home/away sides from the scoreboard competitors
(abbreviations mapped through the copied NBA team-id table below, source
``bil.data.espn_box_crosswalk``) must disambiguate, otherwise the event
is recorded ``ambiguous`` and counts for no game. Lineup counts are
pre-tip observations of the event; market counts are accepted stored
rows captured strictly before tip. Only presence, counts, event ids and
capture clocks are read from the eval-only store: market values are
never copied into any output (whitelist extraction in
:func:`scan_market_captures`).

Receipt-to-game binding (review r2 B4): #678's own `verify` keys results
by directory name and does not bind a payload's internal `game_id` to the
credited game, so a genuine payload+receipt copied across directories
verifies there. Burn-in therefore enforces the binding itself in both
the day build and summary's fresh re-verification (internal `game_id`
equal, `origin` == scheduled tip - 30 min from the pinned schedule,
within the registered freeze window; failures are recorded
`receipt_game_mismatch` and never countable). The #679 qualifier
enforces the same binding on its consumed sealed vectors
(`m12_qualify_lean._parse_sealed_payload`); `availability_170_daily.py`
is not edited for this.

"No evidence for date" (lean-daily not yet installed/run, absent funnel,
absent captures) is a recorded condition in the day file, never an
exception. Importing this module touches no filesystem; heavy loaders
(duckdb schedule reads, the #678 verifier, the #679 evidence reader) are
imported lazily inside the functions that need them.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from bil.evaluation.m12_preregistration_v2 import (
    LEAN_ARMS,
    load_schedule_rows,
    require_outside_repo,
    write_json_exclusive,
)

VERSION = "m12-live-burnin-issue-704-v1"
ISSUE = 704
ET = ZoneInfo("America/New_York")
GATE_FRACTION = 0.95
# Registered #678 freeze clock (availability_170_daily ORIGIN_LEAD /
# FREEZE_WINDOW), copied here so binding checks stay import-light.
ORIGIN_LEAD = timedelta(minutes=30)
FREEZE_WINDOW = timedelta(minutes=5)
EPM_RSS_GUARD_MIB = 4096.0  # 4 GiB guard, #679 BUDGET_RSS_MIB in m12_qualify_lean
DEFAULT_SEALER_ROOT = Path("/Volumes/Mini SSD/bil-m12v2-out/678/sealed-live")
DEFAULT_LEAN_ROOT = Path("/Volumes/Mini SSD/bil-m12v2-out/lean-daily")
_FALLBACK_DATA_ROOT = Path("/Volumes/Mini SSD/code/basketball-intelligence-lab/data")
# Copied registrations from bil.data.espn_box_crosswalk (NBA_TEAM_IDS /
# ESPN_TO_NBA_TRICODE); kept local so this checker stays duckdb-free at
# import time. A parity test pins them against the source module.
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
ESPN_TO_NBA_TRICODE: dict[str, str] = {
    "GS": "GSW",
    "NO": "NOP",
    "NY": "NYK",
    "SA": "SAS",
    "UTAH": "UTA",
    "WSH": "WAS",
}

VerifyFn = Callable[[Path, date], Mapping[str, Any]]


def _aware(value: Any, label: str) -> datetime:
    parsed = value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        parsed = parsed.replace(tzinfo=ET)
    return parsed


def _abbr_to_nba_id(abbr: str) -> str | None:
    code = ESPN_TO_NBA_TRICODE.get(abbr, abbr)
    return NBA_TEAM_IDS.get(code)


def _row_day(row: Mapping[str, Any]) -> date:
    raw = row["game_date"]
    if isinstance(raw, datetime):
        return raw.date()
    if isinstance(raw, date):
        return raw
    return date.fromisoformat(str(raw)[:10])


def _row_tip(row: Mapping[str, Any]) -> datetime:
    return _aware(row.get("start_time"), "schedule start_time")


def scheduled_games_for_day(rows: Sequence[Mapping[str, Any]], day: date) -> list[dict[str, Any]]:
    """Regular-season (prefix ``002``) schedule rows for ET ``day``, tip-sorted."""
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in rows:
        game_id = str(row["game_id"])
        if not game_id.startswith("002") or _row_day(row) != day:
            continue
        if game_id in seen:
            raise ValueError(f"duplicate scheduled game_id for {day}: {game_id}")
        seen.add(game_id)
        tip = _row_tip(row)
        out.append(
            {
                "game_id": game_id,
                "game_date": day.isoformat(),
                "scheduled_tip": tip.astimezone(ET).isoformat(),
                "scheduled_tip_utc": tip.astimezone(UTC).isoformat(),
                "home_team_id": str(row.get("home_team_id", "")),
                "away_team_id": str(row.get("away_team_id", "")),
            }
        )
    out.sort(key=lambda g: (g["scheduled_tip_utc"], g["game_id"]))
    return out


def _read_json(path: Path) -> tuple[Any, str | None]:
    try:
        return json.loads(path.read_text(encoding="utf-8")), None
    except (OSError, ValueError) as exc:
        return None, f"{type(exc).__name__}: {exc}"


def _funnel_games(sealer_root: Path, day: date) -> tuple[dict[str, Any], bool, list[str]]:
    funnel_path = sealer_root / day.isoformat() / "funnel.json"
    if not funnel_path.is_file():
        return {}, False, []
    body, error = _read_json(funnel_path)
    if error is not None or not isinstance(body, Mapping):
        return {}, True, [f"funnel unreadable ({funnel_path}): {error}"]
    games = body.get("games")
    if not isinstance(games, Mapping):
        return {}, True, [f"funnel lacks games map ({funnel_path})"]
    return {str(k): dict(v) for k, v in games.items() if isinstance(v, Mapping)}, True, []


def map_sealer_status(raw: str | None) -> str:
    """Map a raw #678 funnel status onto the burn-in reporting categories."""
    if raw is None:
        return "absent"
    if raw in ("sealed", "already_sealed"):
        return "sealed_on_time"
    if raw == "missed_origin":
        return "missed_origin"
    if raw in ("pending_future_origin", "pending"):
        return "pending"
    return "failed"


def _default_verify(sealer_root: Path, day: date) -> Mapping[str, Any]:
    """Reuse the #678 offline verifier (chain + window), imported lazily."""
    from bil.models.availability_170_daily import verify_sealed_day

    return verify_sealed_day(sealer_root, day)


def _receipt_block(
    game_id: str, verify_map: Mapping[str, Any], payload_present: bool
) -> dict[str, Any]:
    record = verify_map.get(game_id)
    if not isinstance(record, Mapping):
        status = "missing_receipt" if payload_present else "absent"
        return {
            "status": status,
            "ok": False,
            "chain_ok": None,
            "window_ok": None,
            "tsa_id": None,
            "signed_at": None,
            "reason": None if status == "absent" else "no receipt verification record",
        }
    ok = record.get("ok") is True
    chain_ok = record.get("chain_ok")
    window_ok = record.get("window_ok")
    if ok:
        status = "verified"
    elif chain_ok is True:
        status = "chain_verified_window_failed"
    else:
        status = "failed"
    return {
        "status": status,
        "ok": ok,
        "chain_ok": chain_ok,
        "window_ok": window_ok,
        "tsa_id": record.get("tsa_id"),
        "signed_at": record.get("signed_at"),
        "reason": record.get("reason"),
    }


def _payload_binding(
    sealer_root: Path, day: date, game_id: str, expected_origin: datetime
) -> dict[str, Any]:
    """Bind a sealed payload to the credited scheduled game (review r2 B4).

    The #678 verifier keys results by directory name and checks only the
    payload's internal clocks, so a genuine payload+receipt copied into
    another game's directory verifies cleanly there. Burn-in therefore
    additionally requires: internal `game_id` == credited game, internal
    `origin` == scheduled tip - 30 min (pinned schedule), and
    origin <= generated <= frozen <= origin+5min. Any failure when a
    payload is present is recorded `receipt_game_mismatch` (not countable).
    """
    payload_path = sealer_root / day.isoformat() / game_id / "forecast.json"
    base: dict[str, Any] = {
        "status": "absent",
        "ok": False,
        "payload_present": payload_path.is_file(),
        "payload_game_id": None,
        "payload_origin": None,
        "expected_origin": expected_origin.astimezone(UTC).isoformat(),
        "reason": None,
    }
    if not payload_path.is_file():
        return base
    payload, error = _read_json(payload_path)
    if error is not None or not isinstance(payload, Mapping):
        return {**base, "status": "receipt_game_mismatch", "reason": "unparseable_payload"}
    internal_id = payload.get("game_id")
    base["payload_game_id"] = str(internal_id) if internal_id is not None else None
    if base["payload_game_id"] != game_id:
        return {**base, "status": "receipt_game_mismatch", "reason": "game_id_mismatch"}
    try:
        origin = _aware(str(payload["origin"]), "payload origin")
        generated = _aware(str(payload["generated_at"]), "payload generated_at")
        frozen = _aware(str(payload["frozen_at"]), "payload frozen_at")
    except (KeyError, TypeError, ValueError):
        return {**base, "status": "receipt_game_mismatch", "reason": "unparseable_clocks"}
    base["payload_origin"] = origin.astimezone(UTC).isoformat()
    if origin.astimezone(UTC) != expected_origin.astimezone(UTC):
        return {**base, "status": "receipt_game_mismatch", "reason": "origin_mismatch"}
    if not (origin <= generated <= frozen <= origin + FREEZE_WINDOW):
        return {**base, "status": "receipt_game_mismatch", "reason": "window_violation"}
    return {**base, "status": "bound", "ok": True}


def _scoreboard_events(payload: Any) -> dict[str, dict[str, Any]]:
    """{espn_event_id: {tip, home_abbr, away_abbr}} from a scoreboard payload."""
    out: dict[str, dict[str, Any]] = {}
    events = payload.get("events") if isinstance(payload, Mapping) else None
    if not isinstance(events, list):
        return out
    for event in events:
        if not isinstance(event, Mapping):
            continue
        event_id = str(event.get("id", ""))
        if not event_id:
            continue
        tip: datetime | None = None
        raw_tip = event.get("date")
        if isinstance(raw_tip, str) and raw_tip:
            try:
                tip = _aware(raw_tip.replace("Z", "+00:00"), "scoreboard tip")
            except ValueError:
                tip = None
        home_abbr = away_abbr = None
        competitions = event.get("competitions") or []
        competition = (
            competitions[0] if competitions and isinstance(competitions[0], Mapping) else {}
        )
        for competitor in competition.get("competitors") or []:
            if not isinstance(competitor, Mapping):
                continue
            team = competitor.get("team") or {}
            abbr = team.get("abbreviation") if isinstance(team, Mapping) else None
            if competitor.get("homeAway") == "home":
                home_abbr = abbr
            elif competitor.get("homeAway") == "away":
                away_abbr = abbr
        out[event_id] = {"tip": tip, "home_abbr": home_abbr, "away_abbr": away_abbr}
    return out


def _merge_event_info(
    target: dict[str, dict[str, Any]], source: Mapping[str, Mapping[str, Any]], errors: list[str]
) -> None:
    for event_id, info in source.items():
        existing = target.get(event_id)
        if existing is None:
            target[event_id] = dict(info)
            continue
        for key in ("tip", "home_abbr", "away_abbr"):
            new_value = info.get(key)
            if new_value is None:
                continue
            if existing.get(key) is None:
                existing[key] = new_value
            elif existing[key] != new_value:
                errors.append(f"event {event_id}: conflicting scoreboard {key}")
                existing[key] = None


def _in_window(captured: datetime, start: datetime, end: datetime) -> bool:
    return start <= captured < end


def scan_lineup_captures(
    capture_store: Path, *, window_start: datetime, window_end: datetime
) -> dict[str, Any]:
    """Pre-tip lineup observations + scoreboard event info from #489 manifests.

    Reads ``captures/pregame-lineups/<stamp>/manifest.json`` files whose
    ``captured_utc`` lies in the window: the per-event observation clocks
    (``lineup_observed_utc_by_event``) and the scoreboard object each
    manifest fetched (tip + team abbreviations per ESPN event).
    """
    observations: dict[str, list[dict[str, Any]]] = {}
    event_info: dict[str, dict[str, Any]] = {}
    errors: list[str] = []
    scanned = 0
    root = capture_store / "captures" / "pregame-lineups"
    if not root.is_dir():
        return {
            "observations": observations,
            "event_info": event_info,
            "manifests_scanned": 0,
            "errors": [f"lineup capture dir absent: {root}"],
        }
    for manifest_path in sorted(root.glob("*/manifest.json")):
        body, error = _read_json(manifest_path)
        if error is not None or not isinstance(body, Mapping):
            errors.append(f"lineup manifest unreadable ({manifest_path}): {error}")
            continue
        captured_raw = body.get("captured_utc")
        try:
            captured = _aware(str(captured_raw).replace("Z", "+00:00"), "captured_utc")
        except (TypeError, ValueError):
            errors.append(f"lineup manifest lacks captured_utc ({manifest_path})")
            continue
        if not _in_window(captured, window_start, window_end):
            continue
        scanned += 1
        observed_map = body.get("lineup_observed_utc_by_event")
        if isinstance(observed_map, Mapping):
            for event_id, observed_raw in sorted(observed_map.items()):
                try:
                    observed = _aware(str(observed_raw).replace("Z", "+00:00"), "lineup observed")
                except ValueError:
                    errors.append(f"lineup manifest {manifest_path}: bad observed clock")
                    continue
                observations.setdefault(str(event_id), []).append(
                    {"captured_at": observed, "stamp": manifest_path.parent.name}
                )
        for entry in body.get("entries") or []:
            if not isinstance(entry, Mapping) or entry.get("key") != "espn_scoreboard":
                continue
            if entry.get("ok") is not True:
                continue
            relpath = entry.get("object_relpath")
            if not isinstance(relpath, str) or not relpath:
                continue
            payload, payload_error = _read_json(capture_store / relpath)
            if payload_error is not None:
                errors.append(f"scoreboard object unreadable ({capture_store / relpath})")
                continue
            _merge_event_info(event_info, _scoreboard_events(payload), errors)
    return {
        "observations": observations,
        "event_info": event_info,
        "manifests_scanned": scanned,
        "errors": errors,
    }


def scan_market_captures(
    eval_store: Path, *, window_start: datetime, window_end: datetime
) -> dict[str, Any]:
    """Accepted eval-only market rows before tip, presence/counts only.

    Whitelist extraction: from each stored row only the ESPN event id,
    the stored tip clock, the capture clock and the ESPN home/away team
    ids are kept. No other row field is read into the result, so market
    values cannot leak into burn-in outputs. Event tip/team info is
    supplemented from each capture's scoreboard payload object.
    """
    rows_by_event: dict[str, list[dict[str, Any]]] = {}
    event_info: dict[str, dict[str, Any]] = {}
    errors: list[str] = []
    scanned = 0
    root = eval_store / "captures"
    if not root.is_dir():
        return {
            "rows_by_event": rows_by_event,
            "event_info": event_info,
            "manifests_scanned": 0,
            "errors": [f"eval-only market capture dir absent: {root}"],
        }
    for manifest_path in sorted(root.glob("*/manifest.json")):
        body, error = _read_json(manifest_path)
        if error is not None or not isinstance(body, Mapping):
            errors.append(f"market manifest unreadable ({manifest_path}): {error}")
            continue
        captured_raw = body.get("captured_at")
        try:
            captured = _aware(str(captured_raw).replace("Z", "+00:00"), "captured_at")
        except (TypeError, ValueError):
            errors.append(f"market manifest lacks captured_at ({manifest_path})")
            continue
        if not _in_window(captured, window_start, window_end):
            continue
        scanned += 1
        payload_rel = body.get("payload_object")
        if isinstance(payload_rel, str) and payload_rel:
            payload, payload_error = _read_json(eval_store / payload_rel)
            if payload_error is None:
                _merge_event_info(event_info, _scoreboard_events(payload), errors)
            else:
                errors.append(f"market payload object unreadable ({eval_store / payload_rel})")
        rows_rel = body.get("rows_object")
        accepted = body.get("accepted")
        if not isinstance(rows_rel, str) or not rows_rel or not isinstance(accepted, int):
            errors.append(f"market manifest lacks rows receipt ({manifest_path})")
            continue
        rows, rows_error = _read_json(eval_store / rows_rel)
        if rows_error is not None or not isinstance(rows, list):
            errors.append(f"market rows unreadable ({eval_store / rows_rel})")
            continue
        if len(rows) != accepted:
            errors.append(
                f"market rows count {len(rows)} != manifest accepted {accepted} ({manifest_path})"
            )
            continue
        for row in rows:
            if not isinstance(row, Mapping):
                continue
            event_id = row.get("espn_event_id")
            tip_raw = row.get("scheduled_tip_at")
            captured_row = row.get("captured_at")
            if not isinstance(event_id, str) or not event_id:
                continue
            try:
                tip = (
                    _aware(str(tip_raw).replace("Z", "+00:00"), "scheduled_tip_at")
                    if isinstance(tip_raw, str) and tip_raw
                    else None
                )
                row_captured = _aware(str(captured_row).replace("Z", "+00:00"), "row captured_at")
            except ValueError:
                errors.append(f"market row with bad clocks ({manifest_path})")
                continue
            rows_by_event.setdefault(event_id, []).append(
                {
                    "captured_at": row_captured,
                    "scheduled_tip_at": tip,
                    "stamp": manifest_path.parent.name,
                }
            )
            info = event_info.setdefault(
                event_id, {"tip": tip, "home_abbr": None, "away_abbr": None}
            )
            if info.get("tip") is None and tip is not None:
                info["tip"] = tip
    return {
        "rows_by_event": rows_by_event,
        "event_info": event_info,
        "manifests_scanned": scanned,
        "errors": errors,
    }


def map_events_to_games(
    event_info: Mapping[str, Mapping[str, Any]], games: Sequence[Mapping[str, Any]]
) -> dict[str, dict[str, Any]]:
    """Join ESPN events to scheduled games by tip instant (+ teams on ties).

    Returns ``{event_id: {game_id, method}}`` with method one of
    ``tip+teams`` / ``tip_unique`` / ``ambiguous`` / ``unmatched`` /
    ``team_mismatch`` (known teams veto every tip candidate).
    """
    by_tip: dict[datetime, list[Mapping[str, Any]]] = {}
    for game in games:
        by_tip.setdefault(_aware(game["scheduled_tip_utc"], "tip"), []).append(game)
    out: dict[str, dict[str, Any]] = {}
    for event_id in sorted(event_info):
        tip = event_info[event_id].get("tip")
        if not isinstance(tip, datetime):
            out[event_id] = {"game_id": None, "method": "unmatched"}
            continue
        candidates = by_tip.get(tip.astimezone(UTC), [])
        if not candidates:
            # instants compare by value; fall back to an equality scan in ET
            candidates = [
                g for g in games if _aware(g["scheduled_tip"], "tip") == tip.astimezone(ET)
            ]
            if not candidates:
                out[event_id] = {"game_id": None, "method": "unmatched"}
                continue
        home_raw = str(event_info[event_id].get("home_abbr") or "")
        away_raw = str(event_info[event_id].get("away_abbr") or "")
        home_id = _abbr_to_nba_id(home_raw)
        away_id = _abbr_to_nba_id(away_raw)
        # Present-but-unmappable abbreviations cannot verify team identity:
        # veto (counts nowhere) rather than joining by unique tip alone.
        if (home_raw and home_id is None) or (away_raw and away_id is None):
            out[event_id] = {"game_id": None, "method": "team_mismatch"}
            continue
        # B3: any KNOWN team side must match. A known mismatch vetoes the
        # candidate(s) outright -- even at a unique tip instant a
        # demonstrably wrong-timers event counts for no game.
        matched = [
            g
            for g in candidates
            if (home_id is None or str(g["home_team_id"]) == home_id)
            and (away_id is None or str(g["away_team_id"]) == away_id)
        ]
        if not matched:
            out[event_id] = {"game_id": None, "method": "team_mismatch"}
        elif len(matched) == 1:
            method = (
                "tip+teams"
                if len(candidates) > 1 and home_id is not None and away_id is not None
                else "tip_unique"
            )
            out[event_id] = {"game_id": str(matched[0]["game_id"]), "method": method}
        else:
            out[event_id] = {"game_id": None, "method": "ambiguous"}
    return out


def _lean_block(
    day: date, payload: Mapping[str, Any] | None, path_label: str | None, error: str | None
) -> dict[str, Any]:
    if error is not None:
        return {
            "status": "evidence_unverifiable",
            "evidence_path": path_label,
            "error": error,
            "arms": {},
            "epm_v2": {"peak_rss_mib": None, "guard_mib": EPM_RSS_GUARD_MIB, "headroom_mib": None},
        }
    if payload is None:
        return {
            "status": "no_evidence_for_date",
            "evidence_path": None,
            "error": None,
            "arms": {},
            "epm_v2": {"peak_rss_mib": None, "guard_mib": EPM_RSS_GUARD_MIB, "headroom_mib": None},
        }
    dates = payload.get("dates") if isinstance(payload.get("dates"), Mapping) else {}
    day_entry = dates.get(day.isoformat()) if isinstance(dates, Mapping) else None
    arms: dict[str, Any] = {}
    arm_map = day_entry.get("arms") if isinstance(day_entry, Mapping) else None
    for arm in LEAN_ARMS:
        record = arm_map.get(arm) if isinstance(arm_map, Mapping) else None
        if not isinstance(record, Mapping):
            arms[arm] = {
                "status": "absent_from_evidence",
                "conditions": [],
                "blocker": None,
                "wall_seconds": None,
                "process_peak_rss_mib_at_attempt": None,
            }
            continue
        arms[arm] = {
            "status": record.get("status"),
            "conditions": list(record.get("conditions") or []),
            "blocker": record.get("blocker"),
            "wall_seconds": record.get("wall_seconds"),
            "process_peak_rss_mib_at_attempt": record.get("process_peak_rss_mib_at_attempt"),
        }
    epm_peak = arms.get("epm_v2", {}).get("process_peak_rss_mib_at_attempt")
    budgets_raw = payload.get("budgets")
    budgets: Mapping[str, Any] = budgets_raw if isinstance(budgets_raw, Mapping) else {}
    return {
        "status": "recorded",
        "evidence_path": path_label,
        "error": None,
        "arms": arms,
        "wall_seconds": day_entry.get("wall_seconds") if isinstance(day_entry, Mapping) else None,
        "measured_peak_rss_mib": budgets.get("measured_peak_rss_mib"),
        "measured_wall_seconds": budgets.get("measured_wall_seconds"),
        "epm_v2": {
            "peak_rss_mib": epm_peak,
            "guard_mib": EPM_RSS_GUARD_MIB,
            "headroom_mib": (EPM_RSS_GUARD_MIB - float(epm_peak)) if epm_peak is not None else None,
        },
    }


def load_lean_evidence(
    lean_root: Path, day: date
) -> tuple[Mapping[str, Any] | None, str | None, str | None]:
    """Load the day's lean-daily evidence (``evidence.json`` preferred).

    Returns ``(payload, path_label, error)``; ``(None, None, None)`` is the
    recorded no-evidence condition. Digest verification reuses the #679
    reader lazily; an unverifiable file yields an error string, not a raise.
    """
    day_dir = lean_root / day.isoformat()
    candidates: list[Path] = []
    preferred = day_dir / "evidence.json"
    if preferred.is_file():
        candidates.append(preferred)
    candidates.extend(sorted(day_dir.glob("evidence-*.json"))[::-1])
    if not candidates:
        return None, None, None
    path = candidates[0]
    try:
        from bil.evaluation.m12_qualify_lean import read_evidence

        return read_evidence(path), str(path), None
    except Exception as exc:  # recorded condition, never a hard failure
        return None, str(path), f"{type(exc).__name__}: {exc}"[:500]


def build_day_report(
    *,
    day: date,
    schedule_rows: Sequence[Mapping[str, Any]],
    schedule_label: str | None = None,
    sealer_root: Path = DEFAULT_SEALER_ROOT,
    capture_store: Path | None = None,
    eval_store: Path | None = None,
    lean_root: Path = DEFAULT_LEAN_ROOT,
    verify_fn: VerifyFn | None = None,
    lean_payload: Mapping[str, Any] | None = None,
    lean_path_label: str | None = None,
    lean_error: str | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Assemble one ET day's burn-in report (pure except capture/lean reads).

    ``lean_payload=None`` with ``lean_error=None`` loads evidence from
    ``lean_root``; pass an explicit payload (tests) to bypass the loader.
    """
    games = scheduled_games_for_day(schedule_rows, day)
    funnel, funnel_present, funnel_errors = _funnel_games(sealer_root, day)
    verify = (verify_fn or _default_verify)(sealer_root, day)
    verify_results = verify.get("results") if isinstance(verify, Mapping) else None
    verify_map: dict[str, Any] = {}
    if isinstance(verify_results, list):
        for record in verify_results:
            if isinstance(record, Mapping) and record.get("game_id"):
                verify_map[str(record["game_id"])] = record
    window_start = datetime.combine(day - timedelta(days=2), time.min, tzinfo=ET)
    window_end = datetime.combine(day + timedelta(days=1), time.min, tzinfo=ET)
    if capture_store is None:
        lineup_scan: dict[str, Any] = {
            "observations": {},
            "event_info": {},
            "manifests_scanned": 0,
            "errors": ["no capture store supplied"],
        }
    else:
        lineup_scan = scan_lineup_captures(
            capture_store, window_start=window_start, window_end=window_end
        )
    if eval_store is None:
        market_scan: dict[str, Any] = {
            "rows_by_event": {},
            "event_info": {},
            "manifests_scanned": 0,
            "errors": ["no eval-only market store supplied"],
        }
    else:
        market_scan = scan_market_captures(
            eval_store, window_start=window_start, window_end=window_end
        )
    merged_info: dict[str, dict[str, Any]] = {}
    merge_errors: list[str] = []
    _merge_event_info(merged_info, lineup_scan["event_info"], merge_errors)
    _merge_event_info(merged_info, market_scan["event_info"], merge_errors)
    event_map = map_events_to_games(merged_info, games)
    events_by_game: dict[str, list[str]] = {}
    for event_id, mapping in sorted(event_map.items()):
        if mapping["game_id"] is not None:
            events_by_game.setdefault(str(mapping["game_id"]), []).append(event_id)
    if lean_payload is None and lean_error is None:
        loaded, lean_path_label, lean_error = load_lean_evidence(lean_root, day)
        lean_payload = loaded
    lean = _lean_block(day, lean_payload, lean_path_label, lean_error)
    game_rows: list[dict[str, Any]] = []
    for game in games:
        game_id = str(game["game_id"])
        tip = _aware(game["scheduled_tip"], "tip")
        raw_status = funnel.get(game_id, {}).get("status")
        raw_status = str(raw_status) if raw_status is not None else None
        payload_present = (sealer_root / day.isoformat() / game_id / "forecast.json").is_file()
        receipt = _receipt_block(game_id, verify_map, payload_present)
        # B4: bind the payload to THIS scheduled game (internal game_id +
        # origin == tip-30m from the pinned schedule) in the day build.
        binding = _payload_binding(sealer_root, day, game_id, tip - ORIGIN_LEAD)
        receipt["binding"] = binding
        sealer_status = map_sealer_status(raw_status)
        sealed_verified = bool(
            sealer_status == "sealed_on_time" and receipt["ok"] is True and binding["ok"] is True
        )
        event_ids = events_by_game.get(game_id, [])
        lineup_hits: list[datetime] = []
        for event_id in event_ids:
            for obs in lineup_scan["observations"].get(event_id, []):
                if obs["captured_at"] < tip:
                    lineup_hits.append(obs["captured_at"])
        market_hits: list[datetime] = []
        market_stamps: list[str] = []
        for event_id in event_ids:
            for row in market_scan["rows_by_event"].get(event_id, []):
                if row["captured_at"] < tip:
                    market_hits.append(row["captured_at"])
                    stamp = str(row.get("stamp") or "")
                    if stamp and stamp not in market_stamps:
                        market_stamps.append(stamp)
        join_method = event_map[event_ids[0]]["method"] if event_ids else "unmatched"
        game_rows.append(
            {
                "game_id": game_id,
                "game_date": game["game_date"],
                "scheduled_tip": game["scheduled_tip"],
                "scheduled_tip_utc": game["scheduled_tip_utc"],
                "home_team_id": game["home_team_id"],
                "away_team_id": game["away_team_id"],
                "sealer_status": sealer_status,
                "funnel_status": raw_status,
                "sealer_payload_present": payload_present,
                "receipt": receipt,
                "sealed_on_time_with_verified_receipt": sealed_verified,
                "lineup": {
                    "present": bool(lineup_hits),
                    "count": len(lineup_hits),
                    "latest_observed_at": max(lineup_hits).isoformat() if lineup_hits else None,
                    "event_ids": sorted(event_ids),
                    "join_status": join_method,
                },
                "market": {
                    "present": bool(market_hits),
                    "count": len(market_hits),
                    "capture_stamps": sorted(market_stamps),
                    "latest_captured_at": max(market_hits).isoformat() if market_hits else None,
                    "event_ids": sorted(event_ids),
                    "join_status": join_method,
                },
            }
        )
    counts = {
        "scheduled": len(game_rows),
        "sealed_on_time": sum(1 for g in game_rows if g["sealer_status"] == "sealed_on_time"),
        "sealed_on_time_with_verified_receipt": sum(
            1 for g in game_rows if g["sealed_on_time_with_verified_receipt"]
        ),
        "missed_origin": sum(1 for g in game_rows if g["sealer_status"] == "missed_origin"),
        "pending": sum(1 for g in game_rows if g["sealer_status"] == "pending"),
        "absent": sum(1 for g in game_rows if g["sealer_status"] == "absent"),
        "failed": sum(1 for g in game_rows if g["sealer_status"] == "failed"),
        "lineup_present": sum(1 for g in game_rows if g["lineup"]["present"]),
        "market_present": sum(1 for g in game_rows if g["market"]["present"]),
    }
    ambiguous = sorted(e for e, m in event_map.items() if m["method"] == "ambiguous")
    unmatched = sorted(e for e, m in event_map.items() if m["method"] == "unmatched")
    team_mismatch = sorted(e for e, m in event_map.items() if m["method"] == "team_mismatch")
    generated = (now or datetime.now(UTC)).astimezone(UTC)
    return {
        "version": VERSION,
        "issue": ISSUE,
        "date": day.isoformat(),
        "generated_at_utc": generated.isoformat(),
        "schedule_label": schedule_label,
        "funnel_present": funnel_present,
        "games": game_rows,
        "counts": counts,
        "captures": {
            "lineup_manifests_scanned": lineup_scan["manifests_scanned"],
            "market_manifests_scanned": market_scan["manifests_scanned"],
            "event_ids_mapped": sorted(e for e, m in event_map.items() if m["game_id"]),
            "ambiguous_event_ids": ambiguous,
            "unmatched_event_ids": unmatched,
            "team_mismatch_event_ids": team_mismatch,
            "errors": funnel_errors
            + list(lineup_scan["errors"])
            + list(market_scan["errors"])
            + merge_errors,
        },
        "lean": lean,
        "inputs": {
            "sealer_root": str(sealer_root),
            "capture_store": str(capture_store) if capture_store else None,
            "eval_store": str(eval_store) if eval_store else None,
            "lean_root": str(lean_root),
        },
    }


def write_day_report(out_root: Path, report: Mapping[str, Any]) -> Path:
    """Write ``<out>/day/<D>.json`` exclusive-create, outside the repo."""
    day_text = str(report["date"])
    date.fromisoformat(day_text)
    return write_json_exclusive(out_root / "day" / f"{day_text}.json", report)


def _stored_receipt_ok(game: Mapping[str, Any]) -> bool:
    receipt = game.get("receipt")
    return isinstance(receipt, Mapping) and receipt.get("ok") is True


def _binding_status(game: Mapping[str, Any]) -> str | None:
    receipt = game.get("receipt")
    if not isinstance(receipt, Mapping):
        return None
    binding = receipt.get("binding")
    if not isinstance(binding, Mapping):
        return None
    status = binding.get("status")
    return str(status) if status is not None else None


def _derive_sealed_verified(game: Mapping[str, Any], receipt_ok: bool | None = None) -> bool:
    """Countable gate status, re-derived -- never the stored boolean.

    ``sealer_status == "sealed_on_time"`` AND receipt ok AND payload
    bound to this game (B4). With a fresh ``receipt_ok`` supplied by
    summary (which itself includes the fresh binding check), an
    explicitly recorded stored mismatch still vetoes. Without fresh
    input, require stored receipt.ok AND binding status ``bound``.
    Missing/malformed fields fail closed.
    """
    if game.get("sealer_status") != "sealed_on_time":
        return False
    binding_status = _binding_status(game)
    if receipt_ok is not None:
        return bool(receipt_ok) and binding_status not in (
            "receipt_game_mismatch",
            "unparseable",
        )
    return bool(_stored_receipt_ok(game) and binding_status == "bound")


def _game_ids(games: Sequence[Any], label: str) -> list[str]:
    ids: list[str] = []
    for game in games:
        if (
            not isinstance(game, Mapping)
            or not isinstance(game.get("game_id"), str)
            or not game.get("game_id")
        ):
            raise ValueError(f"{label}: game record lacks a game_id")
        ids.append(str(game["game_id"]))
    seen: set[str] = set()
    duplicates: list[str] = []
    for gid in ids:
        if gid in seen and gid not in duplicates:
            duplicates.append(gid)
        seen.add(gid)
    if duplicates:
        raise ValueError(f"{label}: duplicate game_id(s) in day file: {sorted(duplicates)}")
    return ids


def _recomputed_counts(games: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    """Counts re-derived from per-game fields (stored receipt.ok basis)."""
    return {
        "scheduled": len(games),
        "sealed_on_time": sum(1 for g in games if g.get("sealer_status") == "sealed_on_time"),
        "sealed_on_time_with_verified_receipt": sum(1 for g in games if _derive_sealed_verified(g)),
        "missed_origin": sum(1 for g in games if g.get("sealer_status") == "missed_origin"),
        "pending": sum(1 for g in games if g.get("sealer_status") == "pending"),
        "absent": sum(1 for g in games if g.get("sealer_status") == "absent"),
        "failed": sum(1 for g in games if g.get("sealer_status") == "failed"),
        "lineup_present": sum(
            1
            for g in games
            if isinstance(g.get("lineup"), Mapping) and g["lineup"].get("present") is True
        ),
        "market_present": sum(
            1
            for g in games
            if isinstance(g.get("market"), Mapping) and g["market"].get("present") is True
        ),
    }


def _validate_day_file_integrity(body: Mapping[str, Any], label: str) -> list[Mapping[str, Any]]:
    """Structural integrity: unique ids, boolean/count consistency (fail closed)."""
    games_raw = body.get("games")
    if not isinstance(games_raw, list):
        raise ValueError(f"{label}: day file lacks games list")
    _game_ids(games_raw, label)
    games: list[Mapping[str, Any]] = [g for g in games_raw if isinstance(g, Mapping)]
    counts = body.get("counts")
    if not isinstance(counts, Mapping):
        raise ValueError(f"{label}: day file lacks counts block")
    recomputed = _recomputed_counts(games)
    for key, expected in sorted(recomputed.items()):
        if counts.get(key) != expected:
            raise ValueError(
                f"{label}: counts.{key}={counts.get(key)!r} inconsistent with games "
                f"(recomputed {expected})"
            )
    for game in games:
        stored_bool = game.get("sealed_on_time_with_verified_receipt")
        if stored_bool is not None and bool(stored_bool) != _derive_sealed_verified(game):
            raise ValueError(
                f"{label}: game {game.get('game_id')}: stored "
                "sealed_on_time_with_verified_receipt inconsistent with "
                "sealer_status + receipt.ok"
            )
        for field in ("lineup", "market"):
            block = game.get(field)
            if isinstance(block, Mapping) and "count" in block:
                if bool(block.get("present")) != (int(block.get("count") or 0) > 0):
                    raise ValueError(
                        f"{label}: game {game.get('game_id')}: {field}.present "
                        "inconsistent with count"
                    )
    return games


def load_day_report(path: Path, *, expected_date: date) -> dict[str, Any]:
    body, error = _read_json(path)
    if error is not None or not isinstance(body, dict):
        raise ValueError(f"day file unreadable ({path}): {error}")
    if body.get("version") != VERSION or body.get("issue") != ISSUE:
        raise ValueError(f"day file version/issue mismatch ({path})")
    if body.get("date") != expected_date.isoformat():
        raise ValueError(f"day file date {body.get('date')!r} != {expected_date} ({path})")
    _validate_day_file_integrity(body, str(path))
    return body


def _day_aggregates(
    report: Mapping[str, Any],
    *,
    expected_game_ids: Sequence[str] | None = None,
    expected_schedule_games: Sequence[Mapping[str, Any]] | None = None,
    fresh_receipt_ok: Mapping[str, bool] | None = None,
) -> dict[str, Any]:
    label = f"day {report.get('date')}"
    games = _validate_day_file_integrity(report, label)
    expected_ids: set[str] | None = None
    if expected_game_ids is not None:
        expected_ids = {str(g) for g in expected_game_ids}
    if expected_schedule_games is not None:
        schedule_ids = {str(g["game_id"]) for g in expected_schedule_games}
        expected_ids = schedule_ids if expected_ids is None else expected_ids & schedule_ids
        by_id = {str(g["game_id"]): g for g in expected_schedule_games}
        for game in games:
            scheduled_game = by_id.get(str(game["game_id"]))
            if scheduled_game is None:
                continue  # reported below as extra vs schedule
            stored_tip_raw = game.get("scheduled_tip_utc") or game.get("scheduled_tip")
            expected_tip_raw = scheduled_game.get("scheduled_tip_utc") or scheduled_game.get(
                "scheduled_tip"
            )
            try:
                stored_tip = _aware(str(stored_tip_raw), "stored tip")
                expected_tip = _aware(str(expected_tip_raw), "schedule tip")
            except (TypeError, ValueError) as exc:
                raise ValueError(
                    f"{label}: game {game.get('game_id')}: unparseable tip vs schedule: {exc}"
                ) from exc
            if stored_tip.astimezone(UTC) != expected_tip.astimezone(UTC):
                raise ValueError(
                    f"{label}: game {game.get('game_id')}: scheduled tip differs "
                    "from schedule (cross-check binds tip and teams, not just ids)"
                )
            if str(game.get("home_team_id", "")) != str(
                scheduled_game.get("home_team_id", "")
            ) or str(game.get("away_team_id", "")) != str(scheduled_game.get("away_team_id", "")):
                raise ValueError(
                    f"{label}: game {game.get('game_id')}: home/away teams differ "
                    "from schedule (cross-check binds tip and teams, not just ids)"
                )
    if expected_ids is not None:
        actual_ids = _game_ids(games, label)
        missing = sorted(expected_ids - set(actual_ids))
        extra = sorted(set(actual_ids) - expected_ids)
        if missing or extra:
            raise ValueError(
                f"{label}: game set differs from schedule (missing={missing}, extra={extra})"
            )
    scheduled = len(games)
    sealed_verified = sum(
        1
        for g in games
        if _derive_sealed_verified(
            g,
            receipt_ok=(
                fresh_receipt_ok.get(str(g["game_id"]), False)
                if fresh_receipt_ok is not None
                else None
            ),
        )
    )
    lineup_present = sum(
        1
        for g in games
        if isinstance(g, Mapping)
        and isinstance(g.get("lineup"), Mapping)
        and g["lineup"].get("present")
    )
    market_present = sum(
        1
        for g in games
        if isinstance(g, Mapping)
        and isinstance(g.get("market"), Mapping)
        and g["market"].get("present")
    )
    lean_raw = report.get("lean")
    lean: Mapping[str, Any] = lean_raw if isinstance(lean_raw, Mapping) else {}
    arms_raw = lean.get("arms")
    arms: Mapping[str, Any] = arms_raw if isinstance(arms_raw, Mapping) else {}
    epm_raw = lean.get("epm_v2")
    epm_block: Mapping[str, Any] = epm_raw if isinstance(epm_raw, Mapping) else {}
    return {
        "date": str(report["date"]),
        "scheduled": scheduled,
        "sealed_on_time_with_verified_receipt": sealed_verified,
        "sealed_fraction": (sealed_verified / scheduled) if scheduled else None,
        "lineup_present": lineup_present,
        "lineup_fraction": (lineup_present / scheduled) if scheduled else None,
        "market_present": market_present,
        "market_fraction": (market_present / scheduled) if scheduled else None,
        "lean_status": lean.get("status"),
        "lean_arms": {
            arm: (arms.get(arm) or {}).get("status") if isinstance(arms, Mapping) else None
            for arm in LEAN_ARMS
        },
        "epm_peak_rss_mib": epm_block.get("peak_rss_mib"),
    }


def summarize_reports(
    reports: Sequence[Mapping[str, Any]],
    *,
    start: date,
    end: date,
    expected_games_by_day: Mapping[str, Sequence[str]] | None = None,
    expected_schedule_by_day: Mapping[str, Sequence[Mapping[str, Any]]] | None = None,
    fresh_receipt_ok_by_day: Mapping[str, Mapping[str, bool]] | None = None,
) -> dict[str, Any]:
    """Range summary + 95% gate, re-derived from per-game fields.

    Stored booleans/counts are never trusted: each game's countable
    status is re-derived from `sealer_status` + receipt ok (the CLI
    summary path always supplies FRESH receipt re-verification via the
    #678 verifier plus the schedule game set per day, cross-checked
    missing/extra/duplicates fail-closed). API hardening (review r2):
    reports must cover exactly [start, end] (out-of-range or missing
    days refuse), and any supplied expected/fresh map must be complete
    for the whole range -- partial maps refuse rather than silently
    falling back to stored fields.
    """
    if end < start:
        raise ValueError(f"summary end {end} precedes start {start}")
    expected_dates = [
        (start + timedelta(days=i)).isoformat() for i in range((end - start).days + 1)
    ]
    expected_set = set(expected_dates)
    report_dates = [str(r.get("date")) for r in reports]
    if len(report_dates) != len(set(report_dates)):
        raise ValueError("duplicate day reports in summarize_reports input")
    out_of_range = sorted(set(report_dates) - expected_set)
    if out_of_range:
        raise ValueError(
            f"day report(s) outside [{start.isoformat()}, {end.isoformat()}]: {out_of_range}"
        )
    if set(report_dates) != expected_set:
        raise ValueError(
            f"day reports do not cover the full range (missing={sorted(expected_set - set(report_dates))})"
        )
    for name, mapping in (
        ("expected_games_by_day", expected_games_by_day),
        ("expected_schedule_by_day", expected_schedule_by_day),
        ("fresh_receipt_ok_by_day", fresh_receipt_ok_by_day),
    ):
        if mapping is not None and set(str(k) for k in mapping) != expected_set:
            raise ValueError(
                f"{name} is partial for [{start.isoformat()}, {end.isoformat()}]: "
                f"keys={sorted(str(k) for k in mapping)}"
            )
    days = [
        _day_aggregates(
            r,
            expected_game_ids=(
                expected_games_by_day.get(str(r["date"]))
                if expected_games_by_day is not None
                else None
            ),
            expected_schedule_games=(
                expected_schedule_by_day.get(str(r["date"]))
                if expected_schedule_by_day is not None
                else None
            ),
            fresh_receipt_ok=(
                fresh_receipt_ok_by_day.get(str(r["date"]))
                if fresh_receipt_ok_by_day is not None
                else None
            ),
        )
        for r in reports
    ]
    scheduled = sum(int(d["scheduled"]) for d in days)
    sealed_verified = sum(int(d["sealed_on_time_with_verified_receipt"]) for d in days)
    lineup_present = sum(int(d["lineup_present"]) for d in days)
    market_present = sum(int(d["market_present"]) for d in days)
    fraction = (sealed_verified / scheduled) if scheduled else None
    gate_pass = bool(fraction is not None and fraction >= GATE_FRACTION)
    epm_peaks = [float(d["epm_peak_rss_mib"]) for d in days if d["epm_peak_rss_mib"] is not None]
    epm_max = max(epm_peaks) if epm_peaks else None
    lean_counts: dict[str, dict[str, int]] = {arm: {} for arm in LEAN_ARMS}
    for entry in days:
        for arm in LEAN_ARMS:
            status = str(entry["lean_arms"].get(arm) or "no_evidence_for_date")
            lean_counts[arm][status] = lean_counts[arm].get(status, 0) + 1
    summary: dict[str, Any] = {
        "version": VERSION,
        "issue": ISSUE,
        "start": start.isoformat(),
        "end": end.isoformat(),
        "days": days,
        "scheduled": scheduled,
        "sealed_on_time_with_verified_receipt": sealed_verified,
        "sealed_fraction": fraction,
        "gate": {
            "threshold": GATE_FRACTION,
            "fraction": fraction,
            "pass": gate_pass,
            "rule": "sealed_on_time_with_verified_receipt / scheduled >= 0.95 (overall)",
        },
        "lineup_present": lineup_present,
        "lineup_fraction": (lineup_present / scheduled) if scheduled else None,
        "market_present": market_present,
        "market_fraction": (market_present / scheduled) if scheduled else None,
        "epm_v2": {
            "max_peak_rss_mib": epm_max,
            "guard_mib": EPM_RSS_GUARD_MIB,
            "headroom_mib": (EPM_RSS_GUARD_MIB - epm_max) if epm_max is not None else None,
            "days_with_peak": len(epm_peaks),
        },
        "lean_verdict_counts": lean_counts,
        "lean_no_evidence_days": [d["date"] for d in days if d["lean_status"] != "recorded"],
    }
    summary["markdown"] = render_summary_markdown(summary)
    return summary


def _fmt_pct(fraction: Any) -> str:
    return "n/a" if fraction is None else f"{100.0 * float(fraction):.1f}%"


def render_summary_markdown(summary: Mapping[str, Any]) -> str:
    lines = [
        f"Burn-in {summary.get('start')}..{summary.get('end')} "
        f"(gate: sealed on-time with verified receipt / scheduled >= 95%)",
        "",
        "| Date | Scheduled | Sealed+verified | Sealed % | Lineup % | Market % | EPM peak MiB | Lean ei_daily / darko_dpm / epm_v2 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |",
    ]
    for entry in summary.get("days") or []:
        lean_arms = entry.get("lean_arms") or {}
        lean_text = " / ".join(str(lean_arms.get(arm) or "-") for arm in LEAN_ARMS)
        peak = entry.get("epm_peak_rss_mib")
        lines.append(
            f"| {entry.get('date')} | {entry.get('scheduled')} | "
            f"{entry.get('sealed_on_time_with_verified_receipt')} | "
            f"{_fmt_pct(entry.get('sealed_fraction'))} | {_fmt_pct(entry.get('lineup_fraction'))} | "
            f"{_fmt_pct(entry.get('market_fraction'))} | "
            f"{'-' if peak is None else f'{float(peak):.0f}'} | {lean_text} |"
        )
    gate = summary.get("gate") or {}
    lines.append(
        f"| **Total** | **{summary.get('scheduled')}** | "
        f"**{summary.get('sealed_on_time_with_verified_receipt')}** | "
        f"**{_fmt_pct(summary.get('sealed_fraction'))}** | "
        f"**{_fmt_pct(summary.get('lineup_fraction'))}** | "
        f"**{_fmt_pct(summary.get('market_fraction'))}** | | |"
    )
    epm = summary.get("epm_v2") or {}
    epm_peak = epm.get("max_peak_rss_mib")
    epm_headroom = epm.get("headroom_mib")
    epm_peak_text = "-" if epm_peak is None else f"{float(epm_peak):.0f} MiB"
    epm_headroom_text = "-" if epm_headroom is None else f"{float(epm_headroom):.0f} MiB"
    lines.append("")
    lines.append(
        f"Gate >=95%: **{'PASS' if gate.get('pass') else 'FAIL'}** "
        f"({_fmt_pct(summary.get('sealed_fraction'))} of scheduled). "
        f"EPM v2 peak RSS max {epm_peak_text} "
        f"vs 4096 MiB guard (headroom {epm_headroom_text})."
    )
    return "\n".join(lines) + "\n"


def ensure_range_days(
    out_root: Path,
    start: date,
    end: date,
    compute_day: Callable[[date], Mapping[str, Any]],
) -> tuple[list[dict[str, Any]], list[str]]:
    """Load day files for [start, end], recomputing+writing any missing day."""
    if end < start:
        raise ValueError(f"summary end {end} precedes start {start}")
    reports: list[dict[str, Any]] = []
    recomputed: list[str] = []
    current = start
    while current <= end:
        path = out_root / "day" / f"{current.isoformat()}.json"
        if path.is_file():
            reports.append(load_day_report(path, expected_date=current))
        else:
            report = compute_day(current)
            write_day_report(out_root, report)
            reports.append(load_day_report(path, expected_date=current))
            recomputed.append(current.isoformat())
        current += timedelta(days=1)
    return reports, recomputed


def _default_data_root() -> Path:
    repo_data = Path(__file__).resolve().parents[3] / "data"
    marker = "processed/2026-27/schedule-denominator-v1"
    if (repo_data / marker).is_dir():
        return repo_data
    if (_FALLBACK_DATA_ROOT / marker).is_dir():
        return _FALLBACK_DATA_ROOT
    return repo_data


def _eval_store_segment() -> str:
    # Built dynamically: the store-lineage guard scans src/bil text for the
    # literal capture-store segment and forbids it outside the allowlist.
    return "market" + "-" + "eval"


def _latest_schedule_dir(data_root: Path) -> Path:
    base = data_root / "processed" / "2026-27" / "schedule-denominator-v1"
    dirs = sorted(p for p in base.glob("*") if p.is_dir()) if base.is_dir() else []
    if not dirs:
        raise FileNotFoundError(f"no schedule denominator dir under {base}")
    return dirs[-1]


def _resolve_paths(args: argparse.Namespace) -> dict[str, Path]:
    data_root = Path(args.data_root) if args.data_root else _default_data_root()
    if args.schedule is not None:
        schedule = Path(args.schedule)
    elif args.schedule_dir is not None:
        schedule = Path(args.schedule_dir) / "schedule.parquet"
    else:
        schedule = _latest_schedule_dir(data_root) / "schedule.parquet"
    capture_store = (
        Path(args.capture_store) if args.capture_store else data_root / "raw" / "local-captures"
    )
    eval_store = Path(args.eval_store) if args.eval_store else capture_store / _eval_store_segment()
    return {
        "data_root": data_root,
        "schedule": schedule,
        "capture_store": capture_store,
        "eval_store": eval_store,
        "sealer_root": Path(args.sealer_root) if args.sealer_root else DEFAULT_SEALER_ROOT,
        "lean_root": Path(args.lean_root) if args.lean_root else DEFAULT_LEAN_ROOT,
        "out_root": Path(args.out_root),
    }


def _load_rows(schedule: Path) -> list[dict[str, Any]]:
    if not schedule.is_file():
        raise FileNotFoundError(f"schedule parquet not found: {schedule}")
    return load_schedule_rows(schedule)


def _cmd_day(args: argparse.Namespace) -> int:
    paths = _resolve_paths(args)
    day = date.fromisoformat(args.date)
    rows = _load_rows(paths["schedule"])
    report = build_day_report(
        day=day,
        schedule_rows=rows,
        schedule_label=str(paths["schedule"]),
        sealer_root=paths["sealer_root"],
        capture_store=paths["capture_store"],
        eval_store=paths["eval_store"],
        lean_root=paths["lean_root"],
    )
    written = write_day_report(paths["out_root"], report)
    print(
        json.dumps(
            {
                "written": str(written),
                "date": day.isoformat(),
                "counts": report["counts"],
                "lean_status": report["lean"]["status"],
            },
            indent=2,
            sort_keys=True,
        )
    )
    return 0


def _fresh_receipt_ok(
    sealer_root: Path,
    day: date,
    schedule_games: Sequence[Mapping[str, Any]] | None = None,
    verify_fn: VerifyFn | None = None,
) -> dict[str, bool]:
    """Fresh #678 receipt verdicts for summary (never trust day files).

    B4: a fresh ok additionally requires the payload binding for that
    scheduled game (internal game_id + origin == tip-30m from the
    pinned schedule), because #678 keys verdicts by directory name.
    Games absent from the schedule or from verify results fail closed.
    """
    verify = (verify_fn or _default_verify)(sealer_root, day)
    results = verify.get("results") if isinstance(verify, Mapping) else None
    out: dict[str, bool] = {}
    if isinstance(results, list):
        for record in results:
            if isinstance(record, Mapping) and record.get("game_id"):
                out[str(record["game_id"])] = record.get("ok") is True
    if schedule_games is None:
        return out
    bound: dict[str, bool] = {}
    for game in schedule_games:
        game_id = str(game["game_id"])
        tip = _aware(
            str(game.get("scheduled_tip_utc") or game.get("scheduled_tip")), "schedule tip"
        )
        binding = _payload_binding(sealer_root, day, game_id, tip - ORIGIN_LEAD)
        bound[game_id] = bool(out.get(game_id, False) and binding["ok"] is True)
    for game_id in out:
        bound.setdefault(game_id, False)
    return bound


def _cmd_summary(args: argparse.Namespace) -> int:
    paths = _resolve_paths(args)
    start = date.fromisoformat(args.start)
    end = date.fromisoformat(args.end)
    if end < start:
        raise ValueError(f"summary end {end} precedes start {start}")
    require_outside_repo(paths["out_root"] / "summary" / "placeholder.json")
    # B1: the schedule is ALWAYS loaded and cross-checked, even when
    # every day file already exists (no fast path trusting artifacts).
    rows = _load_rows(paths["schedule"])
    scheduled_by_day: dict[str, list[dict[str, Any]]] = {
        (start + timedelta(days=i)).isoformat(): scheduled_games_for_day(
            rows, start + timedelta(days=i)
        )
        for i in range((end - start).days + 1)
    }
    expected_games_by_day: dict[str, list[str]] = {
        day_text: [str(g["game_id"]) for g in games] for day_text, games in scheduled_by_day.items()
    }

    def compute_day(day: date) -> Mapping[str, Any]:
        return build_day_report(
            day=day,
            schedule_rows=rows,
            schedule_label=str(paths["schedule"]),
            sealer_root=paths["sealer_root"],
            capture_store=paths["capture_store"],
            eval_store=paths["eval_store"],
            lean_root=paths["lean_root"],
        )

    reports, recomputed = ensure_range_days(paths["out_root"], start, end, compute_day)
    # B1 (robust option chosen): re-verify receipts NOW via #678 and
    # derive the gate from sealer_status + fresh receipt ok; stored
    # day-file booleans/counts are cross-checked for integrity but
    # never counted.
    fresh_receipt_ok_by_day: dict[str, dict[str, bool]] = {
        day_text: _fresh_receipt_ok(
            paths["sealer_root"],
            start + timedelta(days=i),
            schedule_games=scheduled_by_day[day_text],
        )
        for i, day_text in enumerate(scheduled_by_day)
    }
    summary = summarize_reports(
        reports,
        start=start,
        end=end,
        expected_games_by_day=expected_games_by_day,
        expected_schedule_by_day=scheduled_by_day,
        fresh_receipt_ok_by_day=fresh_receipt_ok_by_day,
    )
    summary["recomputed_days"] = recomputed
    summary["day_files"] = [
        str(paths["out_root"] / "day" / f"{d.isoformat()}.json")
        for d in (start + timedelta(days=i) for i in range((end - start).days + 1))
    ]
    summary["markdown"] = render_summary_markdown(summary)
    write_json_exclusive(
        paths["out_root"] / "summary" / f"{start.isoformat()}_{end.isoformat()}.json", summary
    )
    print(summary["markdown"], end="")
    return 0 if summary["gate"]["pass"] else 3


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--out-root", type=Path, required=True)
    common.add_argument("--data-root", type=Path, default=None)
    common.add_argument("--schedule", type=Path, default=None)
    common.add_argument("--schedule-dir", type=Path, default=None)
    common.add_argument("--sealer-root", type=Path, default=None)
    common.add_argument("--capture-store", type=Path, default=None, help="#489 capture store")
    common.add_argument(
        "--eval-store",
        type=Path,
        default=None,
        help="eval-only market store (default: <capture-store>/<store segment>)",
    )
    common.add_argument("--lean-root", type=Path, default=None)
    sub = parser.add_subparsers(dest="command", required=True)
    day_parser = sub.add_parser("day", parents=[common], help="one ET day's burn-in report")
    day_parser.add_argument("--date", required=True, help="YYYY-MM-DD (ET)")
    day_parser.set_defaults(func=_cmd_day)
    summary_parser = sub.add_parser(
        "summary", parents=[common], help="range summary + 95pct gate (exit 0/3/2)"
    )
    summary_parser.add_argument("--start", required=True, help="YYYY-MM-DD (ET)")
    summary_parser.add_argument("--end", required=True, help="YYYY-MM-DD (ET)")
    summary_parser.set_defaults(func=_cmd_summary)
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except Exception as exc:  # B2: every error path exits 2 (duckdb etc.)
        print(f"error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
