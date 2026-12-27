"""User-operated local Mac mini collectors for public NBA and ESPN JSON feeds (ADR-0051).

This module implements polite, rate-limited, content-addressed local captures intended to run
as user-owned ``launchd`` jobs on the maintainer's Mac mini for private noncommercial research
(zero redistribution).

Storage layout under ``store_dir``:
* ``objects/<sha256[:2]>/<sha256>.json`` — immutable content-addressed raw bytes (mode 0444).
* ``captures/<job>/<UTC timestamp>/manifest.json`` — auditable per-run receipt with digests,
  observed UTC clocks, ETag/Last-Modified metadata, transaction diffs, and any HTTP failures.
* ``state/finalized_games.json`` — index of finalized game IDs already captured (prevents
  redundant re-fetching on subsequent nightly runs).
* ``state/http_cache_<job>.json`` — per-job ETag / Last-Modified / last-sha256 cache for conditional
  requests (HTTP 304 records a clean observation receipt pointing to the cached object).

Policy (ADR-0051):
* Requests are restricted to an explicit HTTPS allow-list (``cdn.nba.com``, ``stats.nba.com``,
  ``site.api.espn.com``), including on redirects.
* Single-threaded with configurable polite spacing and exponential backoff on 429/5xx.
* HTTP failures are recorded in ``failures`` and never backfilled or silently dropped.
* Pure Python standard library so scheduled ``launchd`` jobs run from a minimal runtime copy.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import re
import stat
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from email.message import Message
from hashlib import sha256
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener

VERSION = "local-capture-adr-0051-v1"
ALLOWED_HOSTS = frozenset(
    {"cdn.nba.com", "stats.nba.com", "site.api.espn.com", "github.com", "api.github.com"}
)
ALLOWED_HOST_SUFFIXES = (".githubusercontent.com",)

BENTES_RELEASE_BASE = "https://github.com/ramirobentes/nba_data/releases/download"
SDV_RELEASE_BASE = "https://github.com/sportsdataverse/sportsdataverse-data/releases/download"

CDN_SCOREBOARD_URL = "https://cdn.nba.com/static/json/liveData/scoreboard/todaysScoreboard_00.json"
CDN_SCHEDULE_URL = "https://cdn.nba.com/static/json/staticData/scheduleLeagueV2.json"
CDN_PBP_TEMPLATE = "https://cdn.nba.com/static/json/liveData/playbyplay/playbyplay_{game_id}.json"
CDN_BOX_TEMPLATE = "https://cdn.nba.com/static/json/liveData/boxscore/boxscore_{game_id}.json"
NBA_PLAYER_MOVEMENT_URL = "https://stats.nba.com/js/data/playermovement/NBA_Player_Movement.json"
ESPN_INJURIES_URL = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/injuries"
ESPN_SCOREBOARD_URL = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard"
ESPN_SUMMARY_TEMPLATE = (
    "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/summary?event={event_id}"
)

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
DEFAULT_MIN_INTERVAL = 1.25
DEFAULT_JITTER = 0.35
DEFAULT_TIMEOUT = 45
DEFAULT_MAX_RETRIES = 3
DEFAULT_LOOKBACK_DAYS = 3
ELIGIBLE_GAME_PREFIXES = ("002", "004")
GAME_ID_RE = re.compile(r"^\d{10}$")


class LocalCaptureError(RuntimeError):
    """Raised when local store invariants would be violated."""


@dataclass(frozen=True)
class FetchResponse:
    status: int
    body: bytes
    headers: Mapping[str, str]
    final_url: str


Fetcher = Callable[[str, Mapping[str, str], int], FetchResponse]


def host_allowed(url: str) -> bool:
    """Return True iff ``url`` is HTTPS targeting an ADR-0051 allowed host."""
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https":
        return False
    return host in ALLOWED_HOSTS or any(
        host.endswith(suf) and len(host) > len(suf) for suf in ALLOWED_HOST_SUFFIXES
    )


class _HostGuard(HTTPRedirectHandler):
    def redirect_request(
        self, req: Any, fp: Any, code: Any, msg: Any, headers: Any, newurl: Any
    ) -> Request | None:
        if not host_allowed(str(newurl)):
            raise HTTPError(
                str(newurl),
                403,
                "redirect outside ADR-0051 allowed hosts",
                headers,
                fp,
            )
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def default_headers_for(url: str) -> dict[str, str]:
    """Return polite request headers appropriate for ``url``."""
    host = (urlparse(url).hostname or "").lower()
    headers = {
        "User-Agent": DEFAULT_USER_AGENT,
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "en-US,en;q=0.9",
    }
    if host == "stats.nba.com":
        headers["Referer"] = "https://www.nba.com/"
        headers["Origin"] = "https://www.nba.com"
    elif host == "cdn.nba.com":
        headers["Referer"] = "https://www.nba.com/"
    return headers


def urllib_fetch(url: str, headers: Mapping[str, str], timeout: int) -> FetchResponse:
    """Perform a single guarded HTTPS GET using Python's stdlib ``urllib``."""
    if not host_allowed(url):
        raise LocalCaptureError(f"host not in ADR-0051 allow-list: {url}")
    req = Request(url, headers=dict(headers), method="GET")
    opener = build_opener(_HostGuard())
    try:
        with opener.open(req, timeout=timeout) as resp:
            body = resp.read()
            resp_headers = {k.lower(): v for k, v in resp.headers.items()}
            return FetchResponse(
                status=int(resp.status),
                body=body,
                headers=resp_headers,
                final_url=str(resp.geturl()),
            )
    except HTTPError as exc:
        if exc.code == 304:
            resp_headers = {k.lower(): v for k, v in exc.headers.items()} if exc.headers else {}
            exc.close()
            return FetchResponse(status=304, body=b"", headers=resp_headers, final_url=url)
        raise


def urlsession_fetcher(url: str, headers: Mapping[str, str], timeout: int) -> FetchResponse:
    """Perform a single guarded HTTPS GET via macOS ``Foundation.URLSession`` (ADR-0141)."""
    if not host_allowed(url):
        raise LocalCaptureError(f"host not in ADR-0051 allow-list: {url}")
    from bil.data.macos_urlsession import URLSessionError, urlsession_fetch

    try:
        resp = urlsession_fetch(
            url,
            headers=headers,
            timeout=float(timeout),
            follow_redirects=True,
            enforce_allowlist=True,
        )
    except URLSessionError as exc:
        raise URLError(str(exc)) from exc
    if resp.status == 304:
        return FetchResponse(status=304, body=b"", headers=resp.headers, final_url=resp.final_url)
    if resp.status >= 400:
        msg = Message()
        for k, v in resp.headers.items():
            msg[k] = v
        raise HTTPError(resp.final_url, resp.status, f"HTTP {resp.status}", msg, None)
    return FetchResponse(
        status=resp.status,
        body=resp.body,
        headers=resp.headers,
        final_url=resp.final_url,
    )


def fetcher_for_transport(transport: str) -> Fetcher:
    """Resolve ``'urllib'`` or ``'urlsession'`` to a :class:`PoliteClient` fetcher."""
    if transport == "urllib":
        return urllib_fetch
    if transport == "urlsession":
        return urlsession_fetcher
    raise ValueError(f"unknown transport: {transport!r}; expected 'urllib' or 'urlsession'")


@dataclass
class PoliteClient:
    """Rate-limited, retrying HTTPS client with conditional-request caching."""

    fetcher: Fetcher = urllib_fetch
    min_interval: float = DEFAULT_MIN_INTERVAL
    jitter: float = DEFAULT_JITTER
    timeout: int = DEFAULT_TIMEOUT
    max_retries: int = DEFAULT_MAX_RETRIES
    sleep_fn: Callable[[float], None] = time.sleep
    monotonic_fn: Callable[[], float] = time.monotonic
    _last_request_at: float | None = field(default=None, init=False)

    def _pace(self) -> None:
        if self._last_request_at is not None and self.min_interval > 0:
            elapsed = self.monotonic_fn() - self._last_request_at
            wait = self.min_interval - elapsed
            if wait > 0:
                extra = random.uniform(0.0, self.jitter) if self.jitter > 0 else 0.0
                self.sleep_fn(wait + extra)
        self._last_request_at = self.monotonic_fn()

    def get(
        self,
        url: str,
        *,
        etag: str | None = None,
        last_modified: str | None = None,
    ) -> FetchResponse:
        if not host_allowed(url):
            raise LocalCaptureError(f"host not in ADR-0051 allow-list: {url}")
        headers = default_headers_for(url)
        if etag:
            headers["If-None-Match"] = etag
        if last_modified:
            headers["If-Modified-Since"] = last_modified

        attempt = 0
        while True:
            attempt += 1
            self._pace()
            try:
                return self.fetcher(url, headers, self.timeout)
            except HTTPError as exc:
                retryable = exc.code in {429, 500, 502, 503, 504}
                if not retryable or attempt >= self.max_retries:
                    raise
                backoff = (2.0**attempt) + (
                    random.uniform(0.0, self.jitter) if self.jitter > 0 else 0.0
                )
                self.sleep_fn(backoff)
            except URLError:
                if attempt >= self.max_retries:
                    raise
                backoff = 2.0**attempt
                self.sleep_fn(backoff)


# --- Content-addressed immutable store -------------------------------------------------------


def object_path(store: Path, digest: str, ext: str = "json") -> Path:
    return store / "objects" / digest[:2] / f"{digest}.{ext}"


def write_immutable_object(
    store: Path, payload: bytes, ext: str = "json"
) -> tuple[str, Path, bool]:
    """Store ``payload`` by SHA-256 without ever overwriting differing bytes.

    Returns ``(sha256_hex, path, created_new)``.
    """
    digest = sha256(payload).hexdigest()
    dest = object_path(store, digest, ext=ext)
    if dest.exists():
        existing = dest.read_bytes()
        if sha256(existing).hexdigest() != digest:
            raise LocalCaptureError(f"corrupt existing object at {dest}")
        return digest, dest, False

    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_bytes(payload)
    os.chmod(tmp, stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)
    os.replace(tmp, dest)
    return digest, dest, True


def _load_json_file(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def _save_json_file(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _utc_stamp(now: datetime) -> str:
    return now.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")


def _iso_utc(now: datetime) -> str:
    return now.astimezone(UTC).isoformat().replace("+00:00", "Z")


PayloadValidator = Callable[[bytes], tuple[bool, str | None]]


def _fetch_and_store(
    store: Path,
    client: PoliteClient,
    http_cache: dict[str, dict[str, Any]],
    *,
    key: str,
    url: str,
    now_fn: Callable[[], datetime],
    use_cache: bool = True,
    validator: PayloadValidator | None = None,
    ext: str = "json",
) -> tuple[dict[str, Any], bytes | None]:
    """Fetch ``url`` with optional conditional headers, validate, and store immutable bytes."""
    cached = http_cache.get(url) if use_cache else None
    etag = cached.get("etag") if cached else None
    last_mod = cached.get("last_modified") if cached else None
    observed = _iso_utc(now_fn())
    try:
        resp = client.get(url, etag=etag, last_modified=last_mod)
    except (HTTPError, URLError, LocalCaptureError, OSError) as exc:
        code = getattr(exc, "code", None)
        entry = {
            "key": key,
            "url": url,
            "observed_utc": observed,
            "ok": False,
            "status": int(code) if isinstance(code, int) else None,
            "error": str(exc),
        }
        return entry, None

    if resp.status == 304:
        if not cached or not cached.get("sha256"):
            entry = {
                "key": key,
                "url": url,
                "observed_utc": observed,
                "ok": False,
                "status": 304,
                "error": "304 Not Modified without cached digest",
            }
            return entry, None
        cached_digest = str(cached["sha256"])
        cached_path = object_path(store, cached_digest, ext=ext)
        if not cached_path.exists():
            entry = {
                "key": key,
                "url": url,
                "observed_utc": observed,
                "ok": False,
                "status": 304,
                "error": f"cached object missing: {cached_path}",
            }
            return entry, None
        payload = cached_path.read_bytes()
        if sha256(payload).hexdigest() != cached_digest:
            raise LocalCaptureError(f"corrupt cached object at {cached_path}")
        entry = {
            "key": key,
            "url": url,
            "observed_utc": observed,
            "ok": True,
            "status": 304,
            "not_modified": True,
            "sha256": cached_digest,
            "bytes": len(payload),
            "object_relpath": str(cached_path.relative_to(store)),
            "created_new_object": False,
        }
        return entry, payload

    digest, path, created = write_immutable_object(store, resp.body, ext=ext)
    if validator is not None:
        valid, err = validator(resp.body)
        if not valid:
            entry = {
                "key": key,
                "url": url,
                "observed_utc": observed,
                "ok": False,
                "status": resp.status,
                "sha256": digest,
                "bytes": len(resp.body),
                "object_relpath": str(path.relative_to(store)),
                "created_new_object": created,
                "error": f"validation failed: {err}",
            }
            return entry, None

    if use_cache:
        http_cache[url] = {
            "sha256": digest,
            "etag": resp.headers.get("etag"),
            "last_modified": resp.headers.get("last-modified"),
            "updated_utc": observed,
        }
    entry = {
        "key": key,
        "url": url,
        "observed_utc": observed,
        "ok": True,
        "status": resp.status,
        "not_modified": False,
        "sha256": digest,
        "bytes": len(resp.body),
        "object_relpath": str(path.relative_to(store)),
        "created_new_object": created,
    }
    return entry, resp.body


# --- Domain parsers --------------------------------------------------------------------------


def _parse_game_date(raw: str) -> datetime | None:
    if not raw:
        return None
    text = raw.strip()
    for fmt in (
        "%m/%d/%Y %H:%M:%S",
        "%Y-%m-%dT%H:%M:%SZ",
        "%Y-%m-%dT%H:%M:%S.%fZ",
        "%Y-%m-%dT%H:%M:%S.%f%z",
        "%Y-%m-%d",
    ):
        try:
            dt = datetime.strptime(text, fmt)
            return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)
        except ValueError:
            continue
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.astimezone(UTC) if parsed.tzinfo is not None else None


def _parse_int(value: Any, default: int = 0) -> int:
    try:
        return int(value) if value is not None else default
    except (TypeError, ValueError):
        return default


def _validate_json_object(payload: bytes) -> tuple[bool, str | None]:
    try:
        data = json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        return False, f"invalid JSON: {exc}"
    if not isinstance(data, dict):
        return False, "root JSON value is not an object"
    return True, None


def _validate_scoreboard(payload: bytes) -> tuple[bool, str | None]:
    ok, err = _validate_json_object(payload)
    if not ok:
        return False, err
    data = json.loads(payload.decode("utf-8"))
    sb = data.get("scoreboard")
    if not isinstance(sb, dict) or not isinstance(sb.get("games"), list):
        return False, "missing scoreboard.games list"
    return True, None


def _validate_schedule(payload: bytes) -> tuple[bool, str | None]:
    ok, err = _validate_json_object(payload)
    if not ok:
        return False, err
    data = json.loads(payload.decode("utf-8"))
    sched = data.get("leagueSchedule")
    if not isinstance(sched, dict) or not isinstance(sched.get("gameDates"), list):
        return False, "missing leagueSchedule.gameDates list"
    return True, None


def _validate_player_movement(payload: bytes) -> tuple[bool, str | None]:
    ok, err = _validate_json_object(payload)
    if not ok:
        return False, err
    data = json.loads(payload.decode("utf-8"))
    mv = data.get("NBA_Player_Movement")
    if not isinstance(mv, dict) or not isinstance(mv.get("rows"), list):
        return False, "missing NBA_Player_Movement.rows list"
    return True, None


def extract_completed_games(
    *,
    scoreboard_payload: bytes | None,
    schedule_payload: bytes | None,
    now: datetime,
    lookback_days: int = DEFAULT_LOOKBACK_DAYS,
    prefixes: Sequence[str] = ELIGIBLE_GAME_PREFIXES,
) -> list[str]:
    """Return sorted completed NBA game IDs from scoreboard and schedule JSONs."""
    cutoff = now.astimezone(UTC) - timedelta(days=lookback_days)
    found: set[str] = set()

    if scoreboard_payload:
        try:
            data = json.loads(scoreboard_payload.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            data = {}
        sb = data.get("scoreboard") if isinstance(data, dict) else None
        games = sb.get("games") if isinstance(sb, dict) else None
        if isinstance(games, list):
            for game in games:
                if not isinstance(game, dict):
                    continue
                gid = str(game.get("gameId", ""))
                status = _parse_int(game.get("gameStatus"), 0)
                if (
                    status == 3
                    and GAME_ID_RE.match(gid)
                    and any(gid.startswith(p) for p in prefixes)
                ):
                    found.add(gid)

    if schedule_payload:
        try:
            data = json.loads(schedule_payload.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            data = {}
        sched = data.get("leagueSchedule") if isinstance(data, dict) else None
        gdates = sched.get("gameDates") if isinstance(sched, dict) else None
        if isinstance(gdates, list):
            for gdate in gdates:
                if not isinstance(gdate, dict):
                    continue
                date_dt = _parse_game_date(str(gdate.get("gameDate", "")))
                if date_dt is not None and date_dt < cutoff - timedelta(days=1):
                    continue
                games = gdate.get("games")
                if not isinstance(games, list):
                    continue
                for game in games:
                    if not isinstance(game, dict):
                        continue
                    gid = str(game.get("gameId", ""))
                    status = _parse_int(game.get("gameStatus"), 0)
                    game_utc = _parse_game_date(str(game.get("gameDateTimeUTC", ""))) or date_dt
                    if status != 3 or not GAME_ID_RE.match(gid):
                        continue
                    if not any(gid.startswith(p) for p in prefixes):
                        continue
                    if game_utc is not None and game_utc < cutoff:
                        continue
                    found.add(gid)

    return sorted(found)


def _validate_live_pbp(payload: bytes) -> tuple[bool, str | None]:
    try:
        data = json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        return False, f"invalid JSON: {exc}"
    if not isinstance(data, dict):
        return False, "root JSON value is not an object"
    game = data.get("game")
    if not isinstance(game, dict) or not isinstance(game.get("actions"), list):
        return False, "missing game.actions list"
    if len(game["actions"]) == 0:
        return False, "empty game.actions list"
    return True, None


def _validate_live_boxscore(payload: bytes) -> tuple[bool, str | None]:
    try:
        data = json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        return False, f"invalid JSON: {exc}"
    if not isinstance(data, dict):
        return False, "root JSON value is not an object"
    game = data.get("game")
    if not isinstance(game, dict) or "homeTeam" not in game or "awayTeam" not in game:
        return False, "missing game.homeTeam/awayTeam"
    if "gameStatus" in game and _parse_int(game.get("gameStatus"), 0) != 3:
        return False, f"gameStatus is not final ({game.get('gameStatus')})"
    return True, None


def compute_movement_diff(
    previous_payload: bytes | None, current_payload: bytes | None
) -> dict[str, Any]:
    """Compute newly observed transaction rows between two ``NBA_Player_Movement.json`` snapshots."""
    if not current_payload:
        return {"available": False, "current_rows": 0, "new_rows": 0}

    try:
        curr_data = json.loads(current_payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return {"available": False, "current_rows": 0, "new_rows": 0}
    curr_mv = curr_data.get("NBA_Player_Movement") if isinstance(curr_data, dict) else None
    curr_rows = curr_mv.get("rows") if isinstance(curr_mv, dict) else None
    if not isinstance(curr_rows, list):
        return {"available": False, "current_rows": 0, "new_rows": 0}

    def _row_key(row: Mapping[str, Any]) -> str:
        return json.dumps(row, sort_keys=True, separators=(",", ":"))

    if not previous_payload:
        return {
            "available": True,
            "baseline_snapshot": True,
            "current_rows": len(curr_rows),
            "new_rows": 0,
            "sample_new_events": [],
        }

    try:
        prev_data = json.loads(previous_payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        prev_data = {}
    prev_mv = prev_data.get("NBA_Player_Movement") if isinstance(prev_data, dict) else None
    prev_rows = prev_mv.get("rows") if isinstance(prev_mv, dict) else None
    if not isinstance(prev_rows, list):
        return {
            "available": True,
            "baseline_snapshot": True,
            "current_rows": len(curr_rows),
            "new_rows": 0,
            "sample_new_events": [],
        }
    prev_keys = {_row_key(r) for r in prev_rows if isinstance(r, Mapping)}
    added = [r for r in curr_rows if isinstance(r, Mapping) and _row_key(r) not in prev_keys]
    sample = [
        {
            "transaction_date": r.get("TRANSACTION_DATE"),
            "transaction_type": r.get("Transaction_Type"),
            "player_id": r.get("PLAYER_ID"),
            "team_id": r.get("TEAM_ID"),
            "description": r.get("TRANSACTION_DESCRIPTION"),
        }
        for r in added[:25]
    ]
    return {
        "available": True,
        "baseline_snapshot": False,
        "previous_rows": len(prev_rows),
        "current_rows": len(curr_rows),
        "new_rows": len(added),
        "sample_new_events": sample,
    }


# --- Jobs ------------------------------------------------------------------------------------


def run_postgame_capture(
    store: Path,
    *,
    client: PoliteClient | None = None,
    now_fn: Callable[[], datetime] = lambda: datetime.now(UTC),
    lookback_days: int = DEFAULT_LOOKBACK_DAYS,
    explicit_game_ids: Sequence[str] | None = None,
    force_games: bool = False,
) -> dict[str, Any]:
    """Capture completed NBA ``liveData`` PBP + boxscore JSONs into ``store``."""
    client = client or PoliteClient()
    now = now_fn()
    http_cache_path = store / "state" / "http_cache_postgame.json"
    finalized_path = store / "state" / "finalized_games.json"
    http_cache: dict[str, dict[str, Any]] = _load_json_file(http_cache_path, {})
    finalized: dict[str, dict[str, Any]] = _load_json_file(finalized_path, {})

    entries: list[dict[str, Any]] = []
    failures: list[dict[str, Any]] = []

    if explicit_game_ids is not None:
        candidate_games = sorted(set(explicit_game_ids))
    else:
        sb_entry, sb_bytes = _fetch_and_store(
            store,
            client,
            http_cache,
            key="cdn_scoreboard",
            url=CDN_SCOREBOARD_URL,
            now_fn=now_fn,
            validator=_validate_scoreboard,
        )
        entries.append(sb_entry)
        if not sb_entry["ok"]:
            failures.append(sb_entry)

        sched_entry, sched_bytes = _fetch_and_store(
            store,
            client,
            http_cache,
            key="cdn_schedule",
            url=CDN_SCHEDULE_URL,
            now_fn=now_fn,
            validator=_validate_schedule,
        )
        entries.append(sched_entry)
        if not sched_entry["ok"]:
            failures.append(sched_entry)

        candidate_games = extract_completed_games(
            scoreboard_payload=sb_bytes,
            schedule_payload=sched_bytes,
            now=now,
            lookback_days=lookback_days,
        )

    skipped_finalized: list[str] = []
    newly_finalized: list[str] = []

    for gid in candidate_games:
        if not GAME_ID_RE.match(gid):
            bad_entry = {
                "key": f"game_{gid}",
                "url": "",
                "observed_utc": _iso_utc(now_fn()),
                "ok": False,
                "status": None,
                "error": f"invalid NBA game_id format: {gid}",
            }
            entries.append(bad_entry)
            failures.append(bad_entry)
            continue

        if gid in finalized and not force_games:
            skipped_finalized.append(gid)
            continue

        pbp_url = CDN_PBP_TEMPLATE.format(game_id=gid)
        box_url = CDN_BOX_TEMPLATE.format(game_id=gid)

        pbp_entry, _ = _fetch_and_store(
            store,
            client,
            http_cache,
            key=f"pbp_{gid}",
            url=pbp_url,
            now_fn=now_fn,
            use_cache=False,
            validator=_validate_live_pbp,
        )
        entries.append(pbp_entry)
        if not pbp_entry["ok"]:
            failures.append(pbp_entry)

        box_entry, _ = _fetch_and_store(
            store,
            client,
            http_cache,
            key=f"box_{gid}",
            url=box_url,
            now_fn=now_fn,
            use_cache=False,
            validator=_validate_live_boxscore,
        )
        entries.append(box_entry)
        if not box_entry["ok"]:
            failures.append(box_entry)

        if pbp_entry["ok"] and box_entry["ok"]:
            finalized[gid] = {
                "captured_utc": _iso_utc(now_fn()),
                "pbp_sha256": pbp_entry["sha256"],
                "box_sha256": box_entry["sha256"],
            }
            newly_finalized.append(gid)

    _save_json_file(http_cache_path, http_cache)
    _save_json_file(finalized_path, finalized)

    manifest = {
        "version": VERSION,
        "job": "postgame",
        "captured_utc": _iso_utc(now),
        "lookback_days": lookback_days,
        "candidate_games": candidate_games,
        "skipped_finalized_games": skipped_finalized,
        "newly_finalized_games": newly_finalized,
        "entries": entries,
        "failures": failures,
    }
    manifest_path = store / "captures" / "postgame" / _utc_stamp(now) / "manifest.json"
    _save_json_file(manifest_path, manifest)
    manifest["manifest_path"] = str(manifest_path)
    return manifest


def run_pregame_capture(
    store: Path,
    *,
    client: PoliteClient | None = None,
    now_fn: Callable[[], datetime] = lambda: datetime.now(UTC),
    include_espn: bool = True,
    include_cdn_scoreboard: bool = True,
) -> dict[str, Any]:
    """Capture daily pregame roster movements, scoreboard, and ESPN availability/odds."""
    client = client or PoliteClient()
    now = now_fn()
    http_cache_path = store / "state" / "http_cache_pregame.json"
    http_cache: dict[str, dict[str, Any]] = _load_json_file(http_cache_path, {})

    prev_movement_sha = http_cache.get(NBA_PLAYER_MOVEMENT_URL, {}).get("sha256")
    prev_movement_bytes: bytes | None = None
    if prev_movement_sha:
        prev_path = object_path(store, str(prev_movement_sha))
        if prev_path.exists():
            prev_movement_bytes = prev_path.read_bytes()

    targets: list[tuple[str, str, PayloadValidator]] = [
        ("nba_player_movement", NBA_PLAYER_MOVEMENT_URL, _validate_player_movement),
    ]
    if include_cdn_scoreboard:
        targets.append(("cdn_scoreboard", CDN_SCOREBOARD_URL, _validate_scoreboard))
    if include_espn:
        targets.extend(
            [
                ("espn_injuries", ESPN_INJURIES_URL, _validate_json_object),
                ("espn_scoreboard", ESPN_SCOREBOARD_URL, _validate_json_object),
            ]
        )

    entries: list[dict[str, Any]] = []
    failures: list[dict[str, Any]] = []
    curr_movement_bytes: bytes | None = None

    for key, url, validator in targets:
        entry, payload = _fetch_and_store(
            store,
            client,
            http_cache,
            key=key,
            url=url,
            now_fn=now_fn,
            use_cache=True,
            validator=validator,
        )
        entries.append(entry)
        if not entry["ok"]:
            failures.append(entry)
        elif key == "nba_player_movement":
            curr_movement_bytes = payload

    movement_diff = compute_movement_diff(prev_movement_bytes, curr_movement_bytes)
    _save_json_file(http_cache_path, http_cache)

    manifest = {
        "version": VERSION,
        "job": "pregame",
        "captured_utc": _iso_utc(now),
        "include_espn": include_espn,
        "include_cdn_scoreboard": include_cdn_scoreboard,
        "movement_diff": movement_diff,
        "entries": entries,
        "failures": failures,
    }
    manifest_path = store / "captures" / "pregame" / _utc_stamp(now) / "manifest.json"
    _save_json_file(manifest_path, manifest)
    manifest["manifest_path"] = str(manifest_path)
    return manifest


def run_movement_capture(
    store: Path,
    *,
    client: PoliteClient | None = None,
    now_fn: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> dict[str, Any]:
    """Capture only the NBA's transaction list, for an hourly job (#931).

    The list dates a transaction by day. An hourly copy also shows between which two hours it
    first appeared. The request is conditional, so an unchanged list is not sent again. It keeps
    its own request state, because the pregame job may run at the same time.
    """
    client = client or PoliteClient()
    now = now_fn()
    cache_path = store / "state" / "http_cache_movement.json"
    http_cache: dict[str, dict[str, Any]] = _load_json_file(cache_path, {})
    previous: bytes | None = None
    if sha := http_cache.get(NBA_PLAYER_MOVEMENT_URL, {}).get("sha256"):
        path = object_path(store, str(sha))
        previous = path.read_bytes() if path.exists() else None
    entry, payload = _fetch_and_store(
        store,
        client,
        http_cache,
        key="nba_player_movement",
        url=NBA_PLAYER_MOVEMENT_URL,
        now_fn=now_fn,
        validator=_validate_player_movement,
    )
    manifest: dict[str, Any] = {
        "version": VERSION,
        "job": "movement",
        "captured_utc": _iso_utc(now),
        "movement_diff": compute_movement_diff(previous, payload),
        "entries": [entry],
        "failures": [] if entry["ok"] else [entry],
    }
    manifest_path = store / "captures" / "movement" / _utc_stamp(now) / "manifest.json"
    _save_json_file(manifest_path, manifest)
    # Last: if this is lost, the next run sees the change again instead of never.
    _save_json_file(cache_path, http_cache)
    manifest["manifest_path"] = str(manifest_path)
    return manifest


def _lineup_groups(data: dict[str, Any]) -> list[tuple[dict[str, Any], list[Any]]]:
    rosters = data.get("rosters")
    if isinstance(rosters, list) and rosters:
        return [
            (roster.get("team") or {}, roster["athletes"])
            for roster in rosters
            if isinstance(roster, dict) and isinstance(roster.get("athletes"), list)
        ]
    return [
        (side.get("team") or {}, stats["athletes"])
        for side in (data.get("boxscore") or {}).get("players", [])
        if isinstance(side, dict)
        for stats in side.get("statistics", [])
        if isinstance(stats, dict) and isinstance(stats.get("athletes"), list)
    ]


def parse_pregame_lineups(
    payload: bytes, event_id: str, captured_at: datetime
) -> list[dict[str, Any]]:
    """ESPN summary rosters -> announced-starter rows (ESPN ids; join is separate).

    Summary payloads fetched pre-tip may carry empty athlete lists before
    lineups are announced; those yield no rows (coverage, not a fetch failure).
    """
    if captured_at.tzinfo is None or captured_at.utcoffset() is None:
        raise LocalCaptureError("captured_at must be timezone-aware")
    data = json.loads(payload.decode("utf-8"))
    rows: list[dict[str, Any]] = []
    if not isinstance(data, dict):
        return rows
    header = data.get("header") or {}
    reported_id = header.get("id", data.get("gameId"))
    if reported_id is not None and str(reported_id) != str(event_id):
        return rows
    for competition in header.get("competitions", []):
        state = ((competition.get("status") or {}).get("type") or {}).get("state")
        if state is not None and state != "pre":
            return rows
    for team, athletes in _lineup_groups(data):
        for athlete in athletes:
            if not isinstance(athlete, dict):
                continue
            identity = athlete.get("athlete") or athlete
            rows.append(
                {
                    "espn_event_id": str(event_id),
                    "espn_team_id": str(team.get("id", "")),
                    "espn_athlete_id": str(identity.get("id", "")),
                    "starter": athlete.get("starter") is True,
                    "did_not_play": athlete.get("didNotPlay") is True,
                    "position": identity.get("position"),
                    "captured_at": _iso_utc(captured_at),
                }
            )
    return rows


def lineup_join_coverage(
    rows: Sequence[Mapping[str, Any]],
    athlete_to_player: Mapping[str, int],
    event_to_game: Mapping[str, str],
    scheduled_event_ids: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Join-rate report for parsed lineup rows against canonical id mappings.

    Denominators are distinct (event, athlete) rows observed; rates are reported
    separately for athletes (ESPN athlete -> NBA player_id) and events (ESPN
    event -> NBA game_id), over all rows and over starters only. When
    ``scheduled_event_ids`` is given (e.g. the capture manifest's wanted
    events), the scheduled-game denominator is reported too: a scheduled game
    counts as joined when its event maps to a canonical game_id and at least
    one starter athlete maps to a canonical player_id.
    """
    athlete_keys = {
        (str(r["espn_event_id"]), str(r["espn_athlete_id"]))
        for r in rows
        if r.get("espn_athlete_id")
    }
    starter_keys = {
        (str(r["espn_event_id"]), str(r["espn_athlete_id"]))
        for r in rows
        if r.get("starter") and r.get("espn_athlete_id")
    }
    events = {str(r["espn_event_id"]) for r in rows}
    starters_by_event: dict[str, int] = {}
    for row in rows:
        if row.get("starter"):
            starters_by_event[str(row["espn_event_id"])] = (
                starters_by_event.get(str(row["espn_event_id"]), 0) + 1
            )

    def _rate(joined: int, total: int) -> float | None:
        return joined / total if total else None

    athlete_joined = sum(1 for _, athlete in athlete_keys if athlete in athlete_to_player)
    starter_joined = sum(1 for _, athlete in starter_keys if athlete in athlete_to_player)
    event_joined = sum(1 for event in events if event in event_to_game)
    scheduled = [str(e) for e in scheduled_event_ids] if scheduled_event_ids is not None else None
    scheduled_joined = None
    if scheduled is not None:
        joined_events = {
            event
            for event, athlete in starter_keys
            if event in event_to_game and athlete in athlete_to_player
        }
        scheduled_joined = sum(1 for event in scheduled if event in joined_events)
    return {
        "athlete_rows": len(athlete_keys),
        "athlete_join_rate": _rate(athlete_joined, len(athlete_keys)),
        "starter_rows": len(starter_keys),
        "starter_join_rate": _rate(starter_joined, len(starter_keys)),
        "events": len(events),
        "event_join_rate": _rate(event_joined, len(events)),
        "events_with_five_starters": sum(1 for n in starters_by_event.values() if n == 5),
        "scheduled_events": len(scheduled) if scheduled is not None else None,
        "scheduled_joined_events": scheduled_joined,
        "scheduled_join_rate": (
            _rate(scheduled_joined, len(scheduled))
            if scheduled is not None and scheduled_joined is not None
            else None
        ),
        "unmatched_athletes": sorted(
            athlete for _, athlete in athlete_keys if athlete not in athlete_to_player
        )[:50],
    }


def _espn_scoreboard_events(payload: bytes | None) -> list[dict[str, Any]]:
    """(event_id, tip_at, dated) for ESPN scoreboard events with a parseable date."""
    events: list[dict[str, Any]] = []
    if not payload:
        return events
    try:
        data = json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return events
    raw_events = data.get("events") if isinstance(data, dict) else None
    if not isinstance(raw_events, list):
        return events
    for event in raw_events:
        if not isinstance(event, dict):
            continue
        events.append(
            {
                "event_id": str(event.get("id", "")),
                "tip_at": _parse_game_date(str(event.get("date", ""))),
            }
        )
    return events


def run_pregame_lineup_capture(
    store: Path,
    *,
    client: PoliteClient | None = None,
    now_fn: Callable[[], datetime] = lambda: datetime.now(UTC),
    event_ids: Sequence[str] | None = None,
    window_minutes: int = 90,
    market_store: Path | None = None,
) -> dict[str, Any]:
    """Capture announced ESPN starters for games tipping soon (strictly pre-tip).

    Polls the ESPN scoreboard, then fetches the summary for each event whose
    scheduled tip is within ``window_minutes`` and still in the future; events
    already tipped are skipped (post-tip lineups would be leakage). When
    ``market_store`` is set, the same scoreboard payload's odds are recorded via
    the eval-only market store (bil.data.market_eval).
    """
    client = client or PoliteClient()
    now = now_fn()
    if now.tzinfo is None or now.utcoffset() is None:
        raise LocalCaptureError("run_pregame_lineup_capture requires a timezone-aware clock")
    now = now.astimezone(UTC)

    def _now_utc(label: str) -> datetime:
        value = now_fn()
        if value.tzinfo is None or value.utcoffset() is None:
            raise LocalCaptureError(f"{label} clock must be timezone-aware")
        return value.astimezone(UTC)

    def _checked_now() -> datetime:
        # Validating clock for _fetch_and_store entry timestamps in this job, so
        # every observed_utc is checked the same way as the tip guards.
        return _now_utc("fetch")

    http_cache_path = store / "state" / "http_cache_pregame_lineup.json"
    http_cache: dict[str, dict[str, Any]] = _load_json_file(http_cache_path, {})

    entries: list[dict[str, Any]] = []
    failures: list[dict[str, Any]] = []
    sb_entry, sb_bytes = _fetch_and_store(
        store,
        client,
        http_cache,
        key="espn_scoreboard",
        url=ESPN_SCOREBOARD_URL,
        now_fn=_checked_now,
        validator=_validate_json_object,
    )
    entries.append(sb_entry)
    if not sb_entry["ok"]:
        failures.append(sb_entry)
    events = _espn_scoreboard_events(sb_bytes)
    tips = {e["event_id"]: e["tip_at"] for e in events if e["event_id"] and e["tip_at"] is not None}

    market_receipt: dict[str, Any] | None = None
    if market_store is not None and sb_bytes:
        from bil.data.market_eval import record_market_lines

        # Re-read the clock at record time: the store's own strictly-before-tip
        # guard then judges the actual capture instant, not the run start.
        market_receipt = record_market_lines(
            market_store, sb_bytes, _now_utc("market capture"), tip_at_by_event=tips
        )

    if event_ids is not None:
        wanted = [str(e) for e in event_ids]
    else:
        horizon = now.astimezone(UTC) + timedelta(minutes=window_minutes)
        wanted = [
            e["event_id"]
            for e in events
            if e["event_id"]
            and e["tip_at"] is not None
            and now.astimezone(UTC) < e["tip_at"] <= horizon
        ]
    skipped_post_tip: list[str] = []
    skipped_unknown_tip: list[str] = []
    discarded_crossed_tip: list[str] = []
    lineup_rows: list[dict[str, Any]] = []
    lineup_observed: dict[str, str] = {}
    for event_id in sorted(set(wanted)):
        tip = tips.get(event_id)
        if tip is None:
            # Fail closed (mirrors the market store): an event whose tip cannot
            # be established from the scoreboard is never fetched, explicit or not.
            skipped_unknown_tip.append(event_id)
            continue
        if not _now_utc("pre-fetch") < tip:
            skipped_post_tip.append(event_id)
            continue
        entry, payload = _fetch_and_store(
            store,
            client,
            http_cache,
            key=f"summary_{event_id}",
            url=ESPN_SUMMARY_TEMPLATE.format(event_id=event_id),
            now_fn=_checked_now,
            use_cache=False,
            validator=_validate_json_object,
        )
        entries.append(entry)
        if not entry["ok"]:
            failures.append(entry)
            continue
        fetched_at = _now_utc("post-fetch")
        if not fetched_at < tip:
            # Tip crossed during the fetch: payload may already be post-tip.
            discarded_crossed_tip.append(event_id)
            continue
        if payload:
            lineup_observed[event_id] = _iso_utc(fetched_at)
            lineup_rows.extend(parse_pregame_lineups(payload, event_id, fetched_at))

    _save_json_file(http_cache_path, http_cache)
    lineup_rows_ref: dict[str, Any] | None = None
    if lineup_rows:
        digest, path, created = write_immutable_object(
            store, (json.dumps(lineup_rows, indent=2, sort_keys=True) + "\n").encode()
        )
        lineup_rows_ref = {
            "sha256": digest,
            "object_relpath": str(path.relative_to(store)),
            "created_new_object": created,
        }
    manifest = {
        "version": VERSION,
        "job": "pregame-lineups",
        "captured_utc": _iso_utc(now),
        "window_minutes": window_minutes,
        "wanted_events": sorted(set(wanted)),
        "skipped_post_tip_events": skipped_post_tip,
        "skipped_unknown_tip_events": skipped_unknown_tip,
        "discarded_crossed_tip_events": discarded_crossed_tip,
        "lineup_rows": len(lineup_rows),
        "lineup_rows_object": lineup_rows_ref,
        "lineup_observed_utc_by_event": lineup_observed,
        "starter_rows": sum(1 for r in lineup_rows if r["starter"]),
        "entries": entries,
        "failures": failures,
        "market_eval": (
            None
            if market_receipt is None
            else {
                "accepted": market_receipt["accepted"],
                "rejected": len(market_receipt["rejected"]),
                "manifest_path": market_receipt["manifest_path"],
            }
        ),
    }
    manifest_path = store / "captures" / "pregame-lineups" / _utc_stamp(now) / "manifest.json"
    _save_json_file(manifest_path, manifest)
    manifest["manifest_path"] = str(manifest_path)
    manifest["lineup_rows_detail"] = lineup_rows
    return manifest


def _validate_parquet_magic(payload: bytes) -> tuple[bool, str | None]:
    if len(payload) < 12 or not payload.startswith(b"PAR1") or not payload.endswith(b"PAR1"):
        return False, "payload does not have PAR1 Parquet magic bytes"
    return True, None


def current_season_end_year(now: datetime) -> int:
    """NBA season ending year at ``now`` (rolls over in October: 2026-12 -> 2027)."""
    return now.year + 1 if now.month >= 10 else now.year


def run_postgame_github_capture(
    store: Path,
    *,
    client: PoliteClient | None = None,
    now_fn: Callable[[], datetime] = lambda: datetime.now(UTC),
    season_end_year: int | None = None,
) -> dict[str, Any]:
    """Capture daily 2026-27+ PBP, possessions, stints, box scores, and rosters via GitHub."""
    client = client or PoliteClient()
    now = now_fn()
    year = season_end_year if season_end_year is not None else current_season_end_year(now)
    http_cache_path = store / "state" / "http_cache_postgame_github.json"
    http_cache: dict[str, dict[str, Any]] = _load_json_file(http_cache_path, {})

    targets: tuple[tuple[str, str], ...] = (
        ("bentes_pbp_regular", f"{BENTES_RELEASE_BASE}/pbp/pbp_regular_{year}.parquet"),
        (
            "bentes_possessions_regular",
            f"{BENTES_RELEASE_BASE}/possessions/possessions_regular_{year}.parquet",
        ),
        (
            "bentes_lineup_stats_regular",
            f"{BENTES_RELEASE_BASE}/lineup_stats/lineup_stats_regular_{year}.parquet",
        ),
        ("sdv_nba_rosters", f"{SDV_RELEASE_BASE}/nba_stats_rosters/rosters_{year}.parquet"),
        (
            "sdv_espn_player_box",
            f"{SDV_RELEASE_BASE}/espn_nba_player_boxscores/player_box_{year}.parquet",
        ),
        (
            "sdv_espn_team_box",
            f"{SDV_RELEASE_BASE}/espn_nba_team_boxscores/team_box_{year}.parquet",
        ),
    )

    entries: list[dict[str, Any]] = []
    failures: list[dict[str, Any]] = []
    for key, url in targets:
        entry, _ = _fetch_and_store(
            store,
            client,
            http_cache,
            key=key,
            url=url,
            now_fn=now_fn,
            use_cache=True,
            validator=_validate_parquet_magic,
            ext="parquet",
        )
        entries.append(entry)
        if not entry["ok"]:
            failures.append(entry)

    _save_json_file(http_cache_path, http_cache)
    manifest = {
        "version": VERSION,
        "job": "postgame_github",
        "season_end_year": year,
        "captured_utc": _iso_utc(now),
        "entries": entries,
        "failures": failures,
    }
    manifest_path = store / "captures" / "postgame_github" / _utc_stamp(now) / "manifest.json"
    _save_json_file(manifest_path, manifest)
    manifest["manifest_path"] = str(manifest_path)
    return manifest


# --- CLI -------------------------------------------------------------------------------------


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="ADR-0051 user-operated local Mac mini NBA/ESPN data capture"
    )
    parser.add_argument("store", type=Path, help="Private local capture store directory")
    sub = parser.add_subparsers(dest="job", required=True)

    p_post = sub.add_parser("postgame", help="Capture completed NBA liveData PBP and boxscores")
    p_post.add_argument("--lookback-days", type=int, default=DEFAULT_LOOKBACK_DAYS)
    p_post.add_argument("--game-ids", nargs="*", default=None)
    p_post.add_argument("--force-games", action="store_true")
    p_post.add_argument("--min-interval", type=float, default=DEFAULT_MIN_INTERVAL)

    p_pre = sub.add_parser("pregame", help="Capture NBA player movement, scoreboard, and ESPN")
    p_pre.add_argument("--no-espn", action="store_true")
    p_pre.add_argument(
        "--no-cdn-scoreboard",
        action="store_true",
        help="Skip cdn.nba.com todaysScoreboard_00.json (use espn_scoreboard instead)",
    )
    p_pre.add_argument("--min-interval", type=float, default=DEFAULT_MIN_INTERVAL)

    p_move = sub.add_parser("movement", help="Capture only the NBA's transaction list (hourly)")
    p_move.add_argument("--min-interval", type=float, default=DEFAULT_MIN_INTERVAL)

    p_lineup = sub.add_parser(
        "pregame-lineups",
        help="Capture announced ESPN starters for games tipping within the window (pre-tip only)",
    )
    p_lineup.add_argument("--event-ids", nargs="*", default=None)
    p_lineup.add_argument("--window-minutes", type=int, default=90)
    p_lineup.add_argument(
        "--market-store",
        type=Path,
        default=None,
        help="Also record pre-tip ESPN odds into this eval-only market store",
    )
    p_lineup.add_argument("--min-interval", type=float, default=DEFAULT_MIN_INTERVAL)

    p_gh = sub.add_parser(
        "postgame-github",
        help="Capture daily 2026-27+ PBP, possessions, stints, rosters, and boxes from GitHub",
    )
    p_gh.add_argument("--season-end-year", type=int, default=None)
    p_gh.add_argument("--min-interval", type=float, default=DEFAULT_MIN_INTERVAL)

    args = parser.parse_args(argv)
    client = PoliteClient(min_interval=args.min_interval)

    if args.job == "postgame":
        manifest = run_postgame_capture(
            args.store,
            client=client,
            lookback_days=args.lookback_days,
            explicit_game_ids=args.game_ids,
            force_games=args.force_games,
        )
    elif args.job == "movement":
        manifest = run_movement_capture(args.store, client=client)
    elif args.job == "pregame-lineups":
        manifest = run_pregame_lineup_capture(
            args.store,
            client=client,
            event_ids=args.event_ids,
            window_minutes=args.window_minutes,
            market_store=args.market_store,
        )
    elif args.job == "postgame-github":
        manifest = run_postgame_github_capture(
            args.store,
            client=client,
            season_end_year=args.season_end_year,
        )
    else:
        manifest = run_pregame_capture(
            args.store,
            client=client,
            include_espn=not args.no_espn,
            include_cdn_scoreboard=not args.no_cdn_scoreboard,
        )

    print(
        json.dumps(
            {
                "job": manifest["job"],
                "captured_utc": manifest["captured_utc"],
                "manifest_path": manifest["manifest_path"],
                "entries": len(manifest["entries"]),
                "failures": len(manifest["failures"]),
            }
        )
    )
    return 0 if not manifest["failures"] else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
