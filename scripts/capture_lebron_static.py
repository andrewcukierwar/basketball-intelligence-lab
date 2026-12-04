"""Capture the season LEBRON files the BBall Index app loads (ADR-0052, #322).

The live app reads one static file per season, ``/data/nba/lebron/<season>.json``, found by the
maintainer's run of ``capture_lebron_live.py`` on 2026-12-04. robots.txt allows ``/data/`` (it
disallows only ``/api/``, ``/sign-in``, ``/sign-up`` and ``/account``). This script requests every
season from 2009-10 to the current one, stores the raw bytes with a receipt (URL, HTTP status,
``Last-Modified``, ``ETag``, SHA-256, retrieval time) under a dated private directory, and writes a
schema-only manifest (season label, player count, field names) outside it. A missing season
returns the app's HTML page with HTTP 200; it is recorded as missing and not stored.

Values are never printed. ADR-0052 forbids reading them before the #318 freeze record. Each run
uses a new dated directory, so repeated runs build a revision history.

Usage:
    python scripts/capture_lebron_static.py \\
        --out data/raw/external/bball-index/live/$(date -u +%Y-%m-%d)/static \\
        --schema-out data/interim/bball-index-schema/live/$(date -u +%Y-%m-%d)/static
"""

from __future__ import annotations

import argparse
import json
import re
import time
import urllib.error
import urllib.request
from datetime import UTC, datetime
from pathlib import Path

from lebron_capture_common import atomic_write, sha256_hex

BASE = "https://www.bball-index.com/data/nba/lebron/{season}.json"
USER_AGENT = "bil-research-capture/1.0 (private noncommercial research)"
FIRST_SEASON = 2009
DELAY_SECONDS = 2.0
FIELD = re.compile(r"^[a-z_][a-z0-9_]{0,39}$")


def seasons(last_start_year: int) -> list[str]:
    return [f"{y}-{(y + 1) % 100:02d}" for y in range(FIRST_SEASON, last_start_year + 1)]


def schema(raw: bytes) -> dict[str, object]:
    """Season label, player count and field names. Field names only if all are identifiers."""
    try:
        parsed = json.loads(raw)
    except ValueError:
        return {"json": False}
    players = parsed.get("players") if isinstance(parsed, dict) else None
    if not isinstance(players, list):
        return {"json": True, "players": None}
    label = parsed.get("season")
    result: dict[str, object] = {
        "json": True,
        "season_label": label
        if isinstance(label, str) and re.match(r"^\d{4}-\d{2}$", label)
        else None,
        "players": len(players),
    }
    keys = sorted({k for p in players if isinstance(p, dict) for k in p})
    result.update(
        {"fields": keys} if all(FIELD.match(k) for k in keys) else {"field_count": len(keys)}
    )
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--schema-out", type=Path, required=True)
    today = datetime.now(UTC)
    current = today.year if today.month >= 9 else today.year - 1
    parser.add_argument("--last-season-start", type=int, default=current)
    args = parser.parse_args()
    manifest: list[dict[str, object]] = []
    for season in seasons(args.last_season_start):
        url = BASE.format(season=season)
        request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        entry: dict[str, object] = {"season": season, "url": url}
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                raw = bytes(response.read())
                headers = response.headers
                entry["status"] = response.status
        except urllib.error.HTTPError as error:
            entry["status"] = error.code
            manifest.append(entry)
            print(f"{season}: HTTP {error.code}")
            time.sleep(DELAY_SECONDS)
            continue
        if "json" not in (headers.get("Content-Type") or ""):
            entry["missing"] = "app page returned instead of a data file"
            manifest.append(entry)
            print(f"{season}: no data file")
            time.sleep(DELAY_SECONDS)
            continue
        receipt = {
            **entry,
            "last_modified": headers.get("Last-Modified"),
            "etag": headers.get("ETag"),
            "content_type": headers.get("Content-Type"),
            "retrieved_at_utc": datetime.now(UTC).isoformat(),
            "bytes": len(raw),
            "sha256": sha256_hex(raw),
        }
        atomic_write(args.out / f"{season}.json", raw)
        atomic_write(
            args.out / f"{season}.receipt.json", (json.dumps(receipt, indent=2) + "\n").encode()
        )
        info = schema(raw)
        manifest.append({**receipt, **info})
        print(f"{season}: {info.get('players')} players, last modified {receipt['last_modified']}")
        time.sleep(DELAY_SECONDS)
    payload = (json.dumps(manifest, indent=2) + "\n").encode()
    atomic_write(args.schema_out / "manifest.json", payload)
    print(f"share {args.schema_out / 'manifest.json'} (counts and field names only, no values)")


if __name__ == "__main__":
    main()
