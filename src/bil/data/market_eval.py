"""Evaluation-only closing-line store (#489, ADR-0051): ESPN spreads/totals, segregated.

Market lines are captured pre-tip from the ESPN scoreboard and persisted under a
separate store root (``data/raw/external/market-eval/`` or a ``market-eval``
partition of the local-capture store) with immutable content-addressed payloads
and per-capture manifests. They exist **only** as an independent evaluation
benchmark (BIL vs closing market): training/feature code must never import this
module or read this store — enforced by tests/test_market_eval_lineage.py.

Guardrails:
* Captures must be strictly before the event's tip time (scheduled tip from the
  scoreboard event date, or an explicit tip map). Post-tip or tip-unknown rows
  are rejected and counted, never stored as closing lines.
* Timestamps must be timezone-aware; naive clocks are refused.
* The parser is defensive about the ESPN odds shape: provider-reported fields
  are recorded verbatim, and the derived home spread is labelled by basis
  (parsed from the ``details`` string when possible). The raw spread field is
  retained for audit.

Stdlib-only, like local_capture, so the Mac mini runtime can carry it.
"""

from __future__ import annotations

import json
import os
import re
import stat
from collections.abc import Mapping
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from typing import Any

VERSION = "market-eval-adr-0051-v1"
_DETAILS_RE = re.compile(r"^([A-Z]{2,4})\s+([+-]\d+(?:\.\d+)?)$")


def _aware(value: datetime, label: str) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{label} must be timezone-aware")
    return value.astimezone(UTC)


def _iso(value: datetime) -> str:
    return _aware(value, "timestamp").isoformat().replace("+00:00", "Z")


def _parse_tip(raw: Any) -> datetime | None:
    if not isinstance(raw, str) or not raw:
        return None
    text = raw.strip().replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return parsed.astimezone(UTC) if parsed.tzinfo is not None else None


def _num(value: Any) -> float | None:
    try:
        return float(value) if value is not None and value != "" else None
    except (TypeError, ValueError):
        return None


def _home_spread(
    odds: Mapping[str, Any], home_abbr: str | None, away_abbr: str | None
) -> tuple[float | None, str]:
    """(home spread, basis) from the favorite-relative `details` string.

    The abbreviation must match the home or away competitor; anything else is
    ``unavailable`` rather than guessed. The raw ``spread`` field is recorded
    verbatim but never sign-assumed (its convention is unverified live).
    """
    details = odds.get("details")
    if isinstance(details, str) and home_abbr and away_abbr:
        match = _DETAILS_RE.match(details.strip())
        if match:
            value = float(match.group(2))
            if match.group(1) == home_abbr:
                return value, "details"
            if match.group(1) == away_abbr:
                return -value, "details"
    return None, "unavailable"


def parse_scoreboard_lines(
    payload: bytes,
) -> tuple[list[dict[str, Any]], dict[str, datetime]]:
    """Parse ESPN scoreboard odds into per-event line rows plus event tip times.

    Returns (rows, tips) where rows carry ESPN ids and provider-reported fields;
    ``tips`` maps espn event id -> scheduled tip (aware UTC) when parseable.
    Rows without an odds block are omitted (coverage is the caller's manifest).
    """
    data = json.loads(payload.decode("utf-8"))
    rows: list[dict[str, Any]] = []
    tips: dict[str, datetime] = {}
    events = data.get("events") if isinstance(data, dict) else None
    if not isinstance(events, list):
        return rows, tips
    for event in events:
        if not isinstance(event, dict):
            continue
        event_id = str(event.get("id", ""))
        tip = _parse_tip(event.get("date"))
        if event_id and tip is not None:
            tips[event_id] = tip
        competitions = event.get("competitions") or []
        competition = competitions[0] if competitions and isinstance(competitions[0], dict) else {}
        competitors = competition.get("competitors") or []
        home_abbr = away_abbr = home_id = away_id = None
        moneyline: dict[str, Any] = {}
        for competitor in competitors:
            if not isinstance(competitor, dict):
                continue
            team = competitor.get("team") or {}
            if competitor.get("homeAway") == "home":
                home_abbr = team.get("abbreviation")
                home_id = team.get("id")
            elif competitor.get("homeAway") == "away":
                away_abbr = team.get("abbreviation")
                away_id = team.get("id")
        odds_list = competition.get("odds") or []
        for odds in odds_list:
            if not isinstance(odds, dict):
                continue
            provider = (odds.get("provider") or {}).get("name") or "unknown"
            moneyline = odds.get("moneyline") or {}
            home_spread, basis = _home_spread(odds, home_abbr, away_abbr)
            rows.append(
                {
                    "espn_event_id": event_id,
                    "espn_home_team_id": str(home_id) if home_id is not None else None,
                    "espn_away_team_id": str(away_id) if away_id is not None else None,
                    "provider": provider,
                    "details": odds.get("details"),
                    "spread": _num(odds.get("spread")),
                    "home_spread": home_spread,
                    "spread_basis": basis,
                    "over_under": _num(odds.get("overUnder")),
                    "moneyline_home": _num(moneyline.get("home")),
                    "moneyline_away": _num(moneyline.get("away")),
                    "scheduled_tip_at": _iso(tip) if tip is not None else None,
                }
            )
    return rows, tips


def _write_immutable(store: Path, payload: bytes) -> tuple[str, Path, bool]:
    """Same contract as local_capture.write_immutable_object (0444, dedup-safe)."""
    digest = sha256(payload).hexdigest()
    dest = store / "objects" / digest[:2] / f"{digest}.json"
    if dest.exists():
        if sha256(dest.read_bytes()).hexdigest() != digest:
            raise ValueError(f"corrupt existing object at {dest}")
        return digest, dest, False
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_bytes(payload)
    os.chmod(tmp, stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)
    os.replace(tmp, dest)
    return digest, dest, True


def record_market_lines(
    store: Path,
    payload: bytes,
    captured_at: datetime,
    *,
    tip_at_by_event: Mapping[str, datetime] | None = None,
) -> dict[str, Any]:
    """Store one pre-tip ESPN scoreboard capture's lines under the eval-only store.

    Rows are accepted only when ``captured_at`` is strictly before the event tip
    (explicit tip map wins over the payload's scheduled date). Returns a receipt
    dict with accepted/rejected counts and the immutable object paths.
    """
    captured = _aware(captured_at, "captured_at")
    rows, payload_tips = parse_scoreboard_lines(payload)
    tips = dict(payload_tips)
    for event_id, tip_value in (tip_at_by_event or {}).items():
        tips[str(event_id)] = _aware(tip_value, "tip_at")
    accepted: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    for row in rows:
        event_id = row["espn_event_id"]
        tip = tips.get(event_id)
        stamped = {**row, "captured_at": _iso(captured)}
        if tip is None:
            rejected.append({**stamped, "reason": "unknown_tip"})
        elif not captured < tip:
            rejected.append({**stamped, "reason": "captured_at_not_before_tip"})
        else:
            stamped["scheduled_tip_at"] = _iso(tip)
            accepted.append(stamped)

    stamp = captured.strftime("%Y%m%dT%H%M%SZ")
    payload_digest, payload_path, payload_created = _write_immutable(store, payload)
    rows_bytes = (json.dumps(accepted, indent=2, sort_keys=True) + "\n").encode()
    rows_digest, rows_path, rows_created = _write_immutable(store, rows_bytes)
    manifest = {
        "version": VERSION,
        "use": "evaluation_only_never_training",
        "captured_at": _iso(captured),
        "payload_sha256": payload_digest,
        "payload_object": str(payload_path.relative_to(store)),
        "payload_created_new": payload_created,
        "rows_sha256": rows_digest,
        "rows_object": str(rows_path.relative_to(store)),
        "rows_created_new": rows_created,
        "accepted": len(accepted),
        "rejected": rejected,
    }
    manifest_path = store / "captures" / stamp / "manifest.json"
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = manifest_path.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(tmp, manifest_path)
    manifest["manifest_path"] = str(manifest_path)
    return manifest


def load_market_lines(store: Path) -> list[dict[str, Any]]:
    """All accepted rows across capture manifests (evaluation harness entry point)."""
    rows: list[dict[str, Any]] = []
    captures = store / "captures"
    if not captures.exists():
        return rows
    for manifest_path in sorted(captures.glob("*/manifest.json")):
        manifest = json.loads(manifest_path.read_bytes())
        digest = manifest["rows_sha256"]
        expected = Path("objects") / digest[:2] / f"{digest}.json"
        rows_path = store / expected
        if Path(manifest["rows_object"]) != expected or not rows_path.resolve().is_relative_to(
            (store / "objects").resolve()
        ):
            raise ValueError("Market receipt does not reference its content-addressed object")
        payload = rows_path.read_bytes()
        if sha256(payload).hexdigest() != digest:
            raise ValueError(f"market rows object differs from its manifest: {rows_path}")
        captured = json.loads(payload)
        if len(captured) != manifest["accepted"]:
            raise ValueError(f"market row count differs from its manifest: {rows_path}")
        for row in captured:
            if row["captured_at"] != manifest["captured_at"]:
                raise ValueError("Market row clock differs from its capture receipt")
            rows.append({**row, "receipt_rows_sha256": digest})
    return rows
