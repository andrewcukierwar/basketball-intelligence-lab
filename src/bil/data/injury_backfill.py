"""Backfill historical official NBA injury report PDFs into a private immutable store (#669).

Official reports are PDFs under ``https://ak-static.cms.nba.com/referee/injury/``. Subcommands:

``plan``
    Build a deterministic fetch plan from link manifests (CSV with ``url`` and optionally
    ``sha256``/``bytes`` columns, e.g. a public SHA-256 manifest of official URLs) and/or
    generated slots for listed game dates (``--slot-dates``).
``ingest-mirror``
    Copy PDFs from a local checkout of a public mirror into the store. Each file is mapped to
    its official URL by file name and checked against the plan's expected SHA-256.
``fetch``
    **Maintainer-run only (ADR-0051).** Polite, single-threaded, resumable GETs from a one-host
    allow-list, capped per run. Each attempt, including unpublished slots (the bucket answers
    those with S3 ``403 AccessDenied``), is appended to ``receipts.jsonl``.

PDFs are stored content-addressed and read-only (``objects/<aa>/<sha256>.pdf``, mode 0444).
Agents author and offline-test this module; they never run ``fetch``. Building the ledger is
in :mod:`bil.data.injury_ledger`.
"""

from __future__ import annotations

import argparse
import csv
import http.client
import json
import math
import os
import random
import re
import stat
import sys
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from datetime import time as clock
from hashlib import sha256
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener
from zoneinfo import ZoneInfo

EASTERN = ZoneInfo("America/New_York")
REPORT_BASE = "https://ak-static.cms.nba.com/referee/injury/"
ALLOWED_HOSTS = frozenset({"ak-static.cms.nba.com"})
# Until the morning of 2025-12-22 the league published hourly and named each file by its hour
# only; ``_05PM`` is normally the 5:30 PM ET report (the PDF's printed clock is authoritative).
# From 2025-12-22 09:00 ET reports are published every 15 minutes and the name carries the
# minute (``_05_00PM``). Documented in #669 from package sources and archived reports.
REPORT_NAME = re.compile(
    r"^Injury-Report_(?P<day>\d{4}-\d{2}-\d{2})_(?P<hour>\d{2})(?:_(?P<minute>\d{2}))?"
    r"(?P<half>AM|PM)\.pdf$"
)
HOUR_ONLY_MINUTE = 30
QUARTER_HOUR_FROM = datetime(2025, 12, 22, 9, 0, tzinfo=EASTERN)
MAX_BYTES = 4 * 1024 * 1024
USER_AGENT = "basketball-intelligence-lab/1.0 (private noncommercial research; maintainer-run)"
DEFAULT_MIN_INTERVAL = 2.0  # ak-static robots.txt asks for Crawl-delay: 1
DEFAULT_JITTER = 0.5
DEFAULT_TIMEOUT = 30
DEFAULT_MAX_RETRIES = 3
DEFAULT_RUN_LIMIT = 2000
DEFAULT_MAX_CONSECUTIVE_FAILURES = 10
PLAN_VERSION = "injury-backfill-plan-v1"
RECEIPT_VERSION = "injury-backfill-receipt-v1"
TERMINAL = frozenset({"stored", "not_published"})
# A slot that still answers AccessDenied this long after its clock is recorded as never
# published. Before then it may simply not be posted yet, so the attempt is not terminal.
UNPUBLISHED_GRACE = timedelta(hours=2)
SHA256_HEX = re.compile(r"[0-9a-f]{64}")
SEASON_LABEL = re.compile(r"\d{4}-\d{2}")


class BackfillError(RuntimeError):
    """Raised when a backfill invariant would be violated."""


@dataclass(frozen=True, order=True)
class PlannedReport:
    slot_et: datetime
    url: str
    season: str
    expected_sha256: str | None = None

    def as_json(self) -> dict[str, str | None]:
        return {
            "expected_sha256": self.expected_sha256,
            "season": self.season,
            "slot_et": self.slot_et.isoformat(),
            "url": self.url,
        }


def season_of(day: date) -> str:
    """NBA season label for a calendar date (seasons roll over on 1 August)."""
    start = day.year if day.month >= 8 else day.year - 1
    return f"{start}-{(start + 1) % 100:02d}"


def parse_report_url(url: str) -> datetime:
    """Return the Eastern slot clock encoded in an official report URL."""
    parsed = urlparse(url)
    if parsed.scheme != "https" or (parsed.hostname or "").lower() not in ALLOWED_HOSTS:
        raise BackfillError(f"not an official injury report URL: {url}")
    if not parsed.path.startswith("/referee/injury/") or parsed.query or parsed.fragment:
        raise BackfillError(f"not an official injury report URL: {url}")
    match = REPORT_NAME.fullmatch(parsed.path.rsplit("/", 1)[-1])
    if match is None:
        raise BackfillError(f"unrecognized injury report file name: {url}")
    hour = int(match["hour"])
    minute = HOUR_ONLY_MINUTE if match["minute"] is None else int(match["minute"])
    if not 1 <= hour <= 12 or minute not in {0, 15, 30, 45}:
        raise BackfillError(f"invalid report clock in file name: {url}")
    try:
        stamp = datetime.strptime(
            f"{match['day']} {hour:02d}:{minute:02d} {match['half']}", "%Y-%m-%d %I:%M %p"
        ).replace(tzinfo=EASTERN)
    except ValueError as error:
        raise BackfillError(f"invalid report date in file name: {url}") from error
    # Each era has one naming scheme; a name from the other era is not an official report.
    if (match["minute"] is None) != (stamp < QUARTER_HOUR_FROM):
        raise BackfillError(f"file name format does not match its publication era: {url}")
    return stamp


def report_url(slot: datetime) -> str:
    """Official URL for an Eastern slot, in the file-name format of its era."""
    local = slot.astimezone(EASTERN)
    if local >= QUARTER_HOUR_FROM:
        if local.minute % 15:
            raise BackfillError("quarter-hour era slots fall on :00, :15, :30 or :45")
        return f"{REPORT_BASE}Injury-Report_{local:%Y-%m-%d_%I_%M%p}.pdf"
    if local.minute != HOUR_ONLY_MINUTE:
        raise BackfillError("hourly era slots fall on :30")
    return f"{REPORT_BASE}Injury-Report_{local:%Y-%m-%d_%I%p}.pdf"


def day_slots(day: date, first_hour: int = 9, last_hour: int = 23) -> list[datetime]:
    """Every publication slot on ``day`` between ``first_hour``:00 and ``last_hour``:59 ET."""
    slots = []
    for hour in range(first_hour, last_hour + 1):
        for minute in (0, 15, 30, 45):
            slot = datetime.combine(day, clock(hour, minute), EASTERN)
            if slot >= QUARTER_HOUR_FROM or minute == HOUR_ONLY_MINUTE:
                slots.append(slot)
    return slots


def normalize_url(raw: str) -> str:
    """Normalize scheme-less, ``http`` and archive-wrapped links to the official HTTPS URL."""
    text = raw.strip()
    found = re.search(r"(?:https?:)?//ak-static\.cms\.nba\.com/referee/injury/[^\s\"'<>]+", text)
    if found:
        text = found.group(0)
    if text.startswith("//"):
        text = "https:" + text
    if text.startswith("http://"):
        text = "https://" + text[len("http://") :]
    return text


def manifest_rows(path: Path) -> list[tuple[str, str | None]]:
    """``(url, expected sha256)`` pairs from a CSV with a ``url`` column."""
    with path.open(newline="", encoding="utf-8") as handle:
        rows = []
        for row in csv.DictReader(handle):
            if row.get("url"):
                digest = (row.get("sha256") or "").strip().lower() or None
                if digest is not None and not SHA256_HEX.fullmatch(digest):
                    raise BackfillError(f"invalid sha256 in manifest {path}: {digest}")
                rows.append((normalize_url(row["url"]), digest))
        return rows


def build_plan(
    links: Iterable[tuple[str, str | None]],
    *,
    start: date | None = None,
    end: date | None = None,
) -> tuple[list[PlannedReport], list[dict[str, str]]]:
    """Deduplicate and validate links; return the sorted plan and the rejected links.

    Two manifests that disagree on a URL's SHA-256 make the plan fail rather than pick one.
    """
    planned: dict[str, PlannedReport] = {}
    rejected: list[dict[str, str]] = []
    for link, digest in links:
        try:
            slot = parse_report_url(link)
        except BackfillError as error:
            rejected.append({"url": link, "reason": str(error)})
            continue
        day = slot.date()
        if (start is not None and day < start) or (end is not None and day > end):
            continue
        previous = planned.get(link)
        if previous is not None and digest is not None:
            if previous.expected_sha256 not in {None, digest}:
                raise BackfillError(f"manifests disagree on the SHA-256 of {link}")
        if previous is None or digest is not None:
            planned[link] = PlannedReport(slot, link, season_of(day), digest)
    return sorted(planned.values()), rejected


def write_plan(path: Path, plan: Sequence[PlannedReport], sources: Sequence[str]) -> None:
    payload = {
        "version": PLAN_VERSION,
        "sources": list(sources),
        "reports": [item.as_json() for item in plan],
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=1, sort_keys=True) + "\n", encoding="utf-8")


def read_plan(path: Path) -> list[PlannedReport]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if payload.get("version") != PLAN_VERSION:
        raise BackfillError("unsupported plan version")
    plan = []
    seen: set[str] = set()
    for row in payload["reports"]:
        url = row["url"]
        slot = parse_report_url(url)
        if slot.isoformat() != row["slot_et"]:
            raise BackfillError(f"plan clock disagrees with its URL: {url}")
        if url in seen:
            raise BackfillError(f"plan lists a URL twice: {url}")
        seen.add(url)
        season = row["season"]
        if not SEASON_LABEL.fullmatch(str(season)) or season != season_of(slot.date()):
            raise BackfillError(f"plan season disagrees with its URL: {url}")
        digest = row.get("expected_sha256")
        if digest is not None and not SHA256_HEX.fullmatch(str(digest)):
            raise BackfillError(f"plan has an invalid sha256 for {url}")
        plan.append(PlannedReport(slot, url, season, digest))
    return sorted(plan)


# --- Store -----------------------------------------------------------------------------------


def object_path(store: Path, digest: str) -> Path:
    return store / "objects" / digest[:2] / f"{digest}.pdf"


def write_immutable_pdf(store: Path, payload: bytes) -> tuple[str, Path, bool]:
    digest = sha256(payload).hexdigest()
    target = object_path(store, digest)
    if target.exists():
        if sha256(target.read_bytes()).hexdigest() != digest:
            raise BackfillError(f"corrupt existing object at {target}")
        return digest, target, False
    target.parent.mkdir(parents=True, exist_ok=True)
    staging = target.with_suffix(f".{os.getpid()}.tmp")
    with staging.open("wb") as handle:
        handle.write(payload)
        handle.flush()
        os.fsync(handle.fileno())
    os.chmod(staging, stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)
    os.replace(staging, target)
    directory = os.open(target.parent, os.O_RDONLY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)
    return digest, target, True


def read_receipts(store: Path) -> list[dict[str, Any]]:
    """Every complete receipt. A final line torn by a crash mid-write is ignored."""
    path = store / "receipts.jsonl"
    if not path.exists():
        return []
    text = path.read_text(encoding="utf-8")
    lines = text.split("\n")
    complete, tail = lines[:-1], lines[-1]
    receipts = [json.loads(line) for line in complete if line]
    if tail:
        try:
            receipts.append(json.loads(tail))
        except json.JSONDecodeError:
            pass
    return receipts


def _repair_torn_tail(store: Path) -> None:
    """Drop an unterminated final receipt line so the next append starts on its own line."""
    path = store / "receipts.jsonl"
    if not path.exists():
        return
    data = path.read_bytes()
    if data and not data.endswith(b"\n"):
        with path.open("r+b") as handle:
            handle.truncate(data.rfind(b"\n") + 1)
            handle.flush()
            os.fsync(handle.fileno())


def _append_receipt(store: Path, receipt: Mapping[str, Any]) -> None:
    with (store / "receipts.jsonl").open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(receipt, sort_keys=True) + "\n")
        handle.flush()
        os.fsync(handle.fileno())


def _iso(now: datetime) -> str:
    return now.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _terminal_urls(store: Path) -> set[str]:
    return {r["url"] for r in read_receipts(store) if r.get("outcome") in TERMINAL}


def _store_pdf(
    store: Path, item: PlannedReport, body: bytes, receipt: dict[str, Any]
) -> dict[str, Any]:
    if len(body) > MAX_BYTES or not body.startswith(b"%PDF-"):
        receipt.update(outcome="failed", detail="payload is not a bounded PDF")
        return receipt
    digest, path, created = write_immutable_pdf(store, body)
    receipt.update(
        outcome="stored",
        sha256=digest,
        bytes=len(body),
        object_relpath=str(path.relative_to(store)),
        created_new_object=created,
        manifest_match=None if item.expected_sha256 is None else digest == item.expected_sha256,
    )
    return receipt


def ingest_mirror(
    store: Path,
    plan: Sequence[PlannedReport],
    mirror_root: Path,
    source: str,
    *,
    now_fn: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> dict[str, int]:
    """Store mirror PDFs whose file name maps to a planned official URL. Offline; no network.

    Files not in the plan are counted and skipped, so the plan stays the single denominator.
    """
    store.mkdir(parents=True, exist_ok=True)
    _repair_torn_tail(store)
    by_name = {item.url.rsplit("/", 1)[1]: item for item in plan}
    done = _terminal_urls(store)
    counts = {"stored": 0, "failed": 0, "skipped_done": 0, "not_in_plan": 0, "sha_mismatch": 0}
    for path in sorted(mirror_root.rglob("Injury-Report_*.pdf")):
        item = by_name.get(path.name)
        if item is None:
            counts["not_in_plan"] += 1
            continue
        if item.url in done:
            counts["skipped_done"] += 1
            continue
        receipt: dict[str, Any] = {
            "version": RECEIPT_VERSION,
            "url": item.url,
            "season": item.season,
            "slot_et": item.slot_et.isoformat(),
            "source": source,
            "mirror_path": str(path.relative_to(mirror_root)),
            "observed_utc": _iso(now_fn()),
        }
        try:
            receipt = _store_pdf(store, item, path.read_bytes(), receipt)
        except (BackfillError, OSError) as error:
            receipt.update(outcome="failed", detail=str(error))
        if receipt.get("manifest_match") is False:
            counts["sha_mismatch"] += 1
        _append_receipt(store, receipt)
        counts[receipt["outcome"]] += 1
        done.add(item.url)
    return counts


# --- Fetching (maintainer-run) ---------------------------------------------------------------


@dataclass(frozen=True)
class FetchResponse:
    status: int
    body: bytes
    headers: Mapping[str, str]
    final_url: str


Fetcher = Callable[[str, Mapping[str, str], int], FetchResponse]


class _HostGuard(HTTPRedirectHandler):
    def redirect_request(
        self, req: Any, fp: Any, code: Any, msg: Any, headers: Any, newurl: Any
    ) -> Request | None:
        try:
            parse_report_url(str(newurl))
        except BackfillError:
            raise HTTPError(
                str(newurl), 403, "redirect outside the #669 allow-list", headers, fp
            ) from None
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def urllib_fetch(url: str, headers: Mapping[str, str], timeout: int) -> FetchResponse:
    parse_report_url(url)
    request = Request(url, headers=dict(headers), method="GET")
    try:
        with build_opener(_HostGuard()).open(request, timeout=timeout) as response:
            return FetchResponse(
                int(response.status),
                response.read(MAX_BYTES + 1),
                {key.lower(): value for key, value in response.headers.items()},
                str(response.geturl()),
            )
    except HTTPError as error:
        if error.code in {403, 404, 410}:
            seen = {k.lower(): v for k, v in (error.headers or {}).items()}
            try:
                detail = error.read(4096)
            finally:
                error.close()
            return FetchResponse(error.code, detail, seen, str(error.geturl() or url))
        raise


def is_unpublished_slot(response: FetchResponse) -> bool:
    """True for the bucket's XML ``AccessDenied`` (or a 404/410) for a slot never published.

    Any other 403 (an edge block, an HTML error page) is a failure, not an absent report.
    """
    if response.status in {404, 410}:
        return True
    return response.status == 403 and b"<Code>AccessDenied</Code>" in response.body[:4096]


@dataclass
class PoliteClient:
    fetcher: Fetcher = urllib_fetch
    min_interval: float = DEFAULT_MIN_INTERVAL
    jitter: float = DEFAULT_JITTER
    timeout: int = DEFAULT_TIMEOUT
    max_retries: int = DEFAULT_MAX_RETRIES
    sleep_fn: Callable[[float], None] = time.sleep
    monotonic_fn: Callable[[], float] = time.monotonic
    budget: int | None = None
    requests: int = field(default=0, init=False)
    _last: float | None = field(default=None, init=False)

    def __post_init__(self) -> None:
        if not math.isfinite(self.min_interval) or self.min_interval < 0:
            raise BackfillError("min_interval must be a finite, non-negative number of seconds")
        if not math.isfinite(self.jitter) or self.jitter < 0:
            raise BackfillError("jitter must be a finite, non-negative number of seconds")

    @property
    def exhausted(self) -> bool:
        return self.budget is not None and self.requests >= self.budget

    def _pace(self) -> None:
        if self.exhausted:
            raise BackfillError("per-run request budget exhausted")
        if self._last is not None:
            wait = self.min_interval - (self.monotonic_fn() - self._last)
            if wait > 0:
                self.sleep_fn(wait + random.uniform(0.0, self.jitter))
        self._last = self.monotonic_fn()
        self.requests += 1

    def get(self, url: str) -> FetchResponse:
        headers = {"User-Agent": USER_AGENT, "Accept": "application/pdf"}
        attempt = 0
        while True:
            attempt += 1
            self._pace()
            try:
                return self.fetcher(url, headers, self.timeout)
            except HTTPError as error:
                retryable = error.code in {429, 500, 502, 503, 504}
                if not retryable or attempt >= self.max_retries or self.exhausted:
                    raise
                self.sleep_fn(60.0 * attempt)
            except (URLError, TimeoutError, http.client.HTTPException):
                if attempt >= self.max_retries or self.exhausted:
                    raise
                self.sleep_fn(15.0 * attempt)


def fetch_priority(item: PlannedReport) -> tuple[int, datetime]:
    """Hourly-equivalent (:30) slots for every season first, then the other quarter hours.

    A partial run therefore leaves a uniform hourly series rather than one dense season.
    """
    return (item.slot_et.minute != HOUR_ONLY_MINUTE, item.slot_et)


def fetch_plan(
    store: Path,
    plan: Sequence[PlannedReport],
    *,
    client: PoliteClient | None = None,
    limit: int | None = DEFAULT_RUN_LIMIT,
    max_consecutive_failures: int = DEFAULT_MAX_CONSECUTIVE_FAILURES,
    now_fn: Callable[[], datetime] = lambda: datetime.now(UTC),
    log: Callable[[str], None] = lambda message: print(message, file=sys.stderr, flush=True),
) -> dict[str, int]:
    """Fetch every planned URL without a terminal receipt. Resumable and append-only.

    URLs are visited in :func:`fetch_priority` order. Terminal outcomes are ``stored`` and
    ``not_published`` (an ``AccessDenied`` observed at least :data:`UNPUBLISHED_GRACE` after
    the slot). Anything else is retried on the next run. A run sends at most ``limit`` HTTP
    requests, retries included, and stops after ``max_consecutive_failures`` non-terminal
    failures in a row so that a block or outage is never hammered.
    """
    if limit is not None and limit < 1:
        raise BackfillError("limit must be a positive number of requests")
    store.mkdir(parents=True, exist_ok=True)
    _repair_torn_tail(store)
    client = client or PoliteClient()
    client.budget = None if limit is None else client.requests + limit
    done = _terminal_urls(store)
    counts = {
        "stored": 0,
        "not_published": 0,
        "not_yet_published": 0,
        "failed": 0,
        "skipped_done": 0,
        "sha_mismatch": 0,
    }
    consecutive = attempted = 0
    for item in sorted(plan, key=fetch_priority):
        if item.url in done:
            counts["skipped_done"] += 1
            continue
        if client.exhausted:
            counts["remaining"] = counts.get("remaining", 0) + 1
            continue
        attempted += 1
        receipt: dict[str, Any] = {
            "version": RECEIPT_VERSION,
            "url": item.url,
            "season": item.season,
            "slot_et": item.slot_et.isoformat(),
            "source": "official",
            "requested_utc": _iso(now_fn()),
        }
        try:
            response = client.get(item.url)
            observed = now_fn()
            receipt.update(
                status=response.status,
                observed_utc=_iso(observed),
                final_url=response.final_url,
                content_type=response.headers.get("content-type"),
                last_modified=response.headers.get("last-modified"),
                etag=response.headers.get("etag"),
            )
            if is_unpublished_slot(response):
                settled = observed >= item.slot_et + UNPUBLISHED_GRACE
                receipt["outcome"] = "not_published" if settled else "not_yet_published"
            elif response.status != 200:
                receipt.update(outcome="failed", detail=f"HTTP {response.status}")
            elif response.final_url != item.url:
                receipt.update(outcome="failed", detail="redirected away from the planned URL")
            elif observed < item.slot_et - timedelta(minutes=15):
                receipt.update(outcome="failed", detail="retrieved before its publication slot")
            else:
                receipt = _store_pdf(store, item, response.body, receipt)
        except (
            BackfillError,
            HTTPError,
            URLError,
            TimeoutError,
            OSError,
            http.client.HTTPException,
        ) as error:
            receipt.update(outcome="failed", observed_utc=_iso(now_fn()), detail=str(error))
        _append_receipt(store, receipt)
        counts[receipt["outcome"]] += 1
        if receipt["outcome"] in TERMINAL:
            done.add(item.url)
        counts["sha_mismatch"] += receipt.get("manifest_match") is False
        consecutive = consecutive + 1 if receipt["outcome"] == "failed" else 0
        if attempted % 100 == 0:
            log(json.dumps({"progress": attempted, **counts}, sort_keys=True))
        if consecutive >= max_consecutive_failures:
            log(f"stopping after {consecutive} consecutive failures: {receipt.get('detail')}")
            counts["stopped_early"] = 1
            break
    return counts


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    plan_cmd = commands.add_parser("plan", help="build a fetch plan")
    plan_cmd.add_argument("output", type=Path)
    plan_cmd.add_argument("--manifest", type=Path, action="append", default=[])
    plan_cmd.add_argument("--slot-dates", type=Path, help="file of ISO dates, one per line")
    plan_cmd.add_argument("--first-hour", type=int, default=9)
    plan_cmd.add_argument("--last-hour", type=int, default=23)
    plan_cmd.add_argument("--from", dest="start", type=date.fromisoformat)
    plan_cmd.add_argument("--through", dest="end", type=date.fromisoformat)
    ingest_cmd = commands.add_parser("ingest-mirror", help="store PDFs from a local mirror")
    ingest_cmd.add_argument("plan", type=Path)
    ingest_cmd.add_argument("store", type=Path)
    ingest_cmd.add_argument("mirror", type=Path)
    ingest_cmd.add_argument("--source", required=True, help="e.g. github:owner/repo@commit")
    fetch_cmd = commands.add_parser("fetch", help="MAINTAINER-RUN polite fetch of a plan")
    fetch_cmd.add_argument("plan", type=Path)
    fetch_cmd.add_argument("store", type=Path)
    fetch_cmd.add_argument(
        "--limit", type=int, default=DEFAULT_RUN_LIMIT, help="HTTP requests per run"
    )
    fetch_cmd.add_argument("--min-interval", type=float, default=DEFAULT_MIN_INTERVAL)
    args = parser.parse_args(argv)
    if args.command == "plan":
        links: list[tuple[str, str | None]] = []
        for source in args.manifest:
            links.extend(manifest_rows(source))
        if args.slot_dates is not None:
            for line in args.slot_dates.read_text(encoding="utf-8").split():
                for slot in day_slots(date.fromisoformat(line), args.first_hour, args.last_hour):
                    links.append((report_url(slot), None))
        plan, rejected = build_plan(links, start=args.start, end=args.end)
        sources = [str(path) for path in args.manifest]
        if args.slot_dates is not None:
            sources.append(f"slots:{args.slot_dates}:{args.first_hour}-{args.last_hour}")
        write_plan(args.output, plan, sources)
        print(
            json.dumps({"planned": len(plan), "rejected": len(rejected), "examples": rejected[:5]})
        )
        return 0
    if not args.store.is_absolute():
        raise SystemExit("store must be an absolute private path (e.g. under data/raw)")
    os.umask(0o077)
    if args.command == "ingest-mirror":
        counts = ingest_mirror(args.store, read_plan(args.plan), args.mirror, args.source)
    else:
        if not math.isfinite(args.min_interval) or args.limit < 1:
            raise SystemExit("--min-interval must be finite and --limit positive")
        client = PoliteClient(min_interval=max(args.min_interval, 1.0))
        counts = fetch_plan(args.store, read_plan(args.plan), client=client, limit=args.limit)
    print(json.dumps(counts, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
