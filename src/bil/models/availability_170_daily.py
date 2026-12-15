"""Live daily sealer for #170 availability-aware pregame minutes forecasts (#678).

Thin live wrapper around the frozen #170 primitives: for each scheduled game on the
Eastern date of ``now`` whose T-30 origin window ``(origin, origin+5min]`` (the registered
``origin <= generated <= frozen <= origin+5min`` freeze clock) contains the current
instant and which has not been sealed yet, build the forecast *exactly as*
``availability_170_runner.run_benchmark`` does -- :func:`load_availability_day_games`
(schedule + #55 report parents), Bill Mill / ADR-0051 pragmatic roster at the origin,
postgame box captures visible at the origin via :func:`box_at` -- then seal it with
:func:`freeze_forecast`. Games whose window was missed are logged ``missed_origin`` and
are never sealed late; every decision lands in a per-day funnel JSON.

Designed to run every 2 minutes from launchd (``StartInterval 120``): sealed forecasts
are exclusive-create (idempotent re-runs report ``already_sealed``), games are decided
earliest-origin-first, heavy box loads are skipped on runs with nothing due, and each
sealed payload is RFC 3161 timestamped via :mod:`bil.evaluation.rfc3161_receipts`
(vendored freetsa -> Sectigo -> DigiCert pinned profiles; the receipt sidecar is never
trusted for verification). A TSA outage does not unseal a forecast; it is recorded in
the funnel and retried on a later run while the receipt is still missing.

Roster sources (``--roster-source auto|bill-mill|sdv``, default ``auto``): the Bill
Mill daily snapshot for the game date when present (benchmark parity), otherwise the
latest SDV ``rosters_<season>.parquet`` object captured by the daily
``postgame_github`` job in ``--store`` whose capture clock is strictly before the
earliest origin that day (see :func:`select_sdv_roster`). ``--live-feed-dir`` accepts
the #675 daily feed rebuild root (``<root>/<YYYY-MM-DD>/crosswalk``): the latest feed
dated on/before the run day is validated fail-closed (receipt output pins, all-exact
player crosswalk, manifest capture clock) and its captures carry that genuine capture
clock; with no eligible feed the frozen ``--box-dir`` logs are used and the funnel
records the fallback.

Frozen EI ratings: the minutes forecast itself does not consume EI ratings (the #170
benchmark uses them only for matched team outcomes, with pace/calibration held fixed).
The canonical benchmark snapshot is the frozen 2026-11-15 #304 artifact
``b5283bb279152a15ec90f627947ab194734ac9687aca57e8d6ff592500cbe36b/ratings.csv``.
Pass ``--ei-ratings`` to pin one explicitly: it is loaded, hashed and recorded in the
funnel, and a game is sealed only if the snapshot predates its origin (strictly
earlier-only). Omitting it records ``ei_ratings: null`` and seals minutes forecasts
without the matched-EI provenance claim. See
``docs/research/m12-v2-live-sealer-issue-678.md``.
"""

from __future__ import annotations

import argparse
import errno
import json
import os
import sys
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from email.utils import parsedate_to_datetime
from hashlib import sha256
from pathlib import Path
from typing import Any

import duckdb

from bil.data.pragmatic_roster import (
    build_snapshot_from_bill_mill,
    build_snapshot_from_sdv_parquet,
    load_local_capture_movements,
    pragmatic_roster_at,
)
from bil.evaluation import rfc3161_receipts
from bil.evaluation.rfc3161_receipts import ReceiptError
from bil.features.box_build import load_appearances
from bil.models.availability_170_runner import (
    build_box_captures_from_logs,
    load_availability_day_games,
    load_frozen_ei_snapshot,
)
from bil.models.availability_minutes import (
    EASTERN,
    BoxGameCapture,
    Pregame,
    ReportParent,
    RosterEvent,
    RosterSnapshot,
    box_at,
    forecast_minutes,
    freeze_forecast,
)

VERSION = "availability-170-daily-v1"
RECEIPT_VERSION = "availability-170-daily-receipt-v1"
ORIGIN_LEAD = timedelta(minutes=30)
FREEZE_WINDOW = timedelta(minutes=5)
CANONICAL_EI_SNAPSHOT_ID = "b5283bb279152a15ec90f627947ab194734ac9687aca57e8d6ff592500cbe36b"
FUNNEL_FILE = "funnel.json"
ROSTER_SOURCES = ("auto", "bill-mill", "sdv")


@dataclass(frozen=True)
class EiProvenance:
    """Pinned frozen EI snapshot recorded in the funnel (never refreshed mid-window)."""

    path: str
    sha256: str
    as_of: date
    snapshot_id: str


def _ei_record(ei: EiProvenance | None) -> dict[str, Any] | None:
    """JSON-serializable funnel record for a pinned EI snapshot (``as_of`` as ISO)."""
    if ei is None:
        return None
    return {
        "path": ei.path,
        "sha256": ei.sha256,
        "as_of": ei.as_of.isoformat(),
        "snapshot_id": ei.snapshot_id,
    }


def load_ei_provenance(ratings_csv: Path) -> EiProvenance:
    """Load a frozen EI ``ratings.csv`` for provenance (as in #170's matched outcomes)."""
    snapshot = load_frozen_ei_snapshot(ratings_csv)
    return EiProvenance(
        path=str(ratings_csv),
        sha256=sha256(ratings_csv.read_bytes()).hexdigest(),
        as_of=snapshot.as_of,
        snapshot_id=snapshot.snapshot_id,
    )


def validate_output_root(output_root: Path) -> Path:
    """Refuse sealed-output roots inside the repository tree."""
    resolved = output_root.expanduser().resolve()
    repo_root = Path(__file__).resolve().parents[3]
    if resolved == repo_root or repo_root in resolved.parents:
        raise ValueError(f"refusing output root inside the repository: {resolved}")
    return resolved


def season_start_year(day: date) -> int:
    """2026-27 season starts in Oct 2026; Jan-Sep belongs to the prior season start."""
    return day.year if day.month >= 10 else day.year - 1


def _load_bill_mill_day_snapshot(
    bill_mill_dir: Path, day: date, *, season_end_year: int
) -> RosterSnapshot | None:
    """Single-day Bill Mill roster snapshot, mirroring ``load_bill_mill_day_snapshots``."""
    manifest_path = bill_mill_dir / "manifest.json"
    if not manifest_path.exists():
        return None
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    meta = manifest.get(day.isoformat())
    if meta is None:
        return None
    gz_path = bill_mill_dir / f"{day.isoformat()}.json.gz"
    if not gz_path.exists():
        return None
    published = parsedate_to_datetime(meta["last_modified"]).astimezone(UTC)
    observed_raw = meta.get("project_observed_at")
    observed = datetime.fromisoformat(observed_raw).astimezone(UTC) if observed_raw else published
    built = build_snapshot_from_bill_mill(
        gz_path.read_bytes(),
        expected_sha256=str(meta["sha256"]),
        season_end_year=season_end_year,
        published_at=published,
        observed_at=observed,
    )
    return built.snapshot


@dataclass(frozen=True)
class SdvRosterSelection:
    """One captured SDV roster object selected by the strictly-earlier clock rule."""

    object_path: Path
    object_relpath: str
    observed_at: datetime
    sha256: str


def _manifest_entries(manifest_path: Path) -> list[Mapping[str, Any]]:
    try:
        body = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise ValueError(f"unreadable capture manifest {manifest_path}: {error}") from error
    entries = body.get("entries") if isinstance(body, dict) else None
    if not isinstance(entries, list):
        raise ValueError(f"capture manifest {manifest_path} has no entries list")
    return [entry for entry in entries if isinstance(entry, dict)]


def select_sdv_roster(
    store: Path, *, before: datetime, season_end_year: int
) -> SdvRosterSelection | None:
    """Latest daily ``sdv_nba_rosters`` capture in ``store`` strictly before ``before``.

    Scans ``captures/postgame_github/*/manifest.json`` (the installed daily job
    captures ``rosters_<season_end_year>.parquet`` at ~08:30 UTC). Only entries with
    ``ok`` and a matching season URL qualify; ``observed_utc`` must be strictly
    earlier than ``before`` (callers pass the earliest T-30 origin of the day, so a
    replay can never select a roster captured after its origin). The selected object
    is hash-verified (fail closed on corruption, as for movement objects).
    """
    if before.utcoffset() is None:
        raise ValueError("SDV roster cutoff must include a timezone")
    captures_dir = store / "captures" / "postgame_github"
    if not captures_dir.exists():
        return None
    suffix = f"/rosters_{season_end_year}.parquet"
    best: tuple[datetime, str, str] | None = None
    for manifest_path in sorted(captures_dir.glob("*/manifest.json")):
        for entry in _manifest_entries(manifest_path):
            if entry.get("key") != "sdv_nba_rosters" or entry.get("ok") is not True:
                continue
            if not str(entry.get("url", "")).endswith(suffix):
                continue
            observed_raw = entry.get("observed_utc")
            if not isinstance(observed_raw, str):
                continue
            observed = datetime.fromisoformat(observed_raw.replace("Z", "+00:00"))
            if observed.utcoffset() is None or not observed < before:
                continue
            relpath = str(entry.get("object_relpath", ""))
            digest = str(entry.get("sha256", ""))
            if not relpath or not digest:
                continue
            candidate = (observed, digest, relpath)
            if best is None or candidate > best:
                best = candidate
    if best is None:
        return None
    observed, digest, relpath = best
    object_file = store / relpath
    if not object_file.exists():
        raise FileNotFoundError(f"selected SDV roster object is missing: {object_file}")
    if sha256(object_file.read_bytes()).hexdigest() != digest:
        raise ValueError(f"corrupt SDV roster object (SHA-256 mismatch): {object_file}")
    return SdvRosterSelection(object_file, relpath, observed, digest)


def load_sdv_roster_snapshot(
    store: Path, *, before: datetime, season_end_year: int
) -> tuple[RosterSnapshot, SdvRosterSelection] | None:
    """Build the ADR-0051 roster snapshot from the selected SDV capture (or ``None``)."""
    selection = select_sdv_roster(store, before=before, season_end_year=season_end_year)
    if selection is None:
        return None
    built = build_snapshot_from_sdv_parquet(
        selection.object_path,
        observed_at=selection.observed_at,
        effective_at=selection.observed_at,
    )
    return built.snapshot, selection


@dataclass(frozen=True)
class LiveFeedSelection:
    """One validated #675 live-feed rebuild selected for the run day."""

    feed_date: date
    dated_dir: Path
    crosswalk_dir: Path
    available_at: datetime
    player_logs_sha256: str


def _validate_live_feed_dir(dated_dir: Path) -> LiveFeedSelection:
    """Validate one dated feed dir fail-closed; return its selection record."""
    feed_date = date.fromisoformat(dated_dir.name)
    crosswalk_dir = dated_dir / "crosswalk"
    receipt_path = dated_dir / "receipt.json"
    if not receipt_path.exists():
        raise ValueError(f"live-feed {dated_dir.name} has no receipt.json (fail closed)")
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    pin = receipt.get("outputs", {}).get("crosswalk/player_game_logs.parquet", {})
    pin_sha = pin.get("sha256") if isinstance(pin, dict) else None
    actual_sha = sha256((crosswalk_dir / "player_game_logs.parquet").read_bytes()).hexdigest()
    if pin_sha != actual_sha:
        raise ValueError(f"live-feed {dated_dir.name} player-logs SHA-256 pin mismatch")
    statuses = receipt.get("crosswalk_assert", {}).get("player_status_counts", {})
    if not statuses or set(statuses) != {"exact"}:
        raise ValueError(f"live-feed {dated_dir.name} player crosswalk is not all-exact")
    manifest_path = crosswalk_dir / "crosswalk_manifest.json"
    if not manifest_path.exists():
        raise ValueError(f"live-feed {dated_dir.name} has no crosswalk manifest")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    available_raw = manifest.get("clocks", {}).get("available_at_utc")
    if not isinstance(available_raw, str):
        raise ValueError(f"live-feed {dated_dir.name} manifest lacks clocks.available_at_utc")
    available_at = datetime.fromisoformat(available_raw.replace("Z", "+00:00"))
    if available_at.utcoffset() is None:
        raise ValueError(f"live-feed {dated_dir.name} capture clock has no timezone")
    return LiveFeedSelection(feed_date, dated_dir, crosswalk_dir, available_at, actual_sha)


def select_live_feed(
    root: Path, *, day: date, earliest_origin: datetime | None = None
) -> LiveFeedSelection | None:
    """Latest eligible ``<root>/<date>/crosswalk``, validated fail-closed (B2).

    Validation per candidate: the dated dir's ``receipt.json`` must pin
    ``player_game_logs.parquet`` to the file's SHA-256 and assert an
    all-``exact`` player crosswalk (corruption raises); the capture clock is
    the crosswalk manifest's ``clocks.available_at_utc`` (the genuine
    ``postgame_github`` capture instant, used as every feed capture's
    ``available_at``). Candidates are tried newest-first; a feed whose capture
    clock is after ``earliest_origin`` is skipped (walk back to an older
    feed) because ``box_at`` would silently discard every feed game for that
    origin and seal a degraded previous-season baseline. A missing root
    raises; no eligible dated dir returns ``None`` (caller falls back to the
    frozen box dir and records it).
    """
    if earliest_origin is not None and earliest_origin.utcoffset() is None:
        raise ValueError("live-feed earliest-origin cutoff must include a timezone")
    if not root.exists():
        raise FileNotFoundError(f"live-feed root not found: {root}")
    eligible: list[tuple[date, Path]] = []
    for child in sorted(p for p in root.iterdir() if p.is_dir()):
        try:
            feed_date = date.fromisoformat(child.name)
        except ValueError:
            continue
        if feed_date <= day and (child / "crosswalk" / "player_game_logs.parquet").exists():
            eligible.append((feed_date, child))
    for feed_date, dated_dir in sorted(eligible, reverse=True):
        selection = _validate_live_feed_dir(dated_dir)
        if earliest_origin is None or selection.available_at <= earliest_origin:
            return selection
    return None


def _attempt_receipt(
    sealed_dir: Path,
    *,
    certs: Path | None,
    openssl: str | None,
) -> dict[str, Any]:
    """Timestamp a sealed forecast (or report why not); never deletes the forecast."""
    payload = sealed_dir / "forecast.json"
    record: dict[str, Any] = {
        "payload_sha256": sha256(payload.read_bytes()).hexdigest(),
        "tsa_status": "pending",
    }
    if (sealed_dir / "forecast.tsr").exists():
        record["tsa_status"] = "existing"
        return record
    try:
        signed_at, tsa_id, attempts = rfc3161_receipts.timestamp_with_fallback(
            sealed_dir, payload, certs, openssl
        )
    except (ReceiptError, OSError) as error:
        record.update(tsa_status="failed", tsa_reason=str(error)[:500])
        return record
    record.update(
        tsa_status="verified",
        tsa_id=tsa_id,
        tsa_signed_at=signed_at.isoformat(),
        attempts=attempts,
    )
    sidecar: dict[str, Any] = {
        "version": RECEIPT_VERSION,
        "payload_file": "forecast.json",
        "payload_sha256": record["payload_sha256"],
        "receipt_file": "forecast.tsr",
        "tsa_id": tsa_id,
        "signed_at": signed_at.isoformat(),
        "attempts": attempts,
    }
    try:
        with (sealed_dir / "receipt.json").open("x", encoding="utf-8") as stream:
            stream.write(json.dumps(sidecar, indent=2, sort_keys=True) + "\n")
    except FileExistsError:
        pass
    return record


def _teams_from_payload(payload: Path) -> dict[str, Any]:
    """Coverage summary read back from a sealed payload (for ``already_sealed``)."""
    try:
        body = json.loads(payload.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    teams = body.get("teams") if isinstance(body, dict) else None
    if not isinstance(teams, dict):
        return {}
    summary: dict[str, Any] = {}
    for team, entry in sorted(teams.items()):
        if isinstance(entry, dict):
            summary[team] = {
                "coverage": entry.get("coverage"),
                "trade_seeds": entry.get("trade_seeds"),
                "cold_roster_players": entry.get("cold_roster_players"),
                "unmatched_players": entry.get("unmatched_players", []),
            }
    return summary


def process_games(
    games: Sequence[Pregame],
    parents: Sequence[ReportParent],
    roster_snapshot: RosterSnapshot | None,
    movements: Sequence[RosterEvent],
    captures: Sequence[BoxGameCapture],
    *,
    day: date,
    output_root: Path,
    clock: Callable[[], datetime],
    ei: EiProvenance | None = None,
    timestamp_receipts: bool = True,
    timestamp_budget_seconds: float = 120.0,
    certs: Path | None = None,
    openssl: str | None = None,
) -> dict[str, Any]:
    """Decide and (when due) seal one day's games; return per-game funnel records.

    ``clock`` is the run instant: the wall clock live, or the fixed ``--now`` instant
    for a rehearsal replay. A game is sealed only when the instant at decision time,
    ``generated_at`` and ``frozen_at`` all lie in ``[origin, origin+5min]``.

    Two phases (review B1): every game is decided/sealed first -- TSA attempts can
    burn up to ~60 s each and must never consume a later game's freeze window --
    then a receipt pass timestamps newly sealed payloads and retries missing
    receipts for previously sealed games, bounded by ``timestamp_budget_seconds``
    of clock time for the whole pass (remaining games record
    ``tsa_status: budget_exhausted`` and retry next run).
    """
    root = validate_output_root(output_root)
    day_dir = root / day.isoformat()
    decisions: dict[str, dict[str, Any]] = {}
    receipt_pending: list[tuple[dict[str, Any], Path]] = []
    # Earliest-deadline-first: when several origins share one freeze window, the
    # game whose origin+5min deadline expires first is sealed first.
    for game in sorted(games, key=lambda g: (g.scheduled_tip, g.game_id)):
        origin = game.scheduled_tip - ORIGIN_LEAD
        target = day_dir / game.game_id
        record: dict[str, Any] = {
            "game_id": game.game_id,
            "matchup": game.matchup,
            "scheduled_tip": game.scheduled_tip.isoformat(),
            "origin": origin.isoformat(),
            "status": "pending",
        }
        decisions[game.game_id] = record
        now = clock()
        if now.utcoffset() is None:
            raise ValueError("daily sealer clocks must include a timezone")
        payload = target / "forecast.json"
        if payload.exists():
            record["status"] = "already_sealed"
            record["forecast_sha256"] = sha256(payload.read_bytes()).hexdigest()
            teams = _teams_from_payload(payload)
            if teams:
                record["teams"] = teams
            if timestamp_receipts:
                receipt_pending.append((record, target))
            continue
        if now < origin:
            record["status"] = "pending_future_origin"
            continue
        if now > origin + FREEZE_WINDOW:
            record["status"] = "missed_origin"
            continue
        if game.schedule_available_at > origin:
            record["status"] = "late_schedule"
            record["detail"] = "schedule_available_at is after the T-30 origin"
            continue
        if roster_snapshot is None:
            record["status"] = "no_roster_snapshot"
            record["detail"] = "no eligible roster snapshot for this date (Bill Mill/SDV)"
            continue
        if ei is not None and ei.as_of >= origin.astimezone(EASTERN).date():
            record["status"] = "ei_not_predating_origin"
            record["detail"] = f"EI snapshot as_of {ei.as_of} is not before the origin"
            continue
        if not captures:
            # Never seal a degraded forecast from an empty box index (e.g. the game
            # became due after this run's lazy-load check); the next run retries.
            record["status"] = "error"
            record["detail"] = "no box captures loaded for this run"
            continue
        try:
            roster_res = pragmatic_roster_at(roster_snapshot, movements, origin)
            generated_at = clock()
            if generated_at > origin + FREEZE_WINDOW:
                record["status"] = "missed_origin"
                record["detail"] = "input resolution consumed the freeze window"
                continue
            # B2 guard: never seal a previous-season-only baseline when current-season
            # captures exist but none is visible at this origin (e.g. a live feed
            # stamped after the origin). No current-season captures at all keeps the
            # registered prev-season fallback for the season's first games.
            origin_day = origin.astimezone(EASTERN).date()
            current = [c for c in captures if c.season == game.season]
            visible_current = any(
                c.available_at <= origin and c.rows and c.rows[0].game_date < origin_day
                for c in current
            )
            if current and not visible_current:
                raise ValueError(
                    "current-season box captures exist but none is visible at the origin"
                )
            forecast = forecast_minutes(
                game,
                roster_res.roster,
                box_at(captures, origin),
                parents,
                generated_at,
                allow_unmatched_players=True,
            )
            frozen_at = clock()
            payload_sha256 = freeze_forecast(forecast, target, frozen_at)
        except OSError as error:
            # Concurrent-run race on the exclusive-create publish (EEXIST from
            # freeze_forecast's existence check, ENOTEMPTY from its atomic rename):
            # the winner's payload is authoritative once its bytes are present.
            if not isinstance(error, FileExistsError) and error.errno not in (
                errno.EEXIST,
                errno.ENOTEMPTY,
            ):
                raise
            if not payload.exists():
                record["status"] = "error"
                record["detail"] = f"target exists without forecast.json ({error})"[:500]
                continue
            record["status"] = "already_sealed"
            record["forecast_sha256"] = sha256(payload.read_bytes()).hexdigest()
            teams = _teams_from_payload(payload)
            if teams:
                record["teams"] = teams
            if timestamp_receipts:
                receipt_pending.append((record, target))
            continue
        except ValueError as error:
            message = str(error)
            if "deadline" in message or "outside the registered pregame clock" in message:
                record["status"] = "missed_origin"
            else:
                record["status"] = "error"
            record["detail"] = message[:500]
            continue
        record["status"] = "sealed"
        record["forecast_sha256"] = payload_sha256
        record["generated_at"] = generated_at.isoformat()
        record["frozen_at"] = frozen_at.isoformat()
        record["unmatched_movements"] = len(roster_res.unmatched_movements)
        record["teams"] = {
            team: {
                "coverage": team_forecast.coverage,
                "trade_seeds": team_forecast.trade_seeds,
                "cold_roster_players": team_forecast.cold_roster_players,
                "unmatched_players": list(team_forecast.unmatched_players),
            }
            for team, team_forecast in sorted(forecast.teams.items())
        }
        if timestamp_receipts:
            receipt_pending.append((record, target))
    # Phase 2 (B1): receipts only after every game is decided/sealed, under a
    # bounded per-run TSA budget so a slow/down TSA can never delay sealing.
    if timestamp_receipts and receipt_pending:
        phase_started = clock()
        for record, target in receipt_pending:
            elapsed = (clock() - phase_started).total_seconds()
            if elapsed > timestamp_budget_seconds:
                record.update(
                    tsa_status="budget_exhausted",
                    tsa_reason=(
                        f"per-run TSA budget {timestamp_budget_seconds:g}s exhausted "
                        f"({elapsed:.0f}s); retries next run"
                    ),
                )
                continue
            record.update(_attempt_receipt(target, certs=certs, openssl=openssl))
    counts = Counter(record["status"] for record in decisions.values())
    return {"decisions": decisions, "counts": dict(sorted(counts.items()))}


def _merge_funnel(
    output_root: Path,
    day: date,
    *,
    run_record: Mapping[str, Any],
    decisions: Mapping[str, Mapping[str, Any]],
    provenance: Mapping[str, Any],
) -> dict[str, Any]:
    """Merge one run into ``<output_root>/<day>/funnel.json`` (atomic replace)."""
    day_dir = output_root / day.isoformat()
    day_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = day_dir / FUNNEL_FILE
    funnel: dict[str, Any]
    if path.exists():
        funnel = json.loads(path.read_text(encoding="utf-8"))
        if funnel.get("date") != day.isoformat():
            raise ValueError(f"funnel date mismatch in {path}")
    else:
        funnel = {
            "version": VERSION,
            "date": day.isoformat(),
            "games": {},
            "runs": [],
        }
    # Merge, never blindly overwrite: an idle run (box not loaded, roster None)
    # must not erase which feed/roster sealed the day's games.
    merged: dict[str, Any] = dict(funnel.get("provenance", {}))
    for key, value in provenance.items():
        old = merged.get(key)
        if value is None and old is not None:
            continue
        if (
            key == "box"
            and isinstance(value, Mapping)
            and value.get("source") == "not-loaded"
            and isinstance(old, Mapping)
            and old.get("source") not in (None, "not-loaded")
        ):
            continue
        merged[key] = value
    funnel["provenance"] = merged
    games: dict[str, Any] = funnel.setdefault("games", {})
    for game_id, record in decisions.items():
        games[game_id] = dict(record)
    funnel["counts"] = dict(sorted(Counter(record["status"] for record in games.values()).items()))
    runs: list[Any] = funnel.setdefault("runs", [])
    runs.append(dict(run_record))
    funnel["run_count"] = len(runs)
    temporary = day_dir / f".{FUNNEL_FILE}.{os.getpid()}.tmp"
    temporary.write_text(json.dumps(funnel, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    temporary.replace(path)
    return funnel


def _captures_for_season_dir(
    directory: Path, *, season_start_year: int, available_at: datetime | None = None
) -> list[BoxGameCapture]:
    """Captures for one box-log dir, as ``run_benchmark`` builds them.

    With ``available_at`` given (live-feed path), every capture carries that genuine
    feed-capture clock instead of the synthesized next-morning clock.
    """
    if not (directory / "player_game_logs.parquet").exists():
        raise FileNotFoundError(f"box logs not found under {directory}")
    with duckdb.connect() as conn:
        apps, _ = load_appearances(conn, directory, season_start_year=season_start_year)
    source_sha = sha256((directory / "player_game_logs.parquet").read_bytes()).hexdigest()
    captures = build_box_captures_from_logs(
        apps, season=season_start_year, source_sha256=source_sha
    )
    if available_at is not None:
        captures = [replace(capture, available_at=available_at) for capture in captures]
    return captures


def _load_box_captures(box_prev_dir: Path, box_dir: Path, *, season: int) -> list[BoxGameCapture]:
    """Box captures exactly as ``run_benchmark`` builds them (2025 + 2026 logs)."""
    return _captures_for_season_dir(
        box_prev_dir, season_start_year=season - 1
    ) + _captures_for_season_dir(box_dir, season_start_year=season)


def _resolve_box_captures(
    *,
    live_feed_dir: Path | None,
    day: date,
    earliest_origin: datetime | None = None,
    box_prev_dir: Path,
    box_dir: Path,
    season: int,
) -> tuple[list[BoxGameCapture], dict[str, Any]]:
    """Current-season captures from the #675 live feed when eligible, else frozen logs.

    The feed is selected/validated even when the caller ends up not loading captures
    (see ``select_live_feed``); this helper performs the load and reports provenance.
    """
    provenance: dict[str, Any] = {"source": "frozen-box-dir", "box_dir": str(box_dir)}
    if live_feed_dir is None:
        return _load_box_captures(box_prev_dir, box_dir, season=season), provenance
    provenance["live_feed_root"] = str(live_feed_dir)
    selection = select_live_feed(live_feed_dir, day=day, earliest_origin=earliest_origin)
    if selection is None:
        provenance["live_feed_eligible"] = None
        provenance["fallback"] = "no live-feed dated on/before the run day; frozen box-dir used"
        return _load_box_captures(box_prev_dir, box_dir, season=season), provenance
    current = _captures_for_season_dir(
        selection.crosswalk_dir,
        season_start_year=season,
        available_at=selection.available_at,
    )
    previous = _captures_for_season_dir(box_prev_dir, season_start_year=season - 1)
    provenance.update(
        source="live-feed",
        live_feed_date=selection.feed_date.isoformat(),
        live_feed_crosswalk=str(selection.crosswalk_dir),
        live_feed_available_at=selection.available_at.isoformat(),
        live_feed_player_logs_sha256=selection.player_logs_sha256,
    )
    return previous + current, provenance


def run_daily(
    *,
    availability_root: Path,
    store: Path,
    output_root: Path,
    now: datetime | None,
    ei_ratings: Path | None,
    bill_mill_dir: Path,
    box_prev_dir: Path,
    box_dir: Path,
    season: int | None = None,
    roster_source: str = "auto",
    live_feed_dir: Path | None = None,
    timestamp_budget_seconds: float = 120.0,
    timestamp_receipts: bool = True,
    certs: Path | None = None,
    openssl: str | None = None,
) -> dict[str, Any]:
    """Run one sealer pass for the Eastern date of ``now`` (wall clock when ``None``)."""
    if roster_source not in ROSTER_SOURCES:
        raise ValueError(
            f"unknown roster source {roster_source!r}; expected one of {ROSTER_SOURCES}"
        )
    root = validate_output_root(output_root)
    replay = now is not None
    started_at = now if replay else datetime.now(UTC)
    if started_at is None or started_at.utcoffset() is None:
        raise ValueError("--now / run clocks must include a timezone")
    clock: Callable[[], datetime] = (lambda: started_at) if replay else (lambda: datetime.now(UTC))
    day = started_at.astimezone(EASTERN).date()
    season_year = season if season is not None else season_start_year(day)
    games, parents = load_availability_day_games(availability_root, day, season=season_year)
    # Roster: Bill Mill day snapshot when present (benchmark parity); otherwise the
    # latest SDV roster captured strictly before today's earliest origin.
    origins = [game.scheduled_tip - ORIGIN_LEAD for game in games]
    cutoff = min(origins) if origins else started_at
    snapshot: RosterSnapshot | None = None
    roster_used: str | None = None
    bill_mill_rejected: str | None = None
    sdv_selection: SdvRosterSelection | None = None
    if roster_source in ("auto", "bill-mill"):
        snapshot = _load_bill_mill_day_snapshot(bill_mill_dir, day, season_end_year=season_year + 1)
        roster_used = "bill-mill" if snapshot is not None else None
        if snapshot is not None and not (
            snapshot.available_at <= cutoff and snapshot.effective_at <= cutoff
        ):
            # Present but not yet eligible at the earliest origin: in auto mode
            # fall through to the SDV capture instead of funneling every game.
            bill_mill_rejected = (
                f"available_at {snapshot.available_at.isoformat()} / effective_at "
                f"{snapshot.effective_at.isoformat()} after earliest origin {cutoff.isoformat()}"
            )
            snapshot = None
            roster_used = None
    if snapshot is None and roster_source in ("auto", "sdv"):
        loaded = load_sdv_roster_snapshot(store, before=cutoff, season_end_year=season_year + 1)
        if loaded is not None:
            snapshot, sdv_selection = loaded
            roster_used = "sdv-postgame-github"
    movements = (
        load_local_capture_movements(store, since_date=date(season_year, 10, 1))[0]
        if store.exists()
        else []
    )
    # Live-feed selection/validation always runs when requested (fail closed on a
    # corrupt feed even on idle runs); the comparatively heavy capture load runs
    # only when a game is due right now -- pending/missed/already-sealed decisions
    # need no box history, and the next 120 s run re-checks the window.
    feed_selection: LiveFeedSelection | None = None
    if live_feed_dir is not None:
        feed_selection = select_live_feed(live_feed_dir, day=day, earliest_origin=cutoff)
    due_now = any(origin <= clock() <= origin + FREEZE_WINDOW for origin in origins)
    if due_now:
        captures, box_provenance = _resolve_box_captures(
            live_feed_dir=live_feed_dir,
            day=day,
            earliest_origin=cutoff,
            box_prev_dir=box_prev_dir,
            box_dir=box_dir,
            season=season_year,
        )
    else:
        captures = []
        box_provenance = {
            "source": "not-loaded",
            "detail": "no game due at load time; box captures skipped this run",
            "live_feed_date": feed_selection.feed_date.isoformat() if feed_selection else None,
        }
    ei = load_ei_provenance(ei_ratings) if ei_ratings is not None else None
    result = process_games(
        games,
        parents,
        snapshot,
        movements,
        captures,
        day=day,
        output_root=root,
        clock=clock,
        ei=ei,
        timestamp_receipts=timestamp_receipts,
        timestamp_budget_seconds=timestamp_budget_seconds,
        certs=certs,
        openssl=openssl,
    )
    run_record = {
        "started_at": started_at.isoformat(),
        "replay": replay,
        "counts": result["counts"],
        "games_considered": len(games),
        "box_source": box_provenance.get("source"),
        "roster_source_used": roster_used,
    }
    funnel = _merge_funnel(
        root,
        day,
        run_record=run_record,
        decisions=result["decisions"],
        provenance={
            "availability_root": str(availability_root),
            "store": str(store),
            "bill_mill_dir": str(bill_mill_dir),
            "roster_source_requested": roster_source,
            "roster_source_used": roster_used,
            "bill_mill_rejected": bill_mill_rejected,
            "roster_snapshot_sha256": snapshot.sha256 if snapshot is not None else None,
            "roster_available_at": snapshot.available_at.isoformat() if snapshot else None,
            "sdv_roster": (
                {
                    "object_relpath": sdv_selection.object_relpath,
                    "observed_at": sdv_selection.observed_at.isoformat(),
                    "sha256": sdv_selection.sha256,
                }
                if sdv_selection is not None
                else None
            ),
            "box_prev_dir": str(box_prev_dir),
            "box_dir": str(box_dir),
            "box": box_provenance,
            "season": season_year,
            "ei_ratings": _ei_record(ei),
            "ei_ratings_as_of": ei.as_of.isoformat() if ei is not None else None,
            "timestamp_receipts": timestamp_receipts,
            "timestamp_budget_seconds": timestamp_budget_seconds,
        },
    )
    return {
        "date": day.isoformat(),
        "funnel_path": str(root / day.isoformat() / FUNNEL_FILE),
        "counts": funnel["counts"],
        "run_count": funnel["run_count"],
        "games": len(games),
        "replay": replay,
    }


DEFAULT_TIMESTAMP_SLA = timedelta(hours=24)


def _payload_window(payload: Path) -> tuple[datetime, datetime, datetime]:
    """(origin, generated_at, frozen_at) parsed from a sealed payload."""
    body = json.loads(payload.read_text(encoding="utf-8"))
    return (
        datetime.fromisoformat(body["origin"]),
        datetime.fromisoformat(body["generated_at"]),
        datetime.fromisoformat(body["frozen_at"]),
    )


def verify_sealed_day(
    output_root: Path,
    day: date,
    *,
    certs: Path | None = None,
    openssl: str | None = None,
    timestamp_sla: timedelta = DEFAULT_TIMESTAMP_SLA,
) -> dict[str, Any]:
    """Offline-verify sealed forecasts: token chain *and* freeze/timestamp windows.

    ``ok`` requires all of: the RFC 3161 chain verifies against a pinned profile;
    the payload clocks satisfy ``origin <= generated <= frozen <= origin+5min``;
    and the token's signed time lies in ``[frozen_at, frozen_at + sla]`` (live
    receipts arrive seconds after sealing; the 24 h default absorbs TSA outages
    with bounded retries, and --timestamp-sla-hours can tighten it). Chain and
    window verdicts are reported separately (``chain_ok``/``window_ok``) so a
    late-but-genuine receipt is distinguishable from a forged payload.
    """
    root = validate_output_root(output_root)
    day_dir = root / day.isoformat()
    results: list[dict[str, Any]] = []
    if day_dir.exists():
        for sealed_dir in sorted(p for p in day_dir.iterdir() if p.is_dir()):
            record: dict[str, Any] = {"game_id": sealed_dir.name, "ok": False}
            payload = sealed_dir / "forecast.json"
            receipt = sealed_dir / "forecast.tsr"
            if not payload.exists() or not receipt.exists():
                record["reason"] = "missing forecast or receipt"
                results.append(record)
                continue
            record["forecast_sha256"] = sha256(payload.read_bytes()).hexdigest()
            try:
                signed_at, tsa_id = rfc3161_receipts.verify_sealed_receipt(
                    sealed_dir, certs, openssl
                )
            except (ReceiptError, OSError) as error:
                record["reason"] = str(error)[:500]
                results.append(record)
                continue
            record.update(chain_ok=True, tsa_id=tsa_id, signed_at=signed_at.isoformat())
            try:
                origin, generated_at, frozen_at = _payload_window(payload)
            except (OSError, ValueError, KeyError, TypeError) as error:
                record["reason"] = f"unreadable payload clocks: {error}"[:500]
                results.append(record)
                continue
            window_ok = (
                origin <= generated_at <= frozen_at <= origin + FREEZE_WINDOW
                and frozen_at <= signed_at <= frozen_at + timestamp_sla
            )
            record["window_ok"] = window_ok
            record["signed_lag_seconds"] = (signed_at - frozen_at).total_seconds()
            if window_ok:
                record["ok"] = True
            else:
                record["reason"] = (
                    "freeze/timestamp window violation: "
                    f"origin={origin.isoformat()} generated={generated_at.isoformat()} "
                    f"frozen={frozen_at.isoformat()} signed={signed_at.isoformat()} "
                    f"sla={timestamp_sla.total_seconds():g}s"
                )
            results.append(record)
    return {
        "date": day.isoformat(),
        "sealed": len(results),
        "verified": sum(1 for record in results if record["ok"]),
        "chain_verified": sum(1 for record in results if record.get("chain_ok")),
        "results": results,
    }


def _parse_now(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.utcoffset() is None:
        raise ValueError("--now must include a timezone offset (e.g. 2026-11-28T21:32:00Z)")
    return parsed.astimezone(UTC)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Seal #170 availability forecasts at the T-30 origin (launchd every 2 min)"
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    run_parser = subparsers.add_parser("run", help="seal any due games for today (idempotent)")
    run_parser.add_argument("--availability-root", type=Path, required=True)
    run_parser.add_argument(
        "--store",
        type=Path,
        required=True,
        help="local capture store (NBA_Player_Movement movements)",
    )
    run_parser.add_argument("--output-root", type=Path, required=True)
    run_parser.add_argument(
        "--now",
        type=str,
        default=None,
        help="replay clock override with timezone (default: wall clock)",
    )
    run_parser.add_argument(
        "--ei-ratings",
        type=Path,
        default=None,
        help="frozen EI ratings.csv to pin in the funnel provenance",
    )
    run_parser.add_argument(
        "--bill-mill-dir",
        type=Path,
        default=Path("data/raw/bill-mill-roster-observations/alias-study-v1"),
    )
    run_parser.add_argument(
        "--box-prev-dir", type=Path, default=Path("data/raw/2025-26/issue-133-r3-v1")
    )
    run_parser.add_argument(
        "--box-dir",
        type=Path,
        default=Path("data/processed/2026-27/issue-303-espn-box-crosswalk-v1"),
    )
    run_parser.add_argument(
        "--roster-source",
        choices=ROSTER_SOURCES,
        default="auto",
        help="bill-mill day snapshot, SDV postgame roster capture, or auto (default)",
    )
    run_parser.add_argument(
        "--live-feed-dir",
        type=Path,
        default=None,
        help="#675 live-feed root (<date>/crosswalk); validated fail-closed when given",
    )
    run_parser.add_argument("--season", type=int, default=None)
    run_parser.add_argument(
        "--no-timestamp", action="store_true", help="seal without attempting an RFC 3161 receipt"
    )
    run_parser.add_argument(
        "--timestamp-budget-seconds",
        type=float,
        default=120.0,
        help="per-run TSA budget for the post-sealing receipt pass (seconds)",
    )
    run_parser.add_argument("--certs", type=Path, default=None)
    run_parser.add_argument("--openssl", type=str, default=None)
    verify_parser = subparsers.add_parser(
        "verify", help="offline-verify sealed forecast receipts for one date"
    )
    verify_parser.add_argument("--output-root", type=Path, required=True)
    verify_parser.add_argument(
        "--date", type=str, default=None, help="YYYY-MM-DD (default: today, America/New_York)"
    )
    verify_parser.add_argument("--certs", type=Path, default=None)
    verify_parser.add_argument("--openssl", type=str, default=None)
    verify_parser.add_argument(
        "--timestamp-sla-hours",
        type=float,
        default=24.0,
        help="max signed_at lag after frozen_at for window_ok (default 24h)",
    )
    args = parser.parse_args(argv)
    try:
        if args.command == "run":
            summary = run_daily(
                availability_root=args.availability_root,
                store=args.store,
                output_root=args.output_root,
                now=_parse_now(args.now) if args.now else None,
                ei_ratings=args.ei_ratings,
                bill_mill_dir=args.bill_mill_dir,
                box_prev_dir=args.box_prev_dir,
                box_dir=args.box_dir,
                season=args.season,
                roster_source=args.roster_source,
                live_feed_dir=args.live_feed_dir,
                timestamp_budget_seconds=args.timestamp_budget_seconds,
                timestamp_receipts=not args.no_timestamp,
                certs=args.certs,
                openssl=args.openssl,
            )
            print(json.dumps(summary, indent=2, sort_keys=True))
            return 0
        day = (
            date.fromisoformat(args.date)
            if args.date
            else datetime.now(UTC).astimezone(EASTERN).date()
        )
        summary = verify_sealed_day(
            args.output_root,
            day,
            certs=args.certs,
            openssl=args.openssl,
            timestamp_sla=timedelta(hours=args.timestamp_sla_hours),
        )
        print(json.dumps(summary, indent=2, sort_keys=True))
        return 0 if summary["verified"] == summary["sealed"] else 1
    except (ValueError, FileNotFoundError, OSError) as error:
        print(f"availability_170_daily: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
