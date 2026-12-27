"""Maintainer-run capture of official NBA Stats LeagueGameLog boxes, 1946-47..1995-96 (#492).

Policy (ADR-0051): agents author and offline-test collector scripts; the
maintainer installs and runs them locally. This script therefore REFUSES to
make any network request unless both ``BIL_MAINTAINER_CAPTURE=1`` is set in
the environment and ``--confirm-maintainer-run`` is passed. Agent environments
must not run it (stats.nba.com blocks agent user agents; see the #492 audit).

Route: one ``LeagueGameLog`` request per season x season type x grain
(player/team) - about 200 requests for 1946-47..1995-96. Raw JSON payloads are
stored verbatim with a SHA-256 manifest; nothing is published.

Era recording boundaries (official NBA Stats FAQ): the endpoint returns the
same headers in every era and encodes unrecorded stats as 0. Canonicalization
converts those to NULL by season (see ``ERA_NULL_FROM``): rebounds from
1950-51, minutes from 1951-52, games started from 1970-71, OREB/DREB/STL/BLK
from 1973-74, player TOV from 1977-78 (team TOV from 1973-74 - maintainer pilot
must verify), 3PT from 1979-80. PLUS_MINUS handling is data-dependent
(placeholder-zero seasons become NULL) and must be audited on the maintainer
pilot before the full run. Under ``--transport urllib`` (the default), this
script stores the exact HTTP response bytes verbatim; under ``--transport
urlsession`` (macOS ``Foundation.URLSession``, ADR-0141), ``URLSession``
transparently decompresses ``gzip``/``br`` HTTP responses so stored bytes are
the decoded JSON payload, and ``manifest.json`` records both ``transport`` and
``body_encoding`` for provenance. The era null-map below
(``canonical_row``/``nullify_placeholder_plus_minus``) is retained as the
downstream ingest's executable spec and is applied there, not persisted here -
row counts printed are ``parse_payload`` shape/count diagnostics only.
A partial output directory without ``manifest.json`` is an incomplete capture:
delete it and rerun (the script refuses non-empty destinations).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from urllib.parse import urlencode
from urllib.request import Request, urlopen

ENDPOINT = "https://stats.nba.com/stats/leaguegamelog"
# First season_start_year in which the column is officially recorded (NBA grain).
ERA_NULL_FROM: dict[str, int] = {
    "REB": 1950,
    "MIN": 1951,
    "GS": 1970,
    "OREB": 1973,
    "DREB": 1973,
    "STL": 1973,
    "BLK": 1973,
    "FG3M": 1979,
    "FG3A": 1979,
    "FG3_PCT": 1979,
}
PLAYER_TOV_FROM = 1977
TEAM_TOV_FROM = 1973
PILOT_SEASON_STARTS = (1946, 1973, 1993)


def season_label(start_year: int) -> str:
    return f"{start_year}-{(start_year + 1) % 100:02d}"


def build_url(
    season_start_year: int,
    season_type: str,
    player_or_team: str,
    *,
    counter: int = 0,
    date_from: str | None = None,
    date_to: str | None = None,
) -> str:
    """LeagueGameLog URL. ``Counter`` defaults to 0 (the nba_api default); its semantics
    are undocumented, so the pilot must compare counts across ``--counter`` values."""
    params = {
        "PlayerOrTeam": player_or_team,
        "Season": season_label(season_start_year),
        "SeasonType": season_type,
        "Sorter": "DATE",
        "Counter": counter,
        "Direction": "ASC",
        "LeagueID": "00",
    }
    if date_from:
        params["DateFrom"] = date_from
    if date_to:
        params["DateTo"] = date_to
    return f"{ENDPOINT}?{urlencode(params)}"


def parse_payload(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """Rows of the LeagueGameLog result set as header-keyed dicts (verbatim values)."""
    result_sets = payload.get("resultSets") or []
    match = next((r for r in result_sets if r.get("name") == "LeagueGameLog"), None)
    if match is None:
        raise ValueError("payload has no LeagueGameLog result set")
    headers = list(match["headers"])
    return [dict(zip(headers, row, strict=True)) for row in match["rowSet"]]


def canonical_row(row: dict[str, Any], *, grain: str, season_start_year: int) -> dict[str, Any]:
    """Apply the era null-map: unrecorded stats (arriving as 0) become None."""
    out = dict(row)
    for column, first_recorded in ERA_NULL_FROM.items():
        if season_start_year < first_recorded and column in out:
            out[column] = None
    tov_from = PLAYER_TOV_FROM if grain == "P" else TEAM_TOV_FROM
    if season_start_year < tov_from and "TOV" in out:
        out["TOV"] = None
    if out.get("FG3M") is None:  # derived share is undefined without 3PT recording
        out["FG3_PCT"] = None
    out["season_start_year"] = season_start_year
    out["grain"] = grain
    return out


def nullify_placeholder_plus_minus(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """PLUS_MINUS all-zero in a season means 'not recorded' (cf. SDV ESPN 1993-96)."""
    if rows and all(not r.get("PLUS_MINUS") for r in rows):
        for row in rows:
            row["PLUS_MINUS"] = None
    return rows


_URLLIB_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
    ),
    "Accept": "application/json",
    "Referer": "https://www.nba.com/",
    "Origin": "https://www.nba.com",
    "x-nba-stats-origin": "stats",
    "x-nba-stats-token": "true",
}
_URLSESSION_HEADERS = {
    "User-Agent": _URLLIB_HEADERS["User-Agent"],
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://www.nba.com/",
    "Origin": "https://www.nba.com",
}


def _fetch(url: str, *, timeout: int = 60) -> bytes:
    request = Request(url, headers=_URLLIB_HEADERS)
    with urlopen(request, timeout=timeout) as response:  # noqa: S310 - fixed official endpoint
        return bytes(response.read())


def _fetch_urlsession(url: str, *, timeout: int = 60) -> bytes:
    from bil.data.macos_urlsession import URLSessionError, urlsession_fetch

    resp = urlsession_fetch(
        url,
        headers=_URLSESSION_HEADERS,
        timeout=float(timeout),
        follow_redirects=False,
        enforce_allowlist=True,
    )
    if resp.status != 200:
        raise URLSessionError(f"HTTP {resp.status} for {url}")
    return resp.body


def guard(argv_env: Mapping[str, str], confirmed: bool) -> None:
    """Refuse agent-side execution. Both the env flag and the CLI flag are required."""
    if not confirmed or argv_env.get("BIL_MAINTAINER_CAPTURE") != "1":
        raise SystemExit(
            "Refusing to run: Era-1 NBA capture is maintainer-run under ADR-0051. "
            "Set BIL_MAINTAINER_CAPTURE=1 and pass --confirm-maintainer-run on the "
            "maintainer's machine. Agents must not capture stats.nba.com."
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "output", type=Path, help="New private directory under data/raw/local-captures/"
    )
    parser.add_argument("--start-year", type=int, default=1946)
    parser.add_argument(
        "--end-year", type=int, default=1995, help="Last season_start_year (1995 = 1995-96)"
    )
    parser.add_argument("--pilot-only", action="store_true", help="Only 1946-47, 1973-74, 1993-94")
    parser.add_argument("--interval-seconds", type=float, default=2.0)
    parser.add_argument(
        "--counter",
        type=int,
        default=0,
        help="LeagueGameLog Counter param (nba_api defaults to 0; pilot compares 0 vs 1000)",
    )
    parser.add_argument(
        "--transport",
        choices=("urllib", "urlsession", "auto"),
        default="urllib",
        help="HTTP transport (default urllib; urlsession uses macOS Foundation.URLSession per ADR-0141)",
    )
    parser.add_argument("--confirm-maintainer-run", action="store_true")
    args = parser.parse_args(argv)
    guard(os.environ, args.confirm_maintainer_run)
    if args.output.exists() and any(args.output.iterdir()):
        raise SystemExit(f"output directory is not empty: {args.output}")
    args.output.mkdir(parents=True, exist_ok=True)
    starts = PILOT_SEASON_STARTS if args.pilot_only else range(args.start_year, args.end_year + 1)
    manifest: list[dict[str, Any]] = []
    season_types = ("Regular Season",) if args.pilot_only else ("Regular Season", "Playoffs")
    chosen_transport = args.transport
    if chosen_transport == "auto":
        from bil.data.macos_urlsession import URLSessionError, ensure_helper_binary

        try:
            ensure_helper_binary()
            chosen_transport = "urlsession"
        except URLSessionError:
            chosen_transport = "urllib"
    fetcher = _fetch_urlsession if chosen_transport == "urlsession" else _fetch
    body_encoding = "decoded_json_bytes" if chosen_transport == "urlsession" else "raw_wire_bytes"
    for start in starts:
        for season_type in season_types:
            for grain in ("P", "T"):
                url = build_url(start, season_type, grain, counter=args.counter)
                if manifest:
                    time.sleep(args.interval_seconds)
                raw_body = fetcher(url)
                payload = json.loads(raw_body)
                row_count = len(parse_payload(payload))
                name = f"leaguegamelog_{grain}_{season_label(start)}_{season_type.replace(' ', '_')}.json"
                (args.output / name).write_bytes(raw_body)
                manifest.append(
                    {
                        "name": name,
                        "url": url,
                        "sha256": hashlib.sha256(raw_body).hexdigest(),
                        "bytes": len(raw_body),
                        "rows": row_count,
                    }
                )
                print(f"{name}: {row_count} rows")
    (args.output / "manifest.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "issue": 492,
                "transport": chosen_transport,
                "body_encoding": body_encoding,
                "requests": manifest,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
